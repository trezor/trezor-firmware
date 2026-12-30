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

// Internals shared by the signer's modules: slh_params.c (parameter sets),
// slh_msg.c (message hashing), slh_sign.c (trees, WOTS, FORS, one-call
// keygen, signing and verification) and slh_steps.c (signing and keygen in
// steps, the redundant computation and its hardening). slh_signer.c builds
// them as one translation unit, so the internals stay static and the
// compiler inlines across modules as within one.

#pragma once

#include <string.h>

#include <sec/slh_sign.h>

#include "hmac.h"
#include "memzero.h"
#include "sha2.h"
#include "slh_hash_internal.h"
#if SLH_HAVE_BONSAI
#include "blake2b.h"
#include "blake2s.h"
#endif

// Address types beyond FIPS 205: leanSPHINCS's (7, 8; 9 is its key
// derivation, slh_leansphincs160.c), then the message
// hashes of a Keccak or BLAKE2 backend outside ZIP 274 and the EIPs.
#define ADRS_WOTSC_ENCODE 7
#define ADRS_SURROGATE 8  // pruned levels: word 3 = the level (non-bulk)
#define ADRS_MSG_DIGEST 10
#define ADRS_MSG_RANDOM 11

#define WOTSC_MAX_TRIES (1u << 20)
#define R_MAX_TRIES (1u << 16)  // grinding R: pruned layers

// The features only some sets use, as constants where no built set needs
// them (slh_config.h), so their code drops out.
#define WOTSC_SUM(p) (SLH_HAVE_WOTSC ? (p)->wotsc_sum : 0)
#define WOTSC_ZERO(p) (SLH_HAVE_WOTSC ? (p)->wotsc_zero : 0)
// The first-counter scan of the signer's final verification (slh_config.h).
#define WOTSC_FIRST (SLH_WOTSC_FIRST && SLH_HAVE_VERIFY && SLH_HAVE_WOTSC)
#define BULK(p) (SLH_HAVE_BULK && (p)->wots.bulk)
// Chains of one WOTS key: 64 (WOTS+C sets), more where the profile allows
// (SLH-DSA-*-128-24: 68).
#define WOTS_MAX_LEN (SLH_MAX_WOTS_LEN > 64 ? SLH_MAX_WOTS_LEN : 64)

static inline unsigned log2_w(const slh_params *p) {
  return p->wots.w == 4 ? 2 : p->wots.w == 8 ? 3 : 4;
}

// Reads count bits from bit offset start, most significant bit first.
static inline uint64_t bits(const uint8_t *data, size_t start, unsigned count) {
  uint64_t v = 0;
  for (unsigned i = 0; i < count; i++) {
    size_t b = start + i;
    v = (v << 1) | ((data[b / 8] >> (7 - b % 8)) & 1);
  }
  return v;
}

// n-byte copy; the usual sizes become fixed-size loads and stores, where a
// variable-length memcpy is a library call under -ffreestanding.
static inline void ncpy(uint8_t *d, const uint8_t *s, size_t n) {
  if (n == 16) {
    __builtin_memcpy(d, s, 16);
#if SLH_MAX_N >= 20
  } else if (n == 20) {
    __builtin_memcpy(d, s, 20);
#endif
  } else {
    memcpy(d, s, n);
  }
}

static inline size_t wots_sig_bytes(const slh_params *p) {
  return (WOTSC_SUM(p) ? 4 : 0) + (size_t)p->wots.len * p->n;
}

static inline size_t fts_sig_bytes(const slh_params *p) {
  return (size_t)p->k * (p->a + 1) * p->n;
}

static inline unsigned total_height(const slh_params *p) {
  unsigned h = 0;
  for (unsigned j = 0; j < p->d; j++) h += p->height[j];
  return h;
}

// Digest layout as FIPS 205: few-time indices, then the tree and leaf
// index of the bottom layer.
static inline size_t fts_digest_bytes(const slh_params *p) {
  return (p->k * p->a + 7u) / 8;
}

static inline size_t digest_bytes(const slh_params *p) {
  unsigned tree_bits = total_height(p) - p->height[0];
  return fts_digest_bytes(p) + (tree_bits + 7) / 8 + (p->height[0] + 7) / 8;
}

#define MAX_DIGEST SLH_SIGN_MAX_DIGEST

// Bytes of SK.seed and SK.prf.
static inline size_t sk_len(const slh_params *p) {
  return p->sk_len ? p->sk_len : p->n;
}

// ---------------------------------------------------------------------------
// slh_params.c
// ---------------------------------------------------------------------------

// A hash context with the key's seeds; false where the backend cannot take
// the set (n, or an SK.seed longer than n).
static bool key_ctx(slh_hash_ctx *hc, const slh_params *p,
                    const slh_hash_vt *vt, const slh_key *key);

// ---------------------------------------------------------------------------
// slh_msg.c: message hashing
// ---------------------------------------------------------------------------

// R = PRF_msg(SK.prf, opt_rand, M) and the digest H_msg(R, PK, M), m bytes;
// M is the prefix and then the message of mv.
static void prf_msg(const slh_params *p, const slh_hash_ctx *hc,
                    const slh_key *key, const uint8_t *opt_rand,
                    const slh_msgv *mv, uint8_t *r);
static void h_msg(const slh_params *p, const slh_hash_ctx *hc, const uint8_t *r,
                  const uint8_t *pk_root, const slh_msgv *mv, uint8_t *out,
                  size_t m);

static inline bool zip274(const slh_params *p) {
  return SLH_HAVE_BONSAI && p->msg_mode == SLH_MSG_ZIP274;
}

#if SLH_HAVE_BONSAI
// ZIP 274: randomizer candidates, derived siblings of pruned levels, and
// the WOTS+C digit hash G = BLAKE2s^WOT(S || A || V || c), whose first
// block is kept between counters with the same upper 24 bits.
typedef struct {
  blake2s_state base;  // after S || A || V || c[0..2] || c[2]
  uint32_t upper;      // c >> 8 that base holds; UINT32_MAX: none yet
  uint8_t block[63];   // S || A || V (n = 20: 62 bytes)
  uint8_t prefix;
} zip_digits;

static void zip_rnd_begin(blake2b_state *b, const slh_hash_ctx *hc,
                          const uint8_t *sk_prf, const slh_msgv *mv);
static void zip_rnd(const blake2b_state *base, uint32_t c, uint8_t *r,
                    size_t n);
static void zip_sibling(const slh_hash_ctx *hc, unsigned layer, uint64_t tree,
                        unsigned z, uint8_t *out);
static void zip_sibling_adrs(const slh_hash_ctx *hc, const slh_adrs *a,
                             uint8_t *out);
static void zip_digits_init(zip_digits *z, const slh_hash_ctx *hc,
                            unsigned layer, uint64_t tree, uint32_t leaf,
                            const uint8_t *v);
static void zip_digit_hash(zip_digits *z, uint32_t c, uint8_t g[32]);
#endif

// ---------------------------------------------------------------------------
// slh_sign.c: randomness, trees, WOTS, FORS, positions, keygen, verify
// ---------------------------------------------------------------------------

// The hardware RNG for nonces, shuffles and random delays.
#define SLH_SHUFFLE_ANY                                          \
  (SLH_SHUFFLE_FORS || SLH_SHUFFLE_WOTS || SLH_SHUFFLE_LEAVES || \
   SLH_SHUFFLE_CHAINS || SLH_SHUFFLE_SUBTREES)
#if SLH_RANDOM_DELAYS || (SLH_HAVE_REDUNDANT && SLH_HARDEN_INFECT) || \
    SLH_SHUFFLE_ANY || SLH_MASK_OUTPUT
#define SLH_NEED_RNG 1
static uint32_t slh_rand32(void);
#endif
#if SLH_SHUFFLE_ANY
// A fresh random order of 0 .. n - 1; false on a faulted draw.
static bool shuffle(uint8_t *perm, unsigned n);
#endif
#if SLH_RANDOM_DELAYS
// 0 .. 2^k - 1 dummy F calls.
static void jitter(const slh_hash_ctx *hc, unsigned k);
#define JITTER(hc, k) jitter(hc, k)
#else
#define JITTER(hc, k) ((void)0)
#endif

// Trees: the leaf at idx into out; H of a pair; the root of 2^height
// leaves, with the auth path of auth_leaf when auth is set.
typedef void (*leaf_fn)(void *ctx, uint32_t idx, uint8_t *out);
static void tree_node(const slh_hash_ctx *hc, uint8_t *out, const uint8_t *pair,
                      slh_adrs *adrs, unsigned level, uint32_t offset,
                      uint32_t idx);
static void tree_build(const slh_hash_ctx *hc, uint8_t *root, unsigned height,
                       slh_adrs *adrs, uint32_t offset, leaf_fn leaf,
                       void *lctx, uint8_t *auth, uint32_t auth_leaf);
// Layer j's root over the kept leaves (pruned levels on top), its auth path
// of leaf; the top layer's leaves from or into the cache. sign: in the
// shuffled orders (SLH_SHUFFLE_LEAVES, SLH_SHUFFLE_CHAINS). False on a
// faulted order (counted).
static bool layer_root(const slh_params *p, const slh_hash_ctx *hc, unsigned j,
                       uint64_t tree, uint32_t leaf, uint8_t *auth,
                       uint8_t *root, uint8_t *cache_out,
                       const uint8_t *cache_in, bool sign);
static bool prune_up(const slh_params *p, const slh_hash_ctx *hc, unsigned j,
                     uint64_t tree, uint8_t *root, uint8_t *auth);

// WOTS: the chain lengths for msg (WOTS+C: grinding the counter into ctr),
// one chain (the part-by-part modes), a whole signature.
static bool wots_digits(const slh_params *p, const slh_hash_ctx *hc,
                        unsigned layer, uint64_t tree, uint32_t keypair,
                        const uint8_t *msg, uint8_t *ctr, uint8_t *digits);
#if SLH_HAVE_REDUNDANT && (SLH_REDUNDANT_PER_STEP || SLH_WHOLE_PASS1_HASH)
static void wots_chain(const slh_params *p, const slh_hash_ctx *hc,
                       unsigned layer, uint64_t tree, uint32_t keypair,
                       unsigned i, uint8_t digit, uint8_t *out);
#endif
static bool wots_sign(const slh_params *p, const slh_hash_ctx *hc,
                      unsigned layer, uint64_t tree, uint32_t keypair,
                      const uint8_t *msg, uint8_t *sig);

// FORS: a tree's leaves through tree_build (or the backend's slot).
typedef struct {
  const slh_hash_ctx *hc;
  uint32_t offset;
  slh_adrs prf;   // FORS_PRF address of this tree's key pair
  slh_adrs leaf;  // FORS_TREE address of the same
  // Bulk secrets: one stream per tree, read in leaf order; the secret of
  // leaf `want` is copied to sk_out for the signature.
  bool bulk;
  uint32_t want;
  uint8_t *sk_out;
  slh_stream ps;
} fts_leaf_ctx;

static void fts_adrs(const slh_hash_ctx *hc, slh_adrs *a, uint32_t type,
                     uint64_t tree, uint32_t keypair);
static bool fts_bulk(const slh_params *p, const slh_hash_ctx *hc);
static void fts_secret(const slh_hash_ctx *hc, uint64_t tree, uint32_t keypair,
                       uint32_t idx, uint8_t *out);
static void fts_leaf_init(fts_leaf_ctx *f, const slh_hash_ctx *hc,
                          uint64_t tree, uint32_t keypair, uint32_t offset,
                          bool bulk);
static void fts_leaf(void *ctx, uint32_t idx, uint8_t *out);
static bool fts_tree_slot(const slh_hash_ctx *hc, uint8_t *root,
                          unsigned height, uint64_t tree, uint32_t keypair,
                          uint32_t offset, bool bulk, uint8_t *auth,
                          uint32_t auth_leaf, uint8_t *sk_out);
#if SLH_SHUFFLE_SUBTREES
// The FORS tree of 2^height leaves from offset (its key pair's), its
// subtrees in a random order (SLH_SHUFFLE_SUBTREES), with the path of leaf
// `leaf` of it into auth. Not for bulk secrets. False on a faulted order or
// a level that differs when hashed again (counted).
static bool fts_tree_shuffled(const slh_hash_ctx *hc, uint8_t *root,
                              unsigned height, uint64_t tree, uint32_t keypair,
                              uint32_t offset, uint8_t *auth, uint32_t leaf);
#endif

// Each layer's tree and leaf from the digest; whether they are all kept
// (pruned sets grind R until they are).
typedef struct {
  uint64_t tree[SLH_MAX_D];
  uint32_t leaf[SLH_MAX_D];
} positions;

static void parse_positions(const slh_params *p, const uint8_t *digest,
                            positions *pos);
static bool in_kept(const slh_params *p, const positions *pos);

static bool keygen_key(const slh_params *p, const slh_hash_vt *vt, slh_key *key,
                       slh_hash_ctx *ctx, const uint8_t *seed);
#if SLH_HAVE_VERIFY
// The final verification of a masked release reads the signature through
// the keystream (SLH_MASK_OUTPUT): key, and a buffer for one part at a time.
typedef struct {
  const uint8_t *key;
  uint8_t *buf;
} slh_unmask;
static bool verify_root(const slh_params *p, const slh_hash_vt *vt,
                        const uint8_t *pk_seed, const uint8_t *pk_root,
                        const slh_msgv *mv, const uint8_t *sig, size_t sig_len,
                        uint8_t root[SLH_MAX_N], const slh_unmask *um,
                        bool first);
#if SLH_MASK_OUTPUT
static void mask_xor(const uint8_t key[32], size_t off, uint8_t *dst,
                     const uint8_t *src, size_t len, uint8_t poison);
static void mask_key(uint8_t out[32], const uint8_t base[32], const uint8_t *x,
                     size_t xlen, uint32_t e);
#endif
static bool verify_body(const slh_params *p, const slh_hash_vt *vt,
                        const uint8_t *pk_seed, const uint8_t *pk_root,
                        const slh_msgv *mv, const uint8_t *sig, size_t sig_len);
#endif
