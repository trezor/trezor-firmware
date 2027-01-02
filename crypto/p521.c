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

#include "p521.h"

#include <string.h>

#include "hmac.h"
#include "memzero.h"
#include "rand.h"
#include "sha2.h"

// 17 little-endian 32-bit limbs hold 544 bits, enough for 521-bit
// field elements and scalars.
#define FE_LIMBS 17

typedef struct {
  uint32_t v[FE_LIMBS];
} fe521;

// P-521 field prime: 2^521 - 1 (M521)
static const fe521 P521_P = {{
    0xffffffffu, 0xffffffffu, 0xffffffffu, 0xffffffffu,
    0xffffffffu, 0xffffffffu, 0xffffffffu, 0xffffffffu,
    0xffffffffu, 0xffffffffu, 0xffffffffu, 0xffffffffu,
    0xffffffffu, 0xffffffffu, 0xffffffffu, 0xffffffffu,
    0x000001ffu
}};

static const fe521 P521_N = {{
    0x91386409u, 0xbb6fb71eu, 0x899c47aeu, 0x3bb5c9b8u,
    0xf709a5d0u, 0x7fcc0148u, 0xbf2f966bu, 0x51868783u,
    0xfffffffau, 0xffffffffu, 0xffffffffu, 0xffffffffu,
    0xffffffffu, 0xffffffffu, 0xffffffffu, 0xffffffffu,
    0x000001ffu
}};

static const fe521 P521_B = {{
    0x6b503f00u, 0xef451fd4u, 0x3d2c34f1u, 0x3573df88u,
    0x3bb1bf07u, 0x1652c0bdu, 0xec7e937bu, 0x56193951u,
    0x8ef109e1u, 0xb8b48991u, 0x99b315f3u, 0xa2da725bu,
    0xb68540eeu, 0x929a21a0u, 0x8e1c9a1fu, 0x953eb961u,
    0x00000051u
}};

// ---------------------------------------------------------------------
// Field/scalar arithmetic (generic modulus)

static uint32_t fe_is_zero_mask(const fe521 *x) {
  uint32_t acc = 0;
  for (int i = 0; i < FE_LIMBS; i++) acc |= x->v[i];
  return 0u - (uint32_t)(acc == 0);
}

static int fe_is_zero(const fe521 *x) {
  return (int)(fe_is_zero_mask(x) & 1u);
}

static uint32_t fe_equal_mask(const fe521 *a, const fe521 *b) {
  uint32_t diff = 0;
  for (int i = 0; i < FE_LIMBS; i++) diff |= a->v[i] ^ b->v[i];
  return 0u - (uint32_t)(diff == 0);
}

static uint32_t fe_lt_mask(const fe521 *a, const fe521 *b) {
  uint64_t borrow = 0;
  for (int i = 0; i < FE_LIMBS; i++) {
    uint64_t cur = (uint64_t)a->v[i] - b->v[i] - borrow;
    borrow = (cur >> 32) & 1u;
  }
  return (uint32_t)borrow;
}

static int fe_cmp(const fe521 *a, const fe521 *b) {
  uint32_t lt = fe_lt_mask(a, b);
  uint32_t eq = fe_equal_mask(a, b) & 1u;
  return 1 - 2 * (int)lt - (int)eq;
}

static void fe_cmov(fe521 *out, uint32_t mask, const fe521 *a,
                    const fe521 *b) {
  for (int i = 0; i < FE_LIMBS; i++) {
    out->v[i] = (a->v[i] & mask) | (b->v[i] & ~mask);
  }
}

static void fe_copy(fe521 *out, const fe521 *x) { *out = *x; }

static void fe_zero(fe521 *x) { memset(x, 0, sizeof(*x)); }

static void fe_one(fe521 *x) {
  memset(x, 0, sizeof(*x));
  x->v[0] = 1;
}

static void fe_from_be66(const uint8_t in[66], fe521 *out) {
  memset(out, 0, sizeof(*out));
  for (int i = 0; i < 66; i++) {
    int limb = (65 - i) / 4;
    int shift = ((65 - i) % 4) * 8;
    out->v[limb] |= (uint32_t)in[i] << shift;
  }
}

static void fe_to_be66(const fe521 *x, uint8_t out[66]) {
  for (int i = 0; i < 66; i++) {
    int limb = (65 - i) / 4;
    int shift = ((65 - i) % 4) * 8;
    out[i] = (uint8_t)(x->v[limb] >> shift);
  }
}

static void fe_sub_inplace(fe521 *a, const fe521 *b) {
  uint64_t borrow = 0;
  for (int i = 0; i < FE_LIMBS; i++) {
    uint64_t cur = (uint64_t)a->v[i] - b->v[i] - borrow;
    a->v[i] = (uint32_t)cur;
    borrow = (cur >> 32) & 1u;
  }
}

static void fe_addmod(fe521 *out, const fe521 *a, const fe521 *b,
                      const fe521 *mod) {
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

static void fe_submod(fe521 *out, const fe521 *a, const fe521 *b,
                      const fe521 *mod) {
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
static void fe_negmod(fe521 *out, const fe521 *a, const fe521 *mod) {
  uint32_t mask = ~fe_is_zero_mask(a);
  uint64_t borrow = 0;
  for (int i = 0; i < FE_LIMBS; i++) {
    uint64_t cur = (uint64_t)(mod->v[i] & mask) - a->v[i] - borrow;
    out->v[i] = (uint32_t)cur;
    borrow = (cur >> 32) & 1u;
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

// Knuth Algorithm D division. Returns the remainder of u (34 limbs)
// divided by mod (FE_LIMBS limbs).
static void fe_divmod_remainder(const uint32_t *u_in, const fe521 *mod,
                                fe521 *rem) {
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
    while (qhat >= 0x100000000ull ||
           (rhat < 0x100000000ull &&
            qhat * v[FE_LIMBS - 2] > ((rhat << 32) | u[j + FE_LIMBS - 2]))) {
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

// Reduce a 34-limb product modulo p = 2^521 - 1 by folding:
// split at bit 521, add the high part back (2^521 == 1 mod p), then
// subtract p once if needed. Inputs are < p, so prod < 2^1042. The
// fold needs at most two passes: after the first, r <= 2^521.
static void fe_reduce_mersenne(const uint32_t *prod, fe521 *out) {
  fe521 r;
  memset(&r, 0, sizeof(r));
  for (int i = 0; i < FE_LIMBS - 1; i++) {
    r.v[i] = prod[i];
  }
  r.v[FE_LIMBS - 1] = prod[FE_LIMBS - 1] & 0x1FFu;
  // Add the high part (prod >> 521) into r.
  uint64_t carry = 0;
  for (int i = 0; i < FE_LIMBS; i++) {
    uint64_t hi = (uint64_t)prod[FE_LIMBS - 1 + i] >> 9;
    if (FE_LIMBS + i < FE_LIMBS * 2) {
      hi |= ((uint64_t)prod[FE_LIMBS + i] & 0x1FFu) << 23;
    }
    uint64_t sum = (uint64_t)r.v[i] + hi + carry;
    r.v[i] = (uint32_t)sum;
    carry = sum >> 32;
  }
  // Fold any bit at position 521 back into the low part.
  for (int fold = 0; fold < 2; fold++) {
    uint32_t top = r.v[FE_LIMBS - 1] >> 9;
    r.v[FE_LIMBS - 1] &= 0x1FFu;
    uint64_t c = top;
    for (int i = 0; i < FE_LIMBS; i++) {
      uint64_t sum = (uint64_t)r.v[i] + c;
      r.v[i] = (uint32_t)sum;
      c = sum >> 32;
    }
  }
  fe521 sub;
  fe_copy(&sub, &r);
  fe_sub_inplace(&sub, &P521_P);
  uint32_t ge = 1u - fe_lt_mask(&r, &P521_P);
  fe_cmov(out, 0u - ge, &sub, &r);
}

static void fe_mulmod(fe521 *out, const fe521 *a, const fe521 *b,
                      const fe521 *mod) {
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
  if (mod == &P521_P) {
    fe_reduce_mersenne(prod, out);
  } else {
    fe_divmod_remainder(prod, mod, out);
  }
}

static void fe_sqr(fe521 *out, const fe521 *a, const fe521 *mod) {
  // Comba squaring computes each off-diagonal product once and doubles it.
  // Three 32-bit accumulators are sufficient for a column sum; unlike a
  // single uint64_t accumulator they cannot overflow when a product is
  // doubled. This uses 153 rather than 289 32x32-bit multiplications.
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
  if (mod == &P521_P) {
    fe_reduce_mersenne(prod, out);
  } else {
    fe_divmod_remainder(prod, mod, out);
  }
}

static int fe_is_one(const fe521 *x) {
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

static void fe_shr1(fe521 *x) {
  for (int i = 0; i < FE_LIMBS - 1; i++) {
    x->v[i] = (x->v[i] >> 1) | (x->v[i + 1] << 31);
  }
  x->v[FE_LIMBS - 1] >>= 1;
}

// x = (x + mod) / 2. Requires x odd and mod odd, so x + mod is even
// and the result stays below mod.
static void fe_add_and_half(fe521 *x, const fe521 *mod) {
  uint64_t carry = 0;
  for (int i = 0; i < FE_LIMBS; i++) {
    uint64_t sum = (uint64_t)x->v[i] + mod->v[i] + carry;
    x->v[i] = (uint32_t)sum;
    carry = sum >> 32;
  }
  fe_shr1(x);
}

// out = a^e mod p, MSB-first, 544 fixed steps. e is a public
// constant (p - 2), so control flow is independent of the secret base.
static void fe_pow_p(fe521 *out, const fe521 *a, const uint32_t e[FE_LIMBS]) {
  fe521 r, t;
  fe_one(&r);
  for (int i = FE_LIMBS * 32 - 1; i >= 0; i--) {
    fe_sqr(&r, &r, &P521_P);
    fe_mulmod(&t, &r, a, &P521_P);
    uint32_t mask = 0u - ((e[i >> 5] >> (i & 31)) & 1u);
    for (int j = 0; j < FE_LIMBS; j++)
      r.v[j] = (r.v[j] & ~mask) | (t.v[j] & mask);
  }
  *out = r;
}

// Constant-schedule Fermat inversion mod p. Mod n keeps the binary
// extended GCD below: a constant-time mod-n reduction does not exist
// yet (Knuth division is data-dependent).
static void fe_invmod(fe521 *out, const fe521 *a, const fe521 *mod) {
  if (mod == &P521_P) {
    fe521 e;
    fe_copy(&e, mod);
    uint64_t br = 2;  // e = mod - 2 (public)
    for (int i = 0; i < FE_LIMBS && br; i++) {
      uint64_t cur = (uint64_t)e.v[i] - br;
      e.v[i] = (uint32_t)cur;
      br = (cur >> 32) & 1u;
    }
    fe_pow_p(out, a, e.v);
    return;
  }
  // Binary extended GCD (mod odd): only shifts, adds and subtracts,
  // no multiplications. Variable-time.
  if (fe_is_zero(a)) {
    fe_zero(out);
    return;
  }
  fe521 u, v, x1, x2;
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

static void fe_mul_small(fe521 *out, const fe521 *a, uint32_t k,
                         const fe521 *mod) {
  fe521 tmp;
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
  fe521 x;
  fe521 y;
  fe521 z; // z == 0 means infinity
} p521_point;

typedef struct {
  fe521 x;
  fe521 y;
} p521_affine;

static void pt_affine_cmov(p521_affine *out, uint32_t mask,
                           const p521_affine *a, const p521_affine *b) {
  fe_cmov(&out->x, mask, &a->x, &b->x);
  fe_cmov(&out->y, mask, &a->y, &b->y);
}

static void pt_infinity(p521_point *pt) {
  fe_zero(&pt->x);
  fe_zero(&pt->y);
  fe_zero(&pt->z);
}

static void pt_cmov(p521_point *out, uint32_t mask, const p521_point *a,
                    const p521_point *b) {
  fe_cmov(&out->x, mask, &a->x, &b->x);
  fe_cmov(&out->y, mask, &a->y, &b->y);
  fe_cmov(&out->z, mask, &a->z, &b->z);
}

static int pt_is_infinity(const p521_point *pt) { return fe_is_zero(&pt->z); }

static void pt_double(p521_point *out, const p521_point *pt) {
  fe521 delta, gamma, beta, alpha, x3, z3, y3;
  fe_sqr(&delta, &pt->z, &P521_P);
  fe_sqr(&gamma, &pt->y, &P521_P);
  fe_mulmod(&beta, &pt->x, &gamma, &P521_P);
  // alpha = 3*(X - delta)*(X + delta)   (a = -3)
  fe521 xm, xp, t;
  fe_submod(&xm, &pt->x, &delta, &P521_P);
  fe_addmod(&xp, &pt->x, &delta, &P521_P);
  fe_mulmod(&t, &xm, &xp, &P521_P);
  fe_mul_small(&alpha, &t, 3, &P521_P);
  fe_sqr(&x3, &alpha, &P521_P);
  fe_mul_small(&t, &beta, 8, &P521_P);
  fe_submod(&x3, &x3, &t, &P521_P);
  // z3 = (Y + Z)^2 - gamma - delta
  fe_addmod(&t, &pt->y, &pt->z, &P521_P);
  fe_sqr(&z3, &t, &P521_P);
  fe_submod(&z3, &z3, &gamma, &P521_P);
  fe_submod(&z3, &z3, &delta, &P521_P);
  // y3 = alpha*(4*beta - x3) - 8*gamma^2
  fe_mul_small(&t, &beta, 4, &P521_P);
  fe_submod(&t, &t, &x3, &P521_P);
  fe_mulmod(&y3, &alpha, &t, &P521_P);
  fe_sqr(&t, &gamma, &P521_P);
  fe_mul_small(&t, &t, 8, &P521_P);
  fe_submod(&y3, &y3, &t, &P521_P);
  fe521 zero;
  fe_zero(&zero);
  // z3 = 2*y*z. Canonicalize infinity and y == 0 without branching.
  uint32_t inf = fe_is_zero_mask(&z3);
  fe_cmov(&out->x, inf, &zero, &x3);
  fe_cmov(&out->y, inf, &zero, &y3);
  fe_cmov(&out->z, inf, &zero, &z3);
}

static void pt_add(p521_point *out, const p521_point *p1,
                   const p521_point *p2) {
  if (pt_is_infinity(p1)) {
    *out = *p2;
    return;
  }
  if (pt_is_infinity(p2)) {
    *out = *p1;
    return;
  }
  fe521 z1z1, z2z2, u1, u2, s1, s2;
  fe_sqr(&z1z1, &p1->z, &P521_P);
  fe_sqr(&z2z2, &p2->z, &P521_P);
  fe_mulmod(&u1, &p1->x, &z2z2, &P521_P);
  fe_mulmod(&u2, &p2->x, &z1z1, &P521_P);
  fe521 t;
  fe_mulmod(&t, &p2->z, &z2z2, &P521_P);
  fe_mulmod(&s1, &p1->y, &t, &P521_P);
  fe_mulmod(&t, &p1->z, &z1z1, &P521_P);
  fe_mulmod(&s2, &p2->y, &t, &P521_P);
  if (fe_cmp(&u1, &u2) == 0) {
    if (fe_cmp(&s1, &s2) != 0) {
      pt_infinity(out);
    } else {
      pt_double(out, p1);
    }
    return;
  }
  fe521 h, i2, j, r, v, x3, y3, z3;
  fe_submod(&h, &u2, &u1, &P521_P);
  fe_addmod(&t, &h, &h, &P521_P);
  fe_sqr(&i2, &t, &P521_P);
  fe_mulmod(&j, &h, &i2, &P521_P);
  fe_submod(&t, &s2, &s1, &P521_P);
  fe_addmod(&r, &t, &t, &P521_P);
  fe_mulmod(&v, &u1, &i2, &P521_P);
  fe_sqr(&x3, &r, &P521_P);
  fe_submod(&x3, &x3, &j, &P521_P);
  fe_submod(&x3, &x3, &v, &P521_P);
  fe_submod(&x3, &x3, &v, &P521_P);
  fe_submod(&t, &v, &x3, &P521_P);
  fe_mulmod(&y3, &r, &t, &P521_P);
  fe_mul_small(&t, &j, 2, &P521_P);
  fe_mulmod(&t, &t, &s1, &P521_P);
  fe_submod(&y3, &y3, &t, &P521_P);
  fe_addmod(&t, &p1->z, &p2->z, &P521_P);
  fe_sqr(&z3, &t, &P521_P);
  fe_submod(&z3, &z3, &z1z1, &P521_P);
  fe_submod(&z3, &z3, &z2z2, &P521_P);
  fe_mulmod(&z3, &z3, &h, &P521_P);
  fe_copy(&out->x, &x3);
  fe_copy(&out->y, &y3);
  fe_copy(&out->z, &z3);
}

// Add an affine point (x2, y2) to a Jacobian point. Cheaper than
// pt_add: no inversion-like Z handling for the affine operand.
// Compute every case and select with masks, including infinity and doubling.
static void pt_add_mixed(p521_point *out, const p521_point *p1,
                         const fe521 *x2, const fe521 *y2) {
  fe521 z1z1, u2, s2, h, i2, j, r, v, x3, y3, z3, t;
  fe_sqr(&z1z1, &p1->z, &P521_P);
  fe_mulmod(&u2, x2, &z1z1, &P521_P);
  fe_mulmod(&t, y2, &p1->z, &P521_P);
  fe_mulmod(&s2, &t, &z1z1, &P521_P);
  fe_submod(&h, &u2, &p1->x, &P521_P);
  fe_mul_small(&t, &h, 2, &P521_P);
  fe_sqr(&i2, &t, &P521_P);
  fe_mulmod(&j, &h, &i2, &P521_P);
  fe_submod(&t, &s2, &p1->y, &P521_P);
  fe_mul_small(&r, &t, 2, &P521_P);
  fe_mulmod(&v, &p1->x, &i2, &P521_P);
  fe_sqr(&x3, &r, &P521_P);
  fe_submod(&x3, &x3, &j, &P521_P);
  fe_submod(&x3, &x3, &v, &P521_P);
  fe_submod(&x3, &x3, &v, &P521_P);
  fe_submod(&t, &v, &x3, &P521_P);
  fe_mulmod(&y3, &r, &t, &P521_P);
  fe_mul_small(&t, &j, 2, &P521_P);
  fe_mulmod(&t, &t, &p1->y, &P521_P);
  fe_submod(&y3, &y3, &t, &P521_P);
  // With Z2 = 1, ((Z1 + 1)^2 - Z1^2 - 1) * H = 2*Z1*H.
  // One multiply plus an addition replaces a square, a multiply and two
  // modular subtractions.
  fe_mulmod(&z3, &p1->z, &h, &P521_P);
  fe_addmod(&z3, &z3, &z3, &P521_P);

  p521_point result, doubled, zero;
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
  fe521 one;
  fe_one(&one);
  fe_cmov(&out->x, p1_inf, x2, &result.x);
  fe_cmov(&out->y, p1_inf, y2, &result.y);
  fe_cmov(&out->z, p1_inf, &one, &result.z);
}

// Four comb teeth cover all 576 scalar bits, including scalar blinding.
// The 15 nonzero entries are sums of 2^(144*j)*G and occupy 2176 bytes
// of ROM. A base multiplication uses a fixed schedule of 144 doubles
// and 144 mixed additions instead of about 553 doubles and 276 mixed
// additions.
static const p521_affine P521_G_COMB[16] = {
    {{{0}}, {{0}}},
    {{{
      0xc2e5bd66u, 0xf97e7e31u, 0x856a429bu, 0x3348b3c1u,
      0xa2ffa8deu, 0xfe1dc127u, 0xefe75928u, 0xa14b5e77u,
      0x6b4d3dbau, 0xf828af60u, 0x053fb521u, 0x9c648139u,
      0x2395b442u, 0x9e3ecb66u, 0x0404e9cdu, 0x858e06b7u,
      0x000000c6u
    }}, {{
      0x9fd16650u, 0x88be9476u, 0xa272c240u, 0x353c7086u,
      0x3fad0761u, 0xc550b901u, 0x5ef42640u, 0x97ee7299u,
      0x273e662cu, 0x17afbd17u, 0x579b4468u, 0x98f54449u,
      0x2c7d1bd9u, 0x5c8a5fb4u, 0x9a3bc004u, 0x39296a78u,
      0x00000118u
    }}},
    {{{
      0xc4d6ab08u, 0x69cad3ccu, 0x3b8990b8u, 0x3adb5777u,
      0x8d958801u, 0xd0cad8ceu, 0x6d728f9eu, 0xcb572e66u,
      0xcd5131fcu, 0xe3d9e7c4u, 0x6145dc06u, 0xafceb6b0u,
      0xe213043au, 0x12ecd392u, 0x3a64c87cu, 0xbd599294u,
      0x0000000bu
    }}, {{
      0xf6ea9cf1u, 0x8623bdbbu, 0x547aa650u, 0x3aad9495u,
      0xbeb27159u, 0xd3d853fcu, 0x30b40833u, 0x3d25a648u,
      0xdec51bd1u, 0x12d188e8u, 0xb348c3fau, 0x836330d2u,
      0x73c2ea59u, 0x9df50cfeu, 0x61ded0b8u, 0xb5dffb20u,
      0x0000018au
    }}},
    {{{
      0xc8c5bcb2u, 0xdc33416eu, 0xe244910bu, 0xdefb4a9cu,
      0x53a8f7b9u, 0x27c3561bu, 0xf694d7b1u, 0x1088bb9eu,
      0xa6d2c782u, 0x98fa92aau, 0x3ba37dd4u, 0x53c2a3dbu,
      0xd5934bbcu, 0x67fc7cabu, 0x93bb0963u, 0x0c72cf96u,
      0x000000afu
    }}, {{
      0x13dab457u, 0xf32ebb1fu, 0xad235370u, 0x7c3611dfu,
      0xab9e1310u, 0xd86d54dbu, 0x6185bf0du, 0xbf4010f1u,
      0x313c69f5u, 0x946db56eu, 0xe3777327u, 0x3b673c92u,
      0x477abde6u, 0x587a4ea7u, 0xd8aaa418u, 0xae87a600u,
      0x00000109u
    }}},
    {{{
      0x6e640a8du, 0xbf2ffcb7u, 0xa0b5a07eu, 0x63479501u,
      0x5f36f2e7u, 0x55bb3001u, 0x058a676au, 0x9890f999u,
      0x455c0d27u, 0xd9ee341bu, 0x18e08fc8u, 0x6c95780cu,
      0x442a075du, 0xeb63a675u, 0xfb69da00u, 0xce46a1a5u,
      0x0000006bu
    }}, {{
      0xf3ed6253u, 0x8c618934u, 0x6e9433b4u, 0xe0034244u,
      0x4260b2c5u, 0x989b9921u, 0xd9df4747u, 0x11699804u,
      0x763a7f63u, 0x125fe61fu, 0xc6ec395au, 0xa972786du,
      0xb7b7b8c6u, 0x662f9fe7u, 0x5456556eu, 0xfb644a61u,
      0x0000008au
    }}},
    {{{
      0xfde72235u, 0x523cf9b2u, 0xe8e09959u, 0x5c90def0u,
      0xd3cf4666u, 0xfe131b9cu, 0xc13276adu, 0xc9143130u,
      0x85e23637u, 0xa7dcddc1u, 0xf51411d7u, 0x094574ccu,
      0xbd29fed7u, 0xf3fc87c4u, 0x171cefb7u, 0x2cc32d3fu,
      0x00000132u
    }}, {{
      0x35cc7a6cu, 0xdfa92d3eu, 0xd4e4788bu, 0xdd6dc686u,
      0x1f74bbe0u, 0xcb66cde2u, 0xf67ec395u, 0xb0e9ff6au,
      0x07b9ddffu, 0x186cfa86u, 0xcf2dfd72u, 0xe867de2fu,
      0xe24ed315u, 0x498c2191u, 0xf737e8c6u, 0x2df0acf8u,
      0x0000009fu
    }}},
    {{{
      0x7431822au, 0x526f0095u, 0xeb0c4ef8u, 0x185d92c3u,
      0x38893098u, 0xc8781376u, 0x6a5572d0u, 0x32547eecu,
      0xf5946273u, 0xe1e8eae8u, 0xc82f4f17u, 0x9a9e2400u,
      0xdb9f0e9bu, 0xfb98abffu, 0x832887a5u, 0x3c201aa5u,
      0x00000195u
    }}, {{
      0x41c2b14au, 0x587612a4u, 0xfdbf1243u, 0x1191b71du,
      0xbcf53f43u, 0x97396ee7u, 0x90ecf976u, 0xd14bf1a7u,
      0x0bc6a0eau, 0x7f147a72u, 0xafcbff46u, 0x409518f8u,
      0x32170c93u, 0x3021dca5u, 0x33f246ddu, 0x8816d3eeu,
      0x000000f8u
    }}},
    {{{
      0x2f970330u, 0xcc7d6e15u, 0x03007586u, 0x50b1f69eu,
      0x58258351u, 0xfc0e3704u, 0x56d8af60u, 0xa85d47e3u,
      0x8ac7427fu, 0x1c893b86u, 0x5ccf72deu, 0x8e70ddd9u,
      0x16060a41u, 0x1ed83e13u, 0x6da88048u, 0xc900b812u,
      0x0000001fu
    }}, {{
      0x5c6c320bu, 0x3ac00885u, 0x241f0cd6u, 0x56a9b012u,
      0x975de717u, 0x47941b89u, 0xdce48a06u, 0xe709ef78u,
      0x0156f2bdu, 0x482f2a6au, 0xae0a8a52u, 0xe7bdca0du,
      0x3f459401u, 0x8e41f941u, 0x60166a6eu, 0xea6d1c40u,
      0x000000a2u
    }}},
    {{{
      0xd6e1bd72u, 0xa66cccc8u, 0x4ae2fa5cu, 0x1ea4e921u,
      0x2d021fa7u, 0x66775af2u, 0x2a4c4677u, 0x6d711dfbu,
      0x5ae380b3u, 0xddaae8bbu, 0x600f11fcu, 0x53158994u,
      0xda94d443u, 0xfeb122dbu, 0xdffc21ddu, 0x7cbf1afau,
      0x00000006u
    }}, {{
      0x834bf891u, 0x03cfa731u, 0x630b8032u, 0x4e016085u,
      0x49db4d96u, 0x90cf9b59u, 0x335c9dddu, 0x96fd2614u,
      0x8e3b98fbu, 0xc0214510u, 0x1da2ea2fu, 0x6ded0633u,
      0x9d0ead76u, 0x2bda6d76u, 0xf3e4fbf2u, 0x4ba00e99u,
      0x00000169u
    }}},
    {{{
      0xcdedb3d3u, 0xb0311b24u, 0xe5c3fb9du, 0x6114edd7u,
      0x1a6bb2a1u, 0x8e026437u, 0x5ecdbe72u, 0xd7cc1287u,
      0x155828e1u, 0x6f717287u, 0x5f9bf55du, 0xb83aefaau,
      0x7e0b8aceu, 0x29d8c742u, 0x64259f35u, 0x18fe72a4u,
      0x0000018au
    }}, {{
      0x2aa4375du, 0x80f7fbb6u, 0x6d0bec41u, 0x8d40b9eeu,
      0x41dbbd4bu, 0x55dd1ce0u, 0x294bc6ccu, 0xba779512u,
      0x4aa66db2u, 0x383d3a90u, 0x6ca8d701u, 0x3c461862u,
      0x19bcfc0bu, 0xf80e3b59u, 0x5f56cdc1u, 0x9b637d37u,
      0x0000015eu
    }}},
    {{{
      0x86eb01d4u, 0x743b451fu, 0x4d93f57fu, 0x639c35deu,
      0x71d15e15u, 0xab5eaac4u, 0xbe2919c6u, 0xb77bd75bu,
      0x2d2e8fa7u, 0x34b53964u, 0xc570d549u, 0x1c04b3bfu,
      0x6eaf33dcu, 0x1b776458u, 0x4df56400u, 0xbd4033b2u,
      0x00000077u
    }}, {{
      0x9d792aa8u, 0x35e3a83du, 0x7385fbe3u, 0x5eb68ea9u,
      0x91d7820fu, 0xcc3bf6b7u, 0x0b571865u, 0x539e98d0u,
      0x2fdc473eu, 0xdcc81313u, 0xb8a3eff6u, 0x52402014u,
      0x308e4885u, 0x937b43d3u, 0xbb8e7288u, 0x86d0acd5u,
      0x00000077u
    }}},
    {{{
      0xce076e91u, 0x492dc861u, 0xb5a5797au, 0x1bed06acu,
      0x10d2ef33u, 0x80254f8au, 0xd1a36b3eu, 0x97660e4fu,
      0x35aaeefeu, 0x7da6e92fu, 0x8908bde5u, 0xed651c3fu,
      0x14b0c8d7u, 0x99ed82c0u, 0x234244e8u, 0x76d6d52eu,
      0x000000bbu
    }}, {{
      0x20060e54u, 0x49ed49d7u, 0x535d381cu, 0x5daeaa77u,
      0x2f843683u, 0x027b074eu, 0x4f54941du, 0xe1c52f6cu,
      0x69be08b0u, 0xc5a91883u, 0x0fc00b32u, 0xd8e88144u,
      0x39776ce6u, 0x5c149a7fu, 0x4839d3c5u, 0x45abab75u,
      0x00000027u
    }}},
    {{{
      0x41c5ad4eu, 0xafe2c99eu, 0x04973724u, 0x91bd0f74u,
      0x7029ce18u, 0x110d3902u, 0xe4d8cd86u, 0x3139961au,
      0x650409adu, 0x2041f8f2u, 0x5c3ab7e7u, 0xf6036747u,
      0x5fc59d58u, 0x0cfae7e4u, 0xb01dc23du, 0xa2a1419du,
      0x000001a8u
    }}, {{
      0xd77152e1u, 0xe588b5f2u, 0x3d657a29u, 0x94f5e21eu,
      0xb29beaa5u, 0x91be93d9u, 0xe496f37au, 0x8cccd42cu,
      0x7cc5ffc9u, 0xbf295a89u, 0xd8e3065au, 0x3864d85eu,
      0x593cc550u, 0xe135da88u, 0xa2acff72u, 0xd2e21f06u,
      0x0000013au
    }}},
    {{{
      0xf1273222u, 0x9f12af8fu, 0xc7b0bf6du, 0x13d323a3u,
      0xa835d8eau, 0x7bbb667du, 0xb30e213cu, 0xd3145fddu,
      0x8613389cu, 0xe1d3170fu, 0x481241f8u, 0x50371764u,
      0xc2ae9dbeu, 0x537c14ddu, 0x296459c1u, 0x86813196u,
      0x00000079u
    }}, {{
      0x71b76e68u, 0xa4f4013eu, 0xf01dcba9u, 0x318662bcu,
      0x18e87f1fu, 0xd055ecb8u, 0xbcf14474u, 0xc7ccf5fau,
      0xf8a9588au, 0x3a399076u, 0xa538724bu, 0x9f386202u,
      0x1820a4ddu, 0x1580c0bbu, 0xca8fdda7u, 0xedb89086u,
      0x000000d8u
    }}},
    {{{
      0x29731427u, 0xf4abf815u, 0xf9e422c5u, 0xf5b86b12u,
      0x2197fd42u, 0x4dd1a971u, 0x6ffd80ffu, 0x0210347fu,
      0x7e375630u, 0x225cd3a0u, 0xff9516b6u, 0xc259fe53u,
      0xa689db24u, 0xc0b80110u, 0x770e1f04u, 0xc3bdceb5u,
      0x0000006eu
    }}, {{
      0xdd8c05b9u, 0x0b892f5cu, 0xbf23010cu, 0x417c1aceu,
      0xbbf7f753u, 0xe9749c6cu, 0xb33f5a06u, 0xfec2d2e4u,
      0x2fa41c6bu, 0x410230dcu, 0xa18a1416u, 0x29271068u,
      0x73b9ec29u, 0xabb9afe4u, 0x26792a47u, 0x72d9035cu,
      0x0000010eu
    }}},
    {{{
      0xfc9e23d2u, 0x28ff7be0u, 0xb863a240u, 0xf5e07fefu,
      0x67cb5b0eu, 0x1b6196e4u, 0x9ec2fbfcu, 0x30a9a36bu,
      0xdf568015u, 0x06ef3f4eu, 0xc9f5260bu, 0x729bb197u,
      0xb6041586u, 0x52b0b4feu, 0x63f199bau, 0x2651b320u,
      0x00000134u
    }}, {{
      0x05b64ea9u, 0xdcfaf43au, 0x191632e8u, 0x1db7319cu,
      0x977a9c9du, 0x3a60e8abu, 0xee3a9781u, 0x85428e55u,
      0x5b6d51c0u, 0x71c3421bu, 0x52560226u, 0x01ed9612u,
      0x90722e36u, 0x6cc1dbedu, 0xc2c70cbau, 0xfaa64f19u,
      0x0000005bu
    }}}
};


#define P521_COMB_TEETH 4
#define P521_COMB_TEETH_BITS 144
#define P521_COMB_STEPS 144

// Fixed-base multiplication with a constant schedule and table scan.
static void pt_mul_g(p521_point *out, const uint32_t scalar[18]) {
  p521_point acc;
  pt_infinity(&acc);
  for (int i = P521_COMB_STEPS - 1; i >= 0; i--) {
    unsigned index = 0;
    for (int j = 0; j < P521_COMB_TEETH; j++) {
      int bit = i + P521_COMB_TEETH_BITS * j;
      index |= ((scalar[bit >> 5] >> (bit & 31)) & 1u) << j;
    }

    p521_affine selected = P521_G_COMB[0];
    for (unsigned j = 1; j < 16; j++) {
      uint32_t mask = 0u - (uint32_t)(index == j);
      pt_affine_cmov(&selected, mask, &P521_G_COMB[j], &selected);
    }

    pt_double(&acc, &acc);
    p521_point sum;
    pt_add_mixed(&sum, &acc, &selected.x, &selected.y);
    uint32_t nonzero = 0u - (uint32_t)(index != 0);
    pt_cmov(&acc, nonzero, &sum, &acc);
  }
  *out = acc;
}

static void scalar_to_18(const fe521 *d, uint32_t out[18]) {
  memset(out, 0, sizeof(uint32_t) * 18);
  for (int i = 0; i < FE_LIMBS; i++) {
    out[i] = d->v[i];
  }
}

// Normalize eight Jacobian points with one field inversion. The prefix
// products avoid one inversion per precomputed point.
static void pt_normalize_batch(p521_affine out[8],
                               const p521_point points[8]) {
  fe521 products[8];
  fe_copy(&products[0], &points[0].z);
  for (int i = 1; i < 8; i++) {
    fe_mulmod(&products[i], &products[i - 1], &points[i].z, &P521_P);
  }
  fe521 inverse, zinv, zinv2, zinv3;
  fe_invmod(&inverse, &products[7], &P521_P);
  for (int i = 7; i >= 0; i--) {
    if (i == 0) {
      fe_copy(&zinv, &inverse);
    } else {
      fe_mulmod(&zinv, &inverse, &products[i - 1], &P521_P);
      fe_mulmod(&inverse, &inverse, &points[i].z, &P521_P);
    }
    fe_sqr(&zinv2, &zinv, &P521_P);
    fe_mulmod(&zinv3, &zinv2, &zinv, &P521_P);
    fe_mulmod(&out[i].x, &points[i].x, &zinv2, &P521_P);
    fe_mulmod(&out[i].y, &points[i].y, &zinv3, &P521_P);
  }
}

// Build {P, 3P, ..., 15P} for width-5 wNAF. Only the variable public
// point needs runtime precomputation; generator multiples are in ROM.
static void pt_make_wnaf_table(p521_affine table[8], const fe521 *x,
                               const fe521 *y) {
  p521_point odd[8], two;
  fe_copy(&odd[0].x, x);
  fe_copy(&odd[0].y, y);
  fe_one(&odd[0].z);
  pt_double(&two, &odd[0]);
  for (int i = 1; i < 8; i++) {
    pt_add(&odd[i], &odd[i - 1], &two);
  }
  pt_normalize_batch(table, odd);
}

static const p521_affine P521_G_WNAF[8] = {
    {{{
      0xc2e5bd66u, 0xf97e7e31u, 0x856a429bu, 0x3348b3c1u,
      0xa2ffa8deu, 0xfe1dc127u, 0xefe75928u, 0xa14b5e77u,
      0x6b4d3dbau, 0xf828af60u, 0x053fb521u, 0x9c648139u,
      0x2395b442u, 0x9e3ecb66u, 0x0404e9cdu, 0x858e06b7u,
      0x000000c6u
    }}, {{
      0x9fd16650u, 0x88be9476u, 0xa272c240u, 0x353c7086u,
      0x3fad0761u, 0xc550b901u, 0x5ef42640u, 0x97ee7299u,
      0x273e662cu, 0x17afbd17u, 0x579b4468u, 0x98f54449u,
      0x2c7d1bd9u, 0x5c8a5fb4u, 0x9a3bc004u, 0x39296a78u,
      0x00000118u
    }}},
    {{{
      0xde37ad7du, 0xa5919d2eu, 0x2c32ea05u, 0xaeb49086u,
      0xb59fe21bu, 0x1da6bd16u, 0x3a483205u, 0xad3f164au,
      0x2d7a8dd1u, 0xe5ad7a11u, 0x123d9ab9u, 0xb52a6e5bu,
      0xb5959479u, 0xd91d6a64u, 0xde29195du, 0x3d352443u,
      0x000001a7u
    }}, {{
      0xee86c0e5u, 0x5f588ca1u, 0x93a59042u, 0xf105c9bcu,
      0xdec3c70cu, 0x2d5aced1u, 0x8dc575b0u, 0x2e2dd4cfu,
      0xa355ceecu, 0xd2f8ab1fu, 0x2a9d0317u, 0xf1557fa8u,
      0xcab814f2u, 0x979f86c6u, 0xfa62ddd9u, 0x9b03b97du,
      0x0000013eu
    }}},
    {{{
      0xec8f3078u, 0xd5ab5096u, 0xd8931738u, 0x29d7e1e6u,
      0x137e79a3u, 0x7112feafu, 0x5e301423u, 0x383c0c6du,
      0xf177ace4u, 0xcf03dab8u, 0xb53f0d24u, 0x7a596efdu,
      0xc04eb0bfu, 0x3dbc3391u, 0x27a432c7u, 0x2bf3c529u,
      0x00000065u
    }}, {{
      0xdeb090cbu, 0x173cc3e8u, 0x7354f7f8u, 0xd1f00725u,
      0x1cf5ff79u, 0x31154021u, 0x072cf374u, 0xbb6897c9u,
      0xa0347087u, 0xedd817c9u, 0x872e0051u, 0x1cd8fe8eu,
      0x4a811291u, 0x8a2b7311u, 0x6601d6ecu, 0xe6ef1bddu,
      0x0000015bu
    }}},
    {{{
      0x2816ecd4u, 0x01cead88u, 0xfdc2619au, 0x6f953f50u,
      0xdce3bbc4u, 0xc9a6df30u, 0xbfc698d8u, 0x8c308d0au,
      0xf7114c5du, 0xf018d2c2u, 0xf5483228u, 0x5f22e0e8u,
      0x0b073a0cu, 0xeeb65fdau, 0x5b7f6346u, 0xd5d1d99du,
      0x00000056u
    }}, {{
      0x0525251bu, 0x5c6b8bc9u, 0x5ddefc7bu, 0x9e76712au,
      0x91ce1a5fu, 0x9523a345u, 0xcdec9e2bu, 0x6bd0f293u,
      0x26cbde55u, 0x71dbd98au, 0x2824f0ddu, 0xb5c582d0u,
      0x39d68478u, 0xd1d8317au, 0xaaa2a110u, 0x2d1b7d9bu,
      0x0000003du
    }}},
    {{{
      0x67cbe207u, 0x1f456279u, 0x85cd2866u, 0x4f50babdu,
      0x725a318fu, 0xf3c556dfu, 0x6134da35u, 0x7429e139u,
      0xb8c6b665u, 0x2c4ab145u, 0x98874699u, 0xed34541bu,
      0x7156d488u, 0xa2f5bf15u, 0xe1e21826u, 0x5389e359u,
      0x00000158u
    }}, {{
      0xb9ad2a4eu, 0x3aa0ea86u, 0x28880f34u, 0x736c2ae9u,
      0x4abfd87du, 0x0ff56ecfu, 0x6057ac84u, 0x0d69e575u,
      0x3ddb446eu, 0xc825ba26u, 0xee1cebb6u, 0x3088a654u,
      0x27ae938eu, 0x0b55557au, 0x8aedf39fu, 0x2e618c9au,
      0x0000002au
    }}},
    {{{
      0xda0cdb9au, 0xecc0e02du, 0xa4c9a902u, 0x015c024fu,
      0xe3191085u, 0xd19b1aebu, 0x2663da1bu, 0xf3dbc533u,
      0xf2991652u, 0x43ef2c54u, 0x7c178495u, 0xed5dc7edu,
      0x3b4315cfu, 0x6f1a3957u, 0xfdedff54u, 0x75841259u,
      0x0000008au
    }}, {{
      0xce48c808u, 0x58874f92u, 0xf4819b5du, 0xdcac80e3u,
      0x14a95336u, 0x38923319u, 0x8b42a4abu, 0x1bc8a90eu,
      0xe0b9b82bu, 0xed2e95d4u, 0x10bd0493u, 0x3add5662u,
      0x054fb229u, 0x9d0ca877u, 0xba212984u, 0xfb303fcbu,
      0x00000096u
    }}},
    {{{
      0x32fbcda7u, 0x1887848du, 0xab38eff8u, 0x4bec3b00u,
      0x9ab88ee9u, 0x3550a5e7u, 0xe03c996au, 0x32c45908u,
      0xaf5b8661u, 0x4eedd2beu, 0xe1b4c238u, 0x93f736cdu,
      0x4924861au, 0xd7865d2bu, 0xc396ad9cu, 0x3e98f984u,
      0x0000007eu
    }}, {{
      0x022a71c9u, 0x291a01fbu, 0x9117e9f7u, 0x6199eaafu,
      0x1cbfbbc3u, 0x26dfdd35u, 0x38bc763fu, 0xc1bd5d58u,
      0x5c1e212au, 0x9c7a67aeu, 0x6d5421c6u, 0xced50a38u,
      0xa3ed5a08u, 0x1a1926dau, 0x781feda9u, 0xee58eb6du,
      0x00000108u
    }}},
    {{{
      0xbcb8db55u, 0xe9afe337u, 0x1e3f92bdu, 0x9b8d9698u,
      0x8fc0331du, 0x7875bd1cu, 0xdbd00ffeu, 0xb91cce27u,
      0xdf128e11u, 0xd697b532u, 0xb40a0852u, 0xb8fbcc30u,
      0x46d4300fu, 0x41558fc5u, 0xb92465f0u, 0x6ad89abcu,
      0x0000006bu
    }}, {{
      0xa1475465u, 0x56343480u, 0x446abdd9u, 0x46fd90ccu,
      0x2c96c992u, 0x2148e223u, 0x99470a80u, 0x7e9062c8u,
      0x97485ed5u, 0x4b621069u, 0xbad20cbau, 0xdf0496a9u,
      0x33edbf63u, 0x7ce64d23u, 0x71391d6au, 0x68da2715u,
      0x000001b4u
    }}}
};


#define WNAF_DIGITS 577

static int scalar_wnaf(int8_t digits[WNAF_DIGITS],
                       const uint32_t scalar[18]) {
  uint32_t k[18];
  memcpy(k, scalar, sizeof(k));
  int pos = 0;
  for (;;) {
    uint32_t nonzero = 0;
    for (int i = 0; i < 18; i++) {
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
        // Add with carry: k[0] may be near 0xffffffff.
        uint32_t add = (uint32_t)-digit;
        for (int i = 0; i < 18 && add; i++) {
          uint64_t cur = (uint64_t)k[i] + add;
          k[i] = (uint32_t)cur;
          add = (uint32_t)(cur >> 32);
        }
      }
    }
    digits[pos++] = (int8_t)digit;
    for (int i = 0; i < 17; i++) {
      k[i] = (k[i] >> 1) | (k[i + 1] << 31);
    }
    k[17] >>= 1;
  }
  return pos;
}

static void pt_add_signed(p521_point *acc, const p521_affine *point,
                          int digit) {
  if (digit < 0) {
    fe521 negative_y;
    fe_negmod(&negative_y, &point->y, &P521_P);
    pt_add_mixed(acc, acc, &point->x, &negative_y);
  } else {
    pt_add_mixed(acc, acc, &point->x, &point->y);
  }
}

// Interleaved width-5 wNAF (Shamir's trick): one shared doubling chain
// replaces the two independent 521-bit chains used by verification.
static void pt_mul2(p521_point *out, const uint32_t scalar1[18],
                    const uint32_t scalar2[18], const fe521 *x2,
                    const fe521 *y2) {
  p521_affine table2[8];
  pt_make_wnaf_table(table2, x2, y2);
  int8_t digits1[WNAF_DIGITS], digits2[WNAF_DIGITS];
  int len1 = scalar_wnaf(digits1, scalar1);
  int len2 = scalar_wnaf(digits2, scalar2);
  int len = len1 > len2 ? len1 : len2;
  p521_point acc;
  pt_infinity(&acc);
  int started = 0;
  for (int i = len - 1; i >= 0; i--) {
    if (started) {
      pt_double(&acc, &acc);
    }
    if (i < len1 && digits1[i]) {
      int digit = digits1[i];
      pt_add_signed(&acc, &P521_G_WNAF[((digit < 0 ? -digit : digit) - 1) / 2],
                    digit);
      started = 1;
    }
    if (i < len2 && digits2[i]) {
      int digit = digits2[i];
      pt_add_signed(&acc, &table2[((digit < 0 ? -digit : digit) - 1) / 2],
                    digit);
      started = 1;
    }
  }
  *out = acc;
}

// Blind a scalar: d + r * n, as an 18-limb integer. Blinding only:
// the comb ladder and binary-GCD inversion remain variable-time.
// The 18-limb width caps r at 32 bits.
static void blind_scalar(uint32_t out[18], const fe521 *d, uint32_t r) {
  uint32_t acc[18] = {0};
  uint64_t carry = 0;
  for (int i = 0; i < FE_LIMBS; i++) {
    uint64_t cur = (uint64_t)r * P521_N.v[i] + carry;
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

static int pt_to_affine(const p521_point *pt, fe521 *x, fe521 *y) {
  uint32_t inf = fe_is_zero_mask(&pt->z);
  fe521 zinv, zinv2, zinv3;
  fe_invmod(&zinv, &pt->z, &P521_P);
  fe_sqr(&zinv2, &zinv, &P521_P);
  fe_mulmod(&zinv3, &zinv2, &zinv, &P521_P);
  fe_mulmod(x, &pt->x, &zinv2, &P521_P);
  fe_mulmod(y, &pt->y, &zinv3, &P521_P);
  fe521 zero;
  fe_zero(&zero);
  fe_cmov(x, inf, &zero, x);
  fe_cmov(y, inf, &zero, y);
  return (int)(inf & 1u);
}

// ---------------------------------------------------------------------
// Public API

static int parse_priv(const uint8_t priv[66], fe521 *d) {
  fe_from_be66(priv, d);
  if (fe_is_zero(d) || fe_cmp(d, &P521_N) >= 0) {
    return 1;
  }
  return 0;
}

int p521_derive_private_key(const uint8_t *seed, size_t seed_len,
                            const uint8_t *identity_hash, uint8_t priv[66]) {
  if (!seed || seed_len > UINT32_MAX || !identity_hash || !priv) return 1;
  static const uint8_t label[] = "nistp521-slip0013";
  for (uint32_t attempt = 0; attempt < 256; attempt++) {
    uint8_t out0[64], out1[64];
    HMAC_SHA512_CTX ctx;
    hmac_sha512_Init(&ctx, seed, (uint32_t)seed_len);
    hmac_sha512_Update(&ctx, label, sizeof(label) - 1);
    hmac_sha512_Update(&ctx, identity_hash, 32);
    uint8_t ctr[2] = {(uint8_t)attempt, 0};
    hmac_sha512_Update(&ctx, ctr, 2);
    hmac_sha512_Final(&ctx, out0);
    hmac_sha512_Init(&ctx, seed, (uint32_t)seed_len);
    hmac_sha512_Update(&ctx, label, sizeof(label) - 1);
    hmac_sha512_Update(&ctx, identity_hash, 32);
    ctr[1] = 1;
    hmac_sha512_Update(&ctx, ctr, 2);
    hmac_sha512_Final(&ctx, out1);
    memcpy(priv, out0, 64);
    memcpy(priv + 64, out1, 2);
    priv[0] &= 0x01;
    fe521 d;
    fe_from_be66(priv, &d);
    int ok = !fe_is_zero(&d) && fe_cmp(&d, &P521_N) < 0;
    memzero(&d, sizeof(d));
    memzero(out0, sizeof(out0));
    memzero(out1, sizeof(out1));
    if (ok) return 0;
  }
  return 1;
}

int p521_public_key(const uint8_t priv[66], uint8_t pub[133]) {
  fe521 d;
  if (parse_priv(priv, &d)) {
    memzero(&d, sizeof(d));
    return 1;
  }
  uint32_t blinded[18];
  blind_scalar(blinded, &d, random32());
  p521_point pt;
  pt_mul_g(&pt, blinded);
  fe521 x, y;
  if (pt_to_affine(&pt, &x, &y)) {
    memzero(&d, sizeof(d));
    memzero(blinded, sizeof(blinded));
    return 1;
  }
  pub[0] = 0x04;
  fe_to_be66(&x, pub + 1);
  fe_to_be66(&y, pub + 67);
  memzero(&d, sizeof(d));
  memzero(blinded, sizeof(blinded));
  return 0;
}

// RFC 6979 nonce generation with HMAC-SHA512.
static void rfc6979_init(const uint8_t priv[66], const uint8_t digest[64],
                         uint8_t v[64], uint8_t k[64]) {
  // h1 = bits2octets(digest) = digest mod n
  fe521 h1;
  uint8_t padded[66] = {0};
  memcpy(padded + 2, digest, 64);
  fe_from_be66(padded, &h1);
  while (fe_cmp(&h1, &P521_N) >= 0) {
    fe_sub_inplace(&h1, &P521_N);
  }
  uint8_t h1be[66];
  fe_to_be66(&h1, h1be);

  memset(v, 0x01, 64);
  memset(k, 0x00, 64);
  HMAC_SHA512_CTX ctx;
  hmac_sha512_Init(&ctx, k, 64);
  hmac_sha512_Update(&ctx, v, 64);
  uint8_t zero = 0x00;
  hmac_sha512_Update(&ctx, &zero, 1);
  hmac_sha512_Update(&ctx, priv, 66);
  hmac_sha512_Update(&ctx, h1be, 66);
  hmac_sha512_Final(&ctx, k);
  hmac_sha512_Init(&ctx, k, 64);
  hmac_sha512_Update(&ctx, v, 64);
  hmac_sha512_Final(&ctx, v);
  hmac_sha512_Init(&ctx, k, 64);
  hmac_sha512_Update(&ctx, v, 64);
  uint8_t one = 0x01;
  hmac_sha512_Update(&ctx, &one, 1);
  hmac_sha512_Update(&ctx, priv, 66);
  hmac_sha512_Update(&ctx, h1be, 66);
  hmac_sha512_Final(&ctx, k);
  hmac_sha512_Init(&ctx, k, 64);
  hmac_sha512_Update(&ctx, v, 64);
  hmac_sha512_Final(&ctx, v);
  memzero(h1be, sizeof(h1be));
}

static void rfc6979_next(uint8_t v[64], uint8_t k[64], uint8_t out[66]) {
  int filled = 0;
  while (filled < 66) {
    HMAC_SHA512_CTX ctx;
    hmac_sha512_Init(&ctx, k, 64);
    hmac_sha512_Update(&ctx, v, 64);
    hmac_sha512_Final(&ctx, v);
    int take = 66 - filled < 64 ? 66 - filled : 64;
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

int p521_sign_digest(const uint8_t priv[66], const uint8_t digest[64],
                     uint8_t sig[132]) {
  fe521 d;
  if (parse_priv(priv, &d)) {
    memzero(&d, sizeof(d));
    return 1;
  }
  fe521 z;
  uint8_t padded[66] = {0};
  memcpy(padded + 2, digest, 64);
  fe_from_be66(padded, &z);

  uint8_t v[64], k[64];
  rfc6979_init(priv, digest, v, k);
  for (;;) {
    uint8_t kbytes[66];
    rfc6979_next(v, k, kbytes);
    fe521 kk;
    fe_from_be66(kbytes, &kk);
    // bits2int: keep the leftmost 521 bits of the 528-bit prefix.
    shift_right(kk.v, FE_LIMBS, 7);
    if (!fe_is_zero(&kk) && fe_cmp(&kk, &P521_N) < 0) {
      uint32_t blinded[18];
      blind_scalar(blinded, &kk, random32());
      p521_point pt;
      pt_mul_g(&pt, blinded);
      memzero(blinded, sizeof(blinded));
      fe521 x;
      fe521 y;
      if (!pt_to_affine(&pt, &x, &y) && !fe_is_zero(&x)) {
        fe521 r, s, t, invk;
        // r = x mod n
        fe_copy(&r, &x);
        while (fe_cmp(&r, &P521_N) >= 0) {
          fe_sub_inplace(&r, &P521_N);
        }
        if (!fe_is_zero(&r)) {
          fe_invmod(&invk, &kk, &P521_N);
          fe_mulmod(&t, &r, &d, &P521_N);
          fe_addmod(&t, &t, &z, &P521_N);
          fe_mulmod(&s, &invk, &t, &P521_N);
          if (!fe_is_zero(&s)) {
            // low-s: if s > floor(n/2), replace with n - s
            fe521 half_n;
            fe_copy(&half_n, &P521_N);
            for (int i = 0; i < FE_LIMBS - 1; i++) {
              half_n.v[i] = (half_n.v[i] >> 1) | (half_n.v[i + 1] << 31);
            }
            half_n.v[FE_LIMBS - 1] >>= 1;
            if (fe_cmp(&s, &half_n) > 0) {
              fe_negmod(&s, &s, &P521_N);
            }
            fe_to_be66(&r, sig);
            fe_to_be66(&s, sig + 66);
            memzero(v, sizeof(v));
            memzero(k, sizeof(k));
            memzero(&d, sizeof(d));
            memzero(kbytes, sizeof(kbytes));
            memzero(&kk, sizeof(kk));
            memzero(&z, sizeof(z));
            memzero(padded, sizeof(padded));
            memzero(&r, sizeof(r));
            memzero(&s, sizeof(s));
            memzero(&t, sizeof(t));
            memzero(&invk, sizeof(invk));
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

int p521_sign_message(const uint8_t priv[66], const uint8_t *msg,
                      size_t msg_len, uint8_t sig[132]) {
  uint8_t digest[64];
  sha512_Raw(msg, msg_len, digest);
  int ret = p521_sign_digest(priv, digest, sig);
  memzero(digest, sizeof(digest));
  return ret;
}

int p521_verify_digest(const uint8_t pub[133], const uint8_t sig[132],
                       const uint8_t digest[64]) {
  if (pub[0] != 0x04) {
    return 1;
  }
  fe521 x, y, r, s;
  fe_from_be66(pub + 1, &x);
  fe_from_be66(pub + 67, &y);
  fe_from_be66(sig, &r);
  fe_from_be66(sig + 66, &s);
  if (fe_cmp(&x, &P521_P) >= 0 || fe_cmp(&y, &P521_P) >= 0) {
    return 1;
  }
  if (fe_is_zero(&r) || fe_cmp(&r, &P521_N) >= 0) {
    return 1;
  }
  if (fe_is_zero(&s) || fe_cmp(&s, &P521_N) >= 0) {
    return 1;
  }
  // Check point is on curve: y^2 == x^3 - 3x + b
  fe521 lhs, rhs, x2, x3, three_x;
  fe_sqr(&lhs, &y, &P521_P);
  fe_sqr(&x2, &x, &P521_P);
  fe_mulmod(&x3, &x2, &x, &P521_P);
  fe_mul_small(&three_x, &x, 3, &P521_P);
  fe_submod(&rhs, &x3, &three_x, &P521_P);
  fe_addmod(&rhs, &rhs, &P521_B, &P521_P);
  if (fe_cmp(&lhs, &rhs) != 0) {
    return 1;
  }
  fe521 z;
  uint8_t padded[66] = {0};
  memcpy(padded + 2, digest, 64);
  fe_from_be66(padded, &z);
  fe521 w, u1, u2;
  fe_invmod(&w, &s, &P521_N);
  fe_mulmod(&u1, &z, &w, &P521_N);
  fe_mulmod(&u2, &r, &w, &P521_N);
  uint32_t u1s[18], u2s[18];
  scalar_to_18(&u1, u1s);
  scalar_to_18(&u2, u2s);
  p521_point pt;
  pt_mul2(&pt, u1s, u2s, &x, &y);
  if (pt_is_infinity(&pt)) {
    return 1;
  }
  fe521 px, py;
  if (pt_to_affine(&pt, &px, &py)) {
    return 1;
  }
  while (fe_cmp(&px, &P521_N) >= 0) {
    fe_sub_inplace(&px, &P521_N);
  }
  return fe_cmp(&px, &r) == 0 ? 0 : 1;
}

int p521_ssh_sign(const uint8_t *seed, size_t seed_len,
                  const uint8_t *identity_hash, const uint8_t *msg,
                  size_t msg_len, uint8_t pub[133], uint8_t sig[132],
                  size_t *siglen) {
  if (siglen) *siglen = 0;
  uint8_t priv[66];
  if (p521_derive_private_key(seed, seed_len, identity_hash, priv)) {
    return 1;
  }
  if (p521_public_key(priv, pub)) {
    memzero(priv, sizeof(priv));
    return 1;
  }
  if (msg_len == 0) {
    // Public-key export only.
    memzero(sig, 132);
    memzero(priv, sizeof(priv));
    return 0;
  }
  uint8_t digest[64];
  sha512_Raw(msg, msg_len, digest);
  int ret = p521_sign_digest(priv, digest, sig);
  if (!ret && siglen) *siglen = 132;
  memzero(priv, sizeof(priv));
  memzero(digest, sizeof(digest));
  return ret;
}
