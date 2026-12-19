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

// Bonsai (ZIP 274) on the shared SLH core; see slh_bonsai.h.

#include <string.h>

#include <sec/slh_bonsai.h>

#include "blake2b.h"
#include "memzero.h"

#if SLH_HAVE_BONSAI && SLH_HASH_BLAKE2

// paramHash = BLAKE2b-512 of the 171-byte parameter block P (zip-0274.md,
// "Parameters"; tests/test_bonsai.c checks it against P).
static const uint8_t PARAM_HASH[64] = {
    0xed, 0xf0, 0xbd, 0x5e, 0x5b, 0x93, 0xb2, 0x83, 0x9f, 0x6d, 0xa2,
    0x09, 0x45, 0x99, 0x80, 0x0a, 0xe7, 0xc9, 0x64, 0xa6, 0xc3, 0xe3,
    0x66, 0xdc, 0x35, 0x7a, 0x8a, 0x1d, 0x2b, 0xce, 0x89, 0x07, 0xb6,
    0x4a, 0xfd, 0x35, 0x70, 0x38, 0xe3, 0xba, 0xad, 0x5d, 0xae, 0xba,
    0x66, 0xcb, 0x9a, 0x45, 0x73, 0x99, 0xce, 0x16, 0x6d, 0x23, 0xbc,
    0xb9, 0xa2, 0x6c, 0x48, 0xf7, 0xdf, 0x1a, 0x3e, 0x8a,
};

// Longest message signed or verified here, framed in one buffer.
#define BONSAI_MAX_MSG 512

const slh_params *bonsai_params(bonsai_mode mode) {
  switch (mode) {
    case BONSAI_REGULAR:
      return &slh_params_bonsai;
    case BONSAI_CUSTODY:
      return &slh_params_bonsai_custody;
    default:
      return NULL;
  }
}

// truncate20(BLAKE2b_K(mode || role || paramHash)).
static void secret_seed(const uint8_t secret[BONSAI_SECRET_BYTES], uint8_t mode,
                        uint8_t role, uint8_t out[BONSAI_N]) {
  blake2b_state b;
  uint8_t head[2] = {mode, role}, tag[64];
  blake2b_InitKey(&b, sizeof(tag), secret, BONSAI_SECRET_BYTES);
  blake2b_Update(&b, head, sizeof(head));
  blake2b_Update(&b, PARAM_HASH, sizeof(PARAM_HASH));
  blake2b_Final(&b, tag, sizeof(tag));
  memcpy(out, tag, BONSAI_N);
  memzero(tag, sizeof(tag));
  memzero(&b, sizeof(b));
}

bool bonsai_keygen(const uint8_t secret[BONSAI_SECRET_BYTES],
                   const uint8_t pk_seed[BONSAI_N], bonsai_mode mode,
                   slh_key *key, uint8_t *top_cache) {
  const slh_params *p = bonsai_params(mode);
  if (p == NULL) return false;
  uint8_t seed[3 * BONSAI_N];
  secret_seed(secret, (uint8_t)mode, 0, seed);
  secret_seed(secret, (uint8_t)mode, 1, seed + BONSAI_N);
  memcpy(seed + 2 * BONSAI_N, pk_seed, BONSAI_N);
  bool ok = slh_keygen(p, &slh_hash_blake2, key, seed, top_cache);
  memzero(seed, sizeof(seed));
  return ok;
}

void bonsai_pubkey(const slh_key *key, uint8_t pk[BONSAI_PK_BYTES]) {
  memcpy(pk, key->pk_seed, BONSAI_N);
  memcpy(pk + BONSAI_N, key->pk_root, BONSAI_N);
}

static uint8_t g_framed[2 + BONSAI_MAX_CTX + BONSAI_MAX_MSG];

// M' = 0x00 || len(ctx) || ctx || msg; 0 if it does not fit.
static size_t frame(const uint8_t *msg, size_t msg_len, const uint8_t *ctx,
                    size_t ctx_len) {
  if (ctx_len > BONSAI_MAX_CTX || msg_len > BONSAI_MAX_MSG) return 0;
  g_framed[0] = 0;
  g_framed[1] = (uint8_t)ctx_len;
  if (ctx_len) memcpy(g_framed + 2, ctx, ctx_len);
  if (msg_len) memcpy(g_framed + 2 + ctx_len, msg, msg_len);
  return 2 + ctx_len + msg_len;
}

size_t bonsai_sign(bonsai_mode mode, const slh_key *key, const uint8_t *msg,
                   size_t msg_len, const uint8_t *ctx, size_t ctx_len,
                   const uint8_t *top_cache, slh_sign_mode smode,
                   uint8_t *sig) {
  const slh_params *p = bonsai_params(mode);
  size_t m = frame(msg, msg_len, ctx, ctx_len);
  if (p == NULL || m == 0) return 0;
  // No opt_rand: the ZIP's randomizer is deterministic.
  return slh_sign_checked(p, &slh_hash_blake2, smode, key, g_framed, m, NULL,
                          top_cache, sig);
}

#if SLH_HAVE_VERIFY
bool bonsai_verify(const uint8_t *pk, size_t pk_len, const uint8_t *msg,
                   size_t msg_len, const uint8_t *ctx, size_t ctx_len,
                   const uint8_t *sig, size_t sig_len) {
  if (pk_len != BONSAI_PK_BYTES || sig_len != BONSAI_SIG_BYTES) return false;
  size_t m = frame(msg, msg_len, ctx, ctx_len);
  if (m == 0) return false;
  // Either mode's set: verification reads full indices and needs neither.
  return slh_verify(&slh_params_bonsai, &slh_hash_blake2, pk, pk + BONSAI_N,
                    g_framed, m, sig, sig_len);
}
#endif

#endif  // SLH_HAVE_BONSAI && SLH_HASH_BLAKE2
