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

// SHRINCS (github.com/SHRINCS/shrincs-bip, SHRINCS.md and impl/shrincs.py
// at 4a01ad5) on the shared SLH core: a stateful FXMSS tree of WOTS+C keys
// and a stateless SLH-DSA fallback (slh_params_shrincs). SHA-256 backends
// only (sha2, sha2-opt, sha2-hw-seed-replay-236c, sha2-hw-ctx).

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "slh_hash.h"
#include "slh_sign.h"

#define SHRINCS_N 16
#define SHRINCS_FXMSS_HEIGHT 255
#define SHRINCS_SHAPE_UNBALANCED 0
#define SHRINCS_SHAPE_BALANCED 1
#define SHRINCS_BXMSS_MAX_DEPTH 64
#define SHRINCS_SECKEY_BYTES 82
#define SHRINCS_PUBKEY_BYTES 48
#define SHRINCS_WOTS_C_CHAINS 32
// indicator + SLH-DSA signature (n 16, h 45, d 5, FORS k 10 a 13)
#define SHRINCS_SL_SIG_BYTES (1 + 16 + 16 * 10 * 14 + 5 * (35 + 9) * 16)
// indicator + R + index (up to 8 B) + counter + chains + path
#define SHRINCS_SF_SIG_MAX_BYTES \
  (1 + 16 + 8 + 2 + SHRINCS_WOTS_C_CHAINS * 16 + 16 * SHRINCS_FXMSS_HEIGHT)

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

// Optional cache of the stateful tree, filled by keygen. With it a
// stateful signature computes only its own WOTS+C key; without it, every
// other leaf of the tree (an unbalanced tree of depth 31: 31 WOTS+C keys).
//   unbalanced: spine[j] the left node at depth j (0..depth), right[j] the
//     right leaf at depth j (1..depth); 2 * (depth + 1) * 16 B.
//   balanced: leaves[i], 2^depth * 16 B.
typedef struct {
  uint8_t (*spine)[16];
  uint8_t (*right)[16];
  uint8_t (*leaves)[16];
} shrincs_sf_cache;

size_t shrincs_sf_cache_bytes(uint8_t shape, uint8_t depth);

// Durable state: reserve(ctx, next) must commit "counters below next are
// used" to storage the signer cannot roll back before it returns true.
// Signing calls it before any secret-dependent work (store-then-sign); a
// leaf whose signature then fails is burned, never retried.
typedef struct {
  bool (*reserve)(void *ctx, uint64_t next);
  void *ctx;
} shrincs_state;

void shrincs_key_parse(shrincs_key *key, const uint8_t sk[82]);
void shrincs_key_serialize(const shrincs_key *key, uint8_t sk[82]);
void shrincs_pubkey(const shrincs_key *key, uint8_t pk[48]);

// seed: sk_seed || sk_prf || pk_seed. False for an invalid structure.
// sl_top_cache (slh_top_cache_bytes(&slh_params_shrincs)) and sf_cache are
// optional outputs.
bool shrincs_keygen(const slh_hash_vt *vt, const uint8_t seed[48],
                    uint8_t shape, uint8_t depth, shrincs_key *key,
                    uint8_t *sl_top_cache, const shrincs_sf_cache *sf_cache);

// Leaf of the stateful tree for counter ctr; false once the tree is used up.
bool shrincs_sf_leaf_select(uint8_t shape, uint8_t depth, uint64_t ctr,
                            uint64_t *leaf_index, uint8_t *leaf_height);

// Stateful signature with counter ctr. Calls state->reserve(ctr + 1)
// first (state may be NULL for tests). verify recomputes sf_root from the
// signature before release. Returns the length, 0 on failure (out of
// leaves, reserve failed, or the check failed: the leaf is then burned).
size_t shrincs_sign_stateful(const slh_hash_vt *vt, const shrincs_key *key,
                             uint64_t ctr, const shrincs_state *state,
                             const uint8_t *msg, size_t msg_len,
                             const uint8_t *ctx, size_t ctx_len,
                             const shrincs_sf_cache *cache, bool verify,
                             uint8_t *sig);

// Stateless signature through slh_sign_checked: opt_rand NULL for the
// deterministic variant; top_cache and mode as there.
size_t shrincs_sign_stateless(const slh_hash_vt *vt, const shrincs_key *key,
                              const uint8_t *msg, size_t msg_len,
                              const uint8_t *ctx, size_t ctx_len,
                              const uint8_t *opt_rand, const uint8_t *top_cache,
                              slh_sign_mode mode, uint8_t *sig);

bool shrincs_verify(const slh_hash_vt *vt, const uint8_t pk[48],
                    const uint8_t *msg, size_t msg_len, const uint8_t *ctx,
                    size_t ctx_len, const uint8_t *sig, size_t sig_len);
