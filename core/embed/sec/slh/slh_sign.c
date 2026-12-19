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

#include <sec/slh_sign.h>

#include "hmac.h"
#include "memzero.h"
#include "sha2.h"
#include "sha3.h"
#include "slh_hash_internal.h"
#if SLH_HAVE_BONSAI
#include "blake2b.h"
#include "blake2s.h"
#endif

// Address types beyond FIPS 205, for the cost models only.
#define ADRS_WOTSC_ENCODE 7
#define ADRS_MSG_DIGEST 8
#define ADRS_MSG_RANDOM 9
#define ADRS_SURROGATE 10  // pruned levels: word 3 = the level
#define ADRS_KEYS 11       // key derivation of a pruned profile

#define WOTSC_MAX_TRIES (1u << 20)
#define R_MAX_TRIES (1u << 16)  // grinding R: pruned layers

// The features only some sets use, as constants where no built set needs
// them (slh_config.h), so their code drops out.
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
    .k = 14,
    .a = 12,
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
    .k = 10,
    .a = 13,
};
#endif

#if SLH_HAVE_BONSAI
// Bonsai, ZIP 274 (zcash/zips, zip-0274.md; valargroup/bonsai 3ce1dfa,
// ZPQ-B2SB-160): layers 8/8/16 of which a regular key keeps 7/7/9, WOTS+C
// with 53 3-bit digits after one zero bit, digit sum 232, FORS 18 x 2^10.
const slh_params slh_params_bonsai = {
    .name = "bonsai",
    .n = 20,
    .d = 3,
    .height = {8, 8, 16},
    .live = {7, 7, 9},
    .wots = {53, 8, 0},
    .wotsc_sum = 232,
    .wotsc_zero = 1,
    .k = 18,
    .a = 10,
    .msg_mode = SLH_MSG_ZIP274,
};
// The high-volume ("custody") key: the same trees, every one in full.
const slh_params slh_params_bonsai_custody = {
    .name = "bonsai-custody",
    .n = 20,
    .d = 3,
    .height = {8, 8, 16},
    .live = {8, 8, 16},
    .wots = {53, 8, 0},
    .wotsc_sum = 232,
    .wotsc_zero = 1,
    .k = 18,
    .a = 10,
    .msg_mode = SLH_MSG_ZIP274,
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
    .k = 16,
    .a = 10,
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
#if SLH_HAVE_SHRINCS
    &slh_params_shrincs,
#endif
#if SLH_HAVE_BONSAI
    &slh_params_bonsai,
#endif
#if SLH_HAVE_LEAN
    &slh_params_lean,
#endif
};
const size_t slh_params_count =
    sizeof(slh_params_all) / sizeof(slh_params_all[0]);

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

static unsigned log2_w(const slh_params *p) {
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
  return (size_t)p->k * (p->a + 1) * p->n;
}

static unsigned total_height(const slh_params *p) {
  unsigned h = 0;
  for (unsigned j = 0; j < p->d; j++) h += p->height[j];
  return h;
}

size_t slh_sig_bytes(const slh_params *p) {
  size_t len = p->n + fts_sig_bytes(p);
  for (unsigned j = 0; j < p->d; j++) {
    len += wots_sig_bytes(p) + (size_t)p->height[j] * p->n;
  }
  return len;
}

size_t slh_top_cache_bytes(const slh_params *p) {
  return ((size_t)1 << p->live[p->d - 1]) * p->n;
}

// Digest layout as FIPS 205: few-time indices, then the tree and leaf
// index of the bottom layer.
static size_t fts_digest_bytes(const slh_params *p) {
  return (p->k * p->a + 7u) / 8;
}

static size_t digest_bytes(const slh_params *p) {
  unsigned tree_bits = total_height(p) - p->height[0];
  return fts_digest_bytes(p) + (tree_bits + 7) / 8 + (p->height[0] + 7) / 8;
}

#define MAX_DIGEST SLH_SIGN_MAX_DIGEST

// Bytes of SK.seed and SK.prf.
static size_t sk_len(const slh_params *p) {
  return p->sk_len ? p->sk_len : p->n;
}

// A hash context with the key's seeds; false where the backend cannot take
// an SK.seed longer than n.
static bool key_ctx(slh_hash_ctx *hc, const slh_params *p,
                    const slh_hash_vt *vt, const slh_key *key) {
  if (sk_len(p) != p->n && !vt->long_sk) return false;
  if (vt->max_n != 0 && p->n > vt->max_n) return false;
  slh_hash_init(hc, vt, p->n, key->pk_seed, key->sk_seed);
  slh_hash_set_sk(hc, key->sk_seed, (uint8_t)sk_len(p));
#if SLH_HAVE_BONSAI
  if (p->msg_mode == SLH_MSG_ZIP274) memcpy(hc->sk_prf, key->sk_prf, p->n);
#endif
  return true;
}

bool slh_params_valid(const slh_params *p) {
  // A set needing code this build leaves out (slh_config.h).
  if ((!SLH_HAVE_WOTSC && p->wotsc_sum != 0) ||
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
  if (w != 4 && w != 8 && w != 16) return false;
  unsigned lw = log2_w(p);
  if (len < 1 || len > 64) return false;
  // The buffers sized by the profile hold a WOTS key of len chains of n.
  if ((size_t)len * p->n > (size_t)SLH_MAX_WOTS_LEN * SLH_MAX_N) return false;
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
  if (p->sk_len != 0 && (p->sk_len < p->n || p->sk_len > SLH_MAX_N)) {
    return false;
  }
  if (p->msg_mode > SLH_MSG_ZIP274 ||
      (p->msg_mode == SLH_MSG_ZIP274 &&
       (!SLH_HAVE_BONSAI || p->n != 20 || digest_bytes(p) > 64 ||
        total_height(p) > 32))) {
    return false;
  }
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

#if SLH_HASH_KECCAK && SLH_SHAKE_MLDSA
// The message hashes on ML-DSA's SHAKE256: one sponge in the image.
typedef slh_mldsa_shake256ctx shake_t;

static void shake_begin(shake_t *k) { mldsa_shake256_init(k); }

static void shake_absorb(shake_t *k, const uint8_t *in, size_t len) {
  mldsa_shake256_absorb(k, in, len);
}

static void shake_squeeze(shake_t *k, uint8_t *out, size_t len) {
  mldsa_shake256_finalize(k);
  mldsa_shake256_squeeze(out, len, k);
  mldsa_shake256_release(k);
}
#elif SLH_HASH_KECCAK
typedef struct {
  uint64_t s[25];
  unsigned pos;
} shake_t;

static void shake_begin(shake_t *k) { memset(k, 0, sizeof(*k)); }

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

#if SLH_HAVE_BONSAI
// ---------------------------------------------------------------------------
// ZIP 274 (Bonsai): its own message digest, randomizer, positions, digit
// hash and derived siblings, on trezor-crypto's BLAKE2 (zip-0274.md, "Hash
// functions", "Signing"). F, H and T stay the backend's.
// ---------------------------------------------------------------------------

static const uint8_t ZIP_MSG[16] = "ZPQMSGv1";
static const uint8_t ZIP_DGS[16] = "ZPQDGSv1";
static const uint8_t ZIP_RND[16] = "ZPQRNDv1";
static const uint8_t ZIP_PRN[16] = "ZPQPRNv1";
static const uint8_t ZIP_WOT[8] = {'Z', 'P', 'Q', 'W', 'O', 'T', 'v', '1'};

static bool zip274(const slh_params *p) {
  return p->msg_mode == SLH_MSG_ZIP274;
}

// D = BLAKE2b^DGS(R || S || BLAKE2b^MSG(R || S || PK.root || M')), 64 bytes.
static void zip_digest(const slh_hash_ctx *hc, const uint8_t *r,
                       const uint8_t *pk_root, const uint8_t *msg,
                       size_t msg_len, uint8_t d[64]) {
  size_t n = hc->n;
  uint8_t inner[64];
  blake2b_state b;
  blake2b_InitPersonal(&b, 64, ZIP_MSG, sizeof(ZIP_MSG));
  blake2b_Update(&b, r, n);
  blake2b_Update(&b, hc->pk_seed, n);
  blake2b_Update(&b, pk_root, n);
  blake2b_Update(&b, msg, msg_len);
  blake2b_Final(&b, inner, sizeof(inner));
  blake2b_InitPersonal(&b, 64, ZIP_DGS, sizeof(ZIP_DGS));
  blake2b_Update(&b, r, n);
  blake2b_Update(&b, hc->pk_seed, n);
  blake2b_Update(&b, inner, sizeof(inner));
  blake2b_Final(&b, d, 64);
}

// Randomizer candidates: BLAKE2b^RND keyed with SK.prf over S || M' || c.
// The state after M' is kept; each candidate appends its counter.
static void zip_rnd_begin(blake2b_state *b, const slh_hash_ctx *hc,
                          const uint8_t *sk_prf, const uint8_t *msg,
                          size_t msg_len) {
  blake2b_InitKeyPersonal(b, 64, sk_prf, hc->n, ZIP_RND, sizeof(ZIP_RND));
  blake2b_Update(b, hc->pk_seed, hc->n);
  blake2b_Update(b, msg, msg_len);
}

static void zip_rnd(const blake2b_state *base, uint32_t c, uint8_t *r,
                    size_t n) {
  blake2b_state b = *base;
  uint8_t cb[4], out[64];
  slh_store32(cb, c);
  blake2b_Update(&b, cb, sizeof(cb));
  blake2b_Final(&b, out, sizeof(out));
  memcpy(r, out, n);
  memzero(out, sizeof(out));
  memzero(&b, sizeof(b));
}

// Derived sibling at height z of a pruned tree: BLAKE2b^PRN keyed with
// SK.prf over S || A, A of type 2 at the layer and tree, words (0, z, 1).
static void zip_sibling(const slh_hash_ctx *hc, unsigned layer, uint64_t tree,
                        unsigned z, uint8_t *out) {
  slh_adrs a;
  slh_adrs_init(&a, SLH_ADRS_COMPRESSED);
  slh_adrs_set_layer(&a, layer);
  slh_adrs_set_tree(&a, tree);
  slh_adrs_set_type(&a, SLH_ADRS_TREE);
  slh_adrs_set_word(&a, 2, z);
  slh_adrs_set_word(&a, 3, 1);
  blake2b_state b;
  uint8_t full[64];
  blake2b_InitKeyPersonal(&b, 64, hc->sk_prf, hc->n, ZIP_PRN, sizeof(ZIP_PRN));
  blake2b_Update(&b, hc->pk_seed, hc->n);
  blake2b_Update(&b, a.b, a.len);
  blake2b_Final(&b, full, sizeof(full));
  memcpy(out, full, hc->n);
  memzero(full, sizeof(full));
  memzero(&b, sizeof(b));
}

// Digit hash G = BLAKE2s^WOT(S || A || V || c) of the value V signed by the
// one-time key (layer, tree, leaf), A of type 0 with words (leaf, 0, 0).
// Its 66 bytes end with the counter's low half in a second block: the
// first block (and the counter's next byte) is kept between calls with the
// same upper 24 bits, so a counter costs one compression.
typedef struct {
  blake2s_state base;  // after S || A || V || c[0..2] || c[2]
  uint32_t upper;      // c >> 8 that base holds; UINT32_MAX: none yet
  uint8_t block[63];   // S || A || V (n = 20: 62 bytes)
  uint8_t prefix;
} zip_digits;

static void zip_digits_init(zip_digits *z, const slh_hash_ctx *hc,
                            unsigned layer, uint64_t tree, uint32_t leaf,
                            const uint8_t *v) {
  slh_adrs a;
  slh_adrs_init(&a, SLH_ADRS_COMPRESSED);
  slh_adrs_set_layer(&a, layer);
  slh_adrs_set_tree(&a, tree);
  slh_adrs_set_type(&a, SLH_ADRS_WOTS_HASH);
  slh_adrs_set_word(&a, 1, leaf);
  size_t n = hc->n;
  memcpy(z->block, hc->pk_seed, n);
  memcpy(z->block + n, a.b, a.len);
  memcpy(z->block + n + a.len, v, n);
  z->prefix = (uint8_t)(2 * n + a.len);
  z->upper = UINT32_MAX;
}

static void zip_digit_hash(zip_digits *z, uint32_t c, uint8_t g[32]) {
  uint8_t cb[4];
  slh_store32(cb, c);
  if (z->upper != c >> 8) {
    // The first 64 bytes and one more: trezor-crypto compresses a block
    // only once input follows it.
    blake2s_InitPersonal(&z->base, 32, ZIP_WOT, sizeof(ZIP_WOT));
    blake2s_Update(&z->base, z->block, z->prefix);
    blake2s_Update(&z->base, cb, 3);
    z->upper = c >> 8;
  }
  blake2s_state s = z->base;
  blake2s_Update(&s, cb + 3, 1);
  blake2s_Final(&s, g, 32);
}
#endif  // SLH_HAVE_BONSAI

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
      shake_t k;
      shake_begin(&k);
      shake_absorb(&k, key->sk_prf, n);
      shake_absorb(&k, opt_rand, n);
      shake_absorb(&k, msg, msg_len);
      shake_squeeze(&k, r, n);
      memzero(&k, sizeof(k));  // invertible: SK.prf would come back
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
      memzero(&st, sizeof(st));
      break;
    }
  }
}

static void h_msg(const slh_params *p, const slh_hash_ctx *hc, const uint8_t *r,
                  const uint8_t *pk_root, const uint8_t *msg, size_t msg_len,
                  uint8_t *out, size_t m) {
  size_t n = p->n;
#if SLH_HAVE_BONSAI
  if (zip274(p)) {
    uint8_t d[64];
    zip_digest(hc, r, pk_root, msg, msg_len, d);
    memcpy(out, d, m);
    return;
  }
#endif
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
      shake_t k;
      shake_begin(&k);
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

// Root of 2^height leaves, keeping one pending node per level, and with
// auth the authentication path of auth_leaf. The height and index words of
// adrs (its last 8 bytes in both layouts) are patched in place and H is
// called through the backend directly.
#if SLH_RANDOM_DELAYS || (SLH_HAVE_REDUNDANT && SLH_FAULT_HARDENING) || \
    SLH_SHUFFLE_FORS || SLH_SHUFFLE_WOTS
#define SLH_NEED_RNG 1
#ifdef SLH_HW_MOCK
// Host tests: any sequence will do.
static uint32_t slh_rand32(void) {
  static uint32_t x = 0x9E3779B9u;
  x ^= x << 13;
  x ^= x >> 17;
  x ^= x << 5;
  return x;
}
#else
#include <sys/rng.h>
static uint32_t slh_rand32(void) { return rng_get(); }
#endif
#endif

#if SLH_SHUFFLE_FORS || SLH_SHUFFLE_WOTS
// A fresh random order of 0 .. n - 1 (Fisher-Yates, hardware RNG).
static void shuffle(uint8_t *perm, unsigned n) {
  for (unsigned i = 0; i < n; i++) perm[i] = (uint8_t)i;
  for (unsigned i = n - 1; i > 0 && i < n; i--) {
    unsigned j = slh_rand32() % (i + 1u);
    uint8_t t = perm[i];
    perm[i] = perm[j];
    perm[j] = t;
  }
}
#endif

#if SLH_RANDOM_DELAYS

// Random bits from the hardware RNG, 32 per draw.
static uint32_t g_pool, g_pool_bits;
static uint32_t rand_bits(unsigned k) {
  if (g_pool_bits < k) {
    g_pool = slh_rand32();
    g_pool_bits = 32;
  }
  uint32_t r = g_pool & ((1u << k) - 1u);
  g_pool = k < 32 ? g_pool >> k : 0;
  g_pool_bits -= k;
  return r;
}

// 0 .. 2^k - 1 dummy F calls on random input, the output dropped.
__attribute__((noinline)) static void jitter(const slh_hash_ctx *hc,
                                             unsigned k) {
  uint32_t r = rand_bits(k);
  if (r == 0) return;
  slh_adrs a;
  slh_adrs_init(&a, SLH_VT(hc)->adrs_layout);
  slh_adrs_set_type(&a, 7);  // no FIPS 205 address type
  uint8_t in[SLH_MAX_N], out[SLH_MAX_N];
  for (size_t i = 0; i < hc->n; i++) in[i] = (uint8_t)rand_bits(8);
  while (r-- != 0) {
    slh_adrs_set_word(&a, 3, r);
    slh_thash(hc, out, &a, in, hc->n);
  }
}
#define JITTER(hc, k) jitter(hc, k)
#else
#define JITTER(hc, k) ((void)0)
#endif

static void tree_build(const slh_hash_ctx *hc, uint8_t *root, unsigned height,
                       slh_adrs *adrs, uint32_t offset, leaf_fn leaf,
                       void *lctx, uint8_t *auth, uint32_t auth_leaf) {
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
  // Each chain from its secret in this world's memory: sig may be the
  // caller's, and only the value at the digit may reach it, never the
  // secret or a step below the digit.
  uint8_t v[SLH_MAX_N];
#if SLH_SHUFFLE_WOTS
  // The chains in a fresh order (bulk secrets come from one stream: in
  // order).
  uint8_t order[64];
  if (!bulk) shuffle(order, p->wots.len);
#endif
  for (unsigned c = 0; c < p->wots.len; c++) {
    unsigned i = c;
#if SLH_SHUFFLE_WOTS
    if (!bulk) i = order[c];
#endif
    if (bulk) {
      hc->vt->prf_next(&ps, v);
    } else {
      slh_adrs_set_word(&sk, 2, i);
      slh_prf(hc, v, &sk);
    }
    slh_adrs_set_word(&a, 2, i);
    JITTER(hc, 1);
    slh_chain(hc, v, v, &a, 0, digits[i]);
    memcpy(chains + i * p->n, v, p->n);
  }
  memzero(v, sizeof(v));
  if (bulk) memzero(&ps, sizeof(ps));
  return true;
}

#if SLH_HAVE_REDUNDANT && (SLH_REDUNDANT_PER_STEP || SLH_WHOLE_PASS1_HASH)
// WOTS chain i's value at its digit, as wots_sign computes each, from its
// secret in this world's memory: per step, one chain is staged at a time.
static void wots_chain(const slh_params *p, const slh_hash_ctx *hc,
                       unsigned layer, uint64_t tree, uint32_t keypair,
                       unsigned i, uint8_t digit, uint8_t *out) {
  slh_adrs sk, a;
  wots_adrs(hc, &sk, SLH_ADRS_WOTS_PRF, layer, tree, keypair);
  wots_adrs(hc, &a, SLH_ADRS_WOTS_HASH, layer, tree, keypair);
  uint8_t v[SLH_MAX_N];
  if (BULK(p) && hc->vt->prf_begin != NULL) {
    // Bulk secrets come from one stream: chain i's is its output i.
    slh_stream ps;
    hc->vt->prf_begin(&ps, hc, &sk);
    for (unsigned c = 0; c <= i; c++) hc->vt->prf_next(&ps, v);
    memzero(&ps, sizeof(ps));
  } else {
    slh_adrs_set_word(&sk, 2, i);
    slh_prf(hc, v, &sk);
  }
  slh_adrs_set_word(&a, 2, i);
  JITTER(hc, 1);
  slh_chain(hc, v, v, &a, 0, digit);
  memcpy(out, v, p->n);
  memzero(v, sizeof(v));
}
#endif

#if SLH_HAVE_VERIFY
// The leaf (WOTS public key) that sig commits msg to.
static bool wots_pk_from_sig(const slh_params *p, const slh_hash_ctx *hc,
                             unsigned layer, uint64_t tree, uint32_t keypair,
                             const uint8_t *msg, const uint8_t *sig,
                             uint8_t *leaf) {
  uint8_t digits[64];
  const uint8_t *chains = sig + (WOTSC_SUM(p) ? 4 : 0);
  if (WOTSC_SUM(p) == 0) {
    wots_digits(p, hc, layer, tree, keypair, msg, NULL, digits);
  } else {
    // Recompute the encoding at the signed counter only.
    uint8_t enc[32];
#if SLH_HAVE_BONSAI
    if (zip274(p)) {
      zip_digits z;
      zip_digits_init(&z, hc, layer, tree, keypair, msg);
      zip_digit_hash(&z, slh_load32(sig), enc);
    } else
#endif
    {
      slh_adrs a;
      wots_adrs(hc, &a, ADRS_WOTSC_ENCODE, layer, tree, keypair);
      uint8_t in[SLH_MAX_N + 4];
      memcpy(in, msg, p->n);
      memcpy(in + p->n, sig, 4);
      slh_thash(hc, enc, &a, in, p->n + 4);
    }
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
  const uint8_t *cache_in;  // signing: read the top leaves
} xmss_ctx;

static void xmss_leaf(void *ctx, uint32_t idx, uint8_t *out) {
  xmss_ctx *x = ctx;
  size_t n = x->p->n;
  if (x->cache_in != NULL) {
    memcpy(out, x->cache_in + idx * n, n);
    return;
  }
  JITTER(x->hc, SLH_JITTER_LEAF_BITS);
  slh_wots_leaf(x->hc, out, &x->p->wots, x->layer, x->tree, idx);
  if (x->cache_out != NULL) memcpy(x->cache_out + idx * n, out, n);
}

// Root of layer j's tree and, with auth, the path of leaf. The kept
// subtree (2^live leaves, the first ones) is built; above it the root is
// hashed with one surrogate per pruned level, a pseudorandom value derived
// from SK.seed, as leanSPHINCS does: the authentication path carries the
// surrogates like any node, so a verifier cannot tell a pruned tree.
static void prune_up(const slh_params *p, const slh_hash_ctx *hc, unsigned j,
                     uint64_t tree, uint8_t *root, uint8_t *auth);

static void layer_root(const slh_params *p, const slh_hash_ctx *hc, unsigned j,
                       uint64_t tree, uint32_t leaf, uint8_t *auth,
                       uint8_t *root, uint8_t *cache_out,
                       const uint8_t *cache_in) {
  xmss_ctx x = {p, hc, j, tree, cache_out, cache_in};
  slh_adrs a;
  slh_adrs_init(&a, hc->vt->adrs_layout);
  slh_adrs_set_layer(&a, j);
  slh_adrs_set_tree(&a, tree);
  slh_adrs_set_type(&a, SLH_ADRS_TREE);
  tree_build(hc, root, p->live[j], &a, 0, xmss_leaf, &x, auth, leaf);
  prune_up(p, hc, j, tree, root, auth);
}

// Above a pruned tree's kept subtree: root hashed with one sibling per
// pruned level (derived, not built), each into auth if given.
static void prune_up(const slh_params *p, const slh_hash_ctx *hc, unsigned j,
                     uint64_t tree, uint8_t *root, uint8_t *auth) {
  size_t n = p->n;
  if (SLH_HAVE_PRUNING && p->live[j] < p->height[j]) {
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
    if (bulk) memzero(&st, sizeof(st));
  }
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
  const slh_hash_vt *vt = SLH_VT(f->hc);
  uint32_t i = f->offset + idx;
  uint8_t sk[SLH_MAX_N];
  if ((idx & 15) == 0) JITTER(f->hc, SLH_JITTER_LEAF_BITS);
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

typedef struct {
  uint64_t tree[SLH_MAX_D];
  uint32_t leaf[SLH_MAX_D];
} positions;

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

// A FORS tree through the backend's fors_tree slot, when it has one and
// the secrets are not drawn in bulk. False: build it with tree_build.
static bool fts_tree_slot(const slh_hash_ctx *hc, uint8_t *root,
                          unsigned height, uint64_t tree, uint32_t keypair,
                          uint32_t offset, bool bulk, uint8_t *auth,
                          uint32_t auth_leaf, uint8_t *sk_out) {
  const slh_hash_vt *vt = SLH_VT(hc);
  // With jitter, the core's walk, whose leaves have the hook.
  if (SLH_RANDOM_DELAYS || vt->fors_tree == NULL) return false;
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
  if (pruned(p) && p->msg_mode != SLH_MSG_ZIP274) {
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

// A signature in one call: the steps (below) in a loop, all of FORS in the
// first.
static size_t sign_steps(const slh_params *p, const slh_hash_vt *vt,
                         const slh_key *key, const uint8_t *msg, size_t msg_len,
                         const uint8_t *opt_rand, const uint8_t *top_cache,
                         uint8_t *sig, slh_sign_steps steps) {
  slh_sign_session s;
  if (!slh_sign_begin(&s, p, vt, key, msg, msg_len, opt_rand, top_cache, sig,
                      steps | SLH_STEPS_FORS_ONCE)) {
    return 0;
  }
  int r;
  while ((r = slh_sign_step(&s)) > 0) {
  }
  if (r < 0) return 0;  // the step zeroed the session
  return slh_sign_finish(&s);
}

#if SLH_HAVE_VERIFY
static bool verify_body(const slh_params *p, const slh_hash_vt *vt,
                        const uint8_t *pk_seed, const uint8_t *pk_root,
                        const uint8_t *msg, size_t msg_len, const uint8_t *sig,
                        size_t sig_len);
#endif

static size_t sign_checked_body(const slh_params *p, const slh_hash_vt *vt,
                                slh_sign_mode mode, const slh_key *key,
                                const uint8_t *msg, size_t msg_len,
                                const uint8_t *opt_rand,
                                const uint8_t *top_cache, uint8_t *sig) {
  // An invalid set has no defined signature size to wipe on failure.
  if (!slh_params_valid(p)) return 0;
  // The modes this build has: SLH_SIGN_VERIFIED needs verify, the redundant
  // one the redundant computation.
  if ((mode == SLH_SIGN_VERIFIED && !SLH_HAVE_VERIFY) ||
      (mode == SLH_SIGN_REDUNDANT && !SLH_HAVE_REDUNDANT)) {
    return 0;
  }
  // SLH_SIGN_REDUNDANT is the stepped redundant signature: two passes
  // compared (whole, then verified with SLH_HAVE_VERIFY; or per unit with
  // SLH_REDUNDANT_PER_STEP).
  size_t len = sign_steps(
      p, vt, key, msg, msg_len, opt_rand, top_cache, sig,
      mode == SLH_SIGN_REDUNDANT ? SLH_STEPS_REDUNDANT : SLH_STEPS_FORS_TREES);
#if SLH_HAVE_VERIFY
  if (len != 0 && mode == SLH_SIGN_VERIFIED &&
      !verify_body(p, vt, key->pk_seed, key->pk_root, msg, msg_len, sig, len)) {
    len = 0;
  }
#endif
  if (len == 0 && mode != SLH_SIGN_FAST) memzero(sig, slh_sig_bytes(p));
  return len;
}

#if SLH_HAVE_VERIFY
static bool verify_body(const slh_params *p, const slh_hash_vt *vt,
                        const uint8_t *pk_seed, const uint8_t *pk_root,
                        const uint8_t *msg, size_t msg_len, const uint8_t *sig,
                        size_t sig_len) {
  size_t n = p->n;
  if (!slh_params_valid(p) || sig_len != slh_sig_bytes(p)) return false;
  if (vt->max_n != 0 && p->n > vt->max_n) return false;
  slh_hash_ctx hc;
  slh_hash_init(&hc, vt, p->n, pk_seed, NULL);
  uint8_t digest[MAX_DIGEST];
  h_msg(p, &hc, sig, pk_root, msg, msg_len, digest, digest_bytes(p));
  const uint8_t *in = sig + n;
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
    fts_leaf_from_secret(&hc, pos.tree[0], pos.leaf[0], offset + leaf, in,
                         root);
    slh_adrs a;
    fts_adrs(&hc, &a, SLH_ADRS_FORS_TREE, pos.tree[0], pos.leaf[0]);
    climb(&hc, root, leaf, in + n, p->a, &a, offset);
    slh_t_absorb(&st, root, n);
    in += (p->a + 1) * n;
  }
  slh_t_finish(&st, node);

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

bool slh_keygen(const slh_params *p, const slh_hash_vt *vt, slh_key *key,
                const uint8_t *seed, uint8_t *top_cache) {
  return keygen_body(p, vt, key, seed, top_cache);
}

size_t slh_sign(const slh_params *p, const slh_hash_vt *vt, const slh_key *key,
                const uint8_t *msg, size_t msg_len, const uint8_t *opt_rand,
                const uint8_t *top_cache, uint8_t *sig) {
  return sign_steps(p, vt, key, msg, msg_len, opt_rand, top_cache, sig,
                    SLH_STEPS_FORS_TREES);
}

// ---------------------------------------------------------------------------
// Signing in steps (slh_sign.h), the one signing engine: R and the digest,
// then FORS (a tree per step, or all at once), then a layer per step.
// ---------------------------------------------------------------------------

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
static uint32_t pass_units(const slh_sign_session *s, unsigned step);

static uint32_t step_units(const slh_sign_session *s, unsigned step) {
  if (s->redundant) return pass_units(s, step % s->pass_steps);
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

// ---------------------------------------------------------------------------
// Fault detection and hardening of the redundant computation
// ---------------------------------------------------------------------------

// The session's mode and release token as words: a flipped bit makes none
// of them.
#define REDUNDANT_W 0xA53C5AC3u
#define SINGLE_W 0x3CA5C35Au
#define CHECKED_W 0xC35AA53Cu

static uint32_t g_faults;  // detections since boot

__attribute__((weak)) void slh_fault_detected(uint32_t count) { (void)count; }

uint32_t slh_fault_count(void) { return g_faults; }

void slh_fault_reset(void) { g_faults = 0; }

// The count lives in RAM, so a reset clears it. It could instead be kept
// as a persistent detection (written only when a fault is detected, never
// in normal use) that refuses signing until some other event clears it
// (not yet specified or agreed; possibly a wipe); slh_fault_detected is
// the place for that.
static void fault_detected(void) {
  g_faults++;
  slh_fault_detected(g_faults);
}

// Host tests: a second fault on top of the one the hash wrapper injects,
// bit 1 skipping the second computation, bit 2 the comparison's verdict.
#ifdef SLH_TEST_HOOKS
uint32_t slh_test_skip;
#if SLH_HAVE_REDUNDANT && SLH_REDUNDANT_PER_STEP
slh_test_part slh_test_parts[SLH_TEST_PARTS];
uint32_t slh_test_nparts;
#endif
#define TEST_SKIP(bit) ((slh_test_skip & (bit)) != 0)
#else
#define TEST_SKIP(bit) 0
#endif

// The first pass of whole-signature mode, hash only (SLH_WHOLE_PASS1_HASH).
#define WHOLE_HASH1 \
  (SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP && SLH_WHOLE_PASS1_HASH)

// Whole-signature mode checked per unit (SLH_WHOLE_UNIT_CHECK).
#define WHOLE_UNITCK \
  (SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP && SLH_WHOLE_UNIT_CHECK)

#if SLH_HAVE_REDUNDANT
// The verdict on two digests as a word: OK_WORD only if they agree. A
// difference turns it into another value arithmetically, not by a branch,
// and a compare loop cut short does too, so one skipped instruction or
// flipped flag does not make "differ" read as "agree".
#define OK_WORD 0x5AC3A53Cu
static uint32_t agree_word(const uint8_t x[32], const uint8_t y[32]) {
  uint32_t d = 0;
  volatile uint32_t i;
  for (i = 0; i < 32; i++) d |= (uint32_t)(x[i] ^ y[i]);
  d |= i ^ 32u;  // the loop ran to its end
  return OK_WORD + d * 0x01000193u;
}

#if SLH_FAULT_HARDENING
// Randomized infective computation (Gierlichs, Schmidt, Tunstall 2012; the
// nonce answers the breaks of deterministic infection, Lomne, Roche,
// Thillard 2012 and Battistello, Giraud 2013).
// Infects buf with the difference of the two digests: buf ^= K(x) ^ K(y),
// K keyed with SK.seed and the signature's nonce. Agreeing digests leave
// buf as it is; differing ones turn it into noise nobody without the key can
// remove, so a release that skips the comparison releases nothing of a faulty
// computation.
static void infect(const slh_hash_ctx *hc, const uint8_t nonce[32],
                   const uint8_t x[32], const uint8_t y[32], uint8_t *buf,
                   size_t len) {
  for (uint32_t blk = 0; blk * 32 < len; blk++) {
    uint8_t in[68], kx[32], ky[32];
    memcpy(in, nonce, 32);
    slh_store32(in + 64, blk);
    memcpy(in + 32, x, 32);
    hmac_sha256(hc->sk_seed, hc->n, in, sizeof(in), kx);
    memcpy(in + 32, y, 32);
    hmac_sha256(hc->sk_seed, hc->n, in, sizeof(in), ky);
    size_t take = len - blk * 32 < 32 ? len - blk * 32 : 32;
    for (size_t j = 0; j < take; j++) buf[blk * 32 + j] ^= kx[j] ^ ky[j];
    memzero(kx, sizeof(kx));
    memzero(ky, sizeof(ky));
  }
}

// What the second computation finds where a skipped first one would leave
// its bytes: never a computation's output.
#define POISON 0x5C
#endif  // SLH_FAULT_HARDENING

#endif  // SLH_HAVE_REDUNDANT

// R, the message digest and the positions into the session, R into sig.
static bool steps_digest(slh_sign_session *s, const slh_params *p,
                         const slh_key *key, const uint8_t *msg, size_t msg_len,
                         const uint8_t *opt_rand, uint8_t *sig,
                         uint8_t *r_out) {
  size_t n = p->n, m = digest_bytes(p);
  positions pos;
  uint8_t r[SLH_MAX_N];
  bool found = false;
#if SLH_HAVE_BONSAI
  // ZIP 274: candidate c is its own keyed hash, no opt_rand.
  blake2b_state rnd;
  if (zip274(p)) {
    zip_rnd_begin(&rnd, &s->hc, key->sk_prf, msg, msg_len);
  } else
#endif
  {
    prf_msg(p, &s->hc, key, opt_rand, msg, msg_len, r);
  }
  for (uint32_t c = 0; c < R_MAX_TRIES; c++) {
    uint8_t rc[SLH_MAX_N];
#if SLH_HAVE_BONSAI
    if (zip274(p)) {
      zip_rnd(&rnd, c, rc, n);
    } else
#endif
    {
      memcpy(rc, r, n);
      for (unsigned i = 0; i < 4 && c; i++)
        rc[n - 1 - i] ^= (uint8_t)(c >> (8 * i));
    }
    h_msg(p, &s->hc, rc, key->pk_root, msg, msg_len, s->a.digest, m);
    parse_positions(p, s->a.digest, &pos);
    if (in_kept(p, &pos)) {
      memcpy(sig, rc, n);
      memcpy(r_out, rc, n);
      found = true;
      break;
    }
  }
  memzero(r, sizeof(r));
#if SLH_HAVE_BONSAI
  if (zip274(p)) memzero(&rnd, sizeof(rnd));
#endif
  return found;
}

#if SLH_HAVE_REDUNDANT
// The message digest and the positions derived again from R in sig, for a
// redundant second pass: a fault on the ones the first pass used shows as
// a difference between the passes. (R itself is not derived again: a
// fault on it before the digest gives a valid signature with another
// randomizer, after it a digest that verify rejects.)
static bool steps_redigest(slh_sign_session *s, slh_sign_pass *ps,
                           const uint8_t *r, const uint8_t *pk_root,
                           const uint8_t *msg, size_t msg_len) {
  const slh_params *p = s->p;
  positions pos;
  h_msg(p, &s->hc, r, pk_root, msg, msg_len, ps->digest, digest_bytes(p));
  parse_positions(p, ps->digest, &pos);
  return in_kept(p, &pos);
}
#endif

bool slh_sign_begin(slh_sign_session *s, const slh_params *p,
                    const slh_hash_vt *vt, const slh_key *key,
                    const uint8_t *msg, size_t msg_len, const uint8_t *opt_rand,
                    const uint8_t *top_cache, uint8_t *sig,
                    slh_sign_steps steps) {
  memzero(s, sizeof(*s));
  if (!slh_params_valid(p)) return false;
#if SLH_FAULT_HARDENING
  if (g_faults >= SLH_FAULT_LIMIT) return false;  // too many detected
#endif
  // A build that ships a signer can refuse anything but redundant signing.
  if (SLH_REQUIRE_REDUNDANT && !(steps & SLH_STEPS_REDUNDANT)) return false;
  if ((steps & ~(SLH_STEPS_FORS_ONCE | SLH_STEPS_REDUNDANT)) != 0 ||
      ((steps & SLH_STEPS_REDUNDANT) && !SLH_HAVE_REDUNDANT)) {
    return false;
  }
  if (!key_ctx(&s->hc, p, vt, key)) return false;
  size_t n = p->n;
  uint8_t r[SLH_MAX_N];  // R as derived, not as read back from sig
  bool found = steps_digest(s, p, key, msg, msg_len, opt_rand, sig, r);
  if (!found) {
    memzero(s, sizeof(*s));
    return false;
  }
  s->p = p;
  s->top_cache = top_cache;
  memcpy(s->pk_root, key->pk_root, n);
  s->sig = sig;
  s->off = n;
  s->fors_steps =
      (SLH_STEPS_FORS_ONE || (steps & SLH_STEPS_FORS_ONCE)) ? 1 : p->k;
  s->pass_steps = (uint16_t)(s->fors_steps + p->d);
  s->steps = s->pass_steps;
#if SLH_HAVE_REDUNDANT && SLH_REDUNDANT_PER_STEP
  if (steps & SLH_STEPS_REDUNDANT) {
    // The second pass's digest and positions, derived again from R (in
    // sig): both must agree now, and each pass then keeps its own.
    s->redundant = true;
    uint8_t before[32], after[32];
    sha256_Raw(msg, msg_len, before);
    bool differ = !steps_redigest(s, &s->b, r, key->pk_root, msg, msg_len) ||
                  memcmp(&s->a, &s->b, sizeof(s->a)) != 0;
    sha256_Raw(msg, msg_len, after);
    if (differ) {
      memzero(s, sizeof(*s));
      // A message the caller changed meanwhile is not a fault.
      if (memcmp(before, after, sizeof(before)) == 0) fault_detected();
      return false;
    }
  }
#elif SLH_HAVE_REDUNDANT
  if (steps & SLH_STEPS_REDUNDANT) {
    s->redundant = true;
    s->steps = (uint16_t)(2 * s->pass_steps);
    s->msg = msg;
    s->msg_len = msg_len;
    sha256_Raw(msg, msg_len, s->msg_sha);  // to tell a changed message
#if SLH_WHOLE_UNIT_CHECK
    memcpy(s->r, r, n);
#endif
#if SLH_WHOLE_PASS1_HASH
    // The first pass writes nothing: whatever the buffer held before (an
    // earlier signature of this message, say) could stand in for a skipped
    // second pass, so it is poisoned once, now.
    memset(sig + n, 0x5C, slh_sig_bytes(p) - n);
    sha256_Init(&s->run);
    sha256_Update(&s->run, sig, n);  // R, as the buffer will start
#endif
  }
#endif
#ifdef SLH_NEED_RNG
#if SLH_HAVE_REDUNDANT && SLH_FAULT_HARDENING
  if (s->redundant) {
    for (size_t i = 0; i < sizeof(s->nonce); i += 4) {
      slh_store32(s->nonce + i, slh_rand32());
    }
  }
#endif
#endif
#if SLH_SHUFFLE_FORS
  shuffle(s->fors_perm, p->k);  // the first pass's order
#endif
  s->mode_w = s->redundant ? REDUNDANT_W : SINGLE_W;
  s->p_inv = ~(uintptr_t)p;
  s->sig_inv = ~(uintptr_t)sig;
  for (unsigned i = 0; i < s->steps; i++) s->total += step_units(s, i);
  s->active = true;
  return true;
}

// Layer j's tree and leaf, read from the pass's own digest each time (not
// kept: a fault on the digest changes them in that pass alone).
static void pass_pos(const slh_params *p, const slh_sign_pass *ps, unsigned j,
                     uint64_t *tree, uint32_t *leaf) {
  positions pos;
  parse_positions(p, ps->digest, &pos);
  *tree = pos.tree[j];
  *leaf = pos.leaf[j];
}

// FORS tree i: its secret leaf and auth path into out, its root kept in
// the pass; the pass's last tree also hashes the roots into the FORS
// public key.
static void fors_unit(slh_sign_session *s, slh_sign_pass *ps, unsigned i,
                      uint8_t *out, bool last) {
  const slh_params *p = s->p;
  size_t n = p->n;
  uint64_t t0;
  uint32_t l0;
  pass_pos(p, ps, 0, &t0, &l0);
  uint32_t leaf = (uint32_t)bits(ps->digest, i * p->a, p->a);
  uint32_t offset = i << p->a;
  bool bulk = fts_bulk(p, &s->hc);
  if (!bulk) fts_secret(&s->hc, t0, l0, offset + leaf, out);
  if (!fts_tree_slot(&s->hc, ps->roots[i], p->a, t0, l0, offset, bulk, out + n,
                     leaf, bulk ? out : NULL)) {
    fts_leaf_ctx f;
    fts_leaf_init(&f, &s->hc, t0, l0, offset, bulk);
    f.want = leaf;
    f.sk_out = bulk ? out : NULL;
    slh_adrs a;
    fts_adrs(&s->hc, &a, SLH_ADRS_FORS_TREE, t0, l0);
    tree_build(&s->hc, ps->roots[i], p->a, &a, offset, fts_leaf, &f, out + n,
               leaf);
    memzero(&f, sizeof(f));
  }
  if (last) {  // the pass's last tree, whichever it is: every root is in
    slh_adrs roots;
    fts_adrs(&s->hc, &roots, SLH_ADRS_FORS_ROOTS, t0, l0);
    slh_stream st;
    slh_t_begin(&st, &s->hc, &roots);
    for (unsigned t = 0; t < p->k; t++) slh_t_absorb(&st, ps->roots[t], n);
    slh_t_finish(&st, ps->node);
  }
}

// The FORS tree a pass computes as its unit u (u < k): the pass's
// shuffled order with SLH_SHUFFLE_FORS, else u.
static unsigned fors_tree_of(const slh_sign_session *s, unsigned u) {
#if SLH_SHUFFLE_FORS
  return s->fors_perm[u];
#else
  (void)s;
  return u;
#endif
}

// Unit u of a pass: FORS tree u (u < k), else layer u - k (its WOTS
// signature of the pass's node, its auth path, and the node replaced by
// the layer's root).
static size_t unit_bytes(const slh_params *p, unsigned u) {
  if (u < p->k) return (size_t)(p->a + 1) * p->n;
  return wots_sig_bytes(p) + (size_t)p->height[u - p->k] * p->n;
}

// Where unit u goes in the signature: a FORS tree at its tree's place (the
// trees may run in any order), a layer at the bytes written so far.
static size_t unit_place(const slh_sign_session *s, unsigned u) {
  const slh_params *p = s->p;
  if (SLH_SHUFFLE_FORS && u < p->k) {
    return p->n + (size_t)fors_tree_of(s, u) * (p->a + 1) * p->n;
  }
  return s->off;
}

// The pass's next unit into out (at most room bytes), its length in *len.
// Not inlined: each pass loads the parameters and its count itself, so
// one faulted load or register cannot steer both passes alike.
__attribute__((noinline)) static bool unit(slh_sign_session *s,
                                           slh_sign_pass *ps, uint8_t *out,
                                           size_t room, size_t *len) {
  const slh_params *p = s->p;
  unsigned u = ps->unit;
  if (u >= p->k + p->d) return false;  // every unit done: none repeats
  size_t l = unit_bytes(p, u);
  if (l > room) return false;
  ps->unit = (uint16_t)(u + 1);
  *len = l;
  if (u < p->k) {
    fors_unit(s, ps, fors_tree_of(s, u), out, u + 1u == p->k);
    return true;
  }
  unsigned j = u - p->k;
  bool top = j + 1u == p->d;
  uint64_t tree;
  uint32_t leaf;
  pass_pos(p, ps, j, &tree, &leaf);
  if (!wots_sign(p, &s->hc, j, tree, leaf, ps->node, out)) {
    return false;
  }
  uint8_t *auth = out + wots_sig_bytes(p);
  if (!top) {
    layer_root(p, &s->hc, j, tree, leaf, auth, ps->node, NULL, NULL);
    return true;
  }
  // The top layer: its path (from the cache, or rebuilt) is released only
  // if it leads to PK.root, so a wrong cached node never leaves.
  uint8_t path[SLH_MAX_TREE_H * SLH_MAX_N];
  layer_root(p, &s->hc, j, tree, leaf, path, ps->node, NULL, s->top_cache);
  bool ok = memcmp(ps->node, s->pk_root, p->n) == 0;
  if (ok) memcpy(auth, path, (size_t)p->height[j] * p->n);
  // Not counted as a fault: the cache, or PK.root itself, may be the
  // caller's.
  memzero(path, sizeof(path));
  return ok;
}

// Whether a pass has done every unit, exactly once each.
static bool units_done(const slh_sign_session *s, const slh_sign_pass *ps) {
  return ps->unit == s->p->k + s->p->d;
}

#if SLH_HAVE_REDUNDANT && (SLH_REDUNDANT_PER_STEP || SLH_WHOLE_UNIT_CHECK)
// SHA-256 of a part's unit, index and bytes: passes that computed
// different parts differ even where the bytes would not.
static void unit_digest(uint16_t u, uint16_t i, const uint8_t *out, size_t len,
                        uint8_t digest[32]) {
  SHA256_CTX c;
  uint8_t ub[4] = {(uint8_t)(u >> 8), (uint8_t)u, (uint8_t)(i >> 8),
                   (uint8_t)i};
  sha256_Init(&c);
  sha256_Update(&c, ub, sizeof(ub));
  sha256_Update(&c, out, len);
  sha256_Final(&c, digest);
}
#endif

#if SLH_HAVE_REDUNDANT && (SLH_REDUNDANT_PER_STEP || SLH_WHOLE_PASS1_HASH)
// Parts of unit u, each staged and compared on its own: a FORS tree is one
// (secret leaf and path); a layer is its WOTS+C counter (with the digits),
// its chains one by one, then its auth path.
static unsigned unit_parts(const slh_params *p, unsigned u) {
  return u < p->k ? 1u : 2u + p->wots.len;
}

// Part i of the pass's unit into out (*len bytes); digits carry the pass's
// chain lengths from part 0 to its chains. The unit's last part moves the
// pass's own count. Not inlined, as unit().
__attribute__((noinline)) static bool part(slh_sign_session *s,
                                           slh_sign_pass *ps, unsigned i,
                                           uint8_t *digits, uint8_t *out,
                                           size_t *len) {
  const slh_params *p = s->p;
  unsigned u = ps->unit;
  size_t n = p->n;
  if (u >= p->k + p->d || i >= unit_parts(p, u)) return false;
  if (u < p->k) {
    *len = unit_bytes(p, u);
    fors_unit(s, ps, u, out, u + 1u == p->k);
    ps->unit = (uint16_t)(u + 1);
    return true;
  }
  unsigned j = u - p->k;
  bool top = j + 1u == p->d;
  uint64_t tree;
  uint32_t leaf;
  pass_pos(p, ps, j, &tree, &leaf);
  if (i == 0) {
    *len = WOTSC_SUM(p) ? 4 : 0;
    return wots_digits(p, &s->hc, j, tree, leaf, ps->node, out, digits);
  }
  if (i <= p->wots.len) {
    *len = n;
    wots_chain(p, &s->hc, j, tree, leaf, i - 1, digits[i - 1], out);
    return true;
  }
  *len = (size_t)p->height[j] * n;
  layer_root(p, &s->hc, j, tree, leaf, out, ps->node, NULL,
             top ? s->top_cache : NULL);
  ps->unit = (uint16_t)(u + 1);
  // The top layer's path is released only if it leads to PK.root, so a
  // wrong cached node never leaves (not counted as a fault: the cache, or
  // PK.root itself, may be the caller's).
  if (top && memcmp(ps->node, s->pk_root, n) != 0) {
    memzero(out, *len);
    return false;
  }
  return true;
}
#endif

#if SLH_HAVE_REDUNDANT && SLH_REDUNDANT_PER_STEP
// Interleaved subtree recomputation (Castelnovi, Martinelli, Prest 2018;
// BIP 363), part by part.
// Part i of the next unit, computed by both passes into the scratch and
// written to sig only if both agree on its unit, index and bytes (compared
// twice, so one skipped comparison does not release it).
static bool check_part(slh_sign_session *s, unsigned i, uint8_t *da,
                       uint8_t *db, bool last) {
  size_t total = slh_sig_bytes(s->p);
  if (s->off > total) return false;
  size_t room = total - s->off;
  uint8_t h[2][32];
  size_t la = 0, lb = 0;
  uint16_t ua = s->a.unit, ub = s->b.unit;
  if (i == 0) JITTER(&s->hc, SLH_JITTER_UNIT_BITS);
  bool ok = part(s, &s->a, i, da, s->scratch, &la);
  unit_digest(ua, (uint16_t)i, s->scratch, la, h[0]);
#ifdef SLH_TEST_HOOKS
  static uint8_t test_a[SLH_SIGN_PART_MAX];
  memcpy(test_a, s->scratch, sizeof(test_a));
#endif
#if SLH_FAULT_HARDENING
  // A skipped second computation leaves poison, not the first's bytes.
  memset(s->scratch, POISON, sizeof(s->scratch));
#endif
  if (!TEST_SKIP(1)) {
    if (i == 0) JITTER(&s->hc, SLH_JITTER_UNIT_BITS);
    ok = part(s, &s->b, i, db, s->scratch, &lb) && ok;
  } else {
    if (last) s->b.unit++;  // the attacker's best case: the count moves
    lb = la;
  }
  unit_digest(ub, (uint16_t)i, s->scratch, lb, h[1]);
#ifdef SLH_TEST_HOOKS
  if (memcmp(h[0], h[1], 32) != 0 && slh_test_nparts < SLH_TEST_PARTS) {
    slh_test_part *t = &slh_test_parts[slh_test_nparts++];
    t->off = s->off;
    t->len = lb;
    memcpy(t->a, test_a, sizeof(t->a));
    memcpy(t->b, s->scratch, sizeof(t->b));
  }
#endif
  uint32_t w = agree_word(h[0], h[1]);
#if SLH_FAULT_HARDENING
  // Both passes on the same part, of one length; each count moved by one
  // with the unit's last part, else not at all.
  uint16_t step = last ? 1 : 0;
  w += (uint32_t)(la ^ lb) + (uint32_t)(ua ^ ub) +
       (uint32_t)(s->a.unit ^ (uint16_t)(ua + step)) +
       (uint32_t)(s->b.unit ^ (uint16_t)(ub + step));
  infect(&s->hc, s->nonce, h[0], h[1], s->scratch, lb);
#endif
  if (TEST_SKIP(2)) w = OK_WORD;
  volatile uint32_t w2 = w;  // checked again, from memory
  ok = ok && w == OK_WORD && lb <= room && lb <= sizeof(s->scratch);
  if (ok && w2 == OK_WORD) {
    uint8_t *dst = s->sig + s->off;
    memcpy(dst, s->scratch, lb);
#if SLH_FAULT_HARDENING
    // The bytes released are the ones compared.
    uint8_t hc2[32];
    unit_digest(ub, (uint16_t)i, dst, lb, hc2);
    if (agree_word(hc2, h[0]) != OK_WORD && !TEST_SKIP(2)) {
      memzero(dst, lb);
      ok = false;
    }
#endif
    if (ok) s->off += lb;
  } else {
    ok = false;
  }
  if (!ok && w != OK_WORD) fault_detected();
  memzero(s->scratch, sizeof(s->scratch));
  memzero(h, sizeof(h));
  return ok;
}
#endif

// The next unit into sig, within the signature's size. With
// SLH_REDUNDANT_PER_STEP: computed by both passes into the scratch, and
// written to sig only if both agree on its index and bytes (compared twice,
// so one skipped comparison does not release it).
// Whether the session writes to the signer's own buffer (whole-signature
// redundant mode), which it may wipe at any time.
static bool secure_output(const slh_sign_session *s) {
  return SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP && !WHOLE_UNITCK &&
         s->mode_w == REDUNDANT_W;
}

// The session's mode and parameter pointer as begin set them: a flipped
// bool, word or pointer stops signing instead of changing what it checks.
static bool session_intact(const slh_sign_session *s) {
  bool mode = s->mode_w == REDUNDANT_W ? s->redundant
              : s->mode_w == SINGLE_W  ? !s->redundant
                                       : false;
  return mode && ((uintptr_t)s->p ^ s->p_inv) == UINTPTR_MAX &&
         ((uintptr_t)s->sig ^ s->sig_inv) == UINTPTR_MAX;
}

#if WHOLE_HASH1
// The next unit of the first pass, part by part through the scratch into
// the running digest; nothing is written to sig, only its length counted.
static bool run_unit_hashed(slh_sign_session *s, size_t room) {
  const slh_params *p = s->p;
  unsigned u = s->a.unit;
  if (u >= p->k + p->d) return false;  // every unit done: none repeats
  unsigned parts = unit_parts(p, u);
  uint8_t digits[64];
  size_t total = 0;
  bool ok = true;
  JITTER(&s->hc, SLH_JITTER_UNIT_BITS);
  for (unsigned i = 0; i < parts && ok; i++) {
    size_t l = 0;
    ok = part(s, &s->a, i, digits, s->scratch, &l);
    total += l;
    ok = ok && l <= sizeof(s->scratch) && total <= room;
    if (ok) sha256_Update(&s->run, s->scratch, l);
  }
  memzero(s->scratch, sizeof(s->scratch));
  memzero(digits, sizeof(digits));
  if (ok) s->off += total;
  return ok;
}
#endif

#if WHOLE_UNITCK
// Recomputation with per-root comparison: Genet's two passes (TCHES 2023),
// each unit's root compared before release (Castelnovi, Martinelli, Prest
// 2018; BIP 363).
static bool msg_unchanged(const slh_sign_session *s);

// A unit of either pass through the unit buffer. The first pass keeps its
// digest; the second compares its own with it (the verdict a word, read
// twice; the bytes infected by any difference) and only then writes the
// unit to sig, checking the copy.
static bool run_unit_checked(slh_sign_session *s, size_t room) {
  const slh_params *p = s->p;
  bool second = s->step >= s->pass_steps;
  uint16_t u = s->a.unit;
  if (u >= p->k + p->d) return false;  // every unit done: none repeats
  // The unit's identity, the same in both passes whatever their order: a
  // FORS tree's index, else the unit's.
  uint16_t id = u < p->k ? (uint16_t)fors_tree_of(s, u) : u;
  size_t place = unit_place(s, u);
  size_t l = 0;
  bool ok;
  JITTER(&s->hc, SLH_JITTER_UNIT_BITS);
  if (TEST_SKIP(1) && second) {
    // Host tests: the second pass's unit skipped, its count moved anyway.
    l = unit_bytes(p, u);
    s->a.unit++;
    memset(s->unit_buf, 0x5C, sizeof(s->unit_buf));
    ok = true;
  } else {
    ok = unit(s, &s->a, s->unit_buf, sizeof(s->unit_buf), &l);
  }
  ok = ok && l <= room && l <= sizeof(s->unit_buf);
  if (!second) {
    if (ok) {
      unit_digest(id, 0, s->unit_buf, l, s->unit_sha[id]);
      s->off += l;
    }
    memzero(s->unit_buf, sizeof(s->unit_buf));
    return ok;
  }
  uint8_t h[32];
  unit_digest(id, 0, s->unit_buf, l, h);
  uint32_t w = agree_word(h, s->unit_sha[id]);
#if SLH_FAULT_HARDENING
  // The pass moved by exactly one unit, of the unit's length.
  w += (uint32_t)(s->a.unit ^ (uint16_t)(u + 1)) +
       (uint32_t)(l ^ unit_bytes(p, u));
  infect(&s->hc, s->nonce, s->unit_sha[id], h, s->unit_buf, l);
#endif
  if (TEST_SKIP(2)) w = OK_WORD;
  volatile uint32_t w2 = w;  // checked again, from memory
  ok = ok && w == OK_WORD;
  if (ok && w2 == OK_WORD) {
    uint8_t *dst = s->sig + place;
    memcpy(dst, s->unit_buf, l);
#if SLH_FAULT_HARDENING
    // The bytes released are the ones compared.
    uint8_t hc2[32];
    unit_digest(id, 0, dst, l, hc2);
    if (agree_word(hc2, s->unit_sha[id]) != OK_WORD && !TEST_SKIP(2)) {
      memzero(dst, l);
      ok = false;
    }
    memzero(hc2, sizeof(hc2));
#endif
    if (ok) s->off += l;
  } else {
    ok = false;
  }
  // A message the caller changed between the passes is not a fault.
  if (!ok && w != OK_WORD && msg_unchanged(s)) fault_detected();
  memzero(s->unit_buf, sizeof(s->unit_buf));
  memzero(h, sizeof(h));
  return ok;
}
#endif

static bool run_unit(slh_sign_session *s) {
  size_t total = slh_sig_bytes(s->p);
  if (s->off > total) return false;
  size_t room = total - s->off;
#if SLH_HAVE_REDUNDANT && SLH_REDUNDANT_PER_STEP
  if (s->mode_w == REDUNDANT_W) {
    const slh_params *p = s->p;
    unsigned u = s->a.unit;
    if (u >= p->k + p->d) return false;  // every unit done: none repeats
    unsigned parts = unit_parts(p, u);
    uint8_t da[64], db[64];  // each pass's chain lengths, for this layer
    bool ok = true;
    for (unsigned i = 0; i < parts && ok; i++) {
      ok = check_part(s, i, da, db, i + 1 == parts);
    }
    memzero(da, sizeof(da));
    memzero(db, sizeof(db));
    return ok;
  }
#endif
  size_t l = 0;
#if WHOLE_HASH1
  if (s->mode_w == REDUNDANT_W && s->step < s->pass_steps) {
    return run_unit_hashed(s, room);
  }
#endif
#if WHOLE_UNITCK
  if (s->mode_w == REDUNDANT_W) return run_unit_checked(s, room);
#endif
#if SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP
  if (TEST_SKIP(1) && s->redundant && s->step >= s->pass_steps) {
    // Host tests: the second pass's unit skipped, its count moved anyway.
    s->off += unit_bytes(s->p, s->a.unit);
    s->a.unit++;
    return true;
  }
#endif
  if (s->redundant) JITTER(&s->hc, SLH_JITTER_UNIT_BITS);
  if (!unit(s, &s->a, s->sig + unit_place(s, s->a.unit), room, &l)) {
    return false;
  }
  s->off += l;
  return true;
}

#if SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP
// Whether the caller's message is still the one begin hashed.
static bool msg_unchanged(const slh_sign_session *s) {
  uint8_t d[32];
  sha256_Raw(s->msg, s->msg_len, d);
  bool same = memcmp(d, s->msg_sha, sizeof(d)) == 0;
  memzero(d, sizeof(d));
  return same;
}

// The final comparison, run by the step that completes the second pass (no
// step of its own a caller could leave out): both passes equal and (with
// SLH_HAVE_VERIFY) the signature verifies. Sets the token finish needs.
static bool final_check(slh_sign_session *s) {
  const slh_params *p = s->p;
  (void)p;
#if WHOLE_UNITCK
  // Every unit was compared before it left; what remains is that the second
  // pass did them all, once each, to the signature's length.
  uint32_t w = OK_WORD + (uint32_t)(s->a.unit ^ (uint16_t)(p->k + p->d)) +
               (uint32_t)(s->off ^ slh_sig_bytes(p));
  volatile uint32_t w2 = w;
  bool ok = w == OK_WORD && units_done(s, &s->a) && w2 == OK_WORD;
  if (ok) s->checked_w = CHECKED_W ^ w2 ^ OK_WORD;
  return ok;
#else
  uint8_t second[32];
  sha256_Raw(s->sig, s->off, second);
  uint32_t w = agree_word(second, s->first);
#if SLH_FAULT_HARDENING
  // The second pass did every unit once; the buffer is the signature
  // infected by any difference, so a skipped verdict releases noise.
  w += (uint32_t)(s->a.unit ^ (uint16_t)(p->k + p->d)) +
       (uint32_t)(s->off ^ slh_sig_bytes(p));
  infect(&s->hc, s->nonce, s->first, second, s->sig, s->off);
#endif
  if (TEST_SKIP(2)) w = OK_WORD;
  volatile uint32_t w2 = w;  // checked again, from memory
  bool ok = w == OK_WORD;
  bool faulty = !ok;
#if SLH_HAVE_VERIFY
  ok = ok && verify_body(p, s->hc.vt, s->hc.pk_seed, s->pk_root, s->msg,
                         s->msg_len, s->sig, s->off);
#endif
  // Checked again: one skipped comparison does not release it.
  ok = ok && units_done(s, &s->a) && w2 == OK_WORD;
  memzero(second, sizeof(second));
  // A message the caller changed between the passes also differs: that is
  // not counted as a fault.
  if (faulty && msg_unchanged(s)) fault_detected();
  if (ok) s->checked_w = CHECKED_W ^ w2 ^ OK_WORD;
  return ok;
#endif
}
#endif

int slh_sign_step(slh_sign_session *s) {
  if (!s->active) return -1;
  if (!session_intact(s)) {
    fault_detected();
    if (s->sig != NULL && ((uintptr_t)s->p ^ s->p_inv) == UINTPTR_MAX) {
      memzero(s->sig, slh_sig_bytes(s->p));
    }
    memzero(s, sizeof(*s));
    return -1;
  }
  const slh_params *p = s->p;
  unsigned step = s->step;
  bool ok = true;
#if SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP
  if (s->mode_w == REDUNDANT_W) {
    step %= s->pass_steps;  // the second pass repeats the first
  }
#endif
  // The step says how many units; each pass's count says which.
  if (step < s->fors_steps && (SLH_STEPS_FORS_ONE || s->fors_steps == 1)) {
    for (unsigned i = 0; i < p->k && ok; i++) ok = run_unit(s);
  } else {
    ok = run_unit(s);
  }
  if (!ok) {
    memzero(s->sig, slh_sig_bytes(p));
    memzero(s, sizeof(*s));
    return -1;
  }
  s->done += step_units(s, s->step);
  s->step++;
#if SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP
  if (s->mode_w == REDUNDANT_W && s->step == s->steps && !final_check(s)) {
    memzero(s->sig, slh_sig_bytes(p));
    memzero(s, sizeof(*s));
    return -1;
  }
  if (s->mode_w == REDUNDANT_W && s->step == s->pass_steps) {
    // First pass done: keep its digest, sign again into the same buffer,
    // from the message digest and the positions derived again (a message
    // changed in between fails the comparison).
    bool first_done = units_done(s, &s->a);
#if WHOLE_UNITCK
    // The first pass left only its unit digests; R comes from the session.
    const uint8_t *r = s->r;
#elif WHOLE_HASH1
    // The first pass left only its digest; the buffer still holds poison.
    sha256_Final(&s->run, s->first);
    const uint8_t *r = s->sig;
#else
    sha256_Raw(s->sig, s->off, s->first);
#if SLH_FAULT_HARDENING
    // A unit the second pass skips leaves poison, not the first's bytes.
    memset(s->sig + p->n, POISON, s->off - p->n);
#endif
    const uint8_t *r = s->sig;
#endif
    // A random pause: the second pass starts at no fixed offset from the
    // first.
    JITTER(&s->hc, SLH_JITTER_PASS_BITS);
    // Nothing of the first pass carries over: roots and node too.
    memzero(s->a.roots, sizeof(s->a.roots));
    memzero(s->a.node, sizeof(s->a.node));
    s->a.unit = 0;
#if SLH_SHUFFLE_FORS
    shuffle(s->fors_perm, p->k);  // the second pass's own order
#endif
    bool again = first_done &&
                 steps_redigest(s, &s->a, r, s->pk_root, s->msg, s->msg_len);
    if (!again) {
      if (msg_unchanged(s)) fault_detected();
      memzero(s->sig, slh_sig_bytes(p));
      memzero(s, sizeof(*s));
      return -1;
    }
    s->off = p->n;
  }
#endif
  return s->step < s->steps ? 1 : 0;
}

size_t slh_sign_finish(slh_sign_session *s) {
  // Every unit signed once (both passes, per step), the whole signature.
  bool done = s->active && session_intact(s) && s->step == s->steps &&
              units_done(s, &s->a) && s->off == slh_sig_bytes(s->p);
#if SLH_HAVE_REDUNDANT && SLH_REDUNDANT_PER_STEP
  done = done && (s->mode_w != REDUNDANT_W || units_done(s, &s->b));
#elif SLH_HAVE_REDUNDANT
  // The final comparison passed: its token, not the step count, read twice
  // from memory.
  volatile const uint32_t *tok = &s->checked_w;
  done = done && (s->mode_w != REDUNDANT_W || *tok == CHECKED_W);
#endif
  // An unfinished signature in the signer's own buffer is wiped; a
  // caller's buffer (single or per-step mode) holds only what steps
  // released, and its pointer may be stale by now.
  if (!done && s->active && secure_output(s)) {
    memzero(s->sig, slh_sig_bytes(s->p));
  }
  size_t len = done ? s->off : 0;
#if SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP
  if (s->mode_w == REDUNDANT_W && *tok != CHECKED_W) len = 0;
#endif
  memzero(s, sizeof(*s));
  return len;
}

void slh_sign_abort(slh_sign_session *s) {
  if (s->active && secure_output(s)) memzero(s->sig, slh_sig_bytes(s->p));
  memzero(s, sizeof(*s));
}

bool slh_sign_set_output(slh_sign_session *s, uint8_t *sig) {
  // A whole-signature redundant session writes only to the signer's own
  // buffer: two separate checks refuse to repoint it.
  if (!s->active || secure_output(s)) return false;
  if (s->mode_w == REDUNDANT_W && !SLH_REDUNDANT_PER_STEP && !WHOLE_UNITCK) {
    return false;
  }
  s->sig = sig;
  s->sig_inv = ~(uintptr_t)sig;
  return true;
}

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
  bool ok = keygen_key(p, vt, &s->key, &s->hc, seed);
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
  if (!s->active || s->step >= s->steps) {
    memzero(s, sizeof(*s));
    return -1;
  }
  const slh_params *p = s->p;
  unsigned top = p->d - 1u;
  uint32_t end = keygen_slice_end(s, s->step);
  // The cache is the caller's: only written. PK.root comes from the
  // leaves as computed here, folded in this session (treehash), never
  // from the cache read back.
  slh_adrs a;
  slh_adrs_init(&a, s->hc.vt->adrs_layout);
  slh_adrs_set_layer(&a, top);
  slh_adrs_set_type(&a, SLH_ADRS_TREE);
  for (uint32_t idx = s->next; idx < end; idx++) {
    uint8_t node[SLH_MAX_N], pair[2 * SLH_MAX_N];
    slh_wots_leaf(&s->hc, node, &p->wots, top, 0, idx);
    memcpy(s->top_cache + (size_t)idx * p->n, node, p->n);
    unsigned h = 0;
    while (s->th_sp > 0 && s->th_h[s->th_sp - 1] == h) {
      memcpy(pair, s->th[s->th_sp - 1], p->n);
      memcpy(pair + p->n, node, p->n);
      tree_node(&s->hc, node, pair, &a, h + 1, 0, idx >> (h + 1));
      s->th_sp--;
      h++;
    }
    memcpy(s->th[s->th_sp], node, p->n);
    s->th_h[s->th_sp++] = (uint8_t)h;
  }
  if (s->step + 1u == s->steps) {
    if (s->th_sp != 1 || s->th_h[0] != p->live[top]) {
      memzero(s, sizeof(*s));
      return -1;
    }
    memcpy(s->key.pk_root, s->th[0], p->n);
    prune_up(p, &s->hc, top, 0, s->key.pk_root, NULL);
  }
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

size_t slh_sign_checked(const slh_params *p, const slh_hash_vt *vt,
                        slh_sign_mode mode, const slh_key *key,
                        const uint8_t *msg, size_t msg_len,
                        const uint8_t *opt_rand, const uint8_t *top_cache,
                        uint8_t *sig) {
  return sign_checked_body(p, vt, mode, key, msg, msg_len, opt_rand, top_cache,
                           sig);
}

#if SLH_HAVE_VERIFY
bool slh_verify(const slh_params *p, const slh_hash_vt *vt,
                const uint8_t *pk_seed, const uint8_t *pk_root,
                const uint8_t *msg, size_t msg_len, const uint8_t *sig,
                size_t sig_len) {
  return verify_body(p, vt, pk_seed, pk_root, msg, msg_len, sig, sig_len);
}
#endif  // SLH_HAVE_VERIFY
