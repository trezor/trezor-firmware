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
// The SHA-2 sets are n = 16 (SLH-DSA-128s, SHRINCS); Bonsai is ZIP 274 on
// BLAKE2 and leanSPHINCS is on Keccak, so this backend takes n = 16 alone
// (max_n: slh_backend_fits refuses other n) and builds its routines for it.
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

#define HW_FORS_TREE (!SLH_SMALL)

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

#ifdef SLH_HW_MOCK
// Host tests: the model's flags are always set.
static void wait_stuck(void) {}
#else
__attribute__((noinline, noreturn)) static void wait_stuck(void) {
  error_shutdown("HASH engine stopped");
}
#endif

// Crypto code builds with -ffreestanding: a constant-size __builtin_memcpy
// is one load or store, plain memcpy an out-of-line call.
INLINE uint32_t load_le32(const uint8_t *p) {
  uint32_t w;
  __builtin_memcpy(&w, p, 4);
  return w;
}

INLINE void store_le32(uint8_t *p, uint32_t w) { __builtin_memcpy(p, &w, 4); }

// A digest takes tens of cycles; a flag not set within this many polls is
// an engine that stopped (a clock or a fault), and the device stops as on
// any fatal error instead of hanging in the signer (hardening.md, H10). Not a
// refusal: the step's digests would be garbage, compared and counted.
#define WAIT_POLLS 1000000u

INLINE void wait_flag(uint32_t flag) {
  uint32_t polls = 0;
  while (!hw_flag(flag)) {
    if (++polls == WAIT_POLLS) wait_stuck();
  }
}

// The same bound for a flag to clear (BUSY).
INLINE void wait_clear(uint32_t flag) {
  uint32_t polls = 0;
  while (hw_flag(flag)) {
    if (++polls == WAIT_POLLS) wait_stuck();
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
#define ZERO1 "str %[a], [%[din]]\n"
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
// by word from a stack copy. PK.seed is four words (five with
// SLH_HAVE_SHA2HW_SETS, n = 20; the block's fifth word is zero where
// n = 16), the rest zeros, written from a register.
#define SEED_WORDS (SLH_HAVE_SHA2HW_SETS ? 5 : 4)
INLINE void begin_hot(const uint32_t block[16], uint32_t w0) {
  hw_init();
#ifdef SLH_HW_MOCK
  for (unsigned i = 0; i < 16; i++) hw_din(i < SEED_WORDS ? block[i] : 0);
#else
  volatile uint32_t *din = &HASH->DIN;
  uint32_t a, b;
#if SLH_HAVE_SHA2HW_SETS
  __asm volatile(SEED_PAIR(0) SEED_PAIR(8)
                 "ldr %[a], [%[src], #16]\n"
                 "str %[a], [%[din]]\n"
                 "mov %[a], #0\n" ZERO4 ZERO4 ZERO1 ZERO1 ZERO1
                 : [a] "=&r"(a), [b] "=&r"(b)
                 : [src] "r"(block), [din] "r"(din)
                 : "memory");
#else
  __asm volatile(SEED_PAIR(0) SEED_PAIR(8) "mov %[a], #0\n" ZERO4 ZERO4 ZERO4
                 : [a] "=&r"(a), [b] "=&r"(b)
                 : [src] "r"(block), [din] "r"(din)
                 : "memory");
#endif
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
  wait_clear(HASH_FLAG_BUSY);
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
// Digests of an n-byte value. Each routine is written once, with n a
// parameter, and built for n = 16 (DEFINE_N): with n a constant the value
// stays in registers across the engine runs. The routines take the seed
// block, not the hash context: with the context the chain loop runs out of
// registers (2.6% of a signature, measured).
// ---------------------------------------------------------------------------

#define WORDS(n) (((n) + 3) / 4)  // n % 4 = 2: the last word half used
#define FOR_EACH_N(X) X(16)
// n = 16 (the SHA-2 sets). With SLH_HAVE_SHA2HW_SETS (the SHA-256 versions
// of Bonsai and leanSPHINCS-160, benchmark builds) also 20, by the same
// routines: their four value words unrolled as for 16, a fifth after them
// where the call is for n = 20 (g_wide, set by each slot): 16 + 4, the last
// four bytes the slower part, and no second build of each routine. NV(n):
// the call's n (a constant without the switch).
#if SLH_HAVE_SHA2HW_SETS
#define MAX_WORDS 5
// The value-word buffers start zeroed: the fifth word is read and written
// only where WIDE(), which a slot sets once before its routines run, but
// GCC cannot see that the flag holds across the engine's volatile accesses.
#define VW_ZERO = {0}
static uint32_t g_wide;
#define WIDE() (g_wide != 0)
#define SET_WIDE(hc) (g_wide = (hc)->n == 20)
#define WIDE_CASE case 20:
#define NV(k) (hc->n)
#else
#define MAX_WORDS 4
#define VW_ZERO
#define WIDE() 0
#define SET_WIDE(hc) ((void)0)
#define WIDE_CASE
#define NV(k) (k)
#endif
// A statement over the value words i of n, then the fifth (i = 4) where
// WIDE().
#define VALUE_WORDS(i, n, ...)                                        \
  do {                                                                \
    _Pragma("GCC unroll 5") for (unsigned i = 0; i < WORDS(n); i++) { \
      __VA_ARGS__;                                                    \
    }                                                                 \
    if (WIDE()) {                                                     \
      const unsigned i = WORDS(n);                                    \
      __VA_ARGS__;                                                    \
    }                                                                 \
  } while (0)

// The n-byte value v as data after ADRSc, which is 22 bytes: each value
// word is split across two writes, after carry (the hash address's bottom
// half). Then the digest back into v.
INLINE void value_digest(unsigned n, uint32_t carry, uint32_t v[MAX_WORDS]) {
  if (n % 4 == 0) {
    VALUE_WORDS(i, n, hw_din(carry | v[i] << 16); carry = v[i] >> 16);
  } else {
#pragma GCC unroll 5
    for (unsigned i = 0; i < n / 4; i++) {
      hw_din(carry | v[i] << 16);
      carry = v[i] >> 16;
    }
  }
  // n % 4 = 2: the half word ends the message on a whole word.
  hw_din(n % 4 != 0 ? carry | v[n / 4] << 16 : carry);
  hw_dcal(8 * ((SLH_ADRS_COMPRESSED + n) % 4));
  wait_flag(HASH_FLAG_DCIS);
  VALUE_WORDS(i, n, v[i] = __REV(hw_hr(i)));
}

// Seed block and ADRSc words 0..4, the hash address rh (big-endian) in the
// top half of word 4; returns rh's bottom half, the first data half word.
INLINE uint32_t begin_adrs(const uint32_t seed[16], const uint32_t aw[6],
                           uint32_t h) {
  uint32_t rh = __REV(h);
  begin_hot(seed, aw[0]);
  hw_din(aw[1]);
  hw_din(aw[2]);
  hw_din(aw[3]);
  hw_din((aw[4] & 0xffff) | rh << 16);
  return rh >> 16;
}

// F or PRF of v, in place, at hash address h.
INLINE void digest(const uint32_t seed[16], unsigned n, const uint32_t aw[6],
                   uint32_t h, uint32_t v[MAX_WORDS]) {
  value_digest(n, begin_adrs(seed, aw, h), v);
}

INLINE void chain_tmpl(const uint32_t seed[16], unsigned n, uint32_t d[],
                       const uint32_t aw[6], uint32_t h, uint32_t steps) {
  uint32_t v[MAX_WORDS] VW_ZERO;
  VALUE_WORDS(i, n, v[i] = d[i]);
  for (uint32_t end = h + steps; h != end; h++) digest(seed, n, aw, h, v);
  VALUE_WORDS(i, n, d[i] = v[i]);
}

// The PRF and FORS-leaf digests: inline (fast) or one shared copy (small:
// 332 B less, signing 5 to 7% slower).
#if SLH_SMALL
__attribute__((noinline)) static void digest_leaf(const uint32_t seed[16],
                                                  unsigned n,
                                                  const uint32_t aw[6],
                                                  uint32_t h,
                                                  uint32_t v[MAX_WORDS]) {
  digest(seed, n, aw, h, v);
}
#else
#define digest_leaf digest
#endif

// A WOTS chain's secret, PRF(SK.seed) at prf_aw.
INLINE void prf_tmpl(const uint32_t seed[16], unsigned n, uint32_t d[],
                     const uint32_t sk[], const uint32_t prf_aw[6]) {
  uint32_t v[MAX_WORDS] VW_ZERO;
  VALUE_WORDS(i, n, v[i] = sk[i]);
  digest_leaf(seed, n, prf_aw, 0, v);
  VALUE_WORDS(i, n, d[i] = v[i]);
}

// F(PRF(SK.seed)) at FORS index idx.
INLINE void fors_leaf_tmpl(const uint32_t seed[16], unsigned n, uint32_t d[],
                           const uint32_t sk[], const uint32_t prf_aw[6],
                           const uint32_t leaf_aw[6], uint32_t idx) {
  uint32_t v[MAX_WORDS] VW_ZERO;
  VALUE_WORDS(i, n, v[i] = sk[i]);
  digest_leaf(seed, n, prf_aw, idx, v);
  digest_leaf(seed, n, leaf_aw, idx, v);
  VALUE_WORDS(i, n, d[i] = v[i]);
}

// H of the nodes left || right (2n bytes, a whole number of words).
INLINE void h_tmpl(const uint32_t seed[16], unsigned n, uint32_t d[],
                   const uint32_t aw[6], const uint32_t left[],
                   const uint32_t right[], uint32_t h) {
  uint32_t carry = begin_adrs(seed, aw, h);
  if (n % 4 == 0) {
    VALUE_WORDS(i, n, hw_din(carry | left[i] << 16); carry = left[i] >> 16);
    VALUE_WORDS(i, n, hw_din(carry | right[i] << 16); carry = right[i] >> 16);
  } else {  // right starts in the middle of a word
    uint32_t x[2 * MAX_WORDS];
#pragma GCC unroll 5
    for (unsigned i = 0; i < n / 4; i++) x[i] = left[i];
    x[n / 4] = (left[n / 4] & 0xffff) | right[0] << 16;
#pragma GCC unroll 5
    for (unsigned i = 0; i < n / 4; i++) {
      x[n / 4 + 1 + i] = right[i] >> 16 | right[i + 1] << 16;
    }
#pragma GCC unroll 10
    for (unsigned i = 0; i < 2 * n / 4; i++) {
      hw_din(carry | x[i] << 16);
      carry = x[i] >> 16;
    }
  }
  hw_din(carry);
  hw_dcal(16);  // 22 + 2n bytes end on a half word
  wait_flag(HASH_FLAG_DCIS);
  VALUE_WORDS(i, n, d[i] = __REV(hw_hr(i)));
}

// One build of each routine per n, not inlined: the slots share them.
#if HW_FORS_TREE
#define DEFINE_H(n)                                                \
  __attribute__((noinline)) static void h_##n(                     \
      const uint32_t seed[16], uint32_t d[], const uint32_t aw[6], \
      const uint32_t left[], const uint32_t right[], uint32_t h) { \
    h_tmpl(seed, n, d, aw, left, right, h);                        \
  }
#else
#define DEFINE_H(n)
#endif
#define DEFINE_N(n)                                                            \
  __attribute__((noinline)) static void chain_##n(                             \
      const uint32_t seed[16], uint32_t d[], const uint32_t aw[6], uint32_t h, \
      uint32_t steps) {                                                        \
    chain_tmpl(seed, n, d, aw, h, steps);                                      \
  }                                                                            \
  __attribute__((noinline)) static void prf_chain_##n(                         \
      const uint32_t seed[16], uint32_t d[], const uint32_t sk[],              \
      const uint32_t prf_aw[6], const uint32_t aw[6], uint32_t steps) {        \
    prf_tmpl(seed, n, d, sk, prf_aw);                                          \
    chain_##n(seed, d, aw, 0, steps);                                          \
  }                                                                            \
  __attribute__((noinline)) static void fors_leaf_##n(                         \
      const uint32_t seed[16], uint32_t d[], const uint32_t sk[],              \
      const uint32_t prf_aw[6], const uint32_t leaf_aw[6], uint32_t idx) {     \
    fors_leaf_tmpl(seed, n, d, sk, prf_aw, leaf_aw, idx);                      \
  }                                                                            \
  DEFINE_H(n)
FOR_EACH_N(DEFINE_N)

// n bytes as value words (n % 4 = 2: the last half word low).
INLINE void load_n(uint32_t *d, const uint8_t *in, size_t n) {
  for (size_t i = 0; i < n / 4; i++) d[i] = load_le32(in + 4 * i);
  if (n % 4 != 0) d[n / 4] = (uint32_t)in[n - 2] | (uint32_t)in[n - 1] << 8;
}

// ---------------------------------------------------------------------------
// The backend's slots
// ---------------------------------------------------------------------------

INLINE void chain_slot(const slh_hash_ctx *hc, unsigned n, uint8_t *out,
                       const uint8_t *in, const uint32_t aw[6],
                       uint32_t start_idx, uint32_t steps,
                       void (*chain_n)(const uint32_t *, uint32_t *,
                                       const uint32_t *, uint32_t, uint32_t)) {
  uint32_t d[MAX_WORDS] VW_ZERO;
  load_n(d, in, n);
  count(steps, SLH_ADRS_COMPRESSED + n);
  chain_n(hc->pre.hw_block, d, aw, start_idx, steps);
  store_digest(out, d, n);
  memzero(d, sizeof(d));
}

static void chain(const slh_hash_ctx *hc, uint8_t *out, const uint8_t *in,
                  const slh_adrs *adrs, uint32_t start_idx, uint32_t steps) {
  uint32_t aw[6];
  adrs_words(adrs, aw);
  SET_WIDE(hc);
  switch (hc->n) {
    WIDE_CASE
#define CASE(n)                                                      \
  case n:                                                            \
    chain_slot(hc, NV(n), out, in, aw, start_idx, steps, chain_##n); \
    return;
    FOR_EACH_N(CASE)
#undef CASE
  }
#ifdef SLH_HW_MOCK  // other n: the host tests only (the core: max_n)
  slh_chain_generic(hc, out, in, adrs, start_idx, steps);
#endif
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

// Chain ends of the WOTS key, packed: a frame for 35 chains even where the
// profile allows more (a larger frame costs up to 0.4%, measured).
#define TOPS_LEN \
  (SLH_MAX_WOTS_LEN > SLH_HW_WOTS_LEN ? SLH_HW_WOTS_LEN : SLH_MAX_WOTS_LEN)
#define TOPS_WORDS(n) ((TOPS_LEN * (n) + 3) / 4)

// The WOTS public key: each chain from its secret, the chain ends packed,
// then T_len in one pass. false: the core's generic key.
INLINE bool wots_leaf_tmpl(
    const slh_hash_ctx *hc, unsigned n, uint8_t *out, const slh_wots_params *p,
    uint32_t layer, uint64_t tree, uint32_t keypair, uint32_t tops[],
    void (*prf_chain_n)(const uint32_t *, uint32_t *, const uint32_t *,
                        const uint32_t *, const uint32_t *, uint32_t)) {
  const unsigned len = p->len;
  if (len > TOPS_LEN || len * n % 4 != 0) return false;
  slh_adrs a, sk, pk;
  wots_adrs(layer, tree, keypair, &a, &sk, &pk);
  uint32_t prf_aw[6], chain_aw[6], pk_aw[6];
  uint32_t x[MAX_WORDS] VW_ZERO, d[MAX_WORDS] VW_ZERO;
  load_n(x, hc->sk_seed, n);
  count(len * p->w, SLH_ADRS_COMPRESSED + n);
  // The chains in p's order, each end at its index.
  unsigned i = slh_wots_first(p);
  for (unsigned c = 0; c < len; c++, i = slh_wots_next(p, i)) {
    slh_adrs_set_word(&sk, 2, i);
    slh_adrs_set_word(&a, 2, i);
    adrs_words(&sk, prf_aw);
    adrs_words(&a, chain_aw);
    if (n % 4 == 0) {  // straight into place
      prf_chain_n(hc->pre.hw_block, tops + i * n / 4, x, prf_aw, chain_aw,
                  p->w - 1);
    } else {
      prf_chain_n(hc->pre.hw_block, d, x, prf_aw, chain_aw, p->w - 1);
      store_digest((uint8_t *)tops + i * n, d, n);
    }
  }
  memzero(x, sizeof(x));
  adrs_words(&pk, pk_aw);
  hash_long(hc, pk_aw, tops, len * n / 4, d, WORDS(n));
  store_digest(out, d, n);
  return true;
}

#define DEFINE_WOTS(n)                                                   \
  __attribute__((noinline)) static bool wots_leaf_##n(                   \
      const slh_hash_ctx *hc, uint8_t *out, const slh_wots_params *p,    \
      uint32_t layer, uint64_t tree, uint32_t keypair) {                 \
    SLH_UNINIT uint32_t tops[TOPS_WORDS(4 * MAX_WORDS)];                 \
    return wots_leaf_tmpl(hc, NV(n), out, p, layer, tree, keypair, tops, \
                          prf_chain_##n);                                \
  }
FOR_EACH_N(DEFINE_WOTS)

static void wots_leaf(const slh_hash_ctx *hc, uint8_t *out,
                      const slh_wots_params *p, uint32_t layer, uint64_t tree,
                      uint32_t keypair) {
  SET_WIDE(hc);
  switch (hc->n) {
    WIDE_CASE
#define CASE(n)                                                  \
  case n:                                                        \
    if (wots_leaf_##n(hc, out, p, layer, tree, keypair)) return; \
    break;
    FOR_EACH_N(CASE)
#undef CASE
  }
#if SLH_GENERIC_WOTS  // keys longer than the frame; other n (the tests)
  slh_wots_leaf_generic(hc, out, p, layer, tree, keypair);
#endif
}

INLINE void fors_leaf_slot(const slh_hash_ctx *hc, unsigned n, uint8_t *out,
                           const uint32_t prf_aw[6], const uint32_t leaf_aw[6],
                           uint32_t idx,
                           void (*leaf_n)(const uint32_t *, uint32_t *,
                                          const uint32_t *, const uint32_t *,
                                          const uint32_t *, uint32_t)) {
  uint32_t sk[MAX_WORDS] VW_ZERO, d[MAX_WORDS] VW_ZERO;
  load_n(sk, hc->sk_seed, n);
  count(2, SLH_ADRS_COMPRESSED + n);
  leaf_n(hc->pre.hw_block, d, sk, prf_aw, leaf_aw, idx);
  store_digest(out, d, n);
  memzero(sk, sizeof(sk));
}

static void fors_leaf(const slh_hash_ctx *hc, uint8_t *out, slh_adrs *prf,
                      slh_adrs *leaf, uint32_t idx) {
  slh_adrs_set_word(prf, 3, idx);
  slh_adrs_set_word(leaf, 3, idx);
  uint32_t prf_aw[6], leaf_aw[6];
  adrs_words(prf, prf_aw);
  adrs_words(leaf, leaf_aw);
  SET_WIDE(hc);
  switch (hc->n) {
    WIDE_CASE
#define CASE(n)                                                          \
  case n:                                                                \
    fors_leaf_slot(hc, NV(n), out, prf_aw, leaf_aw, idx, fors_leaf_##n); \
    return;
    FOR_EACH_N(CASE)
#undef CASE
  }
#ifdef SLH_HW_MOCK  // other n: the host tests only (the core: max_n)
  uint8_t sk[SLH_MAX_N];
  thash(hc, sk, prf, hc->sk_seed, hc->sk_len);
  thash(hc, out, leaf, sk, hc->n);
  memzero(sk, sizeof(sk));
#endif
}

#if HW_FORS_TREE
// A whole FORS tree: leaves and nodes on a stack of one node per level,
// the auth path copied out on the way.
INLINE void fors_tree_tmpl(
    const slh_hash_ctx *hc, unsigned n, uint8_t *root, unsigned height,
    uint32_t offset, const slh_adrs *prf, const slh_adrs *node,
    const slh_tree_out *out,
    void (*leaf_n)(const uint32_t *, uint32_t *, const uint32_t *,
                   const uint32_t *, const uint32_t *, uint32_t),
    void (*h_n)(const uint32_t *, uint32_t *, const uint32_t *,
                const uint32_t *, const uint32_t *, uint32_t)) {
  const uint32_t *seed = hc->pre.hw_block;
  uint32_t prf_aw[6], leaf_aw[6], node_aw[6];
  adrs_words(prf, prf_aw);
  adrs_words(node, node_aw);
  adrs_words_height(node_aw, 0);
  memcpy(leaf_aw, node_aw, sizeof(leaf_aw));
#if SLH_HAVE_SHA2HW_SETS
  uint32_t sk[MAX_WORDS] = {0}, cur[MAX_WORDS] = {0};
  uint32_t stack[24][MAX_WORDS] = {0};
#else
  SLH_UNINIT uint32_t sk[MAX_WORDS], cur[MAX_WORDS], stack[24][MAX_WORDS];
#endif
  load_n(sk, hc->sk_seed, n);
  uint32_t leaves = 1u << height;
  count(2 * leaves, SLH_ADRS_COMPRESSED + n);
  count(leaves - 1, SLH_ADRS_COMPRESSED + 2 * n);
  for (uint32_t i = 0; i < leaves; i++) {
    leaf_n(seed, cur, sk, prf_aw, leaf_aw, offset + i);
    uint32_t idx = i;
    for (unsigned level = 0;; level++, idx >>= 1) {
      if (out->auth != NULL && idx == ((out->auth_leaf >> level) ^ 1)) {
        store_digest(out->auth + level * n, cur, n);
      }
      if (level == height) {
        store_digest(root, cur, n);
        memzero(sk, sizeof(sk));
        return;
      }
      if ((idx & 1) == 0) {
        memcpy(stack[level], cur, 4 * WORDS(n));
        break;
      }
      adrs_words_height(node_aw, level + 1);
      h_n(seed, cur, node_aw, stack[level], cur,
          (offset >> (level + 1)) + (idx >> 1));
    }
  }
}

// false: the core walks it (bulk secrets, another n, a full ADRS).
static bool fors_tree(const slh_hash_ctx *hc, uint8_t *root, unsigned height,
                      uint32_t offset, const slh_adrs *prf,
                      const slh_adrs *node, const slh_tree_out *out,
                      bool bulk) {
  if (bulk || prf->len != SLH_ADRS_COMPRESSED || height > 24) return false;
  SET_WIDE(hc);
  switch (hc->n) {
    WIDE_CASE
#define CASE(n)                                                     \
  case n:                                                           \
    fors_tree_tmpl(hc, NV(n), root, height, offset, prf, node, out, \
                   fors_leaf_##n, h_##n);                           \
    return true;
    FOR_EACH_N(CASE)
#undef CASE
  }
  return false;
}
#endif

const slh_hash_vt slh_hash_sha2_hw_reseed = {
    .msg_family = SLH_MSG_FAMILY_SHA2,
    .suite = SLH_SUITE_SHA2,
    .name = "sha2-hw-reseed",
    .max_n = SLH_HAVE_SHA2HW_SETS ? 20 : 16,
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
