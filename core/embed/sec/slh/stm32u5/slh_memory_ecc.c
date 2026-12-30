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

// SRAM2's ECC flags over each of the signer's operations (slh_memory_begin,
// slh_memory_errors and slh_memory_end, called by sec/src/slh_rust.rs: the
// signer's Platform::memory_begin, memory_errors and memory_end). The
// signer's session and
// stack live in SRAM2 in each world that signs on the STM32U5 (T3W1 and D002
// secmon at 0x300C0000, the T3B1, T3T1 and D003 kernels), and the option
// bytes keep SRAM2's ECC on (SECDED per 32-bit word). The hardware corrects
// a single flipped bit and only flags a double one, so a two-bit laser flip
// in a WOTS digit, a position or a chain value (Wagner et al., ePrint
// 2025/2096) went into the signature unnoticed.
//
// The flags update only while their interrupt enables are set: ST's errata
// sheets, "SRAM ECC error flags and addresses are updated only if interrupt
// is enabled" (ES0595 2.2.10 for the STM32U5Fx/5Gx of the Safe 7). With IER
// at its reset value they never rise and a check that only polls ISR sees
// nothing; ST's workaround for polling is SEIE and DEIE set with the RAMCFG
// vector disabled in the NVIC. So a window: SEIE and DEIE set and the flags
// cleared when an operation of the signer starts, read when it ends, IER,
// the vector's pending bit and RAMCFG's clock left as found (ECCNMI is not
// used: it holds until reset). Between the signer's operations nothing is
// seen, and nothing there can clear what a window saw (the session keeps
// it). Inside a window only the signer and secure code run on SRAM2 (the
// non-secure world cannot reach it), so a corrected single error counts
// too: its natural rate is far below one in a window, and uncounted it
// would be a free probe of a laser's aim. Not covered: T3T2's secmon (its
// RAM is SRAM3, ECC off), three or more bits in one word, and registers.
// (docs/core/misc/slh-countermeasures/hardening.md, H5.)

#include <stdbool.h>
#include <stdint.h>

#include <trezor_bsp.h>

void slh_memory_begin(void);
uint32_t slh_memory_errors(void);
uint32_t slh_memory_end(void);

#define FLAGS (RAMCFG_ISR_SEDC | RAMCFG_ISR_DED)

// The state a window found, put back when it closes.
static uint32_t g_ier;
static bool g_clock_was_on;

void slh_memory_begin(void) {
  // backup_ram_deinit stops RAMCFG's clock; with it stopped the flags read 0.
  g_clock_was_on = __HAL_RCC_RAMCFG_IS_CLK_ENABLED();
  __HAL_RCC_RAMCFG_CLK_ENABLE();
  // The interrupt is never taken: its vector stays disabled.
  NVIC_DisableIRQ(RAMCFG_IRQn);
  g_ier = RAMCFG_SRAM2->IER;
  RAMCFG_SRAM2->IER = g_ier | RAMCFG_IER_SEIE | RAMCFG_IER_DEIE;
  RAMCFG_SRAM2->ICR = RAMCFG_ICR_CSEDC | RAMCFG_ICR_CDED;
}

uint32_t slh_memory_errors(void) { return RAMCFG_SRAM2->ISR & FLAGS; }

uint32_t slh_memory_end(void) {
  uint32_t e = RAMCFG_SRAM2->ISR & FLAGS;
  RAMCFG_SRAM2->ICR = RAMCFG_ICR_CSEDC | RAMCFG_ICR_CDED;
  RAMCFG_SRAM2->IER = g_ier;
  NVIC_ClearPendingIRQ(RAMCFG_IRQn);
  if (!g_clock_was_on) __HAL_RCC_RAMCFG_CLK_DISABLE();
  return e;
}
