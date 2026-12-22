/**
 * Copyright (c) 2026 SatoshiLabs
 *
 * Permission is hereby granted, free of charge, to any person obtaining
 * a copy of this software and associated documentation files (the
 * "Software"), to deal in the Software without restriction, including
 * without limitation the rights to use, copy, modify, merge, publish,
 * distribute, sublicense, or sell copies of the Software, and to permit
 * persons to whom the Software is furnished to do so, subject to the
 * following conditions:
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

#include "p384.h"

#include <string.h>

#include "hmac.h"
#include "memzero.h"
#include "rand.h"
#include "sha2.h"

// 12 little-endian 32-bit limbs hold 384 bits, enough for 384-bit
// field elements and scalars.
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

// P-384 curve coefficient b
static const fe384 P384_B = {{
    0xd3ec2aefu, 0x2a85c8edu, 0x8a2ed19du, 0xc656398du,
    0x5013875au, 0x0314088fu, 0xfe814112u, 0x181d9c6eu,
    0xe3f82d19u, 0x988e056bu, 0xe23ee7e4u, 0xb3312fa7u
}};

// ---------------------------------------------------------------------
// Field/scalar arithmetic (generic modulus)

static int fe_is_zero(const fe384 *x) {
  uint32_t acc = 0;
  for (int i = 0; i < FE_LIMBS; i++) {
    acc |= x->v[i];
  }
  return acc == 0;
}

static int fe_cmp(const fe384 *a, const fe384 *b) {
  for (int i = FE_LIMBS - 1; i >= 0; i--) {
    if (a->v[i] != b->v[i]) {
      return a->v[i] < b->v[i] ? -1 : 1;
    }
  }
  return 0;
}

static void fe_copy(fe384 *out, const fe384 *x) { *out = *x; }

static void fe_zero(fe384 *x) { memset(x, 0, sizeof(*x)); }

static void fe_one(fe384 *x) {
  memset(x, 0, sizeof(*x));
  x->v[0] = 1;
}

static void fe_from_be48(const uint8_t in[48], fe384 *out) {
  memset(out, 0, sizeof(*out));
  for (int i = 0; i < 48; i++) {
    int limb = (47 - i) / 4;
    int shift = ((47 - i) % 4) * 8;
    out->v[limb] |= (uint32_t)in[i] << shift;
  }
}

static void fe_to_be48(const fe384 *x, uint8_t out[48]) {
  for (int i = 0; i < 48; i++) {
    int limb = (47 - i) / 4;
    int shift = ((47 - i) % 4) * 8;
    out[i] = (uint8_t)(x->v[limb] >> shift);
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
  // out < 2*mod, so one conditional subtraction suffices.
  if (carry || fe_cmp(out, mod) >= 0) {
    fe_sub_inplace(out, mod);
  }
}

static void fe_submod(fe384 *out, const fe384 *a, const fe384 *b,
                      const fe384 *mod) {
  // Subtract first, then add the modulus only when a borrow was produced.
  // This avoids the preliminary comparison and full-width copies.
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

static void fe_negmod(fe384 *out, const fe384 *a, const fe384 *mod) {
  // Copy first: out may alias a (the low-s path passes &s for both).
  fe384 tmp;
  fe_copy(&tmp, a);
  fe_zero(out);
  if (!fe_is_zero(&tmp)) {
    fe_copy(out, mod);
    fe_sub_inplace(out, &tmp);
  }
}

static int fe_clz32(uint32_t x) {
  int n = 0;
  for (int i = 31; i >= 0; i--) {
    if (x & (1u << i)) {
      break;
    }
    n++;
  }
  return n;
}

static void shift_left(uint32_t *a, int len, int shift) {
  if (shift == 0) {
    return;
  }
  int word_shift = shift / 32;
  int bit_shift = shift % 32;
  for (int i = len - 1; i >= 0; i--) {
    uint32_t val = 0;
    if (i - word_shift >= 0) {
      val = a[i - word_shift] << bit_shift;
      if (bit_shift && i - word_shift - 1 >= 0) {
        val |= a[i - word_shift - 1] >> (32 - bit_shift);
      }
    }
    a[i] = val;
  }
}

static void shift_right(uint32_t *a, int len, int shift) {
  if (shift == 0) {
    return;
  }
  int word_shift = shift / 32;
  int bit_shift = shift % 32;
  for (int i = 0; i < len; i++) {
    uint32_t val = 0;
    if (i + word_shift < len) {
      val = a[i + word_shift] >> bit_shift;
      if (bit_shift && i + word_shift + 1 < len) {
        val |= a[i + word_shift + 1] << (32 - bit_shift);
      }
    }
    a[i] = val;
  }
}

// Knuth Algorithm D division. Returns the remainder of u (24 limbs)
// divided by mod (FE_LIMBS limbs).
static void fe_divmod_remainder(const uint32_t *u_in, const fe384 *mod,
                                fe384 *rem) {
  uint32_t u[FE_LIMBS * 2 + 1] = {0};
  uint32_t v[FE_LIMBS] = {0};
  for (int i = 0; i < FE_LIMBS * 2; i++) {
    u[i] = u_in[i];
  }
  for (int i = 0; i < FE_LIMBS; i++) {
    v[i] = mod->v[i];
  }
  int shift = fe_clz32(v[FE_LIMBS - 1]);
  shift_left(u, FE_LIMBS * 2 + 1, shift);
  shift_left(v, FE_LIMBS, shift);

  for (int j = FE_LIMBS; j >= 0; j--) {
    uint64_t qhat;
    uint64_t rhat;
    if (u[j + FE_LIMBS] == v[FE_LIMBS - 1]) {
      qhat = 0xFFFFFFFFull;
      rhat = (uint64_t)u[j + FE_LIMBS - 1] + v[FE_LIMBS - 1];
    } else {
      qhat = ((uint64_t)u[j + FE_LIMBS] << 32) | u[j + FE_LIMBS - 1];
      qhat /= v[FE_LIMBS - 1];
      rhat = ((uint64_t)u[j + FE_LIMBS] << 32) | u[j + FE_LIMBS - 1];
      rhat %= v[FE_LIMBS - 1];
    }
    // A 33-bit remainder already makes the estimate acceptable.
    while (rhat < 0x100000000ull &&
           qhat * v[FE_LIMBS - 2] > ((rhat << 32) | u[j + FE_LIMBS - 2])) {
      qhat--;
      rhat += v[FE_LIMBS - 1];
      if (rhat >= 0x100000000ull) {
        break;
      }
    }
    // u[j..j+FE_LIMBS] -= qhat * v
    uint64_t carry = 0;
    int64_t borrow = 0;
    for (int i = 0; i < FE_LIMBS; i++) {
      uint64_t p = qhat * v[i] + carry;
      carry = p >> 32;
      int64_t cur = (int64_t)u[j + i] - (int64_t)(uint32_t)p - borrow;
      u[j + i] = (uint32_t)cur;
      borrow = cur < 0 ? 1 : 0;
    }
    int64_t cur = (int64_t)u[j + FE_LIMBS] - (int64_t)(uint32_t)carry - borrow;
    u[j + FE_LIMBS] = (uint32_t)cur;
    if (cur < 0) {
      // qhat was one too large: add v back.
      qhat--;
      uint64_t c = 0;
      for (int i = 0; i < FE_LIMBS; i++) {
        uint64_t sum = (uint64_t)u[j + i] + v[i] + c;
        u[j + i] = (uint32_t)sum;
        c = sum >> 32;
      }
      u[j + FE_LIMBS] = (uint32_t)((uint64_t)u[j + FE_LIMBS] + c);
    }
  }
  for (int i = 0; i < FE_LIMBS; i++) {
    rem->v[i] = u[i];
  }
  shift_right(rem->v, FE_LIMBS, shift);
}

// Let B = 2^32. In the field, B^12 = 1 - B + B^3 + B^4.
// Fold high coefficients in descending order before propagating carries.
// Each high slot receives at most four contributions from original high
// slots (the maximum offset is 4), so its magnitude is below 5B.
// Low slots stay below 21B in magnitude. GCC/Clang use arithmetic
// right shift for negative signed values on ARM.
static void reduce_p(fe384 *out, const uint32_t prod[24]) {
  int64_t t[24];
  for (int i = 0; i < 24; ++i) t[i] = prod[i];
  for (int i = 11; i >= 0; --i) {
    int64_t h = t[i + 12];
    t[i] += h;
    t[i + 1] -= h;
    t[i + 3] += h;
    t[i + 4] += h;
  }
  int64_t carry = 0;
  for (int i = 0; i < 12; ++i) {
    carry += t[i];
    out->v[i] = (uint32_t)carry;
    carry >>= 32;
  }
  // The first correction adds carry*(B^12-p), leaving carry in
  // {-1,0,1}. An overflow leaves a small low part and a borrow
  // leaves one near B^12, so the second correction always fits.
  for (int pass = 0; pass < 2; ++pass) {
    int64_t h = carry;
    carry = 0;
    for (int i = 0; i < 12; ++i) {
      carry += out->v[i];
      if (i == 0 || i == 3 || i == 4) carry += h;
      if (i == 1) carry -= h;
      out->v[i] = (uint32_t)carry;
      carry >>= 32;
    }
  }
  if (fe_cmp(out, &P384_P) >= 0) fe_sub_inplace(out, &P384_P);
}

static void fe_mulmod(fe384 *out, const fe384 *a, const fe384 *b,
                      const fe384 *mod) {
  uint32_t prod[FE_LIMBS * 2] = {0};
  for (int i = 0; i < FE_LIMBS; i++) {
    uint64_t carry = 0;
    for (int j = 0; j < FE_LIMBS; j++) {
      uint64_t cur = (uint64_t)a->v[i] * b->v[j] + prod[i + j] + carry;
      prod[i + j] = (uint32_t)cur;
      carry = cur >> 32;
    }
    prod[i + FE_LIMBS] = (uint32_t)carry;
  }
  if (mod == &P384_P) reduce_p(out, prod);
  else fe_divmod_remainder(prod, mod, out);
}

// Sum each off-diagonal term once. Each inner step fits in 64 bits:
// (B-1)^2 + 2*(B-1) = B^2-1. Double the sum and add the diagonal.
static void fe_sqr(fe384 *out, const fe384 *a) {
  uint32_t prod[24] = {0};
  for (int i = 0; i < 11; ++i) {
    uint64_t carry = 0;
    for (int j = i + 1; j < 12; ++j) {
      uint64_t v = (uint64_t)a->v[i] * a->v[j] + prod[i+j] + carry;
      prod[i+j] = (uint32_t)v;
      carry = v >> 32;
    }
    prod[i+12] = (uint32_t)carry;
  }
  uint64_t carry = 0;
  for (int i = 0; i < 12; ++i) {
    uint64_t d = (uint64_t)a->v[i] * a->v[i];
    carry += 2ull * prod[2*i] + (uint32_t)d;
    prod[2*i] = (uint32_t)carry;
    carry = (carry >> 32) + 2ull * prod[2*i+1] + (d >> 32);
    prod[2*i+1] = (uint32_t)carry;
    carry >>= 32;
  }
  reduce_p(out, prod);
}

static int fe_is_one(const fe384 *x) {
  if (x->v[0] != 1) {
    return 0;
  }
  for (int i = 1; i < FE_LIMBS; i++) {
    if (x->v[i] != 0) {
      return 0;
    }
  }
  return 1;
}

static void fe_shr1(fe384 *x) {
  for (int i = 0; i < FE_LIMBS - 1; i++) {
    x->v[i] = (x->v[i] >> 1) | (x->v[i + 1] << 31);
  }
  x->v[FE_LIMBS - 1] >>= 1;
}

// x = (x + mod) / 2. Requires x odd and mod odd, so x + mod is even
// and the result stays below mod. x + mod can reach 2^384, one bit
// wider than FE_LIMBS: a carry out of the top limb contributes
// 2^383 after the halving.
static void fe_add_and_half(fe384 *x, const fe384 *mod) {
  uint64_t carry = 0;
  for (int i = 0; i < FE_LIMBS; i++) {
    uint64_t sum = (uint64_t)x->v[i] + mod->v[i] + carry;
    x->v[i] = (uint32_t)sum;
    carry = sum >> 32;
  }
  fe_shr1(x);
  if (carry) {
    x->v[FE_LIMBS - 1] |= 0x80000000u;
  }
}

// Binary extended GCD (mod odd). Replaces Fermat inversion: only
// shifts, adds and subtracts, no multiplications.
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
      if (x1.v[0] & 1u) {
        fe_add_and_half(&x1, mod);
      } else {
        fe_shr1(&x1);
      }
    }
    while (!(v.v[0] & 1u)) {
      fe_shr1(&v);
      if (x2.v[0] & 1u) {
        fe_add_and_half(&x2, mod);
      } else {
        fe_shr1(&x2);
      }
    }
    if (fe_is_one(&u)) {
      // u became 1 by halving (a power of two); do not subtract.
      break;
    }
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
      if (k & (1u << i)) {
        fe_addmod(out, out, &tmp, mod);
      }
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
  fe_sqr(&delta, &pt->z);
  fe_sqr(&gamma, &pt->y);
  fe_mulmod(&beta, &pt->x, &gamma, &P384_P);
  // alpha = 3*(X - delta)*(X + delta)   (a = -3)
  fe384 xm, xp, t;
  fe_submod(&xm, &pt->x, &delta, &P384_P);
  fe_addmod(&xp, &pt->x, &delta, &P384_P);
  fe_mulmod(&t, &xm, &xp, &P384_P);
  fe_mul_small(&alpha, &t, 3, &P384_P);
  fe_sqr(&x3, &alpha);
  fe_mul_small(&beta, &beta, 4, &P384_P);
  fe_addmod(&t, &beta, &beta, &P384_P);
  fe_submod(&x3, &x3, &t, &P384_P);
  // z3 = (Y + Z)^2 - gamma - delta
  fe_addmod(&t, &pt->y, &pt->z, &P384_P);
  fe_sqr(&z3, &t);
  fe_submod(&z3, &z3, &gamma, &P384_P);
  fe_submod(&z3, &z3, &delta, &P384_P);
  // y3 = alpha*(4*beta - x3) - 8*gamma^2
  fe_submod(&t, &beta, &x3, &P384_P);
  fe_mulmod(&y3, &alpha, &t, &P384_P);
  fe_sqr(&t, &gamma);
  fe_mul_small(&t, &t, 8, &P384_P);
  fe_submod(&y3, &y3, &t, &P384_P);
  fe_copy(&out->x, &x3);
  fe_copy(&out->y, &y3);
  fe_copy(&out->z, &z3);
}

static void pt_add(p384_point *out, const p384_point *p1,
                   const p384_point *p2) {
  if (pt_is_infinity(p1)) {
    *out = *p2;
    return;
  }
  if (pt_is_infinity(p2)) {
    *out = *p1;
    return;
  }
  fe384 z1z1, z2z2, u1, u2, s1, s2;
  fe_sqr(&z1z1, &p1->z);
  fe_sqr(&z2z2, &p2->z);
  fe_mulmod(&u1, &p1->x, &z2z2, &P384_P);
  fe_mulmod(&u2, &p2->x, &z1z1, &P384_P);
  fe384 t;
  fe_mulmod(&t, &p2->z, &z2z2, &P384_P);
  fe_mulmod(&s1, &p1->y, &t, &P384_P);
  fe_mulmod(&t, &p1->z, &z1z1, &P384_P);
  fe_mulmod(&s2, &p2->y, &t, &P384_P);
  if (fe_cmp(&u1, &u2) == 0) {
    if (fe_cmp(&s1, &s2) != 0) {
      pt_infinity(out);
    } else {
      pt_double(out, p1);
    }
    return;
  }
  fe384 h, i2, j, r, v, x3, y3, z3;
  fe_submod(&h, &u2, &u1, &P384_P);
  fe_addmod(&t, &h, &h, &P384_P);
  fe_sqr(&i2, &t);
  fe_mulmod(&j, &h, &i2, &P384_P);
  fe_submod(&t, &s2, &s1, &P384_P);
  fe_addmod(&r, &t, &t, &P384_P);
  fe_mulmod(&v, &u1, &i2, &P384_P);
  fe_sqr(&x3, &r);
  fe_submod(&x3, &x3, &j, &P384_P);
  fe_submod(&x3, &x3, &v, &P384_P);
  fe_submod(&x3, &x3, &v, &P384_P);
  fe_submod(&t, &v, &x3, &P384_P);
  fe_mulmod(&y3, &r, &t, &P384_P);
  fe_mul_small(&t, &j, 2, &P384_P);
  fe_mulmod(&t, &t, &s1, &P384_P);
  fe_submod(&y3, &y3, &t, &P384_P);
  fe_addmod(&t, &p1->z, &p2->z, &P384_P);
  fe_sqr(&z3, &t);
  fe_submod(&z3, &z3, &z1z1, &P384_P);
  fe_submod(&z3, &z3, &z2z2, &P384_P);
  fe_mulmod(&z3, &z3, &h, &P384_P);
  fe_copy(&out->x, &x3);
  fe_copy(&out->y, &y3);
  fe_copy(&out->z, &z3);
}

// Add an affine point (x2, y2) to a Jacobian point. Cheaper than
// pt_add: no inversion-like Z handling for the affine operand.
static void pt_add_mixed(p384_point *out, const p384_point *p1,
                         const fe384 *x2, const fe384 *y2) {
  if (pt_is_infinity(p1)) {
    fe_copy(&out->x, x2);
    fe_copy(&out->y, y2);
    fe_one(&out->z);
    return;
  }
  fe384 z1z1, u2, s2, h, i2, j, r, v, x3, y3, z3, t;
  fe_sqr(&z1z1, &p1->z);
  fe_mulmod(&u2, x2, &z1z1, &P384_P);
  fe_mulmod(&t, y2, &p1->z, &P384_P);
  fe_mulmod(&s2, &t, &z1z1, &P384_P);
  fe_submod(&h, &u2, &p1->x, &P384_P);
  if (fe_is_zero(&h)) {
    if (fe_cmp(&s2, &p1->y) == 0) {
      pt_double(out, p1);
    } else {
      pt_infinity(out);
    }
    return;
  }
  fe_mul_small(&t, &h, 2, &P384_P);
  fe_sqr(&i2, &t);
  fe_mulmod(&j, &h, &i2, &P384_P);
  fe_submod(&t, &s2, &p1->y, &P384_P);
  fe_mul_small(&r, &t, 2, &P384_P);
  fe_mulmod(&v, &p1->x, &i2, &P384_P);
  fe_sqr(&x3, &r);
  fe_submod(&x3, &x3, &j, &P384_P);
  fe_submod(&x3, &x3, &v, &P384_P);
  fe_submod(&x3, &x3, &v, &P384_P);
  fe_submod(&t, &v, &x3, &P384_P);
  fe_mulmod(&y3, &r, &t, &P384_P);
  fe_mul_small(&t, &j, 2, &P384_P);
  fe_mulmod(&t, &t, &p1->y, &P384_P);
  fe_submod(&y3, &y3, &t, &P384_P);
  // With Z2 = 1, ((Z1 + 1)^2 - Z1^2 - 1) * H = 2*Z1*H.
  // One multiply plus an addition replaces a square, a multiply and two
  // modular subtractions.
  fe_mulmod(&z3, &p1->z, &h, &P384_P);
  fe_addmod(&z3, &z3, &z3, &P384_P);
  fe_copy(&out->x, &x3);
  fe_copy(&out->y, &y3);
  fe_copy(&out->z, &z3);
}

// Signed comb with four teeth spaced 105 bits apart. For index i,
// table[i] = (2^315 + sum_j (2*bit(i,j)-1)*2^(105*j)) G, j=0..2.
// Coordinates are little-endian 32-bit words. 768 bytes of flash.
static const p384_affine generator[8] = {
  {
    {{
      0x69c84a59u, 0x5bde7288u, 0xf3b4f37cu, 0x7193a8bfu,
      0x318743feu, 0xc1009371u, 0x48c69458u, 0x8aed2c37u,
      0x161972fcu, 0x71a60ec6u, 0x4664ef56u, 0x426095e3u,
    }},
    {{
      0x7348abe3u, 0x519b3ad4u, 0x9ab92cf4u, 0xb44268d7u,
      0x07be2e0fu, 0x0dbe2e9fu, 0x14c799a7u, 0x5da826c3u,
      0xa838e75du, 0x15658b17u, 0xcbe34172u, 0x3bb439c7u,
    }},
  },
  {
    {{
      0x2b4aa497u, 0x44f4b0bcu, 0xf420f2b4u, 0x9ca5d5bcu,
      0x4017e77fu, 0x39cef0fdu, 0x8326cd58u, 0x49e62e7du,
      0xee1f06c1u, 0xfa1bfb80u, 0xed917f2eu, 0x9276f04bu,
    }},
    {{
      0x9da30314u, 0x568c315au, 0x10b995d4u, 0x813d824fu,
      0xe9abbf0fu, 0x95326bfdu, 0xe957cc25u, 0x37c6de7cu,
      0xd6d5b28du, 0x6daea337u, 0x2441d386u, 0xc50c90f0u,
    }},
  },
  {
    {{
      0x123aae75u, 0x8e1e032fu, 0xd458bddbu, 0x49d4fae9u,
      0x4d6cda05u, 0x4241ed0cu, 0x1e7bcd5bu, 0xc19ec2e9u,
      0x4833622cu, 0xdd21d8d0u, 0xa9a3fed4u, 0x9be24c7bu,
    }},
    {{
      0xafb0dc53u, 0x76ebabd4u, 0xf99567aau, 0x20adbbd6u,
      0xf0248692u, 0xa2d0d7c7u, 0x7621e600u, 0x63e3691au,
      0x9c59d1edu, 0xd78c2d04u, 0xae5c234du, 0x1b13ddeau,
    }},
  },
  {
    {{
      0xfdaebf58u, 0x4cf58526u, 0x181b302fu, 0xf82f8469u,
      0x27304c64u, 0xcd257f78u, 0x1c821b40u, 0x4983d8a4u,
      0xaf480b52u, 0xf34ca798u, 0xcf449b72u, 0x3209c431u,
    }},
    {{
      0x524c259bu, 0xff90f0b5u, 0x6e5c3d48u, 0xda1d4a9fu,
      0x0ce1ec38u, 0xac8c7ef1u, 0x8e424715u, 0x65f09bc6u,
      0xddd76480u, 0x58c218d2u, 0x44a1a269u, 0xf4430665u,
    }},
  },
  {
    {{
      0xa83ac27bu, 0x09586cb5u, 0x6cfc0916u, 0x6b20d6aau,
      0x274bb434u, 0x0ed7548du, 0x921ef148u, 0x69c69429u,
      0x6d5ec727u, 0x82cad4bbu, 0xa266e147u, 0x555e5f65u,
    }},
    {{
      0x123c98c9u, 0xa573838cu, 0xe420254au, 0x505fbe08u,
      0xecde4f35u, 0xbb6b64dcu, 0x9c5a37d8u, 0x2afa803au,
      0x1613f701u, 0x6b45e43bu, 0x40b564f8u, 0x14fef2a9u,
    }},
  },
  {
    {{
      0x6c608dbfu, 0xb5a70c05u, 0xf0e86355u, 0x1866eff0u,
      0x25ee389cu, 0x2f8ece3cu, 0xfb5a37e8u, 0x503ab478u,
      0x70479313u, 0x6fd32f63u, 0x474109ffu, 0xe829da7cu,
    }},
    {{
      0xb192bdb5u, 0x2e928eafu, 0x7d100a5eu, 0x84d14088u,
      0x8adbfe99u, 0xfeec548fu, 0xb70d168du, 0x0e0a4688u,
      0x1b1842bbu, 0xa0acb3e0u, 0xe4956b5eu, 0x5f16d357u,
    }},
  },
  {
    {{
      0x079c4e80u, 0x13417f2eu, 0xa5142d1eu, 0x12f2798du,
      0xa72b1c1bu, 0x2a7c2c54u, 0x1b3f3b8cu, 0x9d17807bu,
      0x78d9bba6u, 0x4983860du, 0x99c21765u, 0xb5822effu,
    }},
    {{
      0xe0e33ab2u, 0x7a2e7834u, 0xcd7c41eeu, 0x2384a853u,
      0x40a8da54u, 0x9a88b454u, 0x8b6850e9u, 0xdc070b38u,
      0x9a285138u, 0x79a10b96u, 0xcb02d169u, 0x59c105ffu,
    }},
  },
  {
    {{
      0x73a6e78cu, 0xe0f26f6cu, 0x5e12ae81u, 0xd3994b1fu,
      0xc14094ddu, 0xb39d8c8eu, 0x85b514e7u, 0xa84f03ebu,
      0x04af8b47u, 0x8a080f23u, 0x6b7944b9u, 0x91250ac9u,
    }},
    {{
      0xc81cea38u, 0x45cfd5e3u, 0xf5caf321u, 0xcba421e1u,
      0xf8a1d3c1u, 0x335bdf55u, 0xe584a826u, 0xf06a4e20u,
      0x5c1963ccu, 0xdfbd7167u, 0xbe796f68u, 0x606941b0u,
    }},
  },
};

// Encode a blinded 416-bit k as 420 signed bits. Make k odd by
// adding n if needed, then m = floor(k/2) + 2^419. Replacing each
// bit b of m by 2b-1 gives 2m-(2^420-1) = k (mod n).
static void pt_mul_g(p384_point *out, const uint32_t scalar[13]) {
  uint32_t m[14];
  uint32_t mask = (scalar[0] & 1u) - 1u;
  uint64_t carry = 0;
  for (int i = 0; i < 12; ++i) {
    carry += (uint64_t)scalar[i] + (P384_N.v[i] & mask);
    m[i] = (uint32_t)carry;
    carry >>= 32;
  }
  carry += scalar[12];
  m[12] = (uint32_t)carry;
  m[13] = (uint32_t)(carry >> 32);
  for (int i = 0; i < 13; ++i)
    m[i] = (m[i] >> 1) | (m[i+1] << 31);
  m[13] = 8u;

  p384_affine q;
  fe384 neg;
  pt_infinity(out);
  for (int i = 104; i >= 0; --i) {
    uint32_t col = 0;
    for (int j = 0; j < 4; ++j) {
      int bit = i + 105*j;
      col |= ((m[bit/32] >> (bit%32)) & 1u) << j;
    }
    // Complementing all four bits negates the point. Scan all
    // entries to avoid secret-dependent addresses in the table.
    uint32_t flip = (col >> 3) - 1u;
    uint32_t index = (col ^ flip) & 7u;
    memset(&q, 0, sizeof(q));
    for (uint32_t j = 0; j < 8; ++j) {
      uint32_t select = ((j ^ index) - 1u) >> 31;
      const volatile p384_affine *p = &generator[j];
      for (int l = 0; l < 12; ++l) {
        q.x.v[l] |= p->x.v[l] & (0u - select);
        q.y.v[l] |= p->y.v[l] & (0u - select);
      }
    }
    neg = P384_P;
    fe_sub_inplace(&neg, &q.y);
    for (int l = 0; l < 12; ++l)
      q.y.v[l] ^= flip & (q.y.v[l] ^ neg.v[l]);
    if (i != 104) pt_double(out, out);
    pt_add_mixed(out, out, &q.x, &q.y);
  }
  memzero(m, sizeof(m));
  memzero(&q, sizeof(q));
  memzero(&neg, sizeof(neg));
}

static void scalar_to_13(const fe384 *d, uint32_t out[13]) {
  memset(out, 0, sizeof(uint32_t) * 13);
  for (int i = 0; i < FE_LIMBS; i++) {
    out[i] = d->v[i];
  }
}

// Normalize eight Jacobian points with one field inversion. The prefix
// products avoid one inversion per precomputed point.
static void pt_normalize_batch(p384_affine out[8],
                               const p384_point points[8]) {
  fe384 products[8];
  fe_copy(&products[0], &points[0].z);
  for (int i = 1; i < 8; i++) {
    fe_mulmod(&products[i], &products[i - 1], &points[i].z, &P384_P);
  }
  fe384 inverse, zinv, zinv2, zinv3;
  fe_invmod(&inverse, &products[7], &P384_P);
  for (int i = 7; i >= 0; i--) {
    if (i == 0) {
      fe_copy(&zinv, &inverse);
    } else {
      fe_mulmod(&zinv, &inverse, &products[i - 1], &P384_P);
      fe_mulmod(&inverse, &inverse, &points[i].z, &P384_P);
    }
    fe_sqr(&zinv2, &zinv);
    fe_mulmod(&zinv3, &zinv2, &zinv, &P384_P);
    fe_mulmod(&out[i].x, &points[i].x, &zinv2, &P384_P);
    fe_mulmod(&out[i].y, &points[i].y, &zinv3, &P384_P);
  }
}

// Build {P, 3P, ..., 15P} for width-5 wNAF. Only the variable public
// point needs runtime precomputation; generator multiples are in ROM.
static void pt_make_wnaf_table(p384_affine table[8], const fe384 *x,
                               const fe384 *y) {
  p384_point odd[8], two;
  fe_copy(&odd[0].x, x);
  fe_copy(&odd[0].y, y);
  fe_one(&odd[0].z);
  pt_double(&two, &odd[0]);
  for (int i = 1; i < 8; i++) {
    pt_add(&odd[i], &odd[i - 1], &two);
  }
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
    for (int i = 0; i < 13; i++) {
      nonzero |= k[i];
    }
    if (!nonzero) {
      break;
    }
    int digit = 0;
    if (k[0] & 1u) {
      uint32_t residue = k[0] & 31u;
      digit = residue < 16 ? (int)residue : (int)residue - 32;
      if (digit > 0) {
        k[0] -= (uint32_t)digit;
      } else {
        // Add with carry: k[0] may be near 0xffffffff (e.g. for n).
        uint32_t add = (uint32_t)-digit;
        for (int i = 0; i < 13 && add; i++) {
          uint64_t cur = (uint64_t)k[i] + add;
          k[i] = (uint32_t)cur;
          add = (uint32_t)(cur >> 32);
        }
      }
    }
    digits[pos++] = (int8_t)digit;
    for (int i = 0; i < 12; i++) {
      k[i] = (k[i] >> 1) | (k[i + 1] << 31);
    }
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

// Scalar multiplication of an affine base point, width-5 wNAF.
// scalar is 13 little-endian limbs; the value may exceed the group
// order. This variable-time path is only for public verification data.
static void pt_mul(p384_point *out, const fe384 *bx, const fe384 *by,
                   const uint32_t scalar[13]) {
  p384_affine table[8];
  pt_make_wnaf_table(table, bx, by);
  int8_t digits[WNAF_DIGITS];
  int len = scalar_wnaf(digits, scalar);
  p384_point acc;
  pt_infinity(&acc);
  for (int i = len - 1; i >= 0; i--) {
    if (i != len - 1) {
      pt_double(&acc, &acc);
    }
    if (digits[i]) {
      int digit = digits[i];
      pt_add_signed(&acc, &table[((digit < 0 ? -digit : digit) - 1) / 2],
                    digit);
    }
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
  if (pt_is_infinity(pt)) {
    return 1;
  }
  fe384 zinv, zinv2, zinv3;
  fe_invmod(&zinv, &pt->z, &P384_P);
  fe_sqr(&zinv2, &zinv);
  fe_mulmod(&zinv3, &zinv2, &zinv, &P384_P);
  fe_mulmod(x, &pt->x, &zinv2, &P384_P);
  fe_mulmod(y, &pt->y, &zinv3, &P384_P);
  return 0;
}

// ---------------------------------------------------------------------
// Public API

static int parse_priv(const uint8_t priv[48], fe384 *d) {
  fe_from_be48(priv, d);
  if (fe_is_zero(d) || fe_cmp(d, &P384_N) >= 0) {
    return 1;
  }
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
  if (parse_priv(priv, &d)) {
    return 1;
  }
  uint32_t blinded[13];
  blind_scalar(blinded, &d, random32());
  p384_point pt;
  pt_mul_g(&pt, blinded);
  fe384 x, y;
  if (pt_to_affine(&pt, &x, &y)) {
    return 1;
  }
  pub[0] = 0x04;
  fe_to_be48(&x, pub + 1);
  fe_to_be48(&y, pub + 49);
  return 0;
}

// RFC 6979 nonce generation with HMAC-SHA512.
static void rfc6979_init(const uint8_t priv[48], const uint8_t digest[48],
                         uint8_t v[64], uint8_t k[64]) {
  // h1 = bits2octets(digest) = digest mod n
  fe384 h1;
  uint8_t padded[48] = {0};
  memcpy(padded, digest, 48);
  fe_from_be48(padded, &h1);
  while (fe_cmp(&h1, &P384_N) >= 0) {
    fe_sub_inplace(&h1, &P384_N);
  }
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
    return 1;
  }
  fe384 z;
  uint8_t padded[48] = {0};
  memcpy(padded, digest, 48);
  fe_from_be48(padded, &z);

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
      fe384 x;
      fe384 y;
      if (!pt_to_affine(&pt, &x, &y) && !fe_is_zero(&x)) {
        fe384 r, s, t, invk;
        // r = x mod n
        fe_copy(&r, &x);
        while (fe_cmp(&r, &P384_N) >= 0) {
          fe_sub_inplace(&r, &P384_N);
        }
        if (!fe_is_zero(&r)) {
          fe_invmod(&invk, &kk, &P384_N);
          fe_mulmod(&t, &r, &d, &P384_N);
          fe_addmod(&t, &t, &z, &P384_N);
          fe_mulmod(&s, &invk, &t, &P384_N);
          if (!fe_is_zero(&s)) {
            // low-s: if s > floor(n/2), replace with n - s
            fe384 half_n;
            fe_copy(&half_n, &P384_N);
            for (int i = 0; i < FE_LIMBS - 1; i++) {
              half_n.v[i] = (half_n.v[i] >> 1) | (half_n.v[i + 1] << 31);
            }
            half_n.v[FE_LIMBS - 1] >>= 1;
            if (fe_cmp(&s, &half_n) > 0) {
              fe_negmod(&s, &s, &P384_N);
            }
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
  if (pub[0] != 0x04) {
    return 1;
  }
  fe384 x, y, r, s;
  fe_from_be48(pub + 1, &x);
  fe_from_be48(pub + 49, &y);
  fe_from_be48(sig, &r);
  fe_from_be48(sig + 48, &s);
  if (fe_cmp(&x, &P384_P) >= 0 || fe_cmp(&y, &P384_P) >= 0) {
    return 1;
  }
  if (fe_is_zero(&r) || fe_cmp(&r, &P384_N) >= 0) {
    return 1;
  }
  if (fe_is_zero(&s) || fe_cmp(&s, &P384_N) >= 0) {
    return 1;
  }
  // Check point is on curve: y^2 == x^3 - 3x + b
  fe384 lhs, rhs, x2, x3, three_x;
  fe_sqr(&lhs, &y);
  fe_sqr(&x2, &x);
  fe_mulmod(&x3, &x2, &x, &P384_P);
  fe_mul_small(&three_x, &x, 3, &P384_P);
  fe_submod(&rhs, &x3, &three_x, &P384_P);
  fe_addmod(&rhs, &rhs, &P384_B, &P384_P);
  if (fe_cmp(&lhs, &rhs) != 0) {
    return 1;
  }
  fe384 z;
  uint8_t padded[48] = {0};
  memcpy(padded, digest, 48);
  fe_from_be48(padded, &z);
  fe384 w, u1, u2;
  fe_invmod(&w, &s, &P384_N);
  fe_mulmod(&u1, &z, &w, &P384_N);
  fe_mulmod(&u2, &r, &w, &P384_N);
  uint32_t u1s[13], u2s[13];
  scalar_to_13(&u1, u1s);
  scalar_to_13(&u2, u2s);
  p384_point p1, p2, pt;
  pt_mul_g(&p1, u1s);
  pt_mul(&p2, &x, &y, u2s);
  pt_add(&pt, &p1, &p2);
  if (pt_is_infinity(&pt)) {
    return 1;
  }
  fe384 px, py;
  if (pt_to_affine(&pt, &px, &py)) {
    return 1;
  }
  while (fe_cmp(&px, &P384_N) >= 0) {
    fe_sub_inplace(&px, &P384_N);
  }
  return fe_cmp(&px, &r) == 0 ? 0 : 1;
}

int p384_ssh_sign(const uint8_t *seed, size_t seed_len,
                  const uint8_t *identity_hash, const uint8_t *msg,
                  size_t msg_len, uint8_t pub[97], uint8_t sig[96]) {
  uint8_t priv[48];
  if (p384_derive_private_key(seed, seed_len, identity_hash, priv)) {
    return 1;
  }
  if (p384_public_key(priv, pub)) {
    memzero(priv, sizeof(priv));
    return 1;
  }
  if (msg_len == 0) {
    // Pubkey export only: the host ignores the signature. Skip the
    // (expensive) signature computation.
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

