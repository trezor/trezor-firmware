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

#include <hal/nrf_power.h>

#include <test_mode/test_mode.h>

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

void test_mode_run(test_mode_t mode) {
  LOG_INF("Test mode %d", mode);

  // TODO: hand the radio over to radio_test / DTM.
  for (;;) {
    k_sleep(K_FOREVER);
  }
}
