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

// Bonsai against ZIP 274's reference vectors (valargroup/bonsai
// vectors/kat.json, through bonsai_vectors.py): the parameter block's hash,
// key derivation and public keys, deterministic signatures byte for byte
// (whole-signature redundant and fast signing), and every verification
// case, the rejections included. Usage: test_bonsai bonsai_kat.txt

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <sec/slh_bonsai.h>

#include "blake2b.h"

static size_t unhex(const char *s, uint8_t *out) {
  if (strcmp(s, "-") == 0) return 0;
  size_t n = strlen(s) / 2;
  for (size_t i = 0; i < n; i++) {
    unsigned v;
    sscanf(s + 2 * i, "%2x", &v);
    out[i] = (uint8_t)v;
  }
  return n;
}

static char line[1 << 16];
static uint8_t a[512], b[512], c[512], d[512], msg[1024], ctx[512], sig[8192],
    got[8192];

// One key per (secret, S, mode): custody keygen builds 2^16 top leaves.
static struct {
  uint8_t secret[40], seed[20], mode;
  slh_key key;
  bool set;
} g_keys[8];

static const slh_key *key_for(const uint8_t *secret, const uint8_t *seed,
                              uint8_t mode) {
  for (size_t i = 0; i < sizeof(g_keys) / sizeof(g_keys[0]); i++) {
    if (g_keys[i].set && g_keys[i].mode == mode &&
        memcmp(g_keys[i].secret, secret, 40) == 0 &&
        memcmp(g_keys[i].seed, seed, 20) == 0) {
      return &g_keys[i].key;
    }
    if (!g_keys[i].set) {
      memcpy(g_keys[i].secret, secret, 40);
      memcpy(g_keys[i].seed, seed, 20);
      g_keys[i].mode = mode;
      if (!bonsai_keygen(secret, seed, (bonsai_mode)mode, &g_keys[i].key,
                         NULL)) {
        return NULL;
      }
      g_keys[i].set = true;
      return &g_keys[i].key;
    }
  }
  return NULL;
}

int main(int argc, char **argv) {
  if (argc != 2) return 2;
  FILE *f = fopen(argv[1], "r");
  if (f == NULL) return 2;
  int failed = 0, cases = 0;
  while (fgets(line, sizeof(line), f)) {
    char *kind = strtok(line, " \n");
    if (kind == NULL) continue;
    bool ok = true;
    char name[96] = "";
    if (strcmp(kind, "PARAM") == 0) {
      size_t pl = unhex(strtok(NULL, " \n"), sig);
      unhex(strtok(NULL, " \n"), a);
      uint8_t hash[64];
      blake2b(sig, (uint32_t)pl, hash, sizeof(hash));
      ok = pl == 171 && memcmp(hash, a, 64) == 0;
      snprintf(name, sizeof(name), "parameter block (%zu B)", pl);
      // The constant slh_bonsai.c derives keys with is checked through the
      // derived seeds of every KEY case.
    } else if (strcmp(kind, "KEY") == 0) {
      snprintf(name, sizeof(name), "%s", strtok(NULL, " \n"));
      uint8_t mode = (uint8_t)atoi(strtok(NULL, " \n"));
      unhex(strtok(NULL, " \n"), a);  // secret
      unhex(strtok(NULL, " \n"), b);  // S
      unhex(strtok(NULL, " \n"), c);  // SK.seed
      unhex(strtok(NULL, " \n"), d);  // SK.prf
      uint8_t pk_want[40], pk[40];
      unhex(strtok(NULL, " \n"), pk_want);
      const slh_key *key = key_for(a, b, mode);
      ok = key != NULL && memcmp(key->sk_seed, c, 20) == 0 &&
           memcmp(key->sk_prf, d, 20) == 0;
      if (ok) {
        bonsai_pubkey(key, pk);
        ok = memcmp(pk, pk_want, 40) == 0;
      }
      strncat(name, ": keygen", sizeof(name) - strlen(name) - 1);
    } else if (strcmp(kind, "SIGN") == 0) {
      snprintf(name, sizeof(name), "%s", strtok(NULL, " \n"));
      uint8_t mode = (uint8_t)atoi(strtok(NULL, " \n"));
      unhex(strtok(NULL, " \n"), a);
      unhex(strtok(NULL, " \n"), b);
      size_t ml = unhex(strtok(NULL, " \n"), msg);
      size_t cl = unhex(strtok(NULL, " \n"), ctx);
      size_t sl = unhex(strtok(NULL, " \n"), sig);
      const slh_key *key = key_for(a, b, mode);
      static const slh_sign_mode modes[] = {SLH_SIGN_REDUNDANT, SLH_SIGN_FAST};
      for (int m = 0; m < 2 && ok; m++) {
        memset(got, 0xaa, sizeof(got));
        size_t len = key ? bonsai_sign((bonsai_mode)mode, key, msg, ml, ctx, cl,
                                       NULL, modes[m], got)
                         : 0;
        ok = len == sl && memcmp(got, sig, sl) == 0;
      }
      strncat(name, ": signature", sizeof(name) - strlen(name) - 1);
    } else if (strcmp(kind, "VERIFY") == 0) {
      snprintf(name, sizeof(name), "%s", strtok(NULL, " \n"));
      bool valid = atoi(strtok(NULL, " \n")) != 0;
      size_t pl = unhex(strtok(NULL, " \n"), a);
      size_t ml = unhex(strtok(NULL, " \n"), msg);
      size_t cl = unhex(strtok(NULL, " \n"), ctx);
      size_t sl = unhex(strtok(NULL, " \n"), sig);
      ok = bonsai_verify(a, pl, msg, ml, ctx, cl, sig, sl) == valid;
      strncat(name, valid ? ": verifies" : ": rejected",
              sizeof(name) - strlen(name) - 1);
    } else {
      continue;
    }
    cases++;
    printf("%-60s %s\n", name, ok ? "ok" : "FAIL");
    failed += !ok;
  }
  fclose(f);
  printf("%d cases: %s\n", cases, failed ? "FAILED" : "all ok");
  return failed != 0;
}
