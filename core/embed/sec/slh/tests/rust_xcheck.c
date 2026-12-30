// Known answers of this framework for the Rust port (rust/trezor-slh): for
// each parameter set and backend, public keys, top caches and the SHA-256
// of signatures over pattern messages, plus slh_params_valid and
// slh_backend_fits of a list of sets. Every signature is checked with
// slh_verify, the SHA-2 instances (sha2, sha2-opt, sha2-small, the HASH
// peripheral on the mock) must agree, and the stepped, redundant and
// verified modes must release the same bytes, before a line is written.
//   ./rust_xcheck > ../../../../../rust/trezor-slh/tests/data/xcheck.txt
//   ./rust_xcheck bench   (host timings of 128s keygen, sign, verify)
// Built with SLH-DSA-*-128f (SLH_HAVE_128F and its limits; rust_xcheck_128f)
// and the vendored sphincsplus of that set:
//   ./rust_xcheck_128f 128f > .../tests/data/xcheck_128f.txt
// the set's lines for the port's `p128f`, the SHA-2 keys and signatures
// first compared with the reference's.

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include <sec/slh_bonsai.h>
#include <sec/slh_leansphincs128.h>
#include <sec/slh_leansphincs160.h>
#include <sec/slh_shrincs.h>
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
    // The schemes' message modes on small trees (their own backends).
    P("tiny-zip", 20, 2, H(4, 6), H(4, 4), 53, 8, 0, 186, 1, 4, 5, 0,
      SLH_MSG_ZIP274),
    P("tiny-8141", 20, 2, H(3, 6), H(3, 4), 40, 16, 1, 300, 0, 4, 5, 32,
      SLH_MSG_LEANSPHINCS160),
    P("tiny-8504", 16, 2, H(3, 4), H(3, 4), 64, 4, 0, 96, 0, 4, 5, 32,
      SLH_MSG_LEANSPHINCS128),
};
// The families each small set runs on (bits of `families`).
static const unsigned set_families[] = {7, 7, 7, 7, 7, 7, 7, 9, 34, 18};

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
    P("mode-leansphincs128", 16, 3, H(8, 8, 10), H(8, 8, 10), 64, 4, 0, 128, 0,
      24, 10, 32, SLH_MSG_LEANSPHINCS128),
    P("mode-leansphincs160", 20, 3, H(5, 5, 20), H(5, 5, 10), 40, 16, 1, 375, 0,
      17, 10, 32, SLH_MSG_LEANSPHINCS160),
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
    {"shake128", {&slh_hash_shake128, NULL, NULL, NULL}},
    {"blake2", {&slh_hash_blake2, NULL, NULL, NULL}},
    {"keccak", {&slh_hash_keccak, NULL, NULL, NULL}},
    {"keccak-c", {&slh_hash_keccak_c, NULL, NULL, NULL}},
#if SLH_HASH_BLAKE2S
    {"blake2s", {&slh_hash_blake2s, NULL, NULL, NULL}},
#define FAMILY_BLAKE2S (1u << 6)
#endif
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
                    size_t nmc, size_t modes_upto, unsigned fams) {
  for (size_t f = 0; f < sizeof(families) / sizeof(families[0]); f++) {
    if (!((fams >> f) & 1)) continue;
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

// ---------------------------------------------------------------------------
// The schemes through their own APIs: keys, and the signatures' SHA-256,
// each checked against the redundant, verified and stepped modes and the
// scheme's verify first.
// ---------------------------------------------------------------------------

static uint8_t big_cache[(1u << 16) * 20];  // Bonsai custody: 2^16 leaves
static uint8_t framed[2 + 255 + 16 + 512];

static void sig_line(const char *tag, const uint8_t *s, size_t len) {
  uint8_t h[32];
  sha256_Raw(s, len, h);
  printf("%s %zu ", tag, len);
  hex(h, 32);
  printf("\n");
}

static void scheme_shrincs(void) {
  static const struct {
    uint8_t shape, depth;
  } st[] = {{0, 5}, {1, 3}, {0, 31}};
  const slh_hash_vt *vts[] = {&slh_hash_sha2, &slh_hash_sha2_opt,
                              &slh_hash_sha2_small};
  for (unsigned i = 0; i < 3; i++) {
    uint8_t seed[48], sk[82], pk[48];
    seed_of(seed, 48, i);
    shrincs_key key, k2;
    if (!shrincs_keygen(&slh_hash_sha2, seed, st[i].shape, st[i].depth, &key,
                        big_cache)) {
      fail("shrincs keygen", &slh_params_shrincs, "sha2");
    }
    for (int v = 1; v < 3; v++) {
      if (!shrincs_keygen(vts[v], seed, st[i].shape, st[i].depth, &k2, NULL) ||
          memcmp(&key, &k2, sizeof(key)) != 0) {
        fail("shrincs keygen instances", &slh_params_shrincs, vts[v]->name);
      }
    }
    shrincs_key_serialize(&key, sk);
    shrincs_pubkey(&key, pk);
    printf("SHRINCS %u %u %u ", i, st[i].shape, st[i].depth);
    hex(sk, 82);
    printf(" ");
    hex(pk, 48);
    printf("\n");
    static const msg_case mc[] = {{0, 0, false, true}, {100, 1, true, false}};
    for (int m = 0; m < 2; m++) {
      uint8_t ctx[8], rnd[16];
      size_t ctx_len = m ? 6 : 0;
      pattern(ctx, ctx_len, 9);
      pattern(msgbuf, mc[m].len, mc[m].salt);
      rand_of(rnd, 16, i + mc[m].salt);
      const uint8_t *tc = mc[m].cache ? big_cache : NULL;
      const uint8_t *opt = mc[m].rand ? rnd : NULL;
      size_t len =
          shrincs_sign_stateless(&slh_hash_sha2, &key, msgbuf, mc[m].len, ctx,
                                 ctx_len, opt, tc, SLH_SIGN_FAST, sig);
      if (len != SHRINCS_SL_SIG_BYTES ||
          !shrincs_verify(&slh_hash_sha2, pk, msgbuf, mc[m].len, ctx, ctx_len,
                          sig, len)) {
        fail("shrincs sign", &slh_params_shrincs, "sha2");
      }
      // The stateless path's message, as the steps sign it.
      size_t fl = 0;
      framed[fl++] = 0;
      framed[fl++] = (uint8_t)ctx_len;
      memcpy(framed + fl, ctx, ctx_len);
      fl += ctx_len;
      memcpy(framed + fl, key.sf_root, 16);
      fl += 16;
      memcpy(framed + fl, msgbuf, mc[m].len);
      fl += mc[m].len;
      slh_key sl;
      memcpy(sl.sk_seed, key.sk_seed, 16);
      memcpy(sl.sk_prf, key.sk_prf, 16);
      memcpy(sl.pk_seed, key.pk_seed, 16);
      memcpy(sl.pk_root, key.sl_root, 16);
      slh_key_bind(&slh_params_shrincs, &slh_hash_sha2_opt, &sl);
      static uint8_t inner[SLH_MAX_SIG_BYTES];
      memcpy(inner, sig + 1, len - 1);
      check_modes(&slh_params_shrincs, &slh_hash_sha2_opt, &sl, framed, fl,
                  opt ? opt : key.pk_seed, tc, inner, len - 1);
      printf("SHRSIG %u %d %zu ", i, m, ctx_len);
      sig_line("", sig, len);
    }
  }
}

static void scheme_bonsai(void) {
  static const struct {
    bonsai_mode mode;
    unsigned seed;
  } ks[] = {{BONSAI_REGULAR, 0}, {BONSAI_REGULAR, 1}, {BONSAI_CUSTODY, 2}};
  for (unsigned i = 0; i < 3; i++) {
    uint8_t secret[40], s[20], pk[40];
    seed_of(secret, 40, ks[i].seed);
    seed_of(s, 20, ks[i].seed + 10);
    slh_key key;
    const slh_params *p = bonsai_params(ks[i].mode);
    if (!bonsai_keygen(secret, s, ks[i].mode, &key, big_cache)) {
      fail("bonsai keygen", p, "blake2");
    }
    bonsai_pubkey(&key, pk);
    printf("BONSAI %u %u ", ks[i].seed, ks[i].mode);
    hex(key.sk_seed, 20);
    printf(" ");
    hex(key.sk_prf, 20);
    printf(" ");
    hex(pk, 40);
    printf("\n");
    for (int m = 0; m < 2; m++) {
      // Custody: the top tree (2^16 leaves) from the cache only.
      bool cached = m == 0 || ks[i].mode == BONSAI_CUSTODY;
      uint8_t ctx[8];
      size_t ctx_len = m ? 5 : 0, ml = m ? 300 : 0;
      pattern(ctx, ctx_len, 9);
      pattern(msgbuf, ml, (uint8_t)(m + 2));
      const uint8_t *tc = cached ? big_cache : NULL;
      size_t len = bonsai_sign(ks[i].mode, &key, msgbuf, ml, ctx, ctx_len, tc,
                               SLH_SIGN_FAST, sig);
      if (len != BONSAI_SIG_BYTES ||
          !bonsai_verify(pk, 40, msgbuf, ml, ctx, ctx_len, sig, len)) {
        fail("bonsai sign", p, "blake2");
      }
      size_t fl = 0;
      framed[fl++] = 0;
      framed[fl++] = (uint8_t)ctx_len;
      memcpy(framed + fl, ctx, ctx_len);
      fl += ctx_len;
      memcpy(framed + fl, msgbuf, ml);
      fl += ml;
      check_modes(p, &slh_hash_blake2, &key, framed, fl, key.pk_seed, tc, sig,
                  len);
      printf("BONSIG %u %u %d %d ", ks[i].seed, ks[i].mode, m, cached);
      sig_line("", sig, len);
    }
  }
}

static void scheme_eip(bool e8141) {
  for (unsigned i = 0; i < 2; i++) {
    uint8_t seed[32], pk[40];
    seed_of(seed, 32, i);
    slh_key key;
    const slh_params *p =
        e8141 ? &slh_params_leansphincs160 : &slh_params_leansphincs128;
    const slh_hash_vt *vt = e8141 ? &slh_hash_keccak_c : &slh_hash_keccak;
    bool ok = e8141 ? leansphincs160_keygen(seed, 32, &key, big_cache)
                    : leansphincs128_keygen(seed, 32, &key, big_cache);
    if (!ok) fail("eip keygen", p, vt->name);
    size_t pl = e8141 ? 40 : 32, ml = e8141 ? 40 : 32;
    if (e8141) {
      leansphincs160_pubkey(&key, pk);
    } else {
      leansphincs128_pubkey(&key, pk);
    }
    printf("%s %u ", e8141 ? "E8141" : "E8504", i);
    hex(pk, pl);
    printf("\n");
    for (int m = 0; m < 2; m++) {
      pattern(msgbuf, ml, (uint8_t)(i + m));
      const uint8_t *tc = m == 0 ? big_cache : NULL;
      size_t len =
          e8141 ? leansphincs160_sign(&key, msgbuf, ml, tc, SLH_SIGN_FAST, sig)
                : leansphincs128_sign(&key, msgbuf, ml, tc, SLH_SIGN_FAST, sig);
      bool v = e8141 ? leansphincs160_verify(pk, pl, msgbuf, ml, sig, len)
                     : leansphincs128_verify(pk, pl, msgbuf, ml, sig, len);
      if (len != slh_sig_bytes(p) || !v) fail("eip sign", p, vt->name);
      check_modes(p, vt, &key, msgbuf, ml, key.pk_seed, tc, sig, len);
      printf("%s %u %d ", e8141 ? "E8141SIG" : "E8504SIG", i, m);
      sig_line("", sig, len);
    }
  }
}

#if SLH_HAVE_128F
// SLH-DSA-*-128f, for the port's `p128f` (xcheck_128f.txt).
void ref_slh_sign(unsigned char *pk, unsigned char *sig,
                  const unsigned char *seed, const unsigned char *optrand,
                  const unsigned char *m, size_t mlen);
int ref_slh_accepts(const unsigned char *pk, const unsigned char *sig,
                    size_t siglen, const unsigned char *m, size_t mlen);

#define H22(h) \
  H(h, h, h, h, h, h, h, h, h, h, h, h, h, h, h, h, h, h, h, h, h, h)
// slh_params_valid under the set's limits (22 layers, 33 FORS trees).
static const slh_params checks_128f[] = {
    P("d22", 16, 22, H22(2), H22(2), 35, 16, 0, 0, 0, 4, 4, 0, SLH_MSG_DEFAULT),
    P("d23", 16, 23, H22(2), H22(2), 35, 16, 0, 0, 0, 4, 4, 0, SLH_MSG_DEFAULT),
    P("k33", 16, 2, H(3, 3), H(3, 3), 35, 16, 0, 0, 0, 33, 4, 0,
      SLH_MSG_DEFAULT),
    P("k34", 16, 2, H(3, 3), H(3, 3), 35, 16, 0, 0, 0, 34, 4, 0,
      SLH_MSG_DEFAULT),
};

// The SHA-2 keys and signatures run_set prints, against the vendored
// sphincsplus (sphincs-sha2-128f) first: the same bytes, and each verifier
// accepts the other's signature.
static void ref_128f(unsigned seeds, const msg_case *mc, size_t nmc) {
  const slh_params *p = &slh_params_128f;
  static uint8_t ref_sig[17088];
  for (unsigned s = 0; s < seeds; s++) {
    uint8_t seed[48], ref_pk[32], rnd[16];
    seed_of(seed, sizeof(seed), s);
    slh_key key;
    if (!slh_keygen(p, &slh_hash_sha2, &key, seed, cache[0])) {
      fail("keygen", p, "sha2");
    }
    for (size_t m = 0; m < nmc; m++) {
      pattern(msgbuf, mc[m].len, mc[m].salt);
      rand_of(rnd, p->n, s + mc[m].salt);
      const uint8_t *opt = mc[m].rand ? rnd : key.pk_seed;
      ref_slh_sign(ref_pk, ref_sig, seed, opt, msgbuf, mc[m].len);
      size_t len = slh_sign(p, &slh_hash_sha2, &key, msgbuf, mc[m].len, opt,
                            mc[m].cache ? cache[0] : NULL, sig);
      if (memcmp(ref_pk, key.pk_seed, 16) != 0 ||
          memcmp(ref_pk + 16, key.pk_root, 16) != 0) {
        fail("key differs from sphincsplus", p, "sha2");
      }
      if (len != sizeof(ref_sig) || memcmp(sig, ref_sig, len) != 0) {
        fail("signature differs from sphincsplus", p, "sha2");
      }
      if (!ref_slh_accepts(ref_pk, sig, len, msgbuf, mc[m].len) ||
          !slh_verify(p, &slh_hash_sha2, key.pk_seed, key.pk_root, msgbuf,
                      mc[m].len, ref_sig, len)) {
        fail("verification against sphincsplus", p, "sha2");
      }
    }
  }
}

static void set_128f(void) {
  printf(
      "# rust_xcheck.c, SLH-DSA-*-128f (SLH_HAVE_128F, SLH_MAX_D=22, "
      "SLH_MAX_K=33):\n");
  printf(
      "# KEY, SIG and VALID as xcheck.txt; the sha2 keys and signatures "
      "are also the\n# vendored sphincsplus's (sphincs-sha2-128f)\n");
  printf("VALID %s %d %d %d\n", slh_params_128f.name,
         slh_params_valid(&slh_params_128f),
         slh_backend_fits(&slh_params_128f, &slh_hash_sha2),
         slh_backend_fits(&slh_params_128f, &slh_hash_shake));
  for (size_t i = 0; i < sizeof(checks_128f) / sizeof(checks_128f[0]); i++) {
    printf("VALID %s %d %d %d\n", checks_128f[i].name,
           slh_params_valid(&checks_128f[i]),
           slh_backend_fits(&checks_128f[i], &slh_hash_sha2),
           slh_backend_fits(&checks_128f[i], &slh_hash_shake));
  }
  // As 128s: empty, short, medium and long (> 64 KiB) messages,
  // deterministic and randomized, with and without the top cache.
  static const msg_case m128f[] = {
      {0, 0, false, false},
      {3, 1, true, true},
      {200, 2, false, true},
      {70000, 3, true, false},
  };
  ref_128f(3, m128f, 4);
  run_set(&slh_params_128f, 3, m128f, 4, 4, 3);
}
#endif

#if SLH_HASH_BLAKE2S
// Starknet L1's BLAKE2s instantiation, for the port's `blake2s`
// (xcheck_blake2s.txt): SLH-BLAKE2s-128s, and SLH-BLAKE2s-128f in a build
// with that set. No outside reference signs these (slh_blake2s_ref.py's
// vectors are test_blake2s's), so the two signers are compared on keys
// and messages of every kind: empty, short, medium and long (> 64 KiB),
// deterministic and randomized, with and without the top cache.
static void set_blake2s(void) {
  printf(
      "# rust_xcheck.c, Starknet L1's BLAKE2s instantiation "
      "(SLH_HASH_BLAKE2S;\n# SLH_HAVE_128F, SLH_MAX_D=22, SLH_MAX_K=33): "
      "SLH-BLAKE2s-128s and\n# SLH-BLAKE2s-128f, KEY and SIG as "
      "xcheck.txt; FITS: the backend on a set\n");
  static const msg_case m[] = {
      {0, 0, false, false},
      {3, 1, true, true},
      {200, 2, false, true},
      {70000, 3, true, false},
  };
  printf("FITS %s %d\n", slh_params_128s.name,
         slh_backend_fits(&slh_params_128s, &slh_hash_blake2s));
  run_set(&slh_params_128s, 3, m, 4, 4, FAMILY_BLAKE2S);
#if SLH_HAVE_128F
  printf("FITS %s %d\n", slh_params_128f.name,
         slh_backend_fits(&slh_params_128f, &slh_hash_blake2s));
  run_set(&slh_params_128f, 4, m, 4, 4, FAMILY_BLAKE2S);
#endif
}
#endif

static void schemes(void) {
  printf("# SHRINCS seed# shape depth sk pk\n");
  printf("# SHRSIG seed# case ctx_len  sig_len sha256(sig)\n");
  scheme_shrincs();
  printf("# BONSAI seed# mode sk_seed sk_prf pk\n");
  printf("# BONSIG seed# mode case cached  sig_len sha256(sig)\n");
  scheme_bonsai();
  printf("# E8141 / E8504 seed# pk; E8141SIG / E8504SIG seed# cached? ...\n");
  scheme_eip(true);
  scheme_eip(false);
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

// The schemes: keygen (with the top cache), fast and redundant signing
// (from the cache), verify; ms per operation.
static void bench_schemes(int iters) {
  uint8_t seed[48], pk[48];
  seed_of(seed, 48, 0);
  pattern(msgbuf, 40, 1);
  double t[4];
  shrincs_key sk;
  t[0] = now();
  for (int i = 0; i < iters; i++) {
    shrincs_keygen(&slh_hash_sha2_opt, seed, 0, 31, &sk, big_cache);
  }
  t[1] = now();
  size_t len = 0;
  for (int i = 0; i < iters; i++) {
    len = shrincs_sign_stateless(&slh_hash_sha2_opt, &sk, msgbuf, 32, NULL, 0,
                                 NULL, big_cache, SLH_SIGN_FAST, sig);
  }
  t[2] = now();
  for (int i = 0; i < iters; i++) {
    shrincs_sign_stateless(&slh_hash_sha2_opt, &sk, msgbuf, 32, NULL, 0, NULL,
                           big_cache, SLH_SIGN_REDUNDANT, sig);
  }
  t[3] = now();
  shrincs_pubkey(&sk, pk);
  bool ok =
      shrincs_verify(&slh_hash_sha2_opt, pk, msgbuf, 32, NULL, 0, sig, len);
  printf("C shrincs  keygen %8.2f ms  sign %8.2f ms  redundant %8.2f ms%s\n",
         (t[1] - t[0]) * 1e3 / iters, (t[2] - t[1]) * 1e3 / iters,
         (t[3] - t[2]) * 1e3 / iters, ok ? "" : "  FAILED");
  slh_key key;
  t[0] = now();
  for (int i = 0; i < iters; i++) {
    bonsai_keygen(seed, seed + 40 - 20, BONSAI_REGULAR, &key, big_cache);
  }
  t[1] = now();
  for (int i = 0; i < iters; i++) {
    len = bonsai_sign(BONSAI_REGULAR, &key, msgbuf, 32, NULL, 0, big_cache,
                      SLH_SIGN_FAST, sig);
  }
  t[2] = now();
  for (int i = 0; i < iters; i++) {
    bonsai_sign(BONSAI_REGULAR, &key, msgbuf, 32, NULL, 0, big_cache,
                SLH_SIGN_REDUNDANT, sig);
  }
  t[3] = now();
  bonsai_pubkey(&key, pk);
  ok = bonsai_verify(pk, 40, msgbuf, 32, NULL, 0, sig, len);
  printf("C bonsai   keygen %8.2f ms  sign %8.2f ms  redundant %8.2f ms%s\n",
         (t[1] - t[0]) * 1e3 / iters, (t[2] - t[1]) * 1e3 / iters,
         (t[3] - t[2]) * 1e3 / iters, ok ? "" : "  FAILED");
  for (int e = 0; e < 2; e++) {
    size_t ml = e ? 32 : 40;
    t[0] = now();
    for (int i = 0; i < iters; i++) {
      if (e) {
        leansphincs128_keygen(seed, 32, &key, big_cache);
      } else {
        leansphincs160_keygen(seed, 32, &key, big_cache);
      }
    }
    t[1] = now();
    for (int i = 0; i < iters; i++) {
      len = e ? leansphincs128_sign(&key, msgbuf, ml, big_cache, SLH_SIGN_FAST,
                                    sig)
              : leansphincs160_sign(&key, msgbuf, ml, big_cache, SLH_SIGN_FAST,
                                    sig);
    }
    t[2] = now();
    for (int i = 0; i < iters; i++) {
      if (e) {
        leansphincs128_sign(&key, msgbuf, ml, big_cache, SLH_SIGN_REDUNDANT,
                            sig);
      } else {
        leansphincs160_sign(&key, msgbuf, ml, big_cache, SLH_SIGN_REDUNDANT,
                            sig);
      }
    }
    t[3] = now();
    printf("C %s keygen %8.2f ms  sign %8.2f ms  redundant %8.2f ms%s\n",
           e ? "leansphincs128" : "leansphincs160", (t[1] - t[0]) * 1e3 / iters,
           (t[2] - t[1]) * 1e3 / iters, (t[3] - t[2]) * 1e3 / iters,
           len ? "" : "  FAILED");
  }
}

void slh_test_admit(const slh_params *p);

int main(int argc, char **argv) {
  // The small sets are the test's own: admitted (slh_params.c, test builds
  // only; hardening.md H24).
  for (size_t i = 0; i < sizeof(sets) / sizeof(sets[0]); i++) {
    slh_test_admit(&sets[i]);
  }
  if (argc > 1 && strcmp(argv[1], "prof") == 0) {
    // One keygen and one signature (instruction counts under callgrind).
    uint8_t seed[48];
    memset(seed, 3, sizeof(seed));
    slh_key key;
    slh_keygen(&slh_params_128s, &slh_hash_sha2_opt, &key, seed, NULL);
    memset(msgbuf, 0x42, 32);
    if (argc > 2) {  // redundant
      return slh_sign_checked(&slh_params_128s, &slh_hash_sha2_opt,
                              SLH_SIGN_REDUNDANT, &key, msgbuf, 32, key.pk_seed,
                              NULL, sig) == 0;
    }
    return slh_sign(&slh_params_128s, &slh_hash_sha2_opt, &key, msgbuf, 32,
                    key.pk_seed, NULL, sig) == 0;
  }
#if SLH_HAVE_128F
  if (argc > 1 && strcmp(argv[1], "128f") == 0) {
    set_128f();
    return 0;
  }
#endif
#if SLH_HASH_BLAKE2S
  if (argc > 1 && strcmp(argv[1], "blake2s") == 0) {
    set_blake2s();
    return 0;
  }
#endif
  if (argc > 1 && strcmp(argv[1], "bench") == 0) {
    int iters = argc > 2 ? atoi(argv[2]) : 5;
    pattern(msgbuf, 32, 0);
    bench(&slh_hash_sha2_opt, iters);
    bench(&slh_hash_sha2_small, iters);
    bench(&slh_hash_sha2, iters);
    bench_schemes(iters);
    return 0;
  }
  printf(
      "# rust_xcheck.c: KEY set backend seed# pk_seed pk_root sha256(cache)\n");
  printf(
      "# SIG set backend seed# msg_len salt rand cache sig_len sha256(sig)\n");
  printf("# VALID set 0|1 fits_sha2 fits_shake\n");
  // params_valid and backend_fits.
  const slh_params *named[] = {&slh_params_128s, &slh_params_shrincs,
                               &slh_params_leansphincs160};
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
  run_set(&slh_params_128s, 2, m128s, 4, 1, 3);
  static const msg_case mshr[] = {{33, 4, false, true}, {0, 5, true, false}};
  run_set(&slh_params_shrincs, 1, mshr, 2, 1, 3);
  static const msg_case mtiny[] = {
      {0, 0, false, false},
      {1, 1, true, true},
      {64, 2, false, true},
      {1000, 3, true, false},
  };
  for (size_t i = 0; i < sizeof(sets) / sizeof(sets[0]); i++) {
    run_set(&sets[i], 3, mtiny, 4, 4, set_families[i]);
  }
  schemes();
  return 0;
}
