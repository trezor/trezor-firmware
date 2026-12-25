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

// SRAM2's ECC flags over a signature (slh_memory_begin, slh_memory_errors in
// slh_sign.h). The signer's session and stack live in SRAM2 in each world
// that signs on the STM32U5 (T3W1 and D002 secmon at 0x300C0000, the T3B1,
// T3T1 and D003 kernels), and the option bytes keep SRAM2's ECC on (SECDED
// per 32-bit word). The hardware corrects a single flipped bit and only
// flags a double one: nothing in the firmware enables RAMCFG's interrupt or
// NMI for SRAM2, so a two-bit laser flip in a WOTS digit, a position or a
// chain value (Wagner et al., ePrint 2025/2096) went into the signature
// unnoticed. Polled here, no RAMCFG setting is written and nothing outlives
// the signature: the flags cleared when it begins, read when it ends. A
// double error refuses the signature and counts a fault; so does a corrected
// single one, whose natural rate is far below one in a signing window and
// which is otherwise a free probe of the attacker's aim. Not covered: T3T2's
// secmon (its RAM is SRAM3, ECC off), three or more bits in one word, and
// registers.

#include <trezor_bsp.h>

#include <sec/slh_sign.h>

void slh_memory_begin(void) {
  // backup_ram_deinit stops RAMCFG's clock; with it stopped the flags read 0.
  __HAL_RCC_RAMCFG_CLK_ENABLE();
  RAMCFG_SRAM2->ICR = RAMCFG_ICR_CSEDC | RAMCFG_ICR_CDED;
}

uint32_t slh_memory_errors(void) {
  __HAL_RCC_RAMCFG_CLK_ENABLE();
  return RAMCFG_SRAM2->ISR & (RAMCFG_ISR_SEDC | RAMCFG_ISR_DED);
}
