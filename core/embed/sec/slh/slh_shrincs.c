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

// SHRINCS on the shared SLH core; see slh_shrincs.h. Function names and
// steps follow the BIP's reference implementation (impl/shrincs.py).

#include <string.h>

#include <sec/slh_shrincs.h>

#include "hmac.h"
#include "memzero.h"
#include "sha2.h"

// Left out with the fallback (SLH_HAVE_SHRINCS=0, a build for another set).
#if SLH_HAVE_SHRINCS

#define N SHRINCS_N
#define FX_H SHRINCS_FXMSS_HEIGHT
#define WC_LEN SHRINCS_WOTS_C_CHAINS
#define WC_W 16
// ceil(((32 - 1) * 15 + 16 - 2^(4 * 32 - 128)) / 2)
#define WC_SUM 240
#define FX_INDEX_BITS 64

// Stateful address types (SHRINCS.md, "Addresses").
#define SF_WOTS_C_HASH 16
#define SF_WOTS_C_PK 17
#define SF_FXMSS_TREE 18
#define SF_WOTS_C_PRF 21
#define SF_WOTS_C_GRIND 22

// Longest message the stateless path frames in one buffer.
#define SHRINCS_MAX_MSG 512

static bool is_sha256(const slh_hash_vt *vt) {
#if SLH_HASH_SHA2
  if (vt == &slh_hash_sha2 || vt == &slh_hash_sha2_opt) return true;
#endif
#if SLH_HASH_SHA2_HW
#if SLH_HW_CTX_EXACT
  if (vt == &slh_hash_sha2_hw_ctx_exact) return true;
#endif
  if (vt == &slh_hash_sha2_hw_seed_replay_236c || vt == &slh_hash_sha2_hw_ctx) {
    return true;
  }
#if SLH_HW_STEPS
  if (vt == &slh_hash_sha2_hw || vt == &slh_hash_sha2_hw_opt ||
      vt == &slh_hash_sha2_hw_opt2 || vt == &slh_hash_sha2_hw_opt3 ||
      vt == &slh_hash_sha2_hw_opt4) {
    return true;
  }
#endif
#endif
  return false;
}

static bool valid_structure(uint8_t shape, uint8_t depth) {
  if (shape != SHRINCS_SHAPE_UNBALANCED && shape != SHRINCS_SHAPE_BALANCED) {
    return false;
  }
  if (depth == 0) return false;
  if (shape == SHRINCS_SHAPE_BALANCED && depth > SHRINCS_BXMSS_MAX_DEPTH) {
    return false;
  }
  return true;
}

static void sf_adrs(slh_adrs *a, uint32_t type, uint8_t height,
                    uint64_t index) {
  slh_adrs_init(a, SLH_ADRS_COMPRESSED);
  slh_adrs_set_layer(a, height);
  slh_adrs_set_tree(a, index);
  slh_adrs_set_type(a, type);
}

static void be(uint8_t *out, uint64_t x, size_t len) {
  for (size_t i = 0; i < len; i++) out[len - 1 - i] = (uint8_t)(x >> (8 * i));
}

// ---------------------------------------------------------------------------
// WOTS+C (32 chains of w = 16, digit sum 240)
// ---------------------------------------------------------------------------

typedef struct {
  const slh_hash_ctx *hc;
  uint8_t shape, depth;
} sf_ctx;

// H_grind: SHA-256(PK.seed || 0^48 || ADRS[:10] || digest || 0^8 || ctr).
static void wc_map(const sf_ctx *c, const SHA256_CTX *pre,
                   const uint8_t adrs10[10], const uint8_t digest[32],
                   uint16_t counter, uint8_t idx[WC_LEN], unsigned *sum) {
  uint8_t tail[10 + 32 + 8 + 2] = {0}, h[32];
  memcpy(tail, adrs10, 10);
  memcpy(tail + 10, digest, 32);
  tail[50] = (uint8_t)(counter >> 8);
  tail[51] = (uint8_t)counter;
  SHA256_CTX s = *pre;
  sha256_Update(&s, tail, sizeof(tail));
  sha256_Final(&s, h);
  unsigned total = 0;
  for (unsigned i = 0; i < WC_LEN; i++) {
    idx[i] = (uint8_t)((h[i / 2] >> (i % 2 == 0 ? 4 : 0)) & 0xF);
    total += idx[i];
  }
  *sum = total;
  (void)c;
}

static void grind_pre(const slh_hash_ctx *hc, SHA256_CTX *pre, uint8_t height,
                      uint64_t index, uint8_t adrs10[10]) {
  uint8_t block[64] = {0};
  memcpy(block, hc->pk_seed, N);
  sha256_Init(pre);
  sha256_Update(pre, block, 64);
  adrs10[0] = height;
  be(adrs10 + 1, index, 8);
  adrs10[9] = SF_WOTS_C_GRIND;
}

static void wc_secret(const sf_ctx *c, uint8_t height, uint64_t index,
                      uint32_t chain, uint8_t out[N]) {
  slh_adrs a;
  sf_adrs(&a, SF_WOTS_C_PRF, height, index);
  slh_adrs_set_word(&a, 1,
                    ((uint32_t)c->shape << 24) | ((uint32_t)c->depth << 16));
  slh_adrs_set_word(&a, 2, chain);
  slh_prf(c->hc, out, &a);
}

// WOTS+C public key of the leaf at (height, index).
static void wc_leaf(const sf_ctx *c, uint8_t height, uint64_t index,
                    uint8_t out[N]) {
  slh_adrs ch, pk;
  sf_adrs(&ch, SF_WOTS_C_HASH, height, index);
  sf_adrs(&pk, SF_WOTS_C_PK, height, index);
  slh_stream st;
  slh_t_begin(&st, c->hc, &pk);
  uint8_t v[N];
  for (uint32_t i = 0; i < WC_LEN; i++) {
    wc_secret(c, height, index, i, v);
    slh_adrs_set_word(&ch, 2, i);
    slh_chain(c->hc, v, v, &ch, 0, WC_W - 1);
    slh_t_absorb(&st, v, N);
  }
  slh_t_finish(&st, out);
  memzero(v, sizeof(v));
}

// Counter (2 B, big-endian) || 32 chain values. False if no counter
// below 2^16 reaches the digit sum (practically impossible).
static bool wc_sign(const sf_ctx *c, const uint8_t digest[32], uint8_t height,
                    uint64_t index, uint8_t *out) {
  SHA256_CTX pre;
  uint8_t adrs10[10], idx[WC_LEN];
  grind_pre(c->hc, &pre, height, index, adrs10);
  uint32_t ctr = 0;
  unsigned sum = 0;
  for (; ctr < 0x10000; ctr++) {
    wc_map(c, &pre, adrs10, digest, (uint16_t)ctr, idx, &sum);
    if (sum == WC_SUM) break;
  }
  if (ctr == 0x10000) return false;
  out[0] = (uint8_t)(ctr >> 8);
  out[1] = (uint8_t)ctr;
  slh_adrs ch;
  sf_adrs(&ch, SF_WOTS_C_HASH, height, index);
  for (uint32_t i = 0; i < WC_LEN; i++) {
    uint8_t *v = out + 2 + i * N;
    wc_secret(c, height, index, i, v);
    slh_adrs_set_word(&ch, 2, i);
    slh_chain(c->hc, v, v, &ch, 0, idx[i]);
  }
  return true;
}

static bool wc_pk_from_sig(const slh_hash_ctx *hc, const uint8_t *sig,
                           const uint8_t digest[32], uint8_t height,
                           uint64_t index, uint8_t out[N]) {
  SHA256_CTX pre;
  uint8_t adrs10[10], idx[WC_LEN];
  unsigned sum;
  sf_ctx c = {hc, 0, 0};
  grind_pre(hc, &pre, height, index, adrs10);
  wc_map(&c, &pre, adrs10, digest, (uint16_t)((sig[0] << 8) | sig[1]), idx,
         &sum);
  if (sum != WC_SUM) return false;
  slh_adrs ch, pk;
  sf_adrs(&ch, SF_WOTS_C_HASH, height, index);
  sf_adrs(&pk, SF_WOTS_C_PK, height, index);
  slh_stream st;
  slh_t_begin(&st, hc, &pk);
  for (uint32_t i = 0; i < WC_LEN; i++) {
    uint8_t v[N];
    slh_adrs_set_word(&ch, 2, i);
    slh_chain(hc, v, sig + 2 + i * N, &ch, idx[i], WC_W - 1 - idx[i]);
    slh_t_absorb(&st, v, N);
  }
  slh_t_finish(&st, out);
  return true;
}

// ---------------------------------------------------------------------------
// FXMSS
// ---------------------------------------------------------------------------

static void fx_parent(const slh_hash_ctx *hc, uint8_t height, uint64_t index,
                      const uint8_t l[N], const uint8_t r[N], uint8_t out[N]) {
  slh_adrs a;
  uint8_t pair[2 * N];
  memcpy(pair, l, N);
  memcpy(pair + N, r, N);
  sf_adrs(&a, SF_FXMSS_TREE, height, index);
  slh_thash(hc, out, &a, pair, 2 * N);
}

// Node (index, height); unbalanced trees iterate down the left spine,
// balanced ones recurse (depth <= 64, cost 2^depth anyway).
static void fx_node(const sf_ctx *c, const shrincs_sf_cache *cache,
                    uint64_t index, uint8_t height, uint8_t out[N]) {
  unsigned depth = FX_H - height;
  if (c->shape == SHRINCS_SHAPE_UNBALANCED) {
    if (index == 1) {
      if (cache != NULL && cache->right != NULL) {
        memcpy(out, cache->right[depth], N);
      } else {
        wc_leaf(c, height, 1, out);
      }
      return;
    }
    if (cache != NULL && cache->spine != NULL) {
      memcpy(out, cache->spine[depth], N);
      return;
    }
    uint8_t cur[N], right[N];
    wc_leaf(c, (uint8_t)(FX_H - c->depth), 0, cur);
    for (unsigned j = c->depth; j-- > depth;) {
      wc_leaf(c, (uint8_t)(FX_H - (j + 1)), 1, right);
      fx_parent(c->hc, (uint8_t)(FX_H - j), 0, cur, right, cur);
    }
    memcpy(out, cur, N);
    return;
  }
  if (depth == c->depth) {
    if (cache != NULL && cache->leaves != NULL) {
      memcpy(out, cache->leaves[index], N);
    } else {
      wc_leaf(c, height, index, out);
    }
    return;
  }
  uint8_t l[N], r[N];
  fx_node(c, cache, index << 1, (uint8_t)(height - 1), l);
  fx_node(c, cache, (index << 1) + 1, (uint8_t)(height - 1), r);
  fx_parent(c->hc, height, index, l, r, out);
}

static void fx_fill_cache(const sf_ctx *c, const shrincs_sf_cache *cache,
                          uint8_t root[N]) {
  if (c->shape == SHRINCS_SHAPE_UNBALANCED) {
    uint8_t cur[N];
    wc_leaf(c, (uint8_t)(FX_H - c->depth), 0, cur);
    memcpy(cache->spine[c->depth], cur, N);
    for (unsigned j = c->depth; j-- > 0;) {
      wc_leaf(c, (uint8_t)(FX_H - (j + 1)), 1, cache->right[j + 1]);
      fx_parent(c->hc, (uint8_t)(FX_H - j), 0, cur, cache->right[j + 1], cur);
      memcpy(cache->spine[j], cur, N);
    }
    memcpy(root, cur, N);
    return;
  }
  for (uint64_t i = 0; i < ((uint64_t)1 << c->depth); i++) {
    wc_leaf(c, (uint8_t)(FX_H - c->depth), i, cache->leaves[i]);
  }
  fx_node(c, cache, 0, FX_H, root);
}

size_t shrincs_sf_cache_bytes(uint8_t shape, uint8_t depth) {
  if (!valid_structure(shape, depth)) return 0;
  if (shape == SHRINCS_SHAPE_UNBALANCED) return 2 * ((size_t)depth + 1) * N;
  return depth > 20 ? 0 : ((size_t)1 << depth) * N;
}

bool shrincs_sf_leaf_select(uint8_t shape, uint8_t depth, uint64_t ctr,
                            uint64_t *leaf_index, uint8_t *leaf_height) {
  if (!valid_structure(shape, depth)) return false;
  if (shape == SHRINCS_SHAPE_UNBALANCED) {
    if (ctr == depth) {
      *leaf_index = 0;
      *leaf_height = (uint8_t)(FX_H - depth);
      return true;
    }
    if (ctr < depth) {
      *leaf_index = 1;
      *leaf_height = (uint8_t)(FX_H - 1 - ctr);
      return true;
    }
    return false;
  }
  if (depth >= FX_INDEX_BITS || ctr < ((uint64_t)1 << depth)) {
    *leaf_index = ctr;
    *leaf_height = (uint8_t)(FX_H - depth);
    return true;
  }
  return false;
}

// ---------------------------------------------------------------------------
// Keys and message hashing
// ---------------------------------------------------------------------------

void shrincs_key_parse(shrincs_key *key, const uint8_t sk[82]) {
  memcpy(key->sk_seed, sk, 16);
  memcpy(key->sk_prf, sk + 16, 16);
  memcpy(key->pk_seed, sk + 32, 16);
  memcpy(key->sl_root, sk + 48, 16);
  key->shape = sk[64];
  key->depth = sk[65];
  memcpy(key->sf_root, sk + 66, 16);
}

void shrincs_key_serialize(const shrincs_key *key, uint8_t sk[82]) {
  memcpy(sk, key->sk_seed, 16);
  memcpy(sk + 16, key->sk_prf, 16);
  memcpy(sk + 32, key->pk_seed, 16);
  memcpy(sk + 48, key->sl_root, 16);
  sk[64] = key->shape;
  sk[65] = key->depth;
  memcpy(sk + 66, key->sf_root, 16);
}

void shrincs_pubkey(const shrincs_key *key, uint8_t pk[48]) {
  memcpy(pk, key->pk_seed, 16);
  memcpy(pk + 16, key->sl_root, 16);
  memcpy(pk + 32, key->sf_root, 16);
}

bool shrincs_keygen(const slh_hash_vt *vt, const uint8_t seed[48],
                    uint8_t shape, uint8_t depth, shrincs_key *key,
                    uint8_t *sl_top_cache, const shrincs_sf_cache *sf_cache) {
  if (!is_sha256(vt) || !valid_structure(shape, depth)) return false;
  slh_key sl;
  slh_keygen(&slh_params_shrincs, vt, &sl, seed, sl_top_cache);
  memcpy(key->sk_seed, seed, 16);
  memcpy(key->sk_prf, seed + 16, 16);
  memcpy(key->pk_seed, seed + 32, 16);
  memcpy(key->sl_root, sl.pk_root, 16);
  key->shape = shape;
  key->depth = depth;
  slh_hash_ctx hc;
  slh_hash_init(&hc, vt, N, key->pk_seed, key->sk_seed);
  sf_ctx c = {&hc, shape, depth};
  if (sf_cache != NULL) {
    fx_fill_cache(&c, sf_cache, key->sf_root);
  } else {
    fx_node(&c, NULL, 0, FX_H, key->sf_root);
  }
  memzero(&hc, sizeof(hc));
  memzero(&sl, sizeof(sl));
  return true;
}

// bound = 0 || len(ctx) || ctx || sl_root || msg, absorbed in pieces.
typedef void (*absorb_fn)(void *s, const uint8_t *in, size_t len);

static void absorb_bound(void *s, absorb_fn f, const shrincs_key *key,
                         const uint8_t *ctx, size_t ctx_len, const uint8_t *msg,
                         size_t msg_len) {
  uint8_t head[2] = {0, (uint8_t)ctx_len};
  f(s, head, 2);
  if (ctx_len > 0) f(s, ctx, ctx_len);
  f(s, key->sl_root, 16);
  if (msg_len > 0) f(s, msg, msg_len);
}

static void hmac_absorb(void *s, const uint8_t *in, size_t len) {
  hmac_sha256_Update((HMAC_SHA256_CTX *)s, in, (uint32_t)len);
}

static void sha_absorb(void *s, const uint8_t *in, size_t len) {
  sha256_Update((SHA256_CTX *)s, in, len);
}

static void leaf_bytes(uint8_t out[9], uint8_t height, uint64_t index) {
  out[0] = height;
  be(out + 1, index, 8);
}

// PRF_msg_sf and H_msg_sf for the bound message.
static void sf_digest(const shrincs_key *key, uint8_t height, uint64_t index,
                      const uint8_t *ctx, size_t ctx_len, const uint8_t *msg,
                      size_t msg_len, const uint8_t *r_in, uint8_t r[16],
                      uint8_t digest[32]) {
  uint8_t leaf[9];
  leaf_bytes(leaf, height, index);
  if (r_in == NULL) {
    uint8_t k[64], mac[32];
    memset(k, 0xFF, sizeof(k));
    memcpy(k, key->sk_prf, 16);
    HMAC_SHA256_CTX h;
    hmac_sha256_Init(&h, k, sizeof(k));
    hmac_sha256_Update(&h, key->pk_seed, 16);
    hmac_sha256_Update(&h, leaf, 9);
    absorb_bound(&h, hmac_absorb, key, ctx, ctx_len, msg, msg_len);
    hmac_sha256_Final(&h, mac);
    memcpy(r, mac, 16);
    memzero(k, sizeof(k));
    memzero(&h, sizeof(h));
  } else {
    memcpy(r, r_in, 16);
  }
  uint8_t inner[32];
  SHA256_CTX s;
  sha256_Init(&s);
  sha256_Update(&s, r, 16);
  sha256_Update(&s, key->pk_seed, 16);
  sha256_Update(&s, key->sf_root, 16);
  sha256_Update(&s, leaf, 9);
  absorb_bound(&s, sha_absorb, key, ctx, ctx_len, msg, msg_len);
  sha256_Final(&s, inner);
  sha256_Init(&s);
  sha256_Update(&s, r, 16);
  sha256_Update(&s, key->pk_seed, 16);
  sha256_Update(&s, inner, 32);
  sha256_Update(&s, leaf, 9);
  sha256_Final(&s, digest);
}

static size_t index_bytes(unsigned leaf_depth) {
  unsigned bits = leaf_depth < FX_INDEX_BITS ? leaf_depth : FX_INDEX_BITS;
  return (bits + 7) / 8;
}

// Recomputes the root from an FXMSS signature (counter, chains, path).
static bool fx_root_from_sig(const slh_hash_ctx *hc, const uint8_t *fsig,
                             const uint8_t digest[32], uint8_t height,
                             uint64_t index, uint8_t root[N]) {
  uint8_t node[N];
  if (!wc_pk_from_sig(hc, fsig, digest, height, index, node)) return false;
  const uint8_t *path = fsig + 2 + WC_LEN * N;
  unsigned leaf_depth = FX_H - height;
  for (unsigned level = 0; level < leaf_depth; level++) {
    uint64_t anc = level < 64 ? index >> level : 0;
    const uint8_t *sib = path + level * N;
    uint8_t ph = (uint8_t)(height + level + 1);
    if (anc % 2 == 0) {
      fx_parent(hc, ph, anc >> 1, node, sib, node);
    } else {
      fx_parent(hc, ph, anc >> 1, sib, node, node);
    }
  }
  memcpy(root, node, N);
  return true;
}

size_t shrincs_sign_stateful(const slh_hash_vt *vt, const shrincs_key *key,
                             uint64_t ctr, const shrincs_state *state,
                             const uint8_t *msg, size_t msg_len,
                             const uint8_t *ctx, size_t ctx_len,
                             const shrincs_sf_cache *cache, bool verify,
                             uint8_t *sig) {
  uint64_t index;
  uint8_t height;
  if (!is_sha256(vt) || ctx_len > 255 ||
      !shrincs_sf_leaf_select(key->shape, key->depth, ctr, &index, &height)) {
    return 0;
  }
  // Store-then-sign: the counter is committed before the key is touched.
  if (state != NULL && !state->reserve(state->ctx, ctr + 1)) return 0;

  unsigned leaf_depth = FX_H - height;
  size_t ib = index_bytes(leaf_depth);
  uint8_t digest[32];
  sig[0] = height;
  sf_digest(key, height, index, ctx, ctx_len, msg, msg_len, NULL, sig + 1,
            digest);
  be(sig + 17, index, ib);
  uint8_t *fsig = sig + 17 + ib;
  slh_hash_ctx hc;
  slh_hash_init(&hc, vt, N, key->pk_seed, key->sk_seed);
  sf_ctx c = {&hc, key->shape, key->depth};
  size_t len = 0;
  if (wc_sign(&c, digest, height, index, fsig)) {
    uint8_t *path = fsig + 2 + WC_LEN * N;
    for (unsigned level = 0; level < leaf_depth; level++) {
      uint64_t sib = (level < 64 ? index >> level : 0) ^ 1;
      fx_node(&c, cache, sib, (uint8_t)(height + level), path + level * N);
    }
    len = 17 + ib + 2 + WC_LEN * N + (size_t)leaf_depth * N;
    if (verify) {
      uint8_t root[N];
      if (!fx_root_from_sig(&hc, fsig, digest, height, index, root) ||
          memcmp(root, key->sf_root, N) != 0) {
        len = 0;
      }
    }
  }
  memzero(&hc, sizeof(hc));
  if (len == 0) memzero(sig, 17 + ib + 2 + WC_LEN * N);
  return len;
}

static uint8_t g_framed[2 + 255 + 16 + SHRINCS_MAX_MSG];

size_t shrincs_sign_stateless(const slh_hash_vt *vt, const shrincs_key *key,
                              const uint8_t *msg, size_t msg_len,
                              const uint8_t *ctx, size_t ctx_len,
                              const uint8_t *opt_rand, const uint8_t *top_cache,
                              slh_sign_mode mode, uint8_t *sig) {
  if (!is_sha256(vt) || ctx_len > 255 || msg_len > SHRINCS_MAX_MSG) return 0;
  // 0 || len(ctx) || ctx || sf_root || msg, binding the stateful key.
  size_t m = 0;
  g_framed[m++] = 0;
  g_framed[m++] = (uint8_t)ctx_len;
  memcpy(g_framed + m, ctx, ctx_len);
  m += ctx_len;
  memcpy(g_framed + m, key->sf_root, 16);
  m += 16;
  memcpy(g_framed + m, msg, msg_len);
  m += msg_len;
  slh_key sl;
  memcpy(sl.sk_seed, key->sk_seed, 16);
  memcpy(sl.sk_prf, key->sk_prf, 16);
  memcpy(sl.pk_seed, key->pk_seed, 16);
  memcpy(sl.pk_root, key->sl_root, 16);
  sig[0] = FX_H;
  size_t len = slh_sign_checked(
      &slh_params_shrincs, vt, NULL, mode, &sl, g_framed, m,
      opt_rand != NULL ? opt_rand : key->pk_seed, top_cache, NULL, sig + 1);
  memzero(&sl, sizeof(sl));
  return len == 0 ? 0 : len + 1;
}

bool shrincs_verify(const slh_hash_vt *vt, const uint8_t pk[48],
                    const uint8_t *msg, size_t msg_len, const uint8_t *ctx,
                    size_t ctx_len, const uint8_t *sig, size_t sig_len) {
  if (!is_sha256(vt) || ctx_len > 255 || sig_len < 1) return false;
  shrincs_key key;
  memset(&key, 0, sizeof(key));
  memcpy(key.pk_seed, pk, 16);
  memcpy(key.sl_root, pk + 16, 16);
  memcpy(key.sf_root, pk + 32, 16);
  uint8_t height = sig[0];
  if (height == FX_H) {
    if (sig_len != SHRINCS_SL_SIG_BYTES || msg_len > SHRINCS_MAX_MSG) {
      return false;
    }
    size_t m = 0;
    g_framed[m++] = 0;
    g_framed[m++] = (uint8_t)ctx_len;
    memcpy(g_framed + m, ctx, ctx_len);
    m += ctx_len;
    memcpy(g_framed + m, key.sf_root, 16);
    m += 16;
    memcpy(g_framed + m, msg, msg_len);
    m += msg_len;
    return slh_verify(&slh_params_shrincs, vt, key.pk_seed, key.sl_root,
                      g_framed, m, sig + 1, sig_len - 1);
  }
  unsigned leaf_depth = FX_H - height;
  size_t ib = index_bytes(leaf_depth);
  if (sig_len != 17 + ib + 2 + WC_LEN * N + (size_t)leaf_depth * N) {
    return false;
  }
  uint64_t index = 0;
  for (size_t i = 0; i < ib; i++) index = (index << 8) | sig[17 + i];
  if (leaf_depth < 64 && index >= ((uint64_t)1 << leaf_depth)) return false;
  uint8_t r[16], digest[32], root[N];
  // The verifier binds sl_root from the public key, as the signer does.
  sf_digest(&key, height, index, ctx, ctx_len, msg, msg_len, sig + 1, r,
            digest);
  slh_hash_ctx hc;
  slh_hash_init(&hc, vt, N, key.pk_seed, NULL);
  return fx_root_from_sig(&hc, sig + 17 + ib, digest, height, index, root) &&
         memcmp(root, key.sf_root, N) == 0;
}

#endif  // SLH_HAVE_SHRINCS
