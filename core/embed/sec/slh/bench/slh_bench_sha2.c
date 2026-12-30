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

// SLH-DSA-SHA2 category 1 in software: SHA-256 for F, H, PRF and T.
// PK.seed is padded to one 64-byte block and compressed once per key, so
// every hash starts from that midstate and costs one compression for F/H.

#include <string.h>

#include <sec/slh_hash.h>

#include "../slh_hash_internal.h"
#include "memzero.h"
#include "sha2.h"

// This file builds sha2 and sha2-opt on the compression below;
// slh_bench_sha2_small.c includes it again for sha2-small, with
// SLH_SHA2_TC_COMPRESS: trezor-crypto's compression and no -opt instance.
#if SLH_HASH_SHA2 || defined(SLH_SHA2_TC_COMPRESS)

#ifndef SLH_SHA2_VT
#define SLH_SHA2_VT slh_hash_sha2
#define SLH_SHA2_NAME "sha2"
#define SLH_SHA2_VT_OPT slh_hash_sha2_opt
#define SLH_SHA2_NAME_OPT "sha2-opt"
#endif

// SHA-256 compression reading the block as big-endian words directly.
// trezor-crypto's sha256_Transform is the rolled loop, zeroes its schedule
// on every call and wants host-order words, which cost an extra copy; the
// vendored sphincsplus is fully unrolled (7 KB). Unrolling 16 rounds with a
// rolling 16-word schedule is ~2 KB and leaves only a 3-pass loop.
#ifdef SLH_SHA2_TC_COMPRESS
// trezor-crypto's: big-endian words in, the state updated in place (it reads
// all of state_in before writing state_out).
static void compress(uint32_t state[8], const uint8_t block[64]) {
  slh_prim_calls[0]++;
  SLH_UNINIT uint32_t w[16];
  for (int i = 0; i < 16; i++) {
    uint32_t x;
    __builtin_memcpy(&x, block + 4 * i, 4);
    w[i] = __builtin_bswap32(x);
  }
  sha256_Transform(state, w, state);
}
#else
static const uint32_t K[64] = {
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1,
    0x923f82a4, 0xab1c5ed5, 0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3,
    0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786,
    0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147,
    0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13,
    0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b,
    0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a,
    0x5b9cca4f, 0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208,
    0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
};

#define ROTR(x, n) (((x) >> (n)) | ((x) << (32 - (n))))
#define BSIG0(x) (ROTR(x, 2) ^ ROTR(x, 13) ^ ROTR(x, 22))
#define BSIG1(x) (ROTR(x, 6) ^ ROTR(x, 11) ^ ROTR(x, 25))
#define SSIG0(x) (ROTR(x, 7) ^ ROTR(x, 18) ^ ((x) >> 3))
#define SSIG1(x) (ROTR(x, 17) ^ ROTR(x, 19) ^ ((x) >> 10))
#define CH(x, y, z) ((z) ^ ((x) & ((y) ^ (z))))
#define MAJ(x, y, z) (((x) & (y)) | ((z) & ((x) | (y))))

#define ROUND(a, b, c, d, e, f, g, h, i)                    \
  do {                                                      \
    uint32_t t1 = h + BSIG1(e) + CH(e, f, g) + k[i] + w[i]; \
    d += t1;                                                \
    h = t1 + BSIG0(a) + MAJ(a, b, c);                       \
  } while (0)

#define EXPAND(i) \
  w[i] +=         \
      SSIG1(w[((i) + 14) & 15]) + w[((i) + 9) & 15] + SSIG0(w[((i) + 1) & 15])

#define ROUNDS16                     \
  ROUND(a, b, c, d, e, f, g, h, 0);  \
  ROUND(h, a, b, c, d, e, f, g, 1);  \
  ROUND(g, h, a, b, c, d, e, f, 2);  \
  ROUND(f, g, h, a, b, c, d, e, 3);  \
  ROUND(e, f, g, h, a, b, c, d, 4);  \
  ROUND(d, e, f, g, h, a, b, c, 5);  \
  ROUND(c, d, e, f, g, h, a, b, 6);  \
  ROUND(b, c, d, e, f, g, h, a, 7);  \
  ROUND(a, b, c, d, e, f, g, h, 8);  \
  ROUND(h, a, b, c, d, e, f, g, 9);  \
  ROUND(g, h, a, b, c, d, e, f, 10); \
  ROUND(f, g, h, a, b, c, d, e, 11); \
  ROUND(e, f, g, h, a, b, c, d, 12); \
  ROUND(d, e, f, g, h, a, b, c, 13); \
  ROUND(c, d, e, f, g, h, a, b, 14); \
  ROUND(b, c, d, e, f, g, h, a, 15)

static void compress(uint32_t state[8], const uint8_t block[64]) {
  slh_prim_calls[0]++;
  SLH_UNINIT uint32_t w[16];
  for (int i = 0; i < 16; i++) {
    uint32_t x;
    __builtin_memcpy(&x, block + 4 * i, 4);
    w[i] = __builtin_bswap32(x);
  }
  uint32_t a = state[0], b = state[1], c = state[2], d = state[3];
  uint32_t e = state[4], f = state[5], g = state[6], h = state[7];
  const uint32_t *k = K;
  ROUNDS16;
  for (int r = 1; r < 4; r++) {
    k += 16;
    for (int i = 0; i < 16; i++) {
      EXPAND(i);
    }
    ROUNDS16;
  }
  state[0] += a;
  state[1] += b;
  state[2] += c;
  state[3] += d;
  state[4] += e;
  state[5] += f;
  state[6] += g;
  state[7] += h;
}
#endif  // SLH_SHA2_TC_COMPRESS

// The first n bytes of the big-endian state.
static void output(const uint32_t h[8], uint8_t *out, size_t n) {
  for (size_t i = 0; i < n; i += 4) {
    uint32_t x = __builtin_bswap32(h[i / 4]);
    if (n - i >= 4) {
      __builtin_memcpy(out + i, &x, 4);
    } else {
      for (size_t j = 0; j < n - i; j++) out[i + j] = (uint8_t)(x >> (8 * j));
    }
  }
}

static void seed(slh_hash_ctx *hc) {
  __attribute__((aligned(4))) uint8_t block[64] = {0};
  memcpy(block, hc->pk_seed, hc->n);
  memcpy(hc->pre.sha256, sha256_initial_hash_value, 32);  // IV
  compress(hc->pre.sha256, block);
}

static void sha_begin(slh_sha256_state *s, const slh_hash_ctx *hc,
                      const slh_adrs *adrs) {
  memcpy(s->h, hc->pre.sha256, 32);
  memcpy(s->buf, adrs->b, adrs->len);
  s->len = adrs->len;
  s->pre = 64;
}

static void sha_absorb(slh_sha256_state *s, const uint8_t *in, size_t inlen) {
  while (inlen > 0) {
    size_t used = s->len % 64;
    size_t take = 64 - used < inlen ? 64 - used : inlen;
    memcpy(s->buf + used, in, take);
    s->len += take;
    in += take;
    inlen -= take;
    if (used + take == 64) {
      compress(s->h, s->buf);
    }
  }
}

static void sha_finish(slh_sha256_state *s, uint8_t *out, size_t n) {
  // The seed block, if the state started after it, counts towards the
  // message length.
  uint64_t bits = ((uint64_t)s->len + s->pre) * 8;
  size_t used = s->len % 64;
  s->buf[used++] = 0x80;
  if (used > 56) {
    memset(s->buf + used, 0, 64 - used);
    compress(s->h, s->buf);
    used = 0;
  }
  memset(s->buf + used, 0, 56 - used);
  slh_store32(s->buf + 56, (uint32_t)(bits >> 32));
  slh_store32(s->buf + 60, (uint32_t)bits);
  compress(s->h, s->buf);
  output(s->h, out, n);
}

// F, H and PRF: ADRSc || in fits one block after the seed block for every
// n here (22 + 2 * 16 = 54 <= 55), so this is one compression from the
// midstate with nothing zeroed or copied twice. A full 32-byte ADRS
// (SHRINCS research parameters) fits for F and PRF; H takes two blocks.
static void thash(const slh_hash_ctx *hc, uint8_t *out, const slh_adrs *adrs,
                  const uint8_t *in, size_t inlen) {
  size_t al = adrs->len;
  size_t len = al + inlen;
  if (len > 55) {
    SLH_UNINIT slh_sha256_state s;
    sha_begin(&s, hc, adrs);
    sha_absorb(&s, in, inlen);
    sha_finish(&s, out, hc->n);
    return;
  }
  SLH_UNINIT __attribute__((aligned(4))) uint8_t block[64];
  SLH_UNINIT uint32_t h[8];
  __builtin_memcpy(h, hc->pre.sha256, 32);
  for (size_t i = 0; i < al; i++) block[i] = adrs->b[i];
  for (size_t i = 0; i < inlen; i++) block[al + i] = in[i];
  block[len] = 0x80;
  for (size_t i = len + 1; i < 60; i++) block[i] = 0;
  // Bit length including the seed block; under 2^32 bits.
  uint32_t bits = __builtin_bswap32((uint32_t)(64 + len) * 8);
  __builtin_memcpy(block + 60, &bits, 4);
  compress(h, block);
  output(h, out, hc->n);
}

static void t_begin(slh_stream *st, const slh_hash_ctx *hc,
                    const slh_adrs *adrs) {
  st->hc = hc;
  sha_begin(&st->u.sha256, hc, adrs);
}

static void t_absorb(slh_stream *st, const uint8_t *in, size_t inlen) {
  sha_absorb(&st->u.sha256, in, inlen);
}

static void t_finish(slh_stream *st, uint8_t *out) {
  sha_finish(&st->u.sha256, out, st->hc->n);
}

const slh_hash_vt SLH_SHA2_VT = {
    .msg_family = SLH_MSG_FAMILY_SHA2,
    .suite = SLH_SUITE_SHA2,
    .name = SLH_SHA2_NAME,
    .adrs_layout = SLH_ADRS_COMPRESSED,
    .seed = seed,
    .thash = thash,
    .t_begin = t_begin,
    .t_absorb = t_absorb,
    .t_finish = t_finish,
};

#ifdef SLH_SHA2_VT_OPT
// The -opt instance fills the chain and wots_leaf slots, same outputs. An F
// or PRF is one compression from the midstate of the block ADRS || value ||
// padding, and along a chain only the hash address (the last 4 ADRS bytes)
// and the value change: the block is built once and each step patches
// those, copies the midstate and compresses. The plain instance goes
// through slh_thash, which rebuilds the whole block, for every step.

// ADRS || in || padding for al + n <= 55 bytes.
static void block_init(uint8_t block[64], const uint8_t *adrs, size_t al,
                       const uint8_t *in, size_t n) {
  size_t len = al + n;
  memcpy(block, adrs, al);
  memcpy(block + al, in, n);
  block[len] = 0x80;
  memset(block + len + 1, 0, 59 - len);
  uint32_t bits = __builtin_bswap32((uint32_t)(64 + len) * 8);
  __builtin_memcpy(block + 60, &bits, 4);
}

// ADRS word w (1..3, big-endian) inside a block, from the end of the ADRS.
static inline void block_word(uint8_t *block, size_t al, unsigned w,
                              uint32_t v) {
  uint32_t be = __builtin_bswap32(v);
  __builtin_memcpy(block + al - 4 * (4 - w), &be, 4);
}

// One compression of block from the midstate, the value replaced by it.
static inline void block_hash(const slh_hash_ctx *hc, uint8_t *block,
                              size_t al) {
  SLH_UNINIT uint32_t h[8];
  __builtin_memcpy(h, hc->pre.sha256, 32);
  compress(h, block);
  output(h, block + al, hc->n);
}

static void chain(const slh_hash_ctx *hc, uint8_t *out, const uint8_t *in,
                  const slh_adrs *adrs, uint32_t start, uint32_t steps) {
  size_t n = hc->n, al = adrs->len;
  if (al + n > 55) {
    slh_chain_generic(hc, out, in, adrs, start, steps);
    return;
  }
  SLH_UNINIT __attribute__((aligned(4))) uint8_t block[64];
  block_init(block, adrs->b, al, in, n);
  for (uint32_t i = start; i < start + steps; i++) {
    block_word(block, al, 3, i);
    block_hash(hc, block, al);
  }
  memcpy(out, block + al, n);
  memzero(block, sizeof(block));
}

// The whole WOTS key: a PRF block and a chain block built once, each chain
// patching the chain index. The chains run in p's order (SLH_SHUFFLE_CHAINS:
// a random start and stride when signing), their ends enter T_len in index
// order; this slot ran them in index order whatever p said, so the chain
// shuffle did nothing on this backend.
static void wots_leaf(const slh_hash_ctx *hc, uint8_t *out,
                      const slh_wots_params *p, uint32_t layer, uint64_t tree,
                      uint32_t keypair) {
  size_t n = hc->n, al = SLH_ADRS_COMPRESSED;
  if (al + n > 55) {
    slh_wots_leaf_generic(hc, out, p, layer, tree, keypair);
    return;
  }
  slh_adrs a, sk, pk;
  slh_adrs_init(&a, SLH_ADRS_COMPRESSED);
  slh_adrs_set_layer(&a, layer);
  slh_adrs_set_tree(&a, tree);
  slh_adrs_set_word(&a, 1, keypair);
  pk = a;
  sk = a;
  slh_adrs_set_type(&pk, SLH_ADRS_WOTS_PK);
  slh_adrs_set_word(&pk, 1, keypair);
  slh_adrs_set_type(&sk, SLH_ADRS_WOTS_PRF);
  slh_adrs_set_word(&sk, 1, keypair);
  slh_adrs_set_type(&a, SLH_ADRS_WOTS_HASH);
  slh_adrs_set_word(&a, 1, keypair);
  SLH_UNINIT __attribute__((aligned(4))) uint8_t prf[64], ch[64];
  block_init(prf, sk.b, al, hc->sk_seed, n);
  block_init(ch, a.b, al, hc->sk_seed, n);
  SLH_UNINIT slh_sha256_state st;
  SLH_UNINIT uint32_t h[8];
  uint8_t tops[SLH_MAX_WOTS_LEN * SLH_MAX_N];
  unsigned i = slh_wots_first(p);
  for (unsigned c = 0; c < p->len; c++, i = slh_wots_next(p, i)) {
    block_word(prf, al, 2, i);
    __builtin_memcpy(h, hc->pre.sha256, 32);
    compress(h, prf);
    output(h, ch + al, n);
    block_word(ch, al, 2, i);
    for (uint32_t j = 0; j + 1 < p->w; j++) {
      block_word(ch, al, 3, j);
      block_hash(hc, ch, al);
    }
    memcpy(tops + i * n, ch + al, n);
  }
  sha_begin(&st, hc, &pk);
  sha_absorb(&st, tops, p->len * n);
  sha_finish(&st, out, n);
  memzero(tops, sizeof(tops));
  memzero(h, sizeof(h));
  memzero(prf, sizeof(prf));
  memzero(ch, sizeof(ch));
  memzero(&st, sizeof(st));
}

// The FORS / PORS+FP leaf F(PRF(SK.seed)): the PRF block's value becomes
// the secret, then the leaf address replaces the PRF address in place.
static void fors_leaf(const slh_hash_ctx *hc, uint8_t *out, slh_adrs *prf,
                      slh_adrs *leaf, uint32_t idx) {
  size_t n = hc->n, al = prf->len;
  slh_adrs_set_word(prf, 3, idx);
  slh_adrs_set_word(leaf, 3, idx);
  if (al + n > 55) {
    uint8_t sk[SLH_MAX_N];
    thash(hc, sk, prf, hc->sk_seed, n);
    thash(hc, out, leaf, sk, n);
    memzero(sk, sizeof(sk));
    return;
  }
  SLH_UNINIT __attribute__((aligned(4))) uint8_t block[64];
  block_init(block, prf->b, al, hc->sk_seed, n);
  block_hash(hc, block, al);
  memcpy(block, leaf->b, al);
  block_hash(hc, block, al);
  memcpy(out, block + al, n);
  memzero(block, sizeof(block));
}

const slh_hash_vt SLH_SHA2_VT_OPT = {
    .msg_family = SLH_MSG_FAMILY_SHA2,
    .suite = SLH_SUITE_SHA2,
    .name = SLH_SHA2_NAME_OPT,
    .adrs_layout = SLH_ADRS_COMPRESSED,
    .seed = seed,
    .thash = thash,
    .t_begin = t_begin,
    .t_absorb = t_absorb,
    .t_finish = t_finish,
    .chain = chain,
    .wots_leaf = wots_leaf,
    .fors_leaf = fors_leaf,
};
#endif

#endif
