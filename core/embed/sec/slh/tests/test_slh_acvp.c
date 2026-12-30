// NIST ACVP SLH-DSA-{SHA2,SHAKE}-128s keyGen, sigGen and sigVer vectors,
// and the -128f ones in a build with that set (lines from
// acvp_vectors.py), against slh_keygen, slh_sign and slh_verify; the SHA-2
// sets also through the HASH peripheral backend on the mock.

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

// test_slh_acvp <vectors> [128f]: the 128s lines, and in a build with
// SLH-DSA-*-128f (SLH_HAVE_128F) its lines too; with "128f", only those.
int main(int argc, char **argv) {
  if (argc != 2 && argc != 3) return 2;
  FILE *f = fopen(argv[1], "r");
  if (f == NULL) return 2;
  bool only_fast = argc == 3 && strcmp(argv[2], "128f") == 0;
  if (argc == 3 && !only_fast) return 2;
  static char line[1 << 17];
  static uint8_t a[64], b[64], c[64], d[64], msg[1 << 15], sig[17408],
      got[17408];
  int passed = 0, failed = 0, pass_f = 0, all_f = 0;
  while (fgets(line, sizeof(line), f)) {
    char *kind = strtok(line, " \n"), *set = strtok(NULL, " \n");
    bool sha2 = strncmp(set, "sha2", 4) == 0;
    bool fast = strstr(set, "128f") != NULL;
    if (only_fast && !fast) continue;
#if SLH_HAVE_128F
    const slh_params *p = fast ? &slh_params_128f : &slh_params_128s;
#else
    if (fast) continue;  // no 128f signer in this build
    const slh_params *p = &slh_params_128s;
#endif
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
        slh_key_bind(p, vts[v], &key);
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
      if (fast) all_f++, pass_f += ok;
      if (ok) {
        passed++;
      } else {
        failed++;
        printf("FAIL %s %s with %s\n", kind, set, vts[v]->name);
      }
    }
  }
  if (only_fast && all_f == 0) {
    printf("ACVP SLH-DSA-128f: not in this build (SLH_HAVE_128F)\n");
    return 1;
  }
  printf("ACVP SLH-DSA-128s: %d/%d pass", passed - pass_f,
         passed + failed - all_f);
  if (all_f != 0) printf(", SLH-DSA-128f: %d/%d pass", pass_f, all_f);
  printf("\n");
  return failed != 0;
}
