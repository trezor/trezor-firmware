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

#if SLH_HAVE_128F
// FIPS 205 SLH-DSA-*-128f: 22 layers of height 3, FORS 33 x 2^6; up to
// 2^64 signatures per key.
const slh_params slh_params_128f = {
    .name = "128f",
    .n = 16,
    .d = 22,
    .height = {3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3,
               3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3},
    .live = {3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3},
    .wots = {35, 16, 0},
    .k = 33,
    .a = 6,
};
#endif

#if SLH_HAVE_128_24
// NIST SP 800-230 (initial public draft) SLH-DSA-*-128-24: one tree of
// height 22, FORS 6 x 2^24, w 4; at most 2^24 signatures per key.
const slh_params slh_params_128_24 = {
    .name = "128-24",
    .n = 16,
    .d = 1,
    .height = {22},
    .live = {22},
    .wots = {68, 4, 0},
    .k = 6,
    .a = 24,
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

#if SLH_HAVE_SHA2HW_SETS
// The trees of Bonsai and of leanSPHINCS-160 on SHA-256 (benchmark builds,
// slh_config.h): the same layers, kept heights, WOTS+C and FORS, in FIPS
// 205's SHA-2 instantiation (SLH_MSG_DEFAULT; SK.seed and SK.prf of n bytes;
// a pruned level's sibling from the backend's PRF). For the HASH
// peripheral's backend, which computes no BLAKE2 or Keccak.
const slh_params slh_params_bonsai_sha2hw = {
    .name = "bonsai-sha2hw",
    .n = 20,
    .d = 3,
    .height = {8, 8, 16},
    .live = {7, 7, 9},
    .wots = {53, 8, 0},
    .wotsc_sum = 232,
    .wotsc_zero = 1,
    .k = 18,
    .a = 10,
    .msg_mode = SLH_MSG_DEFAULT,
};
const slh_params slh_params_leansphincs160_sha2hw = {
    .name = "leansphincs160-sha2hw",
    .n = 20,
    .d = 3,
    .height = {5, 5, 20},
    .live = {5, 5, 10},
    .wots = {40, 16, 1},
    .wotsc_sum = 375,
    .k = 17,
    .a = 10,
    .msg_mode = SLH_MSG_DEFAULT,
};
#endif

#if SLH_HAVE_LEANSPHINCS128
// leanSPHINCS-128 (EIP-8504; ethereum/EthLib c4474ed, Constants.lean): layers
// of 8, 8 and 10 from the bottom, WOTS+C with 64 2-bit digits summing to
// 128, FORS 24 x 10, SK.seed and SK.prf of 32 bytes, its own framing of R
// and the digest. 7,740-byte signatures, at most 2^30 per key.
const slh_params slh_params_leansphincs128 = {
    .name = "leansphincs128",
    .n = 16,
    .d = 3,
    .height = {8, 8, 10},
    .live = {8, 8, 10},
    .wots = {64, 4, 0},
    .wotsc_sum = 128,
    .k = 24,
    .a = 10,
    .sk_len = 32,
    .msg_mode = SLH_MSG_LEANSPHINCS128,
};
#endif

const slh_params *const slh_params_all[] = {
#if SLH_HAVE_128S
    &slh_params_128s,
#endif
#if SLH_HAVE_128F
    &slh_params_128f,
#endif
#if SLH_HAVE_128_24
    &slh_params_128_24,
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
#if SLH_HAVE_SHA2HW_SETS
    &slh_params_bonsai_sha2hw,  &slh_params_leansphincs160_sha2hw,
#endif
};
const size_t slh_params_count =
    sizeof(slh_params_all) / sizeof(slh_params_all[0]);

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
#if SLH_HAVE_SHA2HW_SETS
  // The SHA-256 versions of Bonsai and leanSPHINCS-160: SHA-2 backends only.
  if ((p == &slh_params_bonsai_sha2hw ||
       p == &slh_params_leansphincs160_sha2hw) &&
      vt->msg_family != SLH_MSG_FAMILY_SHA2) {
    return false;
  }
#endif
#if SLH_HASH_BLAKE2
  if (zip274(p) != (vt == &slh_hash_blake2)) return false;
#else
  if (zip274(p)) return false;
#endif
  // The leanSPHINCS sets on the Keccak backend of their address layout.
  bool leansphincs128 =
      SLH_HAVE_LEANSPHINCS128 && p->msg_mode == SLH_MSG_LEANSPHINCS128;
  bool leansphincs160 =
      SLH_HAVE_LEANSPHINCS160 && p->msg_mode == SLH_MSG_LEANSPHINCS160;
#if SLH_HASH_KECCAK && SLH_HAVE_LEANSPHINCS128
  if (leansphincs128 != (vt == &slh_hash_keccak)) return false;
#else
  if (leansphincs128) return false;
#endif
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
  if (w != 4 && w != 8 && w != 16) return false;
  unsigned lw = log2_w(p);
  if (len < 1 || len > WOTS_MAX_LEN) return false;
  // The buffers sized by the profile hold a WOTS key of len chains of n.
  if ((size_t)len * p->n > (size_t)SLH_MAX_WOTS_LEN * SLH_MAX_N) return false;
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
  if (p->msg_mode > SLH_MSG_LEANSPHINCS160 ||
      (p->msg_mode == SLH_MSG_ZIP274 &&
       (!SLH_HAVE_BONSAI || p->n != 20 || digest_bytes(p) > 64 ||
        total_height(p) > 32))) {
    return false;
  }
  return digest_bytes(p) <= MAX_DIGEST;
}
