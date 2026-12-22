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

// The hash primitives the Rust signer (rust/trezor-slh, `extern-primitives`,
// SLH_RUST_EXTERN=1) takes from the image instead of its own: trezor-crypto's
// SHA-256 compression and BLAKE2 (shared with the rest of the image), and
// slh_keccak_f1600 (slh_hash_keccak.c: ML-DSA's Keccak-f[1600] where the
// image links it). Declared in rust/trezor-slh/ffi/src/lib.rs.
// SLH_PRIM_HOST: the host build of that crate's tests, Keccak from
// trezor-crypto's sha3.c.

#include <stdint.h>
#include <string.h>

#include "blake2b.h"
#include "blake2s.h"
#include "hmac.h"
#include "memzero.h"
#include "sha2.h"

void slh_prim_sha256_compress(uint32_t state[8], const uint8_t block[64]) {
  uint32_t w[16];
  for (int i = 0; i < 16; i++) {
    w[i] = (uint32_t)block[4 * i] << 24 | (uint32_t)block[4 * i + 1] << 16 |
           (uint32_t)block[4 * i + 2] << 8 | block[4 * i + 3];
  }
  sha256_Transform(state, w, state);
  memzero(w, sizeof(w));
}

// One BLAKE2 compression through trezor-crypto's streaming state (its
// compression is static): the block buffered whole with the counter one
// block short, then Update with one more byte (not last: the buffered block
// is compressed, the counter advanced by a block) or Final (last: the
// counter advanced by the 128 / 64 bytes buffered, the final flag; the
// output is the state's words, little-endian).
void slh_prim_blake2b_compress(uint64_t h[8], const uint8_t block[128],
                               uint64_t t, uint32_t last) {
  blake2b_state s;
  memset(&s, 0, sizeof(s));
  memcpy(s.h, h, sizeof(s.h));
  // Below a block the subtraction wraps; the high word wraps with it, so
  // the counter's carry restores both.
  s.t[0] = t - BLAKE2B_BLOCKBYTES;
  s.t[1] = t < BLAKE2B_BLOCKBYTES ? UINT64_MAX : 0;
  memcpy(s.buf, block, BLAKE2B_BLOCKBYTES);
  s.buflen = BLAKE2B_BLOCKBYTES;
  s.outlen = BLAKE2B_OUTBYTES;
  if (last) {
    uint8_t out[BLAKE2B_OUTBYTES];
    blake2b_Final(&s, out, sizeof(out));
    for (int i = 0; i < 8; i++) {
      uint64_t x = 0;
      for (int j = 7; j >= 0; j--) x = x << 8 | out[8 * i + j];
      h[i] = x;
    }
    memzero(out, sizeof(out));
  } else {
    const uint8_t one = 0;
    blake2b_Update(&s, &one, 1);
    memcpy(h, s.h, sizeof(s.h));
  }
  memzero(&s, sizeof(s));
}

void slh_prim_blake2s_compress(uint32_t h[8], const uint8_t block[64],
                               uint64_t t, uint32_t last) {
  blake2s_state s;
  memset(&s, 0, sizeof(s));
  memcpy(s.h, h, sizeof(s.h));
  t -= BLAKE2S_BLOCKBYTES;  // wraps below a block, as above
  s.t[0] = (uint32_t)t;
  s.t[1] = (uint32_t)(t >> 32);
  memcpy(s.buf, block, BLAKE2S_BLOCKBYTES);
  s.buflen = BLAKE2S_BLOCKBYTES;
  s.outlen = BLAKE2S_OUTBYTES;
  if (last) {
    uint8_t out[BLAKE2S_OUTBYTES];
    blake2s_Final(&s, out, sizeof(out));
    for (int i = 0; i < 8; i++) {
      h[i] = (uint32_t)out[4 * i] | (uint32_t)out[4 * i + 1] << 8 |
             (uint32_t)out[4 * i + 2] << 16 | (uint32_t)out[4 * i + 3] << 24;
    }
    memzero(out, sizeof(out));
  } else {
    const uint8_t one = 0;
    blake2s_Update(&s, &one, 1);
    memcpy(h, s.h, sizeof(s.h));
  }
  memzero(&s, sizeof(s));
}

// HMAC-SHA-256 of a || b || c under key (trezor-crypto's; the parts may be
// empty).
void slh_prim_hmac_sha256(const uint8_t *key, size_t key_len, const uint8_t *a,
                          size_t a_len, const uint8_t *b, size_t b_len,
                          const uint8_t *c, size_t c_len, uint8_t out[32]) {
  HMAC_SHA256_CTX ctx;
  hmac_sha256_Init(&ctx, key, (uint32_t)key_len);
  if (a_len) hmac_sha256_Update(&ctx, a, (uint32_t)a_len);
  if (b_len) hmac_sha256_Update(&ctx, b, (uint32_t)b_len);
  if (c_len) hmac_sha256_Update(&ctx, c, (uint32_t)c_len);
  hmac_sha256_Final(&ctx, out);
  memzero(&ctx, sizeof(ctx));
}

#ifdef SLH_PRIM_HOST
#include "sha3.h"
void slh_keccak_f1600(uint64_t s[25]) { keccak_f1600(s); }
#endif
