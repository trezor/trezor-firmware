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

// SLH-DSA-SHA2 category 1 on the STM32U5 HASH peripheral. The register
// sequences follow cepetr/slh-dsa-hw-sha (xsha256.c); every backend here
// passes the FIPS 205 known-answer tests on a T3W1.
//
// The peripheral cannot load an arbitrary midstate, so F and H re-send the
// 64-byte seed block every call (16 extra data writes, one extra
// compression in hardware): sha2-hw-seed-replay-236c, the backend to use,
// which stays within what ST documents. sha2-hw-ctx and sha2-hw-ctx-exact
// instead restore 22 saved context registers in one burst, about 8% faster
// on a Safe 7; they rest on undocumented behaviour of the peripheral and
// are kept for benchmarks (README).
//
// T shares the single engine with the F calls nested inside it (chain ends
// are absorbed between chain computations), so the stream suspends the
// engine after each 64-byte block: 38 CSR reads, then 38 writes to resume.
//
// The engine is secure-only on secmon models: run the whole signature in
// the secure world; one call per hash across the boundary is prohibitive.

#if defined(SECURE_MODE) || defined(SLH_HW_MOCK)

#ifdef SLH_HW_MOCK
// Host test: a model of the peripheral behind the same accessors.
#include "slh_hw_mock.h"
#else
#include <trezor_bsp.h>
#include <trezor_rtl.h>
#endif

#include <sec/slh_hash.h>

#include "memzero.h"

#if SLH_HASH_SHA2_HW

// Built twice: here the framework's part (sha2-hw-seed-replay-236c and the
// shared driver), and from bench/slh_bench_sha2_hw_ctx.c, with
// SLH_HW_CTX_PART, the benchmark-only context restore (sha2-hw-ctx,
// sha2-hw-ctx-exact).
#ifdef SLH_HW_CTX_PART
#define HW_MAIN 0
#else
#define HW_MAIN 1
#endif
// The digests either part calls, wherever they are defined.
void slh_hw_chain16(uint32_t d[4], const uint32_t aw[6],
                    const uint32_t seed[16], uint32_t h, uint32_t steps,
                    uintptr_t hash);
void slh_hw_chain16_ctx(uint32_t d[4], const uint32_t aw[6],
                        const uint32_t ctx[22], uint32_t h, uint32_t steps,
                        uintptr_t hash);
void slh_hw_digest_n(uint32_t *d, const uint32_t aw[6], const uint32_t seed[16],
                     uint32_t h, uint32_t steps, uintptr_t hash, uint32_t n);
void slh_hw_digest_n_ctx(uint32_t *d, const uint32_t aw[6],
                         const uint32_t ctx[22], uint32_t h, uint32_t steps,
                         uintptr_t hash, uint32_t n);
void slh_hw_fors_leaf16(uint32_t out[4], const uint32_t prf_aw[6],
                        const uint32_t leaf_aw[6], const uint32_t sk[4],
                        const uint32_t seed[16], uint32_t idx, uintptr_t hash);
void slh_hw_fors_leaf16_ctx(uint32_t out[4], const uint32_t prf_aw[6],
                            const uint32_t leaf_aw[6], const uint32_t sk[4],
                            const uint32_t ctx[22], uint32_t idx,
                            uintptr_t hash);
void slh_hw_h16(uint32_t out[4], const uint32_t aw[6], const uint32_t pair[8],
                const uint32_t seed[16], uint32_t h, uintptr_t hash);
void slh_hw_h16_ctx(uint32_t out[4], const uint32_t aw[6],
                    const uint32_t pair[8], const uint32_t ctx[22], uint32_t h,
                    uintptr_t hash);
void slh_hw_restore_ctx(const uint32_t ctx[22], uint32_t w0, uintptr_t hash);

#define CR_SHA256_BYTES (HASH_CR_ALGO_0 | HASH_CR_ALGO_1 | HASH_CR_DATATYPE_1)
#define CSR_WORDS 38
#define INLINE static inline __attribute__((always_inline))
// Used by the intermediate backends or the n != 16 fallbacks only, which a
// smaller profile leaves out.
#define MAYBE_UNUSED __attribute__((unused))
// n can differ from 16, so the assembly paths need their C fallbacks.
// Other n than 16 on this backend (slh_hw_digest_n): compiled when the
// profile allows n > 16. SLH_HW_ANY_N = 1 compiles the dispatch anyway
// (to measure it); = 0 leaves it out, allowed only where no parameter set
// with n != 16 is built.
#ifndef SLH_HW_ANY_N
#define SLH_HW_ANY_N (SLH_MAX_N != 16)
#endif
#if !SLH_HW_ANY_N && SLH_MAX_N != 16 && SLH_HAVE_DRAFTS
#error "SLH_HW_ANY_N = 0 needs a profile without n != 16 sets"
#endif
#define HW_ANY_N SLH_HW_ANY_N

// How a digest starts. The defaults are the measured best for the seed
// block (Safe 7: an F in 243 cycles instead of 277, 128s signing 9%
// faster); the assembly has the first two as well (slh_hw_chain_thumb2.S).
//   SLH_HW_CR_ONCE = 1     one CR write (configuration and INIT together,
//                          as ST's HAL starts a hash); 0: two
//   SLH_HW_SEED_ZEROS = 1  n = 16: words 4..15 of the seed block, which are
//                          zero, from a register; 0: loaded with the rest
//   SLH_HW_CTX_EXACT       (slh_hash.h) builds sha2-hw-ctx-exact
//   SLH_HW_CTX_SELFCHECK_WIDE = 1  the per-key check of a saved context
//                          also runs four first words and both digest
//                          lengths, on 160 bits
#ifndef SLH_HW_CR_ONCE
#define SLH_HW_CR_ONCE 1
#endif
#ifndef SLH_HW_SEED_ZEROS
#define SLH_HW_SEED_ZEROS 1
#endif
#ifndef SLH_HW_CTX_SELFCHECK_WIDE
#define SLH_HW_CTX_SELFCHECK_WIDE 0
#endif
#define HW_CTX_WORDS 22

#ifndef SLH_HW_MOCK
INLINE void hw_din(uint32_t w) { HASH->DIN = w; }
INLINE void hw_init(void) {
#if SLH_HW_CR_ONCE
  HASH->CR = CR_SHA256_BYTES | HASH_CR_INIT;
#else
  HASH->CR = CR_SHA256_BYTES;
  HASH->CR |= HASH_CR_INIT;
#endif
}
INLINE void hw_dcal(uint32_t nblw_bits) {
  HASH->STR = nblw_bits << HASH_STR_NBLW_Pos;
  HASH->STR |= HASH_STR_DCAL;
}
INLINE uint32_t hw_hr(int i) { return HASH->HR[i]; }
INLINE bool hw_flag(uint32_t flag) { return __HAL_HASH_GET_FLAG(flag); }
INLINE uint32_t hw_csr_read(int i) { return HASH->CSR[i]; }
INLINE void hw_csr_write(int i, uint32_t w) { HASH->CSR[i] = w; }
INLINE void hw_clock_enable(void) { __HAL_RCC_HASH_CLK_ENABLE(); }
#endif

// Crypto code builds with -ffreestanding, so plain memcpy() is always an
// out-of-line call; a constant-size __builtin_memcpy() is one load or store.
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

// Writes len bytes as 32-bit words; the peripheral swaps bytes itself
// (8-bit data type), so words are plain little-endian loads.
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

// Starts a hash and writes the 64-byte seed block. The peripheral processes
// that block only once the next word arrives, so the caller writes one more
// word and then waits for DINIS before writing the rest.
INLINE void start(const slh_hash_ctx *hc) {
  hw_init();
  for (int i = 0; i < 16; i++) {
    hw_din(hc->pre.hw_block[i]);
  }
}

#ifdef SLH_HW_MOCK
#define HW_BASE ((uintptr_t)0)
#else
#define HW_BASE ((uintptr_t)HASH)
#endif

// sha2-hw-ctx (below): INIT, then the HASH context saved after the seed
// block (CSR0..21) with the pending first data word set to w0
// (slh_hw_chain_thumb2.S).

#if SLH_HW_CTX_EXACT && !HW_MAIN
// sha2-hw-ctx-exact: contexts captured with a real first word, one per
// (key, first word), so a digest gets all 22 registers back exactly as
// they were read and nothing is substituted into CSR1. A key is the number
// its seed function gave it (hc->pre.hw_ctx[0], which this backend does not
// otherwise use), so a copied slh_hash_ctx finds its contexts and a new key
// at an old address does not. The first word is the layer and the top of
// the tree address: it changes when the signer moves to another layer, a
// handful of times per signature.
#define HW_CTX_SLOTS 8

typedef struct {
  uint32_t key;  // 0: free
  uint32_t w0;
  uint32_t ctx[HW_CTX_WORDS];
} hw_ctx_slot;

static hw_ctx_slot g_ctx_slots[HW_CTX_SLOTS];
static hw_ctx_slot *g_ctx_last;
static uint32_t g_ctx_next, g_ctx_key;

// The table, then a capture: once per first word of a key.
__attribute__((noinline)) static const uint32_t *ctx_exact_find(
    const slh_hash_ctx *hc, uint32_t w0) {
  const uint32_t key = hc->pre.hw_ctx[0];
  hw_ctx_slot *s;
  for (int i = 0; i < HW_CTX_SLOTS; i++) {
    s = &g_ctx_slots[i];
    if (s->key == key && s->w0 == w0) {
      g_ctx_last = s;
      return s->ctx;
    }
  }
  s = &g_ctx_slots[g_ctx_next++ % HW_CTX_SLOTS];
  s->key = 0;
#ifdef SLH_HW_MOCK
  // The mock's context is the seed block; the first word it was taken with
  // follows, marked, and the mock resumes with that word, not the caller's.
  memcpy(s->ctx, hc->pre.hw_block, sizeof(hc->pre.hw_block));
  s->ctx[16] = w0;
  s->ctx[17] = 1;
#else
  start(hc);
  hw_din(w0);
  while (hw_flag(HASH_FLAG_BUSY)) {
  }
  wait_flag(HASH_FLAG_DINIS);
  for (int i = 0; i < HW_CTX_WORDS; i++) s->ctx[i] = hw_csr_read(i);
#endif
  s->w0 = w0;
  s->key = key;
  g_ctx_last = s;
  return s->ctx;
}

// Nearly every call asks for the context of the call before (the signer
// stays in one layer for thousands of digests): that check is inline.
INLINE const uint32_t *ctx_exact(const slh_hash_ctx *hc, uint32_t w0) {
  const hw_ctx_slot *s = g_ctx_last;
  if (s != NULL && s->key == hc->pre.hw_ctx[0] && s->w0 == w0) return s->ctx;
  return ctx_exact_find(hc, w0);
}
#endif

// The saved context a digest with first data word w0 resumes from.
INLINE const uint32_t *ctx_words(const slh_hash_ctx *hc, uint32_t w0) {
#if SLH_HW_CTX_EXACT && !HW_MAIN
  if (hc->pre.hw_ctx_exact) return ctx_exact(hc, w0);
#else
  (void)w0;
#endif
  return hc->pre.hw_ctx;
}

// Starts a digest whose first data word after the seed block is w0, and
// waits until the engine takes the rest: from the saved context when the
// key has one (sha2-hw-ctx), otherwise by writing the seed block.
INLINE void begin(const slh_hash_ctx *hc, uint32_t w0) {
  if (hc->pre.hw_ctx_ok) {
    slh_hw_restore_ctx(ctx_words(hc, w0), w0, HW_BASE);
  } else {
    start(hc);
    hw_din(w0);
  }
  wait_flag(HASH_FLAG_DINIS);
}

// For slh-floor: `digests` digests of `len` data bytes after the seed
// block, their data blocks after the first, and whether PK.seed || data
// would fit one block unpadded. Called once per call or chain, not per
// digest: three updates of globals per digest cost 12% of a signature.
INLINE void count(uint32_t digests, size_t len) {
  slh_prim_calls[0] += digests;
  slh_prim_calls[1] += digests * ((uint32_t)((len + 9 + 63) / 64) - 1);
  if (16 + len + 9 <= 64) slh_prim_calls[2] += digests;
}

// Sets the valid bits of the last word, finishes and reads ceil(n/4)
// words of the digest, each as the little-endian load of its output bytes.
INLINE void finish(size_t len, uint32_t *d, size_t nw) {
  hw_dcal(8 * (len % 4));
  wait_flag(HASH_FLAG_DCIS);
  for (size_t i = 0; i < nw; i++) {
    d[i] = __REV(hw_hr(i));  // nw <= 5: HR0..HR4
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

static void seed(slh_hash_ctx *hc) {
  hw_clock_enable();
  uint8_t block[64] = {0};
  memcpy(block, hc->pk_seed, hc->n);
  memcpy(hc->pre.hw_block, block, sizeof(block));
  hc->pre.hw_ctx_ok = false;  // seed_ctx sets it for sha2-hw-ctx
  hc->pre.hw_ctx_exact = false;
}

// ADRSc is 22 bytes, so the input that follows starts two bytes into a
// word. Rather than repacking through a buffer, each input word is split
// across two data writes. n and inlen are multiples of 4, so the message
// always ends with a half word.
// ADRSc words 1.. and the input, after begin() took word 0.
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

// ADRSc || x as a whole digest after the seed block (or its context).
INLINE void write_adrs_and_words(const slh_hash_ctx *hc, const uint32_t aw[6],
                                 const uint32_t *x, size_t xw) {
  begin(hc, aw[0]);
  write_adrs_after(aw, x, xw);
}

// The same after an explicit start(): the host mock of the assembly.
INLINE void write_adrs_and_words_seeded(const uint32_t aw[6], const uint32_t *x,
                                        size_t xw) {
  hw_din(aw[0]);
  wait_flag(HASH_FLAG_DINIS);
  write_adrs_after(aw, x, xw);
}

// A full 32-byte ADRS is eight whole words, so ADRS || in needs no
// repacking; with in <= 32 bytes it is at most 16 words after the seed
// block, one wait for DINIS as in the compressed case.
INLINE void write_full(const slh_hash_ctx *hc, const uint32_t aw[8],
                       const uint32_t *x, size_t xw) {
  begin(hc, aw[0]);
  for (int i = 1; i < 8; i++) {
    hw_din(aw[i]);
  }
  for (size_t i = 0; i < xw; i++) {
    hw_din(x[i]);
  }
}

static void thash(const slh_hash_ctx *hc, uint8_t *out, const slh_adrs *adrs,
                  const uint8_t *in, size_t inlen) {
  size_t nw = (hc->n + 3) / 4;
  SLH_UNINIT uint32_t d[(SLH_MAX_N + 3) / 4];
  if (adrs->len == SLH_ADRS_FULL && inlen % 4 == 0 && inlen <= 32) {
    uint32_t aw[8];
    for (int i = 0; i < 8; i++) {
      aw[i] = load_le32(adrs->b + 4 * i);
    }
    SLH_UNINIT uint32_t x[8];
    size_t xw = inlen / 4;
    for (size_t i = 0; i < xw; i++) {
      x[i] = load_le32(in + 4 * i);
    }
    count(1, SLH_ADRS_FULL + inlen);
    write_full(hc, aw, x, xw);
    finish(SLH_ADRS_FULL + inlen, d, nw);
    store_digest(out, d, hc->n);
    return;
  }
  if (adrs->len == SLH_ADRS_COMPRESSED && inlen % 4 == 0 &&
      inlen <= 2 * SLH_MAX_N) {
    uint32_t aw[6];
    for (int i = 0; i < 6; i++) {
      aw[i] = load_le32(adrs->b + 4 * i);
    }
    SLH_UNINIT uint32_t x[2 * SLH_MAX_N / 4];
    size_t xw = inlen / 4;
    for (size_t i = 0; i < xw; i++) {
      x[i] = load_le32(in + 4 * i);
    }
    write_adrs_and_words(hc, aw, x, xw);
  } else {
    // Any other length (n = 18): repack ADRSc || in through a buffer.
    SLH_UNINIT uint8_t msg[SLH_ADRS_FULL + 2 * SLH_MAX_N + 4];
    size_t len = adrs->len + inlen;
    memcpy(msg, adrs->b, adrs->len);
    memcpy(msg + adrs->len, in, inlen);
    begin(hc, load_le32(msg));
    write_words(msg + 4, len - 4);
  }
  count(1, adrs->len + inlen);
  finish(adrs->len + inlen, d, nw);
  store_digest(out, d, hc->n);
}

// The whole chain without leaving the driver: the digest words read from
// HR are the next step's input words, and only the hash address (ADRSc
// bytes 18..21, in words 4 and 5) changes between steps.
MAYBE_UNUSED static void chain(const slh_hash_ctx *hc, uint8_t *out,
                               const uint8_t *in, const slh_adrs *adrs,
                               uint32_t start_idx, uint32_t steps) {
  if (hc->n % 4 != 0) {
    slh_chain_generic(hc, out, in, adrs, start_idx, steps);
    return;
  }
  if (adrs->len == SLH_ADRS_FULL) {
    // Full ADRS: the hash address is the last word, big-endian.
    uint32_t aw[8];
    for (int i = 0; i < 8; i++) {
      aw[i] = load_le32(adrs->b + 4 * i);
    }
    size_t nw = hc->n / 4;
    uint32_t d[SLH_MAX_N / 4];
    for (size_t i = 0; i < nw; i++) {
      d[i] = load_le32(in + 4 * i);
    }
    count(steps, SLH_ADRS_FULL + hc->n);
    for (uint32_t h = start_idx; h < start_idx + steps; h++) {
      aw[7] = __REV(h);
      write_full(hc, aw, d, nw);
      finish(SLH_ADRS_FULL + hc->n, d, nw);
    }
    for (size_t i = 0; i < nw; i++) {
      store_le32(out + 4 * i, d[i]);
    }
    memzero(d, sizeof(d));
    return;
  }
  uint32_t aw[6];
  for (int i = 0; i < 6; i++) {
    aw[i] = load_le32(adrs->b + 4 * i);
  }
  size_t nw = hc->n / 4;
  uint32_t d[SLH_MAX_N / 4];
  for (size_t i = 0; i < nw; i++) {
    d[i] = load_le32(in + 4 * i);
  }
  count(steps, SLH_ADRS_COMPRESSED + hc->n);
  for (uint32_t h = start_idx; h < start_idx + steps; h++) {
    // Big-endian hash address: bytes 18, 19 in the top of word 4, bytes
    // 20, 21 in the bottom of word 5.
    aw[4] =
        (aw[4] & 0xffff) | ((h >> 24) & 0xff) << 16 | ((h >> 16) & 0xff) << 24;
    aw[5] = ((h >> 8) & 0xff) | (h & 0xff) << 8;
    write_adrs_and_words(hc, aw, d, nw);
    finish(SLH_ADRS_COMPRESSED + hc->n, d, nw);
  }
  for (size_t i = 0; i < nw; i++) {
    store_le32(out + 4 * i, d[i]);
  }
  memzero(d, sizeof(d));
}

// Stream: the first engine write is the seed block plus one data word
// (the peripheral processes a block once the next word arrives), then
// 64-byte groups, so one word always stays queued. Between groups the
// engine is suspended into st->u.hw, because F calls run in between.
static void suspend(slh_hw_state *s) {
  while (hw_flag(HASH_FLAG_BUSY)) {
  }
  wait_flag(HASH_FLAG_DINIS);
  for (int i = 0; i < CSR_WORDS; i++) {
    s->csr[i] = hw_csr_read(i);
  }
}

// Puts the engine back where the stream left it. Before the first group
// that is a fresh start with the seed block, which must not wait for DINIS
// before the next word (see start()); afterwards the saved context, taken
// with DINIS set.
static void resume(const slh_stream *st) {
  const slh_hw_state *s = &st->u.hw;
  if (!s->started) {
    start(st->hc);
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
        begin(st->hc, load_le32(s->buf));  // seed block (or context) + word 0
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

// Everything written so far is whole words, so the last word's valid bits
// depend only on the pending bytes.
static void t_finish(slh_stream *st, uint8_t *out) {
  slh_hw_state *s = &st->u.hw;
  resume(st);
  write_words(s->buf, s->pending);
  uint32_t d[(SLH_MAX_N + 3) / 4];
  finish(s->pending, d, (st->hc->n + 3) / 4);
  // The 64-byte groups are counted in t_absorb; a stream never fits one
  // block unpadded.
  slh_prim_calls[0]++;
  slh_prim_calls[1] += (uint32_t)((s->pending + 9 + 63) / 64) - 1;
  store_digest(out, d, st->hc->n);
}

#if SLH_HW_STEPS
#if HW_MAIN
const slh_hash_vt slh_hash_sha2_hw = {
    .msg_family = SLH_MSG_FAMILY_SHA2,
    .name = "sha2-hw",
    .adrs_layout = SLH_ADRS_COMPRESSED,
    .seed = seed,
    .thash = thash,
    .t_begin = t_begin,
    .t_absorb = t_absorb,
    .t_finish = t_finish,
    .chain = chain,
};
#endif
#endif

// ---------------------------------------------------------------------------
// sha2-hw-opt: the WOTS key and the FORS leaf inside the driver
// ---------------------------------------------------------------------------

// ADRSc as the six words write_adrs_and_words takes.
INLINE void adrs_words(const slh_adrs *a, uint32_t aw[6]) {
  for (int i = 0; i < 6; i++) aw[i] = load_le32(a->b + 4 * i);
}

// Big-endian hash address in ADRSc bytes 18..21 (words 4 and 5).
INLINE void adrs_words_hash(uint32_t aw[6], uint32_t h) {
  aw[4] =
      (aw[4] & 0xffff) | ((h >> 24) & 0xff) << 16 | ((h >> 16) & 0xff) << 24;
  aw[5] = ((h >> 8) & 0xff) | (h & 0xff) << 8;
}

// SHA-256 of the seed block || ADRSc || xw words, of any length: after the
// first data word and after every 16 more, wait for room for a block.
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

// PRF(SK.seed) then `steps` chain steps from hash address 0, all on words
// held in registers between engine runs.
MAYBE_UNUSED static void chain_from_prf(const slh_hash_ctx *hc, uint32_t *d,
                                        const uint32_t prf_aw[6],
                                        uint32_t chain_aw[6], uint32_t steps,
                                        size_t nw) {
  uint32_t x[SLH_MAX_N / 4];
  for (size_t i = 0; i < nw; i++) x[i] = load_le32(hc->sk_seed + 4 * i);
  count(1 + steps, SLH_ADRS_COMPRESSED + hc->n);
  write_adrs_and_words(hc, prf_aw, x, nw);
  finish(SLH_ADRS_COMPRESSED + hc->n, d, nw);
  memzero(x, sizeof(x));
  for (uint32_t h = 0; h < steps; h++) {
    adrs_words_hash(chain_aw, h);
    write_adrs_and_words(hc, chain_aw, d, nw);
    finish(SLH_ADRS_COMPRESSED + hc->n, d, nw);
  }
}

#define OPT_MAX_TOPS (SLH_MAX_WOTS_LEN * SLH_MAX_N / 4)

// The n = 16 WOTS key's chain ends sized for n = 16 alone (35 chains,
// 560 B) rather than the profile's limits, so a profile that allows larger
// n keeps the n = 16 frame: measured, this removes the up to 0.4% that
// n = 16 loses in such a profile otherwise. On wherever n > 16 is allowed.
#ifndef SLH_HW_TOPS16
#define SLH_HW_TOPS16 (SLH_MAX_N != 16)
#endif
#if SLH_HW_TOPS16
#define OPT16_MAX_TOPS \
  ((SLH_MAX_WOTS_LEN < 35 ? SLH_MAX_WOTS_LEN : 35) * 16 / 4)
#else
#define OPT16_MAX_TOPS OPT_MAX_TOPS
#endif

// SLH_HW_GENERIC_N16: n = 16 chains and FORS leaves through the generic
// routine too (slh_hw_digest_n), to measure what one routine for every n
// would cost. Off by default.
#ifndef SLH_HW_GENERIC_N16
#define SLH_HW_GENERIC_N16 0
#endif

// The whole WOTS key: chain ends kept as words (560 B for SLH-DSA-128s),
// then T_len in one engine pass, no suspend and resume.
MAYBE_UNUSED static void wots_leaf_opt(const slh_hash_ctx *hc, uint8_t *out,
                                       const slh_wots_params *p, uint32_t layer,
                                       uint64_t tree, uint32_t keypair) {
  size_t nw = hc->n / 4;
  unsigned len = p->len, w = p->w;
  if (hc->n % 4 != 0 || len * nw > OPT_MAX_TOPS) {
    slh_wots_leaf_generic(hc, out, p, layer, tree, keypair);
    return;
  }
  slh_adrs a, sk, pk;
  slh_adrs_init(&a, SLH_ADRS_COMPRESSED);
  slh_adrs_set_layer(&a, layer);
  slh_adrs_set_tree(&a, tree);
  pk = a;
  sk = a;
  slh_adrs_set_type(&pk, SLH_ADRS_WOTS_PK);
  slh_adrs_set_word(&pk, 1, keypair);
  slh_adrs_set_type(&sk, SLH_ADRS_WOTS_PRF);
  slh_adrs_set_word(&sk, 1, keypair);
  slh_adrs_set_type(&a, SLH_ADRS_WOTS_HASH);
  slh_adrs_set_word(&a, 1, keypair);
  SLH_UNINIT uint32_t tops[OPT_MAX_TOPS];
  uint32_t prf_aw[6], chain_aw[6], pk_aw[6];
  for (unsigned i = 0; i < len; i++) {
    slh_adrs_set_word(&sk, 2, i);
    slh_adrs_set_word(&a, 2, i);
    adrs_words(&sk, prf_aw);
    adrs_words(&a, chain_aw);
    chain_from_prf(hc, tops + i * nw, prf_aw, chain_aw, w - 1, nw);
  }
  adrs_words(&pk, pk_aw);
  uint32_t d[(SLH_MAX_N + 3) / 4];
  hash_long(hc, pk_aw, tops, len * nw, d, nw);
  store_digest(out, d, hc->n);
}

// F(PRF(SK.seed)) at FORS index idx, the secret never leaving registers.
MAYBE_UNUSED static void fors_leaf_opt(const slh_hash_ctx *hc, uint8_t *out,
                                       slh_adrs *prf, slh_adrs *leaf,
                                       uint32_t idx) {
  size_t nw = hc->n / 4;
  slh_adrs_set_word(prf, 3, idx);
  slh_adrs_set_word(leaf, 3, idx);
  if (hc->n % 4 != 0) {
    uint8_t sk[SLH_MAX_N];
    thash(hc, sk, prf, hc->sk_seed, hc->n);
    thash(hc, out, leaf, sk, hc->n);
    memzero(sk, sizeof(sk));
    return;
  }
  uint32_t prf_aw[6], leaf_aw[6], d[SLH_MAX_N / 4];
  adrs_words(prf, prf_aw);
  adrs_words(leaf, leaf_aw);
  uint32_t x[SLH_MAX_N / 4];
  for (size_t i = 0; i < nw; i++) x[i] = load_le32(hc->sk_seed + 4 * i);
  count(2, SLH_ADRS_COMPRESSED + hc->n);
  write_adrs_and_words(hc, prf_aw, x, nw);
  finish(SLH_ADRS_COMPRESSED + hc->n, d, nw);
  write_adrs_and_words(hc, leaf_aw, d, nw);
  finish(SLH_ADRS_COMPRESSED + hc->n, d, nw);
  store_digest(out, d, hc->n);
  memzero(x, sizeof(x));
}

#if SLH_HW_STEPS
#if HW_MAIN
const slh_hash_vt slh_hash_sha2_hw_opt = {
    .msg_family = SLH_MSG_FAMILY_SHA2,
    .name = "sha2-hw-opt",
    .adrs_layout = SLH_ADRS_COMPRESSED,
    .seed = seed,
    .thash = thash,
    .t_begin = t_begin,
    .t_absorb = t_absorb,
    .t_finish = t_finish,
    .chain = chain,
    .wots_leaf = wots_leaf_opt,
    .fors_leaf = fors_leaf_opt,
};
#endif
#endif

// Tree height in ADRSc bytes 14..17 (top of word 3, bottom of word 4).
INLINE void adrs_words_height(uint32_t aw[6], uint32_t z) {
  aw[3] =
      (aw[3] & 0xffff) | ((z >> 24) & 0xff) << 16 | ((z >> 16) & 0xff) << 24;
  aw[4] = (aw[4] & 0xffff0000u) | ((z >> 8) & 0xff) | (z & 0xff) << 8;
}

INLINE void store_words(uint8_t *out, const uint32_t *w, size_t nw) {
  for (size_t i = 0; i < nw; i++) store_le32(out + 4 * i, w[i]);
}

// One F or PRF digest of ADRSc || x (n bytes) into d: the seed block,
// then the data block (FIPS 205).
INLINE void fdig(const slh_hash_ctx *hc, const uint32_t aw[6],
                 const uint32_t *x, size_t nw, uint32_t *d) {
  write_adrs_and_words(hc, aw, x, nw);
  finish(SLH_ADRS_COMPRESSED + hc->n, d, nw);
}

// The whole FORS / PORS+FP tree in the driver: each leaf PRF then F with
// the secret in registers, nodes from a stack of words, the height and
// index patched into the address words, and the same nodes in the same
// order as the core's treehash, so the auth path and Octopus nodes come
// out as they would there.
INLINE bool fors_tree_body(const slh_hash_ctx *hc, uint8_t *root,
                           unsigned height, uint32_t offset,
                           const slh_adrs *prf, const slh_adrs *node,
                           const slh_tree_out *out) {
  size_t n = hc->n, nw = n / 4;
  if (n % 4 != 0 || prf->len != SLH_ADRS_COMPRESSED || height > 24) {
    return false;
  }
  uint32_t prf_aw[6], node_aw[6];
  adrs_words(prf, prf_aw);
  adrs_words(node, node_aw);
  SLH_UNINIT uint32_t sk[SLH_MAX_N / 4], d[SLH_MAX_N / 4];
  SLH_UNINIT uint32_t pair[2 * SLH_MAX_N / 4];
  SLH_UNINIT uint32_t stack[24][SLH_MAX_N / 4];
  for (size_t i = 0; i < nw; i++) sk[i] = load_le32(hc->sk_seed + 4 * i);
  uint32_t leaves = 1u << height;
  count(2 * leaves, SLH_ADRS_COMPRESSED + n);
  count(leaves - 1, SLH_ADRS_COMPRESSED + 2 * n);
  for (uint32_t i = 0; i < leaves; i++) {
    adrs_words_hash(prf_aw, offset + i);
    fdig(hc, prf_aw, sk, nw, d);
    adrs_words_height(node_aw, 0);
    adrs_words_hash(node_aw, offset + i);
    fdig(hc, node_aw, d, nw, pair + nw);
    uint32_t idx = i;
    for (unsigned level = 0;; level++, idx >>= 1) {
      const uint32_t *cur = pair + nw;
      if (out->auth != NULL && idx == ((out->auth_leaf >> level) ^ 1)) {
        store_words(out->auth + level * n, cur, nw);
      }
      if (level == height) {
        store_words(root, cur, nw);
        memzero(sk, sizeof(sk));
        memzero(d, sizeof(d));
        return true;
      }
      if (out->oct_out != NULL) {
        uint16_t e = out->oct_next[level];
        if (e < out->oct_first[level + 1] && out->oct_node[e] == idx) {
          store_words(out->oct_out + e * n, cur, nw);
          out->oct_next[level] = e + 1;
        }
      }
      if ((idx & 1) == 0) {
        for (size_t w = 0; w < nw; w++) stack[level][w] = cur[w];
        break;
      }
      for (size_t w = 0; w < nw; w++) pair[w] = stack[level][w];
      adrs_words_height(node_aw, level + 1);
      adrs_words_hash(node_aw, (offset >> (level + 1)) + (idx >> 1));
      write_adrs_and_words(hc, node_aw, pair, 2 * nw);
      finish(SLH_ADRS_COMPRESSED + 2 * n, pair + nw, nw);
    }
  }
  return false;  // not reached: the last leaf returns at level == height
}

MAYBE_UNUSED static bool fors_tree_opt(const slh_hash_ctx *hc, uint8_t *root,
                                       unsigned height, uint32_t offset,
                                       const slh_adrs *prf,
                                       const slh_adrs *node,
                                       const slh_tree_out *out, bool bulk) {
  if (bulk) return false;  // the HASH backends have no bulk secrets
  return fors_tree_body(hc, root, height, offset, prf, node, out);
}

#if SLH_HW_STEPS
// sha2-hw-opt2 with the fors_tree slot.
#if HW_MAIN
const slh_hash_vt slh_hash_sha2_hw_opt3 = {
    .msg_family = SLH_MSG_FAMILY_SHA2,
    .name = "sha2-hw-opt3",
    .adrs_layout = SLH_ADRS_COMPRESSED,
    .seed = seed,
    .thash = thash,
    .t_begin = t_begin,
    .t_absorb = t_absorb,
    .t_finish = t_finish,
    .chain = chain,
    .wots_leaf = wots_leaf_opt,
    .fors_leaf = fors_leaf_opt,
    .fors_tree = fors_tree_opt,
    .opt_tree = true,
};
#endif
#endif

#if SLH_HW_STEPS
// sha2-hw-opt with the core's streamlined treehash (opt_tree).
#if HW_MAIN
const slh_hash_vt slh_hash_sha2_hw_opt2 = {
    .msg_family = SLH_MSG_FAMILY_SHA2,
    .name = "sha2-hw-opt2",
    .adrs_layout = SLH_ADRS_COMPRESSED,
    .seed = seed,
    .thash = thash,
    .t_begin = t_begin,
    .t_absorb = t_absorb,
    .t_finish = t_finish,
    .chain = chain,
    .wots_leaf = wots_leaf_opt,
    .fors_leaf = fors_leaf_opt,
    .opt_tree = true,
};
#endif
#endif

// ---------------------------------------------------------------------------
// sha2-hw-opt4: sha2-hw-opt3 with the WOTS chain steps in assembly
// (slh_hw_chain16, slh_hw_chain_thumb2.S): the chain value stays in
// registers for the whole chain, whatever the compiler does around it.
// Same outputs as sha2-hw-opt3.
// ---------------------------------------------------------------------------

// The digests in C (default), or with SLH_HW_C = 0 from
// slh_hw_chain_thumb2.S. The C at -O2 (build.rs) with the two fixed
// register bursts below as inline assembly measured 2.5 to 4.0% faster
// than the assembly at -Os, and 1.1 to 2.9 points faster than it at -O2
// (core/tools/slh_experiments.py, set c-final), for about 1 KB of flash.
#ifndef SLH_HW_C
#define SLH_HW_C 1
#endif
// With SLH_HW_C: the context restore and the seed block as inline
// assembly. In C, GCC copies the context through FPU registers in a loop
// and reloads the seed block word by word from a stack copy.
#ifndef SLH_HW_C_ASM_RESTORE
#define SLH_HW_C_ASM_RESTORE 1
#endif
#ifndef SLH_HW_C_ASM_SEED
#define SLH_HW_C_ASM_SEED 1
#endif

#if SLH_HW_C
// ---------------------------------------------------------------------------
// The digests of slh_hw_chain_thumb2.S in C (SLH_HW_C = 1), the same steps
// and the same names, for the host mock and the device alike. The value is
// kept in scalars (v0..v7), not an array, so the compiler can keep it in
// registers across the engine runs; the peripheral is written as the
// assembly writes it: CR and STR without reading them back, the context in
// 64-bit pairs.
// ---------------------------------------------------------------------------

#ifdef SLH_HW_MOCK
#define C_INIT() hw_init()
#define C_DCAL16() hw_dcal(16)
INLINE void c_restore(const uint32_t ctx[22], uint32_t w0) {
  // The mock's context is the seed block (seed_ctx); one captured with
  // its first word (sha2-hw-ctx-exact) resumes with that word.
  hw_init();
  for (int i = 0; i < 16; i++) hw_din(ctx[i]);
  hw_din(ctx[17] != 0 ? ctx[16] : w0);
}
#else
#if SLH_HW_CR_ONCE
#define C_INIT() (HASH->CR = CR_SHA256_BYTES | HASH_CR_INIT)
#else
#define C_INIT()                               \
  do {                                         \
    HASH->CR = CR_SHA256_BYTES;                \
    HASH->CR = CR_SHA256_BYTES | HASH_CR_INIT; \
  } while (0)
#endif
#define C_DCAL16()                                         \
  do {                                                     \
    HASH->STR = 16 << HASH_STR_NBLW_Pos;                   \
    HASH->STR = (16 << HASH_STR_NBLW_Pos) | HASH_STR_DCAL; \
  } while (0)
INLINE void c_restore(const uint32_t ctx[22], uint32_t w0) {
  C_INIT();
#if SLH_HW_C_ASM_RESTORE
  // CSR0..21 as 11 ldrd/strd pairs in one burst (CSR1 = w0): the compiler
  // makes a loop through the FPU registers of the same copy in C.
  volatile uint32_t *csr = &HASH->CSR[0];
  uint32_t a, b;
  // One line per instruction, no assembler loop: the compiler sizes an asm
  // statement by its lines, and a short branch over an underestimated one
  // does not assemble.
#define ASM_CSR_PAIR(off)            \
  "ldrd %[a], %[b], [%[src], #" #off \
  "]\n"                              \
  "strd %[a], %[b], [%[csr], #" #off "]\n"
  __asm volatile(
      "ldr %[a], [%[src]]\n"
      "strd %[a], %[w0], [%[csr]]\n" ASM_CSR_PAIR(8) ASM_CSR_PAIR(16)
          ASM_CSR_PAIR(24) ASM_CSR_PAIR(32) ASM_CSR_PAIR(40) ASM_CSR_PAIR(48)
              ASM_CSR_PAIR(56) ASM_CSR_PAIR(64) ASM_CSR_PAIR(72)
                  ASM_CSR_PAIR(80)
      : [a] "=&r"(a), [b] "=&r"(b)
      : [src] "r"(ctx), [csr] "r"(csr), [w0] "r"(w0)
      : "memory");
#undef ASM_CSR_PAIR
#else
  // CSR0..21 in pairs (CSR1 = w0).
  volatile uint64_t *csr = (volatile uint64_t *)&HASH->CSR[0];
  const uint64_t *src = (const uint64_t *)ctx;
  csr[0] = (uint64_t)ctx[0] | (uint64_t)w0 << 32;
#pragma GCC unroll 10
  for (int i = 1; i < 11; i++) csr[i] = src[i];
#endif
}
#endif

// Two words of the seed block, four zero words, into DIN: one line per
// instruction, as in c_restore.
#define ASM_SEED_PAIR(off)           \
  "ldrd %[a], %[b], [%[src], #" #off \
  "]\n"                              \
  "str %[a], [%[din]]\n"             \
  "str %[b], [%[din]]\n"
#define ASM_ZERO4        \
  "str %[a], [%[din]]\n" \
  "str %[a], [%[din]]\n" \
  "str %[a], [%[din]]\n" \
  "str %[a], [%[din]]\n"

// The 64-byte seed block into DIN. n16: the caller is an n = 16 digest,
// whose block is PK.seed in four words and zeros (SLH_HW_SEED_ZEROS).
INLINE void c_seed(const uint32_t seed[16], bool n16) {
#if SLH_HW_SEED_ZEROS
  if (n16) {
#if SLH_HW_C_ASM_SEED && !defined(SLH_HW_MOCK)
    volatile uint32_t *din = &HASH->DIN;
    uint32_t a, b;
    __asm volatile(ASM_SEED_PAIR(0) ASM_SEED_PAIR(
                       8) "mov %[a], #0\n" ASM_ZERO4 ASM_ZERO4 ASM_ZERO4
                   : [a] "=&r"(a), [b] "=&r"(b)
                   : [src] "r"(seed), [din] "r"(din)
                   : "memory");
#else
    hw_din(seed[0]);
    hw_din(seed[1]);
    hw_din(seed[2]);
    hw_din(seed[3]);
#pragma GCC unroll 12
    for (int i = 0; i < 12; i++) hw_din(0);
#endif
    return;
  }
#else
  (void)n16;
#endif
#if SLH_HW_C_ASM_SEED && !defined(SLH_HW_MOCK)
  // 8 ldrd and 16 str, as the assembly: the compiler instead keeps the
  // (loop-invariant) block in a stack copy and reloads it word by word.
  volatile uint32_t *din = &HASH->DIN;
  uint32_t a, b;
  __asm volatile(ASM_SEED_PAIR(0) ASM_SEED_PAIR(8) ASM_SEED_PAIR(16)
                     ASM_SEED_PAIR(24) ASM_SEED_PAIR(32) ASM_SEED_PAIR(40)
                         ASM_SEED_PAIR(48) ASM_SEED_PAIR(56)
                 : [a] "=&r"(a), [b] "=&r"(b)
                 : [src] "r"(seed), [din] "r"(din)
                 : "memory");
#else
  // Unrolled, as the assembly writes it (-O2 keeps the loop).
#pragma GCC unroll 16
  for (int i = 0; i < 16; i++) hw_din(seed[i]);
#endif
}

// The seed block, or the saved context with ADRSc word 0 pending; then
// ADRSc words 1..4 (word 4 with the top half of the hash address rh).
INLINE void c_begin(bool ctx, bool n16, const uint32_t *sc,
                    const uint32_t aw[6], uint32_t rh) {
  if (ctx) {
    c_restore(sc, aw[0]);
  } else {
    C_INIT();
    c_seed(sc, n16);
    hw_din(aw[0]);
  }
  wait_flag(HASH_FLAG_DINIS);
  hw_din(aw[1]);
  hw_din(aw[2]);
  hw_din(aw[3]);
  hw_din((aw[4] & 0xffff) | rh << 16);
}

// The digest's first 16 bytes after a 2-byte tail.
#define C_FINISH(v0, v1, v2, v3) \
  do {                           \
    C_DCAL16();                  \
    wait_flag(HASH_FLAG_DCIS);   \
    v0 = __REV(hw_hr(0));        \
    v1 = __REV(hw_hr(1));        \
    v2 = __REV(hw_hr(2));        \
    v3 = __REV(hw_hr(3));        \
  } while (0)

// F or PRF of a 16-byte value in v0..v3, in place.
#define C_DIGEST4(ctx, sc, aw, rh, v0, v1, v2, v3) \
  do {                                             \
    c_begin(ctx, true, sc, aw, rh);                \
    hw_din(rh >> 16 | v0 << 16);                   \
    hw_din(v0 >> 16 | v1 << 16);                   \
    hw_din(v1 >> 16 | v2 << 16);                   \
    hw_din(v2 >> 16 | v3 << 16);                   \
    hw_din(v3 >> 16);                              \
    C_FINISH(v0, v1, v2, v3);                      \
  } while (0)

INLINE void c_chain16(bool ctx, uint32_t d[4], const uint32_t aw[6],
                      const uint32_t *sc, uint32_t h, uint32_t steps) {
  uint32_t v0 = d[0], v1 = d[1], v2 = d[2], v3 = d[3];
  for (uint32_t end = h + steps; h != end; h++) {
    uint32_t rh = __REV(h);
    C_DIGEST4(ctx, sc, aw, rh, v0, v1, v2, v3);
  }
  d[0] = v0;
  d[1] = v1;
  d[2] = v2;
  d[3] = v3;
}

INLINE void c_fors_leaf16(bool ctx, uint32_t out[4], const uint32_t prf_aw[6],
                          const uint32_t leaf_aw[6], const uint32_t sk[4],
                          const uint32_t *sc, uint32_t idx) {
  uint32_t v0 = sk[0], v1 = sk[1], v2 = sk[2], v3 = sk[3];
  uint32_t rh = __REV(idx);
  C_DIGEST4(ctx, sc, prf_aw, rh, v0, v1, v2, v3);
  C_DIGEST4(ctx, sc, leaf_aw, rh, v0, v1, v2, v3);
  out[0] = v0;
  out[1] = v1;
  out[2] = v2;
  out[3] = v3;
}

INLINE void c_h16(bool ctx, uint32_t out[4], const uint32_t aw[6],
                  const uint32_t pair[8], const uint32_t *sc, uint32_t h) {
  uint32_t rh = __REV(h);
  c_begin(ctx, true, sc, aw, rh);
  uint32_t carry = rh >> 16;
#pragma GCC unroll 8
  for (int i = 0; i < 8; i++) {
    hw_din(carry | pair[i] << 16);
    carry = pair[i] >> 16;
  }
  hw_din(carry);
  uint32_t v0, v1, v2, v3;
  C_FINISH(v0, v1, v2, v3);
  out[0] = v0;
  out[1] = v1;
  out[2] = v2;
  out[3] = v3;
}

// Any even n (slh_hw_digest_n): the value through memory, as there.
INLINE void c_digest_n(bool ctx, uint32_t *d, const uint32_t aw[6],
                       const uint32_t *sc, uint32_t h, uint32_t steps,
                       uint32_t n) {
  uint32_t t[8] = {0};
  for (uint32_t end = h + steps; h != end; h++) {
    uint32_t rh = __REV(h);
    c_begin(ctx, false, sc, aw, rh);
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

#if HW_MAIN
void slh_hw_chain16(uint32_t d[4], const uint32_t aw[6],
                    const uint32_t seed[16], uint32_t h, uint32_t steps,
                    uintptr_t hash) {
  (void)hash;
  c_chain16(false, d, aw, seed, h, steps);
}
#endif
#if !HW_MAIN
void slh_hw_chain16_ctx(uint32_t d[4], const uint32_t aw[6],
                        const uint32_t ctx[22], uint32_t h, uint32_t steps,
                        uintptr_t hash) {
  (void)hash;
  c_chain16(true, d, aw, ctx, h, steps);
}
#endif
#if HW_MAIN
void slh_hw_fors_leaf16(uint32_t out[4], const uint32_t prf_aw[6],
                        const uint32_t leaf_aw[6], const uint32_t sk[4],
                        const uint32_t seed[16], uint32_t idx, uintptr_t hash) {
  (void)hash;
  c_fors_leaf16(false, out, prf_aw, leaf_aw, sk, seed, idx);
}
#endif
#if !HW_MAIN
void slh_hw_fors_leaf16_ctx(uint32_t out[4], const uint32_t prf_aw[6],
                            const uint32_t leaf_aw[6], const uint32_t sk[4],
                            const uint32_t ctx[22], uint32_t idx,
                            uintptr_t hash) {
  (void)hash;
  c_fors_leaf16(true, out, prf_aw, leaf_aw, sk, ctx, idx);
}
#endif
#if HW_MAIN
void slh_hw_h16(uint32_t out[4], const uint32_t aw[6], const uint32_t pair[8],
                const uint32_t seed[16], uint32_t h, uintptr_t hash) {
  (void)hash;
  c_h16(false, out, aw, pair, seed, h);
}
#endif
#if !HW_MAIN
void slh_hw_h16_ctx(uint32_t out[4], const uint32_t aw[6],
                    const uint32_t pair[8], const uint32_t ctx[22], uint32_t h,
                    uintptr_t hash) {
  (void)hash;
  c_h16(true, out, aw, pair, ctx, h);
}
#endif
#if !HW_MAIN
void slh_hw_restore_ctx(const uint32_t ctx[22], uint32_t w0, uintptr_t hash) {
  (void)hash;
  c_restore(ctx, w0);
}
#endif
#if HW_MAIN
void slh_hw_digest_n(uint32_t *d, const uint32_t aw[6], const uint32_t seed[16],
                     uint32_t h, uint32_t steps, uintptr_t hash, uint32_t n) {
  (void)hash;
  c_digest_n(false, d, aw, seed, h, steps, n);
}
#endif
#if !HW_MAIN
void slh_hw_digest_n_ctx(uint32_t *d, const uint32_t aw[6],
                         const uint32_t ctx[22], uint32_t h, uint32_t steps,
                         uintptr_t hash, uint32_t n) {
  (void)hash;
  c_digest_n(true, d, aw, ctx, h, steps, n);
}
#endif

#elif defined(SLH_HW_MOCK)
// The host has no Thumb-2: the same steps in C, on the mock.
#if HW_MAIN
void slh_hw_chain16(uint32_t d[4], const uint32_t aw_in[6],
                    const uint32_t seed[16], uint32_t h, uint32_t steps,
                    uintptr_t hash) {
  (void)hash;
  uint32_t aw[6];
  memcpy(aw, aw_in, sizeof(aw));
  for (uint32_t i = 0; i < steps; i++) {
    adrs_words_hash(aw, h + i);
    hw_init();
    for (int j = 0; j < 16; j++) hw_din(seed[j]);
    write_adrs_and_words_seeded(aw, d, 4);
    finish(SLH_ADRS_COMPRESSED + 16, d, 4);
  }
}
#endif

// One digest of seed block || ADRSc (hash address h) || xw words of data.
static void mock_digest(const uint32_t aw_in[6], const uint32_t seed[16],
                        uint32_t h, const uint32_t *x, size_t xw,
                        uint32_t d[4]) {
  uint32_t aw[6];
  memcpy(aw, aw_in, sizeof(aw));
  adrs_words_hash(aw, h);
  hw_init();
  for (int j = 0; j < 16; j++) hw_din(seed[j]);
  write_adrs_and_words_seeded(aw, x, xw);
  finish(SLH_ADRS_COMPRESSED + 4 * xw, d, 4);
}

#if HW_MAIN
void slh_hw_fors_leaf16(uint32_t out[4], const uint32_t prf_aw[6],
                        const uint32_t leaf_aw[6], const uint32_t sk[4],
                        const uint32_t seed[16], uint32_t idx, uintptr_t hash) {
  (void)hash;
  uint32_t t[4];
  mock_digest(prf_aw, seed, idx, sk, 4, t);
  mock_digest(leaf_aw, seed, idx, t, 4, out);
}
#endif

#if HW_MAIN
void slh_hw_h16(uint32_t out[4], const uint32_t aw[6], const uint32_t pair[8],
                const uint32_t seed[16], uint32_t h, uintptr_t hash) {
  (void)hash;
  mock_digest(aw, seed, h, pair, 8, out);
}
#endif

// The mock has no context registers: its context is the seed block itself
// (seed_ctx), so the context digests are the padded ones.
// A context of sha2-hw-ctx-exact carries the first word it was taken with
// (ctx[16], marked by ctx[17]) and the mock resumes with that, as the
// engine would: a context picked for the wrong address gives a wrong digest
// here too.
#define MOCK_CTX_AW(name, aw, ctx) \
  uint32_t name[6];                \
  memcpy(name, aw, sizeof(name));  \
  if ((ctx)[17] != 0) name[0] = (ctx)[16]

#if !HW_MAIN
void slh_hw_restore_ctx(const uint32_t ctx[22], uint32_t w0, uintptr_t hash) {
  (void)hash;
  hw_init();
  for (int j = 0; j < 16; j++) hw_din(ctx[j]);
  hw_din(ctx[17] != 0 ? ctx[16] : w0);
}
#endif

#if !HW_MAIN
void slh_hw_chain16_ctx(uint32_t d[4], const uint32_t aw[6],
                        const uint32_t ctx[22], uint32_t h, uint32_t steps,
                        uintptr_t hash) {
  MOCK_CTX_AW(a, aw, ctx);
  slh_hw_chain16(d, a, ctx, h, steps, hash);
}
#endif

#if !HW_MAIN
void slh_hw_fors_leaf16_ctx(uint32_t out[4], const uint32_t prf_aw[6],
                            const uint32_t leaf_aw[6], const uint32_t sk[4],
                            const uint32_t ctx[22], uint32_t idx,
                            uintptr_t hash) {
  MOCK_CTX_AW(p, prf_aw, ctx);
  MOCK_CTX_AW(l, leaf_aw, ctx);
  slh_hw_fors_leaf16(out, p, l, sk, ctx, idx, hash);
}
#endif

#if !HW_MAIN
void slh_hw_h16_ctx(uint32_t out[4], const uint32_t aw[6],
                    const uint32_t pair[8], const uint32_t ctx[22], uint32_t h,
                    uintptr_t hash) {
  MOCK_CTX_AW(a, aw, ctx);
  slh_hw_h16(out, a, pair, ctx, h, hash);
}
#endif

// slh_hw_digest_n: the value shifted by two bytes after ADRSc, its last
// word the carry alone (n % 4 = 0) or the carry and the last two bytes.
#if HW_MAIN
void slh_hw_digest_n(uint32_t *d, const uint32_t aw_in[6],
                     const uint32_t seed[16], uint32_t h, uint32_t steps,
                     uintptr_t hash, uint32_t n) {
  (void)hash;
  uint32_t aw[6], t[8];
  memcpy(aw, aw_in, sizeof(aw));
  for (uint32_t i = 0; i < steps; i++) {
    adrs_words_hash(aw, h + i);
    hw_init();
    for (int j = 0; j < 16; j++) hw_din(seed[j]);
    hw_din(aw[0]);
    wait_flag(HASH_FLAG_DINIS);
    for (int j = 1; j < 5; j++) hw_din(aw[j]);
    uint32_t carry = aw[5] & 0xffff;
    for (uint32_t j = 0; j < n / 4; j++) {
      hw_din(carry | (d[j] << 16));
      carry = d[j] >> 16;
    }
    if (n % 4 != 0) carry |= (d[n / 4] & 0xffff) << 16;
    hw_din(carry);
    finish(SLH_ADRS_COMPRESSED + n, t, (n + 3) / 4);
    for (uint32_t j = 0; j < n / 4; j++) d[j] = t[j];
    if (n % 4 != 0) d[n / 4] = (d[n / 4] & 0xffff0000) | (t[n / 4] & 0xffff);
  }
}
#endif

#if !HW_MAIN
void slh_hw_digest_n_ctx(uint32_t *d, const uint32_t aw[6],
                         const uint32_t ctx[22], uint32_t h, uint32_t steps,
                         uintptr_t hash, uint32_t n) {
  MOCK_CTX_AW(a, aw, ctx);
  slh_hw_digest_n(d, a, ctx, h, steps, hash, n);
}
#endif
#else
// The assembly (slh_hw_chain_thumb2.S); declared at the top.
#endif

// The assembly digests of sha2-hw-seed-replay-236c (ctx = false) or
// sha2-hw-ctx (ctx = true: resumed from hc->pre.hw_ctx). ctx is a constant
// at every call site of the _impl functions below, so each backend gets
// its own straight-line copy.
INLINE void hw_chain(bool ctx, const slh_hash_ctx *hc, uint32_t d[4],
                     const uint32_t aw[6], uint32_t h, uint32_t steps) {
#if SLH_HW_GENERIC_N16
  if (ctx) {
    slh_hw_digest_n_ctx(d, aw, ctx_words(hc, aw[0]), h, steps, HW_BASE, 16);
  } else {
    slh_hw_digest_n(d, aw, hc->pre.hw_block, h, steps, HW_BASE, 16);
  }
  return;
#endif
  if (ctx) {
    slh_hw_chain16_ctx(d, aw, ctx_words(hc, aw[0]), h, steps, HW_BASE);
  } else {
    slh_hw_chain16(d, aw, hc->pre.hw_block, h, steps, HW_BASE);
  }
}

INLINE void hw_fors_leaf(bool ctx, const slh_hash_ctx *hc, uint32_t out[4],
                         const uint32_t prf_aw[6], const uint32_t leaf_aw[6],
                         const uint32_t sk[4], uint32_t idx) {
#if SLH_HW_GENERIC_N16
  for (int i = 0; i < 4; i++) out[i] = sk[i];
  hw_chain(ctx, hc, out, prf_aw, idx, 1);
  hw_chain(ctx, hc, out, leaf_aw, idx, 1);
  return;
#endif
#if SLH_HW_CTX_EXACT
  // One routine, one context: both addresses are in the same layer and
  // tree, so their first words agree. If they ever did not, two digests.
  if (ctx && hc->pre.hw_ctx_exact && prf_aw[0] != leaf_aw[0]) {
    for (int i = 0; i < 4; i++) out[i] = sk[i];
    hw_chain(ctx, hc, out, prf_aw, idx, 1);
    hw_chain(ctx, hc, out, leaf_aw, idx, 1);
    return;
  }
#endif
  if (ctx) {
    slh_hw_fors_leaf16_ctx(out, prf_aw, leaf_aw, sk, ctx_words(hc, prf_aw[0]),
                           idx, HW_BASE);
  } else {
    slh_hw_fors_leaf16(out, prf_aw, leaf_aw, sk, hc->pre.hw_block, idx,
                       HW_BASE);
  }
}

INLINE void hw_h(bool ctx, const slh_hash_ctx *hc, uint32_t out[4],
                 const uint32_t aw[6], const uint32_t pair[8], uint32_t h) {
  if (ctx) {
    slh_hw_h16_ctx(out, aw, pair, ctx_words(hc, aw[0]), h, HW_BASE);
  } else {
    slh_hw_h16(out, aw, pair, hc->pre.hw_block, h, HW_BASE);
  }
}

#if HW_ANY_N
// Other n (even, 16 < n <= 32) in assembly too (slh_hw_digest_n): taken
// once per chain, WOTS key or FORS leaf, so n = 16 keeps its own routines
// and pays only this check per call (none in an n = 16 profile).
INLINE bool hw_n_asm(const slh_hash_ctx *hc) {
  return hc->n % 2 == 0 && hc->n <= 32;
}

INLINE void hw_digest_n(bool ctx, const slh_hash_ctx *hc, uint32_t *d,
                        const uint32_t aw[6], uint32_t h, uint32_t steps) {
  if (ctx) {
    slh_hw_digest_n_ctx(d, aw, ctx_words(hc, aw[0]), h, steps, HW_BASE, hc->n);
  } else {
    slh_hw_digest_n(d, aw, hc->pre.hw_block, h, steps, HW_BASE, hc->n);
  }
}

// n bytes as the words slh_hw_digest_n takes (the last half word in the
// low half for n % 4 = 2).
INLINE void load_n(uint32_t *d, const uint8_t *in, size_t n) {
  for (size_t i = 0; i < n / 4; i++) d[i] = load_le32(in + 4 * i);
  if (n % 4 != 0) d[n / 4] = (uint32_t)in[n - 2] | (uint32_t)in[n - 1] << 8;
}

// The WOTS key for other n: per chain PRF and the chain in assembly, the
// chain ends packed as bytes, then T_len (in one pass for whole words).
static void wots_leaf_n(bool ctx, const slh_hash_ctx *hc, uint8_t *out,
                        const slh_wots_params *p, uint32_t layer, uint64_t tree,
                        uint32_t keypair) {
  size_t n = hc->n;
  unsigned len = p->len, w = p->w;
  slh_adrs a, sk, pk;
  slh_adrs_init(&a, SLH_ADRS_COMPRESSED);
  slh_adrs_set_layer(&a, layer);
  slh_adrs_set_tree(&a, tree);
  pk = a;
  sk = a;
  slh_adrs_set_type(&pk, SLH_ADRS_WOTS_PK);
  slh_adrs_set_word(&pk, 1, keypair);
  slh_adrs_set_type(&sk, SLH_ADRS_WOTS_PRF);
  slh_adrs_set_word(&sk, 1, keypair);
  slh_adrs_set_type(&a, SLH_ADRS_WOTS_HASH);
  slh_adrs_set_word(&a, 1, keypair);
  SLH_UNINIT uint32_t tops[OPT_MAX_TOPS];
  uint32_t prf_aw[6], chain_aw[6], d[(SLH_MAX_N + 3) / 4];
  count(len * w, SLH_ADRS_COMPRESSED + n);
  for (unsigned i = 0; i < len; i++) {
    slh_adrs_set_word(&sk, 2, i);
    slh_adrs_set_word(&a, 2, i);
    adrs_words(&sk, prf_aw);
    adrs_words(&a, chain_aw);
    load_n(d, hc->sk_seed, n);
    hw_digest_n(ctx, hc, d, prf_aw, 0, 1);
    hw_digest_n(ctx, hc, d, chain_aw, 0, w - 1);
    store_digest((uint8_t *)tops + i * n, d, n);
  }
  memzero(d, sizeof(d));
  slh_stream st;
  t_begin(&st, hc, &pk);
  t_absorb(&st, (const uint8_t *)tops, len * n);
  t_finish(&st, out);
}

// A chain for other n, one copy for both backends.
__attribute__((noinline)) static void chain_n(bool ctx, const slh_hash_ctx *hc,
                                              uint8_t *out, const uint8_t *in,
                                              const slh_adrs *adrs,
                                              uint32_t start_idx,
                                              uint32_t steps) {
  if (adrs->len != SLH_ADRS_COMPRESSED || !hw_n_asm(hc)) {
    // No parameter set comes here (odd n): the core's generic chain.
    slh_chain_generic(hc, out, in, adrs, start_idx, steps);
    return;
  }
  uint32_t aw[6], d[(SLH_MAX_N + 3) / 4];
  adrs_words(adrs, aw);
  load_n(d, in, hc->n);
  count(steps, SLH_ADRS_COMPRESSED + hc->n);
  hw_digest_n(ctx, hc, d, aw, start_idx, steps);
  store_digest(out, d, hc->n);
  memzero(d, sizeof(d));
}

// F(PRF(SK.seed)) at FORS index idx for other n, one copy for both.
__attribute__((noinline)) static void fors_leaf_n(bool ctx,
                                                  const slh_hash_ctx *hc,
                                                  uint8_t *out, slh_adrs *prf,
                                                  slh_adrs *leaf,
                                                  uint32_t idx) {
  slh_adrs_set_word(prf, 3, idx);
  slh_adrs_set_word(leaf, 3, idx);
  uint32_t d[(SLH_MAX_N + 3) / 4];
  if (prf->len != SLH_ADRS_COMPRESSED || !hw_n_asm(hc)) {
    // Odd n: PRF and F one digest at a time.
    uint8_t *sk = (uint8_t *)d;
    thash(hc, sk, prf, hc->sk_seed, hc->n);
    thash(hc, out, leaf, sk, hc->n);
  } else {
    uint32_t prf_aw[6], leaf_aw[6];
    adrs_words(prf, prf_aw);
    adrs_words(leaf, leaf_aw);
    load_n(d, hc->sk_seed, hc->n);
    count(2, SLH_ADRS_COMPRESSED + hc->n);
    hw_digest_n(ctx, hc, d, prf_aw, idx, 1);
    hw_digest_n(ctx, hc, d, leaf_aw, idx, 1);
    store_digest(out, d, hc->n);
  }
  memzero(d, sizeof(d));
}
#endif

INLINE void chain_asm_impl(bool ctx, const slh_hash_ctx *hc, uint8_t *out,
                           const uint8_t *in, const slh_adrs *adrs,
                           uint32_t start_idx, uint32_t steps) {
#if HW_ANY_N
  if (hc->n != 16 || adrs->len != SLH_ADRS_COMPRESSED) {
    chain_n(ctx, hc, out, in, adrs, start_idx, steps);
    return;
  }
#endif
  uint32_t aw[6], d[4];
  adrs_words(adrs, aw);
  for (size_t i = 0; i < 4; i++) d[i] = load_le32(in + 4 * i);
  count(steps, SLH_ADRS_COMPRESSED + 16);
  hw_chain(ctx, hc, d, aw, start_idx, steps);
  for (size_t i = 0; i < 4; i++) store_le32(out + 4 * i, d[i]);
  memzero(d, sizeof(d));
}

static void chain_asm(const slh_hash_ctx *hc, uint8_t *out, const uint8_t *in,
                      const slh_adrs *adrs, uint32_t start_idx,
                      uint32_t steps) {
  chain_asm_impl(false, hc, out, in, adrs, start_idx, steps);
}

INLINE void wots_leaf_asm_impl(bool ctx, const slh_hash_ctx *hc, uint8_t *out,
                               const slh_wots_params *p, uint32_t layer,
                               uint64_t tree, uint32_t keypair) {
  unsigned len = p->len, w = p->w;
#if HW_ANY_N
  if (hc->n != 16 || len * 4 > OPT16_MAX_TOPS) {
    if (hw_n_asm(hc) && len * hc->n <= 4 * OPT_MAX_TOPS) {
      wots_leaf_n(ctx, hc, out, p, layer, tree, keypair);
      return;
    }
    slh_wots_leaf_generic(hc, out, p, layer, tree, keypair);
    return;
  }
#elif SLH_HW_TOPS16
  if (len * 4 > OPT16_MAX_TOPS) {
    slh_wots_leaf_generic(hc, out, p, layer, tree, keypair);
    return;
  }
#endif
  slh_adrs a, sk, pk;
  slh_adrs_init(&a, SLH_ADRS_COMPRESSED);
  slh_adrs_set_layer(&a, layer);
  slh_adrs_set_tree(&a, tree);
  pk = a;
  sk = a;
  slh_adrs_set_type(&pk, SLH_ADRS_WOTS_PK);
  slh_adrs_set_word(&pk, 1, keypair);
  slh_adrs_set_type(&sk, SLH_ADRS_WOTS_PRF);
  slh_adrs_set_word(&sk, 1, keypair);
  slh_adrs_set_type(&a, SLH_ADRS_WOTS_HASH);
  slh_adrs_set_word(&a, 1, keypair);
  SLH_UNINIT uint32_t tops[OPT16_MAX_TOPS];
  uint32_t prf_aw[6], chain_aw[6], pk_aw[6], x[4];
  for (size_t i = 0; i < 4; i++) x[i] = load_le32(hc->sk_seed + 4 * i);
  count(len * w, SLH_ADRS_COMPRESSED + 16);
  for (unsigned i = 0; i < len; i++) {
    slh_adrs_set_word(&sk, 2, i);
    slh_adrs_set_word(&a, 2, i);
    adrs_words(&sk, prf_aw);
    adrs_words(&a, chain_aw);
    uint32_t *d = tops + i * 4;
    write_adrs_and_words(hc, prf_aw, x, 4);
    finish(SLH_ADRS_COMPRESSED + 16, d, 4);
    hw_chain(ctx, hc, d, chain_aw, 0, w - 1);
  }
  memzero(x, sizeof(x));
  adrs_words(&pk, pk_aw);
  uint32_t d[4];
  hash_long(hc, pk_aw, tops, len * 4, d, 4);
  store_digest(out, d, hc->n);
}

static void wots_leaf_asm(const slh_hash_ctx *hc, uint8_t *out,
                          const slh_wots_params *p, uint32_t layer,
                          uint64_t tree, uint32_t keypair) {
  wots_leaf_asm_impl(false, hc, out, p, layer, tree, keypair);
}

#if SLH_HW_STEPS
#if HW_MAIN
const slh_hash_vt slh_hash_sha2_hw_opt4 = {
    .msg_family = SLH_MSG_FAMILY_SHA2,
    .name = "sha2-hw-opt4",
    .adrs_layout = SLH_ADRS_COMPRESSED,
    .seed = seed,
    .thash = thash,
    .t_begin = t_begin,
    .t_absorb = t_absorb,
    .t_finish = t_finish,
    .chain = chain_asm,
    .wots_leaf = wots_leaf_asm,
    .fors_leaf = fors_leaf_opt,
    .fors_tree = fors_tree_opt,
    .opt_tree = true,
};
#endif
#endif

// ---------------------------------------------------------------------------
// sha2-hw-seed-replay-236c: sha2-hw-opt4 with the FORS / PORS+FP leaves and
// tree nodes in assembly too (slh_hw_fors_leaf16, slh_hw_h16). The tree
// walk stays in C: it picks the next node and copies the auth path and
// Octopus nodes out. Same outputs as sha2-hw-opt3.
// ---------------------------------------------------------------------------

INLINE void fors_leaf_asm_impl(bool ctx, const slh_hash_ctx *hc, uint8_t *out,
                               slh_adrs *prf, slh_adrs *leaf, uint32_t idx) {
#if HW_ANY_N
  if (hc->n != 16 || prf->len != SLH_ADRS_COMPRESSED) {
    fors_leaf_n(ctx, hc, out, prf, leaf, idx);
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
  hw_fors_leaf(ctx, hc, d, prf_aw, leaf_aw, sk, idx);
  for (size_t i = 0; i < 4; i++) store_le32(out + 4 * i, d[i]);
  memzero(sk, sizeof(sk));
}

static void fors_leaf_asm(const slh_hash_ctx *hc, uint8_t *out, slh_adrs *prf,
                          slh_adrs *leaf, uint32_t idx) {
  fors_leaf_asm_impl(false, hc, out, prf, leaf, idx);
}

INLINE bool fors_tree_asm_impl(bool ctx, const slh_hash_ctx *hc, uint8_t *root,
                               unsigned height, uint32_t offset,
                               const slh_adrs *prf, const slh_adrs *node,
                               const slh_tree_out *out, bool bulk) {
  if (bulk) return false;  // the HASH backends have no bulk secrets
  if (hc->n != 16 || prf->len != SLH_ADRS_COMPRESSED || height > 24) {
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
    hw_fors_leaf(ctx, hc, pair + nw, prf_aw, leaf_aw, sk, offset + i);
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
      if (out->oct_out != NULL) {
        uint16_t e = out->oct_next[level];
        if (e < out->oct_first[level + 1] && out->oct_node[e] == idx) {
          store_words(out->oct_out + e * n, cur, nw);
          out->oct_next[level] = e + 1;
        }
      }
      if ((idx & 1) == 0) {
        memcpy(stack[level], cur, 16);
        break;
      }
      memcpy(pair, stack[level], 16);
      adrs_words_height(node_aw, level + 1);
      hw_h(ctx, hc, pair + nw, node_aw, pair,
           (offset >> (level + 1)) + (idx >> 1));
    }
  }
  return false;  // not reached: the last leaf returns at level == height
}

static bool fors_tree_asm(const slh_hash_ctx *hc, uint8_t *root,
                          unsigned height, uint32_t offset, const slh_adrs *prf,
                          const slh_adrs *node, const slh_tree_out *out,
                          bool bulk) {
  return fors_tree_asm_impl(false, hc, root, height, offset, prf, node, out,
                            bulk);
}

#if HW_MAIN
const slh_hash_vt slh_hash_sha2_hw_seed_replay_236c = {
    .msg_family = SLH_MSG_FAMILY_SHA2,
    .name = "sha2-hw-seed-replay-236c",
    .adrs_layout = SLH_ADRS_COMPRESSED,
    .seed = seed,
    .thash = thash,
    .t_begin = t_begin,
    .t_absorb = t_absorb,
    .t_finish = t_finish,
    .chain = chain_asm,
    .wots_leaf = wots_leaf_asm,
    .fors_leaf = fors_leaf_asm,
    .fors_tree = fors_tree_asm,
    .opt_tree = true,
};
#endif

#if !HW_MAIN
// ---------------------------------------------------------------------------
// sha2-hw-ctx: sha2-hw-seed-replay-236c with the assembly digests (chain
// steps, FORS leaves, tree nodes) resumed from a saved HASH context instead
// of the re-sent seed block. Same outputs (FIPS 205). The PRF of each WOTS
// chain, T and the message hash still re-send the block.
//
// The context is CSR0..21 after the seed block and one data word; the
// layout is undocumented (prodtest slh-hw-ctxmap found it), so seed_ctx
// checks it against the padded path and falls back to that on a mismatch.
// ---------------------------------------------------------------------------

#if SLH_HW_CTX_SELFCHECK_WIDE
// One digest of ADRSc || xw words from the seed block and from the context,
// compared on 160 bits (HR0..HR4).
static bool ctx_check_digest(slh_hash_ctx *hc, const uint32_t aw[6],
                             const uint32_t *x, size_t xw) {
  const size_t len = SLH_ADRS_COMPRESSED + 4 * xw;
  uint32_t a[5], b[5];
  hc->pre.hw_ctx_ok = false;
  write_adrs_and_words(hc, aw, x, xw);
  finish(len, a, 5);
  hc->pre.hw_ctx_ok = true;
  write_adrs_and_words(hc, aw, x, xw);
  finish(len, b, 5);
  return memcmp(a, b, sizeof(a)) == 0;
}

// Four first words (a bottom layer with a tree address, the top layer, all
// ones, alternating bits), each with the F and the H length.
static void ctx_selfcheck_wide(slh_hash_ctx *hc) {
  static const uint32_t first[4] = {0xa5c33c00, 0x00000006, 0xffffffff,
                                    0x55aa55aa};
  static const uint32_t x[8] = {0x01234567, 0x89abcdef, 0xfedcba98, 0x76543210,
                                0x0f1e2d3c, 0x4b5a6978, 0x8796a5b4, 0xc3d2e1f0};
  uint32_t aw[6] = {0,          0x07060504, 0x0b0a0908,
                    0x0f0e0d0c, 0x13121110, 0x17161514};
  bool ok = true;
  for (size_t i = 0; i < 4; i++) {
    aw[0] = first[i];
    ok &= ctx_check_digest(hc, aw, x, 4);
    ok &= ctx_check_digest(hc, aw, x, 8);
  }
  hc->pre.hw_ctx_ok = ok;
}
#endif

// exact: contexts per first word (sha2-hw-ctx-exact) instead of the one
// with a pending word to substitute.
static void seed_ctx_any(slh_hash_ctx *hc, bool exact) {
  seed(hc);
#if SLH_HW_CTX_EXACT
  hc->pre.hw_ctx_exact = exact;
  if (exact) {
    // Captured on demand (ctx_exact), under this number.
    if (++g_ctx_key == 0) {
      memzero(g_ctx_slots, sizeof(g_ctx_slots));
      g_ctx_key = 1;
    }
    hc->pre.hw_ctx[0] = g_ctx_key;
  }
#endif
  if (!exact) {
#ifdef SLH_HW_MOCK
    memcpy(hc->pre.hw_ctx, hc->pre.hw_block, sizeof(hc->pre.hw_block));
    hc->pre.hw_ctx[17] = 0;  // resumes with the caller's first word
#else
    start(hc);
    hw_din(0);  // the pending word; each digest writes its own into CSR1
    while (hw_flag(HASH_FLAG_BUSY)) {
    }
    wait_flag(HASH_FLAG_DINIS);
    for (int i = 0; i < HW_CTX_WORDS; i++) hc->pre.hw_ctx[i] = hw_csr_read(i);
#endif
  }
#ifdef SLH_HW_MOCK
  hc->pre.hw_ctx_ok = true;
#else
  // Known answer: two chain steps both ways, from a fixed address and value.
  static const uint32_t aw[6] = {0x03020100, 0x07060504, 0x0b0a0908,
                                 0x0f0e0d0c, 0x13121110, 0x17161514};
  uint32_t a[4] = {1, 2, 3, 4}, b[4] = {1, 2, 3, 4};
  hc->pre.hw_ctx_ok = true;
#if HW_ANY_N && SLH_HW_SEED_ZEROS
  // slh_hw_chain16 then takes the n = 16 seed block for granted.
  if (hc->n != 16) {
    slh_hw_digest_n(a, aw, hc->pre.hw_block, 7, 2, HW_BASE, 16);
    slh_hw_digest_n_ctx(b, aw, ctx_words(hc, aw[0]), 7, 2, HW_BASE, 16);
  } else
#endif
  {
    hw_chain(false, hc, a, aw, 7, 2);
    hw_chain(true, hc, b, aw, 7, 2);
  }
  hc->pre.hw_ctx_ok = memcmp(a, b, sizeof(a)) == 0;
#endif
#if SLH_HW_CTX_SELFCHECK_WIDE
  if (hc->pre.hw_ctx_ok) ctx_selfcheck_wide(hc);
#endif
}

static void seed_ctx(slh_hash_ctx *hc) { seed_ctx_any(hc, false); }

#if SLH_HW_CTX_EXACT
static void seed_ctx_exact(slh_hash_ctx *hc) { seed_ctx_any(hc, true); }
#endif

static void chain_ctx(const slh_hash_ctx *hc, uint8_t *out, const uint8_t *in,
                      const slh_adrs *adrs, uint32_t start_idx,
                      uint32_t steps) {
  if (hc->pre.hw_ctx_ok) {
    chain_asm_impl(true, hc, out, in, adrs, start_idx, steps);
  } else {
    chain_asm_impl(false, hc, out, in, adrs, start_idx, steps);
  }
}

static void wots_leaf_ctx(const slh_hash_ctx *hc, uint8_t *out,
                          const slh_wots_params *p, uint32_t layer,
                          uint64_t tree, uint32_t keypair) {
  if (hc->pre.hw_ctx_ok) {
    wots_leaf_asm_impl(true, hc, out, p, layer, tree, keypair);
  } else {
    wots_leaf_asm_impl(false, hc, out, p, layer, tree, keypair);
  }
}

static void fors_leaf_ctx(const slh_hash_ctx *hc, uint8_t *out, slh_adrs *prf,
                          slh_adrs *leaf, uint32_t idx) {
  if (hc->pre.hw_ctx_ok) {
    fors_leaf_asm_impl(true, hc, out, prf, leaf, idx);
  } else {
    fors_leaf_asm_impl(false, hc, out, prf, leaf, idx);
  }
}

static bool fors_tree_ctx(const slh_hash_ctx *hc, uint8_t *root,
                          unsigned height, uint32_t offset, const slh_adrs *prf,
                          const slh_adrs *node, const slh_tree_out *out,
                          bool bulk) {
  if (hc->pre.hw_ctx_ok) {
    return fors_tree_asm_impl(true, hc, root, height, offset, prf, node, out,
                              bulk);
  }
  return fors_tree_asm_impl(false, hc, root, height, offset, prf, node, out,
                            bulk);
}

const slh_hash_vt slh_hash_sha2_hw_ctx = {
    .msg_family = SLH_MSG_FAMILY_SHA2,
    .name = "sha2-hw-ctx",
    .adrs_layout = SLH_ADRS_COMPRESSED,
    .seed = seed_ctx,
    .thash = thash,
    .t_begin = t_begin,
    .t_absorb = t_absorb,
    .t_finish = t_finish,
    .chain = chain_ctx,
    .wots_leaf = wots_leaf_ctx,
    .fors_leaf = fors_leaf_ctx,
    .fors_tree = fors_tree_ctx,
    .opt_tree = true,
};

#if SLH_HW_CTX_EXACT
// sha2-hw-ctx with a context per first ADRS word (ctx_exact): the same
// slots, another seed function.
const slh_hash_vt slh_hash_sha2_hw_ctx_exact = {
    .msg_family = SLH_MSG_FAMILY_SHA2,
    .name = "sha2-hw-ctx-exact",
    .adrs_layout = SLH_ADRS_COMPRESSED,
    .seed = seed_ctx_exact,
    .thash = thash,
    .t_begin = t_begin,
    .t_absorb = t_absorb,
    .t_finish = t_finish,
    .chain = chain_ctx,
    .wots_leaf = wots_leaf_ctx,
    .fors_leaf = fors_leaf_ctx,
    .fors_tree = fors_tree_ctx,
    .opt_tree = true,
};
#endif

#endif
#endif
#endif
