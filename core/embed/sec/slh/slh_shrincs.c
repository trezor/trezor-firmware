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

// SHRINCS on the shared SLH core, stateless path only; see slh_shrincs.h.
// Function names and steps follow the BIP's reference implementation
// (impl/shrincs.py).

#include <string.h>

#include <sec/slh_shrincs.h>

#include "memzero.h"

// Left out with the fallback (SLH_HAVE_SHRINCS=0, a build for another set).
#if SLH_HAVE_SHRINCS

#define N SHRINCS_N
#define FX_H SHRINCS_FXMSS_HEIGHT
#define WC_LEN SHRINCS_WOTS_C_CHAINS
#define WC_W 16

// Stateful address types (bip-0363.md, "ADRS Types"): keygen computes the
// stateful tree's root, which the public key carries.
#define SF_WOTS_C_HASH 16
#define SF_WOTS_C_PK 17
#define SF_FXMSS_TREE 18
#define SF_WOTS_C_PRF 21

// BIP 363's cap on a message (Maximum Message Length): 2^61 - 384 bytes,
// what SHA-256 accepts behind the longest prefix. Only a 64-bit build can be
// handed more.
#if SIZE_MAX > 0xFFFFFFFFu
#define SHRINCS_MAX_MSG ((((uint64_t)1) << 61) - 384u)
static bool msg_fits(size_t len) { return (uint64_t)len <= SHRINCS_MAX_MSG; }
#else
static bool msg_fits(size_t len) {
  (void)len;  // 32-bit: every length fits
  return true;
}
#endif

static bool is_sha256(const slh_hash_vt *vt) {
  return vt->msg_family == SLH_MSG_FAMILY_SHA2;
}

static bool valid_structure(uint8_t shape, uint8_t depth) {
  if (shape != SHRINCS_SHAPE_UNBALANCED && shape != SHRINCS_SHAPE_BALANCED) {
    return false;
  }
  if (depth == 0) return false;
  // The BIP's limit, then what keygen can afford.
  if (shape == SHRINCS_SHAPE_BALANCED &&
      (depth > SHRINCS_BXMSS_MAX_DEPTH ||
       depth > SHRINCS_BXMSS_AFFORDABLE_DEPTH)) {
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

// ---------------------------------------------------------------------------
// The stateful tree's root (keygen only): WOTS+C public keys (32 chains of
// w = 16) as leaves of an FXMSS tree
// ---------------------------------------------------------------------------

typedef struct {
  const slh_hash_ctx *hc;
  uint8_t shape, depth;
} sf_ctx;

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
// balanced ones recurse (depth <= SHRINCS_BXMSS_AFFORDABLE_DEPTH).
static void fx_node(const sf_ctx *c, uint64_t index, uint8_t height,
                    uint8_t out[N]) {
  unsigned depth = FX_H - height;
  if (c->shape == SHRINCS_SHAPE_UNBALANCED) {
    if (index == 1) {
      wc_leaf(c, height, 1, out);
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
    wc_leaf(c, height, index, out);
    return;
  }
  uint8_t l[N], r[N];
  fx_node(c, index << 1, (uint8_t)(height - 1), l);
  fx_node(c, (index << 1) + 1, (uint8_t)(height - 1), r);
  fx_parent(c->hc, height, index, l, r, out);
}

// ---------------------------------------------------------------------------
// Keys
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
                    uint8_t *sl_top_cache) {
  if (!is_sha256(vt) || !valid_structure(shape, depth)) return false;
  slh_key sl;
  if (!slh_keygen(&slh_params_shrincs, vt, &sl, seed, sl_top_cache)) {
    return false;
  }
  memcpy(key->sk_seed, seed, 16);
  memcpy(key->sk_prf, seed + 16, 16);
  memcpy(key->pk_seed, seed + 32, 16);
  memcpy(key->sl_root, sl.pk_root, 16);
  key->shape = shape;
  key->depth = depth;
  slh_hash_ctx hc;
  slh_hash_init(&hc, vt, N, key->pk_seed, key->sk_seed);
  sf_ctx c = {&hc, shape, depth};
  fx_node(&c, 0, FX_H, key->sf_root);
  memzero(&hc, sizeof(hc));
  memzero(&sl, sizeof(sl));
  return true;
}

// ---------------------------------------------------------------------------
// The stateless path
// ---------------------------------------------------------------------------

// The stateless path signs 0 || len(ctx) || ctx || sf_root || msg (binding
// the stateful key): the framing is the message's prefix (slh_msgv), msg is
// hashed where the caller has it, so it has no length of the buffer's.
static uint8_t g_frame[2 + 255 + 16];

static size_t frame(const uint8_t sf_root[16], const uint8_t *ctx,
                    size_t ctx_len) {
  size_t m = 0;
  g_frame[m++] = 0;
  g_frame[m++] = (uint8_t)ctx_len;
  if (ctx_len) memcpy(g_frame + m, ctx, ctx_len);
  m += ctx_len;
  memcpy(g_frame + m, sf_root, 16);
  return m + 16;
}

size_t shrincs_sign_stateless(const slh_hash_vt *vt, const shrincs_key *key,
                              const uint8_t *msg, size_t msg_len,
                              const uint8_t *ctx, size_t ctx_len,
                              const uint8_t *opt_rand, const uint8_t *top_cache,
                              slh_sign_mode mode, uint8_t *sig) {
  if (!is_sha256(vt) || ctx_len > 255 || !msg_fits(msg_len)) return 0;
  size_t m = frame(key->sf_root, ctx, ctx_len);
  slh_key sl;
  memcpy(sl.sk_seed, key->sk_seed, 16);
  memcpy(sl.sk_prf, key->sk_prf, 16);
  memcpy(sl.pk_seed, key->pk_seed, 16);
  memcpy(sl.pk_root, key->sl_root, 16);
  // Bound to SK.prf as the SHRINCS key holds it: a copy above that went
  // wrong is refused at signing.
  if (!slh_key_bind(&slh_params_shrincs, vt, key->sk_prf, &sl)) {
    memzero(&sl, sizeof(sl));
    return 0;
  }
  sig[0] = FX_H;
  size_t len = slh_sign_checked_pre(
      &slh_params_shrincs, vt, mode, &sl, g_frame, m, msg, msg_len,
      opt_rand != NULL ? opt_rand : key->pk_seed, top_cache, sig + 1);
  memzero(&sl, sizeof(sl));
  return len == 0 ? 0 : len + 1;
}

#if SLH_HAVE_VERIFY
bool shrincs_verify(const slh_hash_vt *vt, const uint8_t pk[48],
                    const uint8_t *msg, size_t msg_len, const uint8_t *ctx,
                    size_t ctx_len, const uint8_t *sig, size_t sig_len) {
  // A stateless signature only: its indicator is the stateful tree's
  // height; any other first byte is a stateful signature, refused.
  if (!is_sha256(vt) || ctx_len > 255 || !msg_fits(msg_len) ||
      sig_len != SHRINCS_SL_SIG_BYTES || sig[0] != FX_H) {
    return false;
  }
  size_t m = frame(pk + 32, ctx, ctx_len);  // sf_root
  return slh_verify_pre(&slh_params_shrincs, vt, pk, pk + 16, g_frame, m, msg,
                        msg_len, sig + 1, sig_len - 1);
}
#endif  // SLH_HAVE_VERIFY

#endif  // SLH_HAVE_SHRINCS
