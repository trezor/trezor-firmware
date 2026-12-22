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

// leanSPHINCS-128 (EIP-8504) against EthLib's vectors
// (leansphincs128_vectors.py): key generation, signing and verification through
// slh_leansphincs128.h, inputs of the wrong length refused.

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <sec/slh_leansphincs128.h>

// Hex into out (at most max bytes); its length, or SIZE_MAX if not hex.
static size_t unhex(const char *s, uint8_t *out, size_t max) {
  if (strcmp(s, "-") == 0) return 0;
  size_t len = strlen(s);
  if (len % 2 != 0 || len / 2 > max) return SIZE_MAX;
  for (size_t i = 0; i < len / 2; i++) {
    unsigned b;
    if (sscanf(s + 2 * i, "%2x", &b) != 1) return SIZE_MAX;
    out[i] = (uint8_t)b;
  }
  return len / 2;
}

static uint8_t g_sig[LEANSPHINCS128_SIG_BYTES + 16],
    g_want[LEANSPHINCS128_SIG_BYTES + 16];

int main(int argc, char **argv) {
  FILE *f = fopen(argc > 1 ? argv[1] : "leansphincs128_vectors.txt", "r");
  if (f == NULL) {
    perror("leansphincs128_vectors.txt");
    return 1;
  }
  char *line = NULL;
  size_t cap = 0;
  int failed = 0, cases = 0;
  while (getline(&line, &cap, f) > 0) {
    char *kind = strtok(line, " \n"), *name = strtok(NULL, " \n");
    char *a = strtok(NULL, " \n"), *b = strtok(NULL, " \n");
    char *c = strtok(NULL, " \n"), *d = strtok(NULL, " \n");
    uint8_t seed[64], msg[64], pk[64], got[LEANSPHINCS128_PK_BYTES];
    slh_key key;
    bool ok;
    if (strcmp(kind, "KEYGEN") == 0) {  // a seed, b public key
      size_t sl = unhex(a, seed, sizeof(seed));
      bool made = leansphincs128_keygen(seed, sl, &key, NULL);
      leansphincs128_pubkey(&key, got);
      ok = strcmp(b, "null") == 0
               ? !made
               : made && unhex(b, pk, sizeof(pk)) == LEANSPHINCS128_PK_BYTES &&
                     memcmp(got, pk, LEANSPHINCS128_PK_BYTES) == 0;
    } else if (strcmp(kind, "SIGN") == 0) {  // a seed, b message, c sig
      size_t sl = unhex(a, seed, sizeof(seed));
      size_t ml = unhex(b, msg, sizeof(msg));
      size_t len = 0;
      if (leansphincs128_keygen(seed, sl, &key, NULL)) {
        len = leansphincs128_sign(&key, msg, ml, NULL, SLH_SIGN_FAST, g_sig);
      }
      ok = strcmp(c, "null") == 0
               ? len == 0
               : len == LEANSPHINCS128_SIG_BYTES &&
                     unhex(c, g_want, sizeof(g_want)) == len &&
                     memcmp(g_sig, g_want, len) == 0;
    } else {  // VERIFY: a public key, b message, c sig, d result
      size_t pl = unhex(a, pk, sizeof(pk));
      size_t ml = unhex(b, msg, sizeof(msg));
      size_t gl = unhex(c, g_sig, sizeof(g_sig));
      bool valid = leansphincs128_verify(pk, pl, msg, ml, g_sig, gl);
      ok = valid == (strcmp(d, "true") == 0);
    }
    printf("%-38s %s\n", name, ok ? "ok" : "FAIL");
    failed += !ok;
    cases++;
  }
  free(line);
  fclose(f);
  printf("%d cases: %s\n", cases, failed || cases == 0 ? "FAILED" : "all ok");
  return failed != 0 || cases == 0;
}
