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

#include <stdint.h>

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

// In place: the lanes' words become the interleaved state and back, so no
// copy of the state is left anywhere else.
void slh_keccak_xkcp_f1600(uint64_t s[25]) {
  uint32_t *w = (uint32_t *)s;
  for (int i = 0; i < 25; i++) {
    uint32_t lo = unzip(w[2 * i]), hi = unzip(w[2 * i + 1]);
    w[2 * i] = (lo & 0x0000FFFFu) | (hi << 16);
    w[2 * i + 1] = (lo >> 16) | (hi & 0xFFFF0000u);
  }
  KeccakP1600_Permute_24rounds(w);
  for (int i = 0; i < 25; i++) {
    uint32_t e = w[2 * i], o = w[2 * i + 1];
    w[2 * i] = zip((e & 0x0000FFFFu) | (o << 16));
    w[2 * i + 1] = zip((e >> 16) | (o & 0xFFFF0000u));
  }
}
