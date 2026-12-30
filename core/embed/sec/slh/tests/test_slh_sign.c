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
// wrapper signs exactly as Keccak does. In a build with Starknet L1's
// BLAKE2s (SLH_HASH_BLAKE2S) the wrapper is around that backend, with its
// address layout and message hashing: the fault tests on SLH-BLAKE2s.
#if SLH_HASH_BLAKE2S
#define FAULT_BACKEND slh_hash_blake2s
#define FAULT_NAME "blake2s-fault"
#define FAULT_SUITE SLH_SUITE_BLAKE2S
#else
#define FAULT_BACKEND slh_hash_keccak
#define FAULT_NAME "keccak-fault"
#define FAULT_SUITE SLH_SUITE_KECCAK
#endif
// Admits a set of the test's own (slh_params.c, test builds only).
void slh_test_admit(const slh_params *p);
static uint64_t g_calls, g_fault_at = UINT64_MAX, g_fired;
#if SLH_FAULT_STORE
// The simulated persistent store (fault_store_test): what the Optiga
// counter would hold; cases that are not about it start from a wipe.
static uint32_t g_store;
#define STORE_WIPE() (g_store = 0)
#else
#define STORE_WIPE() ((void)0)
#endif
static void fault(uint8_t *out) {
  if (g_calls++ == g_fault_at) {
    out[0] ^= 1;
    g_fired++;
  }
}
static void f_seed(slh_hash_ctx *hc) { FAULT_BACKEND.seed(hc); }
static void f_thash(const slh_hash_ctx *hc, uint8_t *out, const slh_adrs *a,
                    const uint8_t *in, size_t inlen) {
  FAULT_BACKEND.thash(hc, out, a, in, inlen);
  fault(out);
}
static void f_t_begin(slh_stream *st, const slh_hash_ctx *hc,
                      const slh_adrs *a) {
  FAULT_BACKEND.t_begin(st, hc, a);
}
static void f_t_absorb(slh_stream *st, const uint8_t *in, size_t inlen) {
  FAULT_BACKEND.t_absorb(st, in, inlen);
}
static void f_t_finish(slh_stream *st, uint8_t *out) {
  FAULT_BACKEND.t_finish(st, out);
  fault(out);
}
// Admits a backend table built in a test (slh_params.c, test builds only).
void slh_test_admit_backend(const slh_hash_vt *vt);
// The wrapped backend's functions, its family too (hardening.md H33); a
// table built here, admitted in main (slh_test_admit_backend).
static slh_hash_vt fault_vt = {
    .name = FAULT_NAME,
    .suite = FAULT_SUITE,
    .seed = f_seed,
    .thash = f_thash,
    .t_begin = f_t_begin,
    .t_absorb = f_t_absorb,
    .t_finish = f_t_finish,
};

// The set the fault tests sign: SLH-DSA-*-128s, or SLH-DSA-*-128f in a build
// with it (33 FORS trees, so the 64-bit set of trees done; 22 layers).
#if SLH_HAVE_128F
#define FAULT_SET slh_params_128f
#else
#define FAULT_SET slh_params_128s
#endif

// Faults whose output is all-zero or untouched, or the plain signature.
static bool zero_or(const uint8_t *sig, const uint8_t *good, size_t len) {
  bool zero = true, same = memcmp(sig, good, len) == 0;
  for (size_t j = 0; j < len; j++) zero &= sig[j] == 0;
  return zero || same;
}

// Stepped redundant signing with a fault at hash call `at`: whether the
// caller's buffer ever held a byte other than the plain signature's (with
// SLH_REDUNDANT_PER_STEP, checked after every step; otherwise sig is the
// signer's own buffer and only the end counts), and the step result.
static bool stepped_released(const slh_params *p, const slh_key *key,
                             const uint8_t *msg, size_t msg_len,
                             const uint8_t *opt, const uint8_t *good,
                             size_t len, uint64_t at, uint8_t *sig, int *res,
                             unsigned *steps) {
  slh_sign_session st;
  memset(sig, 0, len);
  g_calls = 0;
  g_fault_at = at;
  bool released = false;
  slh_fault_reset();
  STORE_WIPE();
  int r = slh_sign_begin(&st, p, &fault_vt, key, msg, msg_len, opt, NULL, sig,
                         SLH_STEPS_FORS_TREES | SLH_STEPS_REDUNDANT)
              ? 1
              : -1;
  *steps = 0;
  while (r == 1) {
    r = slh_sign_step(&st);
    (*steps)++;
#if SLH_REDUNDANT_PER_STEP
    // What the caller can read between steps.
    for (size_t j = 0; j < len; j++) {
      released |= sig[j] != 0 && sig[j] != good[j];
    }
#endif
  }
  size_t l = slh_sign_finish(&st);
  g_fault_at = UINT64_MAX;
  released |= l != 0 && (l != len || memcmp(sig, good, len) != 0);
  released |= !zero_or(sig, good, len);
  *res = r;
  return released;
}

// One fault per signature at fractions of its hash calls: the fast path
// releases a faulty signature that, off the signing path, still verifies;
// the redundant path (either way, SLH_REDUNDANT_PER_STEP) releases nothing
// but the plain signature, and catches faults on the state a step hands to
// the next.
static int fault_test(void) {
  int failed = 0;
  const slh_params *p = &FAULT_SET;
  printf("fault tests: %s on %s\n", p->name, FAULT_NAME);
  fault_vt.adrs_layout = FAULT_BACKEND.adrs_layout;
  fault_vt.msg_family = FAULT_BACKEND.msg_family;
  uint8_t seed[3 * SLH_MAX_N];
  for (int i = 0; i < 3 * SLH_MAX_N; i++) seed[i] = (uint8_t)(i * 13 + 5);
  const uint8_t msg[] = "SPHINCS-family benchmark message";
  // sig: with the 1,024 bytes after the longest signature (SLH-DSA-*-128f's
  // 17,088) that the control faults below watch.
  static uint8_t good[17408], sig[17408 + 1024];
  slh_key key;
  slh_keygen(p, &fault_vt, &key, seed, NULL);
  g_calls = 0;
  g_fault_at = UINT64_MAX;
  slh_fault_reset();
  STORE_WIPE();
  size_t len = slh_sign(p, &fault_vt, &key, msg, sizeof(msg), seed, NULL, good);
  uint64_t calls = g_calls;
  // A redundant signature without faults: the plain one, in the steps
  // expected; and its hash calls.
  int r;
  unsigned steps;
  bool released = stepped_released(p, &key, msg, sizeof(msg), seed, good, len,
                                   UINT64_MAX, sig, &r, &steps);
  uint64_t rcalls = g_calls;
  unsigned want = SLH_REDUNDANT_PER_STEP ? p->k + p->d : 2 * (p->k + p->d);
  bool ok = !released && r == 0 && steps == want &&
            memcmp(sig, good, len) == 0 && rcalls + 1 >= 2 * calls;  // R once
  printf("redundant (%s): %u steps, %llu hash calls (plain %llu): %s\n",
         SLH_REDUNDANT_PER_STEP ? "per step" : "whole signature", steps,
         (unsigned long long)rcalls, (unsigned long long)calls,
         ok ? "same signature" : "FAIL");
  failed += !ok;
  static const unsigned permille[] = {1,   20,  120, 300, 450, 500,
                                      550, 700, 860, 950, 999};
  for (size_t i = 0; i < sizeof(permille) / sizeof(*permille); i++) {
    uint64_t at = calls * permille[i] / 1000;
    g_calls = 0;
    g_fault_at = at;
    slh_fault_reset();
    STORE_WIPE();
    size_t l = slh_sign(p, &fault_vt, &key, msg, sizeof(msg), seed, NULL, sig);
    bool differs = l != len || memcmp(sig, good, len) != 0;
    g_fault_at = UINT64_MAX;
    bool verifies = slh_verify(p, &fault_vt, key.pk_seed, key.pk_root, msg,
                               sizeof(msg), sig, l);
    // The same fraction of the redundant run's calls, so the fault lands
    // in either pass (per step: in either computation of a unit).
    uint64_t rat = rcalls * permille[i] / 1000;
    bool rel = stepped_released(p, &key, msg, sizeof(msg), seed, good, len, rat,
                                sig, &r, &steps);
    // One call (slh_sign_checked): nothing or the plain signature.
    g_calls = 0;
    g_fault_at = rat;
    memset(sig, 0xaa, len);
    slh_fault_reset();
    STORE_WIPE();
    size_t c = slh_sign_checked(p, &fault_vt, SLH_SIGN_REDUNDANT, &key, msg,
                                sizeof(msg), seed, NULL, sig);
    g_fault_at = UINT64_MAX;
    bool crel = (c != 0 && memcmp(sig, good, len) != 0) ||
                (c == 0 && !zero_or(sig, good, len));
    bool fok = differs && !rel && r == -1 && !crel && c == 0;
    printf(
        "fault at %4.1f%%: fast %s, %s; redundant stepped %s, one call "
        "%s  %s\n",
        permille[i] / 10.0, differs ? "faulty" : "UNCHANGED",
        verifies ? "verifies" : "does not verify",
        rel ? "RELEASED" : (r == -1 ? "caught" : "no effect"),
        crel ? "RELEASED" : (c == 0 ? "caught" : "no effect"),
        fok ? "ok" : "FAIL");
    failed += !fok;
  }
  // A fault on state a step hands to the next, stored once per pass: the
  // digest (FORS leaf indices) after begin, the node the next layer signs
  // after the FORS steps. The other pass keeps its own copy (per step) or
  // derives it again (whole signature), so the passes differ.
  for (int what = 0; what < 2; what++) {
    slh_sign_session st;
    memset(sig, 0, len);
    g_fault_at = UINT64_MAX;
    slh_fault_reset();
    STORE_WIPE();
    r = slh_sign_begin(&st, p, &fault_vt, &key, msg, sizeof(msg), seed, NULL,
                       sig, SLH_STEPS_FORS_TREES | SLH_STEPS_REDUNDANT)
            ? 1
            : -1;
    bool leaked = false;
    for (unsigned s2 = 0; r == 1; s2++) {
      if (what == 0 && s2 == 0) st.a.digest[0] ^= 0x80;
      if (what == 1 && s2 == p->k) st.a.node[0] ^= 0x01;
      r = slh_sign_step(&st);
#if SLH_REDUNDANT_PER_STEP
      for (size_t j = 0; j < len; j++)
        leaked |= sig[j] != 0 && sig[j] != good[j];
#endif
    }
    size_t l = slh_sign_finish(&st);
    bool sok = r == -1 && l == 0 && !leaked && zero_or(sig, good, len);
    printf("redundant: a fault on the stored %s caught: %s\n",
           what == 0 ? "digest" : "signed node", sok ? "ok" : "FAIL");
    failed += !sok;
  }
  // One fault on the control: the session's step not advanced after a
  // layer (a skipped s->step++), or a pass's own unit count moved. Neither
  // may make the passes repeat or skip a unit alike: nothing but the plain
  // signature reaches the caller's buffer, and signing fails.
  for (int what = 0; what < 2; what++) {
    bool ok = true;
    for (unsigned L = 0; L + 1 < p->d; L++) {
      slh_sign_session st;
      memset(sig, 0, len + 1024);
      g_fault_at = UINT64_MAX;
      slh_fault_reset();
      STORE_WIPE();
      r = slh_sign_begin(&st, p, &fault_vt, &key, msg, sizeof(msg), seed, NULL,
                         sig, SLH_STEPS_FORS_TREES | SLH_STEPS_REDUNDANT)
              ? 1
              : -1;
      bool leaked = false;
      for (unsigned s2 = 0; r == 1; s2++) {
        r = slh_sign_step(&st);
        if (r == 1 && s2 == p->k + L) {
          if (what == 0) st.step--;
          if (what == 1) st.a.unit--;
        }
#if SLH_REDUNDANT_PER_STEP
        for (size_t j = 0; j < len + 1024; j++) {
          leaked |= sig[j] != 0 && (j >= len || sig[j] != good[j]);
        }
#endif
      }
      size_t l = slh_sign_finish(&st);
      for (size_t j = 0; j < len + 1024; j++) {
        leaked |= sig[j] != 0 && (j >= len || sig[j] != good[j]);
      }
      ok &= r == -1 && l == 0 && !leaked;
    }
    printf("redundant: a fault on the %s caught: %s\n",
           what == 0 ? "step count (a layer again)" : "pass's unit count",
           ok ? "ok" : "FAIL");
    failed += !ok;
  }
  return failed;
}

// Two faults: the hash wrapper corrupts one output (in the first
// computation), and a test hook skips the second computation (bit 1) or
// the verdict (bit 2), or both. What reaches the caller is classified per
// unit: the plain bytes, noise (most bytes differ: infected), or a leak
// (few bytes differ: a faulty computation's structured output, what an
// attacker wants). With the hardening's poison, counts and infection no
// leak may occur; without them the test reports what leaks.
extern uint32_t slh_test_skip, slh_test_hits;

#if !SLH_REDUNDANT_PER_STEP
// Units of a signature in order: R, k FORS trees, d layers.
static size_t unit_len(const slh_params *p, unsigned u) {
  if (u == 0) return p->n;
  if (u <= p->k) return (size_t)(p->a + 1) * p->n;
  unsigned j = u - 1 - p->k;
  size_t w = (size_t)p->wots.len * p->n + (p->wotsc_sum ? 4 : 0);
  return w + (size_t)p->height[j] * p->n;
}

// 0: plain or zero, 1: noise, 2: leak.
static int classify(const slh_params *p, const uint8_t *got,
                    const uint8_t *good) {
  int worst = 0;
  size_t off = 0;
  for (unsigned u = 0; u < 1u + p->k + p->d; off += unit_len(p, u), u++) {
    size_t len = unit_len(p, u), diff = 0, zero = 0;
    for (size_t i = 0; i < len; i++) {
      diff += got[off + i] != good[off + i];
      zero += got[off + i] == 0;
    }
    if (diff == 0 || zero == len) continue;
    int c = diff * 10 >= len * 8 ? 1 : 2;
    if (c > worst) worst = c;
  }
  return worst;
}
#endif

#if SLH_REDUNDANT_PER_STEP
// Per step: 2 if a part released equals a faulty computation's bytes (the
// signer recorded both versions of every part they differed on), 1 if
// anything else differs from the good signature (noise), 0 if nothing.
static int classify_parts(const slh_params *p, const uint8_t *got,
                          const uint8_t *good) {
  int worst = 0;
  for (uint32_t t = 0; t < slh_test_nparts; t++) {
    const slh_test_part *r = &slh_test_parts[t];
    const uint8_t *g = got + r->off, *ok = good + r->off;
    bool a_faulty = memcmp(r->a, ok, r->len) != 0;
    bool b_faulty = memcmp(r->b, ok, r->len) != 0;
    if ((a_faulty && memcmp(g, r->a, r->len) == 0) ||
        (b_faulty && memcmp(g, r->b, r->len) == 0)) {
      worst = 2;
    }
  }
  if (worst == 0) {
    size_t len = slh_sig_bytes(p);
    for (size_t i = 0; i < len; i++) {
      if (got[i] != 0 && got[i] != good[i]) {
        worst = 1;
        break;
      }
    }
  }
  return worst;
}
#define classify(p, got, good) classify_parts(p, got, good)
#endif

static int two_fault_test(void) {
  int failed = 0;
  const slh_params *p = &FAULT_SET;
  fault_vt.adrs_layout = FAULT_BACKEND.adrs_layout;
  fault_vt.msg_family = FAULT_BACKEND.msg_family;
  uint8_t seed[3 * SLH_MAX_N];
  for (int i = 0; i < 3 * SLH_MAX_N; i++) seed[i] = (uint8_t)(i * 13 + 5);
  const uint8_t msg[] = "SPHINCS-family benchmark message";
  static uint8_t good[17408], sig[17408];
  slh_key key;
  slh_keygen(p, &fault_vt, &key, seed, NULL);
  g_calls = 0;
  g_fault_at = UINT64_MAX;
  slh_fault_reset();
  STORE_WIPE();
  size_t len = slh_sign(p, &fault_vt, &key, msg, sizeof(msg), seed, NULL, good);
  uint64_t calls = g_calls;
  static const struct {
    uint32_t skip;
    const char *what;
    bool second;  // the hash fault in the second pass, not the first
  } modes[] = {
      {1, "skip the second computation", false},
      {2, "skip the verdict", false},
      {3, "skip both", false},
      // The per-root recomputation: the second pass's unit is the one
      // released, so a faulty one with the verdict (and the copy check)
      // skipped must leave as noise: the infection.
      {2, "skip the verdict, the fault in the second pass", true},
      {3, "skip both, the fault in the second pass", true},
      // The per-root recomputation, the fault in the second pass. Skip 4:
      // the three digests of a unit left uncomputed keep their patterns,
      // which agree with nothing. Skip 16: the update of the unit's bytes
      // skipped in all three, so each is over the unit's index alone and
      // they agree; the count of bytes absorbed does not. Either way the
      // second pass is refused whatever it computed.
      {4, "no digest of a unit computed, the fault in the second pass", true},
      {16, "the unit's bytes hashed in no digest, the fault in the second pass",
       true},
  };
  static const unsigned permille[] = {50, 300, 700, 950};
  for (size_t mi = 0; mi < sizeof(modes) / sizeof(*modes); mi++) {
    uint32_t skip = modes[mi].skip;
    if (modes[mi].second && !SLH_WHOLE_UNIT_CHECK) continue;
    int worst = 0, caught = 0;
    slh_test_hits = 0;
    for (size_t i = 0; i < sizeof(permille) / sizeof(*permille); i++) {
      slh_fault_reset();
      STORE_WIPE();
      slh_sign_session st;
      memset(sig, 0, len);
      g_calls = 0;
      // In the first computation: per step, half the run's calls are A's
      // (B skipped or not); whole signature, the first pass's.
      g_fault_at = (modes[mi].second ? calls : 0) + calls * permille[i] / 1000;
      slh_test_skip = skip;
#if SLH_REDUNDANT_PER_STEP
      slh_test_nparts = 0;
#endif
      int r =
          slh_sign_begin(&st, p, &fault_vt, &key, msg, sizeof(msg), seed, NULL,
                         sig, SLH_STEPS_FORS_TREES | SLH_STEPS_REDUNDANT)
              ? 1
              : -1;
      int seen = 0;
      while (r == 1) {
        r = slh_sign_step(&st);
#if SLH_REDUNDANT_PER_STEP || SLH_WHOLE_UNIT_CHECK
        int c = classify(p, sig, good);  // the caller's buffer, every step
        if (c > seen) seen = c;
#endif
      }
      size_t l = slh_sign_finish(&st);
      slh_test_skip = 0;
      g_fault_at = UINT64_MAX;
      if (l != 0) {
        int c = classify(p, sig, good);  // released
        if (c > seen) seen = c;
      }
      caught += r == -1 && l == 0;
      if (seen > worst) worst = seen;
    }
    bool ok = !(SLH_HARDEN_POISON && SLH_HARDEN_COUNTS && SLH_HARDEN_INFECT) ||
              worst < 2;
    if (skip > 3) ok = worst == 0 && caught == 4;
    // The hooks acted: the second fault was injected.
    bool hit = (slh_test_hits & skip) == skip;
    ok = ok && hit;
    printf("two faults (%s, %s): %s; %d of 4 caught  %s\n",
           SLH_REDUNDANT_PER_STEP ? "per step"
           : SLH_WHOLE_UNIT_CHECK ? "whole signature, per unit"
                                  : "whole signature",
           modes[mi].what,
           worst == 2 ? "LEAKS a faulty output"
                      : (worst == 1 ? "noise released" : "nothing released"),
           caught, hit ? (ok ? "ok" : "FAIL") : "FAIL (hook did not act)");
    failed += !ok;
  }
  // The detections count, and the limit stops signing.
  slh_fault_reset();
  STORE_WIPE();
  bool ok = true;
  for (unsigned i = 0; i < SLH_FAULT_LIMIT; i++) {
    g_calls = 0;
    g_fault_at = calls / 2;
    size_t fl = slh_sign_checked(p, &fault_vt, SLH_SIGN_REDUNDANT, &key, msg,
                                 sizeof(msg), seed, NULL, sig);
    g_fault_at = UINT64_MAX;
    if (getenv("SLH_DEBUG")) {
      printf(
          "  faulted signature %u: len %zu, calls %llu, at %llu, fired %llu, "
          "count %u\n",
          i, fl, (unsigned long long)g_calls, (unsigned long long)(calls / 2),
          (unsigned long long)g_fired, (unsigned)slh_fault_count());
    }
  }
  uint32_t counted = slh_fault_count();
  ok &= counted >= SLH_FAULT_LIMIT;
  size_t l = slh_sign_checked(p, &fault_vt, SLH_SIGN_REDUNDANT, &key, msg,
                              sizeof(msg), seed, NULL, sig);
  ok &= SLH_HARDEN_LOCKOUT ? l == 0 : l == len;
  slh_fault_reset();
  STORE_WIPE();
  printf("fault count %u after %u faulted signatures, then signing %s  %s\n",
         (unsigned)counted, (unsigned)SLH_FAULT_LIMIT,
         SLH_HARDEN_LOCKOUT ? "refused" : "allowed (no lockout)",
         ok ? "ok" : "FAIL");
  failed += !ok;
  return failed;
}

#if SLH_HAVE_REDUNDANT && (SLH_WHOLE_UNIT_CHECK || SLH_REDUNDANT_PER_STEP)
// The release path's refusals, each by its own cause, and how each is
// counted: a copy that differs from what was compared (hook 8), a unit of
// the second pass that differs from the first's, a first-pass digest over
// fewer bytes than the unit's (hook 16), and (the per-root mode, without
// SLH_COUNT_REFUSALS) a message changed between the passes, which is
// refused and not counted.
static int release_checks_test(void) {
  int failed = 0;
  const slh_params *p = &FAULT_SET;
  fault_vt.adrs_layout = FAULT_BACKEND.adrs_layout;
  fault_vt.msg_family = FAULT_BACKEND.msg_family;
  uint8_t seed[3 * SLH_MAX_N];
  for (int i = 0; i < 3 * SLH_MAX_N; i++) seed[i] = (uint8_t)(i * 13 + 5);
  uint8_t msg[] = "SPHINCS-family benchmark message";
  static uint8_t good[17408], sig[17408];
  slh_key key;
  slh_keygen(p, &fault_vt, &key, seed, NULL);
  g_calls = 0;
  g_fault_at = UINT64_MAX;
  slh_fault_reset();
  STORE_WIPE();
  size_t len = slh_sign(p, &fault_vt, &key, msg, sizeof(msg), seed, NULL, good);
  uint64_t calls = g_calls;
  static const struct {
    const char *what;
    uint32_t skip;
    bool fault2;    // a hash fault in the second pass
    bool change;    // the message changed after the first pass
    unsigned want;  // detections counted
    bool at_end;    // what is released is looked at when the session ends
  } cases[] = {
#if SLH_HARDEN_COPY || SLH_FINAL_VERIFY
      // Refused at once by the copy check; without it (SLH_HARDEN_COPY=0)
      // only by the final verification, when the session ends.
      // Without the copy check the final check's caller test finds the
      // released unit changed (hardening.md H6): refused, uncounted.
      {"the released copy differs", 8, false, false,
       SLH_HARDEN_COPY || SLH_COUNT_REFUSALS, !SLH_HARDEN_COPY},
#endif
      {"the second pass's unit differs", 0, true, false, 1, false},
#if SLH_WHOLE_UNIT_CHECK
      {"a digest over fewer bytes", 16, false, false, 1, false},
#if !SLH_COUNT_REFUSALS
      {"the message changed between the passes", 0, false, true, 0, false},
#endif
#if SLH_FINAL_VERIFY
      // A unit changed after every check of it (the block route's result,
      // or the caller changing its buffer: the signer cannot tell them
      // apart): refused when the session ends, before the final
      // verification, uncounted (hardening.md H6), nothing released; counted
      // only where every refusal counts.
      {"a released unit changed past its checks", 32, false, false,
       SLH_COUNT_REFUSALS, true},
#endif
#endif
  };
  for (size_t c = 0; c < sizeof(cases) / sizeof(*cases); c++) {
    slh_fault_reset();
    STORE_WIPE();
    slh_test_hits = 0;
    memset(sig, 0, len);
    g_calls = 0;
    // (Per step the passes interleave: halfway is in either.)
    g_fault_at = cases[c].fault2
                     ? (SLH_REDUNDANT_PER_STEP ? calls : calls + calls / 2)
                     : UINT64_MAX;
    slh_test_skip = cases[c].skip;
    slh_sign_session st;
    int r =
        slh_sign_begin(&st, p, &fault_vt, &key, msg, sizeof(msg), seed, NULL,
                       sig, SLH_STEPS_FORS_TREES | SLH_STEPS_REDUNDANT)
            ? 1
            : -1;
    int seen = 0;
    unsigned n = 0;
    while (r == 1) {
      if (cases[c].change && ++n == st.pass_steps) msg[0] ^= 1;
      r = slh_sign_step(&st);
      // Masked (SLH_MASK_OUTPUT), the buffer is a one-time pad until the
      // release: what the caller holds when the session ends is what counts.
      if (!cases[c].at_end && !SLH_MASK_OUTPUT) {
        int k = classify(p, sig, good);
        if (k > seen) seen = k;
      }
    }
    size_t l = slh_sign_finish(&st);
    if (cases[c].at_end || SLH_MASK_OUTPUT) seen = classify(p, sig, good);
    slh_test_skip = 0;
    g_fault_at = UINT64_MAX;
    if (cases[c].change) msg[0] ^= 1;
    unsigned counted = slh_fault_count();
    bool hit = cases[c].skip == 0 || (slh_test_hits & cases[c].skip) != 0;
    bool ok = r == -1 && l == 0 && seen == 0 && counted == cases[c].want && hit;
    printf("release check (%s): %s, %s, %u counted  %s\n", cases[c].what,
           r == -1 && l == 0 ? "refused" : "NOT REFUSED",
           seen == 0 ? "nothing faulty released" : "FAULTY BYTES RELEASED",
           counted, ok ? "ok" : (hit ? "FAIL" : "FAIL (hook did not act)"));
    failed += !ok;
  }
  slh_fault_reset();
  STORE_WIPE();
  return failed;
}
#endif

#if SLH_HAVE_REDUNDANT && SLH_WHOLE_UNIT_CHECK && SLH_DECODE_TWICE
// The same fault in every computation of a signature (both passes and the
// final verification), as a fault whose result depends only on its inputs
// repeats (docs/core/misc/slh-countermeasures/attacks.md): the checksum's
// shift skipped (a checksum digit moves down: a chain value below the
// signed one), layer 1's leaf left 0 (the key signs a foreign root). The
// passes agree and the verifier follows them; the digits and positions
// read a second way (digits_diff, positions_diff) must refuse and count it.
extern uint32_t slh_test_repeat, slh_test_repeat_hits;
static int repeat_fault_test(void) {
  int failed = 0;
  const slh_params *p = &FAULT_SET;
  fault_vt.adrs_layout = FAULT_BACKEND.adrs_layout;
  fault_vt.msg_family = FAULT_BACKEND.msg_family;
  uint8_t seed[3 * SLH_MAX_N];
  for (int i = 0; i < 3 * SLH_MAX_N; i++) seed[i] = (uint8_t)(i * 13 + 5);
  uint8_t msg[] = "SPHINCS-family benchmark message";
  static uint8_t good[17408], sig[17408];
  slh_key key;
  slh_keygen(p, &fault_vt, &key, seed, NULL);
  g_fault_at = UINT64_MAX;
  slh_fault_reset();
  STORE_WIPE();
  slh_sign(p, &fault_vt, &key, msg, sizeof(msg), seed, NULL, good);
  static const struct {
    const char *what;
    uint32_t bit;
  } cases[] = {
      {"the checksum's shift skipped", 1},
      {"layer 1's leaf left 0", 2},
  };
  for (size_t c = 0; c < sizeof(cases) / sizeof(*cases); c++) {
    slh_fault_reset();
    STORE_WIPE();
    memset(sig, 0, sizeof(sig));
    slh_test_repeat = cases[c].bit;
    slh_test_repeat_hits = 0;
    slh_sign_session st;
    int r =
        slh_sign_begin(&st, p, &fault_vt, &key, msg, sizeof(msg), seed, NULL,
                       sig, SLH_STEPS_FORS_TREES | SLH_STEPS_REDUNDANT)
            ? 1
            : -1;
    int seen = 0;
    while (r == 1) {
      r = slh_sign_step(&st);
      int k = SLH_MASK_OUTPUT ? 0 : classify(p, sig, good);
      if (k > seen) seen = k;
    }
    size_t l = slh_sign_finish(&st);
    if (SLH_MASK_OUTPUT) seen = classify(p, sig, good);
    slh_test_repeat = 0;
    unsigned counted = slh_fault_count();
    bool hit = (slh_test_repeat_hits & cases[c].bit) != 0;
    bool ok = hit && r == -1 && l == 0 && seen == 0 && counted >= 1;
    printf("repeated fault (%s): %s, %s, %u counted  %s\n", cases[c].what,
           r == -1 && l == 0 ? "refused" : "NOT REFUSED",
           seen == 0 ? "nothing faulty released" : "FAULTY BYTES RELEASED",
           counted, ok ? "ok" : (hit ? "FAIL" : "FAIL (hook did not act)"));
    failed += !ok;
  }
  slh_fault_reset();
  STORE_WIPE();
  return failed;
}
#endif

#if SLH_SHUFFLE_FORS && SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP
// The second pass's draw of the FORS order skipped (hook 32768): the
// session still held pass 1's order, a valid one, and pass 2 built its
// trees in it, so the same fault at the same moment of both passes met the
// same tree every time. The order is poisoned before each draw now: left
// undrawn it names no tree, refused and counted at the first FORS unit.
static int fors_redraw_test(void) {
  const slh_params *p = &FAULT_SET;
  fault_vt.adrs_layout = FAULT_BACKEND.adrs_layout;
  fault_vt.msg_family = FAULT_BACKEND.msg_family;
  uint8_t seed[3 * SLH_MAX_N];
  for (int i = 0; i < 3 * SLH_MAX_N; i++) seed[i] = (uint8_t)(i * 11 + 7);
  const uint8_t msg[] = "SPHINCS-family benchmark message";
  static uint8_t sig[17408];
  slh_key key;
  slh_keygen(p, &fault_vt, &key, seed, NULL);
  g_calls = 0;
  g_fault_at = UINT64_MAX;
  slh_fault_reset();
  STORE_WIPE();
  slh_test_skip = 32768;
  slh_test_hits = 0;
  size_t l = slh_sign_checked(p, &fault_vt, SLH_SIGN_REDUNDANT, &key, msg,
                              sizeof(msg), seed, NULL, sig);
  slh_test_skip = 0;
  bool hit = (slh_test_hits & 32768) != 0;
  unsigned counted = slh_fault_count();
  bool ok = hit && l == 0 && counted == 1;
  printf("FORS order, the second pass's draw skipped: %s  %s\n",
         !hit     ? "HOOK NOT HIT"
         : l != 0 ? "SIGNED IN PASS 1'S ORDER"
                  : (counted == 1 ? "refused, counted" : "refused, MISCOUNTED"),
         ok ? "ok" : "FAIL");
  slh_fault_reset();
  STORE_WIPE();
  return !ok;
}
#endif

#if SLH_SHUFFLE_FORS || SLH_SHUFFLE_WOTS || SLH_SHUFFLE_LEAVES || \
    SLH_SHUFFLE_CHAINS || SLH_SHUFFLE_SUBTREES
// A fault on a shuffled order: the draw's reduction skipped, or an index
// out of range or repeated, in either pass, for FORS trees and WOTS
// chains. Each must be refused and counted, with nothing written past the
// signature.
extern uint32_t slh_test_draw_raw, slh_test_order, slh_test_order_at,
    slh_test_order_fault, slh_test_stride_at;
extern uint32_t slh_test_leaf_log[1024], slh_test_leaf_n;

// Part orders drawn for a tree of 2^h leaves (cut 2^5 at a time).
static uint32_t tree_frames(unsigned h) {
  return h <= 5 ? 1 : 1 + 32 * tree_frames(h - 5);
}

static int order_fault_test(void) {
  int failed = 0;
  const slh_params *p = &FAULT_SET;
  fault_vt.adrs_layout = FAULT_BACKEND.adrs_layout;
  fault_vt.msg_family = FAULT_BACKEND.msg_family;
  g_fault_at = UINT64_MAX;
  uint8_t seed[3 * SLH_MAX_N];
  for (int i = 0; i < 3 * SLH_MAX_N; i++) seed[i] = (uint8_t)(i * 13 + 5);
  const uint8_t msg[] = "SPHINCS-family benchmark message";
  slh_key key;
  slh_keygen(p, &fault_vt, &key, seed, NULL);
  size_t len = slh_sig_bytes(p);
  enum { GUARD = 4096 };
  static uint8_t sig[17408 + GUARD];
  // kind 0: the first draw unreduced; 1 a FORS order, 2 a WOTS order, 3 a
  // layer tree's part order, 4 a leaf's chain stride (not a permutation),
  // 5 a FORS tree's order of subtrees.
  // fault 1: an index out of range; 2: one repeated; 3 (FORS): the last
  // tree, k - 1, first and second in the order, so the pass's second unit
  // must be the refused one: the tree's own bit of the set of trees done
  // (bit 32 of SLH-DSA-*-128f's), not another tree's.
  static const struct {
    uint32_t kind, fault;
    bool second, plain;
  } cases[] = {
      {0, 0, false, false}, {1, 1, false, false}, {1, 1, true, false},
      {1, 2, false, false}, {1, 2, true, false},  {1, 3, false, false},
      {1, 3, true, false},  {2, 1, false, false}, {2, 1, true, false},
      {2, 2, false, false}, {2, 2, true, false},  {2, 1, false, true},
      {2, 2, false, true},  {3, 1, false, false}, {3, 1, true, false},
      {3, 2, false, false}, {3, 2, true, false},  {3, 1, false, true},
      {4, 0, false, false}, {4, 0, true, false},  {5, 1, false, false},
      {5, 1, true, false},  {5, 2, false, false}, {5, 2, true, false},
      {5, 1, false, true},
  };
  // What one pass draws: d layer trees, each of 2^h leaves.
  uint32_t frames = 0, leaves = 0;
  for (unsigned j = 0; j < p->d; j++) {
    frames += tree_frames(p->live[j]);
    leaves += 1u << p->live[j];
  }
  for (size_t c = 0; c < sizeof(cases) / sizeof(*cases); c++) {
    uint32_t kind = cases[c].kind;
    if ((kind == 1 && !SLH_SHUFFLE_FORS) || (kind == 2 && !SLH_SHUFFLE_WOTS) ||
        (kind == 3 && !SLH_SHUFFLE_LEAVES) ||
        (kind == 4 && !SLH_SHUFFLE_CHAINS) ||
        (kind == 5 && !SLH_SHUFFLE_SUBTREES) ||
        (cases[c].plain && SLH_REQUIRE_REDUNDANT)) {
      continue;
    }
    // Redundant passes that sign the WOTS chains part by part, in index
    // order, draw no WOTS order: both passes in the per-step mode, the
    // first with SLH_WHOLE_PASS1_HASH.
    if (kind == 2 && !cases[c].plain &&
        (SLH_REDUNDANT_PER_STEP ||
         (SLH_WHOLE_PASS1_HASH && !cases[c].second))) {
      continue;
    }
    slh_fault_reset();
    STORE_WIPE();
    memset(sig, 0, len);
    memset(sig + len, 0xA5, GUARD);
    slh_test_draw_raw = kind == 0;
    slh_test_order = kind == 4 ? 0 : kind;
    // The second pass's first order: FORS the second drawn, WOTS the one
    // after the first pass's d layers (the first, where the first pass
    // draws none: SLH_WHOLE_PASS1_HASH), a tree's the one after the first
    // pass's trees (the per-step mode interleaves the passes: some order
    // of either).
    slh_test_order_at = !cases[c].second ? 1
                        : kind == 1      ? 2
                        : kind == 2 ? (SLH_WHOLE_PASS1_HASH ? 1 : p->d + 1u)
                        : kind == 5 ? p->k + 1u  // a tree's one order a pass
                                    : frames + 1;
    slh_test_stride_at = kind != 4 ? 0 : !cases[c].second ? 1 : leaves + 1;
    if (kind == 4) slh_test_order_at = 0;
    slh_test_order_fault = cases[c].fault;
    slh_sign_steps steps = SLH_STEPS_FORS_TREES;
    if (!cases[c].plain) steps |= SLH_STEPS_REDUNDANT;
    slh_sign_session st;
    int r = slh_sign_begin(&st, p, &fault_vt, &key, msg, sizeof(msg), seed,
                           NULL, sig, steps)
                ? 1
                : -1;
    unsigned steps_run = 0;
    while (r == 1) {
      r = slh_sign_step(&st);
      steps_run++;
    }
    size_t l = r == -1 ? slh_sign_finish(&st) : 0;
    // The last tree twice: the step that draws it again is the refused one
    // (the pass's second), not an earlier or a later one.
    bool at_unit = cases[c].fault != 3 ||
                   steps_run == (cases[c].second ? p->k + p->d + 2u : 2u);
    bool fired = kind == 0   ? slh_test_draw_raw == 0
                 : kind == 4 ? slh_test_stride_at == 0
                             : slh_test_order_at == 0;
    slh_test_draw_raw = slh_test_order = slh_test_order_at = 0;
    slh_test_stride_at = 0;
    bool guard = true;
    for (size_t i = 0; i < GUARD; i++) guard &= sig[len + i] == 0xA5;
    uint32_t counted = slh_fault_count();
    bool ok = fired && r == -1 && l == 0 && counted >= 1 && guard && at_unit;
    printf("shuffle fault (%s%s%s, %s): refused %s, counted %u, %s  %s\n",
           kind == 0   ? "the first draw unreduced"
           : kind == 1 ? "FORS order"
           : kind == 2 ? "WOTS order"
           : kind == 3 ? "layer-tree part order"
           : kind == 5 ? "FORS subtree order"
                       : "leaf chain order",
           kind == 0         ? ""
           : cases[c].second ? ", second pass"
                             : ", first pass",
           cases[c].plain ? ", single" : "",
           kind == 0             ? "-"
           : kind == 4           ? "stride sharing a factor with len"
           : cases[c].fault == 1 ? "index out of range"
           : cases[c].fault == 2 ? "index repeated"
                                 : "the last tree twice, refused at its unit",
           r == -1 && l == 0 ? "yes" : "NO", (unsigned)counted,
           guard ? "nothing past the signature" : "WRITTEN PAST THE SIGNATURE",
           ok ? "ok" : (fired ? "FAIL" : "FAIL (fault not injected)"));
    failed += !ok;
  }
  slh_fault_reset();
  STORE_WIPE();
  return failed;
}
#endif

#if SLH_SHUFFLE_LEAVES || SLH_SHUFFLE_CHAINS
// The layer trees as signing builds them: the first tree's leaves a
// permutation of all of them, not in index order, and in another order
// for the next signature; each leaf's chains in a cyclic order with a
// stride coprime to len, not all in index order; and every backend's WOTS
// key the same in any chain order.
static int layer_order_test(void) {
  int failed = 0;
  const slh_params *p = &slh_params_128s;
  uint8_t seed[3 * SLH_MAX_N];
  for (int i = 0; i < 3 * SLH_MAX_N; i++) seed[i] = (uint8_t)(i * 7 + 1);
  const uint8_t msg[] = "layer order";
  slh_key key;
  slh_keygen(p, &slh_hash_sha2, &key, seed, NULL);
  static uint8_t sig[17408];
  unsigned leaves = 1u << p->live[0], len = p->wots.len;
  uint16_t first[2][512];
  bool ok = leaves <= 512;
  for (int run = 0; run < 2 && ok; run++) {
    slh_test_leaf_n = 0;
    ok &= slh_sign_checked(p, &slh_hash_sha2, SLH_SIGN_REDUNDANT, &key, msg,
                           sizeof(msg), seed, NULL, sig) != 0;
    ok &= slh_test_leaf_n >= leaves;
    uint8_t seen[512] = {0};
    unsigned in_place = 0, plain_chains = 0;
    for (unsigned i = 0; i < leaves && ok; i++) {
      uint32_t e = slh_test_leaf_log[i];
      unsigned idx = e & 0xffff, start = (e >> 16) & 0xff, stride = e >> 24;
      ok &= idx < leaves && !seen[idx];
      if (!ok) break;
      seen[idx] = 1;
      first[run][i] = (uint16_t)idx;
      in_place += idx == i;
      if (SLH_SHUFFLE_CHAINS) {
        unsigned a = stride, b = len;
        while (b != 0) {
          unsigned t = a % b;
          a = b;
          b = t;
        }
        ok &= start < len && stride >= 1 && stride < len && a == 1;
        plain_chains += start == 0 && stride == 1;
      }
    }
    if (SLH_SHUFFLE_LEAVES) ok &= in_place < leaves / 8;
    if (SLH_SHUFFLE_CHAINS) ok &= plain_chains < leaves / 8;
  }
  if (SLH_SHUFFLE_LEAVES) {
    ok &= memcmp(first[0], first[1], leaves * sizeof(uint16_t)) != 0;
  }
  printf(
      "layer-tree orders (leaves a fresh permutation, chains cyclic and "
      "coprime): %s\n",
      ok ? "ok" : "FAIL");
  failed += !ok;

  // Every backend: the same key in any chain order.
  struct {
    const slh_hash_vt *vt;
    uint8_t n;
    slh_wots_params w;
  } keys[] = {
      {&slh_hash_sha2, 16, {35, 16, 0, 0, 0}},
      {&slh_hash_sha2_opt, 16, {35, 16, 0, 0, 0}},
#if SLH_HASH_SHA2_HW
      {&slh_hash_sha2_hw_reseed, 16, {35, 16, 0, 0, 0}},
#endif
#if SLH_HAVE_LEANSPHINCS128
      {&slh_hash_keccak, 16, {35, 16, 0, 0, 0}},
#endif
#if SLH_HASH_BLAKE2
      {&slh_hash_blake2, 20, {53, 8, 0, 0, 0}},
#endif
#if SLH_HAVE_LEANSPHINCS160
      {&slh_hash_keccak_c, 20, {40, 16, 1, 0, 0}},
#endif
#if SLH_HASH_BLAKE2S
      {&slh_hash_blake2s, 16, {35, 16, 0, 0, 0}},
#endif
  };
  ok = true;
  for (size_t b = 0; b < sizeof(keys) / sizeof(*keys); b++) {
    slh_hash_ctx hc;
    slh_hash_init(&hc, keys[b].vt, keys[b].n, seed, seed + keys[b].n);
    uint8_t plain[SLH_MAX_N], again[SLH_MAX_N];
    slh_wots_leaf(&hc, plain, &keys[b].w, 3, 0x0102030405ull, 9);
    static const uint8_t orders[][2] = {{11, 4}, {0, 2}, {34, 1}, {200, 77}};
    for (size_t o = 0; o < sizeof(orders) / sizeof(*orders); o++) {
      slh_wots_params w = keys[b].w;
      w.start = orders[o][0];
      w.stride = orders[o][1];
      // Strides sharing a factor with len are not orders: skip them.
      unsigned a = w.stride % w.len, m = w.len;
      while (m != 0) {
        unsigned t = a % m;
        a = m;
        m = t;
      }
      if (w.stride % w.len != 0 && a != 1) continue;
      slh_wots_leaf(&hc, again, &w, 3, 0x0102030405ull, 9);
      ok &= memcmp(plain, again, keys[b].n) == 0;
    }
    // The backend takes the order: a stride sharing a factor with len
    // repeats chains and leaves others out, so the key differs (a backend
    // that ran the chains in index order whatever the order said gave the
    // same key: the fast software SHA-2 slot did).
    slh_wots_params bad = keys[b].w;
    bad.start = 1;
    for (unsigned st = 2; st < bad.len; st++) {
      unsigned a = st, m = bad.len;
      while (m != 0) {
        unsigned t = a % m;
        a = m;
        m = t;
      }
      if (a != 1) {
        bad.stride = (uint8_t)st;
        break;
      }
    }
    // Another key first: a slot that keeps its chain ends on the stack
    // (uninitialised) would otherwise find this key's own ends, from the
    // plain call, where the bad order skipped a chain.
    slh_wots_leaf(&hc, again, &keys[b].w, 3, 0x0102030405ull, 10);
    slh_wots_leaf(&hc, again, &bad, 3, 0x0102030405ull, 9);
    ok &= bad.stride == 0 || memcmp(plain, again, keys[b].n) != 0;
  }
  printf("WOTS keys in any chain order, every backend: %s\n",
         ok ? "ok" : "FAIL");
  failed += !ok;
  return failed;
}
#endif

#if SLH_COUNT_REFUSALS && SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP
// SLH_COUNT_REFUSALS: a refusal counts whatever its cause, the caller's
// changed message too; a wrong top cache is refused at begin, uncounted; a
// redundant session finished before its last step counts; a completed
// signature does not.
static int count_refusals_test(void) {
  const slh_params *p = &FAULT_SET;
  uint8_t seed[3 * SLH_MAX_N];
  for (int i = 0; i < 3 * SLH_MAX_N; i++) seed[i] = (uint8_t)(i * 5 + 3);
  static uint8_t cache[1u << 16], sig[17408];
  slh_key key;
  bool ok = slh_top_cache_bytes(p) <= sizeof(cache) &&
            slh_keygen(p, &slh_hash_sha2, &key, seed, cache);
  uint8_t msg[32];
  memset(msg, 0x42, sizeof(msg));
  const slh_sign_steps steps = SLH_STEPS_FORS_TREES | SLH_STEPS_REDUNDANT;
  slh_sign_session st;

  // Completed: nothing counted.
  slh_fault_reset();
  STORE_WIPE();
  bool clean = slh_sign_checked(p, &slh_hash_sha2, SLH_SIGN_REDUNDANT, &key,
                                msg, sizeof(msg), seed, cache, sig) != 0 &&
               slh_fault_count() == 0;

  // The message changed after the first pass: refused, counted.
  slh_fault_reset();
  STORE_WIPE();
  int r = slh_sign_begin(&st, p, &slh_hash_sha2, &key, msg, sizeof(msg), seed,
                         cache, sig, steps)
              ? 1
              : -1;
  unsigned n = 0, half = st.pass_steps;
  while (r == 1) {
    if (++n == half) msg[0] ^= 1;
    r = slh_sign_step(&st);
  }
  slh_sign_finish(&st);
  msg[0] = 0x42;
  bool changed = r == -1 && slh_fault_count() == 1;

  // A wrong top cache: refused at begin, not counted.
  slh_fault_reset();
  STORE_WIPE();
  cache[7] ^= 1;
  bool bad_cache = !slh_sign_begin(&st, p, &slh_hash_sha2, &key, msg,
                                   sizeof(msg), seed, cache, sig, steps) &&
                   slh_fault_count() == 0;
  cache[7] ^= 1;

  // Finished before the last step: counted.
  slh_fault_reset();
  STORE_WIPE();
  bool early = slh_sign_begin(&st, p, &slh_hash_sha2, &key, msg, sizeof(msg),
                              seed, cache, sig, steps) &&
               slh_sign_step(&st) == 1 && slh_sign_finish(&st) == 0 &&
               slh_fault_count() == 1;
  slh_fault_reset();
  STORE_WIPE();

  ok = ok && clean && changed && bad_cache && early;
  printf(
      "refusals counted: completed %s, changed message %s, wrong cache "
      "%s, early finish %s  %s\n",
      clean ? "not counted" : "COUNTED", changed ? "counted" : "NOT COUNTED",
      bad_cache ? "refused at begin" : "NOT REFUSED",
      early ? "counted" : "NOT COUNTED", ok ? "ok" : "FAIL");
  return !ok;
}
#endif

#if SLH_MEMORY_CHECK
// Simulated memory-error flags (stm32u5/slh_memory_ecc.c): a window per
// operation of a session; g_ecc_in: the window, counted from the first,
// whose flags rise (UINT32_MAX: none).
static uint32_t g_ecc, g_windows, g_ecc_in = UINT32_MAX;
// The flags that rise: 2 as RAMCFG's DED, 1 as a corrected error (SEDC).
static uint32_t g_ecc_val = 2;
// A window whose flags rise late, at its second read (UINT32_MAX: none).
static uint32_t g_ecc_late = UINT32_MAX, g_ecc_reads;
// A window whose flags rise only as it closes, after every read
// (UINT32_MAX: none).
static uint32_t g_ecc_end = UINT32_MAX;
static bool g_ecc_open;
void slh_memory_begin(void) {
  g_ecc = 0;
  g_ecc_open = true;
  g_ecc_reads = 0;
  if (g_windows++ == g_ecc_in) g_ecc = g_ecc_val;
}
uint32_t slh_memory_errors(void) {
  if (g_windows - 1 == g_ecc_late && ++g_ecc_reads >= 2) g_ecc = g_ecc_val;
  return g_ecc;
}
uint32_t slh_memory_end(void) {
  uint32_t e = g_ecc;
  if (g_windows - 1 == g_ecc_end) e |= g_ecc_val;
  g_ecc = 0;
  g_ecc_open = false;
  return e;
}

#if SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP
// A stepped redundant signature of `at` windows' error (UINT32_MAX: none),
// optionally with flags raised between its steps or a one-shot signature
// run between them; the length finish returned.
static size_t windowed(const slh_params *p, const slh_key *key,
                       const uint8_t *msg, size_t msg_len, const uint8_t *opt,
                       uint8_t *sig, uint8_t *other, uint32_t at, bool between,
                       bool one_shot) {
  static slh_sign_session st;
  g_windows = 0;
  g_ecc_in = at;
  int r = slh_sign_begin(&st, p, &fault_vt, key, msg, msg_len, opt, NULL, sig,
                         SLH_STEPS_FORS_TREES | SLH_STEPS_REDUNDANT)
              ? 1
              : -1;
  unsigned k = 0;
  while (r == 1) {
    if (between && k == 2) g_ecc = 2;  // outside every window
    if (one_shot && k == 3) {
      // Its windows clear the flags: not the open session's record.
      uint32_t w = g_windows, in = g_ecc_in;
      g_ecc_in = UINT32_MAX;
      (void)slh_sign_checked(p, &fault_vt, SLH_SIGN_REDUNDANT, key, msg,
                             msg_len, opt, NULL, other);
      g_windows = w;
      g_ecc_in = in;
    }
    r = slh_sign_step(&st);
    k++;
  }
  g_ecc_in = UINT32_MAX;
  return slh_sign_finish(&st);
}

// SLH_MEMORY_CHECK: each operation is a window, its errors kept by the
// session: an error in a middle step's window refuses the signature and
// counts, even with a one-shot signature (whose windows clear the flags)
// run between the steps; flags raised between the operations are not the
// signer's and change nothing; no window is left open.
static int memory_window_test(void) {
  const slh_params *p = &FAULT_SET;
  fault_vt.adrs_layout = FAULT_BACKEND.adrs_layout;
  fault_vt.msg_family = FAULT_BACKEND.msg_family;
  uint8_t seed[3 * SLH_MAX_N];
  for (int i = 0; i < 3 * SLH_MAX_N; i++) seed[i] = (uint8_t)(i * 7 + 3);
  const uint8_t msg[] = "SPHINCS-family benchmark message";
  static uint8_t sig[17408], other[17408];
  slh_key key;
  slh_keygen(p, &fault_vt, &key, seed, NULL);
  g_calls = 0;
  g_fault_at = UINT64_MAX;
  slh_fault_reset();
  STORE_WIPE();
  size_t len = windowed(p, &key, msg, sizeof(msg), seed, sig, other, UINT32_MAX,
                        false, false);
  bool clean = len == slh_sig_bytes(p) && slh_fault_count() == 0;
  // Window 5: a step of the first pass (the begin is window 0).
  bool caught = windowed(p, &key, msg, sizeof(msg), seed, sig, other, 5, false,
                         false) == 0 &&
                slh_fault_count() == 1;
  slh_fault_reset();
  STORE_WIPE();
  bool kept = windowed(p, &key, msg, sizeof(msg), seed, sig, other, 2, false,
                       true) == 0 &&
              slh_fault_count() == 1;
  slh_fault_reset();
  STORE_WIPE();
  bool outside = windowed(p, &key, msg, sizeof(msg), seed, sig, other,
                          UINT32_MAX, true, false) == len &&
                 slh_fault_count() == 0;
  // hardening.md H27: (a) an error in a step's window, then an abort before
  // the final check: counted once (it was dropped with the session);
  // (b) an error in the window of the step that refuses as the caller's
  // (the message changed before pass 2: uncounted without the error):
  // counted once.
  bool aborted, refused;
  {
    static slh_sign_session st;
    slh_fault_reset();
    STORE_WIPE();
    g_windows = 0;
    g_ecc_in = 3;
    bool b =
        slh_sign_begin(&st, p, &fault_vt, &key, msg, sizeof(msg), seed, NULL,
                       sig, SLH_STEPS_FORS_TREES | SLH_STEPS_REDUNDANT);
    for (int k = 0; b && k < 4; k++) (void)slh_sign_step(&st);
    g_ecc_in = UINT32_MAX;
    slh_sign_abort(&st);
    aborted = b && slh_fault_count() == 1;
    slh_fault_reset();
    STORE_WIPE();
    static uint8_t m2[sizeof(msg)];
    memcpy(m2, msg, sizeof(msg));
    g_windows = 0;
    b = slh_sign_begin(&st, p, &fault_vt, &key, m2, sizeof(m2), seed, NULL, sig,
                       SLH_STEPS_FORS_TREES | SLH_STEPS_REDUNDANT);
    int r = b ? 1 : -1;
    // The step that completes pass 1 checks the message before pass 2.
    for (unsigned k = 0; r == 1 && k + 1 < st.pass_steps; k++) {
      r = slh_sign_step(&st);
    }
    m2[0] ^= 1;            // the caller changes its message before pass 2
    g_ecc_in = g_windows;  // the next step's window
    if (r == 1) r = slh_sign_step(&st);
    g_ecc_in = UINT32_MAX;
    if (r > 0) slh_sign_abort(&st);
    refused = b && r < 0 && slh_fault_count() == 1;
#if SLH_COUNT_REFUSALS
    // Every refusal counts here, the message check included: case (b) has
    // no uncounted refusal to test.
    refused = true;
#endif
  }
  // (c) an error that rises in the last step's window after the final check
  // (the release runs there; the window closes later): finish refuses and
  // counts it, instead of releasing.
  bool late;
  {
    static slh_sign_session st;
    slh_fault_reset();
    STORE_WIPE();
    g_windows = 0;
    bool b =
        slh_sign_begin(&st, p, &fault_vt, &key, msg, sizeof(msg), seed, NULL,
                       sig, SLH_STEPS_FORS_TREES | SLH_STEPS_REDUNDANT);
    int r = b ? 1 : -1;
    while (r == 1) {
      // Only the last step's window (the final check runs in it).
      g_ecc_end = st.step + 1 == st.steps ? g_windows : UINT32_MAX;
      r = slh_sign_step(&st);
    }
    g_ecc_end = UINT32_MAX;
    size_t lf = slh_sign_finish(&st);
    late = b && r == 0 && lf == 0 && slh_fault_count() == 1;
  }
  bool ok = clean && caught && kept && outside && aborted && refused && late &&
            !g_ecc_open;
  printf(
      "memory windows: an error in a step %s, %s across a one-shot "
      "signature; flags between the steps %s; then an abort %s; in a step "
      "refused as the caller's %s  %s\n",
      caught ? "refused, counted" : "NOT CAUGHT",
      kept ? "still caught" : "LOST", outside ? "ignored" : "REFUSED",
      aborted ? "counted" : "NOT COUNTED", refused ? "counted" : "NOT COUNTED",
      ok ? "ok" : "FAIL");
  printf("memory windows: an error after the final check %s\n",
         late ? "refused at finish, counted" : "RELEASED OR NOT COUNTED");
  slh_fault_reset();
  STORE_WIPE();
  return !ok;
}
#endif
#endif

#if SLH_MASK_OUTPUT
#if SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP && SLH_MASK_OUTPUT
// hardening.md H26, the mask key: a session whose draw is skipped (skip
// 4096: the seed left as poison) or whose seed is not absorbed in one of the
// two derivations (skip 8192) is refused at begin and counted; a normal
// session after them begins.
static int mask_key_test(void) {
  const slh_params *p = &FAULT_SET;
  fault_vt.adrs_layout = FAULT_BACKEND.adrs_layout;
  fault_vt.msg_family = FAULT_BACKEND.msg_family;
  uint8_t seed[3 * SLH_MAX_N];
  for (int i = 0; i < 3 * SLH_MAX_N; i++) seed[i] = (uint8_t)(i * 9 + 2);
  const uint8_t msg[] = "mask key";
  static uint8_t sig[17408];
  slh_key key;
  slh_keygen(p, &fault_vt, &key, seed, NULL);
  g_calls = 0;
  g_fault_at = UINT64_MAX;
  bool ok = true;
  const uint32_t skips[3] = {4096, 8192, 16384};
  const char *what[3] = {"the draw skipped", "the seed not absorbed",
                         "the keystream's key not derived"};
  for (int i = 0; i < 3; i++) {
    slh_fault_reset();
    STORE_WIPE();
    slh_test_skip = skips[i];
    slh_test_hits = 0;
    slh_sign_session st;
    bool begun = slh_sign_begin(&st, p, &fault_vt, &key, msg, sizeof(msg), seed,
                                NULL, sig, SLH_STEPS_REDUNDANT);
    slh_test_skip = 0;
    bool hit = (slh_test_hits & skips[i]) != 0;
    bool c = hit && !begun && slh_fault_count() == 1;
    if (begun) slh_sign_abort(&st);
    printf("mask key, %s: %s  %s\n", what[i],
           !hit    ? "HOOK NOT HIT"
           : begun ? "BEGUN"
                   : (slh_fault_count() ? "refused, counted"
                                        : "refused, NOT COUNTED"),
           c ? "ok" : "FAIL");
    ok &= c;
  }
  slh_fault_reset();
  STORE_WIPE();
  slh_sign_session st;
  bool normal = slh_sign_begin(&st, p, &fault_vt, &key, msg, sizeof(msg), seed,
                               NULL, sig, SLH_STEPS_REDUNDANT);
  if (normal) slh_sign_abort(&st);
  printf("mask key, a normal session after them: %s  %s\n",
         normal ? "begun" : "REFUSED", normal ? "ok" : "FAIL");
  ok &= normal;
  slh_fault_reset();
  STORE_WIPE();
  return !ok;
}
#endif

// Bytes of a and b that agree, of len.
static size_t agreeing(const uint8_t *a, const uint8_t *b, size_t len) {
  size_t same = 0;
  for (size_t j = 0; j < len; j++) same += a[j] == b[j];
  return same;
}

// SLH_MASK_OUTPUT (hardening.md H1): until the last step the caller's buffer is
// a one-time pad (no more bytes agree with the signature than chance); an
// aborted session leaves it so; a faulty signature whose refusal is skipped
// is released as noise, not as the faulty signature; a signature that
// verifies is released whole.
static int mask_test(void) {
  const slh_params *p = &FAULT_SET;
  fault_vt.adrs_layout = FAULT_BACKEND.adrs_layout;
  fault_vt.msg_family = FAULT_BACKEND.msg_family;
  uint8_t seed[3 * SLH_MAX_N];
  for (int i = 0; i < 3 * SLH_MAX_N; i++) seed[i] = (uint8_t)(i * 11 + 1);
  const uint8_t msg[] = "SPHINCS-family benchmark message";
  static uint8_t good[17408], sig[17408];
  slh_key key;
  slh_keygen(p, &fault_vt, &key, seed, NULL);
  g_calls = 0;
  g_fault_at = UINT64_MAX;
  slh_fault_reset();
  STORE_WIPE();
  size_t len = slh_sign(p, &fault_vt, &key, msg, sizeof(msg), seed, NULL, good);
  // At most 4 % of the bytes agree by chance (1/256 expected).
  size_t chance = len / 25;
  bool padded = true, whole = false, aborted = false, noise = false;
  for (int how = 0; how < 3; how++) {
    slh_sign_session st;
    memset(sig, 0, len);
    slh_test_skip = how == 2 ? 32 | 64 : 0;  // a unit changed, refusal skipped
    slh_test_hits = 0;
    int r =
        slh_sign_begin(&st, p, &fault_vt, &key, msg, sizeof(msg), seed, NULL,
                       sig, SLH_STEPS_FORS_TREES | SLH_STEPS_REDUNDANT)
            ? 1
            : -1;
    unsigned k = 0;
    while (r == 1) {
      if (how == 1 && k == st.steps / 2) break;
      if (k + 1 < st.steps) {
        padded &= agreeing(sig, good, len) <= chance;
      }
      r = slh_sign_step(&st);
      k++;
    }
    if (how == 1) {
      slh_sign_abort(&st);
      aborted = agreeing(sig, good, len) <= chance;
    } else {
      size_t l = slh_sign_finish(&st);
      if (how == 0) whole = l == len && memcmp(sig, good, len) == 0;
      if (how == 2) {
        noise = l == 0 && (slh_test_hits & 64) != 0 &&
                agreeing(sig, good, len) <= chance;
      }
    }
    slh_test_skip = 0;
  }
  bool ok = padded && whole && aborted && noise;
  printf(
      "masked release: the buffer between steps %s, after an abort %s; a "
      "faulty signature past a skipped refusal %s; a good one %s  %s\n",
      padded ? "a pad" : "READABLE", aborted ? "a pad" : "READABLE",
      noise ? "noise" : "RELEASED", whole ? "released" : "NOT RELEASED",
      ok ? "ok" : "FAIL");
  slh_fault_reset();
  STORE_WIPE();
  return !ok;
}
#endif

#if SLH_MASK_OUTPUT && SLH_R_TWICE && SLH_MEMORY_CHECK && !SLH_COUNT_REFUSALS
// What gates the release (hardening.md H1, H2, H5), each case a stepped
// signature whose caller reads its buffer after the last step:
//   a. R faulted (hook 128) and the final check's refusal skipped (64): the
//      release key takes R's difference, so the buffer is noise;
//   b. R faulted and the store of pass 2's derivation skipped (512): r_diff
//      starts as a difference, refused and counted;
//   c. R faulted and a corrected memory error (flag 1): the two terms used
//      to cancel in the verdict's sum; refused, counted, noise;
//   d. the verification skipped (1024): refused, counted once, noise;
//   e. the caller changes R in its buffer during the switch step only and
//      puts it back: not a fault, the signature released;
//   f. a memory error and later a caller's change: counted (a memory error
//      is never the caller's), refused;
//   g. a corrected memory error in the last step, raised after the final
//      check's first read (during the verification): refused and counted,
//      not only a spoiled token; the last step itself refuses (without
//      `e |= me2` the check passed, the token alone was spoiled).
static int g_gate_last;  // the last step's return
static size_t gate_run(const slh_params *p, const slh_key *key,
                       const uint8_t *msg, size_t msg_len, const uint8_t *opt,
                       uint8_t *sig, uint32_t skip, uint32_t ecc_at,
                       uint32_t ecc_val, int how, bool *verifies) {
  static slh_sign_session st;
  memset(sig, 0, slh_sig_bytes(p));
  g_calls = 0;
  g_fault_at = UINT64_MAX;
  g_windows = 0;
  g_ecc_in = ecc_at;
  g_ecc_val = ecc_val;
  slh_test_skip = skip;
  slh_test_hits = 0;
  int r = slh_sign_begin(&st, p, &fault_vt, key, msg, msg_len, opt, NULL, sig,
                         SLH_STEPS_FORS_TREES | SLH_STEPS_REDUNDANT)
              ? 1
              : -1;
  unsigned steps = st.steps, ps = st.pass_steps, k = 0;
  if (how == 'g') g_ecc_late = steps;  // the last step's window
  uint8_t saved = 0;
  while (r == 1) {
    bool switching = k + 1 == ps;
    if (how == 'e' && switching) {
      saved = sig[0];
      sig[0] ^= 0x55;
    }
    if (how == 'f' && k + 2 == steps) sig[1] ^= 1;  // kept changed
    r = slh_sign_step(&st);
    if (how == 'e' && switching) sig[0] = saved;
    k++;
  }
  g_gate_last = r;
  g_ecc_in = UINT32_MAX;
  g_ecc_late = UINT32_MAX;
  g_ecc_val = 2;
  *verifies = slh_verify(p, &fault_vt, key->pk_seed, key->pk_root, msg, msg_len,
                         sig, slh_sig_bytes(p));
  slh_test_skip = 0;
  return slh_sign_finish(&st);
}

static int release_gate_test(void) {
  const slh_params *p = &FAULT_SET;
  fault_vt.adrs_layout = FAULT_BACKEND.adrs_layout;
  fault_vt.msg_family = FAULT_BACKEND.msg_family;
  uint8_t seed[3 * SLH_MAX_N];
  for (int i = 0; i < 3 * SLH_MAX_N; i++) seed[i] = (uint8_t)(i * 5 + 9);
  const uint8_t msg[] = "SPHINCS-family benchmark message";
  static uint8_t sig[17408];
  slh_key key;
  slh_keygen(p, &fault_vt, &key, seed, NULL);
  size_t len = slh_sig_bytes(p);
  struct {
    int how;
    uint32_t skip, ecc_at, ecc_val, hit;
    bool released;
    unsigned counted;
  } c[] = {
      {'a', 128 | 64, UINT32_MAX, 0, 128 | 64, false, 1},
      {'b', 128 | 512, UINT32_MAX, 0, 128 | 512, false, 1},
      {'c', 128, 5, 1, 128, false, 1},
      {'d', 1024, UINT32_MAX, 0, 1024, false, 1},
      {'e', 0, UINT32_MAX, 0, 0, true, 0},
      {'f', 0, 5, 2, 0, false, 1},
      {'g', 0, UINT32_MAX, 1, 0, false, 1},
  };
  bool ok = true;
  for (size_t i = 0; i < sizeof(c) / sizeof(c[0]); i++) {
    slh_fault_reset();
    STORE_WIPE();
    bool verifies = false;
    size_t l = gate_run(p, &key, msg, sizeof(msg), seed, sig, c[i].skip,
                        c[i].ecc_at, c[i].ecc_val, c[i].how, &verifies);
    unsigned counted = slh_fault_count();
    bool hit = (slh_test_hits & c[i].hit) == c[i].hit;
    bool good = hit &&
                (c[i].released ? l == len && verifies : l == 0 && !verifies) &&
                counted == c[i].counted && (c[i].how != 'g' || g_gate_last < 0);
    printf("release gate %c: finish %zu, buffer %s, %u counted  %s\n", c[i].how,
           l, verifies ? "verifies" : "noise", counted, good ? "ok" : "FAIL");
    ok &= good;
  }
  slh_fault_reset();
  STORE_WIPE();
  return !ok;
}
#endif

#if SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP && SLH_HAVE_VERIFY
// hardening.md H2: the first derivation of R skipped (R a constant, the
// poison's). With SLH_R_TWICE pass 2's derivation differs: refused and
// counted. Without it the signature is valid and released: the gap.
static int r_twice_test(void) {
  const slh_params *p = &FAULT_SET;
  fault_vt.adrs_layout = FAULT_BACKEND.adrs_layout;
  fault_vt.msg_family = FAULT_BACKEND.msg_family;
  uint8_t seed[3 * SLH_MAX_N];
  for (int i = 0; i < 3 * SLH_MAX_N; i++) seed[i] = (uint8_t)(i * 5 + 9);
  const uint8_t msg[] = "SPHINCS-family benchmark message";
  static uint8_t sig[17408];
  slh_key key;
  slh_keygen(p, &fault_vt, &key, seed, NULL);
  g_calls = 0;
  g_fault_at = UINT64_MAX;
  slh_fault_reset();
  STORE_WIPE();
  slh_test_skip = 128;
  slh_test_hits = 0;
  size_t len = slh_sign_checked(p, &fault_vt, SLH_SIGN_REDUNDANT, &key, msg,
                                sizeof(msg), seed, NULL, sig);
  bool hit = (slh_test_hits & 128) != 0;
  slh_test_skip = 0;
  bool verifies = len != 0 && slh_verify(p, &fault_vt, key.pk_seed, key.pk_root,
                                         msg, sizeof(msg), sig, len);
  unsigned counted = slh_fault_count();
  bool ok = hit && (SLH_R_TWICE ? len == 0 && counted == 1
                                : len != 0 && verifies && counted == 0);
  printf("R derived once and skipped: %s  %s\n",
         len == 0 ? (counted ? "refused, counted" : "refused, NOT COUNTED")
                  : (verifies ? "a valid signature released (no SLH_R_TWICE)"
                              : "an invalid signature released"),
         ok ? "ok" : "FAIL");
  slh_fault_reset();
  STORE_WIPE();
  return !ok;
}
#endif

#if SLH_R_TWICE && SLH_HAVE_VERIFY
extern uint32_t slh_test_r_skip, slh_test_r_skipped, slh_test_r_reject;

// One redundant signature with the message's absorption skipped in the
// first `skips` derivations of R, or (`reject`) with pass 1's search
// passing over its first acceptable candidate; R into r.
static size_t r_run(const slh_params *p, const slh_hash_vt *vt,
                    const slh_key *key, const uint8_t *msg, size_t msg_len,
                    const uint8_t *opt, uint32_t skips, bool reject,
                    uint8_t *sig, uint8_t *r, bool *verifies, unsigned *counted,
                    uint32_t *skipped) {
  slh_fault_reset();
  STORE_WIPE();
  slh_test_r_skip = skips;
  slh_test_r_skipped = 0;
  slh_test_r_reject = reject;
  size_t len = slh_sign_checked(p, vt, SLH_SIGN_REDUNDANT, key, msg, msg_len,
                                opt, NULL, sig);
  *skipped = slh_test_r_skipped;
  slh_test_r_skip = 0;
  slh_test_r_reject = 0;
  *verifies = len != 0 && slh_verify(p, vt, key->pk_seed, key->pk_root, msg,
                                     msg_len, sig, len);
  *counted = slh_fault_count();
  memcpy(r, sig, p->n);
  slh_fault_reset();
  STORE_WIPE();
  return len;
}

// hardening.md H28 (gaps.md G33; G29, route F), each case a redundant
// signature:
//   a. the message's absorption skipped in the first two derivations of R,
//      the same skip at begin and at the switch to pass 2: they agree on an
//      R that does not depend on the message. With SLH_R_THRICE the final
//      check's derivation differs: refused, counted once. Without it the
//      signature is released and verifies, and two messages get the same R
//      (128s) or the same search (Bonsai): the gap;
//   b. skipped in all three: released, the countermeasure's limit (three
//      faults);
//   c. Bonsai: pass 1's search passes over its first acceptable candidate,
//      one fault. Pass 2's derivation and the final check's each replay the
//      search (they took pass 1's candidate before: a valid signature under
//      the next one, uncounted): refused, counted once.
static int r_thrice_test(void) {
  fault_vt.adrs_layout = FAULT_BACKEND.adrs_layout;
  fault_vt.msg_family = FAULT_BACKEND.msg_family;
  uint8_t seed[3 * SLH_MAX_N];
  for (int i = 0; i < 3 * SLH_MAX_N; i++) seed[i] = (uint8_t)(i * 5 + 9);
  const uint8_t msg[] = "SPHINCS-family benchmark message";
  uint8_t msg2[sizeof(msg)];
  memcpy(msg2, msg, sizeof(msg));
  msg2[0] ^= 1;
  static uint8_t sig[17408];
  g_calls = 0;
  g_fault_at = UINT64_MAX;
  struct {
    const char *name;
    const slh_params *p;
    const slh_hash_vt *vt;
    const uint8_t *opt;
  } sets[] = {
      {"128s", &FAULT_SET, &fault_vt, seed},
#if SLH_HAVE_BONSAI
      {"Bonsai", &slh_params_bonsai, &slh_hash_blake2, NULL},
#endif
  };
  bool ok = true;
  for (size_t i = 0; i < sizeof(sets) / sizeof(sets[0]); i++) {
    const slh_params *p = sets[i].p;
    const slh_hash_vt *vt = sets[i].vt;
    slh_key key;
    slh_keygen(p, vt, &key, seed, NULL);
    uint8_t r0[SLH_MAX_N], r1[SLH_MAX_N], r2[SLH_MAX_N];
    bool v0, v1, v2;
    unsigned c0, c1, c2;
    uint32_t k0, k1, k2;
    // a: two messages, the skip in the first two derivations of each.
    size_t l1 = r_run(p, vt, &key, msg, sizeof(msg), sets[i].opt, 2, false, sig,
                      r1, &v1, &c1, &k1);
    size_t l2 = r_run(p, vt, &key, msg2, sizeof(msg2), sets[i].opt, 2, false,
                      sig, r2, &v2, &c2, &k2);
    bool a = k1 == 2 && k2 == 2;
    if (SLH_R_THRICE) {
      a = a && l1 == 0 && l2 == 0 && c1 == 1 && c2 == 1;
    } else {
      a = a && l1 != 0 && l2 != 0 && v1 && v2 && c1 == 0 && c2 == 0;
    }
    printf("%s, R's message skipped in two derivations: %s  %s\n", sets[i].name,
           l1 == 0 ? (c1 == 1 ? "refused, counted" : "refused, MISCOUNTED")
                   : (v1 ? "a valid signature released (no SLH_R_THRICE)"
                         : "an invalid signature released"),
           a ? "ok" : "FAIL");
    ok &= a;
    // b: the limit.
    size_t l0 = r_run(p, vt, &key, msg, sizeof(msg), sets[i].opt, 3, false, sig,
                      r0, &v0, &c0, &k0);
    bool b = SLH_R_THRICE ? k0 == 3 && l0 != 0 && v0 && c0 == 0 : true;
    if (SLH_R_THRICE) {
      printf("%s, skipped in all three: %s  %s\n", sets[i].name,
             l0 != 0 && v0 ? "released (the limit: three faults)" : "refused",
             b ? "ok" : "FAIL");
    }
    ok &= b;
  }
#if SLH_HAVE_BONSAI
  {
    // c.
    const slh_params *p = &slh_params_bonsai;
    slh_key key;
    slh_keygen(p, &slh_hash_blake2, &key, seed, NULL);
    uint8_t rg[SLH_MAX_N], rf[SLH_MAX_N];
    bool vg, vf;
    unsigned cg, cf;
    uint32_t kg, kf;
    size_t lg = r_run(p, &slh_hash_blake2, &key, msg, sizeof(msg), NULL, 0,
                      false, sig, rg, &vg, &cg, &kg);
    size_t lf = r_run(p, &slh_hash_blake2, &key, msg, sizeof(msg), NULL, 0,
                      true, sig, rf, &vf, &cf, &kf);
    // Pass 2's derivation replays the search: refused whatever SLH_R_THRICE.
    bool c = lg != 0 && vg && cg == 0 && lf == 0 && cf == 1;
    (void)vf;
    (void)rg;
    (void)rf;
    printf("Bonsai, pass 1's first acceptable R passed over: %s  %s\n",
           lf == 0 ? (cf == 1 ? "refused, counted" : "refused, MISCOUNTED")
                   : "A VALID SIGNATURE UNDER THE NEXT R",
           c ? "ok" : "FAIL");
    ok &= c;
  }
#endif
  return !ok;
}
#endif

#if SLH_HARDEN_LOCKOUT && SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP
// hardening.md H3: the lockout is read again as a word at begin and at every
// step. A locked signer whose begin branch is skipped still refuses; a
// session whose step finds the lockout reached (another signature's
// detections between its steps) ends, uncounted.
static int lockout_test(void) {
  const slh_params *p = &FAULT_SET;
  fault_vt.adrs_layout = FAULT_BACKEND.adrs_layout;
  fault_vt.msg_family = FAULT_BACKEND.msg_family;
  uint8_t seed[3 * SLH_MAX_N];
  for (int i = 0; i < 3 * SLH_MAX_N; i++) seed[i] = (uint8_t)(i * 3 + 7);
  const uint8_t msg[] = "SPHINCS-family benchmark message";
  static uint8_t sig[17408], other[17408];
  slh_key key;
  slh_keygen(p, &fault_vt, &key, seed, NULL);
  slh_fault_reset();
  STORE_WIPE();
  g_calls = 0;
  g_fault_at = UINT64_MAX;
  (void)slh_sign_checked(p, &fault_vt, SLH_SIGN_REDUNDANT, &key, msg,
                         sizeof(msg), seed, NULL, sig);
  uint64_t calls = g_calls;
  // A detection per faulted signature (a quarter in: pass 1's FORS trees).
  unsigned guard = 0;
  while (slh_fault_count() < SLH_FAULT_LIMIT - 1 && guard++ < 16) {
    g_calls = 0;
    g_fault_at = calls / 4;
    (void)slh_sign_checked(p, &fault_vt, SLH_SIGN_REDUNDANT, &key, msg,
                           sizeof(msg), seed, NULL, other);
    g_fault_at = UINT64_MAX;
  }
  // One under the limit: a session begins; between its steps another
  // signature's detection reaches the limit.
  slh_sign_session st;
  bool begun =
      slh_sign_begin(&st, p, &fault_vt, &key, msg, sizeof(msg), seed, NULL, sig,
                     SLH_STEPS_FORS_TREES | SLH_STEPS_REDUNDANT);
  int r = begun ? slh_sign_step(&st) : -1;
  g_calls = 0;
  g_fault_at = calls / 4;
  (void)slh_sign_checked(p, &fault_vt, SLH_SIGN_REDUNDANT, &key, msg,
                         sizeof(msg), seed, NULL, other);
  g_fault_at = UINT64_MAX;
  unsigned at_limit = slh_fault_count();
  int r2 = slh_sign_step(&st);
  bool ended = begun && r == 1 && r2 == -1 && slh_fault_count() == at_limit &&
               at_limit >= SLH_FAULT_LIMIT;
  (void)slh_sign_finish(&st);
  // Locked: the begin branch skipped, the word still refuses.
  slh_test_skip = 256;
  slh_test_hits = 0;
  bool refused =
      !slh_sign_begin(&st, p, &fault_vt, &key, msg, sizeof(msg), seed, NULL,
                      sig, SLH_STEPS_FORS_TREES | SLH_STEPS_REDUNDANT) &&
      (slh_test_hits & 256) != 0;
  slh_test_skip = 0;
  bool ok = ended && refused;
  printf(
      "lockout read again: a session ends at the limit %s; the begin "
      "branch skipped %s  %s\n",
      ended ? "uncounted" : "NOT", refused ? "still refused" : "UNLOCKED",
      ok ? "ok" : "FAIL");
  slh_fault_reset();
  STORE_WIPE();
  return !ok;
}
#endif

#if SLH_HAVE_REDUNDANT && SLH_WHOLE_UNIT_CHECK && !SLH_REDUNDANT_PER_STEP && \
    !SLH_COUNT_REFUSALS
// hardening.md H4, H6, H7: what the caller changes is told before the work that
// could be faulted, and refused uncounted; a mismatch after that counts. A
// message changed after the pass switch does not excuse a pass-2 fault; a
// buffer swapped between steps and a top cache swapped between the passes
// are refused uncounted.
static int caller_changes_test(void) {
  const slh_params *p = &FAULT_SET;
  fault_vt.adrs_layout = FAULT_BACKEND.adrs_layout;
  fault_vt.msg_family = FAULT_BACKEND.msg_family;
  uint8_t seed[3 * SLH_MAX_N];
  for (int i = 0; i < 3 * SLH_MAX_N; i++) seed[i] = (uint8_t)(i * 9 + 2);
  uint8_t msg[] = "SPHINCS-family benchmark message";
  static uint8_t sig[17408], sig2[17408];
  static uint8_t cache[1u << 16], cache2[1u << 16];
  slh_key key;
  slh_keygen(p, &fault_vt, &key, seed, cache);
  memcpy(cache2, cache, sizeof(cache));
  cache2[0] ^= 1;
  slh_fault_reset();
  STORE_WIPE();
  g_calls = 0;
  g_fault_at = UINT64_MAX;
  (void)slh_sign_checked(p, &fault_vt, SLH_SIGN_REDUNDANT, &key, msg,
                         sizeof(msg), seed, NULL, sig);
  uint64_t calls = g_calls / 2;  // one pass
  bool counted_fault = false, swap_buf = false, swap_cache = false;
  for (int how = 0; how < 3; how++) {
    slh_fault_reset();
    STORE_WIPE();
    slh_sign_session st;
    g_calls = 0;
    // how 0: a fault in pass 2 (three quarters in).
    g_fault_at = how == 0 ? calls + calls / 2 : UINT64_MAX;
    int r = slh_sign_begin(&st, p, &fault_vt, &key, msg, sizeof(msg), seed,
                           how == 2 ? cache : NULL, sig,
                           SLH_STEPS_FORS_TREES | SLH_STEPS_REDUNDANT)
                ? 1
                : -1;
    unsigned k = 0;
    while (r == 1) {
      if (how == 0 && k == st.pass_steps + 1u) msg[0] ^= 1;  // after the switch
      if (how == 1 && k == st.pass_steps + 2u) {
        memcpy(sig2, sig, sizeof(sig2));
        sig2[2] ^= 1;  // the new buffer differs in what was released (R)
        slh_sign_set_output(&st, sig2);
      }
      if (how == 2 && k == st.pass_steps) st.top_cache = cache2;
      r = slh_sign_step(&st);
      k++;
    }
    size_t l = slh_sign_finish(&st);
    g_fault_at = UINT64_MAX;
    unsigned c = slh_fault_count();
    if (how == 0) {
      msg[0] ^= 1;
      counted_fault = r == -1 && l == 0 && c == 1;
    }
    if (how == 1) swap_buf = r == -1 && l == 0 && c == 0;
    if (how == 2) swap_cache = r == -1 && l == 0 && c == 0;
  }
  bool ok = counted_fault && swap_buf && swap_cache;
  printf(
      "caller changes told first: a pass-2 fault with the message changed "
      "%s; a swapped buffer %s; a swapped top cache %s  %s\n",
      counted_fault ? "counted" : "NOT COUNTED",
      swap_buf ? "refused, uncounted" : "MISCOUNTED",
      swap_cache ? "refused, uncounted" : "MISCOUNTED", ok ? "ok" : "FAIL");
  slh_fault_reset();
  STORE_WIPE();
  return !ok;
}
#endif

#if SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP && SLH_WHOLE_UNIT_CHECK
// The layer trees (hardening.md H21), each case a redundant signature:
//   A. the store of the first H call of layer 0's outermost cut level
//      skipped in every computation (repeat bit 8): the parents are written
//      in each pass's random order, so the passes differ; refused, counted
//      (the level was copied in index order at a fixed point: one skipped
//      store there in each pass released a signature whose layer above
//      signed a wrong root, nothing counted);
//   B. Bonsai: the first derivation of each pruned-level surrogate wrong in
//      every computation (repeat bit 4): its second derivation differs;
//      refused, counted (derived once, both passes and the verifier agreed
//      on the wrong root and the signature was released, nothing counted);
//   C. the top unit's root computed wrong (hook 2048), with a top cache
//      checked at begin and unchanged: counted (a pass-1 top refusal was
//      never counted: free tries); a wrong cache at begin is the caller's,
//      refused there uncounted.
extern uint32_t slh_test_repeat, slh_test_repeat_hits;
static int layer_routes_test(void) {
  const slh_params *p = &FAULT_SET;
  fault_vt.adrs_layout = FAULT_BACKEND.adrs_layout;
  fault_vt.msg_family = FAULT_BACKEND.msg_family;
  uint8_t seed[3 * SLH_MAX_N];
  for (int i = 0; i < 3 * SLH_MAX_N; i++) seed[i] = (uint8_t)(i * 3 + 1);
  const uint8_t msg[] = "SPHINCS-family benchmark message";
  static uint8_t sig[17408], cache[1u << 16];
  slh_key key;
  slh_keygen(p, &fault_vt, &key, seed, cache);
  g_calls = 0;
  g_fault_at = UINT64_MAX;
  bool ok = true;
  // A, over 16 messages each. Without the second hash of every level
  // (SLH_TREE_RECHECK) the passes agree on the wrong parent only where
  // their random orders put the same one first (1/16 for 128s's 16 parents
  // at that level: the shuffle's limit, gaps.md G31), and every refusal is
  // counted. With it the store skipped, or the H output wrong, is refused
  // every time (hardening.md H29); the output and its second hash wrong
  // alike, two faults a pass, is the limit that is left. A whole part of
  // the tree never built, or built from another part's leaves (the passes
  // agreed 1 time in 32), is refused every time by the count and sum of
  // the leaves built.
  size_t l = 0;
  static const struct {
    uint32_t bits;
    const char *what;
    bool checked;
  } routes[] = {
      {8, "a fixed-point store skipped", true},
      {16, "a fixed-point H output wrong", true},
      {16 | 128, "an H output and its second hash wrong alike", false},
      {32768, "a part of 16 leaves never built", true},
      {65536, "a part built from its neighbour's leaves", true},
  };
  // (The shuffled build's: none of it with SLH_SHUFFLE_LEAVES off.)
  for (size_t i = 0;
       SLH_SHUFFLE_LEAVES && i < sizeof(routes) / sizeof(routes[0]); i++) {
    uint32_t need = SLH_TREE_RECHECK ? routes[i].bits : routes[i].bits & ~128u;
    unsigned released = 0, refused = 0, uncounted = 0, hits = 0;
    for (int t = 0; t < 16; t++) {
      uint8_t mt[sizeof(msg)];
      memcpy(mt, msg, sizeof(msg));
      mt[0] ^= (uint8_t)t;
      slh_fault_reset();
      STORE_WIPE();
      slh_test_repeat = routes[i].bits;
      slh_test_repeat_hits = 0;
      l = slh_sign_checked(p, &fault_vt, SLH_SIGN_REDUNDANT, &key, mt,
                           sizeof(mt), seed, NULL, sig);
      slh_test_repeat = 0;
      hits += (slh_test_repeat_hits & need) == need;
      if (l) {
        released++;
      } else {
        refused++;
        uncounted += slh_fault_count() == 0;
      }
    }
    bool every = SLH_TREE_RECHECK && routes[i].checked;
    bool a =
        hits == 16 && uncounted == 0 && (every ? released == 0 : released <= 6);
    printf(
        "layer tree, %s in every pass: %u of 16 refused (%u uncounted), "
        "%u released (%s)  %s\n",
        routes[i].what, refused, uncounted, released,
        every ? "every one caught: SLH_TREE_RECHECK"
              : "the shuffle's limit, G31",
        a ? "ok" : "FAIL");
    ok &= a;
  }
#if SLH_HAVE_BONSAI
  // B.
  {
    const slh_params *pb = &slh_params_bonsai;
    slh_key kb;
    slh_keygen(pb, &slh_hash_blake2, &kb, seed, NULL);
    slh_fault_reset();
    STORE_WIPE();
    slh_test_repeat = 4;
    slh_test_repeat_hits = 0;
    l = slh_sign_checked(pb, &slh_hash_blake2, SLH_SIGN_REDUNDANT, &kb, msg,
                         sizeof(msg), NULL, NULL, sig);
    slh_test_repeat = 0;
    bool b = (slh_test_repeat_hits & 4) && l == 0 && slh_fault_count() >= 1;
    printf(
        "Bonsai, a pruned-level surrogate wrong in every pass: %s  %s\n",
        l ? "RELEASED"
          : (slh_fault_count() ? "refused, counted" : "refused, NOT COUNTED"),
        b ? "ok" : "FAIL");
    ok &= b;
  }
#endif
  // C.
  slh_fault_reset();
  STORE_WIPE();
  slh_test_skip = 2048;
  slh_test_hits = 0;
  l = slh_sign_checked(p, &fault_vt, SLH_SIGN_REDUNDANT, &key, msg, sizeof(msg),
                       seed, cache, sig);
  slh_test_skip = 0;
  bool c = (slh_test_hits & 2048) && l == 0 && slh_fault_count() == 1;
  slh_fault_reset();
  STORE_WIPE();
  cache[0] ^= 1;
  size_t lw = slh_sign_checked(p, &fault_vt, SLH_SIGN_REDUNDANT, &key, msg,
                               sizeof(msg), seed, cache, sig);
  cache[0] ^= 1;
  bool cw = lw == 0 && slh_fault_count() == 0;
  printf("top unit: a wrong root %s; a wrong cache at begin %s  %s\n",
         c ? "refused, counted" : "NOT COUNTED",
         cw ? "refused, uncounted" : "MISCOUNTED", c && cw ? "ok" : "FAIL");
  ok &= c && cw;
  slh_fault_reset();
  STORE_WIPE();
  return !ok;
}
#endif

#if SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP && SLH_WHOLE_UNIT_CHECK && \
    SLH_SHUFFLE_SUBTREES
// The FORS trees (hardening.md H30, gaps.md G32), 16 redundant signatures a
// case, the fault at a fixed point of each pass's first FORS tree:
//   a. the first subtree it builds gets a wrong root (repeat bit 1024): the
//      passes agree only where both built the same tree and the same
//      subtree there (1 in 32 k); else refused and counted. A FORS tree was
//      built in index order, and the passes agreed whenever they built the
//      same tree (1 in k);
//   b. above the subtrees, the first H call of the first cut level (bit 512
//      moves the layer tree's hooks here): its store skipped (8), its
//      output wrong (16): with SLH_TREE_RECHECK refused every time;
//   c. that output and its second hash wrong alike (16 and 128): two faults
//      a pass, the limit that is left.
extern uint32_t slh_test_repeat, slh_test_repeat_hits;
static int fors_routes_test(void) {
  const slh_params *p = &FAULT_SET;
  fault_vt.adrs_layout = FAULT_BACKEND.adrs_layout;
  fault_vt.msg_family = FAULT_BACKEND.msg_family;
  uint8_t seed[3 * SLH_MAX_N];
  for (int i = 0; i < 3 * SLH_MAX_N; i++) seed[i] = (uint8_t)(i * 3 + 1);
  const uint8_t msg[] = "SPHINCS-family benchmark message";
  static uint8_t sig[17408];
  slh_key key;
  slh_keygen(p, &fault_vt, &key, seed, NULL);
  g_calls = 0;
  g_fault_at = UINT64_MAX;
  static const struct {
    uint32_t bits;
    const char *what;
    bool checked;
  } routes[] = {
      {1024, "a subtree's root wrong", false},
      {512 | 8, "a store above the subtrees skipped", true},
      {512 | 16, "an H output above the subtrees wrong", true},
      {512 | 16 | 128, "an H output and its second hash wrong alike", false},
  };
  bool ok = true;
  for (size_t i = 0; i < sizeof(routes) / sizeof(routes[0]); i++) {
    uint32_t act = routes[i].bits & ~512u;
    uint32_t need = SLH_TREE_RECHECK ? act : act & ~128u;
    unsigned released = 0, refused = 0, uncounted = 0, hits = 0;
    for (int t = 0; t < 16; t++) {
      uint8_t mt[sizeof(msg)];
      memcpy(mt, msg, sizeof(msg));
      mt[0] ^= (uint8_t)t;
      slh_fault_reset();
      STORE_WIPE();
      slh_test_repeat = routes[i].bits;
      slh_test_repeat_hits = 0;
      size_t l = slh_sign_checked(p, &fault_vt, SLH_SIGN_REDUNDANT, &key, mt,
                                  sizeof(mt), seed, NULL, sig);
      slh_test_repeat = 0;
      hits += (slh_test_repeat_hits & need) == need;
      if (l) {
        released++;
      } else {
        refused++;
        uncounted += slh_fault_count() == 0;
      }
    }
    bool every = SLH_TREE_RECHECK && routes[i].checked;
    bool a =
        hits == 16 && uncounted == 0 && (every ? released == 0 : released <= 3);
    printf(
        "FORS tree, %s in every pass: %u of 16 refused (%u uncounted), %u "
        "released (%s)  %s\n",
        routes[i].what, refused, uncounted, released,
        every ? "every one caught: SLH_TREE_RECHECK" : "the orders' limit, G32",
        a ? "ok" : "FAIL");
    ok &= a;
  }
  slh_fault_reset();
  STORE_WIPE();
  return !ok;
}
#endif

#if SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP && SLH_WHOLE_UNIT_CHECK && \
    SLH_FINAL_VERIFY
// The root-hash route (gaps.md G4 and G23; hardening.md H29): the last hash
// a root comes from sits at a fixed point of its unit that no order moves,
// and the verifier makes it with the same code, so the same fault in pass
// 1, pass 2 and the verifier made the key above sign a wrong value: three
// faults. Each case a redundant signature with that hash wrong in every
// computation:
//   a. the FORS public key (repeat bit 2048): hashed twice in each pass
//      (SLH_TREE_RECHECK), refused and counted; without it released, and
//      the signature does not verify (the bottom WOTS key signed a wrong
//      FORS key);
//   b. its second hash wrong alike (and 4096): released, the limit (five
//      faults);
//   c. Bonsai, the hash of a lower layer's last pruned level (8192), and
//      d. its second hash alike (and 16384): the same.
extern uint32_t slh_test_repeat, slh_test_repeat_hits;
static int root_hash_test(void) {
  fault_vt.adrs_layout = FAULT_BACKEND.adrs_layout;
  fault_vt.msg_family = FAULT_BACKEND.msg_family;
  uint8_t seed[3 * SLH_MAX_N];
  for (int i = 0; i < 3 * SLH_MAX_N; i++) seed[i] = (uint8_t)(i * 7 + 3);
  const uint8_t msg[] = "SPHINCS-family benchmark message";
  static uint8_t sig[17408];
  g_calls = 0;
  g_fault_at = UINT64_MAX;
  static const struct {
    const char *what;
    uint32_t bits;
    bool bonsai, checked;
  } cases[] = {
      {"the FORS public key's hash wrong", 2048, false, true},
      {"the FORS public key's hash and its second wrong alike", 2048 | 4096,
       false, false},
#if SLH_HAVE_BONSAI
      {"Bonsai, a pruned level's hash wrong", 8192, true, true},
      {"Bonsai, a pruned level's hash and its second wrong alike", 8192 | 16384,
       true, false},
#endif
  };
  bool ok = true;
  for (size_t i = 0; i < sizeof(cases) / sizeof(cases[0]); i++) {
    const slh_params *p = &FAULT_SET;
    const slh_hash_vt *vt = &fault_vt;
    const uint8_t *opt = seed;
#if SLH_HAVE_BONSAI
    if (cases[i].bonsai) {
      p = &slh_params_bonsai;
      vt = &slh_hash_blake2;
      opt = NULL;
    }
#endif
    slh_key key;
    slh_keygen(p, vt, &key, seed, NULL);
    uint32_t need =
        SLH_TREE_RECHECK ? cases[i].bits : cases[i].bits & ~(4096u | 16384u);
    slh_fault_reset();
    STORE_WIPE();
    slh_test_repeat = cases[i].bits;
    slh_test_repeat_hits = 0;
    size_t l = slh_sign_checked(p, vt, SLH_SIGN_REDUNDANT, &key, msg,
                                sizeof(msg), opt, NULL, sig);
    slh_test_repeat = 0;
    bool hit = (slh_test_repeat_hits & need) == need;
    bool valid = l != 0 && slh_verify(p, vt, key.pk_seed, key.pk_root, msg,
                                      sizeof(msg), sig, l);
    unsigned counted = slh_fault_count();
    bool caught = SLH_TREE_RECHECK && cases[i].checked;
    bool good = hit && (caught ? l == 0 && counted == 1
                               : l != 0 && !valid && counted == 0);
    printf("root hash, %s in both passes and the verifier: %s  %s\n",
           cases[i].what,
           l == 0 ? (counted == 1 ? "refused, counted" : "refused, MISCOUNTED")
                  : (valid ? "released, VALID"
                           : "released, a key signed a wrong value"),
           good ? "ok" : "FAIL");
    ok &= good;
  }
  slh_fault_reset();
  STORE_WIPE();
  return !ok;
}
#endif

#if SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP && SLH_WHOLE_UNIT_CHECK && \
    SLH_FINAL_VERIFY && SLH_HAVE_BONSAI
// The WOTS+C encoding's input (hardening.md H32): the search
// and the verifier each copied the value to sign once into the input of
// the encoding hash, so that copy not made in pass 1, pass 2 and the
// verifier gave a counter and a digit vector that do not depend on the
// value: three faults. Bonsai, 8 messages, the bottom layer's key, the
// input left zeros in every computation:
//   a. in the search and the verifier's hash (repeat bit 131072): the
//      accepted encoding is hashed again from an input of its own
//      (SLH_DECODE_TWICE), refused and counted every time; without it
//      released wherever the first-counter scan passes, and the signature
//      does not verify (the key signed a digit vector of another value);
//   b. in the second hashes too (and 262144): the same as without, the
//      limit (six faults).
static int wotsc_input_test(void) {
  uint8_t seed[3 * SLH_MAX_N];
  for (int i = 0; i < 3 * SLH_MAX_N; i++) seed[i] = (uint8_t)(i * 7 + 3);
  static uint8_t sig[17408];
  g_calls = 0;
  g_fault_at = UINT64_MAX;
  const slh_params *p = &slh_params_bonsai;
  const slh_hash_vt *vt = &slh_hash_blake2;
  slh_key key;
  slh_keygen(p, vt, &key, seed, NULL);
  bool ok = true;
  for (int both = 0; both < 2; both++) {
    uint32_t bits = both ? 131072u | 262144u : 131072u;
    uint32_t need = SLH_DECODE_TWICE ? bits : 131072u;
    bool caught = SLH_DECODE_TWICE && !both;
    unsigned refused = 0, leaked = 0, bad = 0;
    for (unsigned t = 0; t < 8; t++) {
      uint8_t msg[32];
      memset(msg, (int)(0x40 + t), sizeof(msg));
      slh_fault_reset();
      STORE_WIPE();
      slh_test_repeat = bits;
      slh_test_repeat_hits = 0;
      size_t l = slh_sign_checked(p, vt, SLH_SIGN_REDUNDANT, &key, msg,
                                  sizeof(msg), NULL, NULL, sig);
      slh_test_repeat = 0;
      bool hit = (slh_test_repeat_hits & need) == need;
      bool valid = l != 0 && slh_verify(p, vt, key.pk_seed, key.pk_root, msg,
                                        sizeof(msg), sig, l);
      unsigned counted = slh_fault_count();
      if (l == 0 && counted == 1) refused++;
      if (l != 0 && !valid && counted == 0) leaked++;
      // Released and verifying, or a miscount: never.
      if (!hit || valid || (l == 0) != (counted == 1)) bad++;
    }
    bool good =
        bad == 0 && (caught ? refused == 8 : leaked != 0 && refused != 8);
    printf(
        "WOTS+C input left zeros in both passes and the verifier%s: "
        "%u of 8 refused and counted, %u released (a key signed a wrong "
        "value)%s  %s\n",
        both ? ", second hashes too" : "", refused, leaked,
        bad ? ", UNEXPECTED" : "", good ? "ok" : "FAIL");
    ok &= good;
  }
  slh_fault_reset();
  STORE_WIPE();
  return !ok;
}
#endif

#if SLH_WOTSC_FIRST && SLH_HAVE_VERIFY && \
    (SLH_HAVE_BONSAI || SLH_HAVE_LEANSPHINCS160)
bool slh_test_wotsc_enc(const slh_params *p, const slh_hash_vt *vt,
                        const uint8_t *pk_seed, unsigned layer, uint64_t tree,
                        uint32_t keypair, const uint8_t *msg, uint32_t c,
                        bool *second);
bool slh_test_wotsc_mask(const slh_params *p, const uint8_t enc[32]);
uint32_t slh_test_wotsc_not_first(const slh_params *p, const slh_hash_vt *vt,
                                  const uint8_t *pk_seed, unsigned layer,
                                  uint64_t tree, uint32_t keypair,
                                  const uint8_t *msg, uint32_t c);
extern uint32_t slh_test_repeat, slh_test_repeat_hits;

static uint64_t wf_state = 0x9E3779B97F4A7C15u;
static uint32_t wf_rand(void) {
  wf_state ^= wf_state << 13;
  wf_state ^= wf_state >> 7;
  wf_state ^= wf_state << 17;
  return (uint32_t)(wf_state >> 32);
}

// Writes digit value v (lw bits) at bit offset off, most significant first.
static void wf_put(uint8_t *enc, unsigned off, unsigned lw, unsigned v) {
  for (unsigned i = 0; i < lw; i++) {
    unsigned b = off + i;
    uint8_t m = (uint8_t)(0x80u >> (b % 8));
    if ((v >> (lw - 1 - i)) & 1u) {
      enc[b / 8] |= m;
    } else {
      enc[b / 8] &= (uint8_t)~m;
    }
  }
}

// hardening.md H23, the first-counter scan of the signer's final verification:
//   - the scan's test (wotsc_reject_mask) and the search's agree on every
//     encoding hashed below, and on built ones: acceptable, one digit up,
//     one digit moved (still acceptable), a leading zero bit set;
//   - per key, with c1 and c2 its first two acceptable counters: the scan
//     passes at c1 and at every counter up to c1 (0, 255, 256, 257 where
//     below c1: the Bonsai hash keeps a prefix per 256 counters), refuses
//     at c1 + 1 and c2, and refuses a counter past the search's limit;
//   - a signature whose first acceptable counter every pass passed over
//     (repeat bit 32): the passes agree and the signature verifies, so
//     only the scan refuses it; counted.
static int wotsc_first_test(void) {
  struct {
    const slh_params *p;
    const slh_hash_vt *vt;
  } sets[] = {
#if SLH_HAVE_BONSAI
      {&slh_params_bonsai, &slh_hash_blake2},
#endif
#if SLH_HAVE_LEANSPHINCS160
      {&slh_params_leansphincs160, &slh_hash_keccak_c},
#endif
  };
  bool ok = true;
  for (size_t si = 0; si < sizeof(sets) / sizeof(sets[0]); si++) {
    const slh_params *p = sets[si].p;
    const slh_hash_vt *vt = sets[si].vt;
    const unsigned lw = p->wots.w == 4 ? 2 : p->wots.w == 8 ? 3 : 4;
    const unsigned len = p->wots.len, zero = p->wotsc_zero;
    uint8_t seed[SLH_MAX_N], msg[SLH_MAX_N];
    for (unsigned i = 0; i < p->n; i++) seed[i] = (uint8_t)(0xA5 ^ i);
    unsigned mismatch = 0, built = 0, keys = 0, low = 0, over = 0, bad = 0;
    // Built encodings.
    for (unsigned t = 0; t < 2000; t++) {
      uint8_t enc[32];
      for (unsigned i = 0; i < 32; i++) enc[i] = (uint8_t)wf_rand();
      for (unsigned b = 0; b < zero; b++) {
        enc[b / 8] &= (uint8_t)~(0x80u >> (b % 8));
      }
      unsigned d[128], sum = 0;
      for (unsigned i = 0; i < len; i++) {
        d[i] = wf_rand() % p->wots.w;
        sum += d[i];
      }
      // Move the sum to the target, a digit at a time.
      while (sum != p->wotsc_sum) {
        unsigned i = wf_rand() % len;
        if (sum < p->wotsc_sum && d[i] < p->wots.w - 1u) d[i]++, sum++;
        if (sum > p->wotsc_sum && d[i] > 0) d[i]--, sum--;
      }
      for (unsigned i = 0; i < len; i++) wf_put(enc, zero + i * lw, lw, d[i]);
      bool good = slh_test_wotsc_mask(p, enc);
      unsigned i = wf_rand() % len, j = (i + 1) % len;
      bool up = false, moved = true, lead = false;
      if (d[i] < p->wots.w - 1u) {
        wf_put(enc, zero + i * lw, lw, d[i] + 1);
        up = slh_test_wotsc_mask(p, enc);
        wf_put(enc, zero + i * lw, lw, d[i]);
      }
      if (d[i] < p->wots.w - 1u && d[j] > 0) {
        wf_put(enc, zero + i * lw, lw, d[i] + 1);
        wf_put(enc, zero + j * lw, lw, d[j] - 1);
        moved = slh_test_wotsc_mask(p, enc);
        wf_put(enc, zero + i * lw, lw, d[i]);
        wf_put(enc, zero + j * lw, lw, d[j]);
      }
      if (zero) {
        unsigned b = wf_rand() % zero;
        enc[b / 8] |= (uint8_t)(0x80u >> (b % 8));
        lead = slh_test_wotsc_mask(p, enc);
      }
      built++;
      if (!good || up || !moved || lead) mismatch++;
    }
    // Keys.
    for (unsigned k = 0; k < 24; k++, keys++) {
      for (unsigned i = 0; i < p->n; i++) msg[i] = (uint8_t)wf_rand();
      unsigned layer = k % p->d;
      uint64_t tree = wf_rand();
      uint32_t keypair = wf_rand() % 16;
      uint32_t c1 = UINT32_MAX, c2 = UINT32_MAX;
      for (uint32_t c = 0; c < (1u << 20) && c2 == UINT32_MAX; c++) {
        bool second;
        bool first = slh_test_wotsc_enc(p, vt, seed, layer, tree, keypair, msg,
                                        c, &second);
        if (first != second) mismatch++;
        if (first) {
          if (c1 == UINT32_MAX) {
            c1 = c;
          } else {
            c2 = c;
          }
        }
      }
      if (c2 == UINT32_MAX) {
        bad++;
        continue;
      }
      if (c1 < 256) low++;
      if (c1 > 257) over++;
#define NF(c) \
  slh_test_wotsc_not_first(p, vt, seed, layer, tree, keypair, msg, c)
      bool r = NF(c1) == 0 && NF(c1 + 1) != 0 && NF(c2) != 0 && NF(0) == 0 &&
               NF(1u << 20) != 0 && NF(UINT32_MAX) != 0;
      if (c1 > 255) r = r && NF(255) == 0 && NF(256) == 0;
      if (c1 > 257) r = r && NF(257) == 0;
#undef NF
      if (!r) bad++;
    }
    bool sok = mismatch == 0 && bad == 0 && low > 0 && over > 0;
    printf(
        "%s first counter: the two tests disagree on %u (%u built), %u of %u "
        "keys wrong (%u with c1 < 256, %u past 257)  %s\n",
        p->name, mismatch, built, bad, keys, low, over, sok ? "ok" : "FAIL");
    ok &= sok;
#if SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP && \
    ((SLH_WHOLE_UNIT_CHECK && SLH_FINAL_VERIFY) || !SLH_WHOLE_UNIT_CHECK)
    // A signature whose first acceptable counters were passed over.
    static uint8_t sig[17408];
    uint8_t kseed[3 * SLH_MAX_N];
    for (int i = 0; i < 3 * SLH_MAX_N; i++) kseed[i] = (uint8_t)(i * 7 + 3);
    const uint8_t m[] = "SPHINCS-family benchmark message";
    slh_key key;
    slh_keygen(p, vt, &key, kseed, NULL);
    slh_fault_reset();
    STORE_WIPE();
    slh_test_repeat = 32;
    slh_test_repeat_hits = 0;
    size_t l = slh_sign_checked(p, vt, SLH_SIGN_REDUNDANT, &key, m, sizeof(m),
                                NULL, NULL, sig);
    slh_test_repeat = 0;
    bool hit = (slh_test_repeat_hits & 32) != 0;
    bool g = hit && l == 0 && slh_fault_count() >= 1;
    printf(
        "%s, the first counter passed over in every pass: %s  %s\n", p->name,
        !hit ? "HOOK NOT HIT"
        : l  ? "RELEASED"
            : (slh_fault_count() ? "refused, counted" : "refused, NOT COUNTED"),
        g ? "ok" : "FAIL");
    ok &= g;
    slh_fault_reset();
    STORE_WIPE();
    // hardening.md H25: a counter whose digits sum to the target but whose
    // leading bit is set, taken by the search and the verifier alike (repeat
    // bit 64: the zero test skipped in both); the second decoding refuses it.
    if (p->wotsc_zero != 0) {
      slh_test_repeat = 64;
      slh_test_repeat_hits = 0;
      l = slh_sign_checked(p, vt, SLH_SIGN_REDUNDANT, &key, m, sizeof(m), NULL,
                           NULL, sig);
      slh_test_repeat = 0;
      bool zh = (slh_test_repeat_hits & 64) != 0;
      bool z = zh && l == 0 && slh_fault_count() >= 1;
      printf("%s, a counter with its zero bit set taken everywhere: %s  %s\n",
             p->name,
             !zh ? "HOOK NOT HIT"
             : l ? "RELEASED"
                 : (slh_fault_count() ? "refused, counted"
                                      : "refused, NOT COUNTED"),
             z ? "ok" : "FAIL");
      ok &= z;
      slh_fault_reset();
      STORE_WIPE();
    }
#endif
  }
  return !ok;
}
#endif

// hardening.md H24, the parameter set:
//   - each built set's digest is the table's (a mismatch prints the line to
//     put in slh_params.c);
//   - a copy of a set, exact or with wotsc_sum lower, is not admissible (the
//     pointer; the digest), and a key's set digest binds it: keygen and
//     signing under the copy are refused, signing under another built set
//     than the key's is refused and counted;
//   - a set changed after begin's checks, with its inverse kept (a fault
//     past begin's checks): the final check's digest refuses it, counted.
const slh_params *slh_test_admissible_set(size_t i);

static int params_test(void) {
  bool ok = true;
  size_t count = 0;
  for (size_t i = 0; slh_test_admissible_set(i) != NULL; i++, count++) {
    const slh_params *p = slh_test_admissible_set(i);
    uint8_t dg[32];
    bool adm = slh_params_inadmissible(p, dg) == 0;
    if (!adm) {
      printf("#define DIGEST_%s", p->name);
      for (int b = 0; b < 32; b++) printf("%s0x%02x", b ? ", " : " ", dg[b]);
      printf("\n");
    }
    ok &= adm;
  }
  printf("parameter sets: %zu, each admissible by its digest  %s\n", count,
         ok ? "ok" : "FAIL");
  const slh_params *p = &slh_params_128s;
  slh_params copy = *p, lower = *p;
  lower.k = (uint8_t)(p->k - 1);
  uint8_t dg[32];
  bool c1 = slh_params_inadmissible(&copy, dg) != 0 &&
            slh_params_inadmissible(&lower, dg) != 0;
  uint8_t seed[3 * SLH_MAX_N];
  for (int i = 0; i < 3 * SLH_MAX_N; i++) seed[i] = (uint8_t)(i * 5 + 1);
  slh_key key, bad;
  bool c2 = !slh_keygen(&lower, &slh_hash_sha2, &bad, seed, NULL) &&
            slh_keygen(p, &slh_hash_sha2, &key, seed, NULL);
  static uint8_t sig[SLH_MAX_SIG_BYTES];
  const uint8_t msg[] = "parameter set";
  slh_fault_reset();
  STORE_WIPE();
  size_t l = slh_sign_checked(&copy, &slh_hash_sha2, SLH_SIGN_REDUNDANT, &key,
                              msg, sizeof(msg), seed, NULL, sig);
  bool c3 = l == 0 && slh_fault_count() == 1;
#if SLH_HAVE_SHRINCS
  slh_fault_reset();
  STORE_WIPE();
  l = slh_sign_checked(&slh_params_shrincs, &slh_hash_sha2, SLH_SIGN_REDUNDANT,
                       &key, msg, sizeof(msg), seed, NULL, sig);
  c3 = c3 && l == 0 && slh_fault_count() == 1;
#endif
  printf(
      "a copy of a set, exact or changed: %s; keygen under it %s; signing "
      "under it or another set than the key's: %s  %s\n",
      c1 ? "not admissible" : "ADMITTED", c2 ? "refused" : "NOT REFUSED",
      c3 ? "refused, counted" : "NOT REFUSED OR NOT COUNTED",
      c1 && c2 && c3 ? "ok" : "FAIL");
  ok &= c1 && c2 && c3;
#if SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP && SLH_HAVE_VERIFY
  // Past begin's checks: the session's set swapped for one differing in
  // a field PK.root does not depend on (k), its inverse kept. The passes
  // and the verifier then agree; the final check's digest is what refuses.
  slh_fault_reset();
  STORE_WIPE();
  slh_sign_session st;
  bool c4 = false;
  if (slh_sign_begin(&st, p, &slh_hash_sha2, &key, msg, sizeof(msg), seed, NULL,
                     sig, SLH_STEPS_REDUNDANT)) {
    lower = *p;
    lower.wots.start = 1;  // only the chain order: the same keys, digest
                           // changed
    st.p = &lower;
    st.p_inv = ~(uintptr_t)&lower;
    int r;
    while ((r = slh_sign_step(&st)) > 0) {
    }
    size_t lf = r < 0 ? 0 : slh_sign_finish(&st);
    c4 = lf == 0 && slh_fault_count() >= 1;
    printf(
        "the set changed past begin's checks: %s  %s\n",
        lf ? "RELEASED"
           : (slh_fault_count() ? "refused, counted" : "refused, NOT COUNTED"),
        c4 ? "ok" : "FAIL");
  }
  ok &= c4;
#if SLH_MASK_OUTPUT
  // The same with the error word's set term zeroed (skip 65536): the gate
  // then passes, but the release key's own recomputation of the set still
  // differs, so what comes out is noise (hardening.md H33).
  slh_fault_reset();
  STORE_WIPE();
  bool c5 = false;
  if (slh_sign_begin(&st, p, &slh_hash_sha2, &key, msg, sizeof(msg), seed, NULL,
                     sig, SLH_STEPS_REDUNDANT)) {
    st.p = &lower;
    st.p_inv = ~(uintptr_t)&lower;
    slh_test_skip = 65536;
    slh_test_hits = 0;
    int r;
    while ((r = slh_sign_step(&st)) > 0) {
    }
    size_t lf = r < 0 ? 0 : slh_sign_finish(&st);
    bool hit = (slh_test_hits & 65536) != 0;
    slh_test_skip = 0;
    // Released (the gate passed with its word zeroed), but noise.
    c5 = hit && lf != 0 &&
         !slh_verify(p, &slh_hash_sha2, key.pk_seed, key.pk_root, msg,
                     sizeof(msg), sig, lf);
    printf("the same, the gate's set word zeroed: %s  %s\n",
           !hit ? "HOOK NOT HIT"
           : lf ? (c5 ? "released as noise" : "RELEASED, VERIFIES")
                : "refused",
           c5 ? "ok" : "FAIL");
  }
  ok &= c5;
#endif
#endif
#if SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP && SLH_HAVE_VERIFY
  // hardening.md H33, the backend: (a) a copy of a table, its bytes the
  // same, is not admissible (keygen refuses it; signing through it is
  // refused and counted); (b) a key made on SHA-2, signed on SHAKE (another
  // family): refused and counted at begin; (c) an equivalent
  // implementation (sha2-opt for a key made on sha2): signs; (d) swapped
  // past begin's checks, its inverse kept, for a table that computes SHA-2's
  // functions but names another family (as a backend with the same tree
  // hash and other message functions would): the passes and the verifier
  // agree, the final check refuses it, counted.
  {
    static slh_hash_vt copy, other;
    copy = slh_hash_sha2;
    other = slh_hash_sha2;
    other.suite = 0x7E57A002u;
    slh_test_admit_backend(&other);
    slh_key k2, kc;
    bool a = !slh_keygen(p, &copy, &kc, seed, NULL);
    slh_fault_reset();
    STORE_WIPE();
    a = a && slh_sign_checked(p, &copy, SLH_SIGN_REDUNDANT, &key, msg,
                              sizeof(msg), seed, NULL, sig) == 0 &&
        slh_fault_count() == 1;
    slh_fault_reset();
    STORE_WIPE();
    bool b = slh_sign_checked(p, &slh_hash_shake, SLH_SIGN_REDUNDANT, &key,
                              msg, sizeof(msg), seed, NULL, sig) == 0 &&
             slh_fault_count() == 1;
    slh_fault_reset();
    STORE_WIPE();
    bool c = slh_sign_checked(p, &slh_hash_sha2_opt, SLH_SIGN_REDUNDANT, &key,
                              msg, sizeof(msg), seed, NULL, sig) != 0 &&
             slh_fault_count() == 0;
    slh_fault_reset();
    STORE_WIPE();
    bool d = false;
    slh_sign_session st;
    if (slh_keygen(p, &slh_hash_sha2, &k2, seed, NULL) &&
        slh_sign_begin(&st, p, &slh_hash_sha2, &k2, msg, sizeof(msg), seed,
                       NULL, sig, SLH_STEPS_REDUNDANT)) {
      st.hc.vt = &other;
      st.vt_inv = ~(uintptr_t)&other;
      int r;
      while ((r = slh_sign_step(&st)) > 0) {
      }
      size_t lf = r < 0 ? 0 : slh_sign_finish(&st);
      d = lf == 0 && slh_fault_count() >= 1;
    }
    printf(
        "backend: a copy of a table %s; another family than the key's %s; an "
        "equivalent implementation %s; another family past begin %s  %s\n",
        a ? "refused, counted" : "ADMITTED", b ? "refused, counted" : "NOT REFUSED",
        c ? "signs" : "REFUSED", d ? "refused, counted" : "RELEASED OR NOT COUNTED",
        a && b && c && d ? "ok" : "FAIL");
    ok &= a && b && c && d;
  }
#endif
  slh_fault_reset();
  STORE_WIPE();
  return !ok;
}

// hardening.md H8: the Rust signer's detections go through slh_fault_note: the
// one count in RAM (its lockout reads slh_fault_detections) and the store.
static int fault_note_test(void) {
  slh_fault_reset();
  STORE_WIPE();
#if SLH_FAULT_STORE
  uint32_t stored = g_store;
#endif
  slh_fault_note();
  slh_fault_note();
  bool ok = slh_fault_detections() == 2 && slh_fault_count() >= 2;
#if SLH_FAULT_STORE
  ok = ok && g_store == stored + 2;
  g_store = stored;
#endif
  printf("the other signer's detections: counted%s  %s\n",
         SLH_FAULT_STORE ? " and stored" : "", ok ? "ok" : "FAIL");
  slh_fault_reset();
  STORE_WIPE();
  return !ok;
}

#if SLH_FAULT_STORE
// A simulated persistent store: what the Optiga counter would hold.
void slh_fault_detected(uint32_t count) {
  (void)count;
  g_store++;
}
uint32_t slh_fault_persisted(void) { return g_store; }

// SLH_FAULT_STORE: detections add up across reboots (slh_fault_reset clears
// only the RAM count), signing is refused at SLH_FAULT_LIMIT_PERSISTENT,
// and a wipe (the store reset) allows it again.
static int fault_store_test(void) {
  const slh_params *p = &FAULT_SET;
  fault_vt.adrs_layout = FAULT_BACKEND.adrs_layout;
  fault_vt.msg_family = FAULT_BACKEND.msg_family;
  uint8_t seed[3 * SLH_MAX_N];
  for (int i = 0; i < 3 * SLH_MAX_N; i++) seed[i] = (uint8_t)(i * 13 + 5);
  const uint8_t msg[] = "SPHINCS-family benchmark message";
  static uint8_t sig[17408];
  slh_key key;
  slh_keygen(p, &fault_vt, &key, seed, NULL);
  g_calls = 0;
  g_fault_at = UINT64_MAX;
  g_store = 0;
  slh_fault_reset();
  size_t len = slh_sign_checked(p, &fault_vt, SLH_SIGN_REDUNDANT, &key, msg,
                                sizeof(msg), seed, NULL, sig);
  uint64_t calls = g_calls;
  bool ok = len != 0 && g_store == 0;
  // One faulted signature per boot, until the store reaches the limit.
  unsigned boots = 0;
  while (g_store < SLH_FAULT_LIMIT_PERSISTENT &&
         boots < 4 * SLH_FAULT_LIMIT_PERSISTENT) {
    slh_fault_reset();  // a reboot: the RAM count is gone
    g_calls = 0;
    // A quarter in: pass 1's FORS trees, caught by pass 2's comparison (at
    // the half, pass 1's top layer, PK.root would refuse it, a mismatch
    // counted only with SLH_COUNT_REFUSALS).
    g_fault_at = calls / 4;
    size_t got = slh_sign_checked(p, &fault_vt, SLH_SIGN_REDUNDANT, &key, msg,
                                  sizeof(msg), seed, NULL, sig);
    if (getenv("SLH_DEBUG")) {
      printf("  boot %u: len %zu, ram count %u, store %u, calls %llu/%llu\n",
             boots, got, (unsigned)slh_fault_count(), (unsigned)g_store,
             (unsigned long long)g_calls, (unsigned long long)calls);
    }
    g_fault_at = UINT64_MAX;
    boots++;
  }
  slh_fault_reset();
  uint32_t stored = g_store;
  bool locked = slh_sign_checked(p, &fault_vt, SLH_SIGN_REDUNDANT, &key, msg,
                                 sizeof(msg), seed, NULL, sig) == 0;
  g_store = 0;  // a wipe
  bool again = slh_sign_checked(p, &fault_vt, SLH_SIGN_REDUNDANT, &key, msg,
                                sizeof(msg), seed, NULL, sig) == len;
  ok = ok && stored >= SLH_FAULT_LIMIT_PERSISTENT &&
       boots <= SLH_FAULT_LIMIT_PERSISTENT && locked && again;
  printf(
      "persistent count: %u detections over %u boots, then signing %s; "
      "after a wipe %s  %s\n",
      (unsigned)stored, boots, locked ? "refused" : "ALLOWED",
      again ? "signs" : "REFUSED", ok ? "ok" : "FAIL");
  g_store = 0;
  slh_fault_reset();
  return !ok;
}
#endif

static double now(void) {
  struct timespec t;
  clock_gettime(CLOCK_MONOTONIC, &t);
  return t.tv_sec + t.tv_nsec * 1e-9;
}

int main(int argc, char **argv) {
  slh_test_admit_backend(&fault_vt);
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
      refused &=
          slh_sign_checked(&bad[i], &slh_hash_sha2, SLH_SIGN_VERIFIED, &key,
                           msg, sizeof(msg), key.pk_seed, NULL, sig) == 0;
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
        .k = 10,
        .a = 6,
    };
    const slh_hash_vt *w4vt[] = {&slh_hash_sha2, &slh_hash_sha2_hw_reseed,
                                 &slh_hash_sha2_opt, &slh_hash_shake};
    slh_test_admit(&w4);  // the test's own set (hardening.md H24)
    bool ok = slh_params_valid(&w4);
    size_t len0 = 0;
    for (size_t b = 0; b < 4 && ok; b++) {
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
      } else if (b < 3) {
        ok &= len == len0 && memcmp(sig, ref_sig, len) == 0;
      }
    }
    printf("w = 4 (64 chains, WOTS+C) on four backends: %s\n",
           ok ? "ok" : "FAIL");
    failed += !ok;
  }

  // FIPS 205 vs sphincsplus, deterministic (opt_rand = PK.seed).
  const slh_hash_vt *fips[] = {&slh_hash_sha2, &slh_hash_sha2_opt,
                               &slh_hash_sha2_small, &slh_hash_sha2_hw_reseed};
  for (int b = 0; b < 4; b++) {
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
      &slh_hash_sha2,    &slh_hash_sha2_opt,       &slh_hash_sha2_small,
      &slh_hash_shake,   &slh_hash_shake128,       &slh_hash_keccak,
      &slh_hash_blake2,  &slh_hash_sha2_hw_reseed,
#if SLH_HASH_BLAKE2S
      &slh_hash_blake2s,
#endif
  };
  const char *only = argc > 1 ? argv[1] : NULL;
  for (size_t i = 0; i < slh_params_count; i++) {
    const slh_params *p = slh_params_all[i];
    if (only && strcmp(only, p->name) != 0) continue;
    uint8_t *cache = malloc(slh_top_cache_bytes(p));
    for (size_t b = 0; b < sizeof(vts) / sizeof(vts[0]); b++) {
      slh_key key;
      if (!slh_backend_fits(p, vts[b])) {  // refused, not computed
        failed += slh_keygen(p, vts[b], &key, seed, cache);
        continue;
      }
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
      // The same signature in steps, a step per FORS tree (k + d steps) or
      // FORS in one (1 + d): with the top cache on every backend, without
      // it on one; progress ends at the total.
      {
        static uint8_t step_sig[17408];
        bool cached_too = vts[b] == &slh_hash_sha2_opt;
        for (int pass = 0; pass < (cached_too ? 4 : 2); pass++) {
          slh_sign_session st;
          slh_sign_steps mode =
              pass & 1 ? SLH_STEPS_FORS_ONCE : SLH_STEPS_FORS_TREES;
          unsigned want = (mode == SLH_STEPS_FORS_ONCE ? 1u : p->k) + p->d;
          memset(step_sig, 0xAA, sizeof(step_sig));
          bool sok = slh_sign_begin(&st, p, vts[b], &key, msg, sizeof(msg), opt,
                                    pass < 2 ? cache : NULL, step_sig, mode);
          uint32_t last = 0, steps = 0, total = st.total;
          int r = sok ? 1 : -1;
          while (r == 1) {
            r = slh_sign_step(&st);
            steps++;
            sok &= st.done > last || r == -1;
            last = st.done;
          }
          sok &= r == 0 && steps == want && last == total;
          size_t slen = slh_sign_finish(&st);
          sok &= slen == len && memcmp(step_sig, sig, len) == 0;
          printf("%-8s %-8s stepped (%s top cache, %s): %u steps, %s\n",
                 p->name, vts[b]->name, pass < 2 ? "with" : "without",
                 mode == SLH_STEPS_FORS_ONCE ? "FORS once" : "per FORS tree",
                 steps, sok ? "same signature" : "FAIL");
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
  // Steps: an unknown mode refused; an aborted session is zeroed and
  // refuses to continue.
  {
    slh_key key;
    slh_sign_session st;
    bool ok = true;
    slh_keygen(&slh_params_128s, &slh_hash_sha2, &key, seed, NULL);
    ok &=
        !slh_sign_begin(&st, &slh_params_128s, &slh_hash_sha2, &key, msg,
                        sizeof(msg), key.pk_seed, NULL, sig, (slh_sign_steps)4);
    ok &= slh_sign_begin(&st, &slh_params_128s, &slh_hash_sha2, &key, msg,
                         sizeof(msg), key.pk_seed, NULL, sig,
                         SLH_STEPS_FORS_TREES);
    ok &= slh_sign_step(&st) == 1;
    slh_sign_abort(&st);
    static const slh_sign_session zero;
    ok &= memcmp(&st, &zero, sizeof(st)) == 0;
    ok &= slh_sign_step(&st) == -1 && slh_sign_finish(&st) == 0;
    printf("stepped signing: an unknown mode refused, abort zeroes: %s\n",
           ok ? "ok" : "FAIL");
    failed += !ok;
  }
  // Every mode releases the plain signature.
  const slh_hash_vt *modes_vt[] = {
      &slh_hash_sha2_opt, &slh_hash_sha2_hw_reseed,
      &slh_hash_shake,    &slh_hash_blake2,
#if SLH_HASH_BLAKE2S
      &slh_hash_blake2s,
#endif
  };
  for (size_t i = 0; i < slh_params_count; i++) {
    const slh_params *p = slh_params_all[i];
    if (only && strcmp(only, p->name) != 0) continue;
    for (size_t b = 0; b < sizeof(modes_vt) / sizeof(modes_vt[0]); b++) {
      if (!slh_backend_fits(p, modes_vt[b])) continue;
      static uint8_t plain[17408];
      slh_key key;
      memcpy(opt, seed + 7, p->n);
      slh_keygen(p, modes_vt[b], &key, seed, NULL);
      size_t len =
          slh_sign(p, modes_vt[b], &key, msg, sizeof(msg), opt, NULL, plain);
      bool ok = len != 0;
      static const slh_sign_mode modes[] = {SLH_SIGN_REDUNDANT,
                                            SLH_SIGN_VERIFIED, SLH_SIGN_FAST};
      for (int m = 0; m < 3; m++) {
        size_t l = slh_sign_checked(p, modes_vt[b], modes[m], &key, msg,
                                    sizeof(msg), opt, NULL, sig);
        ok &= l == len && memcmp(sig, plain, len) == 0;
      }
      printf("%-8s %-11s every mode: %s\n", p->name, modes_vt[b]->name,
             ok ? "ok" : "FAIL");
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
    const slh_hash_vt *pv[] = {&slh_hash_sha2_opt, &slh_hash_sha2_hw_reseed,
                               &slh_hash_keccak, &slh_hash_blake2};
    for (size_t b = 0; b < 4; b++) {
      if (!slh_backend_fits(p, pv[b])) continue;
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
      // ZIP 274 binds its fixed paramHash and the mode (regular or
      // custody), not the profile, so an unpruned copy of its set has the
      // same key; test_bonsai checks the modes' keys against the reference.
      bool zip = p->msg_mode == SLH_MSG_ZIP274;
      bool separate = memcmp(unpruned.pk_seed, key.pk_seed, p->n) != 0;
      printf(
          "%-8s %-11s pruned signatures verify unpruned: %s, key separate "
          "from the unpruned profile: %s\n",
          p->name, pv[b]->name, ok ? "yes" : "NO",
          zip        ? "n/a (ZIP 274: by mode)"
          : separate ? "yes"
                     : "NO");
      failed += !ok || (!zip && !separate);
    }
  }
#if SLH_FAULT_STORE
  if (only != NULL && strcmp(only, "store") == 0) {
    failed += fault_store_test();
  }
#endif
  if (only == NULL || strcmp(only, "fault") == 0) {
    failed += fault_note_test();
    failed += fault_test();
    failed += two_fault_test();
#if SLH_HAVE_REDUNDANT && (SLH_WHOLE_UNIT_CHECK || SLH_REDUNDANT_PER_STEP)
    failed += release_checks_test();
#if SLH_HAVE_REDUNDANT && SLH_WHOLE_UNIT_CHECK && SLH_DECODE_TWICE
    failed += repeat_fault_test();
#endif
#endif
#if SLH_COUNT_REFUSALS && SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP
    failed += count_refusals_test();
#endif
#if SLH_MEMORY_CHECK && SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP
    failed += memory_window_test();
#endif
#if SLH_MASK_OUTPUT
    failed += mask_test();
#endif
#if SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP && SLH_MASK_OUTPUT
    failed += mask_key_test();
#endif
#if SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP && SLH_HAVE_VERIFY
    failed += r_twice_test();
#endif
#if SLH_R_TWICE && SLH_HAVE_VERIFY
    failed += r_thrice_test();
#endif
#if SLH_MASK_OUTPUT && SLH_R_TWICE && SLH_MEMORY_CHECK && !SLH_COUNT_REFUSALS
    failed += release_gate_test();
#endif
#if SLH_HARDEN_LOCKOUT && SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP
    failed += lockout_test();
#endif
#if SLH_HAVE_REDUNDANT && SLH_WHOLE_UNIT_CHECK && !SLH_REDUNDANT_PER_STEP && \
    !SLH_COUNT_REFUSALS
    failed += caller_changes_test();
#endif
#if SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP && SLH_WHOLE_UNIT_CHECK
    failed += layer_routes_test();
#endif
#if SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP && SLH_WHOLE_UNIT_CHECK && \
    SLH_SHUFFLE_SUBTREES
    failed += fors_routes_test();
#endif
#if SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP && SLH_WHOLE_UNIT_CHECK && \
    SLH_FINAL_VERIFY
    failed += root_hash_test();
#if SLH_HAVE_BONSAI
    failed += wotsc_input_test();
#endif
#endif
    failed += params_test();
#if SLH_WOTSC_FIRST && SLH_HAVE_VERIFY && \
    (SLH_HAVE_BONSAI || SLH_HAVE_LEANSPHINCS160)
    failed += wotsc_first_test();
#endif
#if SLH_SHUFFLE_FORS && SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP
    failed += fors_redraw_test();
#endif
#if SLH_SHUFFLE_FORS || SLH_SHUFFLE_WOTS || SLH_SHUFFLE_LEAVES || \
    SLH_SHUFFLE_CHAINS || SLH_SHUFFLE_SUBTREES
    failed += order_fault_test();
#endif
#if SLH_SHUFFLE_LEAVES || SLH_SHUFFLE_CHAINS
    failed += layer_order_test();
#endif
  }
  printf("%s\n", failed ? "FAILED" : "all ok");
  return failed != 0;
}
