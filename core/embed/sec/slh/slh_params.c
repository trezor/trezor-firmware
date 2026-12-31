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

// Part of slh_signer.c, not built on its own.

#include "slh_core.h"

// The admissible sets' digests (slh_params_digest), one per set (see
// ADMISSIBLE below; params_test checks them).
#define DIGEST_128S                                                           \
  0xdd, 0xbe, 0xae, 0x54, 0xb6, 0x09, 0x63, 0x11, 0xa9, 0x79, 0xc8, 0xbf,     \
      0x6d, 0xf1, 0x35, 0x2f, 0x5d, 0xc9, 0xcf, 0x8f, 0xc5, 0x9e, 0x43, 0x80, \
      0xc5, 0x1f, 0x48, 0x12, 0x75, 0x1a, 0xcc, 0x80
#define DIGEST_SHRINCS                                                        \
  0xf3, 0xc1, 0x37, 0x60, 0x17, 0xa4, 0x97, 0x77, 0x08, 0x0e, 0x3e, 0x01,     \
      0x09, 0x06, 0x17, 0xec, 0x89, 0xd6, 0xe6, 0x87, 0x1f, 0x9e, 0x60, 0x8f, \
      0x64, 0xd7, 0xf7, 0x17, 0xa3, 0x35, 0x08, 0x77
#define DIGEST_BONSAI                                                         \
  0x8c, 0x04, 0x47, 0x01, 0xc0, 0xe5, 0xeb, 0xc0, 0xd2, 0x05, 0x9e, 0xe6,     \
      0x33, 0x40, 0x6e, 0x6c, 0x7f, 0xea, 0xc7, 0xcd, 0xbe, 0x45, 0xea, 0x02, \
      0xea, 0xe8, 0xbb, 0x62, 0x80, 0xa8, 0x7c, 0x47
#define DIGEST_BONSAI_CUSTODY                                                 \
  0xd9, 0xeb, 0x18, 0x16, 0xb3, 0xf9, 0x94, 0xb3, 0xc0, 0xaa, 0xa6, 0xea,     \
      0x02, 0x79, 0x46, 0x6a, 0xf1, 0xaf, 0x5d, 0x0d, 0xbc, 0x25, 0xbc, 0x86, \
      0x82, 0x4a, 0x20, 0xfb, 0xbe, 0x6d, 0x19, 0xc0
#define DIGEST_LEANSPHINCS160                                                 \
  0x90, 0xcc, 0x17, 0x91, 0x30, 0xe5, 0xde, 0x39, 0x5d, 0x9b, 0x2b, 0xd4,     \
      0xca, 0x11, 0xfd, 0xe2, 0xfb, 0x04, 0x60, 0xad, 0xdc, 0xac, 0x17, 0x8a, \
      0xff, 0xa2, 0xed, 0x35, 0x2a, 0x3c, 0xa3, 0xea

// ---------------------------------------------------------------------------
// Parameter sets (layers bottom to top)
// ---------------------------------------------------------------------------

// The signature limit of each set, and what is missing to keep it:
// slh_sign.h, "Signature limits".

#if SLH_HAVE_128S
// FIPS 205 SLH-DSA-*-128s: up to 2^64 signatures per key.
const slh_params slh_params_128s = {
    .name = "128s",
    .n = 16,
    .d = 7,
    .height = {9, 9, 9, 9, 9, 9, 9},
    .live = {9, 9, 9, 9, 9, 9, 9},
    .wots = {35, 16, 0},
    .k = 14,
    .a = 12,
};
#endif

// SHRINCS BIP 5a6878a stateless fallback: h 45, d 5, k 10, a 13; a budget
// of 2^40 signatures per key.
#if SLH_HAVE_SHRINCS
const slh_params slh_params_shrincs = {
    .name = "shrincs",
    .n = 16,
    .d = 5,
    .height = {9, 9, 9, 9, 9},
    .live = {9, 9, 9, 9, 9},
    .wots = {35, 16, 0},
    .k = 10,
    .a = 13,
};
#endif

#if SLH_HAVE_BONSAI
// Bonsai, ZIP 274 (zcash/zips, zip-0274.md; valargroup/bonsai 3ce1dfa,
// ZPQ-B2SB-160): layers 8/8/16 of which a regular key keeps 7/7/9, WOTS+C
// with 53 3-bit digits after one zero bit, digit sum 232, FORS 18 x 2^10.
// Signing budget: 2^21 signatures per regular key.
const slh_params slh_params_bonsai = {
    .name = "bonsai",
    .n = 20,
    .d = 3,
    .height = {8, 8, 16},
    .live = {7, 7, 9},
    .wots = {53, 8, 0},
    .wotsc_sum = 232,
    .wotsc_zero = 1,
    .k = 18,
    .a = 10,
    .msg_mode = SLH_MSG_ZIP274,
};
// The high-volume ("custody") key: the same trees, every one in full.
// Signing budget: 2^28 signatures.
const slh_params slh_params_bonsai_custody = {
    .name = "bonsai-custody",
    .n = 20,
    .d = 3,
    .height = {8, 8, 16},
    .live = {8, 8, 16},
    .wots = {53, 8, 0},
    .wotsc_sum = 232,
    .wotsc_zero = 1,
    .k = 18,
    .a = 10,
    .msg_mode = SLH_MSG_ZIP274,
};
#endif

#if SLH_HAVE_LEANSPHINCS160
// leanSPHINCS-160 (EIP-8141; ethereum/lean-sphincs 27c690a, Scheme/Spec.lean):
// n 20, layers 5/5/20 of which the standard profile keeps 5/5/10, WOTS+C
// with 40 4-bit digits summing to 375 and secrets in one SHAKE256 stream
// per key, FORS 17 x 2^10, SK.seed and SK.prf of 32 bytes. At most 130,687
// signing requests per key of the standard profile.
const slh_params slh_params_leansphincs160 = {
    .name = "leansphincs160",
    .n = 20,
    .d = 3,
    .height = {5, 5, 20},
    .live = {5, 5, 10},
    .wots = {40, 16, 1},
    .wotsc_sum = 375,
    .k = 17,
    .a = 10,
    .sk_len = 32,
    .msg_mode = SLH_MSG_LEANSPHINCS160,
};
#endif

const slh_params *const slh_params_all[] = {
#if SLH_HAVE_128S
    &slh_params_128s,
#endif
#if SLH_HAVE_SHRINCS
    &slh_params_shrincs,
#endif
#if SLH_HAVE_BONSAI
    &slh_params_bonsai,
#endif
#if SLH_HAVE_LEANSPHINCS160
    &slh_params_leansphincs160,
#endif
};
const size_t slh_params_count =
    sizeof(slh_params_all) / sizeof(slh_params_all[0]);

// The admissible sets (key-binding.md): every set this build has, each
// with its digest (slh_params_digest) as reviewed. A set changed in this
// file no longer matches its digest and is refused, until its digest here
// is changed too (the host test params_test prints the new one).
static const struct {
  const slh_params *p;
  uint8_t digest[32];
} ADMISSIBLE[] = {
#if SLH_HAVE_128S
    {&slh_params_128s, {DIGEST_128S}},
#endif
#if SLH_HAVE_SHRINCS
    {&slh_params_shrincs, {DIGEST_SHRINCS}},
#endif
#if SLH_HAVE_BONSAI
    {&slh_params_bonsai, {DIGEST_BONSAI}},
    {&slh_params_bonsai_custody, {DIGEST_BONSAI_CUSTODY}},
#endif
#if SLH_HAVE_LEANSPHINCS160
    {&slh_params_leansphincs160, {DIGEST_LEANSPHINCS160}},
#endif
};
#define ADMISSIBLE_COUNT (sizeof(ADMISSIBLE) / sizeof(ADMISSIBLE[0]))

void slh_params_digest(const slh_params *p, uint8_t digest[32]) {
  static const uint8_t TAG[10] = {'S', 'L', 'H', ' ', 's',
                                  'e', 't', ' ', 'v', '1'};
  uint8_t e[sizeof(TAG) + 2 + 2 * SLH_MAX_D + 12];
  size_t l = 0;
  memcpy(e, TAG, sizeof(TAG));
  l += sizeof(TAG);
  unsigned d = p->d <= SLH_MAX_D ? p->d : SLH_MAX_D;
  e[l++] = p->n;
  e[l++] = p->d;
  for (unsigned j = 0; j < d; j++) e[l++] = p->height[j];
  for (unsigned j = 0; j < d; j++) e[l++] = p->live[j];
  e[l++] = p->wots.len;
  e[l++] = p->wots.w;
  e[l++] = p->wots.bulk;
  // Two bytes no set uses now, always 0: the encoding is the one the Rust
  // signer hashes, so a set's digest and a key's commitment are the same
  // bytes in both.
  e[l++] = 0;
  e[l++] = 0;
  e[l++] = (uint8_t)(p->wotsc_sum >> 8);
  e[l++] = (uint8_t)p->wotsc_sum;
  e[l++] = p->wotsc_zero;
  e[l++] = p->k;
  e[l++] = p->a;
  e[l++] = p->sk_len;
  e[l++] = p->msg_mode;
  sha256_Raw(e, l, digest);
}

#ifdef SLH_TEST_HOOKS
// Host tests only (params_test): the table's sets.
const slh_params *slh_test_admissible_set(size_t i) {
  return i < ADMISSIBLE_COUNT ? ADMISSIBLE[i].p : NULL;
}
#endif

// 0 when entry (set, digest) is p with digest d, else nonzero.
static uint32_t entry_differs(const slh_params *p, const uint8_t d[32],
                              const slh_params *set, const uint8_t want[32]) {
  uintptr_t x = (uintptr_t)p ^ (uintptr_t)set;
  uint32_t r = (uint32_t)x | (uint32_t)(x >> 16 >> 16);
  for (size_t b = 0; b < 32; b++) r |= d[b] ^ want[b];
  return r;
}

uint32_t slh_params_inadmissible(const slh_params *p, uint8_t digest[32]) {
  slh_params_digest(p, digest);
  // Each entry: the pointer and the digest both; no early exit.
  uint32_t miss = 1;
  for (size_t i = 0; i < ADMISSIBLE_COUNT; i++) {
    miss &= (uint32_t)(entry_differs(p, digest, ADMISSIBLE[i].p,
                                     ADMISSIBLE[i].digest) != 0);
  }
  return miss;
}

// The admissible backends (key-binding.md): every table this build may
// link, by address. Weak, so that a table the build leaves out is a null
// entry rather than a link error. A copy of a table, or bytes made to look
// like one, is not admissible: no call goes through it. Some are declared
// in slh_hash.h already (in some builds only): redeclared here as weak, the
// warning for the repeat off.
#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wredundant-decls"
extern const slh_hash_vt slh_hash_sha2 __attribute__((weak));
extern const slh_hash_vt slh_hash_sha2_opt __attribute__((weak));
extern const slh_hash_vt slh_hash_sha2_small __attribute__((weak));
extern const slh_hash_vt slh_hash_shake __attribute__((weak));
extern const slh_hash_vt slh_hash_keccak_c __attribute__((weak));
extern const slh_hash_vt slh_hash_blake2 __attribute__((weak));
extern const slh_hash_vt slh_hash_sha2_hw_reseed __attribute__((weak));
#pragma GCC diagnostic pop
static const slh_hash_vt *const BACKENDS[] = {
    &slh_hash_sha2,           &slh_hash_sha2_opt, &slh_hash_sha2_small,
    &slh_hash_shake,          &slh_hash_keccak_c, &slh_hash_blake2,
    &slh_hash_sha2_hw_reseed,
};

#ifdef SLH_TEST_HOOKS
// Host tests only: wrappers built at run time around a backend (the fault
// backend), admitted by address.
#define TEST_BACKENDS 8
static const slh_hash_vt *g_test_backends[TEST_BACKENDS];
static size_t g_test_backend_count;
void slh_test_admit_backend(const slh_hash_vt *vt) {
  if (g_test_backend_count < TEST_BACKENDS) {
    g_test_backends[g_test_backend_count++] = vt;
  }
}
#endif

uint32_t slh_backend_inadmissible(const slh_hash_vt *vt) {
  uint32_t miss = 1;
  for (size_t i = 0; i < sizeof(BACKENDS) / sizeof(BACKENDS[0]); i++) {
    uintptr_t x = (uintptr_t)vt ^ (uintptr_t)BACKENDS[i];
    miss &= (uint32_t)((x | (uintptr_t)(BACKENDS[i] == NULL)) != 0);
  }
#ifdef SLH_TEST_HOOKS
  for (size_t i = 0; i < g_test_backend_count; i++) {
    miss &= (uint32_t)(vt != g_test_backends[i]);
  }
#endif
  // An admissible table names its family.
  return miss | (uint32_t)(miss == 0 && vt->suite == 0);
}

void slh_key_commit(const uint8_t set_digest[32], uint32_t suite,
                    const uint8_t *sk_prf, size_t sk_prf_len, uint8_t out[32]) {
  static const uint8_t TAG[10] = {'S', 'L', 'H', ' ', 'k',
                                  'e', 'y', ' ', 'v', '2'};
  uint8_t e[sizeof(TAG) + 32 + 4];
  memcpy(e, TAG, sizeof(TAG));
  memcpy(e + sizeof(TAG), set_digest, 32);
  slh_store32(e + sizeof(TAG) + 32, suite);
  SHA256_CTX c;
  sha256_Init(&c);
  sha256_Update(&c, e, sizeof(e));
  sha256_Update(&c, sk_prf, sk_prf_len);
  sha256_Final(&c, out);
  memzero(&c, sizeof(c));
}

bool slh_key_bind(const slh_params *p, const slh_hash_vt *vt,
                  const uint8_t *sk_prf, slh_key *key) {
  uint8_t dg[32];
  if (slh_params_inadmissible(p, dg) != 0 ||
      slh_backend_inadmissible(vt) != 0) {
    memset(key->set_digest, 0, sizeof(key->set_digest));
    return false;
  }
  slh_key_commit(dg, vt->suite, sk_prf, sk_len(p), key->set_digest);
  return true;
}

// ---------------------------------------------------------------------------
// Sizes and validation
// ---------------------------------------------------------------------------

// Both sizes are 0 for a set whose layer count is out of range (0, or more
// than the build's SLH_MAX_D): they index the per-layer arrays by it, and a
// caller may size a buffer before validating the set (slh_params_valid).
size_t slh_sig_bytes(const slh_params *p) {
  if (p->d == 0 || p->d > SLH_MAX_D) return 0;
  size_t len = p->n + fts_sig_bytes(p);
  for (unsigned j = 0; j < p->d; j++) {
    len += wots_sig_bytes(p) + (size_t)p->height[j] * p->n;
  }
  return len;
}

size_t slh_top_cache_bytes(const slh_params *p) {
  if (p->d == 0 || p->d > SLH_MAX_D) return 0;
  return ((size_t)1 << p->live[p->d - 1]) * p->n;
}

bool slh_backend_fits(const slh_params *p, const slh_hash_vt *vt) {
  if (sk_len(p) != p->n && !vt->long_sk) return false;
  if (vt->max_n != 0 && p->n > vt->max_n) return false;
#if SLH_HASH_BLAKE2
  if (zip274(p) != (vt == &slh_hash_blake2)) return false;
#else
  if (zip274(p)) return false;
#endif
  // leanSPHINCS-160 on its Keccak backend, which computes no other set.
  bool leansphincs160 =
      SLH_HAVE_LEANSPHINCS160 && p->msg_mode == SLH_MSG_LEANSPHINCS160;
#if SLH_HASH_KECCAK && SLH_HAVE_LEANSPHINCS160
  if (leansphincs160 != (vt == &slh_hash_keccak_c)) return false;
#else
  if (leansphincs160) return false;
#endif
  return true;
}

// A hash context with the key's seeds; false where the backend does not
// compute the set (slh_backend_fits).
static bool key_ctx(slh_hash_ctx *hc, const slh_params *p,
                    const slh_hash_vt *vt, const slh_key *key) {
  if (!slh_backend_fits(p, vt)) return false;
  slh_hash_init(hc, vt, p->n, key->pk_seed, key->sk_seed);
  slh_hash_set_sk(hc, key->sk_seed, (uint8_t)sk_len(p));
#if SLH_HAVE_BONSAI
  if (p->msg_mode == SLH_MSG_ZIP274) memcpy(hc->sk_prf, key->sk_prf, p->n);
#endif
  return true;
}

bool slh_params_valid(const slh_params *p) {
  // A set needing code this build leaves out (slh_config.h).
  if ((!SLH_HAVE_WOTSC && p->wotsc_sum != 0) ||
      (!SLH_HAVE_BULK && p->wots.bulk)) {
    return false;
  }
  if (p->n < 16 || p->n > SLH_MAX_N || p->d < 1 || p->d > SLH_MAX_D) {
    return false;
  }
  for (unsigned j = 0; j < p->d; j++) {
    if (p->height[j] < 1 || p->height[j] > SLH_MAX_TREE_H || p->live[j] < 1 ||
        p->live[j] > p->height[j] ||
        (!SLH_HAVE_PRUNING && p->live[j] < p->height[j])) {
      return false;
    }
  }
  if (total_height(p) - p->height[0] > 64) return false;
  unsigned w = p->wots.w, len = p->wots.len;
  if (w != 8 && w != 16) return false;
  unsigned lw = log2_w(p);
  if (len < 1 || len > WOTS_MAX_LEN) return false;
  if (p->wotsc_sum == 0) {
    // FIPS 205: len1 digits of the message, len2 of the checksum.
    if (p->wotsc_zero != 0 || (8 * p->n) % lw != 0) return false;
    unsigned len1 = 8 * p->n / lw, len2 = 0;
    for (uint32_t v = len1 * (w - 1); v > 0; v >>= lw) len2++;
    if (len != len1 + len2 || len2 * lw > 32) return false;
  } else {
    if (p->wotsc_zero + len * lw > 8u * p->n) return false;
    if (p->wotsc_sum > len * (w - 1)) return false;
  }
  if (p->k < 1 || p->k > SLH_MAX_K || p->a < 1 || p->a > SLH_MAX_TREE_H) {
    return false;
  }
  if (p->sk_len != 0 && (p->sk_len < p->n || p->sk_len > SLH_MAX_SK)) {
    return false;
  }
  if (p->msg_mode > SLH_MSG_LEANSPHINCS160 || p->msg_mode == 1 ||  // 1: retired
      (p->msg_mode == SLH_MSG_ZIP274 &&
       (!SLH_HAVE_BONSAI || p->n != 20 || digest_bytes(p) > 64 ||
        total_height(p) > 32))) {
    return false;
  }
  return digest_bytes(p) <= MAX_DIGEST;
}
