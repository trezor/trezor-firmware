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

// Portable C implementation for draft-ietf-sshm-composite-sigs-01.
// FIPS 204, ML-DSA-87 only. No heap. Signing is hedged:
// rho' = H(K || rnd || mu) with rnd drawn from random_buffer();
// the attempt counter advances the rejection-sampling nonce.
// Not constant-time: rejection sampling, challenge generation and
// hint handling leak timing.
#include "mldsa87_p384.h"
#include <string.h>
#include "hmac.h"
#include "memzero.h"
#include "p384.h"
#include "rand.h"
#include "sha2.h"

#define LABEL "COMPSIG-MLDSA87-ECDSA-P384-SHA512"
#define PREFIX "CompositeAlgorithmSignatures2025"
#define ML_PK 2592
#define ML_SIG 4627
#define Q 8380417u
#define G1 524288
#define G2 261888
#define BETA 120
#define REP (sizeof(PREFIX LABEL) + 64)
typedef uint32_t word;
// Keccak state in 32-bit halves: lane i is s[2*i] (lo) and s[2*i+1]
// (hi). 64-bit rotates are done as two 32-bit rotates with a carry.
typedef struct {
  uint32_t s[50];
  unsigned pos, rate;
} sponge;

static void rot64(uint32_t lo, uint32_t hi, unsigned n, uint32_t *rlo,
                  uint32_t *rhi) {
  if (n < 32) {
    *rlo = (lo << n) | (hi >> (32 - n));
    *rhi = (hi << n) | (lo >> (32 - n));
  } else if (n > 32) {
    unsigned m = n - 32;
    *rlo = (hi << m) | (lo >> (32 - m));
    *rhi = (lo << m) | (hi >> (32 - m));
  } else {
    *rlo = hi;
    *rhi = lo;
  }
}
static void permute(uint32_t s[50]) {
  static const uint32_t rc_lo[24] = {
      1,          0x8082,     0x808a,     0x80008000, 0x808b,     0x80000001,
      0x80008081, 0x8009,     0x8a,       0x88,       0x80008009, 0x8000000a,
      0x8000808b, 0x8b,       0x8089,     0x8003,     0x8002,     0x80,
      0x800a,     0x8000000a, 0x80008081, 0x8080,     0x80000001, 0x80008008};
  static const uint32_t rc_hi[24] = {
      0,          0,          0x80000000, 0x80000000, 0,          0,
      0x80000000, 0x80000000, 0,          0,          0,          0,
      0,          0x80000000, 0x80000000, 0x80000000, 0x80000000, 0x80000000,
      0,          0x80000000, 0x80000000, 0x80000000, 0,          0x80000000};
  static const uint8_t dest[24] = {10, 7,  11, 17, 18, 3,  5,  16,
                                   8,  21, 24, 4,  15, 23, 19, 13,
                                   12, 2,  20, 14, 22, 9,  6,  1};
  static const uint8_t shift[24] = {1,  3,  6,  10, 15, 21, 28, 36,
                                    45, 55, 2,  14, 27, 41, 56, 8,
                                    25, 43, 62, 18, 39, 61, 20, 44};
  uint32_t tlo[5], thi[5];
  for (int r = 0; r < 24; r++) {
    for (int i = 0; i < 5; i++) {
      tlo[i] = s[2 * i] ^ s[2 * (i + 5)] ^ s[2 * (i + 10)] ^ s[2 * (i + 15)] ^
               s[2 * (i + 20)];
      thi[i] = s[2 * i + 1] ^ s[2 * (i + 5) + 1] ^ s[2 * (i + 10) + 1] ^
               s[2 * (i + 15) + 1] ^ s[2 * (i + 20) + 1];
    }
    for (int i = 0; i < 5; i++) {
      uint32_t dlo, dhi;
      rot64(tlo[(i + 1) % 5], thi[(i + 1) % 5], 1, &dlo, &dhi);
      dlo ^= tlo[(i + 4) % 5];
      dhi ^= thi[(i + 4) % 5];
      for (int j = i; j < 25; j += 5) {
        s[2 * j] ^= dlo;
        s[2 * j + 1] ^= dhi;
      }
    }
    uint32_t xlo = s[2], xhi = s[3];
    for (int i = 0; i < 24; i++) {
      uint32_t ylo = s[2 * dest[i]], yhi = s[2 * dest[i] + 1];
      rot64(xlo, xhi, shift[i], &s[2 * dest[i]], &s[2 * dest[i] + 1]);
      xlo = ylo;
      xhi = yhi;
    }
    for (int j = 0; j < 25; j += 5) {
      for (int i = 0; i < 5; i++) {
        tlo[i] = s[2 * (j + i)];
        thi[i] = s[2 * (j + i) + 1];
      }
      for (int i = 0; i < 5; i++) {
        s[2 * (j + i)] = tlo[i] ^ (~tlo[(i + 1) % 5] & tlo[(i + 2) % 5]);
        s[2 * (j + i) + 1] = thi[i] ^ (~thi[(i + 1) % 5] & thi[(i + 2) % 5]);
      }
    }
    s[0] ^= rc_lo[r];
    s[1] ^= rc_hi[r];
  }
  memzero(tlo, sizeof(tlo));
  memzero(thi, sizeof(thi));
}
static void absorb(sponge *h, const uint8_t *p, size_t n) {
  while (n--) {
    h->s[h->pos / 4] ^= (uint32_t)*p++ << (8 * (h->pos % 4));
    if (++h->pos == h->rate) {
      permute(h->s);
      h->pos = 0;
    }
  }
}
static void start(sponge *h, unsigned rate, const uint8_t *p, size_t n) {
  memset(h, 0, sizeof(*h));
  h->rate = rate;
  absorb(h, p, n);
}
static void pad(sponge *h) {
  h->s[h->pos / 4] ^= (uint32_t)31 << (8 * (h->pos % 4));
  h->s[h->rate / 4 - 1] ^= UINT32_C(1) << 31;
  h->pos = h->rate;
}
static uint8_t next_byte(sponge *h) {
  if (h->pos == h->rate) {
    permute(h->s);
    h->pos = 0;
  }
  unsigned i = h->pos++;
  return h->s[i / 4] >> (8 * (i % 4));
}
static void finish(sponge *h, uint8_t *out, size_t n) {
  pad(h);
  while (n--) *out++ = next_byte(h);
  memzero(h, sizeof(*h));
}

// Forward NTT twiddles 1753^bitreverse8(i) * 2^32 mod Q.
static const word roots[256] = {
    4193792, 25847,   5771523, 7861508, 237124,  7602457, 7504169, 466468,
    1826347, 2353451, 8021166, 6288512, 3119733, 5495562, 3111497, 2680103,
    2725464, 1024112, 7300517, 3585928, 7830929, 7260833, 2619752, 6271868,
    6262231, 4520680, 6980856, 5102745, 1757237, 8360995, 4010497, 280005,
    2706023, 95776,   3077325, 3530437, 6718724, 4788269, 5842901, 3915439,
    4519302, 5336701, 3574422, 5512770, 3539968, 8079950, 2348700, 7841118,
    6681150, 6736599, 3505694, 4558682, 3507263, 6239768, 6779997, 3699596,
    811944,  531354,  954230,  3881043, 3900724, 5823537, 2071892, 5582638,
    4450022, 6851714, 4702672, 5339162, 6927966, 3475950, 2176455, 6795196,
    7122806, 1939314, 4296819, 7380215, 5190273, 5223087, 4747489, 126922,
    3412210, 7396998, 2147896, 2715295, 5412772, 4686924, 7969390, 5903370,
    7709315, 7151892, 8357436, 7072248, 7998430, 1349076, 1852771, 6949987,
    5037034, 264944,  508951,  3097992, 44288,   7280319, 904516,  3958618,
    4656075, 8371839, 1653064, 5130689, 2389356, 8169440, 759969,  7063561,
    189548,  4827145, 3159746, 6529015, 5971092, 8202977, 1315589, 1341330,
    1285669, 6795489, 7567685, 6940675, 5361315, 4499357, 4751448, 3839961,
    2091667, 3407706, 2316500, 3817976, 5037939, 2244091, 5933984, 4817955,
    266997,  2434439, 7144689, 3513181, 4860065, 4621053, 7183191, 5187039,
    900702,  1859098, 909542,  819034,  495491,  6767243, 8337157, 7857917,
    7725090, 5257975, 2031748, 3207046, 4823422, 7855319, 7611795, 4784579,
    342297,  286988,  5942594, 4108315, 3437287, 5038140, 1735879, 203044,
    2842341, 2691481, 5790267, 1265009, 4055324, 1247620, 2486353, 1595974,
    4613401, 1250494, 2635921, 4832145, 5386378, 1869119, 1903435, 7329447,
    7047359, 1237275, 5062207, 6950192, 7929317, 1312455, 3306115, 6417775,
    7100756, 1917081, 5834105, 7005614, 1500165, 777191,  2235880, 3406031,
    7838005, 5548557, 6709241, 6533464, 5796124, 4656147, 594136,  4603424,
    6366809, 2432395, 2454455, 8215696, 1957272, 3369112, 185531,  7173032,
    5196991, 162844,  1616392, 3014001, 810149,  1652634, 4686184, 6581310,
    5341501, 3523897, 3866901, 269760,  2213111, 7404533, 1717735, 472078,
    7953734, 1723600, 6577327, 1910376, 6712985, 7276084, 8119771, 4546524,
    5441381, 6144432, 7959518, 6094090, 183443,  7403526, 1612842, 4834730,
    7826001, 3919660, 8332111, 7018208, 3937738, 1400424, 7534263, 1976782,
};
static inline word reduce(word a) {
  word t = a - Q;
  return t + ((0u - (t >> 31)) & Q);
}
static inline word add(word a, word b) { return reduce(a + b); }
static inline word sub(word a, word b) { return reduce(a + Q - b); }
static inline word mont(word a, word b) {
  uint64_t x = (uint64_t)a * b;
  word m = (word)x * 58728449u;
  return sub((word)(x >> 32), (word)(((uint64_t)m * Q) >> 32));
}
static void ntt(word *a) {
  int k = 0;
  for (int l = 128; l; l >>= 1)
    for (int i = 0; i < 256; i += 2 * l) {
      word z = roots[++k];
      for (int j = i; j < i + l; j++) {
        word t = mont(z, a[j + l]);
        a[j + l] = sub(a[j], t);
        a[j] = add(a[j], t);
      }
    }
}
// Invert after a Montgomery pointwise product. 41978 = R^2 / 256 mod Q.
static void inverse(word *a) {
  int k = 256;
  for (int l = 1; l <= 128; l *= 2)
    for (int i = 0; i < 256; i += 2 * l) {
      word z = Q - roots[--k];
      for (int j = i; j < i + l; j++) {
        word t = a[j];
        a[j] = add(t, a[j + l]);
        a[j + l] = mont(z, sub(t, a[j + l]));
      }
    }
  for (int i = 0; i < 256; i++) a[i] = mont(a[i], 41978);
}
static void times_c(hybrid_workspace *ws, word *a) {
  ntt(a);
  for (int i = 0; i < 256; i++) a[i] = mont(a[i], ws->c[i]);
  inverse(a);
}
// Like times_c, but add the NTT-domain y before the inverse transform,
// so the caller need not regenerate y in coefficient form. inverse()
// returns Montgomery-scaled results (inverse(ntt(y)) == R*y), so y
// must be pre-scaled by R^-1: mont(y, 1) == y * R^-1 mod Q.
static void times_c_add(hybrid_workspace *ws, word *a, const word *y_ntt) {
  ntt(a);
  for (int i = 0; i < 256; i++)
    a[i] = add(mont(a[i], ws->c[i]), mont(y_ntt[i], 1));
  inverse(a);
}
// Generate A in NTT order one coefficient at a time.
static void row(hybrid_workspace *ws, const uint8_t *rho, int r) {
  sponge h;
  memset(ws->a, 0, sizeof(ws->a));
  for (int j = 0; j < 7; j++) {
    uint8_t ij[2] = {j, r};
    start(&h, 168, rho, 32);
    absorb(&h, ij, 2);
    pad(&h);
    for (int i = 0; i < 256;) {
      word x = next_byte(&h);
      x |= (word)next_byte(&h) << 8;
      x |= (word)(next_byte(&h) & 127) << 16;
      if (x < Q) {
        ws->a[i] = add(ws->a[i], mont(x, ws->v[j][i]));
        i++;
      }
    }
  }
  inverse(ws->a);
}
static void small(word *a, const uint8_t *seed, int j) {
  sponge h;
  uint8_t tag[2] = {j, 0};
  start(&h, 136, seed, 64);
  absorb(&h, tag, 2);
  pad(&h);
  for (int i = 0; i < 256;) {
    unsigned x = next_byte(&h);
    for (int k = 0; k < 2 && i < 256; k++, x >>= 4)
      if ((x & 15) < 15) a[i++] = sub(2, (x & 15) % 5);
  }
  memzero(&h, sizeof(h));
}
static void mask_poly(word *a, const uint8_t *seed, unsigned j) {
  sponge h;
  uint8_t tag[2] = {j, j >> 8};
  start(&h, 136, seed, 64);
  absorb(&h, tag, 2);
  pad(&h);
  word acc = 0;
  int bits = 0;
  for (int i = 0; i < 256; i++) {
    while (bits < 20) {
      acc |= (word)next_byte(&h) << bits;
      bits += 8;
    }
    a[i] = sub(G1, acc & 0xfffff);
    acc >>= 20;
    bits -= 20;
  }
  memzero(&h, sizeof(h));
}
static void challenge(word *a, const uint8_t *hash) {
  sponge h;
  uint8_t signs[8];
  start(&h, 136, hash, 64);
  pad(&h);
  for (int i = 0; i < 8; i++) signs[i] = next_byte(&h);
  memset(a, 0, 256 * sizeof(word));
  for (int i = 196; i < 256; i++) {
    int b;
    do {
      b = next_byte(&h);
    } while (b > i);
    a[i] = a[b];
    int j = i - 196;
    a[b] = ((signs[j / 8] >> (j % 8)) & 1) ? Q - 1 : 1;
  }
  ntt(a);
}
static void pack(uint8_t *p, const word *a, int width) {
  word acc = 0;
  int bits = 0;
  for (int i = 0; i < 256; i++) {
    acc |= a[i] << bits;
    bits += width;
    while (bits >= 8) {
      *p++ = acc;
      acc >>= 8;
      bits -= 8;
    }
  }
}
static void unpack(word *a, const uint8_t *p, int width) {
  word acc = 0;
  int bits = 0;
  for (int i = 0; i < 256; i++) {
    while (bits < width) {
      acc |= (word)*p++ << bits;
      bits += 8;
    }
    a[i] = acc & ((1u << width) - 1);
    acc >>= width;
    bits -= width;
  }
}
static int32_t centered(word x) {
  return (int32_t)x - (int32_t)(Q * (x > Q / 2));
}
static word high(word x) { return ((x + G2 - 1) / (2 * G2)) & 15; }
static int outside(word x, word bound) {
  return (x >= bound) & (x <= Q - bound);
}

// Expanded seed layout is rho || rho' || K. Keep t0 packed and
// regenerate small secrets as needed instead of storing an expanded key.
// The heavy helpers below are noinline: on the Trezor One only ~3.8 KB
// of stack remains after the static workspace and the 8 KB response
// buffer, and inlining them into one frame overflows it.
static void __attribute__((noinline)) keygen(hybrid_workspace *ws,
                                             const uint8_t *seed,
                                             uint8_t expanded[128],
                                             uint8_t *pk) {
  sponge h;
  const uint8_t params[2] = {8, 7};
  start(&h, 136, seed, 32);
  absorb(&h, params, 2);
  finish(&h, expanded, 128);
  memcpy(pk, expanded, 32);
  for (int j = 0; j < 7; j++) {
    small(ws->v[j], expanded + 32, j);
    ntt(ws->v[j]);
  }
  for (int j = 0; j < 8; j++) {
    row(ws, expanded, j);
    small(ws->b, expanded + 32, 7 + j);
    for (int i = 0; i < 256; i++) {
      word t = add(ws->a[i], ws->b[i]);
      ws->a[i] = (t + 4095) >> 13;
      ws->b[i] = 4096 + (ws->a[i] << 13) - t;
    }
    pack(pk + 32 + 320 * j, ws->a, 10);
    pack(ws->t0[j], ws->b, 13);
  }
}
static void mu_hash(uint8_t mu[64], const uint8_t *pk, const uint8_t *rep) {
  sponge h;
  const uint8_t domain[2] = {0, sizeof(LABEL) - 1};
  start(&h, 136, pk, ML_PK);
  finish(&h, mu, 64);
  start(&h, 136, mu, 64);
  absorb(&h, domain, 2);
  absorb(&h, (const uint8_t *)LABEL, sizeof(LABEL) - 1);
  absorb(&h, rep, REP);
  finish(&h, mu, 64);
}
static void absorb_high(sponge *h, const word *a) {
  if (h->pos % 4) {
    uint8_t buf[128];
    for (int i = 0; i < 128; i++) buf[i] = a[2 * i] | (a[2 * i + 1] << 4);
    absorb(h, buf, 128);
    return;
  }
  // Four hi-nibbles per word; pos stays a multiple of 4.
  for (int i = 0; i < 128; i += 4) {
    uint32_t w = (a[2 * i] | (a[2 * i + 1] << 4)) |
                 ((a[2 * (i + 1)] | (a[2 * (i + 1) + 1] << 4)) << 8) |
                 ((a[2 * (i + 2)] | (a[2 * (i + 2) + 1] << 4)) << 16) |
                 ((a[2 * (i + 3)] | (a[2 * (i + 3) + 1] << 4)) << 24);
    h->s[h->pos / 4] ^= w;
    if ((h->pos += 4) == h->rate) {
      permute(h->s);
      h->pos = 0;
    }
  }
}
static int __attribute__((noinline)) attempt(hybrid_workspace *ws,
                                             const uint8_t *expanded,
                                             const uint8_t *mask,
                                             const uint8_t *mu, unsigned nonce,
                                             uint8_t *sig) {
  sponge h;
  for (int j = 0; j < 7; j++) {
    mask_poly(ws->v[j], mask, nonce + j);
    ntt(ws->v[j]);
  }
  start(&h, 136, mu, 64);
  for (int j = 0; j < 8; j++) {
    row(ws, expanded, j);
    for (int i = 0; i < 256; i++) {
      ws->w[j][i] = ws->a[i];
      ws->a[i] = high(ws->a[i]);
    }
    absorb_high(&h, ws->a);
  }
  finish(&h, sig, 64);
  challenge(ws->c, sig);
  for (int j = 0; j < 7; j++) {
    small(ws->a, expanded + 32, j);
    // ws->v[j] still holds NTT(y_j) from the first loop.
    times_c_add(ws, ws->a, ws->v[j]);
    unsigned reject = 0;
    for (int i = 0; i < 256; i++) {
      reject |= outside(ws->a[i], G1 - BETA);
      ws->a[i] = (word)(G1 - centered(ws->a[i]));
    }
    if (reject) return 1;
    pack(sig + 64 + j * 640, ws->a, 20);
  }
  uint8_t *hint = sig + 64 + 7 * 640;
  memset(hint, 0, 83);
  unsigned count = 0;
  for (int j = 0; j < 8; j++) {
    small(ws->a, expanded + 32, j + 7);
    times_c(ws, ws->a);
    unpack(ws->b, ws->t0[j], 13);
    for (int i = 0; i < 256; i++) ws->b[i] = sub(4096, ws->b[i]);
    times_c(ws, ws->b);
    unsigned reject = 0;
    for (int i = 0; i < 256; i++) {
      word r = sub(ws->w[j][i], ws->a[i]);
      word lo = sub(r, high(r) * (2 * G2));
      reject |= outside(lo, G2 - BETA) | outside(ws->b[i], G2);
      ws->a[i] = r;
    }
    if (reject) return 1;
    for (int i = 0; i < 256; i++) {
      word r = ws->a[i];
      if (high(add(r, ws->b[i])) != high(r)) {
        if (count == 75) return 1;
        hint[count++] = i;
      }
    }
    hint[75 + j] = count;
  }
  return 0;
}
// Hedged FIPS 204 signing: rho' = H(K || rnd || mu) with rnd
// drawn from random_buffer(). Rejection attempts advance the
// kappa counter in ml_sign(), not this seed. noinline keeps the
// sponge frame out of the retry loop.
static void __attribute__((noinline)) derive_mask(uint8_t mask[64],
                                                  const uint8_t *expanded,
                                                  const uint8_t *mu) {
  uint8_t rnd[32];
  random_buffer(rnd, sizeof(rnd));
  sponge h;
  start(&h, 136, expanded + 96, 32);
  absorb(&h, rnd, 32);
  absorb(&h, mu, 64);
  finish(&h, mask, 64);
  memzero(rnd, sizeof(rnd));
}
static int __attribute__((noinline)) ml_sign(hybrid_workspace *ws,
                                             const uint8_t *expanded,
                                             const uint8_t *pk,
                                             const uint8_t *rep, uint8_t *sig) {
  uint8_t mu[64], mask[64];
  mu_hash(mu, pk, rep);
  derive_mask(mask, expanded, mu);
  int status = 1;
  for (unsigned nonce = 0; nonce <= 65535 - 6; nonce += 7) {
    status = attempt(ws, expanded, mask, mu, nonce, sig);
    if (!status) break;
  }
  memzero(mask, sizeof(mask));
  memzero(mu, sizeof(mu));
  return status;
}
static int ml_verify(hybrid_workspace *ws, const uint8_t *pk,
                     const uint8_t *rep, const uint8_t *sig) {
  sponge h;
  uint8_t hash[64];
  const uint8_t *hint = sig + 64 + 7 * 640;
  for (int j = 0; j < 7; j++) {
    unpack(ws->v[j], sig + 64 + 640 * j, 20);
    for (int i = 0; i < 256; i++) {
      word z = sub(G1, ws->v[j][i]);
      if (outside(z, G1 - BETA)) return 1;
      ws->v[j][i] = z;
    }
    ntt(ws->v[j]);
  }
  challenge(ws->c, sig);
  mu_hash(hash, pk, rep);
  start(&h, 136, hash, 64);
  int pos = 0;
  for (int j = 0; j < 8; j++) {
    int end = hint[75 + j];
    if (end < pos || end > 75) return 1;
    row(ws, pk, j);
    unpack(ws->b, pk + 32 + 320 * j, 10);
    for (int i = 0; i < 256; i++) ws->b[i] <<= 13;
    times_c(ws, ws->b);
    for (int i = 0; i < 256; i++) {
      word r = sub(ws->a[i], ws->b[i]);
      word hi = high(r);
      if (pos < end && hint[pos] == i) {
        int32_t lo = centered(sub(r, hi * (2 * G2)));
        hi = (hi + (lo > 0 ? 1 : 15)) & 15;
        pos++;
      }
      ws->a[i] = hi;
    }
    if (pos != end) return 1;
    absorb_high(&h, ws->a);
  }
  while (pos < 75)
    if (hint[pos++]) return 1;
  finish(&h, hash, 64);
  return memcmp(hash, sig, 64) != 0;
}

// SSH serialization. The only variable fields are the two positive mpints.
static void put32(uint8_t *p, word x) {
  p[0] = x >> 24;
  p[1] = x >> 16;
  p[2] = x >> 8;
  p[3] = x;
}
static word get32(const uint8_t *p) {
  return ((word)p[0] << 24) | ((word)p[1] << 16) | ((word)p[2] << 8) | p[3];
}
static void header(uint8_t *p, size_t n) {
  put32(p, 16);
  memcpy(p + 4, HYBRID_NAME, 16);
  put32(p + 20, n - 24);
}
static int bad_header(const uint8_t *p, size_t n) {
  return get32(p) != 16 || memcmp(p + 4, HYBRID_NAME, 16) ||
         get32(p + 20) != n - 24;
}
static size_t encode(uint8_t *p, const uint8_t *x) {
  size_t n = 48;
  while (n && !*x) {
    x++;
    n--;
  }
  unsigned padbyte = n && (*x & 128);
  put32(p, n + padbyte);
  if (padbyte) p[4] = 0;
  memcpy(p + 4 + padbyte, x, n);
  return 4 + n + padbyte;
}
static size_t decode(uint8_t *x, const uint8_t *p, size_t size) {
  if (size < 5) return 0;
  word n = get32(p);
  if (!n || n > 49 || n > size - 4 || (p[4] & 128)) return 0;
  unsigned skip = p[4] == 0;
  if (skip && (n < 2 || !(p[5] & 128))) return 0;
  if (n - skip > 48) return 0;
  memset(x, 0, 48);
  memcpy(x + 48 - (n - skip), p + 4 + skip, n - skip);
  return 4 + n;
}
static void representative(uint8_t *out, const uint8_t *msg, size_t n) {
  // The terminating zero encodes the length of the empty SSH context.
  memcpy(out, PREFIX LABEL, sizeof(PREFIX LABEL));
  sha512_Raw(msg ? msg : (const uint8_t *)"", n, out + sizeof(PREFIX LABEL));
}
int __attribute__((noinline)) hybrid_create(hybrid_workspace *ws,
                                            const uint8_t secret[80],
                                            const uint8_t *msg, size_t n,
                                            uint8_t pub[HYBRID_PUBLIC],
                                            uint8_t *sig, size_t *siglen) {
  uint8_t expanded[128], rep[REP], rs[96];
  int rc = 1;
  if (siglen) *siglen = 0;
  if (!ws || !secret || !pub || (!msg && n) || (sig && !siglen)) return 1;
  header(pub, HYBRID_PUBLIC);
  put32(pub + 24 + ML_PK, 97);
  if (p384_public_key(secret + 32, pub + 28 + ML_PK)) goto done;
  keygen(ws, secret, expanded, pub + 24);
  if (sig) {
    representative(rep, msg, n);
    if (p384_sign_message(secret + 32, rep, REP, rs)) goto done;
    if (ml_sign(ws, expanded, pub + 24, rep, sig + 24)) goto done;
    size_t off = 24 + ML_SIG;
    off += encode(sig + off, rs);
    off += encode(sig + off, rs + 48);
    header(sig, off);
    *siglen = off;
  }
  rc = 0;
done:
  memzero(expanded, sizeof(expanded));
  memzero(rs, sizeof(rs));
  memzero(ws, sizeof(*ws));
  if (rc) {
    memzero(pub, HYBRID_PUBLIC);
    if (sig) memzero(sig, HYBRID_SIGNATURE_MAX);
  }
  return rc;
}
int hybrid_verify(hybrid_workspace *ws, const uint8_t *pub, size_t plen,
                  const uint8_t *msg, size_t n, const uint8_t *sig,
                  size_t slen) {
  uint8_t rs[96], rep[REP], digest[48];
  if (!ws || !pub || !sig || (!msg && n) || plen != HYBRID_PUBLIC ||
      slen < 24 + ML_SIG + 10 || slen > HYBRID_SIGNATURE_MAX ||
      bad_header(pub, plen) || bad_header(sig, slen) ||
      get32(pub + 24 + ML_PK) != 97)
    return 1;
  size_t off = 24 + ML_SIG;
  for (int i = 0; i < 2; i++) {
    size_t used = decode(rs + 48 * i, sig + off, slen - off);
    if (!used) return 1;
    off += used;
  }
  if (off != slen) return 1;
  representative(rep, msg, n);
  sha384_Raw(rep, REP, digest);
  if (p384_verify_digest(pub + 28 + ML_PK, rs, digest)) return 1;
  int rc = ml_verify(ws, pub + 24, rep, sig + 24);
  memzero(ws, sizeof(*ws));
  return rc;
}
// noinline: root and the HMAC context die before hybrid_create(), but
// their frame slots would otherwise live through the whole sign.
static int __attribute__((noinline)) derive_secret(
    const uint8_t *seed, size_t seed_len, const uint8_t identity_hash[32],
    uint8_t secret[80]) {
  static const uint8_t domain[] = HYBRID_NAME "/identity/v1";
  uint8_t root[64];
  HMAC_SHA512_CTX h;
  hmac_sha512_Init(&h, seed, (uint32_t)seed_len);
  hmac_sha512_Update(&h, domain, sizeof(domain) - 1);
  hmac_sha512_Update(&h, identity_hash, 32);
  hmac_sha512_Final(&h, root);
  memzero(&h, sizeof(h));
  memcpy(secret, root, 32);
  int rc = p384_derive_private_key(root + 32, 32, identity_hash, secret + 32);
  memzero(root, sizeof(root));
  return rc;
}
int mldsa87_p384_ssh_sign(hybrid_workspace *ws, const uint8_t *seed,
                          size_t seed_len, const uint8_t identity_hash[32],
                          const uint8_t *msg, size_t n,
                          uint8_t pub[HYBRID_PUBLIC], uint8_t *sig,
                          size_t *siglen) {
  uint8_t secret[80];
  if (siglen) *siglen = 0;
  if (!ws || !seed || seed_len < 32 || seed_len > UINT32_MAX ||
      !identity_hash || !pub || (n && (!msg || !sig || !siglen)))
    return 1;
  int rc = derive_secret(seed, seed_len, identity_hash, secret);
  if (!rc) rc = hybrid_create(ws, secret, msg, n, pub, n ? sig : NULL, siglen);
  memzero(secret, sizeof(secret));
  return rc;
}
