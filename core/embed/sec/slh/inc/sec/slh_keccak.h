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

#pragma once

#include <stdbool.h>
#include <stdint.h>

// Keccak-f[1600] on 25 little-endian lanes, for the Rust signer
// (rust/trezor-slh, `extern-keccak`: its SHAKE and Keccak-256 backends run
// on the image's permutation, SLH_RUST_EXTERN=1). Which one: slh_keccak.c.
void slh_keccak_f1600(uint64_t s[25]);

// Benchmark builds (SLH_KECCAK_RUNTIME=1): the permutation slh_keccak_f1600
// runs, where the build has it (false: not built, nothing changed).
typedef enum {
  SLH_KECCAK_IMPL_DEFAULT = 0,
  SLH_KECCAK_IMPL_TC = 1,     // trezor-crypto
  SLH_KECCAK_IMPL_MLDSA = 2,  // mldsa-native's C
  SLH_KECCAK_IMPL_XKCP = 3,   // XKCP's ARMv7-M assembly
  SLH_KECCAK_IMPL_ETH = 4,    // hardware-wallet-benchmark's Thumb-2
} slh_keccak_impl;
bool slh_keccak_select(slh_keccak_impl impl);
