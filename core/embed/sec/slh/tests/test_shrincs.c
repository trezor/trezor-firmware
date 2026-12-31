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

// SHRINCS against the BIP, its stateless path. BIP 363 (bitcoin/bips#2407
// at 0e04c85) has no vectors yet; these are from shrincs-bip at 4a01ad5,
// whose test-vector generator (tools/gen_test_vectors.py)
// writes vectors/*.csv and commits only their SHA-256 (vectors/*.csv.fp).
// This test writes keygen.csv byte for byte from slh_shrincs and compares
// its fingerprint. signatures_valid.csv also holds stateful signatures,
// which the framework no longer makes; its stateless vector 4 is checked by
// its length and SHA-256 (taken while the whole CSV still matched). Then
// the top-tree cache, tampering and the refusal of stateful signatures.

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <sec/slh_shrincs.h>

#include "sha2.h"

static const char *KEYGEN_FP =
    "bb95274a3fdcca72c7743fe0f4336827e62bab92f8a048320edacfc0548f672a";
// signatures_valid.csv, vector 4: the stateless signature of "hello".
static const size_t SL_SIG_LEN = 5777;
static const char *SL_SIG_SHA256 =
    "662c2051f9ba88a95391d3b232f72ccab4179aaa99d6e0410b0e62d8629f65e7";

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
    if (!shrincs_keygen(vt, derived, in[i].shape, in[i].depth, &key, NULL)) {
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
static uint8_t g_sig[SHRINCS_SL_SIG_BYTES];

static void hex32(const uint8_t d[32], char out[65]) {
  for (int i = 0; i < 32; i++) snprintf(out + 2 * i, 3, "%02x", d[i]);
}

// The BIP's stateless vector: deterministic signature of "hello" with
// uxmss-6's secret key, no context.
static int stateless_vector(const slh_hash_vt *vt) {
  uint8_t sk[82], pk[48];
  unhex(SK_U6, sk);
  shrincs_key key;
  shrincs_key_parse(&key, sk);
  shrincs_pubkey(&key, pk);
  static const uint8_t msg[] = "hello";
  size_t len = shrincs_sign_stateless(vt, &key, msg, 5, NULL, 0, NULL, NULL,
                                      SLH_SIGN_FAST, g_sig);
  sha256_Raw(g_sig, len, g_sl_sig_sha256);
  g_sl_sig_len = len;
  char got[65];
  hex32(g_sl_sig_sha256, got);
  int bad = len != SL_SIG_LEN || strcmp(got, SL_SIG_SHA256) != 0 ||
            !shrincs_verify(vt, pk, msg, 5, NULL, 0, g_sig, len);
  printf("%-22s %zu B, SHA-256 %s  %s\n", "stateless vector 4", len, got,
         bad ? "DIFFERS" : "matches the BIP");
  return bad;
}

// The top-tree cache, context, tampering, and what verify refuses.
static int behaviour(const slh_hash_vt *vt) {
  uint8_t seed[48];
  for (int i = 0; i < 48; i++) seed[i] = (uint8_t)(i * 13 + 5);
  static uint8_t top[1 << 14], s1[SHRINCS_SL_SIG_BYTES],
      s2[SHRINCS_SL_SIG_BYTES];
  int bad = slh_top_cache_bytes(&slh_params_shrincs) > sizeof(top);
  shrincs_key a, b;
  bad |= !shrincs_keygen(vt, seed, SHRINCS_SHAPE_UNBALANCED, 31, &a, top);
  bad |= !shrincs_keygen(vt, seed, SHRINCS_SHAPE_UNBALANCED, 31, &b, NULL);
  bad |= memcmp(&a, &b, sizeof(a)) != 0;
  // Structures keygen refuses: the BIP's (a reserved shape, depth 0, a
  // balanced tree deeper than BXMSS_MAX_DEPTH = 32), and balanced trees
  // deeper than it computes.
  bad |= shrincs_keygen(vt, seed, 2, 5, &b, NULL);
  bad |= shrincs_keygen(vt, seed, SHRINCS_SHAPE_UNBALANCED, 0, &b, NULL);
  bad |= shrincs_keygen(vt, seed, SHRINCS_SHAPE_BALANCED, 0, &b, NULL);
  bad |= shrincs_keygen(vt, seed, SHRINCS_SHAPE_BALANCED, 33, &b, NULL);
  bad |= shrincs_keygen(vt, seed, SHRINCS_SHAPE_BALANCED,
                        SHRINCS_BXMSS_AFFORDABLE_DEPTH + 1, &b, NULL);
  uint8_t pk[48];
  shrincs_pubkey(&a, pk);
  static const uint8_t msg[] = "SPHINCS-family benchmark message";
  static const uint8_t ctx[] = "trezor";
  size_t l1 = shrincs_sign_stateless(vt, &a, msg, sizeof(msg), ctx, 6, NULL,
                                     top, SLH_SIGN_FAST, s1);
  size_t l2 = shrincs_sign_stateless(vt, &a, msg, sizeof(msg), ctx, 6, NULL,
                                     NULL, SLH_SIGN_FAST, s2);
  bad |= l1 != SHRINCS_SL_SIG_BYTES || l1 != l2 || memcmp(s1, s2, l1) != 0;
  bad |= !shrincs_verify(vt, pk, msg, sizeof(msg), ctx, 6, s1, l1);
  // Another context, a changed byte.
  bad |= shrincs_verify(vt, pk, msg, sizeof(msg), ctx, 5, s1, l1);
  s1[l1 / 2] ^= 1;
  bad |= shrincs_verify(vt, pk, msg, sizeof(msg), ctx, 6, s1, l1);
  s1[l1 / 2] ^= 1;
  // A stateful indicator (a leaf height), or another length: refused.
  s1[0] = SHRINCS_FXMSS_HEIGHT - 1;
  bad |= shrincs_verify(vt, pk, msg, sizeof(msg), ctx, 6, s1, l1);
  s1[0] = SHRINCS_FXMSS_HEIGHT;
  bad |= shrincs_verify(vt, pk, msg, sizeof(msg), ctx, 6, s1, l1 - 1);
  // Messages longer than 512 bytes (BIP 363 caps them at 2^61 - 384): the
  // framing is a prefix and the message is hashed in place, so the
  // signature equals the plain signer's over the framed message laid out in
  // one buffer, 0 || len(ctx) || ctx || sf_root || msg.
  static uint8_t big[2000], framed[2 + 6 + 16 + sizeof(big)];
  for (size_t i = 0; i < sizeof(big); i++) big[i] = (uint8_t)(i * 7 + 3);
  const size_t longs[] = {513, sizeof(big)};
  for (size_t t = 0; t < 2; t++) {
    size_t ml = longs[t];
    size_t lb = shrincs_sign_stateless(vt, &a, big, ml, ctx, 6, NULL, NULL,
                                       SLH_SIGN_FAST, s2);
    bad |= lb != SHRINCS_SL_SIG_BYTES;
    bad |= !shrincs_verify(vt, pk, big, ml, ctx, 6, s2, lb);
    bad |= shrincs_verify(vt, pk, big, ml - 1, ctx, 6, s2, lb);
    size_t m = 0;
    framed[m++] = 0;
    framed[m++] = 6;
    memcpy(framed + m, ctx, 6);
    m += 6;
    memcpy(framed + m, a.sf_root, 16);
    m += 16;
    memcpy(framed + m, big, ml);
    m += ml;
    slh_key sl;
    memcpy(sl.sk_seed, a.sk_seed, 16);
    memcpy(sl.sk_prf, a.sk_prf, 16);
    memcpy(sl.pk_seed, a.pk_seed, 16);
    memcpy(sl.pk_root, a.sl_root, 16);
    slh_key_bind(&slh_params_shrincs, vt, a.sk_prf, &sl);
    static uint8_t plain[SLH_MAX_SIG_BYTES];
    size_t lp = slh_sign_checked(&slh_params_shrincs, vt, SLH_SIGN_FAST, &sl,
                                 framed, m, a.pk_seed, NULL, plain);
    bad |= lp + 1 != lb || memcmp(plain, s2 + 1, lp) != 0;
  }
  // A buffer of SLH_MAX_SIG_BYTES holds a SHRINCS signature, indicator
  // included: tight where SHRINCS is the only set (test_shrincs_only).
  static struct {
    uint8_t sig[SLH_MAX_SIG_BYTES];
    uint8_t guard[16];
  } tight;
  memset(tight.guard, 0xA5, sizeof(tight.guard));
  size_t l3 = shrincs_sign_stateless(vt, &a, msg, sizeof(msg), ctx, 6, NULL,
                                     NULL, SLH_SIGN_FAST, tight.sig);
  bad |= l3 != SHRINCS_SL_SIG_BYTES;
  for (size_t i = 0; i < sizeof(tight.guard); i++) {
    bad |= tight.guard[i] != 0xA5;
  }
  printf("%-22s cache, tampering, stateful refused  %s\n", "behaviour",
         bad ? "FAIL" : "ok");
  return bad;
}

// The device's SHRINCS vectors (bench/slh_secure_bench_official.h, via
// official_vectors.py): keygen.csv's uxmss-6 row (seed, secret key), and
// signatures_valid.csv's stateless vector 4 (its secret key, the
// signature's length and SHA-256), printed only when both match the BIP.
static int official(void) {
  if (keygen_vectors(&slh_hash_sha2) || stateless_vector(&slh_hash_sha2)) {
    return 1;
  }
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
  const slh_hash_vt *vts[] = {&slh_hash_sha2, &slh_hash_sha2_opt,
                              &slh_hash_sha2_small, &slh_hash_sha2_hw_reseed};
  int failed = 0;
  for (size_t i = 0; i < sizeof(vts) / sizeof(vts[0]); i++) {
    if (argc > 1 && i > 0) break;
    printf("== %s\n", vts[i]->name);
    failed += keygen_vectors(vts[i]);
    failed += stateless_vector(vts[i]);
    failed += behaviour(vts[i]);
  }
  printf(failed ? "FAILED\n" : "all ok\n");
  free(g_csv);
  return failed != 0;
}
