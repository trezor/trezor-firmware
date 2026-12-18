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

#include <string.h>

#include <sec/slh_profile.h>
#include <sec/slh_sign.h>

#include "hmac.h"
#include "memzero.h"
#include "sha2.h"
#include "sha3.h"
#include "slh_hash_internal.h"

// Helpers of the one-call path that a build may leave without callers
// (SLH_ONE_ENGINE, no PORS+FP, no verify): the linker drops them.
#define SLH_MAYBE_UNUSED __attribute__((unused))

// Points the shared helpers at one part's accumulators, or at none.
SLH_MAYBE_UNUSED static void prof_target(uint64_t *leaf, uint64_t *node,
                                         uint64_t *prf, uint64_t *chain,
                                         uint64_t *t, uint64_t *f,
                                         uint32_t *nleaf, uint32_t *nnode) {
  slh_prof_leaf = leaf;
  slh_prof_node = node;
  slh_prof_prf = prf;
  slh_prof_chain = chain;
  slh_prof_t = t;
  slh_prof_f = f;
  slh_prof_nleaf = nleaf;
  slh_prof_nnode = nnode;
}

// Address types beyond FIPS 205, for the cost models only.
#define ADRS_WOTSC_ENCODE 7
#define ADRS_MSG_DIGEST 8
#define ADRS_MSG_RANDOM 9
#define ADRS_SURROGATE 10  // pruned levels: word 3 = the level
#define ADRS_KEYS 11       // key derivation of a pruned profile

#define WOTSC_MAX_TRIES (1u << 20)
#define R_MAX_TRIES (1u << 16)  // grinding R: PORS+FP, pruned layers

// The features only some sets use, as constants where no built set needs
// them (slh_config.h), so their code drops out.
#define IS_PORS(p) (SLH_HAVE_PORS && (p)->fts == SLH_FTS_PORS)
#define WOTSC_SUM(p) (SLH_HAVE_WOTSC ? (p)->wotsc_sum : 0)
#define WOTSC_ZERO(p) (SLH_HAVE_WOTSC ? (p)->wotsc_zero : 0)
#define BULK(p) (SLH_HAVE_BULK && (p)->wots.bulk)

// ---------------------------------------------------------------------------
// Parameter sets (layers bottom to top)
// ---------------------------------------------------------------------------

#if SLH_HAVE_128S
const slh_params slh_params_128s = {
    .name = "128s",
    .n = 16,
    .d = 7,
    .height = {9, 9, 9, 9, 9, 9, 9},
    .live = {9, 9, 9, 9, 9, 9, 9},
    .wots = {35, 16, 0},
    .fts = SLH_FTS_FORS,
    .k = 14,
    .a = 12,
};
#endif

#if SLH_HAVE_128F
// FIPS 205 SLH-DSA-*-128f: 22 layers of 3, FORS 33 x 2^6. Fast signing,
// 17,088-byte signatures.
const slh_params slh_params_128f = {
    .name = "128f",
    .n = 16,
    .d = 22,
    .height = {3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3,
               3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3},
    .live = {3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3},
    .wots = {35, 16, 0},
    .fts = SLH_FTS_FORS,
    .k = 33,
    .a = 6,
};
#endif

// SHRINCS BIP 5a6878a stateless fallback: h 45, d 5, k 10, a 13.
#if SLH_HAVE_SHRINCS
const slh_params slh_params_shrincs = {
    .name = "shrincs",
    .n = 16,
    .d = 5,
    .height = {9, 9, 9, 9, 9},
    .live = {9, 9, 9, 9, 9},
    .wots = {35, 16, 0},
    .fts = SLH_FTS_FORS,
    .k = 10,
    .a = 13,
};
#endif

#if SLH_HAVE_BONSAI
// zpq-blake2-160 a501c23, regular key: layers 8/8/16 of which 7/7/9 are
// kept, WOTS+C with 53 3-bit digits after one zero bit, digit sum 232.
const slh_params slh_params_bonsai = {
    .name = "bonsai",
    .n = 20,
    .d = 3,
    .height = {8, 8, 16},
    .live = {7, 7, 9},
    .wots = {53, 8, 0},
    .wotsc_sum = 232,
    .wotsc_zero = 1,
    .fts = SLH_FTS_FORS,
    .k = 18,
    .a = 10,
};
#endif

#if SLH_HAVE_LEAN
// leanSPHINCS (scripts/scheme.py): layers 5/5/18, standard users keep the
// first 2^10 top leaves; WOTS+C v 36, w 16, T 340; FORS k 16, a 10.
const slh_params slh_params_lean = {
    .name = "lean",
    .n = 18,
    .d = 3,
    .height = {5, 5, 18},
    .live = {5, 5, 10},
    .wots = {36, 16, 1},  // secrets in bulk, as leanSPHINCS
    .wotsc_sum = 340,
    .fts = SLH_FTS_FORS,
    .k = 16,
    .a = 10,
};
#endif

#if SLH_HAVE_SHRIMPS
// SHRIMPS compact instance (q10-size): PORS+FP k 8, a 17 with at most 106
// octopus nodes, one XMSS layer of height 12 with WOTS+C (32 chains, sum
// 240), and a 16-byte stand-in for the sibling root.
const slh_params slh_params_shrimps = {
    .name = "shrimps",
    .n = 16,
    .d = 1,
    .height = {12},
    .live = {12},
    .wots = {32, 16, 0},
    .wotsc_sum = 240,
    .fts = SLH_FTS_PORS,
    .k = 8,
    .a = 17,
    .pors_nodes = 106,
    .sibling_root = 16,
};
#endif

#if SLH_HAVE_EIP8504
// EIP-8504 leanSPHINCS (ethereum/EthLib c4474ed, Constants.lean): layers
// of 8, 8 and 10 from the bottom, WOTS+C with 64 2-bit digits summing to
// 128, FORS 24 x 10, SK.seed and SK.prf of 32 bytes, its own framing of R
// and the digest. 7,740-byte signatures.
const slh_params slh_params_eip8504 = {
    .name = "eip8504",
    .n = 16,
    .d = 3,
    .height = {8, 8, 10},
    .live = {8, 8, 10},
    .wots = {64, 4, 0},
    .wotsc_sum = 128,
    .fts = SLH_FTS_FORS,
    .k = 24,
    .a = 10,
    .sk_len = 32,
    .msg_mode = SLH_MSG_EIP8504,
};

void slh_eip8504_seed(const uint8_t seed[32], uint8_t out[80]) {
  static const char tag[] = "leanSPHINCS";
  uint8_t buf[sizeof(tag) - 1 + 33], h[32];
  memcpy(buf, tag, sizeof(tag) - 1);
  memcpy(buf + sizeof(tag) - 1, seed, 32);
  memcpy(out, seed, 32);
  buf[sizeof(buf) - 1] = 0x01;
  keccak_256(buf, sizeof(buf), out + 32);
  buf[sizeof(buf) - 1] = 0x00;
  keccak_256(buf, sizeof(buf), h);
  memcpy(out + 64, h, 16);
  memzero(buf, sizeof(buf));
  memzero(h, sizeof(h));
}
#endif  // SLH_HAVE_EIP8504

const slh_params *const slh_params_all[] = {
#if SLH_HAVE_128S
    &slh_params_128s,
#endif
#if SLH_HAVE_128F
    &slh_params_128f,
#endif
#if SLH_HAVE_SHRINCS
    &slh_params_shrincs,
#endif
#if SLH_HAVE_BONSAI
    &slh_params_bonsai,
#endif
#if SLH_HAVE_LEAN
    &slh_params_lean,
#endif
#if SLH_HAVE_SHRIMPS
    &slh_params_shrimps,
#endif
};
const size_t slh_params_count =
    sizeof(slh_params_all) / sizeof(slh_params_all[0]);

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

static unsigned log2_w(const slh_params *p) {
#if SLH_WOTS_W256
  if (p->wots.w == 256) return 8;
#endif
  return p->wots.w == 4 ? 2 : p->wots.w == 8 ? 3 : 4;
}

// Reads count bits from bit offset start, most significant bit first.
static uint64_t bits(const uint8_t *data, size_t start, unsigned count) {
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

static size_t wots_sig_bytes(const slh_params *p) {
  return (WOTSC_SUM(p) ? 4 : 0) + (size_t)p->wots.len * p->n;
}

static size_t fts_sig_bytes(const slh_params *p) {
  if (IS_PORS(p)) {
    return (size_t)(p->k + p->pors_nodes) * p->n;
  }
  return (size_t)p->k * (p->a + 1) * p->n;
}

static unsigned total_height(const slh_params *p) {
  unsigned h = 0;
  for (unsigned j = 0; j < p->d; j++) h += p->height[j];
  return h;
}

size_t slh_sig_bytes(const slh_params *p) {
  size_t len = p->n + p->sibling_root + fts_sig_bytes(p);
  for (unsigned j = 0; j < p->d; j++) {
    len += wots_sig_bytes(p) + (size_t)p->height[j] * p->n;
  }
  return len;
}

size_t slh_top_cache_bytes(const slh_params *p) {
  return ((size_t)1 << p->live[p->d - 1]) * p->n;
}

size_t slh_sub_cache_leaves_bytes(const slh_params *p) {
  return p->d < 2 ? 0 : ((size_t)1 << p->live[p->d - 2]) * p->n;
}

size_t slh_sub_cache_sig_bytes(const slh_params *p) {
  return wots_sig_bytes(p);
}

// Digest layout as FIPS 205: few-time indices, then the tree and leaf
// index of the bottom layer. PORS+FP reads twice as many index bits, so
// duplicates rarely exhaust them.
static size_t fts_digest_bytes(const slh_params *p) {
  unsigned b = p->k * p->a * (IS_PORS(p) ? 2 : 1);
  return (b + 7) / 8;
}

static size_t digest_bytes(const slh_params *p) {
  unsigned tree_bits = total_height(p) - p->height[0];
  return fts_digest_bytes(p) + (tree_bits + 7) / 8 + (p->height[0] + 7) / 8;
}

#define MAX_DIGEST 96

// Bytes of SK.seed and SK.prf.
static size_t sk_len(const slh_params *p) {
  return p->sk_len ? p->sk_len : p->n;
}

// A hash context with the key's seeds; false where the backend cannot take
// an SK.seed longer than n.
static bool key_ctx(slh_hash_ctx *hc, const slh_params *p,
                    const slh_hash_vt *vt, const slh_key *key) {
  if (sk_len(p) != p->n && !vt->long_sk) return false;
  slh_hash_init(hc, vt, p->n, key->pk_seed, key->sk_seed);
  slh_hash_set_sk(hc, key->sk_seed, (uint8_t)sk_len(p));
  return true;
}

bool slh_params_valid(const slh_params *p) {
  // A set needing code this build leaves out (slh_config.h).
  if ((!SLH_HAVE_WOTSC && p->wotsc_sum != 0) ||
      (!SLH_HAVE_PORS && p->fts == SLH_FTS_PORS) ||
      (!SLH_HAVE_BULK && p->wots.bulk)) {
    return false;
  }
  if (p->n < 16 || p->n > SLH_MAX_N || p->d < 1 || p->d > SLH_MAX_D) {
    return false;
  }
  for (unsigned j = 0; j < p->d; j++) {
    if (p->height[j] < 1 || p->height[j] > SLH_MAX_TREE_H || p->live[j] < 1 ||
        p->live[j] > p->height[j] ||
        (!SLH_HAVE_PRUNING && p->live[j] < p->height[j])) {
      return false;
    }
  }
  if (total_height(p) - p->height[0] > 64) return false;
  unsigned w = p->wots.w, len = p->wots.len;
  if (w != 4 && w != 8 && w != 16 && !(SLH_WOTS_W256 && w == 256)) {
    return false;
  }
  unsigned lw = log2_w(p);
  if (len < 1 || len > 64) return false;
  if (p->wotsc_sum == 0) {
    // FIPS 205: len1 digits of the message, len2 of the checksum.
    if (p->wotsc_zero != 0 || (8 * p->n) % lw != 0) return false;
    unsigned len1 = 8 * p->n / lw, len2 = 0;
    for (uint32_t v = len1 * (w - 1); v > 0; v >>= lw) len2++;
    if (len != len1 + len2 || len2 * lw > 32) return false;
  } else {
    if (p->wotsc_zero + len * lw > 8u * p->n) return false;
    if (p->wotsc_sum > len * (w - 1)) return false;
  }
  if (p->k < 1 || p->k > SLH_MAX_K || p->a < 1 || p->a > SLH_MAX_TREE_H) {
    return false;
  }
  if (p->fts == SLH_FTS_PORS) {
    if (p->pors_nodes < 1 || p->k > (1u << p->a)) return false;
  } else if (p->fts != SLH_FTS_FORS) {
    return false;
  }
  if (p->sibling_root > SLH_MAX_N) return false;
  if (p->sk_len != 0 && (p->sk_len < p->n || p->sk_len > SLH_MAX_N)) {
    return false;
  }
  if (p->msg_mode > SLH_MSG_EIP8504) return false;
  return digest_bytes(p) <= MAX_DIGEST;
}

// ---------------------------------------------------------------------------
// Message hashing: FIPS 205 for SHA-2 and SHAKE, T-based elsewhere
// ---------------------------------------------------------------------------

typedef enum { FAMILY_SHA2, FAMILY_SHAKE, FAMILY_T } msg_family;

static msg_family family(const slh_hash_vt *vt) {
  switch (vt->msg_family) {
    case SLH_MSG_FAMILY_SHA2:
      return FAMILY_SHA2;
#if SLH_HASH_KECCAK
    case SLH_MSG_FAMILY_SHAKE:
      return FAMILY_SHAKE;
#endif
    default:
      return FAMILY_T;
  }
}

#if SLH_HASH_KECCAK
typedef struct {
  uint64_t s[25];
  unsigned pos;
} shake_t;

#define SHAKE_RATE 136

static void shake_absorb(shake_t *k, const uint8_t *in, size_t len) {
  for (size_t i = 0; i < len; i++) {
    k->s[k->pos / 8] ^= (uint64_t)in[i] << (8 * (k->pos % 8));
    if (++k->pos == SHAKE_RATE) {
      slh_keccak_f1600(k->s);
      k->pos = 0;
    }
  }
}

static void shake_squeeze(shake_t *k, uint8_t *out, size_t len) {
  k->s[k->pos / 8] ^= (uint64_t)0x1f << (8 * (k->pos % 8));
  k->s[(SHAKE_RATE - 1) / 8] ^= (uint64_t)0x80 << (8 * ((SHAKE_RATE - 1) % 8));
  slh_keccak_f1600(k->s);
  for (size_t i = 0, pos = 0; i < len; i++, pos++) {
    if (pos == SHAKE_RATE) {
      slh_keccak_f1600(k->s);
      pos = 0;
    }
    out[i] = (uint8_t)(k->s[pos / 8] >> (8 * (pos % 8)));
  }
}
#endif  // SLH_HASH_KECCAK

// EIP-8504: M' = 0x00 || 0x0b || "leanSPHINCS" || M (Digest.lean).
static const uint8_t EIP8504_TAG[13] = {0x00, 0x0b, 'l', 'e', 'a', 'n', 'S',
                                        'P',  'H',  'I', 'N', 'C', 'S'};

static void prf_msg(const slh_params *p, const slh_hash_ctx *hc,
                    const slh_key *key, const uint8_t *opt_rand,
                    const uint8_t *msg, size_t msg_len, uint8_t *r) {
  size_t n = p->n;
  if (SLH_HAVE_EIP8504 && p->msg_mode == SLH_MSG_EIP8504) {
    // R = Keccak-256(SK.prf[32] || PK.seed || M')[:n], deterministic.
    SHA3_CTX k;
    uint8_t out[32];
    keccak_256_Init(&k);
    keccak_Update(&k, key->sk_prf, sk_len(p));
    keccak_Update(&k, hc->pk_seed, n);
    keccak_Update(&k, EIP8504_TAG, sizeof(EIP8504_TAG));
    keccak_Update(&k, msg, msg_len);
    keccak_Final(&k, out);
    memcpy(r, out, n);
    memzero(out, sizeof(out));
    memzero(&k, sizeof(k));
    return;
  }
  switch (family(hc->vt)) {
    case FAMILY_SHA2: {
      HMAC_SHA256_CTX h;
      uint8_t out[32];
      hmac_sha256_Init(&h, key->sk_prf, n);
      hmac_sha256_Update(&h, opt_rand, n);
      hmac_sha256_Update(&h, msg, msg_len);
      hmac_sha256_Final(&h, out);
      memcpy(r, out, n);
      break;
    }
#if SLH_HASH_KECCAK
    case FAMILY_SHAKE: {
      shake_t k = {0};
      shake_absorb(&k, key->sk_prf, n);
      shake_absorb(&k, opt_rand, n);
      shake_absorb(&k, msg, msg_len);
      shake_squeeze(&k, r, n);
      break;
    }
#endif
    default: {
      slh_adrs a;
      slh_adrs_init(&a, hc->vt->adrs_layout);
      slh_adrs_set_type(&a, ADRS_MSG_RANDOM);
      slh_stream st;
      slh_t_begin(&st, hc, &a);
      slh_t_absorb(&st, key->sk_prf, n);
      slh_t_absorb(&st, opt_rand, n);
      slh_t_absorb(&st, msg, msg_len);
      slh_t_finish(&st, r);
      break;
    }
  }
}

static void h_msg(const slh_params *p, const slh_hash_ctx *hc, const uint8_t *r,
                  const uint8_t *pk_root, const uint8_t *msg, size_t msg_len,
                  uint8_t *out, size_t m) {
  size_t n = p->n;
  if (SLH_HAVE_EIP8504 && p->msg_mode == SLH_MSG_EIP8504) {
    // Keccak-256(R || PK.seed || PK.root || M || BE32(i)), i = 0, 1, ...
    for (uint32_t i = 0; i * 32 < m; i++) {
      SHA3_CTX k;
      uint8_t block[32], ib[4];
      slh_store32(ib, i);
      keccak_256_Init(&k);
      keccak_Update(&k, r, n);
      keccak_Update(&k, hc->pk_seed, n);
      keccak_Update(&k, pk_root, n);
      keccak_Update(&k, msg, msg_len);
      keccak_Update(&k, ib, 4);
      keccak_Final(&k, block);
      size_t take = m - i * 32 < 32 ? m - i * 32 : 32;
      memcpy(out + i * 32, block, take);
    }
    return;
  }
  switch (family(hc->vt)) {
    case FAMILY_SHA2: {
      // MGF1-SHA-256(R || PK.seed || SHA-256(R || PK.seed || PK.root || M))
      uint8_t seed[SLH_MAX_N * 2 + 32 + 4];
      SHA256_CTX s;
      sha256_Init(&s);
      sha256_Update(&s, r, n);
      sha256_Update(&s, hc->pk_seed, n);
      sha256_Update(&s, pk_root, n);
      sha256_Update(&s, msg, msg_len);
      memcpy(seed, r, n);
      memcpy(seed + n, hc->pk_seed, n);
      sha256_Final(&s, seed + 2 * n);
      for (uint32_t i = 0; i * 32 < m; i++) {
        uint8_t block[32];
        slh_store32(seed + 2 * n + 32, i);
        sha256_Raw(seed, 2 * n + 36, block);
        size_t take = m - i * 32 < 32 ? m - i * 32 : 32;
        memcpy(out + i * 32, block, take);
      }
      break;
    }
#if SLH_HASH_KECCAK
    case FAMILY_SHAKE: {
      shake_t k = {0};
      shake_absorb(&k, r, n);
      shake_absorb(&k, hc->pk_seed, n);
      shake_absorb(&k, pk_root, n);
      shake_absorb(&k, msg, msg_len);
      shake_squeeze(&k, out, m);
      break;
    }
#endif
    default: {
      for (uint32_t i = 0; i * n < m; i++) {
        slh_adrs a;
        slh_adrs_init(&a, hc->vt->adrs_layout);
        slh_adrs_set_type(&a, ADRS_MSG_DIGEST);
        slh_adrs_set_word(&a, 3, i);
        slh_stream st;
        uint8_t block[SLH_MAX_N];
        slh_t_begin(&st, hc, &a);
        slh_t_absorb(&st, r, n);
        slh_t_absorb(&st, pk_root, n);
        slh_t_absorb(&st, msg, msg_len);
        slh_t_finish(&st, block);
        size_t take = m - i * n < n ? m - i * n : n;
        memcpy(out + i * n, block, take);
      }
      break;
    }
  }
}

// ---------------------------------------------------------------------------
// Trees
// ---------------------------------------------------------------------------

typedef void (*leaf_fn)(void *ctx, uint32_t idx, uint8_t *out);
typedef void (*visit_fn)(void *ctx, unsigned level, uint32_t idx,
                         const uint8_t *node);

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

// Root of 2^height leaves, keeping one pending node per level. With auth,
// also the authentication path of auth_leaf. visit, when set, sees every
// node, leaves included, in the order they are completed (PORS+FP).
static void treehash(const slh_hash_ctx *hc, uint8_t *root, unsigned height,
                     slh_adrs *adrs, uint32_t offset, leaf_fn leaf, void *lctx,
                     uint8_t *auth, uint32_t auth_leaf, visit_fn visit,
                     void *vctx) {
  size_t n = hc->n;
  uint8_t stack[SLH_MAX_TREE_H * SLH_MAX_N];
  uint8_t pair[2 * SLH_MAX_N];
  for (uint32_t i = 0; i < (1u << height); i++) {
    uint64_t t0 = slh_prof_now();
    leaf(lctx, i, pair + n);
    slh_prof_add(slh_prof_leaf, t0);
    slh_prof_count(slh_prof_nleaf);
    uint32_t idx = i;
    for (unsigned level = 0;; level++, idx >>= 1) {
      if (auth != NULL && idx == ((auth_leaf >> level) ^ 1)) {
        ncpy(auth + level * n, pair + n, n);
      }
      if (visit != NULL) visit(vctx, level, idx, pair + n);
      if (level == height) {
        ncpy(root, pair + n, n);
        return;
      }
      if ((idx & 1) == 0) {
        ncpy(stack + level * n, pair + n, n);
        break;
      }
      ncpy(pair, stack + level * n, n);
      t0 = slh_prof_now();
      tree_node(hc, pair + n, pair, adrs, level + 1, offset, idx >> 1);
      slh_prof_add(slh_prof_node, t0);
      slh_prof_count(slh_prof_nnode);
    }
  }
}

// Octopus nodes of a PORS+FP signature as a list, level by level and in
// index order within a level, which is their order in the signature: the
// streamlined treehash matches each completed node against its level's
// next entry instead of testing every node against the revealed leaves.
#define SLH_MAX_OCT 128
typedef struct {
  uint8_t *out;  // the signature's Octopus nodes
  size_t n;
  uint16_t first[SLH_MAX_TREE_H + 1];  // first entry of each level
  uint16_t next[SLH_MAX_TREE_H];       // next entry to fill per level
  uint32_t node[SLH_MAX_OCT];
} oct_list;

// False if there are more than SLH_MAX_OCT nodes (never for an accepted
// PORS+FP index set, which has at most p->pors_nodes).
SLH_MAYBE_UNUSED static bool oct_list_init(oct_list *o, const uint32_t *idx,
                                           unsigned k, unsigned a, uint8_t *out,
                                           size_t n) {
  uint32_t cur[SLH_MAX_K];
  memcpy(cur, idx, k * sizeof(uint32_t));
  unsigned c = 0;
  for (unsigned level = 0; level < a; level++) {
    o->first[level] = (uint16_t)c;
    o->next[level] = (uint16_t)c;
    unsigned m = 0;
    for (unsigned j = 0; j < k; j++) {
      if (j + 1 < k && (cur[j] ^ 1) == cur[j + 1]) {
        j++;
      } else {
        if (c == SLH_MAX_OCT) return false;
        o->node[c++] = cur[j] ^ 1;
      }
      cur[m++] = cur[j] >> 1;
    }
    k = m;
  }
  o->first[a] = (uint16_t)c;
  o->out = out;
  o->n = n;
  return true;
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

// treehash for backends with opt_tree: the same nodes in the same order,
// without profile hooks, with the height and index words of adrs (its
// last 8 bytes in both layouts) patched in place and H called through the
// backend directly, and Octopus nodes taken from oct (NULL: none).
static void treehash_opt(const slh_hash_ctx *hc, uint8_t *root, unsigned height,
                         slh_adrs *adrs, uint32_t offset, leaf_fn leaf,
                         void *lctx, uint8_t *auth, uint32_t auth_leaf,
                         oct_list *oct) {
  const slh_hash_vt *vt = SLH_VT(hc);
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
      if (oct != NULL) {
        uint16_t e = oct->next[level];
        if (e < oct->first[level + 1] && oct->node[e] == idx) {
          ncpy_opt(oct->out + e * n, pair + n, n);
          oct->next[level] = e + 1;
        }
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

// The original treehash, or the streamlined one for opt_tree backends.
static void tree_build(const slh_hash_ctx *hc, uint8_t *root, unsigned height,
                       slh_adrs *adrs, uint32_t offset, leaf_fn leaf,
                       void *lctx, uint8_t *auth, uint32_t auth_leaf) {
  if (SLH_VT(hc)->opt_tree) {
    treehash_opt(hc, root, height, adrs, offset, leaf, lctx, auth, auth_leaf,
                 NULL);
  } else {
    treehash(hc, root, height, adrs, offset, leaf, lctx, auth, auth_leaf, NULL,
             NULL);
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

// Chain lengths for msg. WOTS: base w digits and checksum, as FIPS 205.
// WOTS+C: grinds a 4-byte counter (written to ctr) until the encoding's
// leading bits are zero and its digits sum to the target.
static bool wots_digits(const slh_params *p, const slh_hash_ctx *hc,
                        unsigned layer, uint64_t tree, uint32_t keypair,
                        const uint8_t *msg, uint8_t *ctr, uint8_t *digits) {
  unsigned lw = log2_w(p);
  unsigned len = p->wots.len;
  if (WOTSC_SUM(p) == 0) {
    unsigned len1 = 8 * p->n / lw;
    unsigned len2 = len - len1;
    uint32_t csum = 0;
    for (unsigned i = 0; i < len1; i++) {
      digits[i] = (uint8_t)bits(msg, i * lw, lw);
      csum += p->wots.w - 1 - digits[i];
    }
    csum <<= (8 - (len2 * lw) % 8) % 8;
    uint8_t cb[4];
    slh_store32(cb, csum);
    unsigned cbytes = (len2 * lw + 7) / 8;
    for (unsigned i = 0; i < len2; i++) {
      digits[len1 + i] = (uint8_t)bits(cb + 4 - cbytes, i * lw, lw);
    }
    return true;
  }
  slh_adrs a;
  wots_adrs(hc, &a, ADRS_WOTSC_ENCODE, layer, tree, keypair);
  uint8_t in[SLH_MAX_N + 4];
  uint8_t enc[SLH_MAX_N];
  memcpy(in, msg, p->n);
  for (uint32_t c = 0; c < WOTSC_MAX_TRIES; c++) {
    slh_store32(in + p->n, c);
    slh_thash(hc, enc, &a, in, p->n + 4);
    if (WOTSC_ZERO(p) && bits(enc, 0, WOTSC_ZERO(p)) != 0) continue;
    unsigned sum = 0;
    for (unsigned i = 0; i < len; i++) {
      digits[i] = (uint8_t)bits(enc, WOTSC_ZERO(p) + i * lw, lw);
      sum += digits[i];
    }
    if (sum == WOTSC_SUM(p)) {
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
  uint8_t digits[64];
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
  for (unsigned i = 0; i < p->wots.len; i++) {
    uint8_t *out = chains + i * p->n;
    if (bulk) {
      hc->vt->prf_next(&ps, out);
    } else {
      slh_adrs_set_word(&sk, 2, i);
      slh_prf(hc, out, &sk);
    }
    slh_adrs_set_word(&a, 2, i);
    slh_chain(hc, out, out, &a, 0, digits[i]);
  }
  if (bulk) memzero(&ps, sizeof(ps));
  return true;
}

// The leaf (WOTS public key) that sig commits msg to.
SLH_MAYBE_UNUSED static bool wots_pk_from_sig(
    const slh_params *p, const slh_hash_ctx *hc, unsigned layer, uint64_t tree,
    uint32_t keypair, const uint8_t *msg, const uint8_t *sig, uint8_t *leaf) {
  uint8_t digits[64];
  const uint8_t *chains = sig + (WOTSC_SUM(p) ? 4 : 0);
  if (WOTSC_SUM(p) == 0) {
    wots_digits(p, hc, layer, tree, keypair, msg, NULL, digits);
  } else {
    // Recompute the encoding at the signed counter only.
    slh_adrs a;
    wots_adrs(hc, &a, ADRS_WOTSC_ENCODE, layer, tree, keypair);
    uint8_t in[SLH_MAX_N + 4], enc[SLH_MAX_N];
    memcpy(in, msg, p->n);
    memcpy(in + p->n, sig, 4);
    slh_thash(hc, enc, &a, in, p->n + 4);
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

typedef struct {
  const slh_params *p;
  const slh_hash_ctx *hc;
  unsigned layer;
  uint64_t tree;
  uint8_t *cache_out;       // keygen: record the top leaves
  const uint8_t *cache_in;  // signing: read the top leaves
} xmss_ctx;

static void xmss_leaf(void *ctx, uint32_t idx, uint8_t *out) {
  xmss_ctx *x = ctx;
  size_t n = x->p->n;
  if (x->cache_in != NULL) {
    memcpy(out, x->cache_in + idx * n, n);
    return;
  }
  slh_wots_leaf(x->hc, out, &x->p->wots, x->layer, x->tree, idx);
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
  size_t n = p->n;
  xmss_ctx x = {p, hc, j, tree, cache_out, cache_in};
  slh_adrs a;
  slh_adrs_init(&a, hc->vt->adrs_layout);
  slh_adrs_set_layer(&a, j);
  slh_adrs_set_tree(&a, tree);
  slh_adrs_set_type(&a, SLH_ADRS_TREE);
  tree_build(hc, root, p->live[j], &a, 0, xmss_leaf, &x, auth, leaf);
  if (SLH_HAVE_PRUNING && p->live[j] < p->height[j]) {
    uint64_t t0 = slh_prof_now();
    slh_adrs s;
    slh_adrs_init(&s, hc->vt->adrs_layout);
    slh_adrs_set_layer(&s, j);
    slh_adrs_set_tree(&s, tree);
    slh_adrs_set_type(&s, ADRS_SURROGATE);
    // Bulk schemes draw all surrogates from one stream, as leanSPHINCS.
    bool bulk = BULK(p) && hc->vt->prf_begin != NULL;
    slh_stream st;
    if (bulk) {
      slh_adrs_set_word(&s, 3, p->live[j]);
      hc->vt->prf_begin(&st, hc, &s);
    }
    uint8_t pair[2 * SLH_MAX_N];
    for (unsigned z = p->live[j]; z < p->height[j]; z++) {
      memcpy(pair, root, n);
      if (bulk) {
        hc->vt->prf_next(&st, pair + n);
      } else {
        slh_adrs_set_word(&s, 3, z);
        slh_prf(hc, pair + n, &s);
      }
      if (auth != NULL) memcpy(auth + z * n, pair + n, n);
      tree_node(hc, root, pair, &a, z + 1, 0, 0);
    }
    if (bulk) memzero(&st, sizeof(st));
    slh_prof_add(
        &slh_prof.ht_ext[j < SLH_PROF_LAYERS ? j : SLH_PROF_LAYERS - 1], t0);
  }
}

// ---------------------------------------------------------------------------
// FORS and PORS+FP
// ---------------------------------------------------------------------------

typedef struct {
  const slh_hash_ctx *hc;
  uint32_t keypair;
  uint32_t offset;
} fts_ctx;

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

// leanSPHINCS-style bulk secrets for FORS trees (not PORS+FP, whose
// signature needs secrets out of leaf order).
static bool fts_bulk(const slh_params *p, const slh_hash_ctx *hc) {
  return BULK(p) && p->fts == SLH_FTS_FORS && hc->vt->prf_begin != NULL;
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
  const slh_hash_vt *vt = SLH_VT(f->hc);
  uint32_t i = f->offset + idx;
  uint64_t t0 = slh_prof_now();
  if (f->bulk) {
    uint8_t sk[SLH_MAX_N];
    vt->prf_next(&f->ps, sk);
    if (f->sk_out != NULL && idx == f->want) ncpy(f->sk_out, sk, f->hc->n);
    slh_prof_add(slh_prof_prf, t0);
    t0 = slh_prof_now();
    slh_adrs_set_word(&f->leaf, 3, i);
    slh_thash(f->hc, out, &f->leaf, sk, f->hc->n);
    slh_prof_add(slh_prof_f, t0);
    memzero(sk, sizeof(sk));
    return;
  }
  if (vt->fors_leaf != NULL) {
    vt->fors_leaf(f->hc, out, &f->prf, &f->leaf, i);
    slh_prof_add(slh_prof_f, t0);
    return;
  }
  uint8_t sk[SLH_MAX_N];
  slh_adrs_set_word(&f->prf, 3, i);
  slh_prf(f->hc, sk, &f->prf);
  slh_prof_add(slh_prof_prf, t0);
  t0 = slh_prof_now();
  slh_adrs_set_word(&f->leaf, 3, i);
  slh_thash(f->hc, out, &f->leaf, sk, f->hc->n);
  slh_prof_add(slh_prof_f, t0);
  memzero(sk, sizeof(sk));
}

// k distinct sorted a-bit indices from the digest, or false if it runs out.
SLH_MAYBE_UNUSED static bool pors_indices(const slh_params *p,
                                          const uint8_t *md, uint32_t *idx) {
  unsigned found = 0;
  for (unsigned c = 0; c < 2u * p->k && found < p->k; c++) {
    uint32_t v = (uint32_t)bits(md, c * p->a, p->a);
    unsigned pos = found;
    bool dup = false;
    for (unsigned j = 0; j < found; j++) dup |= idx[j] == v;
    if (dup) continue;
    while (pos > 0 && idx[pos - 1] > v) {
      idx[pos] = idx[pos - 1];
      pos--;
    }
    idx[pos] = v;
    found++;
  }
  return found == p->k;
}

static bool active(const uint32_t *idx, unsigned k, unsigned level,
                   uint32_t node) {
  for (unsigned j = 0; j < k; j++) {
    if ((idx[j] >> level) == node) return true;
  }
  return false;
}

// Octopus nodes: siblings of active nodes that are not active, level by
// level, index order within a level. *count gets their number.
SLH_MAYBE_UNUSED static uint32_t octopus_count(const uint32_t *idx, unsigned k,
                                               unsigned a) {
  uint32_t cur[SLH_MAX_K];
  memcpy(cur, idx, k * sizeof(uint32_t));
  uint32_t count = 0;
  for (unsigned level = 0; level < a; level++) {
    unsigned m = 0;
    for (unsigned j = 0; j < k; j++) {
      if (j + 1 < k && (cur[j] ^ 1) == cur[j + 1]) {
        j++;
      } else {
        count++;
      }
      cur[m++] = cur[j] >> 1;
    }
    k = m;
  }
  return count;
}

// Position of octopus node (level, node) in the signature.
static uint32_t octopus_rank(const uint32_t *idx, unsigned k, unsigned level,
                             uint32_t node) {
  uint32_t cur[SLH_MAX_K];
  memcpy(cur, idx, k * sizeof(uint32_t));
  uint32_t rank = 0;
  for (unsigned l = 0; l <= level; l++) {
    unsigned m = 0;
    for (unsigned j = 0; j < k; j++) {
      bool pair = j + 1 < k && (cur[j] ^ 1) == cur[j + 1];
      if (!pair && (l < level || (cur[j] ^ 1) < node)) rank++;
      if (pair) j++;
      cur[m++] = cur[j] >> 1;
    }
    k = m;
  }
  return rank;
}

typedef struct {
  const uint32_t *idx;
  unsigned k;
  uint8_t *nodes;
  size_t n;
} octopus_visit;

SLH_MAYBE_UNUSED static void save_octopus(void *ctx, unsigned level,
                                          uint32_t node, const uint8_t *value) {
  octopus_visit *o = ctx;
  if (!active(o->idx, o->k, level, node) &&
      active(o->idx, o->k, level, node ^ 1)) {
    memcpy(o->nodes + octopus_rank(o->idx, o->k, level, node) * o->n, value,
           o->n);
  }
}

#if SLH_HAVE_VERIFY  // only verification climbs to a root
// PORS root from the revealed leaves and octopus nodes.
static void pors_root(const slh_params *p, const slh_hash_ctx *hc,
                      uint64_t tree, uint32_t keypair, const uint32_t *idx,
                      const uint8_t *sks, const uint8_t *oct, uint8_t *root) {
  size_t n = p->n;
  uint32_t cur[SLH_MAX_K];
  uint8_t val[SLH_MAX_K * SLH_MAX_N];
  unsigned k = p->k;
  for (unsigned j = 0; j < k; j++) {
    cur[j] = idx[j];
    fts_leaf_from_secret(hc, tree, keypair, idx[j], sks + j * n, val + j * n);
  }
  slh_adrs a;
  fts_adrs(hc, &a, SLH_ADRS_FORS_TREE, tree, keypair);
  uint8_t pair[2 * SLH_MAX_N];
  for (unsigned level = 0; level < p->a; level++) {
    unsigned m = 0;
    for (unsigned j = 0; j < k; j++) {
      if (j + 1 < k && (cur[j] ^ 1) == cur[j + 1]) {
        memcpy(pair, val + j * n, n);
        memcpy(pair + n, val + (j + 1) * n, n);
        j++;
      } else if (cur[j] & 1) {
        memcpy(pair, oct, n);
        memcpy(pair + n, val + j * n, n);
        oct += n;
      } else {
        memcpy(pair, val + j * n, n);
        memcpy(pair + n, oct, n);
        oct += n;
      }
      tree_node(hc, val + m * n, pair, &a, level + 1, 0, cur[j] >> 1);
      cur[m++] = cur[j] >> 1;
    }
    k = m;
  }
  memcpy(root, val, n);
}
#endif

// ---------------------------------------------------------------------------
// Index layout
// ---------------------------------------------------------------------------

typedef struct {
  uint64_t tree[SLH_MAX_D];
  uint32_t leaf[SLH_MAX_D];
} positions;

// FIPS 205 tree and leaf index from the digest, then each layer's leaf
// restricted to its kept subtree.
static void parse_positions(const slh_params *p, const uint8_t *digest,
                            positions *pos) {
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
    tree = (tree << p->height[j]) | leaf[j];
  }
}

// Whether every layer's leaf lies in its kept subtree. A pruned signer
// grinds R until it does; the verifier reads full indices and never knows.
static bool in_kept(const slh_params *p, const positions *pos) {
  if (!SLH_HAVE_PRUNING) return true;
  for (unsigned j = 0; j < p->d; j++) {
    if (pos->leaf[j] >> p->live[j]) return false;
  }
  return true;
}

static bool pruned(const slh_params *p) {
  if (!SLH_HAVE_PRUNING) return false;
  for (unsigned j = 0; j < p->d; j++) {
    if (p->live[j] < p->height[j]) return true;
  }
  return false;
}

// A FORS or PORS+FP tree through the backend's fors_tree slot, when it has
// one and the secrets are not drawn in bulk. False: build it with
// treehash.
static bool fts_tree_slot(const slh_hash_ctx *hc, uint8_t *root,
                          unsigned height, uint64_t tree, uint32_t keypair,
                          uint32_t offset, bool bulk, uint8_t *auth,
                          uint32_t auth_leaf, uint8_t *sk_out, oct_list *oct) {
  const slh_hash_vt *vt = SLH_VT(hc);
  if (vt->fors_tree == NULL) return false;
  slh_adrs prf, node;
  fts_adrs(hc, &prf, SLH_ADRS_FORS_PRF, tree, keypair);
  fts_adrs(hc, &node, SLH_ADRS_FORS_TREE, tree, keypair);
  slh_tree_out out = {auth, auth_leaf, NULL, NULL, NULL, NULL, sk_out};
  if (oct != NULL) {
    out.oct_out = oct->out;
    out.oct_node = oct->node;
    out.oct_first = oct->first;
    out.oct_next = oct->next;
  }
  return vt->fors_tree(hc, root, height, offset, &prf, &node, &out, bulk);
}

// The FORS (or PORS+FP) public key once more, roots only: the second build
// of per-root redundancy.
SLH_MAYBE_UNUSED static void fts_pk(const slh_params *p, const slh_hash_ctx *hc,
                                    const positions *pos, uint8_t *pk) {
  slh_adrs a;
  fts_adrs(hc, &a, SLH_ADRS_FORS_TREE, pos->tree[0], pos->leaf[0]);
  fts_leaf_ctx f;
  if (IS_PORS(p)) {
    if (!fts_tree_slot(hc, pk, p->a, pos->tree[0], pos->leaf[0], 0, false, NULL,
                       0, NULL, NULL)) {
      fts_leaf_init(&f, hc, pos->tree[0], pos->leaf[0], 0, false);
      tree_build(hc, pk, p->a, &a, 0, fts_leaf, &f, NULL, 0);
    }
    return;
  }
  slh_adrs roots;
  fts_adrs(hc, &roots, SLH_ADRS_FORS_ROOTS, pos->tree[0], pos->leaf[0]);
  slh_stream st;
  slh_t_begin(&st, hc, &roots);
  for (unsigned i = 0; i < p->k; i++) {
    uint8_t root[SLH_MAX_N];
    uint32_t offset = i << p->a;
    bool bulk = fts_bulk(p, hc);
    if (!fts_tree_slot(hc, root, p->a, pos->tree[0], pos->leaf[0], offset, bulk,
                       NULL, 0, NULL, NULL)) {
      fts_leaf_init(&f, hc, pos->tree[0], pos->leaf[0], offset, bulk);
      tree_build(hc, root, p->a, &a, offset, fts_leaf, &f, NULL, 0);
      memzero(&f, sizeof(f));
    }
    slh_t_absorb(&st, root, p->n);
  }
  slh_t_finish(&st, pk);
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
  if (pruned(p)) {
    // As leanSPHINCS, the pruning profile enters key derivation: PK.seed
    // and SK.prf come from SK.seed and the kept heights, so one seed gives
    // a separate key per profile and never reuses a WOTS key across them.
    slh_adrs a;
    slh_adrs_init(&a, vt->adrs_layout);
    slh_adrs_set_type(&a, ADRS_KEYS);
    uint32_t kept = 0;
    for (unsigned j = 0; j + 1 < p->d && j < 4; j++)
      kept |= p->live[j] << (8 * j);
    slh_adrs_set_word(&a, 1, p->live[p->d - 1]);
    slh_adrs_set_word(&a, 2, kept);
    uint8_t pk_seed[SLH_MAX_N];
    slh_adrs_set_word(&a, 3, 0);
    slh_prf(&hc, pk_seed, &a);
    slh_adrs_set_word(&a, 3, 1);
    slh_prf(&hc, key->sk_prf, &a);
    memcpy(key->pk_seed, pk_seed, n);
    key_ctx(&hc, p, vt, key);
  }
  *ctx = hc;
  memzero(&hc, sizeof(hc));
  return true;
}

static bool keygen_body(const slh_params *p, const slh_hash_vt *vt,
                        slh_key *key, const uint8_t *seed, uint8_t *top_cache) {
  slh_hash_ctx hc;
  if (!keygen_key(p, vt, key, &hc, seed)) return false;
  layer_root(p, &hc, p->d - 1, 0, 0, NULL, key->pk_root, top_cache, NULL);
  memzero(&hc, sizeof(hc));
  return true;
}

// One signing engine: with steps built, and none of what only the
// one-call path has (PORS+FP, per-root checks, the cycle profile), a
// signature in one call runs the steps in a loop instead of a second copy
// of the digest, FORS and layer code.
#define SLH_ONE_ENGINE \
  (SLH_HAVE_STEPS && !SLH_HAVE_PORS && !SLH_HAVE_ROOTS && !SLH_PROFILING)

#if SLH_ONE_ENGINE
static size_t sign_impl(const slh_params *p, const slh_hash_vt *vt,
                        const slh_hash_vt *vt2, const slh_key *key,
                        const uint8_t *msg, size_t msg_len,
                        const uint8_t *opt_rand, const uint8_t *top_cache,
                        slh_sub_cache *sub, uint8_t *sig) {
  (void)vt2;
  (void)sub;
  slh_sign_session s;
  if (!slh_sign_begin(&s, p, vt, key, msg, msg_len, opt_rand, top_cache, sig,
                      SLH_STEPS_FORS_ONCE)) {
    return 0;
  }
  int r;
  while ((r = slh_sign_step(&s)) > 0) {
  }
  if (r < 0) return 0;  // the step zeroed the session
  return slh_sign_finish(&s);
}
#else
// With vt2, per-root redundancy: every root a WOTS key will sign (the FORS
// public key and the roots of layers 0 .. d - 2) is built a second time
// with vt2 and compared before it is signed. The top root is signed by no
// one; a fault there only spoils the signature, which verification catches.
static size_t sign_impl(const slh_params *p, const slh_hash_vt *vt,
                        const slh_hash_vt *vt2, const slh_key *key,
                        const uint8_t *msg, size_t msg_len,
                        const uint8_t *opt_rand, const uint8_t *top_cache,
                        slh_sub_cache *sub, uint8_t *sig) {
#if !SLH_HAVE_ROOTS
  // No second backend, no sub cache: their code drops out.
  vt2 = NULL;
  sub = NULL;
#endif
  if (!slh_params_valid(p)) return 0;
  size_t n = p->n;
  slh_hash_ctx hc, hc2;
  if (!key_ctx(&hc, p, vt, key)) return 0;
  if (vt2 != NULL && !key_ctx(&hc2, p, vt2, key)) return 0;
  uint8_t again[SLH_MAX_N];
  uint8_t *out = sig;
  uint8_t digest[MAX_DIGEST];
  size_t m = digest_bytes(p);
  uint32_t idx[SLH_MAX_K];

  uint64_t t_sign = slh_prof_now();
  prof_target(NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL);

  // R, then the digest. R is ground (its last 4 bytes XOR a counter) until
  // the octopus path fits (PORS+FP) and every leaf is in a kept subtree
  // (pruned layers).
  uint8_t r[SLH_MAX_N];
  positions pos;
  uint64_t t_msg = slh_prof_now();
  prf_msg(p, &hc, key, opt_rand, msg, msg_len, r);
  for (uint32_t c = 0;; c++) {
    if (c == R_MAX_TRIES) goto fail;
    uint8_t rc[SLH_MAX_N];
    memcpy(rc, r, n);
    for (unsigned i = 0; i < 4 && c; i++)
      rc[n - 1 - i] ^= (uint8_t)(c >> (8 * i));
    h_msg(p, &hc, rc, key->pk_root, msg, msg_len, digest, m);
    parse_positions(p, digest, &pos);
    if (in_kept(p, &pos) &&
        (!IS_PORS(p) || (pors_indices(p, digest, idx) &&
                         octopus_count(idx, p->k, p->a) <= p->pors_nodes))) {
      memcpy(out, rc, n);
      break;
    }
  }
  slh_prof_add(&slh_prof.msg, t_msg);
  out += n;
  memset(out, 0, p->sibling_root);
  out += p->sibling_root;

  uint8_t node[SLH_MAX_N];

  uint64_t t_fts = slh_prof_now();
  // IS_PORS folds to false without SLH_HAVE_PORS (slh_params_valid refuses
  // PORS sets then), so the PORS+FP code is left out of such builds.
  if (!IS_PORS(p)) {
    slh_adrs roots;
    fts_adrs(&hc, &roots, SLH_ADRS_FORS_ROOTS, pos.tree[0], pos.leaf[0]);
    slh_stream st;
    uint64_t t0 = slh_prof_now();
    slh_t_begin(&st, &hc, &roots);
    slh_prof_add(&slh_prof.fts_tk, t0);
    for (unsigned i = 0; i < p->k; i++) {
      uint32_t leaf = (uint32_t)bits(digest, i * p->a, p->a);
      uint32_t offset = i << p->a;
      unsigned pi = i < SLH_PROF_TREES ? i : SLH_PROF_TREES - 1;
      prof_target(NULL, &slh_prof.fts_node[pi], &slh_prof.fts_prf[pi], NULL,
                  NULL, &slh_prof.fts_f[pi], &slh_prof.fts_leaves[pi],
                  &slh_prof.fts_nodes[pi]);
      t0 = slh_prof_now();
      fts_leaf_ctx f;
      bool bulk = fts_bulk(p, &hc);
      if (!bulk) fts_secret(&hc, pos.tree[0], pos.leaf[0], offset + leaf, out);
      if (!fts_tree_slot(&hc, node, p->a, pos.tree[0], pos.leaf[0], offset,
                         bulk, out + n, leaf, bulk ? out : NULL, NULL)) {
        fts_leaf_init(&f, &hc, pos.tree[0], pos.leaf[0], offset, bulk);
        f.want = leaf;
        f.sk_out = bulk ? out : NULL;
        slh_adrs a;
        fts_adrs(&hc, &a, SLH_ADRS_FORS_TREE, pos.tree[0], pos.leaf[0]);
        tree_build(&hc, node, p->a, &a, offset, fts_leaf, &f, out + n, leaf);
        memzero(&f, sizeof(f));
      }
      slh_prof_add(&slh_prof.fts_tree[pi], t0);
      prof_target(NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL);
      t0 = slh_prof_now();
      slh_t_absorb(&st, node, n);
      slh_prof_add(&slh_prof.fts_tk, t0);
      out += (p->a + 1) * n;
    }
    t0 = slh_prof_now();
    slh_t_finish(&st, node);
    slh_prof_add(&slh_prof.fts_tk, t0);
  } else {
    for (unsigned j = 0; j < p->k; j++) {
      fts_secret(&hc, pos.tree[0], pos.leaf[0], idx[j], out + j * n);
    }
    out += p->k * n;
    memset(out, 0, (size_t)p->pors_nodes * n);
    fts_leaf_ctx f;
    fts_leaf_init(&f, &hc, pos.tree[0], pos.leaf[0], 0, false);
    octopus_visit o = {idx, p->k, out, n};
    slh_adrs a;
    fts_adrs(&hc, &a, SLH_ADRS_FORS_TREE, pos.tree[0], pos.leaf[0]);
    prof_target(NULL, &slh_prof.fts_node[0], &slh_prof.fts_prf[0], NULL, NULL,
                &slh_prof.fts_f[0], &slh_prof.fts_leaves[0],
                &slh_prof.fts_nodes[0]);
    uint64_t t0 = slh_prof_now();
    oct_list ol;
    bool have = oct_list_init(&ol, idx, p->k, p->a, out, n);
    if (have && fts_tree_slot(&hc, node, p->a, pos.tree[0], pos.leaf[0], 0,
                              false, NULL, 0, NULL, &ol)) {
      // built by the backend
    } else if (have && SLH_VT(&hc)->opt_tree) {
      treehash_opt(&hc, node, p->a, &a, 0, fts_leaf, &f, NULL, 0, &ol);
    } else {
      treehash(&hc, node, p->a, &a, 0, fts_leaf, &f, NULL, 0, save_octopus, &o);
    }
    slh_prof_add(&slh_prof.fts_tree[0], t0);
    prof_target(NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL);
    out += (size_t)p->pors_nodes * n;
  }
  slh_prof_add(&slh_prof.fts_total, t_fts);
  if (vt2 != NULL) {
    prof_target(NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL);
    fts_pk(p, &hc2, &pos, again);
    if (memcmp(again, node, n) != 0) goto fail;
  }

  // The layer below the top from the caller's cache (slh_sub_cache).
  const uint8_t *sub_leaves = NULL, *sub_sig = NULL;
  bool use_sub = sub != NULL && p->d >= 2 && top_cache != NULL;
  if (use_sub) {
    sub->hit = false;
    sub->rejected = false;
    if (!sub->get(sub->ctx, pos.leaf[p->d - 1], &sub_leaves, &sub_sig)) {
      sub_leaves = sub_sig = NULL;
    }
    sub->hit = sub_leaves != NULL && sub_sig != NULL;
  }
  bool hit = use_sub && sub->hit;
  // Only a per-root signature fills: its root below the top was built twice
  // before the top key signs it, so no faulted root is ever stored.
  bool fill = use_sub && !hit && vt2 != NULL && sub->fill_leaves != NULL &&
              sub->fill_sig != NULL;

  for (unsigned j = 0; j < p->d; j++) {
    unsigned pj = j < SLH_PROF_LAYERS ? j : SLH_PROF_LAYERS - 1;
    uint64_t t_layer = slh_prof_now();
    bool top = j + 1u == p->d, below_top = use_sub && j + 2u == p->d;
    if (top && hit) {
      // The stored signature must turn the root just built from the stored
      // leaves into this top leaf; the top key itself signs nothing.
      uint8_t pk[SLH_MAX_N];
      if (!wots_pk_from_sig(p, &hc, j, pos.tree[j], pos.leaf[j], node, sub_sig,
                            pk) ||
          memcmp(pk, top_cache + (size_t)pos.leaf[j] * n, n) != 0) {
        sub->rejected = true;
        goto fail;
      }
      memcpy(out, sub_sig, wots_sig_bytes(p));
    } else if (!wots_sign(p, &hc, j, pos.tree[j], pos.leaf[j], node, out)) {
      goto fail;
    }
    if (top && fill) {
      memcpy(sub->fill_sig, out, wots_sig_bytes(p));
      sub->put(sub->ctx, pos.leaf[j], sub->fill_leaves, sub->fill_sig);
    }
    slh_prof_add(&slh_prof.ht_wsign[pj], t_layer);
    out += wots_sig_bytes(p);
    const uint8_t *cache =
        top ? top_cache : (below_top && hit ? sub_leaves : NULL);
    uint8_t *cache_out = below_top && fill ? sub->fill_leaves : NULL;
    prof_target(&slh_prof.ht_leaf[pj], &slh_prof.ht_node[pj],
                &slh_prof.ht_prf[pj], &slh_prof.ht_chain[pj],
                &slh_prof.ht_t[pj], NULL, &slh_prof.ht_leaves[pj],
                &slh_prof.ht_nodes[pj]);
    uint64_t t0 = slh_prof_now();
    layer_root(p, &hc, j, pos.tree[j], pos.leaf[j], out, node, cache_out,
               cache);
    slh_prof_add(&slh_prof.ht_tree[pj], t0);
    prof_target(NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL);
    // On a hit the stored top signature, checked against this root before
    // anything is released, replaces the second build of this layer.
    if (vt2 != NULL && j + 1u < p->d && !(below_top && hit)) {
      layer_root(p, &hc2, j, pos.tree[j], pos.leaf[j], NULL, again, NULL, NULL);
      if (memcmp(again, node, n) != 0) goto fail;
    }
    slh_prof_add(&slh_prof.ht_total[pj], t_layer);
    out += (size_t)p->height[j] * n;
  }
  slh_prof_add(&slh_prof.total, t_sign);
  memzero(&hc, sizeof(hc));
  memzero(&hc2, sizeof(hc2));
  return (size_t)(out - sig);
fail:
  memzero(&hc, sizeof(hc));
  memzero(&hc2, sizeof(hc2));
  return 0;
}
#endif  // SLH_ONE_ENGINE

#if SLH_HAVE_VERIFY
static bool verify_body(const slh_params *p, const slh_hash_vt *vt,
                        const uint8_t *pk_seed, const uint8_t *pk_root,
                        const uint8_t *msg, size_t msg_len, const uint8_t *sig,
                        size_t sig_len);
#endif

static size_t sign_checked_body(const slh_params *p, const slh_hash_vt *vt,
                                const slh_hash_vt *vt2, slh_sign_mode mode,
                                const slh_key *key, const uint8_t *msg,
                                size_t msg_len, const uint8_t *opt_rand,
                                const uint8_t *top_cache, slh_sub_cache *sub,
                                uint8_t *sig) {
  // An invalid set has no defined signature size to wipe on failure.
  if (!slh_params_valid(p)) return 0;
#if !SLH_HAVE_REDUNDANT && !SLH_HAVE_VERIFY
  // Only the fast mode in this build.
  (void)vt2;
  if (mode != SLH_SIGN_FAST) return 0;
  return sign_impl(p, vt, NULL, key, msg, msg_len, opt_rand, top_cache, sub,
                   sig);
#else
  // The modes this build has: SLH_SIGN_VERIFIED needs verify, the
  // redundant ones the redundant computation.
  if ((mode == SLH_SIGN_VERIFIED && !SLH_HAVE_VERIFY) ||
      (mode == SLH_SIGN_REDUNDANT && !SLH_HAVE_REDUNDANT) ||
      (mode == SLH_SIGN_ROOTS && !SLH_HAVE_ROOTS)) {
    return 0;
  }
  size_t len =
      sign_impl(p, vt, mode == SLH_SIGN_ROOTS ? (vt2 != NULL ? vt2 : vt) : NULL,
                key, msg, msg_len, opt_rand, top_cache, sub, sig);
  if (mode == SLH_SIGN_FAST) return len;
  if (len == 0) goto fail;
  uint8_t d1[SHA256_DIGEST_LENGTH] = {0}, d2[SHA256_DIGEST_LENGTH] = {0};
  if (SLH_HAVE_REDUNDANT && mode == SLH_SIGN_REDUNDANT) {
    // The second pass overwrites the first; a fault in either changes its
    // digest. Equal digests of different signatures would need a SHA-256
    // collision.
    sha256_Raw(sig, len, d1);
    size_t len2 = sign_impl(p, vt2 != NULL ? vt2 : vt, NULL, key, msg, msg_len,
                            opt_rand, top_cache, sub, sig);
    sha256_Raw(sig, len, d2);
    if (len2 != len || memcmp(d1, d2, sizeof(d1)) != 0) goto fail;
  }
#if SLH_HAVE_VERIFY
  if (!verify_body(p, vt, key->pk_seed, key->pk_root, msg, msg_len, sig, len)) {
    goto fail;
  }
#endif
  // Again, so that one skipped branch above does not release a signature.
  if (mode == SLH_SIGN_REDUNDANT && memcmp(d1, d2, sizeof(d1)) != 0) goto fail;
  return len;
fail:
  memzero(sig, slh_sig_bytes(p));
  return 0;
#endif
}

#if SLH_HAVE_VERIFY
static bool verify_body(const slh_params *p, const slh_hash_vt *vt,
                        const uint8_t *pk_seed, const uint8_t *pk_root,
                        const uint8_t *msg, size_t msg_len, const uint8_t *sig,
                        size_t sig_len) {
  size_t n = p->n;
  if (!slh_params_valid(p) || sig_len != slh_sig_bytes(p)) return false;
  slh_hash_ctx hc;
  slh_hash_init(&hc, vt, p->n, pk_seed, NULL);
  uint8_t digest[MAX_DIGEST];
  h_msg(p, &hc, sig, pk_root, msg, msg_len, digest, digest_bytes(p));
  const uint8_t *in = sig + n + p->sibling_root;
  positions pos;
  parse_positions(p, digest, &pos);
  uint8_t node[SLH_MAX_N];

  if (!IS_PORS(p)) {
    slh_adrs roots;
    fts_adrs(&hc, &roots, SLH_ADRS_FORS_ROOTS, pos.tree[0], pos.leaf[0]);
    slh_stream st;
    slh_t_begin(&st, &hc, &roots);
    for (unsigned i = 0; i < p->k; i++) {
      uint32_t leaf = (uint32_t)bits(digest, i * p->a, p->a);
      uint32_t offset = i << p->a;
      uint8_t root[SLH_MAX_N];
      fts_leaf_from_secret(&hc, pos.tree[0], pos.leaf[0], offset + leaf, in,
                           root);
      slh_adrs a;
      fts_adrs(&hc, &a, SLH_ADRS_FORS_TREE, pos.tree[0], pos.leaf[0]);
      climb(&hc, root, leaf, in + n, p->a, &a, offset);
      slh_t_absorb(&st, root, n);
      in += (p->a + 1) * n;
    }
    slh_t_finish(&st, node);
  } else {
    uint32_t idx[SLH_MAX_K];
    if (!pors_indices(p, digest, idx) ||
        octopus_count(idx, p->k, p->a) > p->pors_nodes) {
      return false;
    }
    pors_root(p, &hc, pos.tree[0], pos.leaf[0], idx, in, in + p->k * n, node);
    in += (size_t)(p->k + p->pors_nodes) * n;
  }

  for (unsigned j = 0; j < p->d; j++) {
    uint8_t leaf_node[SLH_MAX_N];
    if (!wots_pk_from_sig(p, &hc, j, pos.tree[j], pos.leaf[j], node, in,
                          leaf_node)) {
      return false;
    }
    in += wots_sig_bytes(p);
    slh_adrs a;
    slh_adrs_init(&a, vt->adrs_layout);
    slh_adrs_set_layer(&a, j);
    slh_adrs_set_tree(&a, pos.tree[j]);
    slh_adrs_set_type(&a, SLH_ADRS_TREE);
    climb(&hc, leaf_node, pos.leaf[j], in, p->height[j], &a, 0);
    memcpy(node, leaf_node, n);
    in += (size_t)p->height[j] * n;
  }
  return memcmp(node, pk_root, n) == 0;
}
#endif  // SLH_HAVE_VERIFY

// ---------------------------------------------------------------------------
// USB during computation
// ---------------------------------------------------------------------------

// The USB interrupt (start-of-frame every 125 us on high-speed USB) costs a
// signature about 8% of its time (Safe 7, prodtest slh-irq-usb: 128s on the
// HASH peripheral 4,331 ms with it, 3,985 ms without). By default the public
// entry points mask it in the NVIC for the whole computation, other
// interrupts stay on. The link stays up and the controller NAKs meanwhile;
// requests are handled afterwards, but a host that times out sooner than the
// signature takes sees no answer. A nesting depth lets the entry points call
// each other (slh_sign_checked verifies through the same guard).
#ifdef SLH_USB_GUARD
#include <trezor_bsp.h>
#if defined(USB_OTG_HS)
#define SLH_USB_IRQN OTG_HS_IRQn
#elif defined(USB_OTG_FS)
#define SLH_USB_IRQN OTG_FS_IRQn
#endif
#endif

static slh_usb_policy g_usb_policy = SLH_USB_MASKED;
static uint32_t g_quiet_depth;
static bool g_quiet_masked;

void slh_set_usb_policy(slh_usb_policy policy) { g_usb_policy = policy; }

slh_usb_policy slh_get_usb_policy(void) { return g_usb_policy; }

bool slh_usb_quiet_active(void) { return g_quiet_masked; }

static void quiet_enter(void) {
  if (g_quiet_depth++ != 0) return;
  g_quiet_masked = false;
#ifdef SLH_USB_IRQN
  if (g_usb_policy == SLH_USB_MASKED && NVIC_GetEnableIRQ(SLH_USB_IRQN)) {
    NVIC_DisableIRQ(SLH_USB_IRQN);
    g_quiet_masked = true;
  }
#endif
}

static void quiet_leave(void) {
  if (g_quiet_depth == 0 || --g_quiet_depth != 0) return;
#ifdef SLH_USB_IRQN
  if (g_quiet_masked) NVIC_EnableIRQ(SLH_USB_IRQN);
#endif
  g_quiet_masked = false;
}

bool slh_keygen(const slh_params *p, const slh_hash_vt *vt, slh_key *key,
                const uint8_t *seed, uint8_t *top_cache) {
  quiet_enter();
  bool ok = keygen_body(p, vt, key, seed, top_cache);
  quiet_leave();
  return ok;
}

size_t slh_sign(const slh_params *p, const slh_hash_vt *vt, const slh_key *key,
                const uint8_t *msg, size_t msg_len, const uint8_t *opt_rand,
                const uint8_t *top_cache, uint8_t *sig) {
  quiet_enter();
  size_t len =
      sign_impl(p, vt, NULL, key, msg, msg_len, opt_rand, top_cache, NULL, sig);
  quiet_leave();
  return len;
}

#if SLH_HAVE_STEPS
// ---------------------------------------------------------------------------
// Signing in steps (slh_sign.h): the same work as sign_impl's FORS and
// plain-layer paths, cut at FORS trees and layers.
// ---------------------------------------------------------------------------

_Static_assert(SLH_SIGN_MAX_DIGEST == MAX_DIGEST, "digest buffer");

#if !SLH_STEPS_UNIFORM
// Hash units of one WOTS leaf (secrets, chains, T) and of a tree with
// 2^live leaves of `leaf` units each, plus the pruned levels' surrogates.
static uint32_t wots_leaf_units(const slh_params *p) {
  return p->wots.len * p->wots.w + 1;
}

static uint32_t tree_units(unsigned live, unsigned height, uint32_t leaf) {
  uint32_t leaves = (uint32_t)1 << live;
  return leaves * leaf + (leaves - 1) + 2 * (height - live);
}

// Steps 0 .. fors_steps - 1 are FORS: a tree each (the last also hashing
// the roots), or all k trees and the roots in one (SLH_STEPS_FORS_ONCE);
// then the layers.
// Hash units of a verification: FORS leaves and paths, the roots' hash,
// each layer's chains (half on average) and path.
static uint32_t verify_units(const slh_params *p) {
  uint32_t u = p->k * (p->a + 2u) + 1;
  for (unsigned j = 0; j < p->d; j++) {
    u += p->wots.len * (p->wots.w - 1) / 2 + 1 + p->height[j];
  }
  return u;
}

static uint32_t pass_units(const slh_sign_session *s, unsigned step);

static uint32_t step_units(const slh_sign_session *s, unsigned step) {
  if (s->redundant) {
    if (step == 2u * s->pass_steps) return verify_units(s->p);
    return pass_units(s, step % s->pass_steps);
  }
  return pass_units(s, step);
}

static uint32_t pass_units(const slh_sign_session *s, unsigned step) {
  const slh_params *p = s->p;
  uint32_t tree = tree_units(p->a, p->a, 2);
  if (step < s->fors_steps) {
    if (s->fors_steps == 1) return p->k * tree + p->k;
    return step + 1u == p->k ? tree + p->k : tree;
  }
  unsigned j = step - s->fors_steps;
  bool cached = j + 1u == p->d && s->top_cache != NULL;
  uint32_t sign = p->wots.len * (p->wots.w - 1) / 2;
  return sign +
         tree_units(p->live[j], p->height[j], cached ? 0 : wots_leaf_units(p));
}
#else
// SLH_STEPS_UNIFORM: the progress counts steps, not the hash work in them.
static uint32_t step_units(const slh_sign_session *s, unsigned step) {
  (void)s;
  (void)step;
  return 1;
}
#endif

// R, the message digest and the positions into the session, R into sig.
static bool steps_digest(slh_sign_session *s, const slh_params *p,
                         const slh_key *key, const uint8_t *msg, size_t msg_len,
                         const uint8_t *opt_rand, uint8_t *sig) {
  size_t n = p->n, m = digest_bytes(p);
  positions pos;
  uint8_t r[SLH_MAX_N];
  bool found = false;
  prf_msg(p, &s->hc, key, opt_rand, msg, msg_len, r);
  for (uint32_t c = 0; c < R_MAX_TRIES; c++) {
    uint8_t rc[SLH_MAX_N];
    memcpy(rc, r, n);
    for (unsigned i = 0; i < 4 && c; i++)
      rc[n - 1 - i] ^= (uint8_t)(c >> (8 * i));
    h_msg(p, &s->hc, rc, key->pk_root, msg, msg_len, s->digest, m);
    parse_positions(p, s->digest, &pos);
    if (in_kept(p, &pos)) {
      memcpy(sig, rc, n);
      found = true;
      break;
    }
  }
  memzero(r, sizeof(r));
  if (!found) return false;
  memcpy(s->tree, pos.tree, sizeof(s->tree));
  memcpy(s->leaf, pos.leaf, sizeof(s->leaf));
  return true;
}

#if SLH_HAVE_REDUNDANT
// The message digest and the positions derived again from R in sig, for a
// redundant second pass: a fault on the ones the first pass used shows as
// a difference between the passes. (R itself is not derived again: a
// fault on it before the digest gives a valid signature with another
// randomizer, after it a digest that verify rejects.)
static bool steps_redigest(slh_sign_session *s) {
  const slh_params *p = s->p;
  positions pos;
  h_msg(p, &s->hc, s->sig, s->pk_root, s->msg, s->msg_len, s->digest,
        digest_bytes(p));
  parse_positions(p, s->digest, &pos);
  if (!in_kept(p, &pos)) return false;
  memcpy(s->tree, pos.tree, sizeof(s->tree));
  memcpy(s->leaf, pos.leaf, sizeof(s->leaf));
  return true;
}
#endif

bool slh_sign_begin(slh_sign_session *s, const slh_params *p,
                    const slh_hash_vt *vt, const slh_key *key,
                    const uint8_t *msg, size_t msg_len, const uint8_t *opt_rand,
                    const uint8_t *top_cache, uint8_t *sig,
                    slh_sign_steps steps) {
  memzero(s, sizeof(*s));
  if (!slh_params_valid(p) || p->fts != SLH_FTS_FORS) return false;
  if ((steps & ~(SLH_STEPS_FORS_ONCE | SLH_STEPS_REDUNDANT)) != 0 ||
      ((steps & SLH_STEPS_REDUNDANT) && !SLH_HAVE_REDUNDANT)) {
    return false;
  }
  if (!key_ctx(&s->hc, p, vt, key)) return false;
  size_t n = p->n;
  quiet_enter();
  bool found = steps_digest(s, p, key, msg, msg_len, opt_rand, sig);
  quiet_leave();
  if (!found) {
    memzero(s, sizeof(*s));
    return false;
  }
  memset(sig + n, 0, p->sibling_root);
  s->p = p;
  s->top_cache = top_cache;
  s->sig = sig;
  s->off = n + p->sibling_root;
  s->fors_steps =
      (SLH_STEPS_FORS_ONE || (steps & SLH_STEPS_FORS_ONCE)) ? 1 : p->k;
  s->pass_steps = (uint16_t)(s->fors_steps + p->d);
  s->steps = s->pass_steps;
#if SLH_HAVE_REDUNDANT
  if (steps & SLH_STEPS_REDUNDANT) {
    s->redundant = true;
    s->steps = (uint16_t)(2 * s->pass_steps + 1);
    memcpy(s->pk_root, key->pk_root, n);
    s->msg = msg;
    s->msg_len = msg_len;
  }
#endif
  for (unsigned i = 0; i < s->steps; i++) s->total += step_units(s, i);
  s->active = true;
  return true;
}

// FORS tree i: its secret leaf and auth path into sig, its root kept; the
// last tree also hashes the roots into the FORS public key.
static void sign_step_fors(slh_sign_session *s, unsigned i) {
  const slh_params *p = s->p;
  size_t n = p->n;
  uint8_t *out = s->sig + s->off;
  uint32_t leaf = (uint32_t)bits(s->digest, i * p->a, p->a);
  uint32_t offset = i << p->a;
  bool bulk = fts_bulk(p, &s->hc);
  if (!bulk) fts_secret(&s->hc, s->tree[0], s->leaf[0], offset + leaf, out);
  if (!fts_tree_slot(&s->hc, s->roots[i], p->a, s->tree[0], s->leaf[0], offset,
                     bulk, out + n, leaf, bulk ? out : NULL, NULL)) {
    fts_leaf_ctx f;
    fts_leaf_init(&f, &s->hc, s->tree[0], s->leaf[0], offset, bulk);
    f.want = leaf;
    f.sk_out = bulk ? out : NULL;
    slh_adrs a;
    fts_adrs(&s->hc, &a, SLH_ADRS_FORS_TREE, s->tree[0], s->leaf[0]);
    tree_build(&s->hc, s->roots[i], p->a, &a, offset, fts_leaf, &f, out + n,
               leaf);
    memzero(&f, sizeof(f));
  }
  s->off += (p->a + 1) * n;
  if (i + 1u == p->k) {
    slh_adrs roots;
    fts_adrs(&s->hc, &roots, SLH_ADRS_FORS_ROOTS, s->tree[0], s->leaf[0]);
    slh_stream st;
    slh_t_begin(&st, &s->hc, &roots);
    for (unsigned t = 0; t < p->k; t++) slh_t_absorb(&st, s->roots[t], n);
    slh_t_finish(&st, s->node);
  }
}

int slh_sign_step(slh_sign_session *s) {
  if (!s->active) return -1;
  const slh_params *p = s->p;
  unsigned step = s->step;
  bool ok = true;
#if SLH_HAVE_REDUNDANT
  if (s->redundant) {
    if (step == 2u * s->pass_steps) {
      // Both passes equal, and (with SLH_HAVE_VERIFY) the signature
      // verifies.
      uint8_t second[32];
      sha256_Raw(s->sig, s->off, second);
      quiet_enter();
      ok = memcmp(second, s->first, sizeof(second)) == 0;
#if SLH_HAVE_VERIFY
      ok = ok && verify_body(p, s->hc.vt, s->hc.pk_seed, s->pk_root, s->msg,
                             s->msg_len, s->sig, s->off);
#endif
      quiet_leave();
      ok = ok && memcmp(second, s->first, sizeof(second)) == 0;
      memzero(second, sizeof(second));
      if (!ok) {
        memzero(s->sig, s->off);
        memzero(s, sizeof(*s));
        return -1;
      }
      s->done += step_units(s, step);
      s->step++;
      return 0;
    }
    step %= s->pass_steps;  // the second pass repeats the first
  }
#endif
  quiet_enter();
  if (step < s->fors_steps) {
    if (SLH_STEPS_FORS_ONE || s->fors_steps == 1) {
      for (unsigned i = 0; i < p->k; i++) sign_step_fors(s, i);
    } else {
      sign_step_fors(s, step);
    }
  } else {
    unsigned j = step - s->fors_steps;
    bool top = j + 1u == p->d;
    ok = wots_sign(p, &s->hc, j, s->tree[j], s->leaf[j], s->node,
                   s->sig + s->off);
    if (ok) {
      s->off += wots_sig_bytes(p);
      layer_root(p, &s->hc, j, s->tree[j], s->leaf[j], s->sig + s->off, s->node,
                 NULL, top ? s->top_cache : NULL);
      s->off += (size_t)p->height[j] * p->n;
    }
  }
  quiet_leave();
  if (!ok) {
    memzero(s, sizeof(*s));
    return -1;
  }
  s->done += step_units(s, s->step);
  s->step++;
#if SLH_HAVE_REDUNDANT
  if (s->redundant && s->step == s->pass_steps) {
    // First pass done: keep its digest, sign again into the same buffer,
    // from the message digest and the positions derived again (a message
    // changed in between fails the comparison).
    sha256_Raw(s->sig, s->off, s->first);
    quiet_enter();
    bool again = steps_redigest(s);
    quiet_leave();
    if (!again) {
      memzero(s->sig, s->off);
      memzero(s, sizeof(*s));
      return -1;
    }
    memset(s->sig + p->n, 0, p->sibling_root);
    s->off = p->n + p->sibling_root;
  }
#endif
  return s->step < s->steps ? 1 : 0;
}

size_t slh_sign_finish(slh_sign_session *s) {
  size_t len = s->active && s->step == s->steps ? s->off : 0;
  memzero(s, sizeof(*s));
  return len;
}

void slh_sign_abort(slh_sign_session *s) { memzero(s, sizeof(*s)); }

// ---------------------------------------------------------------------------
// Key generation in steps (slh_sign.h): the top layer's kept leaves into
// the cache, a slice per step, the last also hashing the root from it.
// ---------------------------------------------------------------------------

#define KEYGEN_STEPS 8

// Leaves [first, end) of step i of s->steps, over the 2^live kept leaves.
static uint32_t keygen_slice_end(const slh_keygen_session *s, unsigned i) {
  uint32_t leaves = (uint32_t)1 << s->p->live[s->p->d - 1];
  return (uint32_t)(((uint64_t)leaves * (i + 1)) / s->steps);
}

static uint32_t keygen_step_units(const slh_keygen_session *s, unsigned i) {
#if SLH_STEPS_UNIFORM
  (void)s;
  (void)i;
  return 1;
#else
  const slh_params *p = s->p;
  uint32_t first = i == 0 ? 0 : keygen_slice_end(s, i - 1);
  uint32_t u = (keygen_slice_end(s, i) - first) * wots_leaf_units(p);
  if (i + 1u == s->steps) {
    u += tree_units(p->live[p->d - 1], p->height[p->d - 1], 0);
  }
  return u;
#endif
}

bool slh_keygen_begin(slh_keygen_session *s, const slh_params *p,
                      const slh_hash_vt *vt, const uint8_t *seed,
                      uint8_t *top_cache) {
  memzero(s, sizeof(*s));
  if (top_cache == NULL) return false;
  quiet_enter();
  bool ok = keygen_key(p, vt, &s->key, &s->hc, seed);
  quiet_leave();
  if (!ok) {
    memzero(s, sizeof(*s));
    return false;
  }
  uint32_t leaves = (uint32_t)1 << p->live[p->d - 1];
  s->p = p;
  s->top_cache = top_cache;
  s->steps = (uint16_t)(leaves < KEYGEN_STEPS ? leaves : KEYGEN_STEPS);
  for (unsigned i = 0; i < s->steps; i++) s->total += keygen_step_units(s, i);
  s->active = true;
  return true;
}

int slh_keygen_step(slh_keygen_session *s) {
  if (!s->active || s->step >= s->steps) return -1;
  const slh_params *p = s->p;
  unsigned top = p->d - 1u;
  uint32_t end = keygen_slice_end(s, s->step);
  quiet_enter();
  for (uint32_t idx = s->next; idx < end; idx++) {
    slh_wots_leaf(&s->hc, s->top_cache + (size_t)idx * p->n, &p->wots, top, 0,
                  idx);
  }
  if (s->step + 1u == s->steps) {
    layer_root(p, &s->hc, top, 0, 0, NULL, s->key.pk_root, NULL, s->top_cache);
  }
  quiet_leave();
  s->next = end;
  s->done += keygen_step_units(s, s->step);
  s->step++;
  return s->step < s->steps ? 1 : 0;
}

bool slh_keygen_finish(slh_keygen_session *s, slh_key *key) {
  bool ok = s->active && s->step == s->steps;
  if (ok) *key = s->key;
  memzero(s, sizeof(*s));
  return ok;
}

void slh_keygen_abort(slh_keygen_session *s) { memzero(s, sizeof(*s)); }

#endif  // SLH_HAVE_STEPS

size_t slh_sign_checked(const slh_params *p, const slh_hash_vt *vt,
                        const slh_hash_vt *vt2, slh_sign_mode mode,
                        const slh_key *key, const uint8_t *msg, size_t msg_len,
                        const uint8_t *opt_rand, const uint8_t *top_cache,
                        slh_sub_cache *sub, uint8_t *sig) {
  quiet_enter();
  size_t len = sign_checked_body(p, vt, vt2, mode, key, msg, msg_len, opt_rand,
                                 top_cache, sub, sig);
  quiet_leave();
  return len;
}

#if SLH_HAVE_VERIFY
bool slh_verify(const slh_params *p, const slh_hash_vt *vt,
                const uint8_t *pk_seed, const uint8_t *pk_root,
                const uint8_t *msg, size_t msg_len, const uint8_t *sig,
                size_t sig_len) {
  quiet_enter();
  bool ok = verify_body(p, vt, pk_seed, pk_root, msg, msg_len, sig, sig_len);
  quiet_leave();
  return ok;
}
#endif  // SLH_HAVE_VERIFY
