// Known answers of this framework for the Rust port (rust/trezor-slh): for
// each parameter set and backend, public keys, top caches and the SHA-256
// of signatures over pattern messages, plus slh_params_valid and
// slh_backend_fits of a list of sets. Every signature is checked with
// slh_verify, the SHA-2 instances (sha2, sha2-opt, sha2-small, the HASH
// peripheral on the mock) must agree, and the stepped, redundant and
// verified modes must release the same bytes, before a line is written.
//   ./rust_xcheck > ../../../../../rust/trezor-slh/tests/data/xcheck.txt
//   ./rust_xcheck bench   (host timings of 128s keygen, sign, verify)

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include <sec/slh_sign.h>

#include "sha2.h"
#include "slh_hw_mock.h"

#define P(nm, n_, d_, h, l, len_, w_, bulk_, sum, zero, k_, a_, skl, mode) \
  {.name = nm,                                                             \
   .n = n_,                                                                \
   .d = d_,                                                                \
   .height = h,                                                            \
   .live = l,                                                              \
   .wots = {len_, w_, bulk_, 0, 0},                                        \
   .wotsc_sum = sum,                                                       \
   .wotsc_zero = zero,                                                     \
   .k = k_,                                                                \
   .a = a_,                                                                \
   .sk_len = skl,                                                          \
   .msg_mode = mode}
#define H(...) {__VA_ARGS__}

// Small sets for the paths 128s does not take: w 4, WOTS+C (with zero
// bits), pruning with R grinding, bulk secrets, a 32-byte SK.seed, n 20,
// 24 and 32 (H over two SHA-256 blocks). Rust: tests/xcheck.rs, same sets.
static const slh_params sets[] = {
    P("tiny-w4", 16, 2, H(3, 3), H(3, 3), 68, 4, 0, 0, 0, 4, 4, 0,
      SLH_MSG_DEFAULT),
    P("tiny-wotsc-prune-bulk", 16, 3, H(3, 4, 5), H(3, 3, 3), 32, 16, 1, 240, 0,
      5, 4, 0, SLH_MSG_DEFAULT),
    P("tiny-wotsc-zero-sk32", 16, 2, H(3, 4), H(3, 4), 31, 16, 0, 232, 4, 3, 6,
      32, SLH_MSG_DEFAULT),
    P("tiny-n20", 20, 2, H(4, 4), H(4, 4), 43, 16, 0, 0, 0, 4, 5, 0,
      SLH_MSG_DEFAULT),
    P("tiny-n24-prune-top", 24, 2, H(3, 6), H(3, 4), 51, 16, 0, 0, 0, 6, 3, 0,
      SLH_MSG_DEFAULT),
    P("tiny-n32-wotsc8", 32, 2, H(2, 3), H(2, 3), 68, 8, 0, 238, 0, 3, 3, 0,
      SLH_MSG_DEFAULT),
    P("tiny-n32", 32, 2, H(2, 3), H(2, 3), 67, 16, 0, 0, 0, 3, 3, 0,
      SLH_MSG_DEFAULT),
};

// slh_params_valid / slh_backend_fits only (by name in the Rust test).
static const slh_params checks[] = {
    P("ok-128-24", 16, 1, H(22), H(22), 68, 4, 0, 0, 0, 6, 24, 0,
      SLH_MSG_DEFAULT),
    P("n15", 15, 2, H(3, 3), H(3, 3), 35, 16, 0, 0, 0, 4, 4, 0,
      SLH_MSG_DEFAULT),
    P("n33", 33, 2, H(3, 3), H(3, 3), 69, 16, 0, 0, 0, 4, 4, 0,
      SLH_MSG_DEFAULT),
    P("d0", 16, 0, H(3), H(3), 35, 16, 0, 0, 0, 4, 4, 0, SLH_MSG_DEFAULT),
    P("h0", 16, 2, H(3, 0), H(3, 0), 35, 16, 0, 0, 0, 4, 4, 0, SLH_MSG_DEFAULT),
    P("h25", 16, 2, H(3, 25), H(3, 25), 35, 16, 0, 0, 0, 4, 4, 0,
      SLH_MSG_DEFAULT),
    P("live0", 16, 2, H(3, 3), H(3, 0), 35, 16, 0, 0, 0, 4, 4, 0,
      SLH_MSG_DEFAULT),
    P("live-above", 16, 2, H(3, 3), H(3, 4), 35, 16, 0, 0, 0, 4, 4, 0,
      SLH_MSG_DEFAULT),
    P("tree-bits-65", 16, 4, H(9, 22, 22, 21), H(9, 22, 22, 21), 35, 16, 0, 0,
      0, 4, 4, 0, SLH_MSG_DEFAULT),
    P("tree-bits-64", 16, 4, H(9, 22, 22, 20), H(9, 22, 22, 20), 35, 16, 0, 0,
      0, 4, 4, 0, SLH_MSG_DEFAULT),
    P("w2", 16, 2, H(3, 3), H(3, 3), 35, 2, 0, 0, 0, 4, 4, 0, SLH_MSG_DEFAULT),
    P("len34", 16, 2, H(3, 3), H(3, 3), 34, 16, 0, 0, 0, 4, 4, 0,
      SLH_MSG_DEFAULT),
    P("len0", 16, 2, H(3, 3), H(3, 3), 0, 16, 0, 0, 0, 4, 4, 0,
      SLH_MSG_DEFAULT),
    P("w8-checksum-n16", 16, 2, H(3, 3), H(3, 3), 46, 8, 0, 0, 0, 4, 4, 0,
      SLH_MSG_DEFAULT),
    P("zero-with-checksum", 16, 2, H(3, 3), H(3, 3), 35, 16, 0, 0, 1, 4, 4, 0,
      SLH_MSG_DEFAULT),
    P("wotsc-too-long", 16, 2, H(3, 3), H(3, 3), 32, 16, 0, 240, 1, 4, 4, 0,
      SLH_MSG_DEFAULT),
    P("wotsc-sum-unreachable", 16, 2, H(3, 3), H(3, 3), 32, 16, 0, 481, 0, 4, 4,
      0, SLH_MSG_DEFAULT),
    P("wotsc-sum-max", 16, 2, H(3, 3), H(3, 3), 32, 16, 0, 480, 0, 4, 4, 0,
      SLH_MSG_DEFAULT),
    P("k0", 16, 2, H(3, 3), H(3, 3), 35, 16, 0, 0, 0, 0, 4, 0, SLH_MSG_DEFAULT),
    P("k25", 16, 2, H(3, 3), H(3, 3), 35, 16, 0, 0, 0, 25, 4, 0,
      SLH_MSG_DEFAULT),
    P("a0", 16, 2, H(3, 3), H(3, 3), 35, 16, 0, 0, 0, 4, 0, 0, SLH_MSG_DEFAULT),
    P("a25", 16, 2, H(3, 3), H(3, 3), 35, 16, 0, 0, 0, 4, 25, 0,
      SLH_MSG_DEFAULT),
    P("sk15", 16, 2, H(3, 3), H(3, 3), 35, 16, 0, 0, 0, 4, 4, 15,
      SLH_MSG_DEFAULT),
    P("sk33", 16, 2, H(3, 3), H(3, 3), 35, 16, 0, 0, 0, 4, 4, 33,
      SLH_MSG_DEFAULT),
    P("sk32", 16, 2, H(3, 3), H(3, 3), 35, 16, 0, 0, 0, 4, 4, 32,
      SLH_MSG_DEFAULT),
    P("mode-zip274", 20, 3, H(8, 8, 16), H(7, 7, 9), 53, 8, 0, 232, 1, 18, 10,
      0, SLH_MSG_ZIP274),
    P("mode-eip8504", 16, 3, H(8, 8, 10), H(8, 8, 10), 64, 4, 0, 128, 0, 24, 10,
      32, SLH_MSG_EIP8504),
    P("mode-eip8141", 20, 3, H(5, 5, 20), H(5, 5, 10), 40, 16, 1, 375, 0, 17,
      10, 32, SLH_MSG_EIP8141),
};

static void hex(const uint8_t *b, size_t len) {
  if (len == 0) printf("-");
  for (size_t i = 0; i < len; i++) printf("%02x", b[i]);
}

// The patterns of tests/common/mod.rs.
static void pattern(uint8_t *out, size_t len, uint8_t salt) {
  for (size_t i = 0; i < len; i++) {
    out[i] = (uint8_t)((uint32_t)i * 131u + salt * 7u + 1u);
  }
}

static void seed_of(uint8_t *seed, size_t len, unsigned s) {
  for (size_t i = 0; i < len; i++) seed[i] = (uint8_t)(i * 17 + s * 29 + 3);
}

static void rand_of(uint8_t *r, size_t len, unsigned s) {
  for (size_t i = 0; i < len; i++) r[i] = (uint8_t)(i * 5 + s * 11 + 9);
}

static size_t sk_bytes(const slh_params *p) {
  return p->sk_len ? p->sk_len : p->n;
}

// One family (SHA-2: its instances must agree; SHAKE: one).
typedef struct {
  const char *name;
  const slh_hash_vt *vt[4];
} family;

static const family families[] = {
    {"sha2",
     {&slh_hash_sha2, &slh_hash_sha2_opt, &slh_hash_sha2_small,
      &slh_hash_sha2_hw_reseed}},
    {"shake", {&slh_hash_shake, NULL, NULL, NULL}},
};

typedef struct {
  size_t len;
  uint8_t salt;
  bool rand, cache;
} msg_case;

static uint8_t cache[2][(1u << 13) * 32];  // top caches (one per instance)
static uint8_t sig[SLH_MAX_SIG_BYTES], sig2[SLH_MAX_SIG_BYTES];
static uint8_t msgbuf[70000];

static void fail(const char *what, const slh_params *p, const char *fam) {
  fprintf(stderr, "FAIL %s: %s %s\n", what, p->name, fam);
  exit(1);
}

// The signature in every mode: stepped (a step per FORS tree), redundant
// and verified (slh_sign_checked), the same bytes as slh_sign's.
static void check_modes(const slh_params *p, const slh_hash_vt *vt,
                        const slh_key *key, const uint8_t *msg, size_t len,
                        const uint8_t *opt, const uint8_t *tc,
                        const uint8_t *want, size_t want_len) {
  static const slh_sign_mode modes[] = {SLH_SIGN_REDUNDANT, SLH_SIGN_VERIFIED};
  for (int m = 0; m < 2; m++) {
    memset(sig2, 0xAA, sizeof(sig2));
    size_t l = slh_sign_checked(p, vt, modes[m], key, msg, len, opt, tc, sig2);
    if (l != want_len || memcmp(sig2, want, l) != 0) {
      fail(m == 0 ? "redundant mode" : "verified mode", p, vt->name);
    }
  }
  static const slh_sign_steps steps[] = {
      SLH_STEPS_FORS_TREES, SLH_STEPS_FORS_TREES | SLH_STEPS_REDUNDANT};
  for (int m = 0; m < 2; m++) {
    slh_sign_session st;
    memset(sig2, 0xAA, sizeof(sig2));
    int r = slh_sign_begin(&st, p, vt, key, msg, len, opt, tc, sig2, steps[m])
                ? 1
                : -1;
    while (r == 1) r = slh_sign_step(&st);
    size_t l = slh_sign_finish(&st);
    if (r != 0 || l != want_len || memcmp(sig2, want, l) != 0) {
      fail("stepped", p, vt->name);
    }
  }
}

static void run_set(const slh_params *p, unsigned seeds, const msg_case *mc,
                    size_t nmc, size_t modes_upto) {
  for (size_t f = 0; f < sizeof(families) / sizeof(families[0]); f++) {
    const family *fm = &families[f];
    for (unsigned s = 0; s < seeds; s++) {
      uint8_t seed[3 * 32];
      size_t seed_len = 2 * sk_bytes(p) + p->n;
      seed_of(seed, seed_len, s);
      slh_key key, k2;
      size_t cache_len = slh_top_cache_bytes(p);
      if (!slh_keygen(p, fm->vt[0], &key, seed, cache[0])) {
        printf("KEYFAIL %s %s %u\n", p->name, fm->name, s);
        continue;
      }
      uint8_t ch[32];
      sha256_Raw(cache[0], cache_len, ch);
      printf("KEY %s %s %u ", p->name, fm->name, s);
      hex(key.pk_seed, p->n);
      printf(" ");
      hex(key.pk_root, p->n);
      printf(" ");
      hex(ch, 32);
      printf("\n");
      for (int v = 1; v < 4 && fm->vt[v]; v++) {
        if (!slh_backend_fits(p, fm->vt[v])) continue;
        if (!slh_keygen(p, fm->vt[v], &k2, seed, cache[1]) ||
            memcmp(&key, &k2, sizeof(key)) != 0 ||
            memcmp(cache[0], cache[1], cache_len) != 0) {
          fail("keygen instances differ", p, fm->vt[v]->name);
        }
      }
      for (size_t m = 0; m < nmc; m++) {
        pattern(msgbuf, mc[m].len, mc[m].salt);
        uint8_t rnd[32];
        rand_of(rnd, p->n, s + mc[m].salt);
        const uint8_t *opt = mc[m].rand ? rnd : key.pk_seed;
        const uint8_t *tc = mc[m].cache ? cache[0] : NULL;
        size_t len =
            slh_sign(p, fm->vt[0], &key, msgbuf, mc[m].len, opt, tc, sig);
        if (len != slh_sig_bytes(p)) fail("sign", p, fm->name);
        if (!slh_verify(p, fm->vt[0], key.pk_seed, key.pk_root, msgbuf,
                        mc[m].len, sig, len)) {
          fail("verify", p, fm->name);
        }
        for (int v = 1; v < 4 && fm->vt[v]; v++) {
          if (!slh_backend_fits(p, fm->vt[v])) continue;
          size_t l2 =
              slh_sign(p, fm->vt[v], &key, msgbuf, mc[m].len, opt, tc, sig2);
          if (l2 != len || memcmp(sig, sig2, len) != 0) {
            fail("sign instances differ", p, fm->vt[v]->name);
          }
        }
        if (m < modes_upto) {
          check_modes(p, fm->vt[0], &key, msgbuf, mc[m].len, opt, tc, sig, len);
        }
        uint8_t h[32];
        sha256_Raw(sig, len, h);
        printf("SIG %s %s %u %zu %u %d %d %zu ", p->name, fm->name, s,
               mc[m].len, mc[m].salt, mc[m].rand, mc[m].cache, len);
        hex(h, 32);
        printf("\n");
      }
    }
  }
}

static double now(void) {
  struct timespec t;
  clock_gettime(CLOCK_MONOTONIC, &t);
  return t.tv_sec + t.tv_nsec * 1e-9;
}

static void bench(const slh_hash_vt *vt, int iters) {
  const slh_params *p = &slh_params_128s;
  uint8_t seed[48];
  seed_of(seed, sizeof(seed), 0);
  slh_key key;
  double t0 = now();
  for (int i = 0; i < iters; i++) slh_keygen(p, vt, &key, seed, NULL);
  double t1 = now();
  size_t len = 0;
  for (int i = 0; i < iters; i++) {
    len = slh_sign(p, vt, &key, msgbuf, 32, key.pk_seed, NULL, sig);
  }
  double t2 = now();
  bool ok = true;
  for (int i = 0; i < 10 * iters; i++) {
    ok &= slh_verify(p, vt, key.pk_seed, key.pk_root, msgbuf, 32, sig, len);
  }
  double t3 = now();
  // Stepped redundant signing (a step per FORS tree), as a UI runs it.
  for (int i = 0; i < iters; i++) {
    slh_sign_session st;
    int r = slh_sign_begin(&st, p, vt, &key, msgbuf, 32, key.pk_seed, NULL, sig,
                           SLH_STEPS_FORS_TREES | SLH_STEPS_REDUNDANT)
                ? 1
                : -1;
    while (r == 1) r = slh_sign_step(&st);
    ok &= slh_sign_finish(&st) == len;
  }
  double t4 = now();
  printf(
      "C %-10s 128s keygen %7.2f ms  sign %8.2f ms  stepped redundant %8.2f "
      "ms  verify %6.3f ms%s\n",
      vt->name, (t1 - t0) * 1e3 / iters, (t2 - t1) * 1e3 / iters,
      (t4 - t3) * 1e3 / iters, (t3 - t2) * 1e3 / (10 * iters),
      ok ? "" : "  FAILED");
}

int main(int argc, char **argv) {
  if (argc > 1 && strcmp(argv[1], "bench") == 0) {
    int iters = argc > 2 ? atoi(argv[2]) : 5;
    pattern(msgbuf, 32, 0);
    bench(&slh_hash_sha2_opt, iters);
    bench(&slh_hash_sha2_small, iters);
    bench(&slh_hash_sha2, iters);
    return 0;
  }
  printf(
      "# rust_xcheck.c: KEY set backend seed# pk_seed pk_root sha256(cache)\n");
  printf(
      "# SIG set backend seed# msg_len salt rand cache sig_len sha256(sig)\n");
  printf("# VALID set 0|1 fits_sha2 fits_shake\n");
  // params_valid and backend_fits.
  const slh_params *named[] = {&slh_params_128s, &slh_params_shrincs,
                               &slh_params_eip8141};
  for (size_t i = 0; i < 3; i++) {
    printf("VALID %s %d %d %d\n", named[i]->name, slh_params_valid(named[i]),
           slh_backend_fits(named[i], &slh_hash_sha2),
           slh_backend_fits(named[i], &slh_hash_shake));
  }
  for (size_t i = 0; i < sizeof(sets) / sizeof(sets[0]); i++) {
    printf("VALID %s %d %d %d\n", sets[i].name, slh_params_valid(&sets[i]),
           slh_backend_fits(&sets[i], &slh_hash_sha2),
           slh_backend_fits(&sets[i], &slh_hash_shake));
  }
  for (size_t i = 0; i < sizeof(checks) / sizeof(checks[0]); i++) {
    printf("VALID %s %d %d %d\n", checks[i].name, slh_params_valid(&checks[i]),
           slh_backend_fits(&checks[i], &slh_hash_sha2),
           slh_backend_fits(&checks[i], &slh_hash_shake));
  }
  // FIPS 205 128s: empty, short, medium and long (> 64 KiB) messages,
  // deterministic and randomized, with and without the top cache.
  static const msg_case m128s[] = {
      {0, 0, false, false},
      {3, 1, true, true},
      {200, 2, false, true},
      {70000, 3, true, false},
  };
  run_set(&slh_params_128s, 2, m128s, 4, 1);
  static const msg_case mshr[] = {{33, 4, false, true}, {0, 5, true, false}};
  run_set(&slh_params_shrincs, 1, mshr, 2, 1);
  static const msg_case mtiny[] = {
      {0, 0, false, false},
      {1, 1, true, true},
      {64, 2, false, true},
      {1000, 3, true, false},
  };
  for (size_t i = 0; i < sizeof(sets) / sizeof(sets[0]); i++) {
    run_set(&sets[i], 3, mtiny, 4, 4);
  }
  return 0;
}
