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

// SHA-256 for the vendored SPHINCS+ (SPHINCS+-SHA2-128s simple, the boot
// header signatures) on STM32U5. The vendored sha2.c and thash are weak
// (crypto/inc/sphincsplus_weak_*.h); these replace them:
//
// - thash of one or two n-byte inputs (F and H, nearly every hash of a
//   verification) on the HASH peripheral: the PK.seed block, ADRSc and the
//   input, written to the engine word by word;
// - the rest (H_msg, MGF1, T over many inputs, the seeded state) on
//   trezor-crypto's SHA-256 compression, which the image links anyway,
//   instead of the vendored 7 KB unrolled one.
//
// The outputs are the vendored code's, byte for byte
// (sec/hash_processor/tests). The HASH registers are driven directly: the
// HAL's per-call overhead would dominate a 64 + 38 byte digest. Every
// digest starts with INIT and leaves the engine idle, so hash_processor.c's
// HAL use before and after is unaffected.

// Secure builds only (the HASH peripheral is secure); elsewhere the
// vendored code stays. SPX_HASH_TEST: the host tests, on a modelled engine.
#if defined(SECURE_MODE) || defined(SPX_HASH_TEST)

#ifdef SECURE_MODE
#include <trezor_bsp.h>
#include <trezor_rtl.h>

#define SPX_HW_REGS 1
#endif

#include <stdint.h>
#include <string.h>

#include "memzero.h"
#include "sha2.h"

#ifndef SHA256_BLOCK_LENGTH
#error "trezor-crypto's sha2.h expected"
#endif

// PARAMS: the parameter set crypto/build.rs builds the vendored code with
// (its define reaches this crate too).
#ifndef PARAMS
#error "PARAMS: the vendored sphincsplus parameter set"
#endif
#include "../../../../../vendor/sphincsplus/ref/context.h"

#if SPX_N != 16 || SPX_SHA512
#error "SPHINCS+-SHA2-128s only"
#endif

#define SEED_BLOCK_BYTES 64
#define ADDR_BYTES 22  // ADRSc, the first 22 bytes of the vendored addr[8]
// The most inputs of a T: a WOTS public key or the FORS roots.
#define MAX_T_INPUTS \
  (SPX_WOTS_LEN > SPX_FORS_TREES ? SPX_WOTS_LEN : SPX_FORS_TREES)

// The vendored names (sha2.h, thash.h).
#define mgf1_256 SPX_NAMESPACE(mgf1_256)
#define seed_state SPX_NAMESPACE(seed_state)
#define thash SPX_NAMESPACE(thash)
void sha256_inc_init(uint8_t *state);
void sha256_inc_blocks(uint8_t *state, const uint8_t *in, size_t inblocks);
void sha256_inc_finalize(uint8_t *out, uint8_t *state, const uint8_t *in,
                         size_t inlen);
void sha256(uint8_t *out, const uint8_t *in, size_t inlen);
void mgf1_256(unsigned char *out, unsigned long outlen, const unsigned char *in,
              unsigned long inlen);
void seed_state(spx_ctx *ctx);
void thash(unsigned char *out, const unsigned char *in, unsigned int inblocks,
           const spx_ctx *ctx, uint32_t addr[8]);

static uint32_t load_be32(const uint8_t *p) {
  return (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 | (uint32_t)p[2] << 8 |
         p[3];
}

static void store_be32(uint8_t *p, uint32_t w) {
  p[0] = (uint8_t)(w >> 24);
  p[1] = (uint8_t)(w >> 16);
  p[2] = (uint8_t)(w >> 8);
  p[3] = (uint8_t)w;
}

static uint32_t load_le32(const uint8_t *p) {
  return (uint32_t)p[3] << 24 | (uint32_t)p[2] << 16 | (uint32_t)p[1] << 8 |
         p[0];
}

// ---------------------------------------------------------------------------
// The vendored incremental SHA-256: a 40-byte state, the chaining value
// (big-endian words) and the byte count (big-endian 64 bits).
// ---------------------------------------------------------------------------

static const uint8_t iv_256[32] = {
    0x6a, 0x09, 0xe6, 0x67, 0xbb, 0x67, 0xae, 0x85, 0x3c, 0x6e, 0xf3,
    0x72, 0xa5, 0x4f, 0xf5, 0x3a, 0x51, 0x0e, 0x52, 0x7f, 0x9b, 0x05,
    0x68, 0x8c, 0x1f, 0x83, 0xd9, 0xab, 0x5b, 0xe0, 0xcd, 0x19};

// The whole 64-byte blocks of in (len bytes) into the chaining value.
static void compress(uint8_t *state, const uint8_t *in, size_t len) {
  uint32_t h[8], w[16];
  for (int i = 0; i < 8; i++) h[i] = load_be32(state + 4 * i);
  for (; len >= 64; len -= 64, in += 64) {
    for (int i = 0; i < 16; i++) w[i] = load_be32(in + 4 * i);
    sha256_Transform(h, w, h);
  }
  for (int i = 0; i < 8; i++) store_be32(state + 4 * i, h[i]);
  memzero(w, sizeof(w));
  memzero(h, sizeof(h));
}

static uint64_t count_bytes(const uint8_t *state) {
  return (uint64_t)load_be32(state + 32) << 32 | load_be32(state + 36);
}

static void set_count(uint8_t *state, uint64_t bytes) {
  store_be32(state + 32, (uint32_t)(bytes >> 32));
  store_be32(state + 36, (uint32_t)bytes);
}

void sha256_inc_init(uint8_t *state) {
  memcpy(state, iv_256, sizeof(iv_256));
  memset(state + 32, 0, 8);
}

void sha256_inc_blocks(uint8_t *state, const uint8_t *in, size_t inblocks) {
  compress(state, in, 64 * inblocks);
  set_count(state, count_bytes(state) + 64 * inblocks);
}

void sha256_inc_finalize(uint8_t *out, uint8_t *state, const uint8_t *in,
                         size_t inlen) {
  uint64_t bytes = count_bytes(state) + inlen;
  compress(state, in, inlen);
  size_t rest = inlen % 64;
  uint8_t padded[128] = {0};
  memcpy(padded, in + inlen - rest, rest);
  padded[rest] = 0x80;
  size_t padlen = rest < 56 ? 64 : 128;
  store_be32(padded + padlen - 8, (uint32_t)(bytes >> 29));
  store_be32(padded + padlen - 4, (uint32_t)(bytes << 3));
  compress(state, padded, padlen);
  memcpy(out, state, 32);
  memzero(padded, sizeof(padded));
}

void sha256(uint8_t *out, const uint8_t *in, size_t inlen) {
  uint8_t state[40];
  sha256_inc_init(state);
  sha256_inc_finalize(out, state, in, inlen);
}

void mgf1_256(unsigned char *out, unsigned long outlen, const unsigned char *in,
              unsigned long inlen) {
  // H_msg's MGF1 input: R, PK.seed and a digest (2n + 32 bytes), and the
  // counter.
  uint8_t buf[2 * SPX_N + 32 + 4];
  uint8_t digest[32];
  if (inlen > sizeof(buf) - 4) {
    memset(out, 0, outlen);  // not a 128s input: no output
    return;
  }
  memcpy(buf, in, inlen);
  for (uint32_t i = 0; outlen > 0; i++) {
    store_be32(buf + inlen, i);
    sha256(digest, buf, inlen + 4);
    size_t take = outlen < 32 ? outlen : 32;
    memcpy(out, digest, take);
    out += take;
    outlen -= take;
  }
  memzero(digest, sizeof(digest));
}

void seed_state(spx_ctx *ctx) {
  uint8_t block[SEED_BLOCK_BYTES] = {0};
  memcpy(block, ctx->pub_seed, SPX_N);
  sha256_inc_init(ctx->state_seeded);
  sha256_inc_blocks(ctx->state_seeded, block, 1);
#ifdef SPX_HW_REGS
  // Every verification starts here (initialize_hash_function).
  __HAL_RCC_HASH_CLK_ENABLE();
#endif
}

// ---------------------------------------------------------------------------
// thash
// ---------------------------------------------------------------------------

#ifdef SPX_HW_REGS
// SHA-256, data as bytes: the engine takes little-endian words and swaps
// their bytes itself (the HAL's HASH_DATATYPE_8B).
#define CR_SHA256_BYTES (HASH_CR_ALGO_0 | HASH_CR_ALGO_1 | HASH_CR_DATATYPE_1)

static inline void hw_init(void) { HASH->CR = CR_SHA256_BYTES | HASH_CR_INIT; }
static inline void hw_din(uint32_t w) { HASH->DIN = w; }
static inline void hw_wait_input(void) {
  while (!__HAL_HASH_GET_FLAG(HASH_FLAG_DINIS)) {
  }
}
// Valid bits of the last word, then the final digest; waits for it.
static inline void hw_final(uint32_t nblw_bits) {
  HASH->STR = nblw_bits << HASH_STR_NBLW_Pos;
  HASH->STR = (nblw_bits << HASH_STR_NBLW_Pos) | HASH_STR_DCAL;
  while (!__HAL_HASH_GET_FLAG(HASH_FLAG_DCIS)) {
  }
}
static inline uint32_t hw_hr(int i) { return HASH->HR[i]; }
#else
// Host tests: the engine as sec/hash_processor/tests models it.
void hw_init(void);
void hw_din(uint32_t w);
void hw_wait_input(void);
void hw_final(uint32_t nblw_bits);
uint32_t hw_hr(int i);
#endif

void thash(unsigned char *out, const unsigned char *in, unsigned int inblocks,
           const spx_ctx *ctx, uint32_t addr[8]) {
  if (inblocks > 2) {
    // T over many inputs (a WOTS key, the FORS roots), a few per
    // verification: in software, from the seeded state, as the vendored
    // thash.
    uint8_t buf[ADDR_BYTES + MAX_T_INPUTS * SPX_N];
    uint8_t state[40], digest[32];
    if (inblocks > MAX_T_INPUTS) {
      memset(out, 0, SPX_N);  // longer than any 128s T: no output
      return;
    }
    size_t len = ADDR_BYTES + (size_t)inblocks * SPX_N;
    memcpy(state, ctx->state_seeded, sizeof(state));
    memcpy(buf, addr, ADDR_BYTES);
    memcpy(buf + ADDR_BYTES, in, (size_t)inblocks * SPX_N);
    sha256_inc_finalize(digest, state, buf, len);
    memcpy(out, digest, SPX_N);
    memzero(digest, sizeof(digest));
    memzero(state, sizeof(state));
    return;
  }
  // F and H: PK.seed's block, ADRSc and one or two n-byte inputs (38 or 54
  // bytes after the block) straight to the engine.
  uint8_t data[ADDR_BYTES + 2 * SPX_N + 2] = {0};
  size_t len = ADDR_BYTES + (size_t)inblocks * SPX_N;
  memcpy(data, addr, ADDR_BYTES);
  memcpy(data + ADDR_BYTES, in, (size_t)inblocks * SPX_N);
  hw_init();
  for (int i = 0; i < 16; i++) {
    hw_din(i < SPX_N / 4 ? load_le32(ctx->pub_seed + 4 * i) : 0);
  }
  // The engine takes the block once the next word arrives: room for the
  // rest (at most 14 words) once it has.
  hw_din(load_le32(data));
  hw_wait_input();
  for (size_t i = 4; i < len; i += 4) hw_din(load_le32(data + i));
  hw_final(8 * (len % 4));
  for (int i = 0; i < SPX_N / 4; i++) store_be32(out + 4 * i, hw_hr(i));
}

#endif  // SECURE_MODE || SPX_HASH_TEST
