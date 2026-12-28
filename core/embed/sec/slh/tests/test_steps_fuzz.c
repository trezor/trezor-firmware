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

// Adversarial sequences against the secure entry (slh_bench_local), as an
// untrusted caller would drive it: random interleavings of stepped signing
// and stepped key generation (begin, step, finish, abort by beginning
// again), one-call operations in between, other parameter sets, two work
// buffers swapped between calls, and the cache, signature and key bytes
// changed between calls. After every call:
//  - a released signature (SIGN_FINISH = 1) is the plain signature, unless
//    the caller changed the key it signs with;
//  - every unit of the signature area is the plain one, zero, what the
//    caller left there, or (SLH_MASK_OUTPUT) the plain one masked with the
//    key of a session that ran: never anything else (a partial, faulty or
//    secret value);
//  - a finished key generation stores the plain key, whatever the caller
//    did to the cache meanwhile.
// Usage: test_steps_fuzz [iterations] [seed]

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <sec/slh_secure_bench.h>
#include <sec/slh_sign.h>

#include "sha2.h"

static uint64_t rng = 88172645463325252ull;
static uint32_t rnd(uint32_t n) {
  rng ^= rng << 13;
  rng ^= rng >> 7;
  rng ^= rng << 17;
  return (uint32_t)(rng % n);
}

// The cases: SHRINCS (5 layers, cheap) on two SHA-2 backends.
typedef struct {
  uint32_t v, p;
  size_t need, sig_off, n;
  uint8_t *good;  // key, cache and signature after KEYGEN, SIGN_FULL
} cas;
static cas cases[2];

static const slh_params *find(const char *name) {
  for (size_t i = 0; i < slh_params_count; i++) {
    if (strcmp(slh_params_all[i]->name, name) == 0) return slh_params_all[i];
  }
  return NULL;
}

#if SLH_MASK_OUTPUT
// The masked release: units in the caller's buffer are XORed with the
// keystream of the session's key (block b: SHA-256(key || be32(b)), by
// offset in the signature). The keys the sessions used, read while each ran.
const uint8_t *slh_bench_test_mask_key(void);
static uint8_t mask_keys[64][32];
static unsigned mask_count;

static void note_mask_key(void) {
  const uint8_t *key = slh_bench_test_mask_key();
  if (key == NULL) return;
  unsigned have = mask_count < 64 ? mask_count : 64;
  for (unsigned i = 0; i < have; i++) {
    if (memcmp(mask_keys[i], key, 32) == 0) return;
  }
  memcpy(mask_keys[mask_count % 64], key, 32);
  mask_count++;
}

// Whether got is good masked with one of the keys, at offset off.
static bool masked_plain(const uint8_t *got, const uint8_t *good, size_t off,
                         size_t len) {
  unsigned have = mask_count < 64 ? mask_count : 64;
  for (unsigned j = 0; j < have; j++) {
    bool same = true;
    uint8_t ks[32];
    size_t blk = SIZE_MAX;
    for (size_t i = 0; i < len && same; i++) {
      size_t o = off + i;
      if (o / 32 != blk) {
        blk = o / 32;
        uint8_t in[36];
        memcpy(in, mask_keys[j], 32);
        in[32] = (uint8_t)(blk >> 24), in[33] = (uint8_t)(blk >> 16);
        in[34] = (uint8_t)(blk >> 8), in[35] = (uint8_t)blk;
        sha256_Raw(in, sizeof(in), ks);
      }
      same = (uint8_t)(got[i] ^ ks[o % 32]) == good[i];
    }
    if (same) return true;
  }
  return false;
}
#endif

static bool unit_ok(const uint8_t *got, const uint8_t *good,
                    const uint8_t *before, size_t off, size_t len) {
  bool zero = true;
  for (size_t i = 0; i < len; i++) zero &= got[i] == 0;
  if (zero || memcmp(got, good, len) == 0 || memcmp(got, before, len) == 0) {
    return true;
  }
#if SLH_MASK_OUTPUT
  return masked_plain(got, good, off, len);
#else
  (void)off;
  return false;
#endif
}

int main(int argc, char **argv) {
  unsigned iters = argc > 1 ? (unsigned)atoi(argv[1]) : 400;
  if (argc > 2) rng ^= strtoull(argv[2], NULL, 0) * 0x9E3779B97F4A7C15ull;
  const slh_params *sp = find("shrincs");
  uint32_t vs[2] = {SLH_SECURE_SHA2_OPT, SLH_SECURE_SHA2_HW_RESEED};
  for (int c = 0; c < 2; c++) {
    cas *k = &cases[c];
    k->v = vs[c];
    k->p = SLH_SECURE_SHRINCS;
    k->need = slh_bench_local(SLH_SECURE_OP_WORK_BYTES, k->v, k->p, NULL, 0);
    k->n = sp->n;
    k->sig_off = k->need - slh_sig_bytes(sp);
    k->good = calloc(1, k->need);
    if (k->need == 0 ||
        slh_bench_local(SLH_SECURE_OP_KEYGEN, k->v, k->p, k->good, k->need) !=
            1 ||
        slh_bench_local(SLH_SECURE_OP_SIGN_FULL, k->v, k->p, k->good,
                        k->need) != 1) {
      printf("setup failed\n");
      return 2;
    }
  }
  size_t need = cases[0].need;  // the same set: the same layout
  uint8_t *w[2] = {malloc(need), malloc(need)}, *before = malloc(need);
  for (int b = 0; b < 2; b++) memcpy(w[b], cases[0].good, need);
  int failed = 0;
  unsigned released = 0, refused = 0, keys = 0;
  // Which session the caller believes is open, and whether it tampered
  // with the key it signs with (then a released signature may differ).
  bool key_changed[2] = {false, false};
  // Whether the open signing session took a changed key at begin: then
  // its units are not the plain ones (a different key signs).
  bool sess_key_changed = false;
  // Mostly coherent sequences (the same case and buffer, a session run to
  // its end) with disruptions: other cases, buffers, ops and tampering.
  int cb = 0, cc = 0;
  uint32_t mode = 0;  // 0: no session; 1: signing; 2: keygen
  for (unsigned it = 0; it < iters && !failed; it++) {
    if (rnd(10) == 0) cb = (int)rnd(2);
    if (rnd(12) == 0) cc = (int)rnd(2);
    int b = cb;
    cas *k = &cases[cc];
    uint8_t *work = w[b];
    memcpy(before, work, need);
    uint32_t op, pick = rnd(100);
    uint32_t sel;
    if (mode == 1 && pick < 80) {
      sel = pick < 74 ? 1 : 5;  // step, sometimes finish
    } else if (mode == 2 && pick < 80) {
      sel = pick < 74 ? 7 : 8;
    } else if (pick < 88) {
      sel = rnd(2) ? 0 : 6;  // begin signing or keygen
    } else {
      sel = rnd(12);
    }
    if (sel == 0) mode = 1;
    if (sel == 6) mode = 2;
    if (sel == 5 || sel == 8) mode = 0;
    switch (sel) {
      case 0:
        op = SLH_SECURE_OP_SIGN_BEGIN |
             (rnd(2) ? SLH_SECURE_FLAG_REDUNDANT : 0) |
             (rnd(2) ? SLH_SECURE_FLAG_FORS_ONCE : 0) |
             (rnd(3) == 0 ? SLH_SECURE_FLAG_NO_CACHE : 0);
        break;
      case 1:
      case 2:
      case 3:
      case 4:
        op = SLH_SECURE_OP_SIGN_STEP;
        break;
      case 5:
        op = SLH_SECURE_OP_SIGN_FINISH;
        break;
      case 6:
        op = SLH_SECURE_OP_KEYGEN_BEGIN;
        break;
      case 7:
        op = SLH_SECURE_OP_KEYGEN_STEP;
        break;
      case 8:
        op = SLH_SECURE_OP_KEYGEN_FINISH;
        break;
      case 9: {
        // The caller changes its buffer: a cache byte, a signature byte,
        // or (rarely) the key; or restores the plain contents.
        uint32_t what = rnd(10);
        if (what < 4) {
          work[4 * k->n + rnd((uint32_t)(k->sig_off - 4 * k->n))] ^= 1;
        } else if (what < 8) {
          work[k->sig_off + rnd((uint32_t)(need - k->sig_off))] ^= 0x80;
        } else if (what < 9) {
          work[rnd(4 * (uint32_t)k->n)] ^= 1;
          key_changed[b] = true;
        } else {
          memcpy(work, cases[0].good, need);
          key_changed[b] = false;
        }
        continue;
      }
      case 10:
        op = rnd(2) ? SLH_SECURE_OP_VERIFY : SLH_SECURE_OP_CHECK;
        break;
      default:
        op = SLH_SECURE_OP_WORK_BYTES;
        break;
    }
    uint32_t r = slh_bench_local(op, k->v, k->p, work, need);
#if SLH_MASK_OUTPUT
    note_mask_key();
#endif
    uint32_t base = op & 0xFF;
    if (base == SLH_SECURE_OP_SIGN_BEGIN) sess_key_changed = key_changed[b];
    uint8_t *sig = work + k->sig_off, *gsig = cases[0].good + k->sig_off;
    // Units of the signature area: plain, zero, or the caller's.
    size_t off = 0;
    size_t units[1 + 16 + 8];
    unsigned nu = 0;
    units[nu++] = k->n;
    for (unsigned i = 0; i < sp->k; i++)
      units[nu++] = (size_t)(sp->a + 1) * k->n;
    for (unsigned j = 0; j < sp->d; j++) {
      units[nu++] = (size_t)sp->wots.len * k->n + (size_t)sp->height[j] * k->n;
    }
    for (unsigned u = 0; u < nu && !sess_key_changed; off += units[u], u++) {
      if (!unit_ok(sig + off, gsig + off, before + k->sig_off + off, off,
                   units[u])) {
        printf(
            "iteration %u op %u: unit %u of the signature area is neither "
            "plain, zero nor the caller's\n",
            it, base, u);
        failed = 1;
      }
    }
    if (base == SLH_SECURE_OP_SIGN_FINISH && r == 1) {
      released++;
      if (!sess_key_changed && memcmp(sig, gsig, need - k->sig_off) != 0) {
        printf(
            "iteration %u: a released signature differs from the plain "
            "one\n",
            it);
        failed = 1;
      }
    }
    if (base == SLH_SECURE_OP_SIGN_FINISH && r == 0) refused++;
    if (base == SLH_SECURE_OP_KEYGEN_FINISH && r == 1) {
      keys++;
      if (memcmp(work, cases[0].good, 4 * k->n) != 0) {
        printf(
            "iteration %u: key generation stored a key other than the "
            "plain one\n",
            it);
        failed = 1;
      }
      key_changed[b] = false;
    }
  }
  printf("%u calls: %u signatures released, %u refused, %u keys: %s\n", iters,
         released, refused, keys, failed ? "FAIL" : "all ok");
  for (int c = 0; c < 2; c++) free(cases[c].good);
  free(w[0]);
  free(w[1]);
  free(before);
  return failed;
}
