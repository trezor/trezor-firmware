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

// Part of slh_signer.c, not built on its own.

#include "slh_core.h"

// ---------------------------------------------------------------------------
// Trees
// ---------------------------------------------------------------------------

// H over left || right into the parent at (level, idx); adrs carries the
// layer, tree, type and key pair; offset is FORS's index of this tree's
// first leaf.
static void tree_node(const slh_hash_ctx *hc, uint8_t *out, const uint8_t *pair,
                      slh_adrs *adrs, unsigned level, uint32_t offset,
                      uint32_t idx) {
  slh_adrs_set_word(adrs, 2, level);
  slh_adrs_set_word(adrs, 3, (offset >> level) + idx);
  slh_thash(hc, out, adrs, pair, 2 * hc->n);
}

static inline void ncpy_opt(uint8_t *d, const uint8_t *s, size_t n) {
  switch (n) {
    case 16:
      __builtin_memcpy(d, s, 16);
      break;
#if SLH_MAX_N >= 20
    case 18:
      __builtin_memcpy(d, s, 18);
      break;
    case 20:
      __builtin_memcpy(d, s, 20);
      break;
#endif
    default:
      memcpy(d, s, n);
  }
}

static inline void adrs_be32(uint8_t *p, uint32_t v) {
  p[0] = (uint8_t)(v >> 24);
  p[1] = (uint8_t)(v >> 16);
  p[2] = (uint8_t)(v >> 8);
  p[3] = (uint8_t)v;
}

// ---------------------------------------------------------------------------
// Trees
// ---------------------------------------------------------------------------

// Root of 2^height leaves, keeping one pending node per level, and with
// auth the authentication path of auth_leaf. The height and index words of
// adrs (its last 8 bytes in both layouts) are patched in place and H is
// called through the backend directly.
static void tree_build(const slh_hash_ctx *hc, uint8_t *root, unsigned height,
                       slh_adrs *adrs, uint32_t offset, leaf_fn leaf,
                       void *lctx, uint8_t *auth, uint32_t auth_leaf) {
  const slh_hash_vt *vt = hc->vt;
  size_t n = hc->n;
  uint8_t *w2 = adrs->b + adrs->len - 8, *w3 = adrs->b + adrs->len - 4;
  uint8_t stack[SLH_MAX_TREE_H * SLH_MAX_N];
  uint8_t pair[2 * SLH_MAX_N];
  for (uint32_t i = 0; i < (1u << height); i++) {
    leaf(lctx, i, pair + n);
    uint32_t idx = i;
    for (unsigned level = 0;; level++, idx >>= 1) {
      if (auth != NULL && idx == ((auth_leaf >> level) ^ 1)) {
        ncpy_opt(auth + level * n, pair + n, n);
      }
      if (level == height) {
        ncpy_opt(root, pair + n, n);
        return;
      }
      if ((idx & 1) == 0) {
        ncpy_opt(stack + level * n, pair + n, n);
        break;
      }
      ncpy_opt(pair, stack + level * n, n);
      adrs_be32(w2, level + 1);
      adrs_be32(w3, (offset >> (level + 1)) + (idx >> 1));
      vt->thash(hc, pair + n, adrs, pair, 2 * n);
    }
  }
}

#if SLH_HAVE_VERIFY  // only verification climbs to a root
// Root from a node at leaf, climbing height levels with the path.
static void climb(const slh_hash_ctx *hc, uint8_t *node, uint32_t leaf,
                  const uint8_t *auth, unsigned height, slh_adrs *adrs,
                  uint32_t offset) {
  size_t n = hc->n;
  uint8_t pair[2 * SLH_MAX_N];
  for (unsigned z = 0; z < height; z++) {
    if ((leaf >> z) & 1) {
      memcpy(pair, auth + z * n, n);
      memcpy(pair + n, node, n);
    } else {
      memcpy(pair, node, n);
      memcpy(pair + n, auth + z * n, n);
    }
    tree_node(hc, node, pair, adrs, z + 1, offset, leaf >> (z + 1));
  }
}
#endif

// ---------------------------------------------------------------------------
// WOTS and WOTS+C
// ---------------------------------------------------------------------------

static void wots_adrs(const slh_hash_ctx *hc, slh_adrs *a, uint32_t type,
                      unsigned layer, uint64_t tree, uint32_t keypair) {
  slh_adrs_init(a, hc->vt->adrs_layout);
  slh_adrs_set_layer(a, layer);
  slh_adrs_set_tree(a, tree);
  slh_adrs_set_type(a, type);
  slh_adrs_set_word(a, 1, keypair);
}

#ifdef SLH_TEST_HOOKS
// Host tests: the same fault in every computation of a signature (both
// passes), as a fault whose result depends only on its inputs repeats: bit
// 1 the checksum's shift skipped (wots_base_w), bit 2 layer 1's leaf left 0
// (parse_positions, a skipped store), bit 8 a FORS tree's index changed
// after it was read (fors_unit).
// slh_test_repeat_hits: the bits whose hooks changed something.
uint32_t slh_test_repeat, slh_test_repeat_hits;
// Repeat bit 64: the WOTS+C zero test skipped in the search.
#define ZERO_SKIPPED() ((slh_test_repeat & 64) != 0)
#else
#define ZERO_SKIPPED() false
#endif

#if SLH_DECODE_TWICE
// The digits decoded a second, different way: one bit at a time from src
// (msg for WOTS, the encoding for WOTS+C, from bit off), the checksum
// digits straight from the sum, without the shift wots_base_w applies
// (WOTS), or the leading zero bits and the sum checked (WOTS+C). 0 when
// they agree with digits.
//
// Why: the digits are decoded at a fixed point of each layer unit in both
// passes, so a fault whose result depends only on its inputs repeats in
// both and the passes agree: a skipped `csum <<= shift` moves a checksum
// digit down and releases a chain value below the signed one (the leak one
// signature is enough for), an early exit from the digit loop lowers a
// message digit (docs/core/misc/slh-countermeasures/attacks.md). With this
// check each pass needs a second fault, here.
static uint32_t digits_diff(const slh_params *p, const uint8_t *src,
                            unsigned off, const uint8_t *digits) {
  unsigned lw = log2_w(p), w = p->wots.w, len = p->wots.len;
  unsigned m = WOTSC_SUM(p) ? len : 8 * p->n / lw;  // digits from src
  uint32_t d = 0, sum = 0;
  // WOTS+C: the leading bits before off must be zero too: decoded once, a
  // zero test skipped in both passes signed a counter below the first
  // acceptable one, with another digit vector.
  for (size_t b = 0; b < off; b++) d |= (src[b >> 3] >> (7 - (b & 7))) & 1u;
  size_t at = off;
  volatile unsigned i;
  for (i = 0; i < m; i++) {
    uint32_t v = 0;
    for (unsigned b = 0; b < lw; b++, at++) {
      v = (v << 1) | ((src[at >> 3] >> (7 - (at & 7))) & 1u);
    }
    d |= v ^ digits[i];
    sum += WOTSC_SUM(p) ? v : w - 1 - v;
  }
  d |= i ^ m;  // the loop ran to its end
  if (WOTSC_SUM(p)) return d | (sum ^ (uint32_t)WOTSC_SUM(p));
  unsigned len2 = len - m;
  for (i = 0; i < len2; i++) {
    d |= ((sum >> ((len2 - 1 - i) * lw)) & (w - 1)) ^ digits[m + i];
  }
  return d | (i ^ len2);
}
#endif

// Chain lengths for msg, plain WOTS: its base w digits and the checksum's,
// as FIPS 205.
static void wots_base_w(const slh_params *p, const uint8_t *msg,
                        uint8_t *digits) {
  unsigned lw = log2_w(p);
  unsigned len1 = 8 * p->n / lw;
  unsigned len2 = p->wots.len - len1;
  uint32_t csum = 0;
  for (unsigned i = 0; i < len1; i++) {
    digits[i] = (uint8_t)bits(msg, i * lw, lw);
    csum += p->wots.w - 1 - digits[i];
  }
  unsigned shift = (8 - (len2 * lw) % 8) % 8;
#ifdef SLH_TEST_HOOKS
  if ((slh_test_repeat & 1) && shift != 0) {
    shift = 0;
    slh_test_repeat_hits |= 1;
  }
#endif
  csum <<= shift;
  uint8_t cb[4];
  slh_store32(cb, csum);
  unsigned cbytes = (len2 * lw + 7) / 8;
  for (unsigned i = 0; i < len2; i++) {
    digits[len1 + i] = (uint8_t)bits(cb + 4 - cbytes, i * lw, lw);
  }
}

// Chain lengths for msg, as the signer takes them. WOTS: wots_base_w.
// WOTS+C: grinds a 4-byte counter (written to ctr) until the encoding's
// leading bits are zero and its digits sum to the target. Both decoded a
// second way (digits_diff): a difference refuses.
static bool wots_digits(const slh_params *p, const slh_hash_ctx *hc,
                        unsigned layer, uint64_t tree, uint32_t keypair,
                        const uint8_t *msg, uint8_t *ctr, uint8_t *digits) {
  unsigned lw = log2_w(p);
  unsigned len = p->wots.len;
  if (WOTSC_SUM(p) == 0) {
    wots_base_w(p, msg, digits);
#if SLH_DECODE_TWICE
    if (digits_diff(p, msg, 0, digits) != 0) {
      return false;
    }
#endif
    return true;
  }
  slh_adrs a;
  wots_adrs(hc, &a, ADRS_WOTSC_ENCODE, layer, tree, keypair);
  uint8_t in[SLH_MAX_N + 4];
  uint8_t enc[32];
  memcpy(in, msg, p->n);
#if SLH_HAVE_BONSAI
  zip_digits z;
  if (zip274(p)) zip_digits_init(&z, hc, layer, tree, keypair, msg);
#endif
  for (uint32_t c = 0; c < WOTSC_MAX_TRIES; c++) {
    slh_store32(in + p->n, c);
#if SLH_HAVE_BONSAI
    if (zip274(p)) {
      zip_digit_hash(&z, c, enc);
    } else
#endif
    {
      slh_thash(hc, enc, &a, in, p->n + 4);
    }
    if (WOTSC_ZERO(p) && bits(enc, 0, WOTSC_ZERO(p)) != 0 && !ZERO_SKIPPED()) {
      continue;
    }
    unsigned sum = 0;
    if (lw == 4 && WOTSC_ZERO(p) == 0 && (len & 1u) == 0) {
      // Each byte holds two base-16 digits, most significant nibble first.
      for (unsigned i = 0; i < len; i += 2) {
        uint8_t b = enc[i / 2];
        digits[i] = b >> 4;
        digits[i + 1] = b & 15u;
        sum += digits[i] + digits[i + 1];
      }
    } else {
      for (unsigned i = 0; i < len; i++) {
        digits[i] = (uint8_t)bits(enc, WOTSC_ZERO(p) + i * lw, lw);
        sum += digits[i];
      }
    }
    if (sum == WOTSC_SUM(p)) {
#ifdef SLH_TEST_HOOKS
      // Host tests (repeat bit 64): a counter with a leading bit set, its
      // digits summing to the target, taken.
      if (WOTSC_ZERO(p) && bits(enc, 0, WOTSC_ZERO(p)) != 0) {
        slh_test_repeat_hits |= 64;
      }
#endif
#if SLH_DECODE_TWICE
      if (digits_diff(p, enc, WOTSC_ZERO(p), digits) != 0) {
        return false;
      }
#endif
      memcpy(ctr, in + p->n, 4);
      return true;
    }
  }
  return false;
}

// Signs msg with key pair (layer, tree, keypair); sig gets [counter] and
// the chain values.
static bool wots_sign(const slh_params *p, const slh_hash_ctx *hc,
                      unsigned layer, uint64_t tree, uint32_t keypair,
                      const uint8_t *msg, uint8_t *sig) {
  uint8_t digits[WOTS_MAX_LEN];
  uint8_t *chains = sig + (WOTSC_SUM(p) ? 4 : 0);
  if (!wots_digits(p, hc, layer, tree, keypair, msg, sig, digits)) {
    return false;
  }
  slh_adrs sk, a;
  wots_adrs(hc, &sk, SLH_ADRS_WOTS_PRF, layer, tree, keypair);
  wots_adrs(hc, &a, SLH_ADRS_WOTS_HASH, layer, tree, keypair);
  bool bulk = BULK(p) && hc->vt->prf_begin != NULL;
  slh_stream ps;
  if (bulk) hc->vt->prf_begin(&ps, hc, &sk);
  // Each chain from its secret in this world's memory: sig may be the
  // caller's, and only the value at the digit may reach it, never the
  // secret or a step below the digit.
  uint8_t v[SLH_MAX_N];
  for (unsigned c = 0; c < p->wots.len; c++) {
    unsigned i = c;
    if (bulk) {
      hc->vt->prf_next(&ps, v);
    } else {
      slh_adrs_set_word(&sk, 2, i);
      slh_prf(hc, v, &sk);
    }
    slh_adrs_set_word(&a, 2, i);
    slh_chain(hc, v, v, &a, 0, digits[i]);
    memcpy(chains + i * p->n, v, p->n);
  }
  memzero(v, sizeof(v));
  if (bulk) memzero(&ps, sizeof(ps));
  return true;
}

#if SLH_HAVE_VERIFY
// The WOTS+C encoding of msg under key (layer, tree, keypair) at counter c.
static void wotsc_enc(const slh_params *p, const slh_hash_ctx *hc,
                      unsigned layer, uint64_t tree, uint32_t keypair,
                      const uint8_t *msg, uint32_t c, uint8_t enc[32]) {
#if SLH_HAVE_BONSAI
  if (zip274(p)) {
    zip_digits z;
    zip_digits_init(&z, hc, layer, tree, keypair, msg);
    zip_digit_hash(&z, c, enc);
    return;
  }
#endif
  slh_adrs a;
  wots_adrs(hc, &a, ADRS_WOTSC_ENCODE, layer, tree, keypair);
  uint8_t in[SLH_MAX_N + 4];
  memcpy(in, msg, p->n);
  slh_store32(in + p->n, c);
  slh_thash(hc, enc, &a, in, p->n + 4);
}

// The leaf (WOTS public key) that sig commits msg to.
static bool wots_pk_from_sig(const slh_params *p, const slh_hash_ctx *hc,
                             unsigned layer, uint64_t tree, uint32_t keypair,
                             const uint8_t *msg, const uint8_t *sig,
                             uint8_t *leaf) {
  uint8_t digits[WOTS_MAX_LEN];
  const uint8_t *chains = sig + (WOTSC_SUM(p) ? 4 : 0);
  if (WOTSC_SUM(p) == 0) {
    wots_base_w(p, msg, digits);
  } else {
    // Recompute the encoding at the signed counter only.
    uint8_t enc[32];
    wotsc_enc(p, hc, layer, tree, keypair, msg, slh_load32(sig), enc);
    unsigned lw = log2_w(p), sum = 0;
    if (WOTSC_ZERO(p) && bits(enc, 0, WOTSC_ZERO(p)) != 0) return false;
    for (unsigned i = 0; i < p->wots.len; i++) {
      digits[i] = (uint8_t)bits(enc, WOTSC_ZERO(p) + i * lw, lw);
      sum += digits[i];
    }
    if (sum != WOTSC_SUM(p)) return false;
  }
  slh_adrs a, pk;
  wots_adrs(hc, &a, SLH_ADRS_WOTS_HASH, layer, tree, keypair);
  wots_adrs(hc, &pk, SLH_ADRS_WOTS_PK, layer, tree, keypair);
  slh_stream st;
  slh_t_begin(&st, hc, &pk);
  uint8_t node[SLH_MAX_N];
  for (unsigned i = 0; i < p->wots.len; i++) {
    slh_adrs_set_word(&a, 2, i);
    slh_chain(hc, node, chains + i * p->n, &a, digits[i],
              p->wots.w - 1 - digits[i]);
    slh_t_absorb(&st, node, p->n);
  }
  slh_t_finish(&st, leaf);
  return true;
}
#endif  // SLH_HAVE_VERIFY

typedef struct {
  const slh_params *p;
  const slh_hash_ctx *hc;
  unsigned layer;
  uint64_t tree;
  uint8_t *cache_out;       // keygen: record the top leaves
  const uint8_t *cache_in;  // signing: read the top leaves, all but own
  uint32_t own;             // signing: the leaf that signs
} xmss_ctx;

static void xmss_leaf(void *ctx, uint32_t idx, uint8_t *out) {
  xmss_ctx *x = ctx;
  size_t n = x->p->n;
  slh_wots_params w = x->p->wots;
  // The leaf that signs is computed from the key, never read from the
  // cache. The cached leaves do not depend on the key the hash context
  // holds: with every leaf read, the top root equals PK.root whatever
  // SK.seed is in the context, and one fault while the context is set up
  // has both passes sign alike under a wrong SK.seed (a seed with bytes the
  // attacker knows gives the rest away by search over the released
  // secrets). Computed, a wrong SK.seed gives a wrong leaf and a wrong
  // root, which the top unit refuses in the first pass. One WOTS key more
  // a pass.
  if (x->cache_in != NULL && idx != x->own) {
    memcpy(out, x->cache_in + idx * n, n);
    return;
  }
  slh_wots_leaf(x->hc, out, &w, x->layer, x->tree, idx);
  if (x->cache_out != NULL) memcpy(x->cache_out + idx * n, out, n);
}

// Root of layer j's tree and, with auth, the path of leaf. The kept
// subtree (2^live leaves, the first ones) is built; above it the root is
// hashed with one surrogate per pruned level, a pseudorandom value derived
// from SK.seed, as leanSPHINCS does: the authentication path carries the
// surrogates like any node, so a verifier cannot tell a pruned tree.
static void layer_root(const slh_params *p, const slh_hash_ctx *hc, unsigned j,
                       uint64_t tree, uint32_t leaf, uint8_t *auth,
                       uint8_t *root, uint8_t *cache_out,
                       const uint8_t *cache_in) {
  xmss_ctx x = {p, hc, j, tree, cache_out, cache_in, leaf};
  slh_adrs a;
  slh_adrs_init(&a, hc->vt->adrs_layout);
  slh_adrs_set_layer(&a, j);
  slh_adrs_set_tree(&a, tree);
  slh_adrs_set_type(&a, SLH_ADRS_TREE);
  tree_build(hc, root, p->live[j], &a, 0, xmss_leaf, &x, auth, leaf);
  prune_up(p, hc, j, tree, root, auth);
}

// Above a pruned tree's kept subtree: root hashed with one sibling per
// pruned level (a surrogate: derived, not built), each into auth if given.
// Bulk schemes draw the surrogates from one stream.
static void prune_up(const slh_params *p, const slh_hash_ctx *hc, unsigned j,
                     uint64_t tree, uint8_t *root, uint8_t *auth) {
  size_t n = p->n;
  if (!SLH_HAVE_PRUNING || p->live[j] >= p->height[j]) return;
  slh_adrs a;
  slh_adrs_init(&a, hc->vt->adrs_layout);
  slh_adrs_set_layer(&a, j);
  slh_adrs_set_tree(&a, tree);
  slh_adrs_set_type(&a, SLH_ADRS_TREE);
  slh_adrs s;
  slh_adrs_init(&s, hc->vt->adrs_layout);
  slh_adrs_set_layer(&s, j);
  slh_adrs_set_tree(&s, tree);
  slh_adrs_set_type(&s, ADRS_SURROGATE);
  bool bulk = BULK(p) && hc->vt->prf_begin != NULL;
  slh_stream st;
  if (bulk) hc->vt->prf_begin(&st, hc, &s);
  uint8_t pair[2 * SLH_MAX_N];
  for (unsigned z = p->live[j]; z < p->height[j]; z++) {
    memcpy(pair, root, n);
    if (bulk) {
      hc->vt->prf_next(&st, pair + n);
#if SLH_HAVE_BONSAI
    } else if (zip274(p)) {
      zip_sibling(hc, j, tree, z, pair + n);
#endif
    } else {
      slh_adrs_set_word(&s, 3, z);
      slh_prf(hc, pair + n, &s);
    }
    if (auth != NULL) memcpy(auth + z * n, pair + n, n);
    tree_node(hc, root, pair, &a, z + 1, 0, 0);
  }
  memzero(pair, sizeof(pair));
  if (bulk) memzero(&st, sizeof(st));
}

// ---------------------------------------------------------------------------
// FORS
// ---------------------------------------------------------------------------

static void fts_adrs(const slh_hash_ctx *hc, slh_adrs *a, uint32_t type,
                     uint64_t tree, uint32_t keypair) {
  wots_adrs(hc, a, type, 0, tree, keypair);
}

static void fts_secret(const slh_hash_ctx *hc, uint64_t tree, uint32_t keypair,
                       uint32_t idx, uint8_t *out) {
  slh_adrs a;
  fts_adrs(hc, &a, SLH_ADRS_FORS_PRF, tree, keypair);
  slh_adrs_set_word(&a, 3, idx);
  slh_prf(hc, out, &a);
}

#if SLH_HAVE_VERIFY  // a FORS leaf from a revealed secret
static void fts_leaf_from_secret(const slh_hash_ctx *hc, uint64_t tree,
                                 uint32_t keypair, uint32_t idx,
                                 const uint8_t *sk, uint8_t *out) {
  slh_adrs a;
  fts_adrs(hc, &a, SLH_ADRS_FORS_TREE, tree, keypair);
  slh_adrs_set_word(&a, 3, idx);
  slh_thash(hc, out, &a, sk, hc->n);
}
#endif

// leanSPHINCS-style bulk secrets for FORS trees.
static bool fts_bulk(const slh_params *p, const slh_hash_ctx *hc) {
  return BULK(p) && hc->vt->prf_begin != NULL;
}

static void fts_leaf_init(fts_leaf_ctx *f, const slh_hash_ctx *hc,
                          uint64_t tree, uint32_t keypair, uint32_t offset,
                          bool bulk) {
  f->hc = hc;
  f->offset = offset;
  f->bulk = bulk;
  f->sk_out = NULL;
  fts_adrs(hc, &f->prf, SLH_ADRS_FORS_PRF, tree, keypair);
  fts_adrs(hc, &f->leaf, SLH_ADRS_FORS_TREE, tree, keypair);
  if (bulk) {
    slh_adrs_set_word(&f->prf, 3, offset);
    hc->vt->prf_begin(&f->ps, hc, &f->prf);
  }
}

static void fts_leaf(void *ctx, uint32_t idx, uint8_t *out) {
  fts_leaf_ctx *f = ctx;
  const slh_hash_vt *vt = f->hc->vt;
  uint32_t i = f->offset + idx;
  uint8_t sk[SLH_MAX_N];
  if (f->bulk) {
    vt->prf_next(&f->ps, sk);
    if (f->sk_out != NULL && idx == f->want) ncpy(f->sk_out, sk, f->hc->n);
  } else if (vt->fors_leaf != NULL) {
    vt->fors_leaf(f->hc, out, &f->prf, &f->leaf, i);
    return;
  } else {
    slh_adrs_set_word(&f->prf, 3, i);
    slh_prf(f->hc, sk, &f->prf);
  }
  slh_adrs_set_word(&f->leaf, 3, i);
  slh_thash(f->hc, out, &f->leaf, sk, f->hc->n);
  memzero(sk, sizeof(sk));
}

// ---------------------------------------------------------------------------
// Index layout
// ---------------------------------------------------------------------------

// FIPS 205 tree and leaf index from the digest, then each layer's leaf
// restricted to its kept subtree.
static void parse_positions(const slh_params *p, const uint8_t *digest,
                            positions *pos) {
  // Layers above d stay zero: the passes' positions are compared whole.
  memset(pos, 0, sizeof(*pos));
#if SLH_HAVE_BONSAI
  if (zip274(p)) {
    // ZIP 274: J from bits [k a, k a + h) of D; each layer takes its leaf
    // from J's low bits and hands the rest up as the tree.
    uint64_t j = bits(digest, (size_t)p->k * p->a, total_height(p));
    for (unsigned l = 0; l < p->d; l++) {
      pos->leaf[l] = (uint32_t)(j & ((1u << p->height[l]) - 1));
      j >>= p->height[l];
      pos->tree[l] = j;
    }
    return;
  }
#endif
  unsigned tree_bits = total_height(p) - p->height[0];
  const uint8_t *t = digest + fts_digest_bytes(p);
  const uint8_t *l = t + (tree_bits + 7) / 8;
  uint64_t idx_tree = 0;
  for (unsigned i = 0; i < (tree_bits + 7) / 8; i++) {
    idx_tree = (idx_tree << 8) | t[i];
  }
  if (tree_bits < 64) idx_tree &= ((uint64_t)1 << tree_bits) - 1;
  uint32_t idx_leaf = 0;
  for (unsigned i = 0; i < (p->height[0] + 7u) / 8; i++) {
    idx_leaf = (idx_leaf << 8) | l[i];
  }
  idx_leaf &= (1u << p->height[0]) - 1;

  uint32_t leaf[SLH_MAX_D];
  leaf[0] = idx_leaf;
  for (unsigned j = 1; j < p->d; j++) {
    leaf[j] = (uint32_t)(idx_tree & ((1u << p->height[j]) - 1));
    idx_tree >>= p->height[j];
  }
  uint64_t tree = 0;
  for (int j = p->d - 1; j >= 0; j--) {
    pos->tree[j] = tree;
    pos->leaf[j] = leaf[j];
#ifdef SLH_TEST_HOOKS
    if ((slh_test_repeat & 2) && j == 1 && leaf[j] != 0) {
      pos->leaf[j] = 0;
      slh_test_repeat_hits |= 2;
    }
#endif
    tree = (tree << p->height[j]) | leaf[j];
  }
}

#if SLH_DECODE_TWICE
// nbits of digest from bit at, one bit at a time (positions_diff, the FORS
// indices).
static uint64_t bits_slow(const uint8_t *digest, size_t at, unsigned nbits) {
  uint64_t v = 0;
  for (unsigned b = 0; b < nbits; b++, at++) {
    v = (v << 1) | ((digest[at >> 3] >> (7 - (at & 7))) & 1u);
  }
  return v;
}

// The positions read a second, different way: the whole index from the
// digest one bit at a time, then each layer's leaf its low bits and its
// tree the rest. 0 when they agree with pos. Why: as with digits_diff, the
// positions are derived at a fixed point of each unit in both passes, so
// one skipped store (a leaf left 0: the key signs a foreign root, and the
// signature still verifies) repeats in both.
static uint32_t positions_diff(const slh_params *p, const uint8_t *digest,
                               const positions *pos) {
  // The bottom layer's leaf and the tree index above it (at most 64 bits:
  // slh_params_valid).
  uint64_t it;
  uint32_t il;
#if SLH_HAVE_BONSAI
  if (zip274(p)) {
    uint64_t j = bits_slow(digest, (size_t)p->k * p->a, total_height(p));
    il = (uint32_t)(j & ((1u << p->height[0]) - 1));
    it = j >> p->height[0];
  } else
#endif
  {
    unsigned tree_bits = total_height(p) - p->height[0];
    unsigned tb = (tree_bits + 7) / 8, lb = (p->height[0] + 7u) / 8;
    size_t t = 8 * fts_digest_bytes(p);
    it = bits_slow(digest, t + 8 * tb - tree_bits, tree_bits);
    il = (uint32_t)bits_slow(digest, t + 8 * tb + 8 * lb - p->height[0],
                             p->height[0]);
  }
  uint32_t d = pos->leaf[0] ^ il;
  d |= (uint32_t)(pos->tree[0] ^ it) | (uint32_t)((pos->tree[0] ^ it) >> 32);
  volatile unsigned l;
  for (l = 1; l < p->d; l++) {
    uint64_t t = it >> p->height[l];
    d |= pos->leaf[l] ^ (uint32_t)(it & ((1u << p->height[l]) - 1));
    d |= (uint32_t)(pos->tree[l] ^ t) | (uint32_t)((pos->tree[l] ^ t) >> 32);
    it = t;
  }
  return d | (l ^ p->d);
}
#endif

// Whether every layer's leaf lies in its kept subtree. A pruned signer
// grinds R until it does; the verifier reads full indices and never knows.
static bool in_kept(const slh_params *p, const positions *pos) {
  if (!SLH_HAVE_PRUNING) return true;
  for (unsigned j = 0; j < p->d; j++) {
    if (pos->leaf[j] >> p->live[j]) return false;
  }
  return true;
}

// A FORS tree through the backend's fors_tree slot, when it has one and
// the secrets are not drawn in bulk. False: build it with tree_build.
static bool fts_tree_slot(const slh_hash_ctx *hc, uint8_t *root,
                          unsigned height, uint64_t tree, uint32_t keypair,
                          uint32_t offset, bool bulk, uint8_t *auth,
                          uint32_t auth_leaf, uint8_t *sk_out) {
  const slh_hash_vt *vt = hc->vt;
  if (vt->fors_tree == NULL) return false;
  slh_adrs prf, node;
  fts_adrs(hc, &prf, SLH_ADRS_FORS_PRF, tree, keypair);
  fts_adrs(hc, &node, SLH_ADRS_FORS_TREE, tree, keypair);
  slh_tree_out out = {auth, auth_leaf, sk_out};
  return vt->fors_tree(hc, root, height, offset, &prf, &node, &out, bulk);
}

// ---------------------------------------------------------------------------
// Keygen, sign, verify
// ---------------------------------------------------------------------------

// The key but PK.root, and the hash context for its top layer.
static bool keygen_key(const slh_params *p, const slh_hash_vt *vt, slh_key *key,
                       slh_hash_ctx *ctx, const uint8_t *seed) {
  size_t n = p->n;
  memset(key, 0, sizeof(*key));
  if (!slh_params_valid(p)) return false;
  size_t sl = sk_len(p);
  memcpy(key->sk_seed, seed, sl);
  memcpy(key->sk_prf, seed + sl, sl);
  memcpy(key->pk_seed, seed + 2 * sl, n);
  slh_hash_ctx hc;
  if (!key_ctx(&hc, p, vt, key)) {
    memzero(key, sizeof(*key));
    return false;
  }
  *ctx = hc;
  memzero(&hc, sizeof(hc));
  return true;
}

static bool keygen_body(const slh_params *p, const slh_hash_vt *vt,
                        slh_key *key, const uint8_t *seed, uint8_t *top_cache) {
  slh_hash_ctx hc;
  // Only an admissible set and backend, before any call through the
  // backend (key-binding.md); the key records both, and SK.prf
  // (slh_key_commit).
  uint8_t dg[32];
  if (slh_params_inadmissible(p, dg) != 0) return false;
  if (slh_backend_inadmissible(vt) != 0) return false;
  if (!keygen_key(p, vt, key, &hc, seed)) return false;
  layer_root(p, &hc, p->d - 1, 0, 0, NULL, key->pk_root, top_cache, NULL);
  // SK.prf as the seed holds it, the bytes the key's copy came from.
  slh_key_commit(dg, vt->suite, seed + sk_len(p), sk_len(p), key->set_digest);
  memzero(&hc, sizeof(hc));
  return true;
}

// A signature in one call: the steps (below) in a loop, all of FORS in the
// first.
static size_t sign_steps(const slh_params *p, const slh_hash_vt *vt,
                         const slh_key *key, const slh_msgv *mv,
                         const uint8_t *opt_rand, const uint8_t *top_cache,
                         uint8_t *sig, slh_sign_steps steps) {
  slh_sign_session s;
  if (!slh_sign_begin_pre(&s, p, vt, key, mv->pre, mv->pre_len, mv->msg,
                          mv->msg_len, opt_rand, top_cache, sig,
                          steps | SLH_STEPS_FORS_ONCE)) {
    return 0;
  }
  int r;
  while ((r = slh_sign_step(&s)) > 0) {
  }
  if (r < 0) return 0;  // the step zeroed the session
  return slh_sign_finish(&s);
}

static size_t sign_checked_body(const slh_params *p, const slh_hash_vt *vt,
                                slh_sign_mode mode, const slh_key *key,
                                const slh_msgv *mv, const uint8_t *opt_rand,
                                const uint8_t *top_cache, uint8_t *sig) {
  // An invalid set has no defined signature size to wipe on failure.
  if (!slh_params_valid(p)) return 0;
  if (mode == SLH_SIGN_REDUNDANT && !SLH_HAVE_REDUNDANT) return 0;
  // SLH_SIGN_REDUNDANT is the stepped redundant signature: two passes,
  // each unit compared.
  size_t len = sign_steps(
      p, vt, key, mv, opt_rand, top_cache, sig,
      mode == SLH_SIGN_REDUNDANT ? SLH_STEPS_REDUNDANT : SLH_STEPS_FORS_TREES);
  if (len == 0 && mode != SLH_SIGN_FAST) memzero(sig, slh_sig_bytes(p));
  return len;
}

#if SLH_HAVE_VERIFY
// Whether sig is a signature of the message under PK.seed and PK.root: the
// root it leads to, compared with PK.root.
static bool verify_body(const slh_params *p, const slh_hash_vt *vt,
                        const uint8_t *pk_seed, const uint8_t *pk_root,
                        const slh_msgv *mv, const uint8_t *sig,
                        size_t sig_len) {
  size_t n = p->n;
  if (!slh_params_valid(p) || sig_len != slh_sig_bytes(p)) return false;
  if (!slh_backend_fits(p, vt)) return false;
  slh_hash_ctx hc;
  slh_hash_init(&hc, vt, p->n, pk_seed, NULL);
  uint8_t digest[MAX_DIGEST];
  h_msg(p, &hc, sig, pk_root, mv, digest, digest_bytes(p));
  size_t off = n;
  positions pos;
  parse_positions(p, digest, &pos);
  uint8_t node[SLH_MAX_N];

  slh_adrs roots;
  fts_adrs(&hc, &roots, SLH_ADRS_FORS_ROOTS, pos.tree[0], pos.leaf[0]);
  slh_stream st;
  slh_t_begin(&st, &hc, &roots);
  for (unsigned i = 0; i < p->k; i++) {
    uint32_t leaf = (uint32_t)bits(digest, i * p->a, p->a);
    uint32_t offset = i << p->a;
    uint8_t root[SLH_MAX_N];
    fts_leaf_from_secret(&hc, pos.tree[0], pos.leaf[0], offset + leaf,
                         sig + off, root);
    slh_adrs a;
    fts_adrs(&hc, &a, SLH_ADRS_FORS_TREE, pos.tree[0], pos.leaf[0]);
    climb(&hc, root, leaf, sig + off + n, p->a, &a, offset);
    slh_t_absorb(&st, root, n);
    off += (p->a + 1) * n;
  }
  slh_t_finish(&st, node);

  for (unsigned j = 0; j < p->d; j++) {
    uint8_t leaf_node[SLH_MAX_N];
    if (!wots_pk_from_sig(p, &hc, j, pos.tree[j], pos.leaf[j], node, sig + off,
                          leaf_node)) {
      return false;
    }
    off += wots_sig_bytes(p);
    slh_adrs a;
    slh_adrs_init(&a, vt->adrs_layout);
    slh_adrs_set_layer(&a, j);
    slh_adrs_set_tree(&a, pos.tree[j]);
    slh_adrs_set_type(&a, SLH_ADRS_TREE);
    climb(&hc, leaf_node, pos.leaf[j], sig + off, p->height[j], &a, 0);
    memcpy(node, leaf_node, n);
    off += (size_t)p->height[j] * n;
  }
  return memcmp(node, pk_root, n) == 0;
}
#endif  // SLH_HAVE_VERIFY

bool slh_keygen(const slh_params *p, const slh_hash_vt *vt, slh_key *key,
                const uint8_t *seed, uint8_t *top_cache) {
  return keygen_body(p, vt, key, seed, top_cache);
}

// A message without a prefix (an empty one: no NULL pointer to the hashes).
static const uint8_t NO_PRE[1] = {0};

static slh_msgv msgv(const uint8_t *pre, size_t pre_len, const uint8_t *msg,
                     size_t msg_len) {
  slh_msgv mv = {pre != NULL ? pre : NO_PRE, pre != NULL ? pre_len : 0, msg,
                 msg_len};
  return mv;
}

size_t slh_sign(const slh_params *p, const slh_hash_vt *vt, const slh_key *key,
                const uint8_t *msg, size_t msg_len, const uint8_t *opt_rand,
                const uint8_t *top_cache, uint8_t *sig) {
  const slh_msgv mv = msgv(NULL, 0, msg, msg_len);
  return sign_steps(p, vt, key, &mv, opt_rand, top_cache, sig,
                    SLH_STEPS_FORS_TREES);
}

size_t slh_sign_checked(const slh_params *p, const slh_hash_vt *vt,
                        slh_sign_mode mode, const slh_key *key,
                        const uint8_t *msg, size_t msg_len,
                        const uint8_t *opt_rand, const uint8_t *top_cache,
                        uint8_t *sig) {
  return slh_sign_checked_pre(p, vt, mode, key, NULL, 0, msg, msg_len, opt_rand,
                              top_cache, sig);
}

size_t slh_sign_checked_pre(const slh_params *p, const slh_hash_vt *vt,
                            slh_sign_mode mode, const slh_key *key,
                            const uint8_t *pre, size_t pre_len,
                            const uint8_t *msg, size_t msg_len,
                            const uint8_t *opt_rand, const uint8_t *top_cache,
                            uint8_t *sig) {
  const slh_msgv mv = msgv(pre, pre_len, msg, msg_len);
  return sign_checked_body(p, vt, mode, key, &mv, opt_rand, top_cache, sig);
}

#if SLH_HAVE_VERIFY
bool slh_verify(const slh_params *p, const slh_hash_vt *vt,
                const uint8_t *pk_seed, const uint8_t *pk_root,
                const uint8_t *msg, size_t msg_len, const uint8_t *sig,
                size_t sig_len) {
  return slh_verify_pre(p, vt, pk_seed, pk_root, NULL, 0, msg, msg_len, sig,
                        sig_len);
}

bool slh_verify_pre(const slh_params *p, const slh_hash_vt *vt,
                    const uint8_t *pk_seed, const uint8_t *pk_root,
                    const uint8_t *pre, size_t pre_len, const uint8_t *msg,
                    size_t msg_len, const uint8_t *sig, size_t sig_len) {
  const slh_msgv mv = msgv(pre, pre_len, msg, msg_len);
  return verify_body(p, vt, pk_seed, pk_root, &mv, sig, sig_len);
}
#endif  // SLH_HAVE_VERIFY
