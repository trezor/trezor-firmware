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

// TRON TIP-899 test vectors (tip899_vectors.py): SLH-DSA-SHA2-128s, the
// set TIP-899 gives to transactions (wallets). Reads lines
//
//   <seed hex: SK.seed || SK.prf || PK.seed, 48 bytes> <message hex>
//
// and prints, per line, "<public key hex> <signature hex>": pure FIPS 205
// with an empty context (the message signed is 0x00 || 0x00 || message),
// deterministic (opt_rand = PK.seed), as TIP-899 specifies. The signature
// is the framework's redundant signer's (two passes compared), checked
// byte for byte against the vendored sphincsplus reference over the same
// framed message, and verified; any difference exits 1.

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <sec/slh_hash.h>
#include <sec/slh_sign.h>

void ref_slh_sign(unsigned char *pk, unsigned char *sig,
                  const unsigned char *seed, const unsigned char *optrand,
                  const unsigned char *m, size_t mlen);
int ref_slh_accepts(const unsigned char *pk, const unsigned char *sig,
                    size_t siglen, const unsigned char *m, size_t mlen);

#define SEED_BYTES 48
#define MAX_MSG 1024
#define SIG_BYTES 7856

static void put_hex(const uint8_t *b, size_t n) {
  for (size_t i = 0; i < n; i++) printf("%02x", b[i]);
}

static size_t from_hex(const char *s, uint8_t *out, size_t max) {
  size_t n = strlen(s);
  if (n % 2 != 0 || n / 2 > max) return SIZE_MAX;
  for (size_t i = 0; i < n / 2; i++) {
    unsigned b;
    if (sscanf(s + 2 * i, "%2x", &b) != 1) return SIZE_MAX;
    out[i] = (uint8_t)b;
  }
  return n / 2;
}

static uint8_t sig[SLH_MAX_SIG_BYTES];
static uint8_t ref_sig[SLH_MAX_SIG_BYTES];

int main(void) {
  char line[2 * (SEED_BYTES + MAX_MSG) + 16];
  const slh_params *p = &slh_params_128s;
  const slh_hash_vt *vt = &slh_hash_sha2;
  while (fgets(line, sizeof(line), stdin) != NULL) {
    char *seed_hex = strtok(line, " \n");
    char *msg_hex = strtok(NULL, " \n");
    if (seed_hex == NULL) continue;
    if (msg_hex == NULL) msg_hex = "";
    uint8_t seed[SEED_BYTES];
    // FIPS 205's pure framing with an empty context: 0x00, the context's
    // length 0, then the message.
    uint8_t m[2 + MAX_MSG] = {0x00, 0x00};
    size_t mlen = from_hex(msg_hex, m + 2, MAX_MSG);
    if (from_hex(seed_hex, seed, SEED_BYTES) != SEED_BYTES ||
        mlen == SIZE_MAX) {
      fprintf(stderr, "bad line\n");
      return 1;
    }
    mlen += 2;
    slh_key key;
    if (!slh_keygen(p, vt, &key, seed, NULL)) {
      fprintf(stderr, "keygen failed\n");
      return 1;
    }
    uint8_t pk[32];
    memcpy(pk, key.pk_seed, 16);
    memcpy(pk + 16, key.pk_root, 16);
    size_t len = slh_sign_checked(p, vt, SLH_SIGN_REDUNDANT, &key, m, mlen,
                                  key.pk_seed, NULL, sig);
    uint8_t ref_pk[32];
    ref_slh_sign(ref_pk, ref_sig, seed, key.pk_seed, m, mlen);
    if (len != SIG_BYTES || memcmp(pk, ref_pk, sizeof(pk)) != 0 ||
        memcmp(sig, ref_sig, SIG_BYTES) != 0 ||
        !slh_verify(p, vt, key.pk_seed, key.pk_root, m, mlen, sig, len) ||
        !ref_slh_accepts(pk, sig, len, m, mlen)) {
      fprintf(stderr, "mismatch with the reference, or not verified\n");
      return 1;
    }
    put_hex(pk, sizeof(pk));
    printf(" ");
    put_hex(sig, len);
    printf("\n");
  }
  return 0;
}
