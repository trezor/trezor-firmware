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

// Host test of slh_secure_bench, the benchmark app's entry point into the
// secure world: every variant (the HASH peripheral ones on the mock) and
// parameter set through the operation sequence the app runs, the cached
// and full signatures equal, and the known answers. `gen` prints the known
// answers for slh_secure_bench_vectors.h instead (in a build with every
// set: `make vectors`).

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <sec/slh_secure_bench.h>
#include <sec/slh_sign.h>

#include "sha2.h"

// fake_systimer.c: the idle timeout's timer.
uint32_t fake_systimer_pending(void);
void fake_systimer_fire(void);

static const char *const vnames[SLH_SECURE_VARIANT_COUNT] = {
    "sha2",
    "sha2-opt",
    "shake",
    "sha2-hw-reseed",
    "blake2",
    "sha2-small",
    "keccak",
    "keccak-c",
    "rust-sha2",
    "rust-blake2",
    "rust-keccak-c",
    "rust-sha2-hw",
    "rust-keccak",
    "rust-shake",
#if SLH_HASH_BLAKE2S
    [SLH_SECURE_BLAKE2S] = "blake2s",
    [SLH_SECURE_RUST_BLAKE2S] = "rust-blake2s",
#endif
};

// The C backend of Starknet L1's BLAKE2s, or an id no build has.
#if SLH_HASH_BLAKE2S
#define B_BLAKE2S SLH_SECURE_BLAKE2S
#else
#define B_BLAKE2S 0xffffu
#endif

// A Rust variant (SLH_RUST) as the C variant of its hash, for what a
// variant offers.
static uint32_t base(uint32_t v) {
#if SLH_RUST_SHAKE
  if (v == SLH_SECURE_RUST_SHAKE) return SLH_SECURE_SHAKE;
#endif
#if SLH_HASH_BLAKE2S
  if (v >= SLH_SECURE_BLAKE2S) return SLH_SECURE_BLAKE2S;
#endif
  if (v >= SLH_SECURE_VARIANT_COUNT || vnames[v] == NULL) return v;
  switch (v) {
    case SLH_SECURE_RUST_SHA2:
      return SLH_SECURE_SHA2_OPT;
    case SLH_SECURE_RUST_BLAKE2:
      return SLH_SECURE_BLAKE2;
    case SLH_SECURE_RUST_KECCAK_C:
      return SLH_SECURE_KECCAK_C;
    case SLH_SECURE_RUST_SHA2_HW:
      return SLH_SECURE_SHA2_HW_RESEED;
    case SLH_SECURE_RUST_KECCAK:
      return SLH_SECURE_KECCAK;
    default:
      return v;
  }
}

#if SLH_RUST
// Whether a variant is the Rust signer's.
static bool is_rust(uint32_t v) {
#if SLH_HASH_BLAKE2S
  if (v == SLH_SECURE_RUST_BLAKE2S) return true;
#endif
  return v >= SLH_SECURE_RUST_SHA2 && v <= SLH_SECURE_RUST_SHAKE;
}

// The Rust signer's RNG (shuffles, nonces): any sequence will do here.
void rng_fill_buffer(void *buf, size_t len) {
  static uint32_t x = 0x2545F491u;
  for (size_t i = 0; i < len; i++) {
    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    ((uint8_t *)buf)[i] = (uint8_t)x;
  }
}
#endif
// By slh_secure_params; a profile may leave sets out (slh_config.h).
static const char *const pnames[] = {
    "128s",           "shrincs", "bonsai",        "leansphincs128",
    "leansphincs160", "128f",    "bonsai-sha2hw", "leansphincs160-sha2hw"};
static const slh_params *plist[SLH_SECURE_PARAMS_COUNT];
// SLH_SECURE_128F, the id of SLH-DSA-128f in the builds that have it; the
// SHA-256 versions of Bonsai and leanSPHINCS-160 (SLH_HAVE_SHA2HW_SETS).
#define P_128F 5
#define P_SHA2HW 6
#define P_SHA2HW_LAST 7

// The SHA-256 versions of Bonsai and leanSPHINCS-160: their columns of the
// known answers only in the builds with them, by designator (the 128f
// column before them may be absent).
static void sha2hw_open(uint32_t p) {
  if (p == P_SHA2HW) {
    printf("#if SLH_HAVE_SHA2HW_SETS\n        [SLH_SECURE_BONSAI_SHA2HW] =\n");
  }
}
static void sha2hw_close(uint32_t p) {
  if (p == P_SHA2HW_LAST) printf("#endif\n");
}

static void find_params(void) {
  for (size_t i = 0; i < SLH_SECURE_PARAMS_COUNT; i++) {
    plist[i] = NULL;
    for (size_t j = 0; j < slh_params_count; j++) {
      if (strcmp(slh_params_all[j]->name, pnames[i]) == 0) {
        plist[i] = slh_params_all[j];
      }
    }
  }
  // leanSPHINCS-128's set is not in slh_params_all.
#if SLH_HAVE_LEANSPHINCS128
  plist[SLH_SECURE_LEANSPHINCS128] = &slh_params_leansphincs128;
#else
  plist[SLH_SECURE_LEANSPHINCS128] = NULL;
#endif
}

static void hexline(const uint8_t *b, size_t len) {
  printf("{");
  for (size_t i = 0; i < len; i++)
    printf("0x%02x%s", b[i], i + 1 < len ? ", " : "");
  printf("}");
}

int main(int argc, char **argv) {
  bool gen = argc > 1 && strcmp(argv[1], "gen") == 0;
  find_params();
  int failed = 0;
  if (gen) {
    printf(
        "static const known_answer known_answers[5 + SLH_HASH_BLAKE2S]"
        "[SLH_SECURE_PARAMS_COUNT] = {\n");
  }
  for (uint32_t v = 0; v < SLH_SECURE_VARIANT_COUNT; v++) {
    // One backend per family: the SHA-2 ones all agree (the plain sha2 is
    // not in the benchmark list).
    if (gen && v != SLH_SECURE_SHA2_OPT && v != SLH_SECURE_SHAKE &&
        v != SLH_SECURE_BLAKE2 && v != SLH_SECURE_KECCAK &&
        v != SLH_SECURE_KECCAK_C && v != B_BLAKE2S) {
      continue;
    }
    if (vnames[v] == NULL) continue;  // an id this build has no variant at
    // Starknet L1's BLAKE2s: the row of the builds that have the backend.
    if (gen && v == B_BLAKE2S) printf("#if SLH_HASH_BLAKE2S\n");
    if (gen) printf("    {\n");
    for (uint32_t p = 0; p < SLH_SECURE_PARAMS_COUNT; p++) {
      uint32_t need = slh_bench_local(SLH_SECURE_OP_WORK_BYTES, v, p, NULL, 0);
      if (need == 0) {
        // Not in this profile: the set or the backend.
        // Bonsai with BLAKE2 and the leanSPHINCS sets with their Keccak
        // backends, only together (slh_backend_fits).
        uint32_t b = base(v);
        bool unfit =
            (p == SLH_SECURE_BONSAI) != (b == SLH_SECURE_BLAKE2) ||
            (p == SLH_SECURE_LEANSPHINCS128) != (b == SLH_SECURE_KECCAK) ||
            (p == SLH_SECURE_LEANSPHINCS160) != (b == SLH_SECURE_KECCAK_C) ||
            (b == B_BLAKE2S && p != SLH_SECURE_128S && p != P_128F) ||
            (p >= P_SHA2HW && b != SLH_SECURE_SHA2 &&
             b != SLH_SECURE_SHA2_OPT && b != SLH_SECURE_SHA2_SMALL &&
             b != SLH_SECURE_SHA2_HW_RESEED);
        bool absent = plist[p] == NULL || unfit ||
                      slh_bench_local(SLH_SECURE_OP_KAT, v, p, NULL, 0) == 0;
        if (gen) {
          // SLH-DSA-128f's column: only in the builds that have the set.
          if (p == P_128F) printf("#if SLH_HAVE_128F\n");
          sha2hw_open(p);
          printf("        {{0}, {0}},  // %s %s: not built\n", vnames[v],
                 pnames[p]);
          if (p == P_128F) printf("#endif\n");
          sha2hw_close(p);
          continue;
        }
        if (!gen) {
          printf("%-12s %-7s not in this build: %s\n", vnames[v], pnames[p],
                 absent ? "ok" : "FAIL");
        }
        failed += !absent;
        continue;
      }
      uint8_t *w = calloc(1, need);
      bool ok = need != 0;
      ok &= slh_bench_local(SLH_SECURE_OP_KAT, v, p, NULL, 0) == 1;
      ok &= slh_bench_local(SLH_SECURE_OP_SIGN, v, p, w, need - 1) == 0;
      ok &= slh_bench_local(SLH_SECURE_OP_KEYGEN, v, p, w, need) == 1;
      ok &= slh_bench_local(SLH_SECURE_OP_SIGN_FULL, v, p, w, need) == 1;
      size_t sig_off = need - slh_sig_bytes(plist[p]);
      uint8_t *full = malloc(need - sig_off);
      memcpy(full, w + sig_off, need - sig_off);
      ok &= slh_bench_local(SLH_SECURE_OP_SIGN, v, p, w, need) == 1;
      ok &= memcmp(full, w + sig_off, need - sig_off) == 0;
      ok &= slh_bench_local(SLH_SECURE_OP_VERIFY, v, p, w, need) ==
            (SLH_HAVE_VERIFY ? 1u : 0u);
      // Key generation in steps gives the same key and cache, progress
      // ending at the total.
      {
        uint8_t *kg = malloc(need);
        memcpy(kg, w, need);
        uint32_t total =
            slh_bench_local(SLH_SECURE_OP_KEYGEN_BEGIN, v, p, kg, need);
        uint32_t done = 0, steps = 0;
        while (total != 0 && done < total && steps < 100) {
          uint32_t d =
              slh_bench_local(SLH_SECURE_OP_KEYGEN_STEP, v, p, kg, need);
          ok &= d > done;
          done = d;
          steps++;
          if (d == 0) break;
        }
        ok &= total != 0 && done == total;
        ok &= slh_bench_local(SLH_SECURE_OP_KEYGEN_FINISH, v, p, kg, need) == 1;
        ok &= memcmp(kg, w, sig_off) == 0;  // key and cache
        free(kg);
      }
      // Redundant signing in steps: the same signature, 2 (1 + d) steps
      // (whole signature) or 1 + d (per step); refused in a build without
      // the redundant computation.
      if (!SLH_HAVE_REDUNDANT) {
        ok &= slh_bench_local(SLH_SECURE_OP_SIGN_BEGIN |
                                  SLH_SECURE_FLAG_FORS_ONCE |
                                  SLH_SECURE_FLAG_REDUNDANT,
                              v, p, w, need) == 0;
      } else {
        uint32_t total = slh_bench_local(SLH_SECURE_OP_SIGN_BEGIN |
                                             SLH_SECURE_FLAG_FORS_ONCE |
                                             SLH_SECURE_FLAG_REDUNDANT,
                                         v, p, w, need);
        uint32_t done = 0, steps = 0;
        while (total != 0 && done < total && steps < 200) {
          uint32_t d = slh_bench_local(SLH_SECURE_OP_SIGN_STEP, v, p, w, need);
          ok &= d > done;
          done = d;
          steps++;
          if (d == 0) break;
        }
        unsigned want =
            SLH_REDUNDANT_PER_STEP ? 1u + plist[p]->d : 2u * (1 + plist[p]->d);
        ok &= total != 0 && done == total && steps == want;
        ok &= slh_bench_local(SLH_SECURE_OP_SIGN_FINISH, v, p, w, need) == 1;
        ok &= memcmp(full, w + sig_off, need - sig_off) == 0;
      }
      // Signing in steps without the cache gives the full signature.
      {
        uint32_t total = slh_bench_local(
            SLH_SECURE_OP_SIGN_BEGIN | SLH_SECURE_FLAG_NO_CACHE, v, p, w, need);
        uint32_t done = 0, steps = 0;
        while (total != 0 && done < total && steps < 100) {
          uint32_t d = slh_bench_local(SLH_SECURE_OP_SIGN_STEP, v, p, w, need);
          done = d;
          steps++;
          if (d == 0) break;
        }
        ok &= total != 0 && done == total;
        ok &= slh_bench_local(SLH_SECURE_OP_SIGN_FINISH, v, p, w, need) == 1;
        ok &= memcmp(full, w + sig_off, need - sig_off) == 0;
      }
      // Signing in steps gives the same signature, progress ending at the
      // total, a step per FORS tree (k + d) or FORS once (1 + d); a step
      // without a session is refused.
      for (int once = 0; once < 2; once++) {
        bool fors = true;
        ok &= slh_bench_local(SLH_SECURE_OP_SIGN_STEP, v, p, w, need) == 0;
        uint32_t total = slh_bench_local(
            SLH_SECURE_OP_SIGN_BEGIN | (once ? SLH_SECURE_FLAG_FORS_ONCE : 0),
            v, p, w, need);
        ok &= fors ? total != 0 : total == 0;
        uint32_t done = 0, steps = 0;
        while (fors && total != 0 && done < total && steps < 100) {
          uint32_t d = slh_bench_local(SLH_SECURE_OP_SIGN_STEP, v, p, w, need);
          ok &= d > done;
          done = d;
          steps++;
          if (d == 0) break;
        }
        if (fors) {
          ok &=
              done == total && steps == (once ? 1u : plist[p]->k) + plist[p]->d;
          ok &= slh_bench_local(SLH_SECURE_OP_SIGN_FINISH, v, p, w, need) == 1;
          ok &= memcmp(full, w + sig_off, need - sig_off) == 0;
        }
      }
      // An open session ends with the storage's lock (or wipe, or suspend:
      // slh_sessions_end), and when nobody steps it within the idle timeout:
      // the timer runs while a session is open, the next step and the
      // finish are refused, uncounted; a new session signs again.
      for (int how = 0; how < 2; how++) {
        uint32_t faults = slh_fault_count();
        ok &= fake_systimer_pending() == 0;
        ok &= slh_bench_local(SLH_SECURE_OP_SIGN_BEGIN, v, p, w, need) != 0;
        ok &= slh_bench_local(SLH_SECURE_OP_SIGN_STEP, v, p, w, need) != 0;
        ok &= fake_systimer_pending() != 0;
        if (how == 0) {
          ok &= slh_sessions_end();
        } else {
          fake_systimer_fire();
        }
        ok &= fake_systimer_pending() == 0;
        ok &= slh_bench_local(SLH_SECURE_OP_SIGN_STEP, v, p, w, need) == 0;
        ok &= slh_bench_local(SLH_SECURE_OP_SIGN_FINISH, v, p, w, need) == 0;
        ok &= slh_fault_count() == faults;
      }
      ok &= slh_bench_local(SLH_SECURE_OP_SIGN, v, p, w, need) == 1;
      ok &= fake_systimer_pending() == 0;
      if (gen) {
        uint8_t digest[32];
        sha256_Raw(w + sig_off, need - sig_off, digest);
        if (p == P_128F) printf("#if SLH_HAVE_128F\n");
        sha2hw_open(p);
        printf("        {");
        // PK.root after SK.seed, SK.prf and PK.seed (slh_secure_bench.c).
        size_t sk = plist[p]->sk_len ? plist[p]->sk_len : plist[p]->n;
        hexline(w + 2 * sk + plist[p]->n, plist[p]->n);
        printf(",\n         ");
        hexline(digest, 32);
        printf("},  // %s %s\n", vnames[v], pnames[p]);
        if (p == P_128F) printf("#endif\n");
        sha2hw_close(p);
      } else {
        ok &= slh_bench_local(SLH_SECURE_OP_CHECK, v, p, w, need) == 1;
        w[sig_off + 100] ^= 1;
        ok &= slh_bench_local(SLH_SECURE_OP_VERIFY, v, p, w, need) == 0;
#if SLH_RUST
        // The Rust variants say why: verify rejected, check's signature.
        if (is_rust(v)) {
          ok &=
              slh_bench_local(SLH_SECURE_OP_LAST_ERROR, v, p, w, need) >> 24 ==
              (3u << 4 | 15u);
        }
#endif
        ok &= slh_bench_local(SLH_SECURE_OP_CHECK, v, p, w, need) == 0;
#if SLH_RUST
        if (is_rust(v)) {
          ok &=
              slh_bench_local(SLH_SECURE_OP_LAST_ERROR, v, p, w, need) >> 24 ==
              (10u << 4 | 13u);
          // A zeroed signature (what a refused signing leaves) and one of
          // all ones do not verify.
          uint8_t *keep = malloc(need - sig_off);
          memcpy(keep, w + sig_off, need - sig_off);
          for (int fill = 0; fill < 2; fill++) {
            memset(w + sig_off, fill ? 0xff : 0, need - sig_off);
            ok &= slh_bench_local(SLH_SECURE_OP_VERIFY, v, p, w, need) == 0;
          }
          // A step with no session: refused, and said so.
          ok &= slh_bench_local(SLH_SECURE_OP_SIGN_STEP, v, p, w, need) == 0;
          memcpy(w + sig_off, keep, need - sig_off);
          free(keep);
        }
#endif
        // Official vectors: NIST ACVP for SLH-DSA (SHA-2, SHAKE), the BIP
        // for SHRINCS (SHA-2); none for the drafts' cost models.
        uint32_t b = base(v);
        bool sha2 = b != SLH_SECURE_SHAKE && b != SLH_SECURE_BLAKE2 &&
                    b != SLH_SECURE_KECCAK && b != SLH_SECURE_KECCAK_C &&
                    b != B_BLAKE2S;
        bool has = ((p == SLH_SECURE_128S || p == P_128F) &&
                    b != SLH_SECURE_BLAKE2 && b != B_BLAKE2S) ||
                   (p == SLH_SECURE_SHRINCS && sha2) ||
                   (p == SLH_SECURE_BONSAI && b == SLH_SECURE_BLAKE2) ||
                   (p == SLH_SECURE_LEANSPHINCS128 && b == SLH_SECURE_KECCAK) ||
                   (p == SLH_SECURE_LEANSPHINCS160 && b == SLH_SECURE_KECCAK_C);
        bool official =
            slh_bench_local(SLH_SECURE_OP_OFFICIAL, v, p, w, need) == 1;
        ok &= official == has;
        printf("%-12s %-7s work %6u B: %s%s\n", vnames[v], pnames[p], need,
               ok ? "ok" : "FAIL",
               has ? (official ? ", official vectors ok" : ", official FAIL")
                   : "");
      }
      failed += !ok;
      free(full);
      free(w);
    }
    if (gen) printf("    },\n");
    if (gen && v == B_BLAKE2S) printf("#endif\n");
  }
  bool bad = slh_bench_local(SLH_SECURE_OP_WORK_BYTES, 99, 0, NULL, 0) == 0 &&
             slh_bench_local(SLH_SECURE_OP_WORK_BYTES, 0, 9, NULL, 0) == 0;
  if (gen) {
    printf("};\n");
  } else {
    printf("unknown variant and parameter set refused: %s\n",
           bad ? "ok" : "FAIL");
    printf("%s\n", failed || !bad ? "FAILED" : "all ok");
  }
  return failed != 0 || !bad;
}
