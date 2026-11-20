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
#include <sys/logging.h>
#include <sys/rng.h>

LOG_DECLARE(rng)

typedef struct {
  bool initialized;
} rng_driver_t;

static rng_driver_t g_rng_driver = {
    .initialized = false,
};

// Approximate delay of rng_poll_delay() in nanoseconds
#define RNG_POLL_DELAY 250  // ns

// In the current setup (AHB clock at 160 MHz, RNG clock at 48 MHz) the
// noise source is the limiting stage, so the RNG delivers a set of four
// 32-bit random numbers every 128 x N RNG clock cycles, where N is the
// number of conditioning loops (RM0456 48.5).
// STM32U585: N=2, undivided 48 MHz clock -> 256 cycles ~ 5.3us.
// STM32U5G9: N=4, clock divided to 24 MHz (CLKDIV=1) -> 512 cycles ~ 21us.
// We use 100us as a safe timeout for polling the RNG data ready flag.
#define RNG_DRDY_TIMEOUT 100000  // ns

// Maximum startup time for the RNG peripheral
// Startup consists of the noise-source warm-up with startup health tests,
// followed by the conditioning key generation (RM0456 Table 463). In the
// current setup the formulas give ~24us on STM32U585 (CLKDIV=0, N=2) and
// ~51us on STM32U5G9 (CLKDIV=1, N=4).
#define RNG_STARTUP_TIMEOUT 500000  // ns

// NIST-compliant RNG configuration (AN4230). The values are device-specific
// and match the RNG_*_NIST_VALUE macros from the CMSIS device headers
// v1.4.2 (the vendored v1.3.1 headers don't define them yet).
#if defined(STM32U585xx)
#define RNG_CR_NIST_VALUE 0x00F00D00
#define RNG_HTCR_NIST_VALUE 0xA2B0
#define RNG_NSCR_NIST_VALUE 0x17CBB
#elif defined(STM32U5A5xx)
#define RNG_CR_NIST_VALUE 0x00F11F00
#define RNG_HTCR_NIST_VALUE 0x92F3
#define RNG_NSCR_NIST_VALUE 0x1609
#elif defined(STM32U5G9xx)
#define RNG_CR_NIST_VALUE 0x00F11F00
#define RNG_HTCR_NIST_VALUE 0xA715
#define RNG_NSCR_NIST_VALUE 0x9049
#else
#error "NIST RNG configuration not defined for this MCU"
#endif

// forward declarations
static uint32_t rng_poll_delay(void);

ts_t rng_init(void) {
  TSH_DECLARE;
  ts_t status;

  rng_driver_t* drv = &g_rng_driver;

  if (drv->initialized) {
    return TS_OK;
  }

  // Reset the RNG peripheral
  __HAL_RCC_RNG_FORCE_RESET();
  __HAL_RCC_RNG_RELEASE_RESET();
  __HAL_RCC_RNG_CLK_ENABLE();

  // Expects rng_clk = 48MHz
  // Clock error detection enabled
  // Noise source error detection enabled
  // Auto reset after noise source error enabled

  // Apply the NIST-compliant configuration. Configuration bits are taken
  // into account only when written in the same access that sets CONDRST.
  // HTCR and NSCR are writable only while CONDRST is set.
  RNG->CR = RNG_CR_NIST_VALUE | RNG_CR_CONDRST;
  RNG->HTCR = RNG_HTCR_NIST_VALUE;
  // The RESERVED field is the NSCR register, which the vendored CMSIS
  // v1.3.1 headers don't define yet. It is not declared volatile, so cast
  // to keep the write ordered between the CR accesses.
  *(volatile uint32_t*)&RNG->RESERVED = RNG_NSCR_NIST_VALUE;
  RNG->CR &= ~RNG_CR_CONDRST;

  // CONDRST goes back to 0 after ~ 2 AHB + 2 RNG clock cycles.
  // Any timeout is not necessary.
  while (RNG->CR & RNG_CR_CONDRST);

  // Enable RNG peripheral
  RNG->CR |= RNG_CR_RNGEN;

  // Wait until healthcheck and conditioning is complete
  uint32_t elapsed_time = 0;
  while ((RNG->SR & RNG_SR_DRDY) == 0) {
    TSH_CHECK(elapsed_time <= RNG_STARTUP_TIMEOUT, TS_EIO);
    elapsed_time += rng_poll_delay();
  }

  LOG_DBG("Estimated startup time: %lu ns", elapsed_time);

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

  *value = 0;

  uint32_t new_value = 0;
  uint32_t elapsed_time = 0;
  uint32_t timeout = RNG_DRDY_TIMEOUT;

  irq_key_t irq_key = irq_lock();

  TSH_CHECK(drv->initialized, TS_ENOINIT);

  for (;;) {
    uint32_t sr = RNG->SR;

    if (sr & RNG_SR_CEIS) {
      // Clock error detected
      RNG->SR = ~RNG_SR_CEIS;
      // CEIS may be a leftover from a past transient clock
      // interruption (e.g. PLL reconfiguration)
      // Fail only if the clock error persists.
      if (RNG->SR & RNG_SR_CECS) {
        // RNG is no longer able to generate random numbers correctly
        TSH_RAISE(TS_EIO);
      }
    } else if (sr & RNG_SR_SEIS) {
      // Noise source error detected => read value is invalid
      // Auto reset will handle the error, just clear the flag and retry
      RNG->SR = ~RNG_SR_SEIS;
      // Increase the timeout to allow for conditioning reset to complete
      timeout = RNG_STARTUP_TIMEOUT;
    } else if (sr & RNG_SR_DRDY) {
      // Random number is ready
      new_value = RNG->DR;

      if (RNG->SR & RNG_SR_SEIS) {
        // Noise source error detected after reading the random number,
        // discard it and retry
        continue;
      } else if (new_value == 0) {
        // RM0456 48.3.5: Zero values should be discarded
      } else {
        // Valid random number obtained
        break;
      }
    }

    TSH_CHECK(elapsed_time <= timeout, TS_EIO);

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
  // Maximum system clock frequency for STM32U5 series is 160 MHz.
  const uint32_t clock_hz = 160000000U;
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
