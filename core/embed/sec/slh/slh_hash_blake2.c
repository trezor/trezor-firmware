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

// Bonsai (ZIP 274, zpq-blake2-160): F, H and PRF are unkeyed BLAKE2s-256,
// T is unkeyed BLAKE2b-512, each started from PK.seed padded to one block
// and compressed once with the final flag clear. Outputs are truncated to n.

#include <string.h>

#include <sec/slh_hash.h>

#include "blake2b.h"
#include "blake2s.h"
#include "memzero.h"

#if SLH_HASH_BLAKE2

// trezor-crypto buffers a full block until more input arrives, because the
// last block needs the final flag. One byte past the seed block forces the
// seed block through the compression; that byte is then dropped.
static void seed(slh_hash_ctx *hc) {
  uint8_t block[128 + 1] = {0};
  memcpy(block, hc->pk_seed, hc->n);

  blake2s_state s;
  blake2s_Init(&s, BLAKE2S_OUTBYTES);
  blake2s_Update(&s, block, 64 + 1);
  memcpy(hc->pre.blake2.s, s.h, sizeof(s.h));

  blake2b_state b;
  blake2b_Init(&b, BLAKE2B_OUTBYTES);
  blake2b_Update(&b, block, 128 + 1);
  memcpy(hc->pre.blake2.b, b.h, sizeof(b.h));
}

#endif  // SLH_HASH_BLAKE2

#if (SLH_HASH_BLAKE2 || SLH_HASH_BLAKE2S) && !SLH_SMALL
// Fast: ADRS || in fits the block after the seed (every F, H and PRF of
// Bonsai), so the hash is one final compression from the midstate, here
// (RFC 7693, section 3.2) instead of through trezor-crypto's buffered API.
// (Starknet L1's BLAKE2s backend, slh_hash_blake2s.c below, runs its
// one-block F and PRF on the same compression.)
static const uint32_t IV[8] = {0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
                               0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19};
static const uint8_t SIGMA[10][16] = {
    {0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15},
    {14, 10, 4, 8, 9, 15, 13, 6, 1, 12, 0, 2, 11, 7, 5, 3},
    {11, 8, 12, 0, 5, 2, 15, 13, 10, 14, 3, 6, 7, 1, 9, 4},
    {7, 9, 3, 1, 13, 12, 11, 14, 2, 6, 5, 10, 4, 0, 15, 8},
    {9, 0, 5, 7, 2, 4, 10, 15, 14, 1, 11, 12, 6, 8, 3, 13},
    {2, 12, 6, 10, 0, 11, 8, 3, 4, 13, 7, 5, 15, 14, 1, 9},
    {12, 5, 1, 15, 14, 13, 4, 10, 0, 7, 6, 3, 9, 2, 8, 11},
    {13, 11, 7, 14, 12, 1, 3, 9, 5, 0, 15, 4, 8, 6, 2, 10},
    {6, 15, 14, 9, 11, 3, 0, 8, 12, 2, 13, 7, 1, 4, 10, 5},
    {10, 2, 8, 4, 7, 6, 1, 5, 15, 11, 9, 14, 3, 12, 13, 0},
};

static inline uint32_t ror32(uint32_t x, unsigned r) {
  return (x >> r) | (x << (32 - r));
}

#define G(a, b, c, d, x, y) \
  do {                      \
    a += b + (x);           \
    d = ror32(d ^ a, 16);   \
    c += d;                 \
    b = ror32(b ^ c, 12);   \
    a += b + (y);           \
    d = ror32(d ^ a, 8);    \
    c += d;                 \
    b = ror32(b ^ c, 7);    \
  } while (0)

// The last compression: t bytes in all, the final flag set.
static void compress_last(uint32_t h[8], const uint32_t m[16], uint32_t t) {
  uint32_t v[16];
  for (int i = 0; i < 8; i++) {
    v[i] = h[i];
    v[i + 8] = IV[i];
  }
  v[12] ^= t;
  v[14] = ~v[14];
#pragma GCC unroll 1  // unrolled: 4.8 KB more and 1.3% slower signing
  for (int r = 0; r < 10; r++) {
    const uint8_t *z = SIGMA[r];
    G(v[0], v[4], v[8], v[12], m[z[0]], m[z[1]]);
    G(v[1], v[5], v[9], v[13], m[z[2]], m[z[3]]);
    G(v[2], v[6], v[10], v[14], m[z[4]], m[z[5]]);
    G(v[3], v[7], v[11], v[15], m[z[6]], m[z[7]]);
    G(v[0], v[5], v[10], v[15], m[z[8]], m[z[9]]);
    G(v[1], v[6], v[11], v[12], m[z[10]], m[z[11]]);
    G(v[2], v[7], v[8], v[13], m[z[12]], m[z[13]]);
    G(v[3], v[4], v[9], v[14], m[z[14]], m[z[15]]);
  }
  for (int i = 0; i < 8; i++) h[i] ^= v[i] ^ v[i + 8];
}
#endif

#if SLH_HASH_BLAKE2
#if !SLH_SMALL
static bool one_block(const slh_hash_ctx *hc, uint8_t *out,
                      const slh_adrs *adrs, const uint8_t *in, size_t inlen) {
  size_t len = adrs->len + inlen;
  if (len > 64) return false;
  uint8_t blk[64] = {0};
  memcpy(blk, adrs->b, adrs->len);
  memcpy(blk + adrs->len, in, inlen);
  uint32_t m[16], h[8];
  for (int i = 0; i < 16; i++) {
    m[i] = (uint32_t)blk[4 * i] | (uint32_t)blk[4 * i + 1] << 8 |
           (uint32_t)blk[4 * i + 2] << 16 | (uint32_t)blk[4 * i + 3] << 24;
  }
  memcpy(h, hc->pre.blake2.s, sizeof(h));
  compress_last(h, m, (uint32_t)(64 + len));
  for (size_t i = 0; i < hc->n; i++)
    out[i] = (uint8_t)(h[i / 4] >> (8 * (i % 4)));
  memzero(blk, sizeof(blk));
  memzero(m, sizeof(m));
  return true;
}
#endif

static void thash(const slh_hash_ctx *hc, uint8_t *out, const slh_adrs *adrs,
                  const uint8_t *in, size_t inlen) {
#if !SLH_SMALL
  if (one_block(hc, out, adrs, in, inlen)) return;
#endif
  blake2s_state s;
  blake2s_Init(&s, BLAKE2S_OUTBYTES);
  memcpy(s.h, hc->pre.blake2.s, sizeof(s.h));
  s.t[0] = 64;
  blake2s_Update(&s, adrs->b, adrs->len);
  blake2s_Update(&s, in, inlen);
  uint8_t digest[BLAKE2S_OUTBYTES];
  blake2s_Final(&s, digest, sizeof(digest));
  memcpy(out, digest, hc->n);
}

static void t_begin(slh_stream *st, const slh_hash_ctx *hc,
                    const slh_adrs *adrs) {
  st->hc = hc;
  blake2b_state *b = &st->u.blake2b;
  blake2b_Init(b, BLAKE2B_OUTBYTES);
  memcpy(b->h, hc->pre.blake2.b, sizeof(b->h));
  b->t[0] = 128;
  blake2b_Update(b, adrs->b, adrs->len);
}

static void t_absorb(slh_stream *st, const uint8_t *in, size_t inlen) {
  blake2b_Update(&st->u.blake2b, in, inlen);
}

static void t_finish(slh_stream *st, uint8_t *out) {
  uint8_t digest[BLAKE2B_OUTBYTES];
  // Blocks compressed so far after the seed block, plus the final one.
  slh_prim_calls[1] += (uint32_t)((st->u.blake2b.t[0] - 128) / 128) + 1;
  blake2b_Final(&st->u.blake2b, digest, sizeof(digest));
  memcpy(out, digest, st->hc->n);
}

const slh_hash_vt slh_hash_blake2 = {
    .name = "blake2",
    .adrs_layout = SLH_ADRS_COMPRESSED,
    .suite = SLH_SUITE_ZIP274,
    .seed = seed,
    .thash = thash,
    .t_begin = t_begin,
    .t_absorb = t_absorb,
    .t_finish = t_finish,
};

#endif  // SLH_HASH_BLAKE2

#if SLH_HASH_BLAKE2S
// Starknet L1's BLAKE2s backend, in this translation unit for the
// compression above.
#include "slh_hash_blake2s.c"
#endif
