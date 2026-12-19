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

// Bonsai, ZIP 274 (zcash/zips zip-0274.md; reference valargroup/bonsai,
// ZPQ-B2SB-160), on the shared SLH core: key derivation from the 40-byte
// secret K and the public seed S, the message with its context (M'), and
// signing and verification by slh_params_bonsai (regular key) or
// slh_params_bonsai_custody (high-volume key), whose SLH_MSG_ZIP274 makes
// the core use the ZIP's randomizer, digest, digit hash and derived
// siblings. Needs the BLAKE2 backend (slh_hash_blake2): F and H are
// BLAKE2s, T BLAKE2b.

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "slh_hash.h"
#include "slh_sign.h"

#define BONSAI_N 20
#define BONSAI_SECRET_BYTES 40
#define BONSAI_PK_BYTES 40
#define BONSAI_SIG_BYTES 7812
#define BONSAI_MAX_CTX 255

typedef enum {
  BONSAI_REGULAR = 0,  // pruned trees (7/7/9 of 8/8/16 kept), 2^21 budget
  BONSAI_CUSTODY = 1,  // every tree in full, 2^28 budget
} bonsai_mode;

#if SLH_HAVE_BONSAI && SLH_HASH_BLAKE2

// The parameter set of a mode.
const slh_params *bonsai_params(bonsai_mode mode);

// SK.seed and SK.prf from K (BLAKE2b keyed with K over mode || role ||
// paramHash), S as given; then the tree (top_cache: optional output,
// slh_top_cache_bytes(bonsai_params(mode))). False for an unknown mode.
bool bonsai_keygen(const uint8_t secret[BONSAI_SECRET_BYTES],
                   const uint8_t pk_seed[BONSAI_N], bonsai_mode mode,
                   slh_key *key, uint8_t *top_cache);

void bonsai_pubkey(const slh_key *key, uint8_t pk[BONSAI_PK_BYTES]);

// The signature of msg under ctx (at most 255 bytes), deterministic, through
// slh_sign_checked (mode as there); sig holds BONSAI_SIG_BYTES. 0 on failure.
size_t bonsai_sign(bonsai_mode mode, const slh_key *key, const uint8_t *msg,
                   size_t msg_len, const uint8_t *ctx, size_t ctx_len,
                   const uint8_t *top_cache, slh_sign_mode smode, uint8_t *sig);

#if SLH_HAVE_VERIFY
// Verification as ZIP 274 specifies it: any position and any valid counter.
bool bonsai_verify(const uint8_t *pk, size_t pk_len, const uint8_t *msg,
                   size_t msg_len, const uint8_t *ctx, size_t ctx_len,
                   const uint8_t *sig, size_t sig_len);
#endif

#endif  // SLH_HAVE_BONSAI && SLH_HASH_BLAKE2
