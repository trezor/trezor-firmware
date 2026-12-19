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

// sha2-hw-reseed: SLH-DSA-SHA2 on the STM32U5 HASH peripheral, secure world
// only (one call per hash across the boundary would be prohibitive). The
// peripheral cannot load a midstate, so each digest re-sends the 64-byte
// seed block (PK.seed, zero padded), as ST documents its use. Register
// sequences after cepetr/slh-dsa-hw-sha.
//
// Fast (SLH_SMALL = 0): built at -O2 (build.rs), with the FORS tree walk
// here. Small: built at -Os; the core walks FORS trees through fors_leaf.

#if defined(SECURE_MODE) || defined(SLH_HW_MOCK)

#ifdef SLH_HW_MOCK
#include "slh_hw_mock.h"  // host tests: a model behind the same accessors
#else
#include <trezor_bsp.h>
#include <trezor_rtl.h>
#endif

#include <sec/slh_hash.h>

#include "memzero.h"

#if SLH_HASH_SHA2_HW

#define CR_SHA256_BYTES (HASH_CR_ALGO_0 | HASH_CR_ALGO_1 | HASH_CR_DATATYPE_1)
#define CSR_WORDS 38
#define INLINE static inline __attribute__((always_inline))

// n other than 16 (Bonsai, leanSPHINCS) only where the profile allows it.
#define HW_ANY_N (SLH_MAX_N != 16)
#define HW_FORS_TREE (!SLH_SMALL)
// The n = 16 WOTS key keeps a frame for 35 chains even where the profile
// allows more: a larger frame costs n = 16 up to 0.4% (measured).
#define WOTS16_LEN ((HW_ANY_N && SLH_MAX_WOTS_LEN > 35) ? 35 : SLH_MAX_WOTS_LEN)

// ---------------------------------------------------------------------------
// Peripheral access
// ---------------------------------------------------------------------------

#ifndef SLH_HW_MOCK
INLINE void hw_din(uint32_t w) { HASH->DIN = w; }
// Configuration and INIT in one write, as ST's HAL starts a hash.
INLINE void hw_init(void) { HASH->CR = CR_SHA256_BYTES | HASH_CR_INIT; }
// Valid bits of the last word, then DCAL; written, never read back.
INLINE void hw_dcal(uint32_t nblw_bits) {
  HASH->STR = nblw_bits << HASH_STR_NBLW_Pos;
  HASH->STR = (nblw_bits << HASH_STR_NBLW_Pos) | HASH_STR_DCAL;
}
INLINE uint32_t hw_hr(int i) { return HASH->HR[i]; }
INLINE bool hw_flag(uint32_t flag) { return __HAL_HASH_GET_FLAG(flag); }
INLINE uint32_t hw_csr_read(int i) { return HASH->CSR[i]; }
INLINE void hw_csr_write(int i, uint32_t w) { HASH->CSR[i] = w; }
INLINE void hw_clock_enable(void) { __HAL_RCC_HASH_CLK_ENABLE(); }
#endif

// Crypto code builds with -ffreestanding: a constant-size __builtin_memcpy
// is one load or store, plain memcpy an out-of-line call.
INLINE uint32_t load_le32(const uint8_t *p) {
  uint32_t w;
  __builtin_memcpy(&w, p, 4);
  return w;
}

INLINE void store_le32(uint8_t *p, uint32_t w) { __builtin_memcpy(p, &w, 4); }

INLINE void wait_flag(uint32_t flag) {
  while (!hw_flag(flag)) {
  }
}

// len bytes as little-endian words (the peripheral swaps bytes itself).
static void write_words(const uint8_t *in, size_t len) {
  size_t i = 0;
  for (; i + 4 <= len; i += 4) {
    hw_din(load_le32(in + i));
  }
  if (i < len) {
    uint32_t w = 0;
    for (size_t j = 0; i + j < len; j++) {
      w |= (uint32_t)in[i + j] << (8 * j);
    }
    hw_din(w);
  }
}

#ifndef SLH_HW_MOCK
#define SEED_PAIR(off)               \
  "ldrd %[a], %[b], [%[src], #" #off \
  "]\n"                              \
  "str %[a], [%[din]]\n"             \
  "str %[b], [%[din]]\n"
#define ZERO4            \
  "str %[a], [%[din]]\n" \
  "str %[a], [%[din]]\n" \
  "str %[a], [%[din]]\n" \
  "str %[a], [%[din]]\n"
#endif

// Starts a digest: the seed block and data word w0. The peripheral takes
// a block only once the next word arrives, so wait for room after w0.
INLINE void begin(const slh_hash_ctx *hc, uint32_t w0) {
  hw_init();
  for (int i = 0; i < 16; i++) hw_din(hc->pre.hw_block[i]);
  hw_din(w0);
  wait_flag(HASH_FLAG_DINIS);
}

// The same for the hot digests (chains, FORS leaves, tree nodes), the seed
// block as inline assembly: in C, GCC reloads the loop-invariant block word
// by word from a stack copy. n16: PK.seed is four words and the rest
// zeros, written from a register.
INLINE void begin_hot(const uint32_t block[16], bool n16, uint32_t w0) {
  hw_init();
#ifdef SLH_HW_MOCK
  for (int i = 0; i < 16; i++) hw_din(n16 && i >= 4 ? 0 : block[i]);
#else
  volatile uint32_t *din = &HASH->DIN;
  uint32_t a, b;
  if (n16) {
    __asm volatile(SEED_PAIR(0) SEED_PAIR(8) "mov %[a], #0\n" ZERO4 ZERO4 ZERO4
                   : [a] "=&r"(a), [b] "=&r"(b)
                   : [src] "r"(block), [din] "r"(din)
                   : "memory");
  } else {
    __asm volatile(SEED_PAIR(0) SEED_PAIR(8) SEED_PAIR(16) SEED_PAIR(24)
                       SEED_PAIR(32) SEED_PAIR(40) SEED_PAIR(48) SEED_PAIR(56)
                   : [a] "=&r"(a), [b] "=&r"(b)
                   : [src] "r"(block), [din] "r"(din)
                   : "memory");
  }
#endif
  hw_din(w0);
  wait_flag(HASH_FLAG_DINIS);
}

// Cost-model counters (slh_prim_calls): `digests` digests of `len` data
// bytes after the seed block. Once per call or chain, not per digest.
INLINE void count(uint32_t digests, size_t len) {
  slh_prim_calls[0] += digests;
  slh_prim_calls[1] += digests * ((uint32_t)((len + 9 + 63) / 64) - 1);
  if (16 + len + 9 <= 64) slh_prim_calls[2] += digests;
}

// Ends a digest of len data bytes and reads nw words of it, each the
// little-endian load of its output bytes.
INLINE void finish(size_t len, uint32_t *d, size_t nw) {
  hw_dcal(8 * (len % 4));
  wait_flag(HASH_FLAG_DCIS);
  for (size_t i = 0; i < nw; i++) {
    d[i] = __REV(hw_hr(i));  // nw <= 5: HR0..HR4 (max_n = 20)
  }
}

INLINE void store_digest(uint8_t *out, const uint32_t *d, size_t n) {
  size_t i = 0;
  for (; i + 4 <= n; i += 4) {
    store_le32(out + i, d[i / 4]);
  }
  for (; i < n; i++) {
    out[i] = (uint8_t)(d[i / 4] >> (8 * (i % 4)));
  }
}

INLINE void adrs_words(const slh_adrs *a, uint32_t aw[6]) {
  for (int i = 0; i < 6; i++) aw[i] = load_le32(a->b + 4 * i);
}

// Tree height in ADRSc bytes 14..17 (top of word 3, bottom of word 4).
INLINE void adrs_words_height(uint32_t aw[6], uint32_t z) {
  aw[3] =
      (aw[3] & 0xffff) | ((z >> 24) & 0xff) << 16 | ((z >> 16) & 0xff) << 24;
  aw[4] = (aw[4] & 0xffff0000u) | ((z >> 8) & 0xff) | (z & 0xff) << 8;
}

INLINE void store_words(uint8_t *out, const uint32_t *w, size_t nw) {
  for (size_t i = 0; i < nw; i++) store_le32(out + 4 * i, w[i]);
}

// ADRSc is 22 bytes, so the data after it starts two bytes into a word:
// each data word is split across two writes, and the message ends with a
// half word. ADRSc words 1..5 and the words x, after begin() took word 0.
INLINE void write_adrs_after(const uint32_t aw[6], const uint32_t *x,
                             size_t xw) {
  hw_din(aw[1]);
  hw_din(aw[2]);
  hw_din(aw[3]);
  hw_din(aw[4]);
  uint32_t carry = aw[5] & 0xffff;
  for (size_t i = 0; i < xw; i++) {
    hw_din(carry | (x[i] << 16));
    carry = x[i] >> 16;
  }
  hw_din(carry);
}

// ---------------------------------------------------------------------------
// thash and the T stream
// ---------------------------------------------------------------------------

static void t_begin(slh_stream *st, const slh_hash_ctx *hc,
                    const slh_adrs *adrs);
static void t_absorb(slh_stream *st, const uint8_t *in, size_t inlen);
static void t_finish(slh_stream *st, uint8_t *out);

static void seed(slh_hash_ctx *hc) {
  hw_clock_enable();
  uint8_t block[64] = {0};
  memcpy(block, hc->pk_seed, hc->n);
  memcpy(hc->pre.hw_block, block, sizeof(block));
}

// ADRSc || in of whole words, straight to the engine (every F, H and PRF of
// the parameter sets); anything else through the stream.
static void thash(const slh_hash_ctx *hc, uint8_t *out, const slh_adrs *adrs,
                  const uint8_t *in, size_t inlen) {
  if (adrs->len != SLH_ADRS_COMPRESSED || inlen % 4 != 0 ||
      inlen > 2 * SLH_MAX_N) {
    slh_stream st;
    t_begin(&st, hc, adrs);
    t_absorb(&st, in, inlen);
    t_finish(&st, out);
    return;
  }
  uint32_t aw[6];
  adrs_words(adrs, aw);
  SLH_UNINIT uint32_t x[2 * SLH_MAX_N / 4];
  size_t xw = inlen / 4;
  for (size_t i = 0; i < xw; i++) {
    x[i] = load_le32(in + 4 * i);
  }
  begin(hc, aw[0]);
  write_adrs_after(aw, x, xw);
  SLH_UNINIT uint32_t d[(SLH_MAX_N + 3) / 4];
  count(1, SLH_ADRS_COMPRESSED + inlen);
  finish(SLH_ADRS_COMPRESSED + inlen, d, (hc->n + 3) / 4);
  store_digest(out, d, hc->n);
}

// The stream writes the seed block plus one word first, then 64-byte
// groups, so one word always stays queued. F calls run between groups
// (T_len absorbs chain ends as they are computed), so the engine is
// suspended into st->u.hw after each group.
static void suspend(slh_hw_state *s) {
  while (hw_flag(HASH_FLAG_BUSY)) {
  }
  wait_flag(HASH_FLAG_DINIS);
  for (int i = 0; i < CSR_WORDS; i++) {
    s->csr[i] = hw_csr_read(i);
  }
}

// Before the first group: a fresh start (begin(), which must not wait for
// DINIS before the next word). Afterwards the saved context.
static void resume(const slh_stream *st) {
  const slh_hw_state *s = &st->u.hw;
  if (!s->started) {
    hw_init();
    for (int i = 0; i < 16; i++) hw_din(st->hc->pre.hw_block[i]);
    return;
  }
  hw_init();
  for (int i = 0; i < CSR_WORDS; i++) {
    hw_csr_write(i, s->csr[i]);
  }
  wait_flag(HASH_FLAG_DINIS);
}

static void t_absorb(slh_stream *st, const uint8_t *in, size_t inlen) {
  slh_hw_state *s = &st->u.hw;
  while (inlen > 0) {
    size_t cap = s->started ? 64 : 4;
    size_t take = cap - s->pending < inlen ? cap - s->pending : inlen;
    __builtin_memcpy(s->buf + s->pending, in, take);
    s->pending += take;
    in += take;
    inlen -= take;
    if (s->pending == cap) {
      if (s->started) {
        resume(st);
        slh_prim_calls[1]++;
        write_words(s->buf, cap);
      } else {
        begin(st->hc, load_le32(s->buf));
      }
      suspend(s);
      s->started = true;
      s->pending = 0;
    }
  }
}

static void t_begin(slh_stream *st, const slh_hash_ctx *hc,
                    const slh_adrs *adrs) {
  st->hc = hc;
  st->u.hw.pending = 0;
  st->u.hw.started = false;
  t_absorb(st, adrs->b, adrs->len);
}

// All writes so far are whole words: the last word's valid bits depend
// only on the pending bytes.
static void t_finish(slh_stream *st, uint8_t *out) {
  slh_hw_state *s = &st->u.hw;
  resume(st);
  write_words(s->buf, s->pending);
  uint32_t d[(SLH_MAX_N + 3) / 4];
  finish(s->pending, d, (st->hc->n + 3) / 4);
  slh_prim_calls[0]++;  // the 64-byte groups are counted in t_absorb
  slh_prim_calls[1] += (uint32_t)((s->pending + 9 + 63) / 64) - 1;
  store_digest(out, d, st->hc->n);
}

// SHA-256 of the seed block || ADRSc || xw words, of any length: waits for
// room after the first data word and after every 16 more.
static void hash_long(const slh_hash_ctx *hc, const uint32_t aw[6],
                      const uint32_t *x, size_t xw, uint32_t *d, size_t nw) {
  begin(hc, aw[0]);
  uint32_t k = 1;  // the first word, taken by begin()
#define PUT(w)                                       \
  do {                                               \
    hw_din(w);                                       \
    if ((++k & 15) == 1) wait_flag(HASH_FLAG_DINIS); \
  } while (0)
  PUT(aw[1]);
  PUT(aw[2]);
  PUT(aw[3]);
  PUT(aw[4]);
  uint32_t carry = aw[5] & 0xffff;
  for (size_t i = 0; i < xw; i++) {
    PUT(carry | (x[i] << 16));
    carry = x[i] >> 16;
  }
  PUT(carry);
#undef PUT
  count(1, SLH_ADRS_COMPRESSED + 4 * xw);
  finish(SLH_ADRS_COMPRESSED + 4 * xw, d, nw);
}

// ---------------------------------------------------------------------------
// n = 16 digests: the value in scalars (v0..v3), so the compiler keeps it
// in registers across the engine runs. One copy each (not inlined): the
// slots share them. They take the seed block, not the hash context: with
// the context, the loop runs out of registers and reloads the DIN address
// and the first ADRS word every digest (2.6% of a signature, measured).
// ---------------------------------------------------------------------------

// Seed block, ADRSc words 0..4 with the hash address rh (big-endian) in the
// top half of word 4; the data then starts with rh's bottom half.
INLINE void begin16(const uint32_t seed[16], const uint32_t aw[6],
                    uint32_t rh) {
  begin_hot(seed, true, aw[0]);
  hw_din(aw[1]);
  hw_din(aw[2]);
  hw_din(aw[3]);
  hw_din((aw[4] & 0xffff) | rh << 16);
}

#define FINISH16(v0, v1, v2, v3) \
  do {                           \
    hw_dcal(16);                 \
    wait_flag(HASH_FLAG_DCIS);   \
    v0 = __REV(hw_hr(0));        \
    v1 = __REV(hw_hr(1));        \
    v2 = __REV(hw_hr(2));        \
    v3 = __REV(hw_hr(3));        \
  } while (0)

// F or PRF of the 16-byte value v0..v3, in place.
#define DIGEST16(seed, aw, rh, v0, v1, v2, v3) \
  do {                                         \
    begin16(seed, aw, rh);                     \
    hw_din(rh >> 16 | v0 << 16);               \
    hw_din(v0 >> 16 | v1 << 16);               \
    hw_din(v1 >> 16 | v2 << 16);               \
    hw_din(v2 >> 16 | v3 << 16);               \
    hw_din(v3 >> 16);                          \
    FINISH16(v0, v1, v2, v3);                  \
  } while (0)

__attribute__((noinline)) static void chain16(const uint32_t seed[16],
                                              uint32_t d[4],
                                              const uint32_t aw[6], uint32_t h,
                                              uint32_t steps) {
  uint32_t v0 = d[0], v1 = d[1], v2 = d[2], v3 = d[3];
  for (uint32_t end = h + steps; h != end; h++) {
    uint32_t rh = __REV(h);
    DIGEST16(seed, aw, rh, v0, v1, v2, v3);
  }
  d[0] = v0;
  d[1] = v1;
  d[2] = v2;
  d[3] = v3;
}

// F(PRF(SK.seed)) at FORS index idx.
__attribute__((noinline)) static void fors_leaf16(
    const uint32_t seed[16], uint32_t out[4], const uint32_t prf_aw[6],
    const uint32_t leaf_aw[6], const uint32_t sk[4], uint32_t idx) {
  uint32_t v0 = sk[0], v1 = sk[1], v2 = sk[2], v3 = sk[3];
  uint32_t rh = __REV(idx);
  DIGEST16(seed, prf_aw, rh, v0, v1, v2, v3);
  DIGEST16(seed, leaf_aw, rh, v0, v1, v2, v3);
  out[0] = v0;
  out[1] = v1;
  out[2] = v2;
  out[3] = v3;
}

#if HW_FORS_TREE
// H of a pair of 16-byte nodes.
__attribute__((noinline)) static void h16(const uint32_t seed[16],
                                          uint32_t out[4], const uint32_t aw[6],
                                          const uint32_t pair[8], uint32_t h) {
  uint32_t rh = __REV(h);
  begin16(seed, aw, rh);
  uint32_t carry = rh >> 16;
#pragma GCC unroll 8
  for (int i = 0; i < 8; i++) {
    hw_din(carry | pair[i] << 16);
    carry = pair[i] >> 16;
  }
  hw_din(carry);
  uint32_t v0, v1, v2, v3;
  FINISH16(v0, v1, v2, v3);
  out[0] = v0;
  out[1] = v1;
  out[2] = v2;
  out[3] = v3;
}
#endif

// ---------------------------------------------------------------------------
// Other even n (16 < n <= 32): the value through memory
// ---------------------------------------------------------------------------

#if HW_ANY_N
INLINE bool n_supported(const slh_hash_ctx *hc) {
  return hc->n % 2 == 0 && hc->n <= 32;
}

// `steps` digests of the n-byte value d, in place, hash addresses h...
static void digest_n(const slh_hash_ctx *hc, uint32_t *d, const uint32_t aw[6],
                     uint32_t h, uint32_t steps) {
  const uint32_t n = hc->n;
  uint32_t t[8] = {0};
  for (uint32_t end = h + steps; h != end; h++) {
    uint32_t rh = __REV(h);
    begin_hot(hc->pre.hw_block, false, aw[0]);
    hw_din(aw[1]);
    hw_din(aw[2]);
    hw_din(aw[3]);
    hw_din((aw[4] & 0xffff) | rh << 16);
    uint32_t carry = rh >> 16;
    for (uint32_t j = 0; j < n / 4; j++) {
      hw_din(carry | d[j] << 16);
      carry = d[j] >> 16;
    }
    if (n % 4 != 0) carry |= (d[n / 4] & 0xffff) << 16;
    hw_din(carry);
    finish(SLH_ADRS_COMPRESSED + n, t, (n + 3) / 4);
    for (uint32_t j = 0; j < n / 4; j++) d[j] = t[j];
    if (n % 4 != 0) d[n / 4] = (d[n / 4] & 0xffff0000) | (t[n / 4] & 0xffff);
  }
}

// n bytes as digest_n's words (n % 4 = 2: the last half word low).
INLINE void load_n(uint32_t *d, const uint8_t *in, size_t n) {
  for (size_t i = 0; i < n / 4; i++) d[i] = load_le32(in + 4 * i);
  if (n % 4 != 0) d[n / 4] = (uint32_t)in[n - 2] | (uint32_t)in[n - 1] << 8;
}

__attribute__((noinline)) static void chain_n(const slh_hash_ctx *hc,
                                              uint8_t *out, const uint8_t *in,
                                              const slh_adrs *adrs,
                                              uint32_t start_idx,
                                              uint32_t steps) {
  if (adrs->len != SLH_ADRS_COMPRESSED || !n_supported(hc)) {
    slh_chain_generic(hc, out, in, adrs, start_idx, steps);
    return;
  }
  uint32_t aw[6], d[(SLH_MAX_N + 3) / 4];
  adrs_words(adrs, aw);
  load_n(d, in, hc->n);
  count(steps, SLH_ADRS_COMPRESSED + hc->n);
  digest_n(hc, d, aw, start_idx, steps);
  store_digest(out, d, hc->n);
  memzero(d, sizeof(d));
}

__attribute__((noinline)) static void fors_leaf_n(const slh_hash_ctx *hc,
                                                  uint8_t *out, slh_adrs *prf,
                                                  slh_adrs *leaf,
                                                  uint32_t idx) {
  slh_adrs_set_word(prf, 3, idx);
  slh_adrs_set_word(leaf, 3, idx);
  uint32_t d[(SLH_MAX_N + 3) / 4];
  if (prf->len != SLH_ADRS_COMPRESSED || !n_supported(hc)) {
    uint8_t *sk = (uint8_t *)d;
    thash(hc, sk, prf, hc->sk_seed, hc->n);
    thash(hc, out, leaf, sk, hc->n);
  } else {
    uint32_t prf_aw[6], leaf_aw[6];
    adrs_words(prf, prf_aw);
    adrs_words(leaf, leaf_aw);
    load_n(d, hc->sk_seed, hc->n);
    count(2, SLH_ADRS_COMPRESSED + hc->n);
    digest_n(hc, d, prf_aw, idx, 1);
    digest_n(hc, d, leaf_aw, idx, 1);
    store_digest(out, d, hc->n);
  }
  memzero(d, sizeof(d));
}
#endif  // HW_ANY_N

// ---------------------------------------------------------------------------
// The backend's slots
// ---------------------------------------------------------------------------

static void chain(const slh_hash_ctx *hc, uint8_t *out, const uint8_t *in,
                  const slh_adrs *adrs, uint32_t start_idx, uint32_t steps) {
#if HW_ANY_N
  if (hc->n != 16 || adrs->len != SLH_ADRS_COMPRESSED) {
    chain_n(hc, out, in, adrs, start_idx, steps);
    return;
  }
#endif
  uint32_t aw[6], d[4];
  adrs_words(adrs, aw);
  for (size_t i = 0; i < 4; i++) d[i] = load_le32(in + 4 * i);
  count(steps, SLH_ADRS_COMPRESSED + 16);
  chain16(hc->pre.hw_block, d, aw, start_idx, steps);
  for (size_t i = 0; i < 4; i++) store_le32(out + 4 * i, d[i]);
  memzero(d, sizeof(d));
}

// The WOTS key's three addresses: chain (a), PRF (sk) and T_len (pk).
INLINE void wots_adrs(uint32_t layer, uint64_t tree, uint32_t keypair,
                      slh_adrs *a, slh_adrs *sk, slh_adrs *pk) {
  slh_adrs_init(a, SLH_ADRS_COMPRESSED);
  slh_adrs_set_layer(a, layer);
  slh_adrs_set_tree(a, tree);
  *pk = *a;
  *sk = *a;
  slh_adrs_set_type(pk, SLH_ADRS_WOTS_PK);
  slh_adrs_set_word(pk, 1, keypair);
  slh_adrs_set_type(sk, SLH_ADRS_WOTS_PRF);
  slh_adrs_set_word(sk, 1, keypair);
  slh_adrs_set_type(a, SLH_ADRS_WOTS_HASH);
  slh_adrs_set_word(a, 1, keypair);
}

#if HW_ANY_N
// Other n: the chain ends packed as bytes, T_len through the stream. Its
// own frame, so the n = 16 path keeps a small one.
__attribute__((noinline)) static void wots_leaf_n(const slh_hash_ctx *hc,
                                                  uint8_t *out,
                                                  const slh_wots_params *p,
                                                  uint32_t layer, uint64_t tree,
                                                  uint32_t keypair) {
  const size_t n = hc->n;
  slh_adrs a, sk, pk;
  wots_adrs(layer, tree, keypair, &a, &sk, &pk);
  SLH_UNINIT uint32_t tops[SLH_MAX_WOTS_LEN * SLH_MAX_N / 4];
  uint32_t prf_aw[6], chain_aw[6], d[(SLH_MAX_N + 3) / 4];
  count(p->len * p->w, SLH_ADRS_COMPRESSED + n);
  for (unsigned i = 0; i < p->len; i++) {
    slh_adrs_set_word(&sk, 2, i);
    slh_adrs_set_word(&a, 2, i);
    adrs_words(&sk, prf_aw);
    adrs_words(&a, chain_aw);
    load_n(d, hc->sk_seed, n);
    digest_n(hc, d, prf_aw, 0, 1);
    digest_n(hc, d, chain_aw, 0, p->w - 1);
    store_digest((uint8_t *)tops + i * n, d, n);
  }
  memzero(d, sizeof(d));
  slh_stream st;
  t_begin(&st, hc, &pk);
  t_absorb(&st, (const uint8_t *)tops, p->len * n);
  t_finish(&st, out);
}
#endif

// The WOTS public key: per chain the PRF secret and the chain, the chain
// ends kept as words, then T_len in one pass.
static void wots_leaf(const slh_hash_ctx *hc, uint8_t *out,
                      const slh_wots_params *p, uint32_t layer, uint64_t tree,
                      uint32_t keypair) {
  const unsigned len = p->len, w = p->w;
  if (hc->n != 16 || len > WOTS16_LEN) {
#if HW_ANY_N
    if (n_supported(hc)) {
      wots_leaf_n(hc, out, p, layer, tree, keypair);
      return;
    }
#endif
    slh_wots_leaf_generic(hc, out, p, layer, tree, keypair);
    return;
  }
  slh_adrs a, sk, pk;
  wots_adrs(layer, tree, keypair, &a, &sk, &pk);
  SLH_UNINIT uint32_t tops[WOTS16_LEN * 4];
  uint32_t prf_aw[6], chain_aw[6], pk_aw[6], x[4];
  for (size_t i = 0; i < 4; i++) x[i] = load_le32(hc->sk_seed + 4 * i);
  count(len * w, SLH_ADRS_COMPRESSED + 16);
  for (unsigned i = 0; i < len; i++) {
    slh_adrs_set_word(&sk, 2, i);
    slh_adrs_set_word(&a, 2, i);
    adrs_words(&sk, prf_aw);
    adrs_words(&a, chain_aw);
    uint32_t *d = tops + i * 4;
    begin(hc, prf_aw[0]);
    write_adrs_after(prf_aw, x, 4);
    finish(SLH_ADRS_COMPRESSED + 16, d, 4);
    chain16(hc->pre.hw_block, d, chain_aw, 0, w - 1);
  }
  memzero(x, sizeof(x));
  adrs_words(&pk, pk_aw);
  uint32_t d[4];
  hash_long(hc, pk_aw, tops, len * 4, d, 4);
  store_digest(out, d, 16);
}

static void fors_leaf(const slh_hash_ctx *hc, uint8_t *out, slh_adrs *prf,
                      slh_adrs *leaf, uint32_t idx) {
#if HW_ANY_N
  if (hc->n != 16 || prf->len != SLH_ADRS_COMPRESSED) {
    fors_leaf_n(hc, out, prf, leaf, idx);
    return;
  }
#endif
  slh_adrs_set_word(prf, 3, idx);
  slh_adrs_set_word(leaf, 3, idx);
  uint32_t prf_aw[6], leaf_aw[6], sk[4], d[4];
  adrs_words(prf, prf_aw);
  adrs_words(leaf, leaf_aw);
  for (size_t i = 0; i < 4; i++) sk[i] = load_le32(hc->sk_seed + 4 * i);
  count(2, SLH_ADRS_COMPRESSED + 16);
  fors_leaf16(hc->pre.hw_block, d, prf_aw, leaf_aw, sk, idx);
  for (size_t i = 0; i < 4; i++) store_le32(out + 4 * i, d[i]);
  memzero(sk, sizeof(sk));
}

#if HW_FORS_TREE
// A whole FORS tree (n = 16): leaves and nodes on a stack of one node per
// level, the auth path copied out on the way. false: the core walks it.
static bool fors_tree(const slh_hash_ctx *hc, uint8_t *root, unsigned height,
                      uint32_t offset, const slh_adrs *prf,
                      const slh_adrs *node, const slh_tree_out *out,
                      bool bulk) {
  if (bulk || hc->n != 16 || prf->len != SLH_ADRS_COMPRESSED || height > 24) {
    return false;
  }
  const size_t n = 16, nw = 4;
  uint32_t prf_aw[6], leaf_aw[6], node_aw[6];
  adrs_words(prf, prf_aw);
  adrs_words(node, node_aw);
  adrs_words_height(node_aw, 0);
  memcpy(leaf_aw, node_aw, sizeof(leaf_aw));
  SLH_UNINIT uint32_t sk[4], pair[8], stack[24][4];
  for (size_t i = 0; i < nw; i++) sk[i] = load_le32(hc->sk_seed + 4 * i);
  uint32_t leaves = 1u << height;
  count(2 * leaves, SLH_ADRS_COMPRESSED + n);
  count(leaves - 1, SLH_ADRS_COMPRESSED + 2 * n);
  for (uint32_t i = 0; i < leaves; i++) {
    fors_leaf16(hc->pre.hw_block, pair + nw, prf_aw, leaf_aw, sk, offset + i);
    uint32_t idx = i;
    for (unsigned level = 0;; level++, idx >>= 1) {
      const uint32_t *cur = pair + nw;
      if (out->auth != NULL && idx == ((out->auth_leaf >> level) ^ 1)) {
        store_words(out->auth + level * n, cur, nw);
      }
      if (level == height) {
        store_words(root, cur, nw);
        memzero(sk, sizeof(sk));
        return true;
      }
      if ((idx & 1) == 0) {
        memcpy(stack[level], cur, 16);
        break;
      }
      memcpy(pair, stack[level], 16);
      adrs_words_height(node_aw, level + 1);
      h16(hc->pre.hw_block, pair + nw, node_aw, pair,
          (offset >> (level + 1)) + (idx >> 1));
    }
  }
  return false;  // not reached: the last leaf returns at level == height
}
#endif

const slh_hash_vt slh_hash_sha2_hw_reseed = {
    .msg_family = SLH_MSG_FAMILY_SHA2,
    .name = "sha2-hw-reseed",
    .max_n = 20,  // HR0..HR4 hold the digest's first five words
    .adrs_layout = SLH_ADRS_COMPRESSED,
    .seed = seed,
    .thash = thash,
    .t_begin = t_begin,
    .t_absorb = t_absorb,
    .t_finish = t_finish,
    .chain = chain,
    .wots_leaf = wots_leaf,
    .fors_leaf = fors_leaf,
#if HW_FORS_TREE
    .fors_tree = fors_tree,
#endif
};

#endif  // SLH_HASH_SHA2_HW
#endif  // SECURE_MODE || SLH_HW_MOCK
