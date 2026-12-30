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

// The Keccak-f[1600] the Rust signer's Keccak backends run on
// (slh_keccak_f1600, slh_keccak.h), each implementation where the build has
// it: trezor-crypto's (always), mldsa-native's C (SLH_KECCAK_HAVE_MLDSA:
// linked for ML-DSA, or compiled alone), XKCP's ARMv7-M assembly
// (SLH_KECCAK_HAVE_XKCP, xkcp/) and hardware-wallet-benchmark's Thumb-2
// (SLH_KECCAK_HAVE_ETH, eth/: fetched, not in the repository). A build signs
// on one of them: mldsa-native's by default (SLH_KECCAK_PERM_MLDSA, set by
// build.rs: the fastest on the Safe 7), else the one a define names
// (SLH_KECCAK_ETH, _XKCP; SLH_KECCAK_MLDSA=0: trezor-crypto's); with
// SLH_KECCAK_RUNTIME=1 (benchmark builds) on the one slh_keccak_select
// picks, through a pointer: one indirect call per permutation of 12,000 to
// 20,000 instructions. A build without it uses one of the wrappers below
// (the others: unused).

#include <sec/slh_keccak.h>

#include "sha3.h"

__attribute__((unused)) static void perm_tc(uint64_t s[25]) { keccak_f1600(s); }

#if SLH_KECCAK_HAVE_MLDSA
// mldsa-native's state is 25 little-endian lanes, the same as ours.
void mldsa_keccakf1600_permute(uint64_t *state);
__attribute__((unused)) static void perm_mldsa(uint64_t s[25]) {
  mldsa_keccakf1600_permute(s);
}
#endif

#if SLH_KECCAK_HAVE_XKCP
void slh_keccak_xkcp_f1600(uint64_t s[25]);  // slh_keccak_xkcp.c
__attribute__((unused)) static void perm_xkcp(uint64_t s[25]) {
  slh_keccak_xkcp_f1600(s);
}
#endif

#if SLH_KECCAK_HAVE_ETH
// Its state is bit-interleaved on the device, so each permutation converts
// the 25 lanes in and out.
#include "eth/eth_names.h"
// After the renames, so its declarations take the eth_ names.
#include "eth/keccak.h"

__attribute__((unused)) static void perm_eth(uint64_t s[25]) {
  static bool ready = false;
  if (!ready) {
    keccak_setup();  // the round constants to RAM
    ready = true;
  }
  uint32_t e[50] = {0};
  keccak_absorb(e, (const uint32_t *)s, 50);
  keccak_permute(e);
  keccak_squeeze((uint32_t *)s, e, 50);
}
#endif

#if SLH_KECCAK_ETH && SLH_KECCAK_HAVE_ETH
#define PERM_DEFAULT perm_eth
#elif SLH_KECCAK_XKCP && SLH_KECCAK_HAVE_XKCP
#define PERM_DEFAULT perm_xkcp
#elif SLH_KECCAK_PERM_MLDSA && SLH_KECCAK_HAVE_MLDSA
#define PERM_DEFAULT perm_mldsa
#else
#define PERM_DEFAULT perm_tc
#endif

#if SLH_KECCAK_RUNTIME
static void (*g_perm)(uint64_t s[25]) = PERM_DEFAULT;

bool slh_keccak_select(slh_keccak_impl impl) {
  switch (impl) {
    case SLH_KECCAK_IMPL_DEFAULT:
      g_perm = PERM_DEFAULT;
      return true;
    case SLH_KECCAK_IMPL_TC:
      g_perm = perm_tc;
      return true;
#if SLH_KECCAK_HAVE_MLDSA
    case SLH_KECCAK_IMPL_MLDSA:
      g_perm = perm_mldsa;
      return true;
#endif
#if SLH_KECCAK_HAVE_XKCP
    case SLH_KECCAK_IMPL_XKCP:
      g_perm = perm_xkcp;
      return true;
#endif
#if SLH_KECCAK_HAVE_ETH
    case SLH_KECCAK_IMPL_ETH:
      g_perm = perm_eth;
      return true;
#endif
    default:
      return false;
  }
}

void slh_keccak_f1600(uint64_t s[25]) { g_perm(s); }
#else
void slh_keccak_f1600(uint64_t s[25]) { PERM_DEFAULT(s); }
#endif
