// NIST ACVP SLH-DSA-{SHA2,SHAKE}-128s keyGen, sigGen and sigVer vectors
// (lines from acvp_vectors.py), against slh_keygen, slh_sign and
// slh_verify; the SHA-2 set also through the HASH peripheral backend on the
// mock.

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <sec/slh_sign.h>

#include "slh_hw_mock.h"

static size_t unhex(const char *s, uint8_t *out) {
  if (strcmp(s, "-") == 0) return 0;
  size_t n = strlen(s) / 2;
  for (size_t i = 0; i < n; i++) sscanf(s + 2 * i, "%2hhx", &out[i]);
  return n;
}

// test_slh_acvp <vectors>
int main(int argc, char **argv) {
  if (argc != 2) return 2;
  FILE *f = fopen(argv[1], "r");
  if (f == NULL) return 2;
  static char line[1 << 17];
  static uint8_t a[64], b[64], c[64], d[64], msg[1 << 15], sig[1 << 15],
      got[1 << 15];
  int passed = 0, failed = 0;
  while (fgets(line, sizeof(line), f)) {
    char *kind = strtok(line, " \n"), *set = strtok(NULL, " \n");
    bool sha2 = strncmp(set, "sha2", 4) == 0;
    const slh_params *p = &slh_params_128s;
    // SHA-2: the reference, sha2-opt, sha2-small and the HASH peripheral
    // (host mock).
    const slh_hash_vt *vts[5] = {sha2 ? &slh_hash_sha2 : &slh_hash_shake,
                                 sha2 ? &slh_hash_sha2_opt : NULL,
                                 sha2 ? &slh_hash_sha2_small : NULL,
                                 sha2 ? &slh_hash_sha2_hw_reseed : NULL, NULL};
    for (int v = 0; v < 4 && vts[v]; v++) {
      bool ok;
      if (strcmp(kind, "KEYGEN") == 0) {
        static char f1[64], f2[64], f3[64], f4[128];
        if (v == 0) {
          strcpy(f1, strtok(NULL, " \n"));
          strcpy(f2, strtok(NULL, " \n"));
          strcpy(f3, strtok(NULL, " \n"));
          strcpy(f4, strtok(NULL, " \n"));
        }
        uint8_t seed[48];
        unhex(f1, seed);
        unhex(f2, seed + 16);
        unhex(f3, seed + 32);
        unhex(f4, d);
        slh_key key;
        slh_keygen(p, vts[v], &key, seed, NULL);
        ok = memcmp(d, key.pk_seed, 16) == 0 &&
             memcmp(d + 16, key.pk_root, 16) == 0;
      } else if (strcmp(kind, "SIGN") == 0) {
        static size_t mlen, slen;
        if (v == 0) {
          unhex(strtok(NULL, " \n"), a);
          unhex(strtok(NULL, " \n"), b);
          mlen = unhex(strtok(NULL, " \n"), msg);
          slen = unhex(strtok(NULL, " \n"), sig);
        }
        slh_key key;
        memcpy(key.sk_seed, a, 16);
        memcpy(key.sk_prf, a + 16, 16);
        memcpy(key.pk_seed, a + 32, 16);
        memcpy(key.pk_root, a + 48, 16);
        slh_key_bind(p, vts[v], a + 16, &key);
        size_t len = slh_sign(p, vts[v], &key, msg, mlen, b, NULL, got);
        ok = len == slen && memcmp(got, sig, len) == 0;
      } else {
        static size_t mlen, slen;
        static int expect;
        if (v == 0) {
          unhex(strtok(NULL, " \n"), c);
          mlen = unhex(strtok(NULL, " \n"), msg);
          slen = unhex(strtok(NULL, " \n"), sig);
          expect = atoi(strtok(NULL, " \n"));
        }
        ok = slh_verify(p, vts[v], c, c + 16, msg, mlen, sig, slen) == expect;
      }
      if (ok) {
        passed++;
      } else {
        failed++;
        printf("FAIL %s %s with %s\n", kind, set, vts[v]->name);
      }
    }
  }
  printf("ACVP SLH-DSA-128s: %d/%d pass\n", passed, passed + failed);
  return failed != 0;
}
