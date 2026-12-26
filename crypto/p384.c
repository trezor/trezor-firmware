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
// fixed generator comb and wNAF tables in flash, interleaved (Shamir)
// verification, and word-wise BE conversion. RFC 6979 (HMAC-SHA512),
// blinding and the public API are unchanged.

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

static uint32_t fe_is_zero_mask(const fe384 *x) {
  uint32_t acc = 0;
  for (int i = 0; i < FE_LIMBS; i++) acc |= x->v[i];
  return 0u - (uint32_t)(acc == 0);
}

static int fe_is_zero(const fe384 *x) {
  return (int)(fe_is_zero_mask(x) & 1u);
}

static uint32_t fe_equal_mask(const fe384 *a, const fe384 *b) {
  uint32_t diff = 0;
  for (int i = 0; i < FE_LIMBS; i++) diff |= a->v[i] ^ b->v[i];
  return 0u - (uint32_t)(diff == 0);
}

static uint32_t fe_lt_mask(const fe384 *a, const fe384 *b) {
  uint64_t borrow = 0;
  for (int i = 0; i < FE_LIMBS; i++) {
    uint64_t cur = (uint64_t)a->v[i] - b->v[i] - borrow;
    borrow = (cur >> 32) & 1u;
  }
  return (uint32_t)borrow;
}

static int fe_cmp(const fe384 *a, const fe384 *b) {
  uint32_t lt = fe_lt_mask(a, b);
  uint32_t eq = fe_equal_mask(a, b) & 1u;
  return 1 - 2 * (int)lt - (int)eq;
}

static void fe_cmov(fe384 *out, uint32_t mask, const fe384 *a,
                    const fe384 *b) {
  for (int i = 0; i < FE_LIMBS; i++) {
    out->v[i] = (a->v[i] & mask) | (b->v[i] & ~mask);
  }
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

static void fe_addmod(fe384 *out, const fe384 *a, const fe384 *b,
                      const fe384 *mod) {
  uint32_t sum[FE_LIMBS], diff[FE_LIMBS];
  uint64_t carry = 0;
  for (int i = 0; i < FE_LIMBS; i++) {
    uint64_t cur = (uint64_t)a->v[i] + b->v[i] + carry;
    sum[i] = (uint32_t)cur;
    carry = cur >> 32;
  }
  uint64_t borrow = 0;
  for (int i = 0; i < FE_LIMBS; i++) {
    uint64_t cur = (uint64_t)sum[i] - mod->v[i] - borrow;
    diff[i] = (uint32_t)cur;
    borrow = (cur >> 32) & 1u;
  }
  uint32_t mask = 0u - ((uint32_t)carry | (uint32_t)(borrow ^ 1u));
  for (int i = 0; i < FE_LIMBS; i++) {
    out->v[i] = (sum[i] & ~mask) | (diff[i] & mask);
  }
}

static void fe_submod(fe384 *out, const fe384 *a, const fe384 *b,
                      const fe384 *mod) {
  uint32_t diff[FE_LIMBS], sum[FE_LIMBS];
  uint64_t borrow = 0;
  for (int i = 0; i < FE_LIMBS; i++) {
    uint64_t cur = (uint64_t)a->v[i] - b->v[i] - borrow;
    diff[i] = (uint32_t)cur;
    borrow = (cur >> 32) & 1u;
  }
  uint64_t carry = 0;
  for (int i = 0; i < FE_LIMBS; i++) {
    uint64_t cur = (uint64_t)diff[i] + mod->v[i] + carry;
    sum[i] = (uint32_t)cur;
    carry = cur >> 32;
  }
  uint32_t mask = 0u - (uint32_t)borrow;
  for (int i = 0; i < FE_LIMBS; i++) {
    out->v[i] = (diff[i] & ~mask) | (sum[i] & mask);
  }
}

// out = -a mod mod. Branchless; safe when out aliases a.
static void fe_negmod(fe384 *out, const fe384 *a, const fe384 *mod) {
  uint32_t mask = ~fe_is_zero_mask(a);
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
  for (int j = off + srclen; j < dstlen; j++) {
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
  for (int j = off + srclen; j < dstlen; j++) {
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
    for (int k = i + 12; k < 19; k++) {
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
    for (int k = i + 6; k < 13; k++) {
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

// Comba squaring: off-diagonal products computed once and doubled (78 muls).
static void comba_sqr(uint32_t prod[FE_LIMBS * 2], const uint32_t a[FE_LIMBS]) {
  uint32_t c0 = 0, c1 = 0, c2 = 0;
  for (int k = 0; k < FE_LIMBS * 2; k++) {
    int first = k >= FE_LIMBS ? k - (FE_LIMBS - 1) : 0;
    for (int i = first; i <= k - i; i++) {
      int j = k - i;
      uint64_t product = (uint64_t)a[i] * a[j];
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
}

static void fe_sqr_p(fe384 *out, const fe384 *a) {
  uint32_t prod[FE_LIMBS * 2];
  comba_sqr(prod, a->v);
  fe_reduce_p(prod, out);
}

static void fe_sqr_n(fe384 *out, const fe384 *a) {
  uint32_t prod[FE_LIMBS * 2];
  comba_sqr(prod, a->v);
  fe_reduce_n(prod, out);
}

// out = a^e mod p / mod n, MSB-first, 384 fixed steps. e is a public
// constant (mod-2), so control flow is independent of the secret base.
static void fe_pow_p(fe384 *out, const fe384 *a, const uint32_t e[FE_LIMBS]) {
  fe384 r, t;
  fe_one(&r);
  for (int i = FE_LIMBS * 32 - 1; i >= 0; i--) {
    fe_sqr_p(&r, &r);
    fe_mul_p(&t, &r, a);
    uint32_t mask = 0u - ((e[i >> 5] >> (i & 31)) & 1u);
    for (int j = 0; j < FE_LIMBS; j++)
      r.v[j] = (r.v[j] & ~mask) | (t.v[j] & mask);
  }
  *out = r;
}

static void fe_pow_n(fe384 *out, const fe384 *a, const uint32_t e[FE_LIMBS]) {
  fe384 r, t;
  fe_one(&r);
  for (int i = FE_LIMBS * 32 - 1; i >= 0; i--) {
    fe_sqr_n(&r, &r);
    fe_mul_n(&t, &r, a);
    uint32_t mask = 0u - ((e[i >> 5] >> (i & 31)) & 1u);
    for (int j = 0; j < FE_LIMBS; j++)
      r.v[j] = (r.v[j] & ~mask) | (t.v[j] & mask);
  }
  *out = r;
}

// Constant-schedule inversion for the prime moduli p and n (Fermat).
// a == 0 maps to 0, matching the previous interface.
static void fe_invmod(fe384 *out, const fe384 *a, const fe384 *mod) {
  fe384 e;
  fe_copy(&e, mod);
  uint64_t br = 2;  // e = mod - 2 (public)
  for (int i = 0; i < FE_LIMBS && br; i++) {
    uint64_t cur = (uint64_t)e.v[i] - br;
    e.v[i] = (uint32_t)cur;
    br = (cur >> 32) & 1u;
  }
  if (mod == &P384_P) fe_pow_p(out, a, e.v);
  else                fe_pow_n(out, a, e.v);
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

static void pt_cmov(p384_point *out, uint32_t mask, const p384_point *a,
                    const p384_point *b) {
  fe_cmov(&out->x, mask, &a->x, &b->x);
  fe_cmov(&out->y, mask, &a->y, &b->y);
  fe_cmov(&out->z, mask, &a->z, &b->z);
}

static void pt_affine_cmov(p384_affine *out, uint32_t mask,
                           const p384_affine *a, const p384_affine *b) {
  fe_cmov(&out->x, mask, &a->x, &b->x);
  fe_cmov(&out->y, mask, &a->y, &b->y);
}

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

// Four comb teeth cover all 416 scalar bits, including scalar blinding.
// Entry i contains the sum of 2^(104*j)G for each set bit j of i.
// The table occupies 1536 bytes of flash. Entry zero is infinity.
static const p384_affine p384_g_comb[16] = {
    {{{0}}, {{0}}},
    {// 1: G
     {{0x72760ab7u, 0x3a545e38u, 0xbf55296cu, 0x5502f25du, 0x82542a38u, 0x59f741e0u, 0x8ba79b98u, 0x6e1d3b62u, 0xf320ad74u, 0x8eb1c71eu, 0xbe8b0537u, 0xaa87ca22u}},
     {{0x90ea0e5fu, 0x7a431d7cu, 0x1d7e819du, 0x0a60b1ceu, 0xb5f0b8c0u, 0xe9da3113u, 0x289a147cu, 0xf8f41dbdu, 0x9292dc29u, 0x5d9e98bfu, 0x96262c6fu, 0x3617de4au}}},
    {// 2: 2^104G
     {{0xde151060u, 0x22fed8ddu, 0x0add81d5u, 0xb68661b3u, 0xa86ca648u, 0xc867147eu, 0x6d9fa8d0u, 0x8ea6e63cu, 0x71fdb423u, 0x3caec845u, 0x2971b4d6u, 0x1b860787u}},
     {{0xde1aa18fu, 0x2c6e8711u, 0x5b5d3e24u, 0x630c727au, 0xa4e95e69u, 0x1dbef0a1u, 0x38b8d116u, 0x3750825eu, 0x3f6059b7u, 0xcbefa593u, 0x0f597307u, 0xbd60a040u}}},
    {// 3: G + 2^104G
     {{0x32db941au, 0xac1191e9u, 0x249fccd3u, 0x13c06148u, 0xb4c438b5u, 0x4d2bea4au, 0x1b2e56d5u, 0x0c20be45u, 0x59bb6087u, 0xbe7e9c49u, 0x636d5cc5u, 0x34129335u}},
     {{0x8a6a166cu, 0x1a0a8151u, 0x7d519608u, 0x8dc42945u, 0x3fb119f1u, 0x45a7c0a3u, 0x4374213bu, 0x062d89d2u, 0x532b7886u, 0x9143b43au, 0x2c099f18u, 0xbf5c739cu}}},
    {// 4: 2^208G
     {{0xb6ca9da5u, 0x173d9554u, 0x3b066f62u, 0xa2be12abu, 0x26a92fefu, 0x2746e101u, 0xeb642cb1u, 0xf85098a6u, 0xec50ac0du, 0x07951ffeu, 0x40e8d694u, 0x821c76bbu}},
     {{0x11836d15u, 0x9529388eu, 0x756b176cu, 0x316e074cu, 0x0984ca6du, 0x2ba847f8u, 0xe78c0cf1u, 0xb1e2d2ceu, 0x3a4e10dbu, 0x51d03996u, 0x9e40a86cu, 0x4dbf6d73u}}},
    {// 5: G + 2^208G
     {{0xf14e41bcu, 0xc4d2e871u, 0xf9f56d04u, 0x12c2414au, 0x5b9e4c9du, 0x4c0a21c3u, 0x53dc1ef4u, 0x4d348babu, 0x74674d83u, 0x1419ca5cu, 0xd24a554eu, 0x5bdb9e3fu}},
     {{0xb23d4becu, 0x106cd7d4u, 0xbb0acd81u, 0x654acad5u, 0x942c5ef9u, 0xe11fa71eu, 0xbeaf90a0u, 0x18b84faau, 0xd5c30aa5u, 0xfeec2dbdu, 0x8ec81379u, 0xaa78c950u}}},
    {// 6: 2^104G + 2^208G
     {{0x24193dd2u, 0xe1fb0580u, 0xaa5fd547u, 0xbc958dd8u, 0xe272a874u, 0xcaaf7db7u, 0xd0405e73u, 0xc3eef3c8u, 0x50fe650au, 0x72920144u, 0x605c1e30u, 0x91a9c95cu}},
     {{0x16c9fcc0u, 0xbc107578u, 0x3ea541eau, 0xca14d0e1u, 0x9d47c508u, 0x5e9e45efu, 0xae52ee52u, 0x29c30311u, 0xe1666d7cu, 0xac1b8384u, 0x3983e28au, 0xee462268u}}},
    {// 7: G + 2^104G + 2^208G
     {{0x574ef141u, 0xeee5d15bu, 0x1fbc45adu, 0x3900378fu, 0xc2987713u, 0x74a910c6u, 0xb03b5f5cu, 0x5bd4aa53u, 0xc9fd8a2cu, 0xd6001d87u, 0x30904acdu, 0x57cfcfa2u}},
     {{0xc19b4ac4u, 0x27908a40u, 0x1172ab9bu, 0x6666af04u, 0x1309afdbu, 0xaac374a5u, 0xbd8624f5u, 0x04bd1d18u, 0x443e9da8u, 0xe15fd280u, 0xe7de48a4u, 0x3f42ce5du}}},
    {// 8: 2^312G
     {{0xd9a0d716u, 0x09da59b0u, 0x3ba58128u, 0xe90f2266u, 0xf30671a0u, 0xe867df85u, 0xaba22d8cu, 0x4bf10cfbu, 0x18406ee8u, 0x017faf54u, 0xb97c0053u, 0x4cbf6414u}},
     {{0xb0228bd2u, 0x516090d9u, 0x80745095u, 0x2599843fu, 0x28a501beu, 0x2fe05207u, 0xfea4fa16u, 0xbffe106au, 0xe03baebbu, 0xf83a3767u, 0x8ec66837u, 0x71b00e3du}}},
    {// 9: G + 2^312G
     {{0x2105db8du, 0xee5d0a56u, 0x132c9ea6u, 0x0c0dcdc8u, 0xb19c8de5u, 0x1c2349fcu, 0xc9d7de50u, 0xcd95ef72u, 0x762de8f6u, 0xaf7d3f71u, 0x63ac1e6au, 0x8692ecd9u}},
     {{0x0dca2a58u, 0x2cd8bc38u, 0x15ca5c62u, 0x7d2ce017u, 0xbba46e33u, 0xdea0fb73u, 0xed9e2bdcu, 0x2edcfe09u, 0x674d5a90u, 0x9a473080u, 0x2e482d5bu, 0xb6190d0du}}},
    {// 10: 2^104G + 2^312G
     {{0x52b92458u, 0xe36abf3bu, 0xcb0a244du, 0xee90ec55u, 0x7ee3c798u, 0x7e7284e7u, 0x8868b7ebu, 0xf2973a86u, 0xdcee43fbu, 0x7a631eaau, 0x675e7f83u, 0x8dda727bu}},
     {{0xb040648bu, 0x2c62f987u, 0x63cf539fu, 0x19d37af4u, 0x0ec594a1u, 0xe64e9456u, 0x5a1c4739u, 0xfce9b863u, 0x358fec97u, 0x8593d41cu, 0x510db046u, 0xd9d12b62u}}},
    {// 11: G + 2^104G + 2^312G
     {{0x636d7521u, 0xb61ae4dcu, 0xd33f60ddu, 0xf3a5e2cbu, 0x30b61be4u, 0x16f5f4b4u, 0x22c268b8u, 0x879845d5u, 0x18932155u, 0x2f5c7b61u, 0x56efba1eu, 0xdb531d37u}},
     {{0x24cc4b5fu, 0x826f64f6u, 0x668c3461u, 0x80fd1a0eu, 0x77e9f297u, 0xb0406ec9u, 0x07cbdb3eu, 0x36145dbeu, 0x03654db4u, 0x4bccbf44u, 0x1a70350au, 0x6830309au}}},
    {// 12: 2^208G + 2^312G
     {{0x6ec65751u, 0x8074e4bbu, 0xd3d91be6u, 0xefb6e3b3u, 0xaaaf306au, 0x5818c7dcu, 0xdc95fe56u, 0xf8c42e34u, 0x0efd5759u, 0xabb34dd2u, 0xe0e72ee4u, 0xc43ebb8au}},
     {{0x9b2b6f97u, 0xe176933du, 0x551bfb65u, 0x752f7860u, 0xbf41a4f8u, 0x3d347313u, 0x08042e7du, 0xb58ff4bdu, 0xd53d3264u, 0xd34cb963u, 0xe13edce0u, 0xc2e016ddu}}},
    {// 13: G + 2^208G + 2^312G
     {{0xdc144fc3u, 0x10ba9dbau, 0xc2812f0du, 0xc89c4bf6u, 0x2516a1e3u, 0xf709d561u, 0x757cb77du, 0x74c474b4u, 0x473cfabcu, 0x3cb5f6b3u, 0x4763b542u, 0x9b54cfc4u}},
     {{0x0000d8b8u, 0x7a2c582du, 0x507c1ab5u, 0x5c9dbc07u, 0x4f2bc245u, 0x0282eb03u, 0x21bdb80fu, 0xbabf7ec7u, 0x246b2c91u, 0xdcd4d1c2u, 0x6cd085f7u, 0x7e6c9bd3u}}},
    {// 14: 2^104G + 2^208G + 2^312G
     {{0x7d5c6347u, 0xb2ccc314u, 0xfa0340d3u, 0x0bf617c6u, 0x928f6899u, 0xaf7eec58u, 0x22f870ceu, 0x57779300u, 0xbf868395u, 0x58305876u, 0xcb725ea6u, 0x4287cc15u}},
     {{0x8527f5f5u, 0x13ad4955u, 0xa4f3d40eu, 0xcae6bd94u, 0x87f54be7u, 0x9bc17a42u, 0xf7a4a22cu, 0xd8b6fc09u, 0x4c291154u, 0xe173e81eu, 0x946ed13au, 0xd8383c39u}}},
    {// 15: G + 2^104G + 2^208G + 2^312G
     {{0x354293bfu, 0x088d7823u, 0xaabb92b2u, 0x6ff240fau, 0x21ebabb6u, 0x10d38e88u, 0xe683848du, 0x637a9398u, 0x7b2b4606u, 0x7148fa86u, 0xfd856595u, 0x2401d410u}},
     {{0xadff66a6u, 0xaaca9b11u, 0x5c17b46cu, 0x1252f2a9u, 0x91117267u, 0xedc1fbb5u, 0xe17fc8beu, 0xf687c6fau, 0xb91603b6u, 0xa12fe52du, 0x73e66e55u, 0x32910b95u}}},
};

static void pt_infinity(p384_point *pt) {
  fe_zero(&pt->x);
  fe_zero(&pt->y);
  fe_zero(&pt->z);
}

static int pt_is_infinity(const p384_point *pt) { return fe_is_zero(&pt->z); }

static void pt_double(p384_point *out, const p384_point *pt) {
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
  fe384 zero;
  fe_zero(&zero);
  // z3 = 2*y*z. Canonicalize infinity and y == 0 without branching.
  uint32_t inf = fe_is_zero_mask(&z3);
  fe_cmov(&out->x, inf, &zero, &x3);
  fe_cmov(&out->y, inf, &zero, &y3);
  fe_cmov(&out->z, inf, &zero, &z3);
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
// Compute every case and select with masks, including infinity and doubling.
static void pt_add_mixed(p384_point *out, const p384_point *p1,
                         const fe384 *x2, const fe384 *y2) {
  fe384 z1z1, u2, s2, h, i2, j, r, v, x3, y3, z3, t;
  fe_sqr_p(&z1z1, &p1->z);
  fe_mul_p(&u2, x2, &z1z1);
  fe_mul_p(&t, y2, &p1->z);
  fe_mul_p(&s2, &t, &z1z1);
  fe_submod(&h, &u2, &p1->x, &P384_P);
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

  p384_point result, doubled, zero;
  fe_copy(&result.x, &x3);
  fe_copy(&result.y, &y3);
  fe_copy(&result.z, &z3);
  pt_double(&doubled, p1);
  pt_infinity(&zero);

  uint32_t p1_inf = fe_is_zero_mask(&p1->z);
  uint32_t h_zero = fe_is_zero_mask(&h);
  uint32_t same = fe_equal_mask(&s2, &p1->y);
  uint32_t not_inf = ~p1_inf;
  uint32_t use_double = h_zero & same & not_inf;
  uint32_t use_inf = h_zero & ~same & not_inf;
  pt_cmov(&result, use_double, &doubled, &result);
  pt_cmov(&result, use_inf, &zero, &result);
  fe384 one;
  fe_one(&one);
  fe_cmov(&out->x, p1_inf, x2, &result.x);
  fe_cmov(&out->y, p1_inf, y2, &result.y);
  fe_cmov(&out->z, p1_inf, &one, &result.z);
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

#define P384_COMB_TEETH 4
#define P384_COMB_TEETH_BITS 104
#define P384_COMB_STEPS 104

// Fixed-base multiplication with a constant schedule and table scan.
static void pt_mul_g(p384_point *out, const uint32_t scalar[13]) {
  p384_point acc;
  pt_infinity(&acc);
  for (int i = P384_COMB_STEPS - 1; i >= 0; i--) {
    unsigned index = 0;
    for (int j = 0; j < P384_COMB_TEETH; j++) {
      int bit = i + P384_COMB_TEETH_BITS * j;
      index |= ((scalar[bit >> 5] >> (bit & 31)) & 1u) << j;
    }

    p384_affine selected = p384_g_comb[0];
    for (unsigned j = 1; j < 16; j++) {
      uint32_t mask = 0u - (uint32_t)(index == j);
      pt_affine_cmov(&selected, mask, &p384_g_comb[j], &selected);
    }

    pt_double(&acc, &acc);
    p384_point sum;
    pt_add_mixed(&sum, &acc, &selected.x, &selected.y);
    uint32_t nonzero = 0u - (uint32_t)(index != 0);
    pt_cmov(&acc, nonzero, &sum, &acc);
  }
  *out = acc;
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

// Blind a scalar: d + r * n, as a 13-limb integer. The fixed comb covers
// all 416 bits. The 13-limb width caps r at 32 bits.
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
  uint32_t inf = fe_is_zero_mask(&pt->z);
  fe384 zinv, zinv2, zinv3;
  fe_invmod(&zinv, &pt->z, &P384_P);
  fe_sqr_p(&zinv2, &zinv);
  fe_mul_p(&zinv3, &zinv2, &zinv);
  fe_mul_p(x, &pt->x, &zinv2);
  fe_mul_p(y, &pt->y, &zinv3);
  fe384 zero;
  fe_zero(&zero);
  fe_cmov(x, inf, &zero, x);
  fe_cmov(y, inf, &zero, y);
  return (int)(inf & 1u);
}

// ---------------------------------------------------------------------
// Public API

static int parse_priv(const uint8_t priv[48], fe384 *d) {
  fe_from_be48(priv, d);
  uint32_t zero = fe_is_zero_mask(d);
  uint32_t ge_n = 1u - fe_lt_mask(d, &P384_N);
  return (int)((zero | ge_n) & 1u);
}

int p384_derive_private_key(const uint8_t *seed, size_t seed_len,
                            const uint8_t *identity_hash, uint8_t priv[48]) {
  if (!seed || seed_len > UINT32_MAX || !identity_hash || !priv) return 1;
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
    uint32_t nonzero = ~fe_is_zero_mask(&d);
    uint32_t less = fe_lt_mask(&d, &P384_N);
    int ok = (int)((nonzero & less) & 1u);
    memzero(&d, sizeof(d));
    memzero(out0, sizeof(out0));
    if (ok) return 0;
  }
  return 1;
}

int p384_public_key(const uint8_t priv[48], uint8_t pub[97]) {
  fe384 d;
  if (parse_priv(priv, &d)) {
    memzero(&d, sizeof(d));
    return 1;
  }
  uint32_t blinded[13];
  blind_scalar(blinded, &d, random32());
  p384_point pt;
  pt_mul_g(&pt, blinded);
  memzero(blinded, sizeof(blinded));
  memzero(&d, sizeof(d));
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
  fe_cond_sub(&h1, h1.v, &P384_N);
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
  if (parse_priv(priv, &d)) {
    memzero(&d, sizeof(d));
    return 1;
  }
  fe384 z;
  fe_from_be48(digest, &z);
  fe_cond_sub(&z, z.v, &P384_N);

  uint8_t v[64], k[64];
  rfc6979_init(priv, digest, v, k);
  for (;;) {
    uint8_t kbytes[48];
    rfc6979_next(v, k, kbytes);
    fe384 kk;
    fe_from_be48(kbytes, &kk);
    uint32_t kk_nonzero = ~fe_is_zero_mask(&kk);
    uint32_t kk_less = fe_lt_mask(&kk, &P384_N);
    if ((kk_nonzero & kk_less & 1u) != 0) {
      uint32_t blinded[13];
      blind_scalar(blinded, &kk, random32());
      p384_point pt;
      pt_mul_g(&pt, blinded);
      memzero(blinded, sizeof(blinded));
      fe384 x, y;
      int affine_error = pt_to_affine(&pt, &x, &y);
      uint32_t x_nonzero = ~fe_is_zero_mask(&x);
      uint32_t point_ok = (1u - (uint32_t)affine_error) & (x_nonzero & 1u);
      if (point_ok) {
        fe384 r, s, t, invk;
        fe_copy(&r, &x);
        fe_cond_sub(&r, r.v, &P384_N);
        if ((~fe_is_zero_mask(&r) & 1u) != 0) {
          fe_invmod(&invk, &kk, &P384_N);
          fe_mul_n(&t, &r, &d);
          fe_addmod(&t, &t, &z, &P384_N);
          fe_mul_n(&s, &invk, &t);
          if ((~fe_is_zero_mask(&s) & 1u) != 0) {
            fe384 half_n;
            fe_copy(&half_n, &P384_N);
            for (int i = 0; i < FE_LIMBS - 1; i++)
              half_n.v[i] = (half_n.v[i] >> 1) | (half_n.v[i + 1] << 31);
            half_n.v[FE_LIMBS - 1] >>= 1;
            fe384 neg_s;
            fe_negmod(&neg_s, &s, &P384_N);
            uint32_t high = 0u - fe_lt_mask(&half_n, &s);
            fe_cmov(&s, high, &neg_s, &s);
            fe_to_be48(&r, sig);
            fe_to_be48(&s, sig + 48);
            memzero(v, sizeof(v));
            memzero(k, sizeof(k));
            memzero(kbytes, sizeof(kbytes));
            memzero(&d, sizeof(d));
            memzero(&z, sizeof(z));
            memzero(&kk, sizeof(kk));
            memzero(&r, sizeof(r));
            memzero(&s, sizeof(s));
            memzero(&t, sizeof(t));
            memzero(&invk, sizeof(invk));
            memzero(&neg_s, sizeof(neg_s));
            memzero(&half_n, sizeof(half_n));
            return 0;
          }
        }
      }
    }
    memzero(kbytes, sizeof(kbytes));
    memzero(&kk, sizeof(kk));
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
  fe_cond_sub(&px, px.v, &P384_N);
  return fe_cmp(&px, &r) == 0 ? 0 : 1;
}

int p384_ssh_sign(const uint8_t *seed, size_t seed_len,
                  const uint8_t *identity_hash, const uint8_t *msg,
                  size_t msg_len, uint8_t pub[97], uint8_t sig[96],
                  size_t *siglen) {
  if (siglen) *siglen = 0;
  uint8_t priv[48];
  if (p384_derive_private_key(seed, seed_len, identity_hash, priv)) return 1;
  if (p384_public_key(priv, pub)) {
    memzero(priv, sizeof(priv));
    return 1;
  }
  if (msg_len == 0) {
    // Public-key export only.
    memzero(sig, 96);
    memzero(priv, sizeof(priv));
    return 0;
  }
  uint8_t digest[48];
  sha384_Raw(msg, msg_len, digest);
  int ret = p384_sign_digest(priv, digest, sig);
  if (!ret && siglen) *siglen = 96;
  memzero(priv, sizeof(priv));
  memzero(digest, sizeof(digest));
  return ret;
}
