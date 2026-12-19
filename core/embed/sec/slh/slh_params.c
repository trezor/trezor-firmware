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

#if SLH_HAVE_128S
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

// SHRINCS BIP 5a6878a stateless fallback: h 45, d 5, k 10, a 13.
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

#if SLH_HAVE_LEAN
// leanSPHINCS (scripts/scheme.py): layers 5/5/18, standard users keep the
// first 2^10 top leaves; WOTS+C v 36, w 16, T 340; FORS k 16, a 10.
const slh_params slh_params_lean = {
    .name = "lean",
    .n = 18,
    .d = 3,
    .height = {5, 5, 18},
    .live = {5, 5, 10},
    .wots = {36, 16, 1},  // secrets in bulk, as leanSPHINCS
    .wotsc_sum = 340,
    .k = 16,
    .a = 10,
};
#endif

#if SLH_HAVE_EIP8504
// EIP-8504 leanSPHINCS (ethereum/EthLib c4474ed, Constants.lean): layers
// of 8, 8 and 10 from the bottom, WOTS+C with 64 2-bit digits summing to
// 128, FORS 24 x 10, SK.seed and SK.prf of 32 bytes, its own framing of R
// and the digest. 7,740-byte signatures.
const slh_params slh_params_eip8504 = {
    .name = "eip8504",
    .n = 16,
    .d = 3,
    .height = {8, 8, 10},
    .live = {8, 8, 10},
    .wots = {64, 4, 0},
    .wotsc_sum = 128,
    .k = 24,
    .a = 10,
    .sk_len = 32,
    .msg_mode = SLH_MSG_EIP8504,
};

void slh_eip8504_seed(const uint8_t seed[32], uint8_t out[80]) {
  static const char tag[] = "leanSPHINCS";
  uint8_t buf[sizeof(tag) - 1 + 33], h[32];
  memcpy(buf, tag, sizeof(tag) - 1);
  memcpy(buf + sizeof(tag) - 1, seed, 32);
  memcpy(out, seed, 32);
  buf[sizeof(buf) - 1] = 0x01;
  keccak_256(buf, sizeof(buf), out + 32);
  buf[sizeof(buf) - 1] = 0x00;
  keccak_256(buf, sizeof(buf), h);
  memcpy(out + 64, h, 16);
  memzero(buf, sizeof(buf));
  memzero(h, sizeof(h));
}
#endif  // SLH_HAVE_EIP8504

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
#if SLH_HAVE_LEAN
    &slh_params_lean,
#endif
};
const size_t slh_params_count =
    sizeof(slh_params_all) / sizeof(slh_params_all[0]);

// ---------------------------------------------------------------------------
// Sizes and validation
// ---------------------------------------------------------------------------

size_t slh_sig_bytes(const slh_params *p) {
  size_t len = p->n + fts_sig_bytes(p);
  for (unsigned j = 0; j < p->d; j++) {
    len += wots_sig_bytes(p) + (size_t)p->height[j] * p->n;
  }
  return len;
}

size_t slh_top_cache_bytes(const slh_params *p) {
  return ((size_t)1 << p->live[p->d - 1]) * p->n;
}

// A hash context with the key's seeds; false where the backend cannot take
// an SK.seed longer than n.
static bool key_ctx(slh_hash_ctx *hc, const slh_params *p,
                    const slh_hash_vt *vt, const slh_key *key) {
  if (sk_len(p) != p->n && !vt->long_sk) return false;
  if (vt->max_n != 0 && p->n > vt->max_n) return false;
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
  if (len < 1 || len > 64) return false;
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
  if (p->sk_len != 0 && (p->sk_len < p->n || p->sk_len > SLH_MAX_N)) {
    return false;
  }
  if (p->msg_mode > SLH_MSG_ZIP274 ||
      (p->msg_mode == SLH_MSG_ZIP274 &&
       (!SLH_HAVE_BONSAI || p->n != 20 || digest_bytes(p) > 64 ||
        total_height(p) > 32))) {
    return false;
  }
  return digest_bytes(p) <= MAX_DIGEST;
}
