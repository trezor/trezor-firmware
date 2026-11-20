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

#ifdef SECURE_MODE

// Disable stack protection so RNG functions can run before it is initialized.
#pragma GCC optimize("no-stack-protector")

#include <trezor_bsp.h>
#include <trezor_rtl.h>

#include <sys/irq.h>
#include <sys/rng.h>

typedef struct {
  bool initialized;
  // Last generated random number, used for continuous RNG test.
  uint32_t last;
  // Set if `last` is valid
  bool last_valid;
  // Number of consecutive repetitions of the `last` value
  uint32_t last_repetitions;
} rng_driver_t;

static rng_driver_t g_rng_driver = {
    .initialized = false,
};

// Approximate delay of rng_poll_delay() in nanoseconds
#define RNG_POLL_DELAY 250  // ns

// RNG peripheral delivers random numbers every 40 clock cycles @ 48 MHz
// 40 clock cycles @ 48 MHz correspond to ~833 ns
// We use 25us as a safe timeout for polling the RNG data ready flag.
#define RNG_DRDY_TIMEOUT 25000  // ns

// forward declaration
static uint32_t rng_poll_delay(void);

ts_t rng_init(void) {
  TSH_DECLARE;
  ts_t status;

  rng_driver_t* drv = &g_rng_driver;

  if (drv->initialized) {
    return TS_OK;
  }

  // Reset and enable the RNG peripheral
  __HAL_RCC_RNG_FORCE_RESET();
  __HAL_RCC_RNG_RELEASE_RESET();
  __HAL_RCC_RNG_CLK_ENABLE();

  // Enable RNG peripheral
  RNG->CR |= RNG_CR_RNGEN;

  drv->last = 0;
  drv->last_valid = false;
  drv->last_repetitions = 0;
  drv->initialized = true;

  // Wait until the first random number is ready
  uint32_t value;
  status = rng_get_unchecked(&value);
  TSH_CHECK_OK(status);

  TSH_RETURN;

cleanup:
  drv->initialized = false;
  RNG->CR &= ~RNG_CR_RNGEN;
  __HAL_RCC_RNG_CLK_DISABLE();

  TSH_RETURN;
}

ts_t rng_get_unchecked(uint32_t* value) {
  TSH_DECLARE;
  rng_driver_t* drv = &g_rng_driver;

  uint32_t elapsed_time = 0;
  uint32_t new_value = 0;

  *value = 0;

  irq_key_t irq_key = irq_lock();

  TSH_CHECK(drv->initialized, TS_ENOINIT);

  for (;;) {
    uint32_t sr = RNG->SR;

    if (sr & RNG_SR_CEIS) {
      // Clock error detected
      RNG->SR = ~RNG_SR_CEIS;
      // CEIS may be a leftover from a past transient clock
      // interruption (e.g. PLL reconfiguration in set_core_clock()), which
      // doesn't corrupt previously generated numbers (RM0090 24.3.2).
      // Fail only if the clock error persists.
      if (RNG->SR & RNG_SR_CECS) {
        // RNG is no longer able to generate random numbers correctly
        TSH_RAISE(TS_EIO);
      }
    } else if (sr & RNG_SR_SEIS) {
      // Noise source error detected
      RNG->SR = ~RNG_SR_SEIS;
      // This error is recoverable by restarting the RNG peripheral
      RNG->CR &= ~RNG_CR_RNGEN;
      RNG->CR |= RNG_CR_RNGEN;
      drv->last_valid = false;
    } else if (sr & RNG_SR_DRDY) {
      // Random number is ready
      new_value = RNG->DR;

      if (RNG->SR & RNG_SR_SEIS) {
        // Noise source error detected after reading the random number,
        // discard it and retry
        continue;
      } else if (!drv->last_valid) {
        // RM0090 section 24.3.1:
        // As required by the FIPS PUB 140-2, the first random number generated
        // after setting the RNGEN bit should not be used, but saved for
        // comparison with the next generated random number. Each subsequent
        // generated random number has to be compared with the previously
        // generated number. The test fails if any two compared numbers are
        // equal (continuous random number generator test).
        drv->last = new_value;
        drv->last_valid = true;
        drv->last_repetitions = 0;
      } else if (new_value == drv->last) {
        // Continuous random number generator test failed
        // To not block indefinitely, we return an error if four consecutive
        // reads repeat the previous value
        ++drv->last_repetitions;
        TSH_CHECK(drv->last_repetitions < 4, TS_EIO);
      } else {
        // Random number is different from the previous one
        drv->last = new_value;
        drv->last_repetitions = 0;
        break;
      }
    }

    TSH_CHECK(elapsed_time <= RNG_DRDY_TIMEOUT, TS_EIO);

    irq_unlock(irq_key);
    elapsed_time += rng_poll_delay();
    irq_key = irq_lock();
  }

  *value = new_value;

cleanup:
  irq_unlock(irq_key);
  TSH_RETURN;
}

// Returns an approximate delay of RNG_POLL_DELAY nanoseconds
static uint32_t rng_poll_delay(void) {
  // Maximum system clock frequency for STM32F4 series is 180 MHz.
  const uint32_t clock_hz = 180000000U;
  const uint32_t cycles_per_iteration = 3U;
  const uint32_t iterations =
      (uint32_t)(((uint64_t)RNG_POLL_DELAY * clock_hz +
                  (uint64_t)cycles_per_iteration * 1000000000U - 1) /
                 ((uint64_t)cycles_per_iteration * 1000000000U));
  uint32_t count = iterations;
  __asm__ volatile(
      "1: subs %0, %0, #1\n"
      "   bne 1b\n"
      : "+r"(count));
  return RNG_POLL_DELAY;
}

#endif  // SECURE_MODE
