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

// SLH-BLAKE2s-128s and SLH-BLAKE2s-128f (Starknet L1's BLAKE2s
// instantiation, SLH_HASH_BLAKE2S) against slh_blake2s_ref.py, the
// instantiation from hashlib's BLAKE2s:
//
//   ./test_blake2s <rust/trezor-slh/tests/data/blake2s_ref.txt>
//
// HASH lines: the address and F, H, T, PRF and PRF_msg on the inputs of
// upstream's slh_blake2s_test.rs. SIG lines: key generation, the signature
// (sign_internal: the message as given, opt_rand as given) in every mode,
// and verification; 128f lines in a build with that set (SLH_HAVE_128F).

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <sec/slh_sign.h>

#include "sha2.h"
#include "slh_hw_mock.h"

static size_t unhex(uint8_t *out, size_t max, const char *s) {
  if (strcmp(s, "-") == 0) return 0;
  size_t n = strlen(s) / 2;
  if (n > max) exit(2);
  for (size_t i = 0; i < n; i++) {
    unsigned b;
    sscanf(s + 2 * i, "%2x", &b);
    out[i] = (uint8_t)b;
  }
  return n;
}

// Upstream's sample address under `type`.
static void sample(slh_adrs *a, uint32_t type) {
  slh_adrs_init(a, slh_hash_blake2s.adrs_layout);
  slh_adrs_set_layer(a, 3);
  slh_adrs_set_tree(a, 0x00123456789abcdeull);
  slh_adrs_set_type(a, type);
  slh_adrs_set_word(a, 1, 0x1ff);
  slh_adrs_set_word(a, 2, 7);
  slh_adrs_set_word(a, 3, 0xdeadbeef);
}

static bool hash_line(const char *name, const uint8_t *want, size_t len) {
  uint8_t pk[16], sk[16], v[48], out[32] = {0};
  memset(pk, 0x11, 16);
  memset(sk, 0x55, 16);
  slh_hash_ctx hc;
  slh_hash_init(&hc, &slh_hash_blake2s, 16, pk, sk);
  slh_adrs a;
  sample(&a, SLH_ADRS_TREE);
  size_t got = 16;
  if (strcmp(name, "ADRS") == 0) {
    got = a.len;
    memcpy(out, a.b, a.len);
  } else if (strcmp(name, "F") == 0) {
    memset(v, 0x22, 16);
    slh_thash(&hc, out, &a, v, 16);
  } else if (strcmp(name, "H") == 0) {
    memset(v, 0x33, 16);
    memset(v + 16, 0x44, 16);
    slh_thash(&hc, out, &a, v, 32);
  } else if (strcmp(name, "T") == 0) {
    memset(v, 0x33, 16);
    memset(v + 16, 0x44, 16);
    memset(v + 32, 0x33, 16);
    slh_stream st;
    slh_t_begin(&st, &hc, &a);
    slh_t_absorb(&st, v, 5);
    slh_t_absorb(&st, v + 5, 43);
    slh_t_finish(&st, out);
  } else if (strcmp(name, "PRF_WOTS") == 0 || strcmp(name, "PRF_FORS") == 0) {
    sample(&a, name[4] == 'W' ? SLH_ADRS_WOTS_PRF : SLH_ADRS_FORS_PRF);
    slh_prf(&hc, out, &a);
  } else {
    return false;
  }
  return got == len && memcmp(out, want, len) == 0;
}

static uint8_t sig[SLH_MAX_SIG_BYTES], sig2[SLH_MAX_SIG_BYTES];
static uint8_t cache[1u << 13];

// The signature in every mode, with the top tree cached or rebuilt.
static bool modes(const slh_params *p, const slh_key *key, const uint8_t *msg,
                  size_t mlen, const uint8_t *opt, size_t len) {
  const slh_hash_vt *vt = &slh_hash_blake2s;
  bool ok = true;
  static const slh_sign_mode checked[] = {SLH_SIGN_REDUNDANT, SLH_SIGN_VERIFIED,
                                          SLH_SIGN_FAST};
  for (int m = 0; m < 3; m++) {
    memset(sig2, 0xAA, sizeof(sig2));
    size_t l = slh_sign_checked(p, vt, checked[m], key, msg, mlen, opt,
                                m == 1 ? cache : NULL, sig2);
    ok &= l == len && memcmp(sig2, sig, len) == 0;
  }
  static const slh_sign_steps steps[] = {
      SLH_STEPS_FORS_TREES, SLH_STEPS_FORS_TREES | SLH_STEPS_REDUNDANT};
  for (int m = 0; m < 2; m++) {
    slh_sign_session st;
    memset(sig2, 0xAA, sizeof(sig2));
    int r = slh_sign_begin(&st, p, vt, key, msg, mlen, opt, m ? cache : NULL,
                           sig2, steps[m])
                ? 1
                : -1;
    unsigned count = 0;
    while (r == 1) {
      r = slh_sign_step(&st);
      count++;
    }
    size_t l = slh_sign_finish(&st);
    ok &= r == 0 && l == len && memcmp(sig2, sig, len) == 0;
    ok &= count >= (unsigned)p->k + p->d;
  }
  return ok;
}

int main(int argc, char **argv) {
  FILE *f = argc > 1 ? fopen(argv[1], "r") : NULL;
  if (!f) {
    fprintf(stderr, "usage: test_blake2s blake2s_ref.txt\n");
    return 2;
  }
  static char line[4096];
  uint8_t prf_msg[16] = {0};
  int failed = 0;
  unsigned hashes = 0, sigs = 0, skipped = 0, r_checked = 0;
  while (fgets(line, sizeof(line), f)) {
    char *tok[10];
    int n = 0;
    for (char *t = strtok(line, " \n"); t && n < 10; t = strtok(NULL, " \n")) {
      tok[n++] = t;
    }
    if (n == 0 || tok[0][0] == '#') continue;
    if (strcmp(tok[0], "HASH") == 0 && n == 3) {
      uint8_t want[32];
      size_t len = unhex(want, sizeof(want), tok[2]);
      if (strcmp(tok[1], "PRF_MSG") == 0) {
        memcpy(prf_msg, want, 16);  // checked on a signature below
        continue;
      }
      bool ok = hash_line(tok[1], want, len);
      printf("%-8s as upstream's test spells it: %s\n", tok[1],
             ok ? "ok" : "FAIL");
      failed += !ok;
      hashes++;
      continue;
    }
    if (strcmp(tok[0], "SIG") != 0 || n != 9) {
      printf("FAIL: line not understood\n");
      return 1;
    }
    const slh_params *p = NULL;
    if (strcmp(tok[1], "128s") == 0) p = &slh_params_128s;
#if SLH_HAVE_128F
    if (strcmp(tok[1], "128f") == 0) p = &slh_params_128f;
#endif
    if (!p) {
      skipped++;
      continue;
    }
    uint8_t seed[48], opt[16], root[16], digest[32], want[32];
    static uint8_t msg[1024];
    unhex(seed, 16, tok[2]);
    unhex(seed + 16, 16, tok[3]);
    unhex(seed + 32, 16, tok[4]);
    unhex(opt, 16, tok[5]);
    size_t mlen = unhex(msg, sizeof(msg), tok[6]);
    unhex(root, 16, tok[7]);
    unhex(want, 32, tok[8]);
    const slh_hash_vt *vt = &slh_hash_blake2s;
    slh_key key;
    bool keys = slh_backend_fits(p, vt) && slh_keygen(p, vt, &key, seed, cache);
    keys = keys && memcmp(key.pk_root, root, 16) == 0 &&
           memcmp(key.pk_seed, seed + 32, 16) == 0;
    size_t len = slh_sign(p, vt, &key, msg, mlen, opt, NULL, sig);
    sha256_Raw(sig, len, digest);
    bool same = len == slh_sig_bytes(p) && memcmp(digest, want, 32) == 0;
    // Upstream's PRF_msg test: SK.prf 0x66.., opt_rand 0x77.., "message".
    if (seed[16] == 0x66 && opt[0] == 0x77 && mlen == 7) {
      same &= memcmp(sig, prf_msg, 16) == 0;
      r_checked++;
    }
    bool every = modes(p, &key, msg, mlen, opt, len);
    bool verifies =
        slh_verify(p, vt, key.pk_seed, key.pk_root, msg, mlen, sig, len);
    // One bit changed in R, in FORS, in the bottom and in the top layer;
    // another message; a signature cut short; another backend.
    bool rejects = true;
    size_t fors = (size_t)p->k * (1 + p->a) * 16;
    const size_t at[] = {3, 16 + fors - 9, 16 + fors + 40, len - 1};
    for (size_t i = 0; i < 4; i++) {
      sig[at[i]] ^= 0x20;
      rejects &=
          !slh_verify(p, vt, key.pk_seed, key.pk_root, msg, mlen, sig, len);
      sig[at[i]] ^= 0x20;
    }
    msg[mlen] = 1;
    rejects &=
        !slh_verify(p, vt, key.pk_seed, key.pk_root, msg, mlen + 1, sig, len);
    rejects &=
        !slh_verify(p, vt, key.pk_seed, key.pk_root, msg, mlen, sig, len - 16);
    rejects &= !slh_verify(p, &slh_hash_sha2, key.pk_seed, key.pk_root, msg,
                           mlen, sig, len);
    bool ok = keys && same && every && verifies && rejects;
    printf(
        "SLH-BLAKE2s-%s, %4zu B message: key %s, signature %s, every mode "
        "%s, verification %s, changed ones %s\n",
        p->name, mlen, keys ? "identical" : "DIFFERENT",
        same ? "identical" : "DIFFERENT", every ? "ok" : "FAIL",
        verifies ? "ok" : "FAIL", rejects ? "rejected" : "ACCEPTED");
    failed += !ok;
    sigs++;
  }
  fclose(f);
  // Nothing checked is a failure: the file's lines, and R at least once.
  bool counted = hashes == 6 && sigs + skipped == 8 && r_checked >= 1 &&
                 (SLH_HAVE_128F ? skipped == 0 : skipped > 0);
  printf("%u functions, %u signatures (%u of a set not built): %s\n", hashes,
         sigs, skipped, counted ? "ok" : "FAIL");
  failed += !counted;
  printf("%s\n", failed ? "FAILED" : "all ok");
  return failed != 0;
}
