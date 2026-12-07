/*
 * This file is part of the Trezor project, https://trezor.io/
 *
 * Copyright (c) SatoshiLabs
 *
 * This program is free software: you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation, either version 3 of the License, or
 * (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with this program.  If not, see <http://www.gnu.org/licenses/>.
 */

#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>
#include <zephyr/sys/reboot.h>

#include <hal/nrf_clock.h>
#include <hal/nrf_power.h>
#include <mpsl/mpsl_lib.h>

#include <radio_test.h>
#include <test_mode/test_mode.h>

#include "test_shell.h"

#define LOG_MODULE_NAME test_mode
LOG_MODULE_REGISTER(LOG_MODULE_NAME);

// GPREGRET2 (index 1): GPREGRET (index 0) is conventionally used by
// bootloaders/DFU, keep clear of it. The register is retained across soft and
// pin resets and cleared on power-on/brown-out reset.
#define TEST_MODE_GPREGRET_IDX 1

// GPREGRET is 8 bits wide: magic in the high nibble, mode in the low nibble,
// so a stray value is not taken for a request.
#define TEST_MODE_MAGIC 0xA0
#define TEST_MODE_MAGIC_MASK 0xF0
#define TEST_MODE_MODE_MASK 0x0F

static bool test_mode_valid(uint32_t mode) {
  return mode == TEST_MODE_RADIO_TEST || mode == TEST_MODE_DTM;
}

void test_mode_reboot_into(test_mode_t mode) {
  if (!test_mode_valid(mode)) {
    LOG_WRN("Unknown test mode %d, ignoring", mode);
    return;
  }

  LOG_INF("Rebooting into test mode %d", mode);

  nrf_power_gpregret_set(NRF_POWER, TEST_MODE_GPREGRET_IDX,
                         TEST_MODE_MAGIC | mode);

  sys_reboot(SYS_REBOOT_COLD);
}

test_mode_t test_mode_take(void) {
  uint32_t reg = nrf_power_gpregret_get(NRF_POWER, TEST_MODE_GPREGRET_IDX);

  // One-shot: clear before acting on it.
  nrf_power_gpregret_set(NRF_POWER, TEST_MODE_GPREGRET_IDX, 0);

  if ((reg & TEST_MODE_MAGIC_MASK) != TEST_MODE_MAGIC) {
    return TEST_MODE_NONE;
  }

  uint32_t mode = reg & TEST_MODE_MODE_MASK;
  if (!test_mode_valid(mode)) {
    return TEST_MODE_NONE;
  }

  return (test_mode_t)mode;
}

// Upper bound for oscillator start-up polling. Plain loop iterations: the
// kernel clock may be stopped while the LFCLK is restarted.
#define CLOCK_START_LOOPS 10000000

static bool clock_wait(nrf_clock_event_t event) {
  for (uint32_t i = 0; i < CLOCK_START_LOOPS; i++) {
    if (nrf_clock_event_check(NRF_CLOCK, event)) {
      nrf_clock_event_clear(NRF_CLOCK, event);
      return true;
    }
  }
  return false;
}

// Take the radio, its timer and the clocks over from MPSL.
//
// MPSL initializes at boot and owns RADIO, TIMER0 and RTC0 plus the clock
// control. BLE was never enabled in test mode, so MPSL can be uninitialized;
// that stops the clocks it manages, and from then on they are driven directly.
static int radio_takeover(void) {
  int32_t err = mpsl_lib_uninit();
  if (err) {
    LOG_ERR("mpsl_lib_uninit failed: %d", err);
    return -EIO;
  }

  // LFCLK drives the kernel timer (RTC1). Same source as the gateway uses;
  // RC calibration was MPSL's job and is not needed for the tests.
  if (!nrf_clock_lf_is_running(NRF_CLOCK)) {
    nrf_clock_event_clear(NRF_CLOCK, NRF_CLOCK_EVENT_LFCLKSTARTED);
    nrf_clock_lf_src_set(NRF_CLOCK, NRF_CLOCK_LFCLK_RC);
    nrf_clock_task_trigger(NRF_CLOCK, NRF_CLOCK_TASK_LFCLKSTART);
    if (!clock_wait(NRF_CLOCK_EVENT_LFCLKSTARTED)) {
      return -ETIMEDOUT;
    }
  }

  // HFXO: the radio needs the crystal for an accurate carrier frequency.
  // Kept running for the whole test mode, as the standalone radio test does.
  if (!nrf_clock_hf_is_running(NRF_CLOCK, NRF_CLOCK_HFCLK_HIGH_ACCURACY)) {
    nrf_clock_event_clear(NRF_CLOCK, NRF_CLOCK_EVENT_HFCLKSTARTED);
    nrf_clock_task_trigger(NRF_CLOCK, NRF_CLOCK_TASK_HFCLKSTART);
    if (!clock_wait(NRF_CLOCK_EVENT_HFCLKSTARTED)) {
      return -ETIMEDOUT;
    }
  }

  return 0;
}

static int radio_test_run(void) {
  int err = radio_cmd_init();
  if (err) {
    LOG_ERR("radio_cmd_init failed: %d", err);
    return err;
  }

  return test_shell_start();
}

void test_mode_run(test_mode_t mode) {
  LOG_INF("Test mode %d", mode);

  int err = radio_takeover();

  if (!err) {
    switch (mode) {
      case TEST_MODE_RADIO_TEST:
        err = radio_test_run();
        break;
      default:
        // TODO: DTM
        err = -ENOTSUP;
        break;
    }
  }

  if (err) {
    LOG_ERR("Test mode %d failed: %d", mode, err);
  }

  // The shell runs in its own thread. Leaving the test mode is a reset.
  for (;;) {
    k_sleep(K_FOREVER);
  }
}
