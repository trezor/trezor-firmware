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

// Linked against the vendored SPHINCS+ as is (test_ref) and with
// sphincsplus_hash.c on the modelled engine (test_hw); the Makefile
// compares the outputs. Covers every replaced function: thash of 1, 2 and
// many inputs, SHA-256 across the padding boundaries, the incremental API,
// MGF1, and keygen, signing and verification end to end (with tampered
// signatures and messages rejected).

#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "api.h"
#include "context.h"
#include "hash.h"
#include "params.h"
#include "sha2.h"
#include "thash.h"

// The signer's randomness, deterministic for the comparison.
void randombytes(unsigned char *x, unsigned long long xlen) {
  static uint32_t s = 0x2545f491u;
  for (unsigned long long i = 0; i < xlen; i++) {
    s = s * 1103515245u + 12345u;
    x[i] = (uint8_t)(s >> 16);
  }
}

static void fill(uint8_t *p, size_t n, uint32_t seed) {
  for (size_t i = 0; i < n; i++) {
    seed = seed * 747796405u + 2891336453u;
    p[i] = (uint8_t)(seed >> 24);
  }
}

// FNV-1a, not SHA-256: the checksum must not depend on the code under test.
static uint64_t fnv(const uint8_t *p, size_t n) {
  uint64_t h = 0xcbf29ce484222325ull;
  for (size_t i = 0; i < n; i++) h = (h ^ p[i]) * 0x100000001b3ull;
  return h;
}

static void hex(const char *label, const uint8_t *p, size_t n) {
  printf("%s ", label);
  for (size_t i = 0; i < n; i++) printf("%02x", p[i]);
  printf("\n");
}

int main(void) {
  // thash: F, H, and T over 3, the FORS roots (k) and a WOTS key (len).
  spx_ctx ctx;
  fill(ctx.pub_seed, SPX_N, 1);
  fill(ctx.sk_seed, SPX_N, 2);
  initialize_hash_function(&ctx);
  static const unsigned blocks[] = {1, 2, 3, SPX_FORS_TREES, SPX_WOTS_LEN};
  for (size_t b = 0; b < sizeof(blocks) / sizeof(*blocks); b++) {
    uint8_t in[SPX_WOTS_LEN * SPX_N], out[SPX_N];
    uint32_t addr[8];
    fill(in, sizeof(in), 10 + b);
    fill((uint8_t *)addr, sizeof(addr), 20 + b);
    thash(out, in, blocks[b], &ctx, addr);
    char label[32];
    snprintf(label, sizeof(label), "thash %u", blocks[b]);
    hex(label, out, SPX_N);
  }

  // SHA-256 at and around the padding boundaries, and incremental.
  static const size_t lens[] = {0, 1, 55, 56, 63, 64, 65, 119, 120, 200};
  uint8_t data[256], digest[32];
  fill(data, sizeof(data), 3);
  for (size_t i = 0; i < sizeof(lens) / sizeof(*lens); i++) {
    sha256(digest, data, lens[i]);
    char label[32];
    snprintf(label, sizeof(label), "sha256 %zu", lens[i]);
    hex(label, digest, 32);
  }
  uint8_t state[40];
  sha256_inc_init(state);
  sha256_inc_blocks(state, data, 2);
  sha256_inc_finalize(digest, state, data + 128, 70);
  hex("sha256 incremental", digest, 32);

  // MGF1 as H_msg calls it (R, PK.seed, a digest), and other lengths.
  // 30: H_msg's digest for 128s (SPX_DGST_BYTES, private to hash_sha2.c).
  static const unsigned long outs[] = {30, 32, 64, 100};
  for (size_t i = 0; i < sizeof(outs) / sizeof(*outs); i++) {
    uint8_t mask[100];
    mgf1_256(mask, outs[i], data, 2 * SPX_N + 32);
    char label[32];
    snprintf(label, sizeof(label), "mgf1 %lu", outs[i]);
    hex(label, mask, outs[i]);
  }

  // Keygen, signing and verification, and rejection.
  int verdicts_ok = 1;
  static uint8_t sig[SPX_BYTES];
  for (uint32_t k = 0; k < 2; k++) {
    uint8_t seed[CRYPTO_SEEDBYTES], pk[SPX_PK_BYTES], sk[SPX_SK_BYTES];
    fill(seed, sizeof(seed), 100 + k);
    crypto_sign_seed_keypair(pk, sk, seed);
    printf("key %u pk %016llx\n", k, (unsigned long long)fnv(pk, sizeof(pk)));
    static const size_t mlens[] = {0, 32, 100};
    for (size_t m = 0; m < sizeof(mlens) / sizeof(*mlens); m++) {
      uint8_t msg[100];
      fill(msg, sizeof(msg), 200 + m);
      size_t siglen = 0;
      crypto_sign_signature(sig, &siglen, msg, mlens[m], sk);
      int ok = crypto_sign_verify(sig, siglen, msg, mlens[m], pk) == 0;
      printf("key %u msg %zu sig %016llx verify %s\n", k, mlens[m],
             (unsigned long long)fnv(sig, siglen), ok ? "ok" : "FAILED");
      verdicts_ok &= ok;
      static const size_t at[] = {0, SPX_N + 5, SPX_BYTES / 2, SPX_BYTES - 1};
      for (size_t t = 0; t < sizeof(at) / sizeof(*at); t++) {
        sig[at[t]] ^= 0x01;
        int bad = crypto_sign_verify(sig, siglen, msg, mlens[m], pk) == 0;
        sig[at[t]] ^= 0x01;
        verdicts_ok &= !bad;
      }
      if (mlens[m] > 0) {
        msg[0] ^= 0x80;
        verdicts_ok &= crypto_sign_verify(sig, siglen, msg, mlens[m], pk) != 0;
      }
    }
  }
  printf("verdicts %s\n", verdicts_ok ? "ok" : "WRONG");
  return verdicts_ok ? 0 : 1;
}
