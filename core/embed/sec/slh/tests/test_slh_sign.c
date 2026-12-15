// Host test of slh_sign: SLH-DSA-SHA2-128s against the vendored
// sphincsplus byte for byte, then sign / verify / tamper for every
// parameter set with every backend (the HASH peripheral on a mock).

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include <sec/slh_sign.h>

#include "slh_hw_mock.h"

void ref_slh_sign(unsigned char *pk, unsigned char *sig,
                  const unsigned char *seed, const unsigned char *optrand,
                  const unsigned char *m, size_t mlen);

// Fault injection: the Keccak backend behind a wrapper that flips one bit
// of the output of hash call number g_fault_at. Keccak's message hashing
// does not depend on the backend's identity, so without a fault the
// wrapper signs exactly as Keccak does.
static uint64_t g_calls, g_fault_at = UINT64_MAX;
static void fault(uint8_t *out) {
  if (g_calls++ == g_fault_at) out[0] ^= 1;
}
static void f_seed(slh_hash_ctx *hc) { slh_hash_keccak.seed(hc); }
static void f_thash(const slh_hash_ctx *hc, uint8_t *out, const slh_adrs *a,
                    const uint8_t *in, size_t inlen) {
  slh_hash_keccak.thash(hc, out, a, in, inlen);
  fault(out);
}
static void f_t_begin(slh_stream *st, const slh_hash_ctx *hc,
                      const slh_adrs *a) {
  slh_hash_keccak.t_begin(st, hc, a);
}
static void f_t_absorb(slh_stream *st, const uint8_t *in, size_t inlen) {
  slh_hash_keccak.t_absorb(st, in, inlen);
}
static void f_t_finish(slh_stream *st, uint8_t *out) {
  slh_hash_keccak.t_finish(st, out);
  fault(out);
}
static slh_hash_vt fault_vt = {
    .name = "keccak-fault",
    .seed = f_seed,
    .thash = f_thash,
    .t_begin = f_t_begin,
    .t_absorb = f_t_absorb,
    .t_finish = f_t_finish,
};

// One fault per signature at fractions of the hash calls of one pass:
// the fast path releases a faulty signature that, off the signing path,
// still verifies; the redundant path releases nothing.
static int fault_test(void) {
  int failed = 0;
  const slh_params *p = &slh_params_128s;
  fault_vt.adrs_layout = slh_hash_keccak.adrs_layout;
  uint8_t seed[3 * SLH_MAX_N];
  for (int i = 0; i < 3 * SLH_MAX_N; i++) seed[i] = (uint8_t)(i * 13 + 5);
  const uint8_t msg[] = "SPHINCS-family benchmark message";
  static uint8_t good[17408], sig[17408];
  slh_key key;
  slh_keygen(p, &fault_vt, &key, seed, NULL);
  g_calls = 0;
  g_fault_at = UINT64_MAX;
  size_t len = slh_sign(p, &fault_vt, &key, msg, sizeof(msg), seed, NULL, good);
  uint64_t calls = g_calls;
  g_calls = 0;
  slh_sign_checked(p, &fault_vt, NULL, SLH_SIGN_ROOTS, &key, msg, sizeof(msg),
                   seed, NULL, NULL, sig);
  uint64_t roots_calls = g_calls;
  static const unsigned permille[] = {20, 120, 300, 500, 700, 860, 950};
  for (size_t i = 0; i < sizeof(permille) / sizeof(*permille); i++) {
    uint64_t at = calls * permille[i] / 1000;
    g_calls = 0;
    g_fault_at = at;
    size_t l = slh_sign(p, &fault_vt, &key, msg, sizeof(msg), seed, NULL, sig);
    bool differs = l != len || memcmp(sig, good, len) != 0;
    g_fault_at = UINT64_MAX;
    bool verifies = slh_verify(p, &fault_vt, key.pk_seed, key.pk_root, msg,
                               sizeof(msg), sig, l);
    bool released[2];
    for (int pass = 0; pass < 2; pass++) {
      g_calls = 0;
      g_fault_at = at + (uint64_t)pass * calls;
      memset(sig, 0xaa, sizeof(sig));
      size_t r = slh_sign_checked(p, &fault_vt, NULL, SLH_SIGN_REDUNDANT, &key,
                                  msg, sizeof(msg), seed, NULL, NULL, sig);
      bool zeroed = true;
      for (size_t j = 0; j < len; j++) zeroed &= sig[j] == 0;
      released[pass] = r != 0 || !zeroed;
    }
    // Per root: a fault anywhere in the per-root run, second builds and
    // verification included, releases nothing but the plain signature.
    g_calls = 0;
    g_fault_at = roots_calls * permille[i] / 1000;
    memset(sig, 0xaa, sizeof(sig));
    size_t r = slh_sign_checked(p, &fault_vt, NULL, SLH_SIGN_ROOTS, &key, msg,
                                sizeof(msg), seed, NULL, NULL, sig);
    bool roots_bad = r != 0 && memcmp(sig, good, len) != 0;
    g_fault_at = UINT64_MAX;
    bool ok = differs && !released[0] && !released[1] && !roots_bad;
    printf(
        "fault at call %8llu of %llu (%4.1f%%): fast %s, %s; redundant: "
        "pass 1 %s, pass 2 %s; per root %s  %s\n",
        (unsigned long long)at, (unsigned long long)calls, permille[i] / 10.0,
        differs ? "faulty" : "UNCHANGED",
        verifies ? "verifies" : "does not verify",
        released[0] ? "RELEASED" : "caught",
        released[1] ? "RELEASED" : "caught",
        roots_bad ? "RELEASED" : (r == 0 ? "caught" : "no effect"),
        ok ? "ok" : "FAIL");
    failed += !ok;
  }
  return failed;
}

// The below-top cache (slh_sub_cache) backed by a plain table, one entry
// per top leaf.
typedef struct {
  uint8_t **entry;  // leaves || top signature, or NULL
  size_t leaves_bytes, sig_bytes;
} sub_store;

static bool store_get(void *ctx, uint32_t top_leaf, const uint8_t **leaves,
                      const uint8_t **top_sig) {
  sub_store *st = ctx;
  if (st->entry[top_leaf] == NULL) return false;
  *leaves = st->entry[top_leaf];
  *top_sig = st->entry[top_leaf] + st->leaves_bytes;
  return true;
}

static void store_put(void *ctx, uint32_t top_leaf, const uint8_t *leaves,
                      const uint8_t *top_sig) {
  sub_store *st = ctx;
  free(st->entry[top_leaf]);
  st->entry[top_leaf] = malloc(st->leaves_bytes + st->sig_bytes);
  memcpy(st->entry[top_leaf], leaves, st->leaves_bytes);
  memcpy(st->entry[top_leaf] + st->leaves_bytes, top_sig, st->sig_bytes);
}

// Signatures with the cache equal those without it; a per-root signature
// fills an entry, later ones hit it; a corrupted or swapped entry is
// refused and refilled.
static int sub_cache_test(const char *name, const slh_hash_vt *vt) {
  const slh_params *p = NULL;
  for (size_t i = 0; i < slh_params_count; i++) {
    if (strcmp(slh_params_all[i]->name, name) == 0) p = slh_params_all[i];
  }
  uint8_t seed[3 * SLH_MAX_N], opt[SLH_MAX_N];
  for (int i = 0; i < 3 * SLH_MAX_N; i++) seed[i] = (uint8_t)(i * 13 + 5);
  memcpy(opt, seed + 7, SLH_MAX_N);
  const uint8_t msg[] = "SPHINCS-family benchmark message";
  static uint8_t ref[17408], sig[17408];
  uint8_t *top = malloc(slh_top_cache_bytes(p));
  slh_key key;
  slh_keygen(p, vt, &key, seed, top);
  size_t tops = slh_top_cache_bytes(p) / p->n;
  sub_store st = {calloc(tops, sizeof(uint8_t *)),
                  slh_sub_cache_leaves_bytes(p), slh_sub_cache_sig_bytes(p)};
  uint8_t *fl = malloc(st.leaves_bytes), *fs = malloc(st.sig_bytes);
  slh_sub_cache sub = {store_get, store_put, &st, fl, fs, false, false};
  bool ok = true;
  int hits = 0;
  for (int m = 0; m < 3; m++) {
    opt[0] = (uint8_t)m;
    size_t len = slh_sign(p, vt, &key, msg, sizeof(msg), opt, top, ref);
    // Fill (per-root), then hit with the fast path and with per-root.
    static const slh_sign_mode modes[] = {SLH_SIGN_ROOTS, SLH_SIGN_FAST,
                                          SLH_SIGN_ROOTS, SLH_SIGN_REDUNDANT};
    for (int k = 0; k < 4; k++) {
      size_t l = slh_sign_checked(p, vt, NULL, modes[k], &key, msg, sizeof(msg),
                                  opt, top, &sub, sig);
      ok &= l == len && memcmp(sig, ref, len) == 0 && sub.hit == (k > 0) &&
            !sub.rejected;
      hits += sub.hit;
    }
  }
  // Corrupt one stored leaf, then swap in another entry's signature: both
  // are refused, nothing is released; dropping the entry refills it.
  opt[0] = 0;
  size_t len = slh_sign(p, vt, &key, msg, sizeof(msg), opt, top, ref);
  bool refused = true;
  for (int attack = 0; attack < 2; attack++) {
    for (uint32_t i = 0; i < tops; i++) {
      if (st.entry[i] == NULL) continue;
      if (attack == 0) {
        st.entry[i][0] ^= 1;
      } else {
        uint32_t other = (i + 1) % tops;
        while (st.entry[other] == NULL) other = (other + 1) % tops;
        if (other != i) {
          memcpy(st.entry[i] + st.leaves_bytes,
                 st.entry[other] + st.leaves_bytes, st.sig_bytes);
        } else {
          st.entry[i][st.leaves_bytes + 5] ^= 1;
        }
      }
    }
    for (int m = 0; m < 3; m++) {
      opt[0] = (uint8_t)m;
      memset(sig, 0xaa, sizeof(sig));
      size_t l = slh_sign_checked(p, vt, NULL, SLH_SIGN_FAST, &key, msg,
                                  sizeof(msg), opt, top, &sub, sig);
      refused &= l == 0 && sub.rejected;
    }
    for (uint32_t i = 0; i < tops; i++) {
      free(st.entry[i]);
      st.entry[i] = NULL;
    }
    for (int m = 0; m < 3; m++) {
      opt[0] = (uint8_t)m;
      slh_sign_checked(p, vt, NULL, SLH_SIGN_ROOTS, &key, msg, sizeof(msg), opt,
                       top, &sub, sig);
    }
  }
  opt[0] = 0;
  size_t l = slh_sign_checked(p, vt, NULL, SLH_SIGN_FAST, &key, msg,
                              sizeof(msg), opt, top, &sub, sig);
  bool refilled = sub.hit && l == len && memcmp(sig, ref, len) == 0;
  printf(
      "%-8s %-11s below-top cache: identical signatures %s, %d hits, "
      "corrupted and swapped entries refused %s, refilled %s  %s\n",
      p->name, vt->name, ok ? "yes" : "NO", hits, refused ? "yes" : "NO",
      refilled ? "yes" : "NO", ok && refused && refilled ? "ok" : "FAIL");
  for (uint32_t i = 0; i < tops; i++) free(st.entry[i]);
  free(st.entry);
  free(fl);
  free(fs);
  free(top);
  return !(ok && refused && refilled);
}

static double now(void) {
  struct timespec t;
  clock_gettime(CLOCK_MONOTONIC, &t);
  return t.tv_sec + t.tv_nsec * 1e-9;
}

int main(int argc, char **argv) {
  int failed = 0;
  uint8_t seed[3 * SLH_MAX_N], opt[SLH_MAX_N];
  for (int i = 0; i < 3 * SLH_MAX_N; i++) seed[i] = (uint8_t)(i * 13 + 5);
  const uint8_t msg[] = "SPHINCS-family benchmark message";
  static uint8_t sig[17408], ref_sig[17408];

  // Parameter validity: every real set passes; sets the core does not
  // implement are refused by keygen, signing and verification.
  {
    bool ok = true;
    for (size_t i = 0; i < slh_params_count; i++) {
      ok &= slh_params_valid(slh_params_all[i]);
    }
    slh_params bad[8];
    for (int i = 0; i < 8; i++) bad[i] = slh_params_128s;
    bad[0].wots.w = 32;              // digit width other than 2, 3 or 4 bits
    bad[1].n = 40;                   // larger than SLH_MAX_N
    bad[2].d = 23;                   // more layers than SLH_MAX_D
    bad[3].height[0] = 25;           // taller than SLH_MAX_TREE_H
    bad[4].wots.len = 34;            // not the FIPS 205 chain count
    bad[5].live[2] = 10;             // kept height above the layer height
    bad[6].wotsc_sum = 35 * 15 + 1;  // WOTS+C sum no encoding reaches
    bad[7].k = 0;
    for (int i = 0; i < 8; i++) {
      slh_key key;
      bool refused = !slh_params_valid(&bad[i]) &&
                     !slh_keygen(&bad[i], &slh_hash_sha2, &key, seed, NULL);
      key = (slh_key){0};
      refused &= slh_sign(&bad[i], &slh_hash_sha2, &key, msg, sizeof(msg),
                          key.pk_seed, NULL, sig) == 0;
      refused &= slh_sign_checked(&bad[i], &slh_hash_sha2, NULL,
                                  SLH_SIGN_VERIFIED, &key, msg, sizeof(msg),
                                  key.pk_seed, NULL, NULL, sig) == 0;
      refused &= !slh_verify(&bad[i], &slh_hash_sha2, key.pk_seed, key.pk_root,
                             msg, sizeof(msg), sig, 7856);
      ok &= refused;
    }
    printf("parameter validity: real sets accepted, 8 invalid refused: %s\n",
           ok ? "ok" : "FAIL");
    failed += !ok;
  }

  // w = 4 (2-bit digits), which no core set here uses: WOTS+C with 64
  // chains, every backend signing the same bytes, verified, tampering
  // refused.
  {
    slh_params w4 = {
        .name = "w4c",
        .n = 16,
        .d = 2,
        .height = {5, 5},
        .live = {5, 5},
        .wots = {64, 4, 0},
        .wotsc_sum = 96,
        .fts = SLH_FTS_FORS,
        .k = 10,
        .a = 6,
    };
    const slh_hash_vt *w4vt[] = {&slh_hash_sha2, &slh_hash_sha2_hw_opt5,
                                 &slh_hash_sha2_opt, &slh_hash_sha2_hw_ctx,
                                 &slh_hash_shake};
    bool ok = slh_params_valid(&w4);
    size_t len0 = 0;
    for (size_t b = 0; b < 5 && ok; b++) {
      slh_key key;
      ok &= slh_keygen(&w4, w4vt[b], &key, seed, NULL);
      size_t len = slh_sign(&w4, w4vt[b], &key, msg, sizeof(msg), key.pk_seed,
                            NULL, sig);
      ok &= len == slh_sig_bytes(&w4) &&
            slh_verify(&w4, w4vt[b], key.pk_seed, key.pk_root, msg, sizeof(msg),
                       sig, len);
      sig[len / 2] ^= 1;
      ok &= !slh_verify(&w4, w4vt[b], key.pk_seed, key.pk_root, msg,
                        sizeof(msg), sig, len);
      sig[len / 2] ^= 1;
      // Backends of one family sign the same bytes.
      if (b == 0) {
        memcpy(ref_sig, sig, len);
        len0 = len;
      } else if (b < 4) {
        ok &= len == len0 && memcmp(sig, ref_sig, len) == 0;
      }
    }
    printf("w = 4 (64 chains, WOTS+C) on five backends: %s\n",
           ok ? "ok" : "FAIL");
    failed += !ok;
  }

  // FIPS 205 vs sphincsplus, deterministic (opt_rand = PK.seed).
  const slh_hash_vt *fips[] = {&slh_hash_sha2,         &slh_hash_sha2_opt,
                               &slh_hash_sha2_hw,      &slh_hash_sha2_hw_opt,
                               &slh_hash_sha2_hw_opt5, &slh_hash_sha2_hw_ctx};
  for (int b = 0; b < 6; b++) {
    const slh_params *p = &slh_params_128s;
    slh_key key;
    uint8_t ref_pk[32];
    slh_keygen(p, fips[b], &key, seed, NULL);
    ref_slh_sign(ref_pk, ref_sig, seed, seed + 32, msg, sizeof(msg));
    size_t len =
        slh_sign(p, fips[b], &key, msg, sizeof(msg), seed + 32, NULL, sig);
    bool same = len == 7856 && memcmp(ref_pk + 16, key.pk_root, 16) == 0 &&
                memcmp(sig, ref_sig, len) == 0;
    printf("%-8s 128s vs sphincsplus: %s\n", fips[b]->name,
           same ? "identical" : "DIFFERENT");
    failed += !same;
  }

  const slh_hash_vt *vts[] = {
      &slh_hash_sha2,         &slh_hash_sha2_opt,     &slh_hash_shake,
      &slh_hash_keccak,       &slh_hash_sha2_hw,      &slh_hash_sha2_hw_opt,
      &slh_hash_sha2_hw_opt2, &slh_hash_sha2_hw_opt3, &slh_hash_sha2_hw_opt4,
      &slh_hash_sha2_hw_opt5, &slh_hash_sha2_hw_ctx,  &slh_hash_blake2};
  const char *only = argc > 1 ? argv[1] : NULL;
  for (size_t i = 0; i < slh_params_count; i++) {
    const slh_params *p = slh_params_all[i];
    if (only && strcmp(only, p->name) != 0) continue;
    uint8_t *cache = malloc(slh_top_cache_bytes(p));
    for (size_t b = 0; b < sizeof(vts) / sizeof(vts[0]); b++) {
      slh_key key;
      memcpy(opt, seed + 7, p->n);
      double t0 = now();
      slh_keygen(p, vts[b], &key, seed, cache);
      double t1 = now();
      size_t len = slh_sign(p, vts[b], &key, msg, sizeof(msg), opt, cache, sig);
      double t2 = now();
      bool ok = len == slh_sig_bytes(p) &&
                slh_verify(p, vts[b], key.pk_seed, key.pk_root, msg,
                           sizeof(msg), sig, len);
      double t3 = now();
      // The same signature in steps: with the top cache on every backend,
      // without it on one; progress ends at the total after k + d steps.
      if (p->fts == SLH_FTS_FORS) {
        static uint8_t step_sig[17408];
        bool cached_too = vts[b] == &slh_hash_sha2_opt;
        for (int pass = 0; pass < (cached_too ? 2 : 1); pass++) {
          slh_sign_session st;
          memset(step_sig, 0xAA, sizeof(step_sig));
          bool sok = slh_sign_begin(&st, p, vts[b], &key, msg, sizeof(msg), opt,
                                    pass == 0 ? cache : NULL, step_sig);
          uint32_t last = 0, steps = 0, total = st.total;
          int r = sok ? 1 : -1;
          while (r == 1) {
            r = slh_sign_step(&st);
            steps++;
            sok &= st.done > last || r == -1;
            last = st.done;
          }
          sok &= r == 0 && steps == p->k + p->d && last == total;
          size_t slen = slh_sign_finish(&st);
          sok &= slen == len && memcmp(step_sig, sig, len) == 0;
          printf("%-8s %-8s stepped (%s top cache): %u steps, %s\n", p->name,
                 vts[b]->name, pass == 0 ? "with" : "without", steps,
                 sok ? "same signature" : "FAIL");
          failed += !sok;
        }
      }
      sig[len / 2] ^= 1;
      bool tampered = slh_verify(p, vts[b], key.pk_seed, key.pk_root, msg,
                                 sizeof(msg), sig, len);
      printf(
          "%-8s %-8s sig %5zu B  keygen %6.2f s  sign %6.2f s  verify "
          "%5.3f s  %s\n",
          p->name, vts[b]->name, len, t1 - t0, t2 - t1, t3 - t2,
          ok && !tampered ? "ok" : "FAIL");
      failed += !ok || tampered;
    }
    free(cache);
  }
  // Steps: PORS+FP refused; an aborted session is zeroed and refuses to
  // continue.
  {
    slh_key key;
    slh_sign_session st;
    bool ok = true;
#if SLH_HAVE_DRAFTS
    slh_keygen(&slh_params_shrimps, &slh_hash_sha2, &key, seed, NULL);
    ok &= !slh_sign_begin(&st, &slh_params_shrimps, &slh_hash_sha2, &key, msg,
                          sizeof(msg), key.pk_seed, NULL, sig);
#endif
    slh_keygen(&slh_params_128s, &slh_hash_sha2, &key, seed, NULL);
    ok &= slh_sign_begin(&st, &slh_params_128s, &slh_hash_sha2, &key, msg,
                         sizeof(msg), key.pk_seed, NULL, sig);
    ok &= slh_sign_step(&st) == 1;
    slh_sign_abort(&st);
    static const slh_sign_session zero;
    ok &= memcmp(&st, &zero, sizeof(st)) == 0;
    ok &= slh_sign_step(&st) == -1 && slh_sign_finish(&st) == 0;
    printf("stepped signing: PORS+FP refused, abort zeroes: %s\n",
           ok ? "ok" : "FAIL");
    failed += !ok;
  }
  // Every mode, and redundancy over two implementations of one function,
  // releases the plain signature.
  const slh_hash_vt *pairs[][2] = {
      {&slh_hash_sha2_opt, &slh_hash_sha2},
      {&slh_hash_sha2_hw, &slh_hash_sha2},
      {&slh_hash_sha2_hw_opt, &slh_hash_sha2_hw},
      {&slh_hash_sha2_hw_opt2, &slh_hash_sha2_hw_opt},
      {&slh_hash_sha2_hw_opt3, &slh_hash_sha2_hw_opt},
      {&slh_hash_sha2_hw_opt4, &slh_hash_sha2_hw_opt},
      {&slh_hash_sha2_hw_opt5, &slh_hash_sha2_hw_opt},
      {&slh_hash_sha2_hw_ctx, &slh_hash_sha2_hw_opt},
      {&slh_hash_sha2_hw_ctx, &slh_hash_sha2},
      {&slh_hash_shake, NULL}};
  for (size_t i = 0; i < slh_params_count; i++) {
    const slh_params *p = slh_params_all[i];
    if (only && strcmp(only, p->name) != 0) continue;
    for (size_t b = 0; b < sizeof(pairs) / sizeof(pairs[0]); b++) {
      static uint8_t plain[17408];
      slh_key key;
      memcpy(opt, seed + 7, p->n);
      slh_keygen(p, pairs[b][0], &key, seed, NULL);
      size_t len =
          slh_sign(p, pairs[b][0], &key, msg, sizeof(msg), opt, NULL, plain);
      bool ok = len != 0;
      for (int mode = SLH_SIGN_FAST; mode <= SLH_SIGN_ROOTS; mode++) {
        size_t l = slh_sign_checked(p, pairs[b][0], pairs[b][1], mode, &key,
                                    msg, sizeof(msg), opt, NULL, NULL, sig);
        ok &= l == len && memcmp(sig, plain, len) == 0;
      }
      printf("%-8s %-11s redundant with %-11s %s\n", p->name, pairs[b][0]->name,
             pairs[b][1] ? pairs[b][1]->name : "itself", ok ? "ok" : "FAIL");
      failed += !ok;
    }
  }
  // Pruned signatures verify under the unpruned verifier: the signer grinds
  // R into its kept subtrees and fills the pruned levels with surrogates,
  // so the verifier, which reads full indices, never needs the profile.
  for (size_t i = 0; i < slh_params_count; i++) {
    const slh_params *p = slh_params_all[i];
    if (only && strcmp(only, p->name) != 0) continue;
    slh_params full = *p;
    bool is_pruned = false;
    for (unsigned j = 0; j < p->d; j++) {
      is_pruned |= p->live[j] < p->height[j];
      full.live[j] = p->height[j];
    }
    if (!is_pruned) continue;
    const slh_hash_vt *pv[] = {&slh_hash_sha2_hw_opt, &slh_hash_sha2_hw_ctx,
                               &slh_hash_keccak};
    for (size_t b = 0; b < 3; b++) {
      slh_key key;
      slh_keygen(p, pv[b], &key, seed, NULL);
      bool ok = true;
      for (int m = 0; m < 4; m++) {
        opt[0] = (uint8_t)m;
        size_t len = slh_sign(p, pv[b], &key, msg, sizeof(msg), opt, NULL, sig);
        ok &= len != 0 && slh_verify(&full, pv[b], key.pk_seed, key.pk_root,
                                     msg, sizeof(msg), sig, len);
      }
      slh_key unpruned;
      slh_keygen(&full, pv[b], &unpruned, seed, NULL);
      bool separate = memcmp(unpruned.pk_seed, key.pk_seed, p->n) != 0;
      printf(
          "%-8s %-11s pruned signatures verify unpruned: %s, key separate "
          "from the unpruned profile: %s\n",
          p->name, pv[b]->name, ok ? "yes" : "NO", separate ? "yes" : "NO");
      failed += !ok || !separate;
    }
  }
  if (only == NULL || strcmp(only, "sub") == 0) {
    failed += sub_cache_test("128s", &slh_hash_sha2);
    failed += sub_cache_test("bonsai", &slh_hash_sha2_opt);
    failed += sub_cache_test("lean", &slh_hash_keccak);
    failed += sub_cache_test("shrincs", &slh_hash_sha2_hw_opt);
  }
  if (only == NULL || strcmp(only, "fault") == 0) failed += fault_test();
  // USB guard: masked by default, released after every entry point (a
  // no-op on the host, but its nesting must still unwind).
  bool usb_ok =
      slh_get_usb_policy() == SLH_USB_MASKED && !slh_usb_quiet_active();
  slh_set_usb_policy(SLH_USB_ON);
  usb_ok &= slh_get_usb_policy() == SLH_USB_ON;
  slh_set_usb_policy(SLH_USB_MASKED);
  printf("usb policy default masked, guard released %s\n",
         usb_ok ? "ok" : "FAIL");
  failed += !usb_ok;
  printf("%s\n", failed ? "FAILED" : "all ok");
  return failed != 0;
}
