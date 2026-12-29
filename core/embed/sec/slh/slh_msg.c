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
// Message hashing: FIPS 205 for SHA-2 and SHAKE, T-based elsewhere
// ---------------------------------------------------------------------------

#if SLH_HASH_BLAKE2S
typedef enum { FAMILY_SHA2, FAMILY_SHAKE, FAMILY_T, FAMILY_BLAKE2S } msg_family;
#else
typedef enum { FAMILY_SHA2, FAMILY_SHAKE, FAMILY_T } msg_family;
#endif

static msg_family family(const slh_hash_vt *vt) {
  switch (vt->msg_family) {
    case SLH_MSG_FAMILY_SHA2:
      return FAMILY_SHA2;
#if SLH_HASH_BLAKE2S
    case SLH_MSG_FAMILY_BLAKE2S:
      return FAMILY_BLAKE2S;
#endif
#if SLH_HASH_KECCAK
    case SLH_MSG_FAMILY_SHAKE:
      return FAMILY_SHAKE;
#endif
    default:
      return FAMILY_T;
  }
}

#if SLH_HASH_BLAKE2S
// Starknet L1's BLAKE2s (slh_hash_blake2s.c): BLAKE2s-256 of a function's
// frame, 08 00 00 00 "SLH-x/v0", then its inputs: a, b, c, the message
// (prefix and bytes) and d (NULL: none).
static void b2s_msg_hash(uint8_t out[32], char function, const uint8_t *a,
                         size_t alen, const uint8_t *b, size_t blen,
                         const uint8_t *c, size_t clen, const slh_msgv *mv,
                         const uint8_t *d, size_t dlen) {
  uint8_t frame[12] = {8, 0, 0, 0, 'S', 'L', 'H', '-', 0, '/', 'v', '0'};
  frame[8] = (uint8_t)function;
  blake2s_state s;
  blake2s_Init(&s, 32);
  blake2s_Update(&s, frame, sizeof(frame));
  blake2s_Update(&s, a, alen);
  blake2s_Update(&s, b, blen);
  if (c != NULL) blake2s_Update(&s, c, clen);
  if (mv != NULL) {
    blake2s_Update(&s, mv->pre, mv->pre_len);
    blake2s_Update(&s, mv->msg, mv->msg_len);
  }
  if (d != NULL) blake2s_Update(&s, d, dlen);
  blake2s_Final(&s, out, 32);
  memzero(&s, sizeof(s));  // it buffered its inputs (SK.prf for PRF_msg)
}
#endif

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

// D = BLAKE2b^DGS(R || S || BLAKE2b^MSG(R || S || PK.root || M')), 64 bytes.
static void zip_digest(const slh_hash_ctx *hc, const uint8_t *r,
                       const uint8_t *pk_root, const slh_msgv *mv,
                       uint8_t d[64]) {
  size_t n = hc->n;
  uint8_t inner[64];
  blake2b_state b;
  blake2b_InitPersonal(&b, 64, ZIP_MSG, sizeof(ZIP_MSG));
  blake2b_Update(&b, r, n);
  blake2b_Update(&b, hc->pk_seed, n);
  blake2b_Update(&b, pk_root, n);
  blake2b_Update(&b, mv->pre, mv->pre_len);
  blake2b_Update(&b, mv->msg, mv->msg_len);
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
                          const uint8_t *sk_prf, const slh_msgv *mv) {
  blake2b_InitKeyPersonal(b, 64, sk_prf, hc->n, ZIP_RND, sizeof(ZIP_RND));
  blake2b_Update(b, hc->pk_seed, hc->n);
  blake2b_Update(b, mv->pre, mv->pre_len);
  blake2b_Update(b, mv->msg, mv->msg_len);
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
  zip_sibling_adrs(hc, &a, out);
}

// The sibling of a given address (prune_up derives each one twice, the
// second address built another way).
static void zip_sibling_adrs(const slh_hash_ctx *hc, const slh_adrs *a,
                             uint8_t *out) {
  blake2b_state b;
  uint8_t full[64];
  blake2b_InitKeyPersonal(&b, 64, hc->sk_prf, hc->n, ZIP_PRN, sizeof(ZIP_PRN));
  blake2b_Update(&b, hc->pk_seed, hc->n);
  blake2b_Update(&b, a->b, a->len);
  blake2b_Final(&b, full, sizeof(full));
  memcpy(out, full, hc->n);
  memzero(full, sizeof(full));
  memzero(&b, sizeof(b));
}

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

#define LEANSPHINCS128 (SLH_HAVE_LEANSPHINCS128 && SLH_HASH_KECCAK)
#if LEANSPHINCS128
// leanSPHINCS-128: M' = 0x00 || 0x0b || "leanSPHINCS" || M (Digest.lean).
static const uint8_t LEANSPHINCS128_TAG[13] = {
    0x00, 0x0b, 'l', 'e', 'a', 'n', 'S', 'P', 'H', 'I', 'N', 'C', 'S'};
#endif

#if SLH_HAVE_LEANSPHINCS160 && SLH_HASH_KECCAK
// leanSPHINCS-160: FIPS 205's framing of M under the context
// "leanSPHINCS:160-v1".
static const uint8_t LEANSPHINCS160_FRAME[20] = {
    0x00, 0x12, 'l', 'e', 'a', 'n', 'S', 'P', 'H', 'I',
    'N',  'C',  'S', ':', '1', '6', '0', '-', 'v', '1'};
#endif

static void prf_msg(const slh_params *p, const slh_hash_ctx *hc,
                    const slh_key *key, const uint8_t *opt_rand,
                    const slh_msgv *mv, uint8_t *r) {
  size_t n = p->n;
#if SLH_HAVE_LEANSPHINCS160 && SLH_HASH_KECCAK
  if (p->msg_mode == SLH_MSG_LEANSPHINCS160) {
    // R0 = Keccak-256(SK.prf[32] || PK.seed || FRAME || M)[:n].
    const uint8_t *parts[] = {key->sk_prf, hc->pk_seed, LEANSPHINCS160_FRAME,
                              mv->pre, mv->msg};
    const size_t lens[] = {sk_len(p), n, sizeof(LEANSPHINCS160_FRAME),
                           mv->pre_len, mv->msg_len};
    uint8_t out[32];
    slh_keccak256(parts, lens, 5, out);
    memcpy(r, out, n);
    memzero(out, sizeof(out));
    return;
  }
#endif
#if LEANSPHINCS128
  if (p->msg_mode == SLH_MSG_LEANSPHINCS128) {
    // R = Keccak-256(SK.prf[32] || PK.seed || M')[:n], deterministic.
    const uint8_t *parts[] = {key->sk_prf, hc->pk_seed, LEANSPHINCS128_TAG,
                              mv->pre, mv->msg};
    const size_t lens[] = {sk_len(p), n, sizeof(LEANSPHINCS128_TAG),
                           mv->pre_len, mv->msg_len};
    uint8_t out[32];
    slh_keccak256(parts, lens, 5, out);
    memcpy(r, out, n);
    memzero(out, sizeof(out));
    return;
  }
#endif
  switch (family(hc->vt)) {
#if SLH_HASH_BLAKE2S
    case FAMILY_BLAKE2S: {
      // R = BLAKE2s-256(frame "SLH-R/v0" || SK.prf || opt_rand || M)[:n].
      uint8_t out[32];
      b2s_msg_hash(out, 'R', key->sk_prf, n, opt_rand, n, NULL, 0, mv, NULL, 0);
      memcpy(r, out, n);
      memzero(out, sizeof(out));
      break;
    }
#endif
    case FAMILY_SHA2: {
      HMAC_SHA256_CTX h;
      uint8_t out[32];
      hmac_sha256_Init(&h, key->sk_prf, n);
      hmac_sha256_Update(&h, opt_rand, n);
      hmac_sha256_Update(&h, mv->pre, mv->pre_len);
      hmac_sha256_Update(&h, mv->msg, mv->msg_len);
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
      shake_absorb(&k, mv->pre, mv->pre_len);
      shake_absorb(&k, mv->msg, mv->msg_len);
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
      slh_t_absorb(&st, mv->pre, mv->pre_len);
      slh_t_absorb(&st, mv->msg, mv->msg_len);
      slh_t_finish(&st, r);
      memzero(&st, sizeof(st));
      break;
    }
  }
}

static void h_msg(const slh_params *p, const slh_hash_ctx *hc, const uint8_t *r,
                  const uint8_t *pk_root, const slh_msgv *mv, uint8_t *out,
                  size_t m) {
  size_t n = p->n;
#if SLH_HAVE_LEANSPHINCS160 && SLH_HASH_KECCAK
  if (p->msg_mode == SLH_MSG_LEANSPHINCS160) {
    // Keccak-256(R || PK.seed || PK.root || FRAME || M): the FORS indices,
    // then the index as FIPS 205 lays it out (m <= 32 bytes).
    const uint8_t *parts[] = {
        r, hc->pk_seed, pk_root, LEANSPHINCS160_FRAME, mv->pre, mv->msg};
    const size_t lens[] = {
        n, n, n, sizeof(LEANSPHINCS160_FRAME), mv->pre_len, mv->msg_len};
    uint8_t d[32];
    slh_keccak256(parts, lens, 6, d);
    memcpy(out, d, m);
    return;
  }
#endif
#if SLH_HAVE_BONSAI
  if (zip274(p)) {
    uint8_t d[64];
    zip_digest(hc, r, pk_root, mv, d);
    memcpy(out, d, m);
    return;
  }
#endif
#if LEANSPHINCS128
  if (p->msg_mode == SLH_MSG_LEANSPHINCS128) {
    // Keccak-256(R || PK.seed || PK.root || M || BE32(i)), i = 0, 1, ...
    for (uint32_t i = 0; i * 32 < m; i++) {
      uint8_t block[32], ib[4];
      slh_store32(ib, i);
      const uint8_t *parts[] = {r, hc->pk_seed, pk_root, mv->pre, mv->msg, ib};
      const size_t lens[] = {n, n, n, mv->pre_len, mv->msg_len, 4};
      slh_keccak256(parts, lens, 6, block);
      size_t take = m - i * 32 < 32 ? m - i * 32 : 32;
      memcpy(out + i * 32, block, take);
    }
    return;
  }
#endif
  switch (family(hc->vt)) {
#if SLH_HASH_BLAKE2S
    case FAMILY_BLAKE2S: {
      // D = BLAKE2s-256(frame "SLH-D/v0" || R || PK.seed || PK.root || M):
      // its first m bytes for m <= 32 (128s); else (128f, m = 34) the
      // blocks BLAKE2s-256(frame "SLH-M/v0" || R || PK.seed || D || BE32(i)),
      // i = 0, 1, .., cut to m.
      uint8_t d[32];
      b2s_msg_hash(d, 'D', r, n, hc->pk_seed, n, pk_root, n, mv, NULL, 0);
      if (m <= sizeof(d)) {
        memcpy(out, d, m);
        break;
      }
      for (uint32_t i = 0; i * 32 < m; i++) {
        uint8_t block[32], ib[4];
        slh_store32(ib, i);
        b2s_msg_hash(block, 'M', r, n, hc->pk_seed, n, d, sizeof(d), NULL, ib,
                     sizeof(ib));
        size_t take = m - i * 32 < 32 ? m - i * 32 : 32;
        memcpy(out + i * 32, block, take);
      }
      break;
    }
#endif
    case FAMILY_SHA2: {
      // MGF1-SHA-256(R || PK.seed || SHA-256(R || PK.seed || PK.root || M))
      uint8_t seed[SLH_MAX_N * 2 + 32 + 4];
      SHA256_CTX s;
      sha256_Init(&s);
      sha256_Update(&s, r, n);
      sha256_Update(&s, hc->pk_seed, n);
      sha256_Update(&s, pk_root, n);
      sha256_Update(&s, mv->pre, mv->pre_len);
      sha256_Update(&s, mv->msg, mv->msg_len);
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
      shake_absorb(&k, mv->pre, mv->pre_len);
      shake_absorb(&k, mv->msg, mv->msg_len);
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
        slh_t_absorb(&st, mv->pre, mv->pre_len);
        slh_t_absorb(&st, mv->msg, mv->msg_len);
        slh_t_finish(&st, block);
        size_t take = m - i * n < n ? m - i * n : n;
        memcpy(out + i * n, block, take);
      }
      break;
    }
  }
}
