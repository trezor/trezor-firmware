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

// EIP-8141 leanSPHINCS against ethereum/lean-sphincs's vectors
// (eip8141_vectors.py): key generation, signing and verification through
// slh_eip8141.h, inputs of the wrong length refused.

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <sec/slh_eip8141.h>

static uint8_t g_cache[1 << 15], g_sig[EIP8141_SIG_BYTES + 16],
    g_want[EIP8141_SIG_BYTES + 16];

// Hex into out (at most max bytes); its length, or SIZE_MAX if not hex.
static size_t unhex(const char *s, uint8_t *out, size_t max) {
  size_t len = s == NULL ? 1 : strlen(s);
  if (len % 2 != 0 || len / 2 > max) return SIZE_MAX;
  for (size_t i = 0; i < len / 2; i++) {
    unsigned b;
    if (sscanf(s + 2 * i, "%2x", &b) != 1) return SIZE_MAX;
    out[i] = (uint8_t)b;
  }
  return len / 2;
}

int main(int argc, char **argv) {
  FILE *f = fopen(argc > 1 ? argv[1] : "eip8141_vectors.txt", "r");
  if (f == NULL) {
    perror("eip8141_vectors.txt");
    return 1;
  }
  char *line = NULL;
  size_t cap = 0;
  int failed = 0, cases = 0;
  while (getline(&line, &cap, f) > 0) {
    char *kind = strtok(line, " \n"), *a = strtok(NULL, " \n");
    char *b = strtok(NULL, " \n"), *c = strtok(NULL, " \n");
    char *d = strtok(NULL, " \n");
    if (kind == NULL) continue;
    uint8_t x[64], y[64], pk[EIP8141_PK_BYTES];
    slh_key key;
    bool ok;
    if (strcmp(kind, "KEYGEN") == 0) {
      size_t sl = unhex(a, x, sizeof(x));
      ok = unhex(b, y, sizeof(y)) == EIP8141_PK_BYTES &&
           eip8141_keygen(x, sl, &key, NULL);
      eip8141_pubkey(&key, pk);
      ok = ok && memcmp(pk, y, sizeof(pk)) == 0;
    } else if (strcmp(kind, "SIGN") == 0) {
      size_t sl = unhex(a, x, sizeof(x)), ml = unhex(b, y, sizeof(y));
      size_t wl = unhex(c, g_want, sizeof(g_want));
      ok = eip8141_keygen(x, sl, &key, g_cache) &&
           eip8141_sign(&key, y, ml, g_cache, SLH_SIGN_FAST, g_sig) == wl &&
           memcmp(g_sig, g_want, wl) == 0;
      // The redundant computation gives the same bytes.
      ok =
          ok &&
          eip8141_sign(&key, y, ml, g_cache, SLH_SIGN_REDUNDANT, g_sig) == wl &&
          memcmp(g_sig, g_want, wl) == 0;
    } else if (strcmp(kind, "VERIFY") == 0) {
      size_t kl = unhex(a, pk, sizeof(pk)), ml = unhex(b, y, sizeof(y));
      size_t gl = unhex(c, g_sig, sizeof(g_sig));
      ok = eip8141_verify(pk, kl, y, ml, g_sig, gl) == (d && d[0] == '1');
    } else {
      continue;
    }
    cases++;
    if (!ok) {
      failed++;
      printf("FAIL %s %.16s...\n", kind, a ? a : "");
    }
  }
  free(line);
  fclose(f);
  // Wrong lengths are refused.
  uint8_t seed[33] = {0}, msg[41] = {0};
  slh_key key;
  bool refused = !eip8141_keygen(seed, 31, &key, NULL) &&
                 !eip8141_keygen(seed, 33, &key, NULL) &&
                 eip8141_sign(&key, msg, 39, NULL, SLH_SIGN_FAST, g_sig) == 0 &&
                 !eip8141_verify(msg, 39, msg, 40, g_sig, EIP8141_SIG_BYTES);
  if (!refused) failed++;
  printf("%d cases: %s\n", cases, failed ? "FAILED" : "all ok");
  return failed != 0;
}
