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

// SHRINCS (BIP 363 v0.2.0, bitcoin/bips#2407 at 0e04c85: bip-0363.md and
// bip-0363/impl/shrincs.py) on the shared SLH core, its stateless path
// only: the SLH-DSA fallback (slh_params_shrincs). The framework neither
// signs with the stateful FXMSS tree of WOTS+C keys nor accepts its
// signatures; keygen still computes that tree's root, which the public key
// carries and the stateless path binds, so keys are the BIP's. SHA-256
// backends only.

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "slh_hash.h"
#include "slh_sign.h"

#define SHRINCS_N 16
#define SHRINCS_FXMSS_HEIGHT 255
#define SHRINCS_SHAPE_UNBALANCED 0
#define SHRINCS_SHAPE_BALANCED 1
#define SHRINCS_BXMSS_MAX_DEPTH 32
// The deepest balanced tree keygen computes: 2^depth WOTS+C keys, so the
// BIP's limit is out of reach. 8 is 256 keys, as many as the deepest
// unbalanced tree (depth 255) needs.
#ifndef SHRINCS_BXMSS_AFFORDABLE_DEPTH
#define SHRINCS_BXMSS_AFFORDABLE_DEPTH 8
#endif
_Static_assert(SHRINCS_BXMSS_AFFORDABLE_DEPTH <= SHRINCS_BXMSS_MAX_DEPTH,
               "within the BIP's limit");
#define SHRINCS_SECKEY_BYTES 82
#define SHRINCS_PUBKEY_BYTES 48
#define SHRINCS_WOTS_C_CHAINS 32
// indicator + SLH-DSA signature (n 16, h 45, d 5, FORS k 10 a 13)
#define SHRINCS_SL_SIG_BYTES (1 + 16 + 16 * 10 * 14 + 5 * (35 + 9) * 16)
#if SLH_HAVE_SHRINCS
_Static_assert(SHRINCS_SL_SIG_BYTES <= SLH_MAX_SIG_BYTES,
               "SLH_MAX_SIG_BYTES holds a SHRINCS signature");
#endif

// The 82-byte SHRINCS secret key, parsed.
typedef struct {
  uint8_t sk_seed[16];
  uint8_t sk_prf[16];
  uint8_t pk_seed[16];
  uint8_t sl_root[16];
  uint8_t shape;
  uint8_t depth;
  uint8_t sf_root[16];
} shrincs_key;

void shrincs_key_parse(shrincs_key *key, const uint8_t sk[82]);
void shrincs_key_serialize(const shrincs_key *key, uint8_t sk[82]);
void shrincs_pubkey(const shrincs_key *key, uint8_t pk[48]);

// seed: sk_seed || sk_prf || pk_seed. False for an invalid structure or a
// balanced one deeper than SHRINCS_BXMSS_AFFORDABLE_DEPTH.
// sl_top_cache (slh_top_cache_bytes(&slh_params_shrincs)) is an optional
// output. The stateful tree's root costs one WOTS+C key per leaf it needs
// (unbalanced of depth d: d + 1; balanced: 2^d).
bool shrincs_keygen(const slh_hash_vt *vt, const uint8_t seed[48],
                    uint8_t shape, uint8_t depth, shrincs_key *key,
                    uint8_t *sl_top_cache);

// Stateless signature through slh_sign_checked: opt_rand NULL for the
// deterministic variant; top_cache and mode as there. msg of any length up
// to BIP 363's cap (2^61 - 384 bytes), hashed in place; ctx at most 255.
size_t shrincs_sign_stateless(const slh_hash_vt *vt, const shrincs_key *key,
                              const uint8_t *msg, size_t msg_len,
                              const uint8_t *ctx, size_t ctx_len,
                              const uint8_t *opt_rand, const uint8_t *top_cache,
                              slh_sign_mode mode, uint8_t *sig);

#if SLH_HAVE_VERIFY
// A stateless signature only: a stateful one (any other indicator) is
// refused.
bool shrincs_verify(const slh_hash_vt *vt, const uint8_t pk[48],
                    const uint8_t *msg, size_t msg_len, const uint8_t *ctx,
                    size_t ctx_len, const uint8_t *sig, size_t sig_len);
#endif
