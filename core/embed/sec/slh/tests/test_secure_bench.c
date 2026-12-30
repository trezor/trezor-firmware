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

// Host test of the benchmark's entry point (bench/slh_secure_bench.c) over
// the Rust signer's glue (rust_glue/: sec/src/slh_rust.rs built for the
// host, the HASH peripheral backend on its engine model): every variant and
// parameter set through the operation sequence the app runs, the cached and
// full signatures equal, the known answers and the official vectors.

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <sec/slh_secure_bench.h>

// fake_systimer.c: the idle timeout's timer.
uint32_t fake_systimer_pending(void);
void fake_systimer_fire(void);

static const char *const vnames[SLH_SECURE_VARIANT_COUNT] = {
    "rust-sha2",         "rust-sha2-hw",        "rust-shake",
    "rust-blake2",       "rust-keccak-c",
#if SLH_KECCAK_RUNTIME
    "rust-keccak-c-tc",  "rust-keccak-c-mldsa", "rust-keccak-c-xkcp",
    "rust-keccak-c-eth",
#endif
};

// A Keccak implementation's variant as rust-keccak-c.
static uint32_t base(uint32_t v) {
  return v > SLH_SECURE_RUST_KECCAK_C ? SLH_SECURE_RUST_KECCAK_C : v;
}

// By slh_secure_params: the set's name, FORS trees, layers and signature
// bytes.
static const struct {
  const char *name;
  uint32_t k, d, sig;
} sets[SLH_SECURE_PARAMS_COUNT] = {
    {"128s", 14, 7, 7856},
    {"shrincs", 10, 5, 5776},
    {"bonsai", 18, 3, 7812},
    {"leansphincs160", 17, 3, 6772},
};

// The signer's RNG: any sequence will do here.
void rng_fill_buffer(void *buf, size_t len) {
  static uint32_t x = 0x2545F491u;
  for (size_t i = 0; i < len; i++) {
    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    ((uint8_t *)buf)[i] = (uint8_t)x;
  }
}

// A stepped operation to its end: the steps taken; 0 if it did not begin,
// its progress did not grow or did not end at the total.
static uint32_t stepped(uint32_t begin, uint32_t step, uint32_t v, uint32_t p,
                        uint8_t *w, uint32_t need) {
  uint32_t total = slh_bench_local(begin, v, p, w, need);
  uint32_t done = 0, steps = 0;
  while (total != 0 && done < total && steps < 200) {
    uint32_t d = slh_bench_local(step, v, p, w, need);
    if (d <= done) return 0;
    done = d;
    steps++;
  }
  return total != 0 && done == total ? steps : 0;
}

int main(void) {
  int failed = 0;
  for (uint32_t v = 0; v < SLH_SECURE_VARIANT_COUNT; v++) {
    for (uint32_t p = 0; p < SLH_SECURE_PARAMS_COUNT; p++) {
      uint32_t need = slh_bench_local(SLH_SECURE_OP_WORK_BYTES, v, p, NULL, 0);
      uint32_t b = base(v);
      // Bonsai with BLAKE2 and leanSPHINCS-160 with its Keccak backend, only
      // together.
      bool fits =
          (p == SLH_SECURE_BONSAI) == (b == SLH_SECURE_RUST_BLAKE2) &&
          (p == SLH_SECURE_LEANSPHINCS160) == (b == SLH_SECURE_RUST_KECCAK_C);
      if (need == 0) {
        // Not in this build (the backend, or a pair that does not fit):
        // nothing runs.
        bool absent = slh_bench_local(SLH_SECURE_OP_KAT, v, p, NULL, 0) == 0;
        printf("%-19s %-14s not in this build: %s\n", vnames[v], sets[p].name,
               absent ? "ok" : "FAIL");
        failed += !absent;
        continue;
      }
      uint32_t features =
          slh_bench_local(SLH_SECURE_OP_FEATURES, v, p, NULL, 0);
      bool has_verify = (features & SLH_SECURE_FEATURE_VERIFY) != 0;
      bool has_redundant = (features & SLH_SECURE_FEATURE_REDUNDANT) != 0;
      uint8_t *w = calloc(1, need);
      size_t sig_off = need - sets[p].sig;
      bool ok = fits && need > sets[p].sig;
      ok &= slh_bench_local(SLH_SECURE_OP_KAT, v, p, NULL, 0) == 1;
      ok &= slh_bench_local(SLH_SECURE_OP_SIGN, v, p, w, need - 1) == 0;
      ok &= slh_bench_local(SLH_SECURE_OP_KEYGEN, v, p, w, need) == 1;
      ok &= slh_bench_local(SLH_SECURE_OP_SIGN_FULL, v, p, w, need) == 1;
      uint8_t *full = malloc(sets[p].sig);
      memcpy(full, w + sig_off, sets[p].sig);
      ok &= slh_bench_local(SLH_SECURE_OP_SIGN, v, p, w, need) == 1;
      ok &= memcmp(full, w + sig_off, sets[p].sig) == 0;
      ok &= slh_bench_local(SLH_SECURE_OP_VERIFY, v, p, w, need) ==
            (has_verify ? 1u : 0u);
      // Key generation in steps gives the same key and cache, progress
      // ending at the total.
      {
        uint8_t *kg = malloc(need);
        memcpy(kg, w, need);
        ok &= stepped(SLH_SECURE_OP_KEYGEN_BEGIN, SLH_SECURE_OP_KEYGEN_STEP, v,
                      p, kg, need) != 0;
        ok &= slh_bench_local(SLH_SECURE_OP_KEYGEN_FINISH, v, p, kg, need) == 1;
        ok &= memcmp(kg, w, sig_off) == 0;  // key and cache
        free(kg);
      }
      // Redundant signing in steps: the same signature, 2 (1 + d) steps;
      // refused in a build without the redundant computation.
      {
        uint32_t steps =
            stepped(SLH_SECURE_OP_SIGN_BEGIN | SLH_SECURE_FLAG_FORS_ONCE |
                        SLH_SECURE_FLAG_REDUNDANT,
                    SLH_SECURE_OP_SIGN_STEP, v, p, w, need);
        if (has_redundant) {
          ok &= steps == 2 * (1 + sets[p].d);
          ok &= slh_bench_local(SLH_SECURE_OP_SIGN_FINISH, v, p, w, need) == 1;
          ok &= memcmp(full, w + sig_off, sets[p].sig) == 0;
        } else {
          ok &= steps == 0;
        }
      }
      // Signing in steps without the cache gives the full signature.
      ok &= stepped(SLH_SECURE_OP_SIGN_BEGIN | SLH_SECURE_FLAG_NO_CACHE,
                    SLH_SECURE_OP_SIGN_STEP, v, p, w, need) != 0;
      ok &= slh_bench_local(SLH_SECURE_OP_SIGN_FINISH, v, p, w, need) == 1;
      ok &= memcmp(full, w + sig_off, sets[p].sig) == 0;
      // Signing in steps gives the same signature, a step per FORS tree
      // (k + d) or FORS once (1 + d); a step without a session is refused.
      for (int once = 0; once < 2; once++) {
        ok &= slh_bench_local(SLH_SECURE_OP_SIGN_STEP, v, p, w, need) == 0;
        uint32_t steps = stepped(
            SLH_SECURE_OP_SIGN_BEGIN | (once ? SLH_SECURE_FLAG_FORS_ONCE : 0),
            SLH_SECURE_OP_SIGN_STEP, v, p, w, need);
        ok &= steps == (once ? 1u : sets[p].k) + sets[p].d;
        ok &= slh_bench_local(SLH_SECURE_OP_SIGN_FINISH, v, p, w, need) == 1;
        ok &= memcmp(full, w + sig_off, sets[p].sig) == 0;
      }
      // An open session ends with the storage's lock (or wipe, or suspend:
      // slh_sessions_end), and when nobody steps it within the idle timeout:
      // the timer runs while a session is open, the next step and the
      // finish are refused; a new session signs again.
      for (int how = 0; how < 2; how++) {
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
      }
      ok &= slh_bench_local(SLH_SECURE_OP_SIGN, v, p, w, need) == 1;
      ok &= fake_systimer_pending() == 0;
      ok &= slh_bench_local(SLH_SECURE_OP_CHECK, v, p, w, need) == 1;
      // A changed signature: verify rejects it and the known answers
      // differ, each saying why.
      w[sig_off + 100] ^= 1;
      ok &= slh_bench_local(SLH_SECURE_OP_VERIFY, v, p, w, need) == 0;
      if (has_verify) {
        ok &= slh_bench_local(SLH_SECURE_OP_LAST_ERROR, v, p, w, need) >> 24 ==
              (3u << 4 | 15u);
      }
      ok &= slh_bench_local(SLH_SECURE_OP_CHECK, v, p, w, need) == 0;
      ok &= slh_bench_local(SLH_SECURE_OP_LAST_ERROR, v, p, w, need) >> 24 ==
            (10u << 4 | 13u);
      // A zeroed signature (what a refused signing leaves) and one of all
      // ones do not verify.
      for (int fill = 0; fill < 2; fill++) {
        memset(w + sig_off, fill ? 0xff : 0, sets[p].sig);
        ok &= slh_bench_local(SLH_SECURE_OP_VERIFY, v, p, w, need) == 0;
      }
      // The official vectors: NIST ACVP for SLH-DSA-128s (SHA-2, SHAKE),
      // each scheme's own.
      bool official =
          slh_bench_local(SLH_SECURE_OP_OFFICIAL, v, p, w, need) == 1;
      ok &= official;
      printf("%-19s %-14s work %6u B: %s%s\n", vnames[v], sets[p].name, need,
             ok ? "ok" : "FAIL",
             official ? ", official vectors ok" : ", official FAIL");
      failed += !ok;
      free(full);
      free(w);
    }
  }
  bool bad = slh_bench_local(SLH_SECURE_OP_WORK_BYTES, 99, 0, NULL, 0) == 0 &&
             slh_bench_local(SLH_SECURE_OP_WORK_BYTES, 0, 9, NULL, 0) == 0;
  printf("unknown variant and parameter set refused: %s\n",
         bad ? "ok" : "FAIL");
  printf("%s\n", failed || !bad ? "FAILED" : "all ok");
  return failed != 0 || !bad;
}
