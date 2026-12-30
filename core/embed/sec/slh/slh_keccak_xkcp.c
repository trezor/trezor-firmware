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

// Keccak-f[1600] on XKCP's ARMv7-M assembly (xkcp/, SLH_KECCAK_XKCP=1):
// the 25 little-endian lanes to its bit-interleaved layout (the even bits
// of a lane in one word, the odd bits in the next), the permutation, and
// back. The conversions are XKCP's (KeccakP-1600-inplace32BI.c, CC0).

#include <stddef.h>
#include <stdint.h>

// The ADRSc length.
#define SLH_ADRS_COMPRESSED 22
// A buffer that -ftrivial-auto-var-init need not zero: every word read is
// written first.
#if defined(__clang__) || (defined(__GNUC__) && __GNUC__ >= 12)
#define SLH_UNINIT __attribute__((uninitialized))
#else
#define SLH_UNINIT
#endif

void KeccakP1600_Permute_24rounds(uint32_t state[50]);

// The bits of x in the order 0, 2, 4, ... 30, 1, 3, ... 31.
static inline uint32_t unzip(uint32_t x) {
  uint32_t t;
  t = (x ^ (x >> 1)) & 0x22222222u;
  x = x ^ t ^ (t << 1);
  t = (x ^ (x >> 2)) & 0x0C0C0C0Cu;
  x = x ^ t ^ (t << 2);
  t = (x ^ (x >> 4)) & 0x00F000F0u;
  x = x ^ t ^ (t << 4);
  t = (x ^ (x >> 8)) & 0x0000FF00u;
  x = x ^ t ^ (t << 8);
  return x;
}

// The inverse of unzip.
static inline uint32_t zip(uint32_t x) {
  uint32_t t;
  t = (x ^ (x >> 8)) & 0x0000FF00u;
  x = x ^ t ^ (t << 8);
  t = (x ^ (x >> 4)) & 0x00F000F0u;
  x = x ^ t ^ (t << 4);
  t = (x ^ (x >> 2)) & 0x0C0C0C0Cu;
  x = x ^ t ^ (t << 2);
  t = (x ^ (x >> 1)) & 0x22222222u;
  x = x ^ t ^ (t << 1);
  return x;
}

static inline void interleave_lane(uint32_t w[2]) {
  uint32_t lo = unzip(w[0]), hi = unzip(w[1]);
  w[0] = (lo & 0x0000FFFFu) | (hi << 16);
  w[1] = (lo >> 16) | (hi & 0xFFFF0000u);
}

#if SLH_KECCAK_HAVE_BI
// Only words 0..21 of the caller's 50-word workspace are read on entry.
void slh_keccak_bi_short_20(uint32_t state[50]);  // slh_keccak_bi_thumb2.S

// Short leanSPHINCS-160 hashes: 20-byte seed, 22-byte address and a
// 20-byte F, 24-byte WOTS+C encoding or 40-byte H input. Read the input
// before writing the digest, since a chain can use the same buffer for both.
void slh_keccak_bi_thash_20(uint8_t *out, const uint8_t *seed,
                            const uint8_t *adrs, const uint8_t *in,
                            size_t inlen) {
  uint32_t s[50] SLH_UNINIT;
  uint8_t *block = (uint8_t *)s;
  const size_t prefix = 20 + SLH_ADRS_COMPRESSED;
  const size_t len = prefix + inlen;
  const size_t lanes = len / 8 + 1;
  // For all three lengths the first 11 lanes contain the whole padded
  // prefix. Initialize the possible tail words before copying the input.
  for (size_t i = 15; i < 22; i++) s[i] = 0;
  __builtin_memcpy(block, seed, 20);
  __builtin_memcpy(block + 20, adrs, SLH_ADRS_COMPRESSED);
  if (inlen == 40) {
    __builtin_memcpy(block + prefix, in, 40);
  } else {
    __builtin_memcpy(block + prefix, in, 20);
    if (inlen == 24) {
      __builtin_memcpy(block + prefix + 20, in + 20, 4);
    }
  }
  block[len] = 0x01;

  for (size_t i = 0; i < lanes; i++) {
    interleave_lane(s + 2 * i);
  }
  slh_keccak_bi_short_20(s);

  for (size_t i = 0; i < 2; i++) {
    uint32_t even = s[2 * i], odd = s[2 * i + 1];
    uint32_t lo = zip((even & 0xFFFFu) | (odd << 16));
    uint32_t hi = zip((even >> 16) | (odd & 0xFFFF0000u));
    __builtin_memcpy(out + 8 * i, &lo, sizeof(lo));
    __builtin_memcpy(out + 8 * i + sizeof(lo), &hi, sizeof(hi));
  }
  uint32_t tail = zip((s[4] & 0xFFFFu) | (s[5] << 16));
  __builtin_memcpy(out + 16, &tail, sizeof(tail));
}
#endif

#if SLH_KECCAK_HAVE_XKCP
// In place: the lanes' words become the interleaved state and back, so no
// copy of the state is left anywhere else.
void slh_keccak_xkcp_f1600(uint64_t s[25]) {
  uint32_t *w = (uint32_t *)s;
  for (int i = 0; i < 25; i++) {
    interleave_lane(w + 2 * i);
  }
  KeccakP1600_Permute_24rounds(w);
  for (int i = 0; i < 25; i++) {
    uint32_t e = w[2 * i], o = w[2 * i + 1];
    w[2 * i] = zip((e & 0x0000FFFFu) | (o << 16));
    w[2 * i + 1] = zip((e >> 16) | (o & 0xFFFF0000u));
  }
}
#endif
