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

// SHRINCS against the BIP (github.com/SHRINCS/shrincs-bip at 4a01ad5): the
// test-vector generator (tools/gen_test_vectors.py) writes vectors/*.csv and
// commits only their SHA-256 (vectors/*.csv.fp). This test writes the same
// CSV files byte for byte from slh_shrincs and compares the fingerprints,
// then checks caching, verification before release and the state hook.

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <sec/slh_shrincs.h>

#include "sha2.h"

static const char *KEYGEN_FP =
    "bb95274a3fdcca72c7743fe0f4336827e62bab92f8a048320edacfc0548f672a";
static const char *SIGS_FP =
    "d63891b6bbc7076b8e7b2b7e8c8e6a8ed346d45f1b2f77c2d37f49a9e21c364a";

// For `official`: the keygen seed of uxmss-6 and the stateless vector.
static uint8_t g_u6_seed[48], g_u6_sk[82];
static uint8_t g_sl_sig_sha256[32];
static size_t g_sl_sig_len;

static char *g_csv;
static size_t g_len, g_cap;

static void put(const char *s) {
  size_t l = strlen(s);
  if (g_len + l + 1 > g_cap) {
    g_cap = (g_len + l + 1) * 2;
    g_csv = realloc(g_csv, g_cap);
  }
  memcpy(g_csv + g_len, s, l + 1);
  g_len += l;
}

static void put_hex(const uint8_t *b, size_t n) {
  char h[3];
  for (size_t i = 0; i < n; i++) {
    snprintf(h, sizeof(h), "%02x", b[i]);
    put(h);
  }
}

static void unhex(const char *s, uint8_t *out) {
  for (size_t i = 0; s[2 * i]; i++) {
    unsigned v;
    sscanf(s + 2 * i, "%2x", &v);
    out[i] = (uint8_t)v;
  }
}

static int check_fp(const char *name, const char *want) {
  uint8_t d[32];
  char got[65];
  sha256_Raw((const uint8_t *)g_csv, g_len, d);
  for (int i = 0; i < 32; i++) snprintf(got + 2 * i, 3, "%02x", d[i]);
  int ok = strcmp(got, want) == 0;
  printf("%-22s fingerprint %s  %s\n", name, got,
         ok ? "matches the BIP" : "DIFFERS");
  return !ok;
}

static int keygen_vectors(const slh_hash_vt *vt) {
  static const struct {
    const char *seed;
    uint8_t shape, depth;
  } in[] = {
      {"bxmss-5", 1, 5}, {"bxmss-8", 1, 8}, {"uxmss-5", 0, 5},
      {"uxmss-6", 0, 6}, {"uxmss-8", 0, 8}, {"uxmss-255", 0, 255},
  };
  g_len = 0;
  put("seed,structure,seckey,pubkey\r\n");
  for (size_t i = 0; i < sizeof(in) / sizeof(in[0]); i++) {
    uint8_t buf[16], derived[64], sk[82], pk[48];
    size_t l = strlen(in[i].seed);
    memcpy(buf, in[i].seed, l);
    buf[l] = '1';
    sha256_Raw(buf, l + 1, derived);
    buf[l] = '2';
    sha256_Raw(buf, l + 1, derived + 32);
    shrincs_key key;
    if (!shrincs_keygen(vt, derived, in[i].shape, in[i].depth, &key, NULL,
                        NULL)) {
      printf("keygen rejected %s\n", in[i].seed);
      return 1;
    }
    shrincs_key_serialize(&key, sk);
    shrincs_pubkey(&key, pk);
    uint8_t st[2] = {in[i].shape, in[i].depth};
    if (strcmp(in[i].seed, "uxmss-6") == 0) {
      memcpy(g_u6_seed, derived, 48);
      memcpy(g_u6_sk, sk, 82);
    }
    put_hex(derived, 48);
    put(",");
    put_hex(st, 2);
    put(",");
    put_hex(sk, 82);
    put(",");
    put_hex(pk, 48);
    put("\r\n");
  }
  return check_fp("keygen.csv", KEYGEN_FP);
}

static const char *SK_U6 =
    "9808b8a20a3985fe718939c9346d8965d46620508f040f53774de8070795a061"
    "759a6b5e090187b5ec68cd47e03b7339b001fdf281e15e0cdf8f43c54ebc8a96"
    "000608aaad9493ab2c607c3c3addfa746b6b";
static const char *SK_B5 =
    "659f1db58b8e2d879fc3915ba778c93b62262cbc144bf4707d0705780ba2e2e8"
    "fd88bc133af444b91aa77bcd01bd27dda8750154f486a3e00a563d51d96729ad"
    "0105d5dab9e1d2e67006791e40f0a8e5f1a9";
static const char *SK_U255 =
    "da5224d25101b32ec768fe5d206ec439c1fd6eedad5b4f07ead77a8a36b1158b"
    "18c9d2e2458f0582e6c6b00c8730d32e4f1e1570c8dba6513f40863fb1182bd0"
    "00ff3f9abe47a311611b9c19528571e21f23";

static uint8_t g_sig[SHRINCS_SL_SIG_BYTES];

static int sig_vectors(const slh_hash_vt *vt) {
  static const struct {
    const char **sk;
    long ctr;  // -1: stateless
  } in[] = {{&SK_U6, 0},  {&SK_U6, 2},    {&SK_B5, 22},
            {&SK_U6, -1}, {&SK_U255, 64}, {&SK_U255, 254}};
  static const uint8_t msg[] = "hello";
  g_len = 0;
  put("seckey,pubkey,message,ctx,opt_rand,state_ctr,signature\r\n");
  int bad = 0;
  for (size_t i = 0; i < sizeof(in) / sizeof(in[0]); i++) {
    uint8_t sk[82], pk[48];
    unhex(*in[i].sk, sk);
    shrincs_key key;
    shrincs_key_parse(&key, sk);
    shrincs_pubkey(&key, pk);
    size_t len =
        in[i].ctr < 0
            ? shrincs_sign_stateless(vt, &key, msg, 5, NULL, 0, NULL, NULL,
                                     SLH_SIGN_FAST, g_sig)
            : shrincs_sign_stateful(vt, &key, (uint64_t)in[i].ctr, NULL, msg, 5,
                                    NULL, 0, NULL, true, g_sig);
    bool ok = len > 0 && shrincs_verify(vt, pk, msg, 5, NULL, 0, g_sig, len);
    if (!ok) {
      printf("vector %zu: signing or verification failed\n", i + 1);
      bad = 1;
    }
    if (in[i].ctr < 0) {
      sha256_Raw(g_sig, len, g_sl_sig_sha256);
      g_sl_sig_len = len;
    }
    char c[24];
    put_hex(sk, 82);
    put(",");
    put_hex(pk, 48);
    put(",");
    put_hex(msg, 5);
    put(",,,");
    if (in[i].ctr >= 0) {
      snprintf(c, sizeof(c), "%ld", in[i].ctr);
      put(c);
    }
    put(",");
    put_hex(g_sig, len);
    put("\r\n");
  }
  return bad | check_fp("signatures_valid.csv", SIGS_FP);
}

// Caching, verification before release, tampering and the state hook.
static uint64_t g_reserved;
static int g_sign_calls_before_reserve;

static bool reserve(void *ctx, uint64_t next) {
  (void)ctx;
  g_reserved = next;
  return next != 7;  // storage "fails" for counter 6
}

static int behaviour(const slh_hash_vt *vt) {
  uint8_t seed[48];
  for (int i = 0; i < 48; i++) seed[i] = (uint8_t)(i * 13 + 5);
  static uint8_t spine[32][16], right[32][16];
  shrincs_sf_cache cache = {spine, right, NULL};
  shrincs_key a, b;
  shrincs_keygen(vt, seed, SHRINCS_SHAPE_UNBALANCED, 31, &a, NULL, &cache);
  shrincs_keygen(vt, seed, SHRINCS_SHAPE_UNBALANCED, 31, &b, NULL, NULL);
  int bad = memcmp(a.sf_root, b.sf_root, 16) != 0;
  uint8_t pk[48];
  shrincs_pubkey(&a, pk);
  static uint8_t s1[SHRINCS_SF_SIG_MAX_BYTES], s2[SHRINCS_SF_SIG_MAX_BYTES];
  static const uint8_t msg[] = "SPHINCS-family benchmark message";
  shrincs_state st = {reserve, NULL};
  for (uint64_t ctr = 0; ctr <= 32; ctr++) {
    g_reserved = 0;
    size_t l1 =
        shrincs_sign_stateful(vt, &a, ctr, &st, msg, sizeof(msg),
                              (const uint8_t *)"trezor", 6, &cache, true, s1);
    size_t l2 =
        shrincs_sign_stateful(vt, &a, ctr, NULL, msg, sizeof(msg),
                              (const uint8_t *)"trezor", 6, NULL, false, s2);
    if (ctr == 32) {
      bad |= l1 != 0 || l2 != 0;  // past the last leaf
      continue;
    }
    if (ctr == 6) {
      bad |= l1 != 0 || g_reserved != 7;  // reserve failed: nothing signed
      continue;
    }
    bad |= g_reserved != ctr + 1 || l1 == 0 || l1 != l2 ||
           memcmp(s1, s2, l1) != 0 ||
           !shrincs_verify(vt, pk, msg, sizeof(msg), (const uint8_t *)"trezor",
                           6, s1, l1);
    s1[l1 / 2] ^= 1;
    bad |= shrincs_verify(vt, pk, msg, sizeof(msg), (const uint8_t *)"trezor",
                          6, s1, l1);
  }
  (void)g_sign_calls_before_reserve;
  printf("%-22s cache, store-then-sign, tampering  %s\n", "behaviour",
         bad ? "FAIL" : "ok");
  return bad;
}

// The device's SHRINCS vectors (bench/slh_secure_bench_official.h, via
// official_vectors.py): keygen.csv's uxmss-6 row (seed, secret key), and
// signatures_valid.csv's stateless vector 4 (its secret key, the
// signature's length and SHA-256), printed only when both CSVs match the
// BIP.
static int official(void) {
  if (keygen_vectors(&slh_hash_sha2) || sig_vectors(&slh_hash_sha2)) return 1;
  uint8_t sk[82];
  unhex(SK_U6, sk);
  printf("SHRINCS ");
  for (int i = 0; i < 48; i++) printf("%02x", g_u6_seed[i]);
  printf(" ");
  for (int i = 0; i < 82; i++) printf("%02x", g_u6_sk[i]);
  printf(" ");
  for (int i = 0; i < 82; i++) printf("%02x", sk[i]);
  printf(" %zu ", g_sl_sig_len);
  for (int i = 0; i < 32; i++) printf("%02x", g_sl_sig_sha256[i]);
  printf("\n");
  return 0;
}

int main(int argc, char **argv) {
  if (argc > 1 && strcmp(argv[1], "official") == 0) return official();
  // Every SHA-2 backend; the HASH-peripheral ones on the host's model.
  const slh_hash_vt *vts[] = {&slh_hash_sha2,
                              &slh_hash_sha2_opt,
                              &slh_hash_sha2_hw_opt,
                              &slh_hash_sha2_hw_opt2,
                              &slh_hash_sha2_hw_opt3,
                              &slh_hash_sha2_hw_opt4,
                              &slh_hash_sha2_hw_seed_replay_236c,
                              &slh_hash_sha2_hw_ctx,
                              &slh_hash_sha2_hw_ctx_exact};
  int failed = 0;
  for (size_t i = 0; i < sizeof(vts) / sizeof(vts[0]); i++) {
    if (argc > 1 && i > 0) break;
    printf("== %s\n", vts[i]->name);
    failed += keygen_vectors(vts[i]);
    failed += sig_vectors(vts[i]);
    failed += behaviour(vts[i]);
  }
  printf(failed ? "FAILED\n" : "all ok\n");
  free(g_csv);
  return failed != 0;
}
