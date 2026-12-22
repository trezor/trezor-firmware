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

// leanSPHINCS-128 as EIP-8504 specifies it (ethereum/EIPs#12672:
// ethereum/EthLib at c4474ed, Cryptography/Sphincs), on the shared SLH core
// with the Keccak backend: key derivation from a 32-byte seed, 32-byte public
// keys and messages, deterministic 7,740-byte signatures. Inputs of other
// lengths are refused, as the EIP's API does.

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "slh_hash.h"
#include "slh_sign.h"

#define LEANSPHINCS128_SEED_BYTES 32
#define LEANSPHINCS128_PK_BYTES 32
#define LEANSPHINCS128_MSG_BYTES 32
#define LEANSPHINCS128_SIG_BYTES 7740

#if SLH_HAVE_LEANSPHINCS128 && SLH_HASH_KECCAK

// SK.seed = seed, SK.prf = Keccak-256("leanSPHINCS" || seed || 0x01),
// PK.seed = Keccak-256("leanSPHINCS" || seed || 0x00)[:16]; then the tree
// (top_cache: optional output,
// slh_top_cache_bytes(&slh_params_leansphincs128)).
bool leansphincs128_keygen(const uint8_t *seed, size_t seed_len, slh_key *key,
                           uint8_t *top_cache);

// PK.seed || PK.root.
void leansphincs128_pubkey(const slh_key *key,
                           uint8_t pk[LEANSPHINCS128_PK_BYTES]);

// The signature of msg, through slh_sign_checked (mode as there); sig holds
// LEANSPHINCS128_SIG_BYTES. 0 on failure.
size_t leansphincs128_sign(const slh_key *key, const uint8_t *msg,
                           size_t msg_len, const uint8_t *top_cache,
                           slh_sign_mode mode, uint8_t *sig);

#if SLH_HAVE_VERIFY
bool leansphincs128_verify(const uint8_t *pk, size_t pk_len, const uint8_t *msg,
                           size_t msg_len, const uint8_t *sig, size_t sig_len);
#endif

#endif  // SLH_HAVE_LEANSPHINCS128 && SLH_HASH_KECCAK
