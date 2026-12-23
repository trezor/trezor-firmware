/**
 * Copyright (c) 2026 SatoshiLabs
 *
 * Permission is hereby granted, free of charge, to any person obtaining
 * a copy of this software and associated documentation files (the
 * "Software"), to deal in the Software without restriction, including
 * without limitation the rights to use, copy, modify, merge, publish,
 * distribute, sublicense, and/or sell copies of the Software, and to
 * permit persons to whom the Software is furnished to do so, subject to
 * the following conditions:
 *
 * The above copyright notice and this permission notice shall be included
 * in all copies or substantial documentation files.
 *
 * THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS
 * OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
 * MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT.
 * IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY
 * CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT,
 * TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE
 * SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
 */

// Speed-optimized for Trezor Model One (STM32F205, Cortex-M3 @ 120 MHz).
// The M3 has no divider: the old Knuth-D reduction cost a software
// __aeabi_uldivmod call 13 times per field multiply. This version uses
// Solinas reduction mod p, delta-fold reduction mod n, Comba multiply,
// a generator wNAF table in flash, interleaved (Shamir) verification and
// word-wise BE conversion. Representation, point formulas, wNAF width,
// RFC 6979 (HMAC-SHA512), blinding and the public API are unchanged.

#include "p384.h"

#include <string.h>

#include "hmac.h"
#include "memzero.h"
#include "rand.h"
#include "sha2.h"

#define FE_LIMBS 12

typedef struct {
  uint32_t v[FE_LIMBS];
} fe384;

// P-384 field prime: 2^384 - 2^128 - 2^96 + 2^32 - 1
static const fe384 P384_P = {{
    0xffffffffu, 0x00000000u, 0x00000000u, 0xffffffffu,
    0xfffffffeu, 0xffffffffu, 0xffffffffu, 0xffffffffu,
    0xffffffffu, 0xffffffffu, 0xffffffffu, 0xffffffffu
}};

// P-384 group order
static const fe384 P384_N = {{
    0xccc52973u, 0xecec196au, 0x48b0a77au, 0x581a0db2u,
    0xf4372ddfu, 0xc7634d81u, 0xffffffffu, 0xffffffffu,
    0xffffffffu, 0xffffffffu, 0xffffffffu, 0xffffffffu
}};

// delta = 2^384 - n (190 bits): x*2^384 == x*delta (mod n).
static const uint32_t P384_DELTA[6] = {
    0x333ad68du, 0x1313e695u, 0xb74f5885u,
    0xa7e5f24du, 0x0bc8d220u, 0x389cb27eu
};

// eps = 2^128 + 2^96 - 2^32 + 1 == 2^384 (mod p).
static const uint32_t P384_EPS[5] = {
    0x00000001u, 0xffffffffu, 0xffffffffu, 0x00000000u, 0x00000001u
};

// P-384 curve coefficient b
static const fe384 P384_B = {{
    0xd3ec2aefu, 0x2a85c8edu, 0x8a2ed19du, 0xc656398du,
    0x5013875au, 0x0314088fu, 0xfe814112u, 0x181d9c6eu,
    0xe3f82d19u, 0x988e056bu, 0xe23ee7e4u, 0xb3312fa7u
}};

// ---------------------------------------------------------------------
// Basic limb helpers

static int fe_is_zero(const fe384 *x) {
  uint32_t acc = 0;
  for (int i = 0; i < FE_LIMBS; i++) acc |= x->v[i];
  return acc == 0;
}

static int fe_cmp(const fe384 *a, const fe384 *b) {
  for (int i = FE_LIMBS - 1; i >= 0; i--) {
    if (a->v[i] != b->v[i]) return a->v[i] < b->v[i] ? -1 : 1;
  }
  return 0;
}

static void fe_copy(fe384 *out, const fe384 *x) { *out = *x; }
static void fe_zero(fe384 *x) { memset(x, 0, sizeof(*x)); }
static void fe_one(fe384 *x) { memset(x, 0, sizeof(*x)); x->v[0] = 1; }

// Word-wise big-endian conversion (12 word ops instead of 48 byte ops).
static void fe_from_be48(const uint8_t in[48], fe384 *out) {
  for (int i = 0; i < FE_LIMBS; i++) {
    const uint8_t *q = in + 4 * (FE_LIMBS - 1 - i);
    out->v[i] = ((uint32_t)q[0] << 24) | ((uint32_t)q[1] << 16) |
                ((uint32_t)q[2] << 8) | (uint32_t)q[3];
  }
}

static void fe_to_be48(const fe384 *x, uint8_t out[48]) {
  for (int i = 0; i < FE_LIMBS; i++) {
    uint32_t w = x->v[FE_LIMBS - 1 - i];
    out[4 * i + 0] = (uint8_t)(w >> 24);
    out[4 * i + 1] = (uint8_t)(w >> 16);
    out[4 * i + 2] = (uint8_t)(w >> 8);
    out[4 * i + 3] = (uint8_t)w;
  }
}

static void fe_sub_inplace(fe384 *a, const fe384 *b) {
  uint64_t borrow = 0;
  for (int i = 0; i < FE_LIMBS; i++) {
    uint64_t cur = (uint64_t)a->v[i] - b->v[i] - borrow;
    a->v[i] = (uint32_t)cur;
    borrow = (cur >> 32) & 1u;
  }
}

static void fe_addmod(fe384 *out, const fe384 *a, const fe384 *b,
                      const fe384 *mod) {
  uint64_t carry = 0;
  for (int i = 0; i < FE_LIMBS; i++) {
    uint64_t sum = (uint64_t)a->v[i] + b->v[i] + carry;
    out->v[i] = (uint32_t)sum;
    carry = sum >> 32;
  }
  if (carry || fe_cmp(out, mod) >= 0) fe_sub_inplace(out, mod);
}

static void fe_submod(fe384 *out, const fe384 *a, const fe384 *b,
                      const fe384 *mod) {
  uint64_t borrow = 0;
  for (int i = 0; i < FE_LIMBS; i++) {
    uint64_t diff = (uint64_t)a->v[i] - b->v[i] - borrow;
    out->v[i] = (uint32_t)diff;
    borrow = (diff >> 32) & 1u;
  }
  if (borrow) {
    uint64_t carry = 0;
    for (int i = 0; i < FE_LIMBS; i++) {
      uint64_t sum = (uint64_t)out->v[i] + mod->v[i] + carry;
      out->v[i] = (uint32_t)sum;
      carry = sum >> 32;
    }
  }
}

// out = -a mod mod. Branchless; safe when out aliases a.
static void fe_negmod(fe384 *out, const fe384 *a, const fe384 *mod) {
  uint32_t nz = 0;
  for (int i = 0; i < FE_LIMBS; i++) nz |= a->v[i];
  uint32_t mask = 0u - (uint32_t)(nz != 0);
  uint64_t borrow = 0;
  for (int i = 0; i < FE_LIMBS; i++) {
    uint64_t cur = (uint64_t)(mod->v[i] & mask) - a->v[i] - borrow;
    out->v[i] = (uint32_t)cur;
    borrow = (cur >> 32) & 1u;
  }
}

// dst[0..dstlen) += src[0..srclen) * 2^(32*off); carry ripples to the top.
static uint32_t add_words(uint32_t *dst, int dstlen, const uint32_t *src,
                          int srclen, int off) {
  uint64_t carry = 0;
  for (int i = 0; i < srclen; i++) {
    uint64_t cur = (uint64_t)dst[off + i] + src[i] + carry;
    dst[off + i] = (uint32_t)cur;
    carry = cur >> 32;
  }
  for (int j = off + srclen; carry && j < dstlen; j++) {
    uint64_t cur = (uint64_t)dst[j] + carry;
    dst[j] = (uint32_t)cur;
    carry = cur >> 32;
  }
  return (uint32_t)carry;
}

// dst[0..dstlen) -= src[0..srclen) * 2^(32*off).
static uint32_t sub_words(uint32_t *dst, int dstlen, const uint32_t *src,
                          int srclen, int off) {
  uint64_t borrow = 0;
  for (int i = 0; i < srclen; i++) {
    uint64_t cur = (uint64_t)dst[off + i] - src[i] - borrow;
    dst[off + i] = (uint32_t)cur;
    borrow = (cur >> 32) & 1u;
  }
  for (int j = off + srclen; borrow && j < dstlen; j++) {
    uint64_t cur = (uint64_t)dst[j] - borrow;
    dst[j] = (uint32_t)cur;
    borrow = (cur >> 32) & 1u;
  }
  return (uint32_t)borrow;
}

// out = r - mod if r >= mod, else r. Branchless.
static void fe_cond_sub(fe384 *out, const uint32_t r[FE_LIMBS],
                        const fe384 *mod) {
  uint32_t diff[FE_LIMBS];
  uint64_t borrow = 0;
  for (int i = 0; i < FE_LIMBS; i++) {
    uint64_t cur = (uint64_t)r[i] - mod->v[i] - borrow;
    diff[i] = (uint32_t)cur;
    borrow = (cur >> 32) & 1u;
  }
  uint32_t keep = 0u - (uint32_t)borrow;
  for (int i = 0; i < FE_LIMBS; i++)
    out->v[i] = (r[i] & keep) | (diff[i] & ~keep);
}

// ---------------------------------------------------------------------
// Multiplication and fast reduction (no division anywhere)

// Comba multiplication: 144 32x32->64 products, three 32-bit accumulators.
static void comba_mul(uint32_t prod[FE_LIMBS * 2], const uint32_t a[FE_LIMBS],
                      const uint32_t b[FE_LIMBS]) {
  uint32_t c0 = 0, c1 = 0, c2 = 0;
  for (int k = 0; k < FE_LIMBS * 2; k++) {
    int first = k >= FE_LIMBS ? k - (FE_LIMBS - 1) : 0;
    int last = k < FE_LIMBS ? k : FE_LIMBS - 1;
    for (int i = first; i <= last; i++) {
      uint64_t product = (uint64_t)a[i] * b[k - i];
      uint64_t sum = (uint64_t)c0 + (uint32_t)product;
      c0 = (uint32_t)sum;
      sum = (uint64_t)c1 + (uint32_t)(product >> 32) + (sum >> 32);
      c1 = (uint32_t)sum;
      c2 += (uint32_t)(sum >> 32);
    }
    prod[k] = c0;
    c0 = c1;
    c1 = c2;
    c2 = 0;
  }
}

// Reduce a 768-bit product mod p via 2^384 == 2^128 + 2^96 - 2^32 + 1.
static void fe_reduce_p(const uint32_t prod[FE_LIMBS * 2], fe384 *out) {
  const uint32_t *h = prod + FE_LIMBS;
  uint32_t s[17];
  memcpy(s, prod, FE_LIMBS * sizeof(uint32_t));
  memset(s + FE_LIMBS, 0, 5 * sizeof(uint32_t));
  // S = L + H + H*2^96 + H*2^128 - H*2^32   (< 2^513, >= 0)
  add_words(s, 17, h, 12, 0);
  add_words(s, 17, h, 12, 3);
  add_words(s, 17, h, 12, 4);
  sub_words(s, 17, h, 12, 1);
  // R = S_lo + H2 + H2*2^96 + H2*2^128 - H2*2^32   (< 2^385, >= 0)
  const uint32_t *h2 = s + FE_LIMBS;
  uint32_t r[13];
  memcpy(r, s, FE_LIMBS * sizeof(uint32_t));
  r[12] = 0;
  add_words(r, 13, h2, 5, 0);
  add_words(r, 13, h2, 5, 3);
  add_words(r, 13, h2, 5, 4);
  sub_words(r, 13, h2, 5, 1);
  // r[12] in {0,1}; fold the carry with eps twice (branchless). The new
  // carry (if any) ripples into r[12]; after two passes r < 2^384.
  for (int i = 0; i < 2; i++) {
    uint32_t mask = 0u - r[12];
    r[12] = 0;
    uint32_t e[5];
    for (int j = 0; j < 5; j++) e[j] = P384_EPS[j] & mask;
    add_words(r, 13, e, 5, 0);
  }
  fe_cond_sub(out, r, &P384_P);
}

// Reduce a 768-bit product mod n via 2^384 == delta (mod n), delta < 2^190.
static void fe_reduce_n(const uint32_t prod[FE_LIMBS * 2], fe384 *out) {
  const uint32_t *h = prod + FE_LIMBS;
  uint32_t acc[19];
  memcpy(acc, prod, FE_LIMBS * sizeof(uint32_t));
  memset(acc + FE_LIMBS, 0, 7 * sizeof(uint32_t));
  // acc = L + delta*H   (< 2^384 + 2^574)
  for (int i = 0; i < 6; i++) {
    uint64_t carry = 0;
    for (int j = 0; j < 12; j++) {
      uint64_t cur = (uint64_t)P384_DELTA[i] * h[j] + acc[i + j] + carry;
      acc[i + j] = (uint32_t)cur;
      carry = cur >> 32;
    }
    for (int k = i + 12; carry; k++) {
      uint64_t cur = (uint64_t)acc[k] + carry;
      acc[k] = (uint32_t)cur;
      carry = cur >> 32;
    }
  }
  // H2 = acc >> 384 <= delta < 2^190: 6 words suffice.
  const uint32_t *h2 = acc + FE_LIMBS;
  uint32_t r[13];
  memcpy(r, acc, FE_LIMBS * sizeof(uint32_t));
  r[12] = 0;
  // r = acc_lo + delta*H2   (< 2^384 + 2^380)
  for (int i = 0; i < 6; i++) {
    uint64_t carry = 0;
    for (int j = 0; j < 6; j++) {
      uint64_t cur = (uint64_t)P384_DELTA[i] * h2[j] + r[i + j] + carry;
      r[i + j] = (uint32_t)cur;
      carry = cur >> 32;
    }
    for (int k = i + 6; carry; k++) {
      uint64_t cur = (uint64_t)r[k] + carry;
      r[k] = (uint32_t)cur;
      carry = cur >> 32;
    }
  }
  for (int i = 0; i < 2; i++) {
    uint32_t mask = 0u - r[12];
    r[12] = 0;
    uint32_t d[6];
    for (int j = 0; j < 6; j++) d[j] = P384_DELTA[j] & mask;
    add_words(r, 13, d, 6, 0);
  }
  fe_cond_sub(out, r, &P384_N);
}

static void fe_mul_p(fe384 *out, const fe384 *a, const fe384 *b) {
  uint32_t prod[FE_LIMBS * 2];
  comba_mul(prod, a->v, b->v);
  fe_reduce_p(prod, out);
}

static void fe_mul_n(fe384 *out, const fe384 *a, const fe384 *b) {
  uint32_t prod[FE_LIMBS * 2];
  comba_mul(prod, a->v, b->v);
  fe_reduce_n(prod, out);
}

// Comba squaring: off-diagonal products computed once and doubled
// (78 instead of 144 multiplications).
static void fe_sqr_p(fe384 *out, const fe384 *a) {
  uint32_t prod[FE_LIMBS * 2];
  uint32_t c0 = 0, c1 = 0, c2 = 0;
  for (int k = 0; k < FE_LIMBS * 2; k++) {
    int first = k >= FE_LIMBS ? k - (FE_LIMBS - 1) : 0;
    for (int i = first; i <= k - i; i++) {
      int j = k - i;
      uint64_t product = (uint64_t)a->v[i] * a->v[j];
      uint32_t lo = (uint32_t)product;
      uint32_t hi = (uint32_t)(product >> 32);
      uint64_t sum;
      if (i == j) {
        sum = (uint64_t)c0 + lo;
        c0 = (uint32_t)sum;
        sum = (uint64_t)c1 + hi + (sum >> 32);
        c1 = (uint32_t)sum;
        c2 += (uint32_t)(sum >> 32);
      } else {
        uint32_t d0 = lo << 1;
        uint32_t d1 = (hi << 1) | (lo >> 31);
        sum = (uint64_t)c0 + d0;
        c0 = (uint32_t)sum;
        sum = (uint64_t)c1 + d1 + (sum >> 32);
        c1 = (uint32_t)sum;
        c2 += (hi >> 31) + (uint32_t)(sum >> 32);
      }
    }
    prod[k] = c0;
    c0 = c1;
    c1 = c2;
    c2 = 0;
  }
  fe_reduce_p(prod, out);
}

static int fe_is_one(const fe384 *x) {
  if (x->v[0] != 1) return 0;
  for (int i = 1; i < FE_LIMBS; i++)
    if (x->v[i] != 0) return 0;
  return 1;
}

static void fe_shr1(fe384 *x) {
  for (int i = 0; i < FE_LIMBS - 1; i++)
    x->v[i] = (x->v[i] >> 1) | (x->v[i + 1] << 31);
  x->v[FE_LIMBS - 1] >>= 1;
}

static void fe_add_and_half(fe384 *x, const fe384 *mod) {
  uint64_t carry = 0;
  for (int i = 0; i < FE_LIMBS; i++) {
    uint64_t sum = (uint64_t)x->v[i] + mod->v[i] + carry;
    x->v[i] = (uint32_t)sum;
    carry = sum >> 32;
  }
  fe_shr1(x);
  if (carry) x->v[FE_LIMBS - 1] |= 0x80000000u;
}

// Binary extended GCD (mod odd): shifts, adds, subtracts only.
static void fe_invmod(fe384 *out, const fe384 *a, const fe384 *mod) {
  if (fe_is_zero(a)) {
    fe_zero(out);
    return;
  }
  fe384 u, v, x1, x2;
  fe_copy(&u, a);
  fe_copy(&v, mod);
  fe_one(&x1);
  fe_zero(&x2);
  while (!fe_is_one(&u)) {
    while (!(u.v[0] & 1u)) {
      fe_shr1(&u);
      if (x1.v[0] & 1u) fe_add_and_half(&x1, mod);
      else fe_shr1(&x1);
    }
    while (!(v.v[0] & 1u)) {
      fe_shr1(&v);
      if (x2.v[0] & 1u) fe_add_and_half(&x2, mod);
      else fe_shr1(&x2);
    }
    if (fe_is_one(&u)) break;
    if (fe_cmp(&u, &v) >= 0) {
      fe_sub_inplace(&u, &v);
      fe_submod(&x1, &x1, &x2, mod);
    } else {
      fe_sub_inplace(&v, &u);
      fe_submod(&x2, &x2, &x1, mod);
    }
  }
  fe_copy(out, &x1);
}

static void fe_mul_small(fe384 *out, const fe384 *a, uint32_t k,
                         const fe384 *mod) {
  fe384 tmp;
  fe_copy(&tmp, a);
  if (k == 2) {
    fe_addmod(out, &tmp, &tmp, mod);
  } else if (k == 4) {
    fe_addmod(out, &tmp, &tmp, mod);
    fe_addmod(out, out, out, mod);
  } else if (k == 8) {
    fe_addmod(out, &tmp, &tmp, mod);
    fe_addmod(out, out, out, mod);
    fe_addmod(out, out, out, mod);
  } else if (k == 3) {
    fe_addmod(out, &tmp, &tmp, mod);
    fe_addmod(out, out, &tmp, mod);
  } else {
    fe_zero(out);
    for (int i = 0; i < 32; i++) {
      if (k & (1u << i)) fe_addmod(out, out, &tmp, mod);
      fe_addmod(&tmp, &tmp, &tmp, mod);
    }
  }
}

// ---------------------------------------------------------------------
// Jacobian point arithmetic (a = -3)

typedef struct {
  fe384 x;
  fe384 y;
  fe384 z; // z == 0 means infinity
} p384_point;

typedef struct {
  fe384 x;
  fe384 y;
} p384_affine;

// {G, 3G, ..., 15G}, affine, little-endian 32-bit limbs (768 bytes of flash).
static const p384_affine p384_g_odd[8] = {
    {// 1G
     {{0x72760ab7u, 0x3a545e38u, 0xbf55296cu, 0x5502f25du, 0x82542a38u, 0x59f741e0u, 0x8ba79b98u, 0x6e1d3b62u, 0xf320ad74u, 0x8eb1c71eu, 0xbe8b0537u, 0xaa87ca22u}},
     {{0x90ea0e5fu, 0x7a431d7cu, 0x1d7e819du, 0x0a60b1ceu, 0xb5f0b8c0u, 0xe9da3113u, 0x289a147cu, 0xf8f41dbdu, 0x9292dc29u, 0x5d9e98bfu, 0x96262c6fu, 0x3617de4au}}},
    {// 3G
     {{0x0500c831u, 0x02d7e5c7u, 0x5026580du, 0xb408bbaeu, 0xd3566da6u, 0xbea4f240u, 0x202dcd06u, 0xcb9d3910u, 0x5fdc7d98u, 0x64793c7eu, 0x606ffa14u, 0x077a41d4u}},
     {{0x0a2f1df1u, 0xb65f2860u, 0xe4b5d298u, 0xc24abd6bu, 0xdc111eacu, 0xf7684c0eu, 0x85115aa5u, 0x8520b41cu, 0x02a9fc99u, 0x7d0bbe96u, 0x0b0c4283u, 0xc995f7cau}}},
    {// 5G
     {{0x836d84bcu, 0x0abcdbc3u, 0x1ca297e6u, 0x37882f4au, 0xe56583b0u, 0x4f6661cbu, 0xbff98fc5u, 0xf208e51du, 0xa025e467u, 0x573cac5eu, 0xc251c777u, 0x11de24a2u}},
     {{0xe6c1713au, 0x184414abu, 0x0ae8fb33u, 0x3177686du, 0xb6901aebu, 0x8c986533u, 0x54d5dee8u, 0x284b4477u, 0x0a00e7c5u, 0x0f5837e9u, 0x7440f92du, 0x8fa696c7u}}},
    {// 7G
     {{0x8fb6d0e1u, 0x040f05b4u, 0x55b9ebb2u, 0x8b05526fu, 0xfa7b1c50u, 0x2d58cc9du, 0xfbea5ffau, 0xad6fe997u, 0x234edffeu, 0xf29f8ebfu, 0x65ce4788u, 0x283c1d73u}},
     {{0xc512ef8cu, 0x64664cdau, 0x32a78f9eu, 0x30d84edeu, 0x1dbd2256u, 0xd9c92cd0u, 0xed799729u, 0x1a61d867u, 0x8c169047u, 0xba52efdbu, 0x61e41b88u, 0x9475c990u}}},
    {// 9G
     {{0x1079118bu, 0x5c55e446u, 0xfee2b953u, 0xc388528bu, 0x85fb6e21u, 0xc6cb1ee2u, 0x1e6fd3bau, 0x2216f729u, 0xb025b78fu, 0xf1bf29b8u, 0x049bcb3eu, 0x8f0a39a4u}},
     {{0xac664af8u, 0x262da4f9u, 0xdfd51b68u, 0x9e743efeu, 0xaed9b302u, 0xb7678854u, 0xa3c400c6u, 0x9a9b3d7cu, 0x22c3a979u, 0x452c4a53u, 0x38b601d6u, 0x62c77e14u}}},
    {// 11G
     {{0x55b4ddd8u, 0x26356f3bu, 0x3afb81d6u, 0x4749b66eu, 0x892d3f8cu, 0x56c9fd14u, 0x5837c374u, 0x7fe935edu, 0x904816c5u, 0xda1eeec2u, 0x7da7b998u, 0x099056e2u}},
     {{0x38c5e0bbu, 0x7d5dba81u, 0x63aaff35u, 0x5466d512u, 0x1b52a325u, 0x43ff93f4u, 0xdfc363fdu, 0x6fc4eed8u, 0x4ac5e039u, 0x68850554u, 0x4e30ab96u, 0x2e4c0c23u}}},
    {// 13G
     {{0x3b5cbce7u, 0xaaf1ca1eu, 0xabd99f1bu, 0x9ee5f441u, 0xf0f11c13u, 0x6267bcd1u, 0xf01f873fu, 0x9632bff9u, 0x2ffcc6abu, 0xafdaf500u, 0xb67aea5bu, 0xa567ba97u}},
     {{0x36f429ccu, 0x6423a127u, 0x72218a7du, 0x776bcb82u, 0x57857d66u, 0x86329be0u, 0x46932ec0u, 0x51855950u, 0xaf164eccu, 0x644e4147u, 0x989f3318u, 0xde1b38b3u}}},
    {// 15G
     {{0x9606860bu, 0x4b88701au, 0x10b6383bu, 0xa849557au, 0xda7c4e9cu, 0x5b21f9f7u, 0xfff01c20u, 0x22a94156u, 0xd8135255u, 0x8cc15c11u, 0xb32b0105u, 0xb3d13fc8u}},
     {{0x33f7bd62u, 0x985d588du, 0xb284af50u, 0x838d24f8u, 0x73dfbfd9u, 0x84d11143u, 0x1d749af4u, 0xeebac4a1u, 0x36164b1bu, 0x1b049b25u, 0xdf9162a6u, 0x152919e7u}}},
};

static void pt_infinity(p384_point *pt) {
  fe_zero(&pt->x);
  fe_zero(&pt->y);
  fe_zero(&pt->z);
}

static int pt_is_infinity(const p384_point *pt) { return fe_is_zero(&pt->z); }

static void pt_double(p384_point *out, const p384_point *pt) {
  if (pt_is_infinity(pt) || fe_is_zero(&pt->y)) {
    pt_infinity(out);
    return;
  }
  fe384 delta, gamma, beta, alpha, x3, z3, y3;
  fe_sqr_p(&delta, &pt->z);
  fe_sqr_p(&gamma, &pt->y);
  fe_mul_p(&beta, &pt->x, &gamma);
  fe384 xm, xp, t;
  fe_submod(&xm, &pt->x, &delta, &P384_P);
  fe_addmod(&xp, &pt->x, &delta, &P384_P);
  fe_mul_p(&t, &xm, &xp);
  fe_mul_small(&alpha, &t, 3, &P384_P);
  fe_sqr_p(&x3, &alpha);
  fe_mul_small(&t, &beta, 8, &P384_P);
  fe_submod(&x3, &x3, &t, &P384_P);
  fe_addmod(&t, &pt->y, &pt->z, &P384_P);
  fe_sqr_p(&z3, &t);
  fe_submod(&z3, &z3, &gamma, &P384_P);
  fe_submod(&z3, &z3, &delta, &P384_P);
  fe_mul_small(&t, &beta, 4, &P384_P);
  fe_submod(&t, &t, &x3, &P384_P);
  fe_mul_p(&y3, &alpha, &t);
  fe_sqr_p(&t, &gamma);
  fe_mul_small(&t, &t, 8, &P384_P);
  fe_submod(&y3, &y3, &t, &P384_P);
  fe_copy(&out->x, &x3);
  fe_copy(&out->y, &y3);
  fe_copy(&out->z, &z3);
}

static void pt_add(p384_point *out, const p384_point *p1,
                   const p384_point *p2) {
  if (pt_is_infinity(p1)) { *out = *p2; return; }
  if (pt_is_infinity(p2)) { *out = *p1; return; }
  fe384 z1z1, z2z2, u1, u2, s1, s2;
  fe_sqr_p(&z1z1, &p1->z);
  fe_sqr_p(&z2z2, &p2->z);
  fe_mul_p(&u1, &p1->x, &z2z2);
  fe_mul_p(&u2, &p2->x, &z1z1);
  fe384 t;
  fe_mul_p(&t, &p2->z, &z2z2);
  fe_mul_p(&s1, &p1->y, &t);
  fe_mul_p(&t, &p1->z, &z1z1);
  fe_mul_p(&s2, &p2->y, &t);
  if (fe_cmp(&u1, &u2) == 0) {
    if (fe_cmp(&s1, &s2) != 0) pt_infinity(out);
    else pt_double(out, p1);
    return;
  }
  fe384 h, i2, j, r, v, x3, y3, z3;
  fe_submod(&h, &u2, &u1, &P384_P);
  fe_addmod(&t, &h, &h, &P384_P);
  fe_sqr_p(&i2, &t);
  fe_mul_p(&j, &h, &i2);
  fe_submod(&t, &s2, &s1, &P384_P);
  fe_addmod(&r, &t, &t, &P384_P);
  fe_mul_p(&v, &u1, &i2);
  fe_sqr_p(&x3, &r);
  fe_submod(&x3, &x3, &j, &P384_P);
  fe_submod(&x3, &x3, &v, &P384_P);
  fe_submod(&x3, &x3, &v, &P384_P);
  fe_submod(&t, &v, &x3, &P384_P);
  fe_mul_p(&y3, &r, &t);
  fe_mul_small(&t, &j, 2, &P384_P);
  fe_mul_p(&t, &t, &s1);
  fe_submod(&y3, &y3, &t, &P384_P);
  fe_addmod(&t, &p1->z, &p2->z, &P384_P);
  fe_sqr_p(&z3, &t);
  fe_submod(&z3, &z3, &z1z1, &P384_P);
  fe_submod(&z3, &z3, &z2z2, &P384_P);
  fe_mul_p(&z3, &z3, &h);
  fe_copy(&out->x, &x3);
  fe_copy(&out->y, &y3);
  fe_copy(&out->z, &z3);
}

// Add an affine point (Z2 = 1) to a Jacobian point.
static void pt_add_mixed(p384_point *out, const p384_point *p1,
                         const fe384 *x2, const fe384 *y2) {
  if (pt_is_infinity(p1)) {
    fe_copy(&out->x, x2);
    fe_copy(&out->y, y2);
    fe_one(&out->z);
    return;
  }
  fe384 z1z1, u2, s2, h, i2, j, r, v, x3, y3, z3, t;
  fe_sqr_p(&z1z1, &p1->z);
  fe_mul_p(&u2, x2, &z1z1);
  fe_mul_p(&t, y2, &p1->z);
  fe_mul_p(&s2, &t, &z1z1);
  fe_submod(&h, &u2, &p1->x, &P384_P);
  if (fe_is_zero(&h)) {
    if (fe_cmp(&s2, &p1->y) == 0) pt_double(out, p1);
    else pt_infinity(out);
    return;
  }
  fe_mul_small(&t, &h, 2, &P384_P);
  fe_sqr_p(&i2, &t);
  fe_mul_p(&j, &h, &i2);
  fe_submod(&t, &s2, &p1->y, &P384_P);
  fe_mul_small(&r, &t, 2, &P384_P);
  fe_mul_p(&v, &p1->x, &i2);
  fe_sqr_p(&x3, &r);
  fe_submod(&x3, &x3, &j, &P384_P);
  fe_submod(&x3, &x3, &v, &P384_P);
  fe_submod(&x3, &x3, &v, &P384_P);
  fe_submod(&t, &v, &x3, &P384_P);
  fe_mul_p(&y3, &r, &t);
  fe_mul_small(&t, &j, 2, &P384_P);
  fe_mul_p(&t, &t, &p1->y);
  fe_submod(&y3, &y3, &t, &P384_P);
  fe_mul_p(&z3, &p1->z, &h);
  fe_addmod(&z3, &z3, &z3, &P384_P);
  fe_copy(&out->x, &x3);
  fe_copy(&out->y, &y3);
  fe_copy(&out->z, &z3);
}

static void scalar_to_13(const fe384 *d, uint32_t out[13]) {
  memset(out, 0, sizeof(uint32_t) * 13);
  for (int i = 0; i < FE_LIMBS; i++) out[i] = d->v[i];
}

// Normalize eight Jacobian points with one field inversion.
static void pt_normalize_batch(p384_affine out[8],
                               const p384_point points[8]) {
  fe384 products[8];
  fe_copy(&products[0], &points[0].z);
  for (int i = 1; i < 8; i++)
    fe_mul_p(&products[i], &products[i - 1], &points[i].z);
  fe384 inverse, zinv, zinv2, zinv3;
  fe_invmod(&inverse, &products[7], &P384_P);
  for (int i = 7; i >= 0; i--) {
    if (i == 0) {
      fe_copy(&zinv, &inverse);
    } else {
      fe_mul_p(&zinv, &inverse, &products[i - 1]);
      fe_mul_p(&inverse, &inverse, &points[i].z);
    }
    fe_sqr_p(&zinv2, &zinv);
    fe_mul_p(&zinv3, &zinv2, &zinv);
    fe_mul_p(&out[i].x, &points[i].x, &zinv2);
    fe_mul_p(&out[i].y, &points[i].y, &zinv3);
  }
}

// Build {P, 3P, ..., 15P} for width-5 wNAF (variable public point only).
static void pt_make_wnaf_table(p384_affine table[8], const fe384 *x,
                               const fe384 *y) {
  p384_point odd[8], two;
  fe_copy(&odd[0].x, x);
  fe_copy(&odd[0].y, y);
  fe_one(&odd[0].z);
  pt_double(&two, &odd[0]);
  for (int i = 1; i < 8; i++) pt_add(&odd[i], &odd[i - 1], &two);
  pt_normalize_batch(table, odd);
}

#define WNAF_DIGITS 417

static int scalar_wnaf(int8_t digits[WNAF_DIGITS],
                       const uint32_t scalar[13]) {
  uint32_t k[13];
  memcpy(k, scalar, sizeof(k));
  int pos = 0;
  for (;;) {
    uint32_t nonzero = 0;
    for (int i = 0; i < 13; i++) nonzero |= k[i];
    if (!nonzero) break;
    int digit = 0;
    if (k[0] & 1u) {
      uint32_t residue = k[0] & 31u;
      digit = residue < 16 ? (int)residue : (int)residue - 32;
      if (digit > 0) {
        k[0] -= (uint32_t)digit;
      } else {
        uint32_t add = (uint32_t)-digit;
        for (int i = 0; i < 13 && add; i++) {
          uint64_t cur = (uint64_t)k[i] + add;
          k[i] = (uint32_t)cur;
          add = (uint32_t)(cur >> 32);
        }
      }
    }
    digits[pos++] = (int8_t)digit;
    for (int i = 0; i < 12; i++) k[i] = (k[i] >> 1) | (k[i + 1] << 31);
    k[12] >>= 1;
  }
  return pos;
}

static void pt_add_signed(p384_point *acc, const p384_affine *point,
                          int digit) {
  if (digit < 0) {
    fe384 negative_y;
    fe_negmod(&negative_y, &point->y, &P384_P);
    pt_add_mixed(acc, acc, &point->x, &negative_y);
  } else {
    pt_add_mixed(acc, acc, &point->x, &point->y);
  }
}

static void pt_add_digit(p384_point *acc, const p384_affine table[8],
                         int digit) {
  if (digit)
    pt_add_signed(acc, &table[((digit < 0 ? -digit : digit) - 1) / 2], digit);
}

// Width-5 wNAF scalar mul with a ready-made table (scalar may exceed n).
static void pt_mul_table(p384_point *out, const p384_affine table[8],
                         const uint32_t scalar[13]) {
  int8_t digits[WNAF_DIGITS];
  int len = scalar_wnaf(digits, scalar);
  p384_point acc;
  pt_infinity(&acc);
  for (int i = len - 1; i >= 0; i--) {
    if (i != len - 1) pt_double(&acc, &acc);
    pt_add_digit(&acc, table, digits[i]);
  }
  *out = acc;
}

// Fixed-base mul: table in flash, no runtime precomputation/inversion.
static void pt_mul_g(p384_point *out, const uint32_t scalar[13]) {
  pt_mul_table(out, p384_g_odd, scalar);
}

// out = u1*G + u2*(qx,qy) in one interleaved wNAF ladder (Shamir's trick):
// ~385 doublings total instead of ~770 for two separate scalar muls.
static void pt_shamir_g(p384_point *out, const uint32_t u1[13],
                        const fe384 *qx, const fe384 *qy,
                        const uint32_t u2[13]) {
  p384_affine qtable[8];
  pt_make_wnaf_table(qtable, qx, qy);
  int8_t d1[WNAF_DIGITS], d2[WNAF_DIGITS];
  int len1 = scalar_wnaf(d1, u1);
  int len2 = scalar_wnaf(d2, u2);
  int top = len1 > len2 ? len1 : len2;
  p384_point acc;
  pt_infinity(&acc);
  for (int i = top - 1; i >= 0; i--) {
    if (i != top - 1) pt_double(&acc, &acc);
    if (i < len1) pt_add_digit(&acc, p384_g_odd, d1[i]);
    if (i < len2) pt_add_digit(&acc, qtable, d2[i]);
  }
  *out = acc;
}

// Blind a scalar: d + r * n, as a 13-limb integer.
static void blind_scalar(uint32_t out[13], const fe384 *d, uint32_t r) {
  uint32_t acc[13] = {0};
  uint64_t carry = 0;
  for (int i = 0; i < FE_LIMBS; i++) {
    uint64_t cur = (uint64_t)r * P384_N.v[i] + carry;
    acc[i] = (uint32_t)cur;
    carry = cur >> 32;
  }
  acc[FE_LIMBS] = (uint32_t)carry;
  carry = 0;
  for (int i = 0; i < FE_LIMBS; i++) {
    uint64_t cur = (uint64_t)acc[i] + d->v[i] + carry;
    out[i] = (uint32_t)cur;
    carry = cur >> 32;
  }
  out[FE_LIMBS] = (uint32_t)(acc[FE_LIMBS] + carry);
}

static int pt_to_affine(const p384_point *pt, fe384 *x, fe384 *y) {
  if (pt_is_infinity(pt)) return 1;
  fe384 zinv, zinv2, zinv3;
  fe_invmod(&zinv, &pt->z, &P384_P);
  fe_sqr_p(&zinv2, &zinv);
  fe_mul_p(&zinv3, &zinv2, &zinv);
  fe_mul_p(x, &pt->x, &zinv2);
  fe_mul_p(y, &pt->y, &zinv3);
  return 0;
}

// ---------------------------------------------------------------------
// Public API

static int parse_priv(const uint8_t priv[48], fe384 *d) {
  fe_from_be48(priv, d);
  if (fe_is_zero(d) || fe_cmp(d, &P384_N) >= 0) return 1;
  return 0;
}

int p384_derive_private_key(const uint8_t *seed, size_t seed_len,
                            const uint8_t *identity_hash, uint8_t priv[48]) {
  static const uint8_t label[] = "nistp384-slip0013";
  for (uint32_t attempt = 0; attempt < 256; attempt++) {
    uint8_t out0[64];
    HMAC_SHA512_CTX ctx;
    hmac_sha512_Init(&ctx, seed, (uint32_t)seed_len);
    hmac_sha512_Update(&ctx, label, sizeof(label) - 1);
    hmac_sha512_Update(&ctx, identity_hash, 32);
    uint8_t ctr[2] = {(uint8_t)attempt, 0};
    hmac_sha512_Update(&ctx, ctr, 2);
    hmac_sha512_Final(&ctx, out0);
    memcpy(priv, out0, 48);
    fe384 d;
    fe_from_be48(priv, &d);
    if (!fe_is_zero(&d) && fe_cmp(&d, &P384_N) < 0) {
      memzero(out0, sizeof(out0));
      return 0;
    }
    memzero(out0, sizeof(out0));
  }
  return 1;
}

int p384_public_key(const uint8_t priv[48], uint8_t pub[97]) {
  fe384 d;
  if (parse_priv(priv, &d)) return 1;
  uint32_t blinded[13];
  blind_scalar(blinded, &d, random32());
  p384_point pt;
  pt_mul_g(&pt, blinded);
  fe384 x, y;
  if (pt_to_affine(&pt, &x, &y)) return 1;
  pub[0] = 0x04;
  fe_to_be48(&x, pub + 1);
  fe_to_be48(&y, pub + 49);
  return 0;
}

// RFC 6979 nonce generation with HMAC-SHA512 (bit-for-bit compatible).
static void rfc6979_init(const uint8_t priv[48], const uint8_t digest[48],
                         uint8_t v[64], uint8_t k[64]) {
  // h1 = digest mod n (at most one subtraction: digest < 2^384 < 2n).
  fe384 h1;
  fe_from_be48(digest, &h1);
  while (fe_cmp(&h1, &P384_N) >= 0) fe_sub_inplace(&h1, &P384_N);
  uint8_t h1be[48];
  fe_to_be48(&h1, h1be);

  memset(v, 0x01, 64);
  memset(k, 0x00, 64);
  HMAC_SHA512_CTX ctx;
  hmac_sha512_Init(&ctx, k, 64);
  hmac_sha512_Update(&ctx, v, 64);
  uint8_t zero = 0x00;
  hmac_sha512_Update(&ctx, &zero, 1);
  hmac_sha512_Update(&ctx, priv, 48);
  hmac_sha512_Update(&ctx, h1be, 48);
  hmac_sha512_Final(&ctx, k);
  hmac_sha512_Init(&ctx, k, 64);
  hmac_sha512_Update(&ctx, v, 64);
  hmac_sha512_Final(&ctx, v);
  hmac_sha512_Init(&ctx, k, 64);
  hmac_sha512_Update(&ctx, v, 64);
  uint8_t one = 0x01;
  hmac_sha512_Update(&ctx, &one, 1);
  hmac_sha512_Update(&ctx, priv, 48);
  hmac_sha512_Update(&ctx, h1be, 48);
  hmac_sha512_Final(&ctx, k);
  hmac_sha512_Init(&ctx, k, 64);
  hmac_sha512_Update(&ctx, v, 64);
  hmac_sha512_Final(&ctx, v);
  memzero(h1be, sizeof(h1be));
}

static void rfc6979_next(uint8_t v[64], uint8_t k[64], uint8_t out[48]) {
  int filled = 0;
  while (filled < 48) {
    HMAC_SHA512_CTX ctx;
    hmac_sha512_Init(&ctx, k, 64);
    hmac_sha512_Update(&ctx, v, 64);
    hmac_sha512_Final(&ctx, v);
    int take = 48 - filled < 64 ? 48 - filled : 64;
    memcpy(out + filled, v, (size_t)take);
    filled += take;
  }
}

static void rfc6979_retry(uint8_t v[64], uint8_t k[64]) {
  HMAC_SHA512_CTX ctx;
  hmac_sha512_Init(&ctx, k, 64);
  hmac_sha512_Update(&ctx, v, 64);
  uint8_t zero = 0x00;
  hmac_sha512_Update(&ctx, &zero, 1);
  hmac_sha512_Final(&ctx, k);
  hmac_sha512_Init(&ctx, k, 64);
  hmac_sha512_Update(&ctx, v, 64);
  hmac_sha512_Final(&ctx, v);
}

int p384_sign_digest(const uint8_t priv[48], const uint8_t digest[48],
                     uint8_t sig[96]) {
  fe384 d;
  if (parse_priv(priv, &d)) return 1;
  fe384 z;
  fe_from_be48(digest, &z);

  uint8_t v[64], k[64];
  rfc6979_init(priv, digest, v, k);
  for (;;) {
    uint8_t kbytes[48];
    rfc6979_next(v, k, kbytes);
    fe384 kk;
    fe_from_be48(kbytes, &kk);
    if (!fe_is_zero(&kk) && fe_cmp(&kk, &P384_N) < 0) {
      uint32_t blinded[13];
      blind_scalar(blinded, &kk, random32());
      p384_point pt;
      pt_mul_g(&pt, blinded);
      fe384 x, y;
      if (!pt_to_affine(&pt, &x, &y) && !fe_is_zero(&x)) {
        fe384 r, s, t, invk;
        fe_copy(&r, &x);
        while (fe_cmp(&r, &P384_N) >= 0) fe_sub_inplace(&r, &P384_N);
        if (!fe_is_zero(&r)) {
          fe_invmod(&invk, &kk, &P384_N);
          fe_mul_n(&t, &r, &d);
          fe_addmod(&t, &t, &z, &P384_N);
          fe_mul_n(&s, &invk, &t);
          if (!fe_is_zero(&s)) {
            fe384 half_n;
            fe_copy(&half_n, &P384_N);
            for (int i = 0; i < FE_LIMBS - 1; i++)
              half_n.v[i] = (half_n.v[i] >> 1) | (half_n.v[i + 1] << 31);
            half_n.v[FE_LIMBS - 1] >>= 1;
            if (fe_cmp(&s, &half_n) > 0) fe_negmod(&s, &s, &P384_N);
            fe_to_be48(&r, sig);
            fe_to_be48(&s, sig + 48);
            memzero(v, sizeof(v));
            memzero(k, sizeof(k));
            return 0;
          }
        }
      }
    }
    rfc6979_retry(v, k);
  }
}

int p384_sign_message(const uint8_t priv[48], const uint8_t *msg,
                      size_t msg_len, uint8_t sig[96]) {
  uint8_t digest[48];
  sha384_Raw(msg, msg_len, digest);
  int ret = p384_sign_digest(priv, digest, sig);
  memzero(digest, sizeof(digest));
  return ret;
}

int p384_verify_digest(const uint8_t pub[97], const uint8_t sig[96],
                       const uint8_t digest[48]) {
  if (pub[0] != 0x04) return 1;
  fe384 x, y, r, s;
  fe_from_be48(pub + 1, &x);
  fe_from_be48(pub + 49, &y);
  fe_from_be48(sig, &r);
  fe_from_be48(sig + 48, &s);
  if (fe_cmp(&x, &P384_P) >= 0 || fe_cmp(&y, &P384_P) >= 0) return 1;
  if (fe_is_zero(&r) || fe_cmp(&r, &P384_N) >= 0) return 1;
  if (fe_is_zero(&s) || fe_cmp(&s, &P384_N) >= 0) return 1;
  // y^2 == x^3 - 3x + b
  fe384 lhs, rhs, x2, x3, three_x;
  fe_sqr_p(&lhs, &y);
  fe_sqr_p(&x2, &x);
  fe_mul_p(&x3, &x2, &x);
  fe_mul_small(&three_x, &x, 3, &P384_P);
  fe_submod(&rhs, &x3, &three_x, &P384_P);
  fe_addmod(&rhs, &rhs, &P384_B, &P384_P);
  if (fe_cmp(&lhs, &rhs) != 0) return 1;
  fe384 z;
  fe_from_be48(digest, &z);
  fe384 w, u1, u2;
  fe_invmod(&w, &s, &P384_N);
  fe_mul_n(&u1, &z, &w);
  fe_mul_n(&u2, &r, &w);
  uint32_t u1s[13], u2s[13];
  scalar_to_13(&u1, u1s);
  scalar_to_13(&u2, u2s);
  p384_point pt;
  pt_shamir_g(&pt, u1s, &x, &y, u2s);
  if (pt_is_infinity(&pt)) return 1;
  fe384 px, py;
  if (pt_to_affine(&pt, &px, &py)) return 1;
  while (fe_cmp(&px, &P384_N) >= 0) fe_sub_inplace(&px, &P384_N);
  return fe_cmp(&px, &r) == 0 ? 0 : 1;
}

int p384_ssh_sign(const uint8_t *seed, size_t seed_len,
                  const uint8_t *identity_hash, const uint8_t *msg,
                  size_t msg_len, uint8_t pub[97], uint8_t sig[96]) {
  uint8_t priv[48];
  if (p384_derive_private_key(seed, seed_len, identity_hash, priv)) return 1;
  if (p384_public_key(priv, pub)) {
    memzero(priv, sizeof(priv));
    return 1;
  }
  if (msg_len == 0) {
    memzero(sig, 96);
    memzero(priv, sizeof(priv));
    return 0;
  }
  uint8_t digest[48];
  sha384_Raw(msg, msg_len, digest);
  int ret = p384_sign_digest(priv, digest, sig);
  memzero(priv, sizeof(priv));
  memzero(digest, sizeof(digest));
  return ret;
}
