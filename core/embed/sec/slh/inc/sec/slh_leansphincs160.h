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

// leanSPHINCS-160 as EIP-8141 pins it (ethereum/lean-sphincs at 27c690a,
// formal/Scheme/Spec.lean), on the shared SLH core with the Keccak backend
// over ADRSc: key derivation from a 32-byte seed for the standard profile
// (2^10 kept top leaves), 40-byte public keys and messages, deterministic
// 6,772-byte signatures. Inputs of other lengths are refused, as the
// specification does.

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "slh_hash.h"
#include "slh_sign.h"

#define LEANSPHINCS160_SEED_BYTES 32
#define LEANSPHINCS160_PK_BYTES 40
#define LEANSPHINCS160_MSG_BYTES 40
#define LEANSPHINCS160_SIG_BYTES 6772

#if SLH_HAVE_LEANSPHINCS160 && SLH_HASH_KECCAK

// PK.seed || SK.prf = SHAKE256("leanSPHINCS" || 0^8 || b || ADRSc(KEYS) ||
// seed, 52), b = 10; SK.seed = seed; then the tree (top_cache: optional
// output, slh_top_cache_bytes(&slh_params_leansphincs160)).
bool leansphincs160_keygen(const uint8_t *seed, size_t seed_len, slh_key *key,
                           uint8_t *top_cache);

// PK.seed || PK.root.
void leansphincs160_pubkey(const slh_key *key,
                           uint8_t pk[LEANSPHINCS160_PK_BYTES]);

// The signature of msg, through slh_sign_checked (mode as there); sig holds
// LEANSPHINCS160_SIG_BYTES. 0 on failure.
size_t leansphincs160_sign(const slh_key *key, const uint8_t *msg,
                           size_t msg_len, const uint8_t *top_cache,
                           slh_sign_mode mode, uint8_t *sig);

#if SLH_HAVE_VERIFY
bool leansphincs160_verify(const uint8_t *pk, size_t pk_len, const uint8_t *msg,
                           size_t msg_len, const uint8_t *sig, size_t sig_len);
#endif

#endif  // SLH_HAVE_LEANSPHINCS160 && SLH_HASH_KECCAK
