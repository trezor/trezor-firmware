// Host test of slh_sign: SLH-DSA-SHA2-128s against the vendored
// sphincsplus byte for byte, then sign / verify / tamper for every
// parameter set with every backend (the HASH peripheral on a mock), and
// (`fault`) the fault countermeasures: one fault in each unit of each pass,
// faults that repeat in both passes, R, memory errors, the top root.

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
#define FAULT_BACKEND slh_hash_keccak_c
#define FAULT_NAME "keccak-c-fault"
#define FAULT_SUITE SLH_SUITE_KECCAK_C
static uint64_t g_calls, g_fault_at = UINT64_MAX, g_fired;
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
// The wrapped backend's functions, its family too (key-binding.md); a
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

// The set the fault tests sign.
#define FAULT_SET slh_params_128s

// Faults whose output is all-zero or untouched, or the plain signature.
static bool zero_or(const uint8_t *sig, const uint8_t *good, size_t len) {
  bool zero = true, same = memcmp(sig, good, len) == 0;
  for (size_t j = 0; j < len; j++) zero &= sig[j] == 0;
  return zero || same;
}

// Stepped redundant signing with a fault at hash call `at`: whether the
// caller's buffer ever held a byte other than the plain signature's
// (checked after every step), and the step result.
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
  int r = slh_sign_begin(&st, p, &fault_vt, key, msg, msg_len, opt, NULL, sig,
                         SLH_STEPS_FORS_TREES | SLH_STEPS_REDUNDANT)
              ? 1
              : -1;
  *steps = 0;
  while (r == 1) {
    r = slh_sign_step(&st);
    (*steps)++;
    // What the caller can read between steps.
    for (size_t j = 0; j < len; j++) {
      released |= sig[j] != 0 && sig[j] != good[j];
    }
  }
  size_t l = slh_sign_finish(&st);
  g_fault_at = UINT64_MAX;
  released |= l != 0 && (l != len || memcmp(sig, good, len) != 0);
  released |= !zero_or(sig, good, len);
  *res = r;
  return released;
}

#if SLH_HAVE_REDUNDANT
// One fault in each unit of each pass (the hash call in the middle of the
// unit's step): the signature is refused, no earlier than that step, and
// at no step does the caller's buffer hold a byte other than the plain
// signature's, so the faulted unit is never written.
static int unit_fault_test(void) {
  const slh_params *p = &FAULT_SET;
  fault_vt.adrs_layout = FAULT_BACKEND.adrs_layout;
  fault_vt.msg_family = FAULT_BACKEND.msg_family;
  uint8_t seed[3 * SLH_MAX_N];
  for (int i = 0; i < 3 * SLH_MAX_N; i++) seed[i] = (uint8_t)(i * 13 + 5);
  const uint8_t msg[] = "SPHINCS-family benchmark message";
  static uint8_t good[SLH_MAX_SIG_BYTES], sig[SLH_MAX_SIG_BYTES];
  slh_key key;
  slh_keygen(p, &fault_vt, &key, seed, NULL);
  g_fault_at = UINT64_MAX;
  size_t len = slh_sign(p, &fault_vt, &key, msg, sizeof(msg), seed, NULL, good);
  // The hash calls made up to each step of a redundant signature.
  unsigned units = p->k + p->d, n = 0;
  static uint64_t at[2 * (SLH_MAX_K + SLH_MAX_D) + 1];
  slh_sign_session st;
  g_calls = 0;
  int r = slh_sign_begin(&st, p, &fault_vt, &key, msg, sizeof(msg), seed, NULL,
                         sig, SLH_STEPS_FORS_TREES | SLH_STEPS_REDUNDANT)
              ? 1
              : -1;
  at[0] = g_calls;
  while (r == 1 && n < 2 * units) {
    r = slh_sign_step(&st);
    at[++n] = g_calls;
  }
  bool ok = r == 0 && n == 2 * units && slh_sign_finish(&st) == len &&
            memcmp(sig, good, len) == 0;
  unsigned refused = 0;
  for (unsigned s = 0; ok && s < 2 * units; s++) {
    uint64_t fired = g_fired;
    unsigned steps;
    bool released = stepped_released(p, &key, msg, sizeof(msg), seed, good, len,
                                     (at[s] + at[s + 1]) / 2, sig, &r, &steps);
    refused += !released && r == -1 && steps > s && g_fired == fired + 1;
  }
  ok = ok && refused == 2 * units;
  printf(
      "one fault in each unit of each pass: %u of %u refused, nothing "
      "faulty in the caller's buffer  %s\n",
      refused, 2 * units, ok ? "ok" : "FAIL");
  return !ok;
}
#endif

// One fault per signature at fractions of its hash calls: the fast path
// releases a faulty signature that, off the signing path, still verifies;
// the redundant path releases nothing but the plain signature, and catches
// faults on the state a step hands to the next.
static int fault_test(void) {
  int failed = 0;
  const slh_params *p = &FAULT_SET;
  printf("fault tests: %s on %s\n", p->name, FAULT_NAME);
  fault_vt.adrs_layout = FAULT_BACKEND.adrs_layout;
  fault_vt.msg_family = FAULT_BACKEND.msg_family;
  uint8_t seed[3 * SLH_MAX_N];
  for (int i = 0; i < 3 * SLH_MAX_N; i++) seed[i] = (uint8_t)(i * 13 + 5);
  const uint8_t msg[] = "SPHINCS-family benchmark message";
  // sig: with the 1,024 bytes after the longest signature that the control
  // faults below watch.
  static uint8_t good[SLH_MAX_SIG_BYTES], sig[SLH_MAX_SIG_BYTES + 1024];
  slh_key key;
  slh_keygen(p, &fault_vt, &key, seed, NULL);
  g_calls = 0;
  g_fault_at = UINT64_MAX;
  size_t len = slh_sign(p, &fault_vt, &key, msg, sizeof(msg), seed, NULL, good);
  uint64_t calls = g_calls;
  // A redundant signature without faults: the plain one, in the steps
  // expected; and its hash calls.
  int r;
  unsigned steps;
  bool released = stepped_released(p, &key, msg, sizeof(msg), seed, good, len,
                                   UINT64_MAX, sig, &r, &steps);
  uint64_t rcalls = g_calls;
  unsigned want = 2 * (p->k + p->d);
  bool ok = !released && r == 0 && steps == want &&
            memcmp(sig, good, len) == 0 && rcalls + 1 >= 2 * calls;  // R once
  printf("redundant: %u steps, %llu hash calls (plain %llu): %s\n", steps,
         (unsigned long long)rcalls, (unsigned long long)calls,
         ok ? "same signature" : "FAIL");
  failed += !ok;
  static const unsigned permille[] = {1,   20,  120, 300, 450, 500,
                                      550, 700, 860, 950, 999};
  for (size_t i = 0; i < sizeof(permille) / sizeof(*permille); i++) {
    uint64_t at = calls * permille[i] / 1000;
    g_calls = 0;
    g_fault_at = at;
    size_t l = slh_sign(p, &fault_vt, &key, msg, sizeof(msg), seed, NULL, sig);
    bool differs = l != len || memcmp(sig, good, len) != 0;
    g_fault_at = UINT64_MAX;
    bool verifies = slh_verify(p, &fault_vt, key.pk_seed, key.pk_root, msg,
                               sizeof(msg), sig, l);
    // The same fraction of the redundant run's calls, so the fault lands
    // in either pass.
    uint64_t rat = rcalls * permille[i] / 1000;
    bool rel = stepped_released(p, &key, msg, sizeof(msg), seed, good, len, rat,
                                sig, &r, &steps);
    // One call (slh_sign_checked): nothing or the plain signature.
    g_calls = 0;
    g_fault_at = rat;
    memset(sig, 0xaa, len);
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
  // after the FORS steps. The other pass derives it again, so the passes
  // differ.
  for (int what = 0; what < 2; what++) {
    slh_sign_session st;
    memset(sig, 0, len);
    g_fault_at = UINT64_MAX;
    r = slh_sign_begin(&st, p, &fault_vt, &key, msg, sizeof(msg), seed, NULL,
                       sig, SLH_STEPS_FORS_TREES | SLH_STEPS_REDUNDANT)
            ? 1
            : -1;
    bool leaked = false;
    for (unsigned s2 = 0; r == 1; s2++) {
      if (what == 0 && s2 == 0) st.a.digest[0] ^= 0x80;
      if (what == 1 && s2 == p->k) st.a.node[0] ^= 0x01;
      r = slh_sign_step(&st);
      for (size_t j = 0; j < len; j++) {
        leaked |= sig[j] != 0 && sig[j] != good[j];
      }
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
        for (size_t j = 0; j < len + 1024; j++) {
          leaked |= sig[j] != 0 && (j >= len || sig[j] != good[j]);
        }
      }
      size_t l = slh_sign_finish(&st);
      ok &= r == -1 && l == 0 && !leaked;
    }
    printf("redundant: a fault on the %s caught: %s\n",
           what == 0 ? "step count (a layer again)" : "pass's unit count",
           ok ? "ok" : "FAIL");
    failed += !ok;
  }
  return failed;
}

extern uint32_t slh_test_skip, slh_test_hits;

// Units of a signature in order: R, k FORS trees, d layers.
static size_t unit_len(const slh_params *p, unsigned u) {
  if (u == 0) return p->n;
  if (u <= p->k) return (size_t)(p->a + 1) * p->n;
  unsigned j = u - 1 - p->k;
  size_t w = (size_t)p->wots.len * p->n + (p->wotsc_sum ? 4 : 0);
  return w + (size_t)p->height[j] * p->n;
}

// What a buffer holds against the plain signature, per unit: 0 the plain
// bytes or zeros, 1 mostly other bytes, 2 a few other bytes (a faulty
// computation's structured output, what an attacker wants).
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

#if SLH_HAVE_REDUNDANT && SLH_DECODE_TWICE
// The same fault in both passes of a signature, as a fault whose result
// depends only on its inputs repeats
// (docs/core/misc/slh-countermeasures/attacks.md): the checksum's shift
// skipped (a checksum digit moves down: a chain value below the signed
// one), layer 1's leaf left 0 (the key signs a foreign root). The passes
// agree; the digits and positions read a second way (digits_diff,
// positions_diff) must refuse it.
extern uint32_t slh_test_repeat, slh_test_repeat_hits;
static int repeat_fault_test(void) {
  int failed = 0;
  const slh_params *p = &FAULT_SET;
  fault_vt.adrs_layout = FAULT_BACKEND.adrs_layout;
  fault_vt.msg_family = FAULT_BACKEND.msg_family;
  uint8_t seed[3 * SLH_MAX_N];
  for (int i = 0; i < 3 * SLH_MAX_N; i++) seed[i] = (uint8_t)(i * 13 + 5);
  uint8_t msg[] = "SPHINCS-family benchmark message";
  static uint8_t good[SLH_MAX_SIG_BYTES], sig[SLH_MAX_SIG_BYTES];
  slh_key key;
  slh_keygen(p, &fault_vt, &key, seed, NULL);
  g_fault_at = UINT64_MAX;
  slh_sign(p, &fault_vt, &key, msg, sizeof(msg), seed, NULL, good);
  static const struct {
    const char *what;
    uint32_t bit;
  } cases[] = {
      {"the checksum's shift skipped", 1},
      {"layer 1's leaf left 0", 2},
      {"a FORS tree's index changed", 8},
  };
  for (size_t c = 0; c < sizeof(cases) / sizeof(*cases); c++) {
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
      int k = classify(p, sig, good);
      if (k > seen) seen = k;
    }
    size_t l = slh_sign_finish(&st);
    slh_test_repeat = 0;
    bool hit = (slh_test_repeat_hits & cases[c].bit) != 0;
    bool ok = hit && r == -1 && l == 0 && seen == 0;
    printf("repeated fault (%s): %s, %s  %s\n", cases[c].what,
           r == -1 && l == 0 ? "refused" : "NOT REFUSED",
           seen == 0 ? "nothing faulty released" : "FAULTY BYTES RELEASED",
           ok ? "ok" : (hit ? "FAIL" : "FAIL (hook did not act)"));
    failed += !ok;
  }
#if SLH_HAVE_BONSAI
  // WOTS+C: a counter whose digits sum to the target but whose leading bit
  // is set, taken in both passes (repeat bit 64: the search's zero test
  // skipped); the second decoding reads the leading bits too.
  {
    const slh_params *pz = &slh_params_bonsai;
    slh_keygen(pz, &slh_hash_blake2, &key, seed, NULL);
    memset(sig, 0xaa, sizeof(sig));
    slh_test_repeat = 64;
    slh_test_repeat_hits = 0;
    size_t l = slh_sign_checked(pz, &slh_hash_blake2, SLH_SIGN_REDUNDANT, &key,
                                msg, sizeof(msg), NULL, NULL, sig);
    slh_test_repeat = 0;
    bool hit = (slh_test_repeat_hits & 64) != 0;
    bool zeroed = true;
    for (size_t j = 0; j < slh_sig_bytes(pz); j++) zeroed &= sig[j] == 0;
    bool ok = hit && l == 0 && zeroed;
    printf(
        "repeated fault (%s, a counter with its zero bit set taken): %s  %s\n",
        pz->name, l == 0 && zeroed ? "refused" : "NOT REFUSED",
        ok ? "ok" : (hit ? "FAIL" : "FAIL (hook did not act)"));
    failed += !ok;
  }
#endif
  return failed;
}
#endif

#if SLH_MEMORY_CHECK
// Simulated memory-error flags (stm32u5/slh_memory_ecc.c): a window per
// operation of a session; g_ecc_in: the window, counted from the first,
// whose flags rise (UINT32_MAX: none).
static uint32_t g_ecc, g_windows, g_ecc_in = UINT32_MAX;
static bool g_ecc_open;
void slh_memory_begin(void) {
  g_ecc = 0;
  g_ecc_open = true;
  if (g_windows++ == g_ecc_in) g_ecc = 2;  // as RAMCFG's DED
}
uint32_t slh_memory_end(void) {
  uint32_t e = g_ecc;
  g_ecc = 0;
  g_ecc_open = false;
  return e;
}

#if SLH_HAVE_REDUNDANT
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

// SLH_MEMORY_CHECK: each operation is a window: an error in any one of
// them (the begin's, each step's of either pass) refuses the signature
// there, and a one-shot signature (whose windows clear the flags) run
// between the steps changes nothing; flags raised between the operations
// are not the signer's and change nothing; no window is left open.
static int memory_window_test(void) {
  const slh_params *p = &FAULT_SET;
  fault_vt.adrs_layout = FAULT_BACKEND.adrs_layout;
  fault_vt.msg_family = FAULT_BACKEND.msg_family;
  uint8_t seed[3 * SLH_MAX_N];
  for (int i = 0; i < 3 * SLH_MAX_N; i++) seed[i] = (uint8_t)(i * 7 + 3);
  const uint8_t msg[] = "SPHINCS-family benchmark message";
  static uint8_t sig[SLH_MAX_SIG_BYTES], other[SLH_MAX_SIG_BYTES];
  slh_key key;
  slh_keygen(p, &fault_vt, &key, seed, NULL);
  g_calls = 0;
  g_fault_at = UINT64_MAX;
  size_t len = windowed(p, &key, msg, sizeof(msg), seed, sig, other, UINT32_MAX,
                        false, false);
  bool clean = len == slh_sig_bytes(p);
  // The begin is window 0, then a window a step.
  uint32_t steps = 2u * (p->k + p->d);
  bool caught = true;
  for (uint32_t at = 0; at <= steps; at++) {
    memset(sig, 0, sizeof(sig));
    caught &= windowed(p, &key, msg, sizeof(msg), seed, sig, other, at, false,
                       false) == 0;
    for (size_t j = 0; j < len; j++) caught &= sig[j] == 0;
  }
  bool kept = windowed(p, &key, msg, sizeof(msg), seed, sig, other, 5, false,
                       true) == 0;
  bool outside = windowed(p, &key, msg, sizeof(msg), seed, sig, other,
                          UINT32_MAX, true, false) == len;
  bool ok = clean && caught && kept && outside && !g_ecc_open;
  printf(
      "memory windows: an error in any window %s, %s across a one-shot "
      "signature; flags between the steps %s  %s\n",
      caught ? "refused" : "NOT CAUGHT", kept ? "still caught" : "LOST",
      outside ? "ignored" : "REFUSED", ok ? "ok" : "FAIL");
  return !ok;
}
#endif
#endif

#if SLH_HAVE_REDUNDANT && SLH_HAVE_VERIFY
// The first derivation of R skipped (R a constant). With SLH_R_TWICE pass
// 2's derivation differs: refused at the switch to the second pass, and
// neither R nor anything else was in the caller's buffer before (R is
// written at the switch, after it was derived again). Without SLH_R_TWICE
// the signature is valid and released: the gap.
static int r_twice_test(void) {
  const slh_params *p = &FAULT_SET;
  fault_vt.adrs_layout = FAULT_BACKEND.adrs_layout;
  fault_vt.msg_family = FAULT_BACKEND.msg_family;
  uint8_t seed[3 * SLH_MAX_N];
  for (int i = 0; i < 3 * SLH_MAX_N; i++) seed[i] = (uint8_t)(i * 5 + 9);
  const uint8_t msg[] = "SPHINCS-family benchmark message";
  static uint8_t sig[SLH_MAX_SIG_BYTES];
  slh_key key;
  slh_keygen(p, &fault_vt, &key, seed, NULL);
  g_calls = 0;
  g_fault_at = UINT64_MAX;
  slh_test_skip = 128;
  slh_test_hits = 0;
  slh_sign_session st;
  int r = slh_sign_begin(&st, p, &fault_vt, &key, msg, sizeof(msg), seed, NULL,
                         sig, SLH_STEPS_FORS_TREES | SLH_STEPS_REDUNDANT)
              ? 1
              : -1;
  unsigned steps = 0;
  bool early = false;  // a byte in the caller's buffer during the first pass
  for (size_t j = 0; j < sizeof(sig); j++) early |= r == 1 && sig[j] != 0;
  while (r == 1) {
    r = slh_sign_step(&st);
    steps++;
    for (size_t j = 0; j < sizeof(sig); j++) {
      early |= steps < p->k + p->d && sig[j] != 0;
    }
  }
  size_t len = slh_sign_finish(&st);
  bool hit = (slh_test_hits & 128) != 0;
  slh_test_skip = 0;
  bool verifies = len != 0 && slh_verify(p, &fault_vt, key.pk_seed, key.pk_root,
                                         msg, sizeof(msg), sig, len);
  bool ok =
      hit && !early &&
      (SLH_R_TWICE ? len == 0 && steps == p->k + p->d : len != 0 && verifies);
  printf("R derived once and skipped: %s  %s\n",
         len == 0 ? "refused"
                  : (verifies ? "a valid signature released (no SLH_R_TWICE)"
                              : "an invalid signature released"),
         ok ? "ok" : "FAIL");
  return !ok;
}
#endif

#if SLH_R_TWICE && SLH_HAVE_VERIFY
extern uint32_t slh_test_r_skip, slh_test_r_skipped, slh_test_r_reject;

// One redundant signature with the message's absorption skipped in the
// first `skips` derivations of R, or (`reject`) with pass 1's search
// passing over its first acceptable candidate.
static size_t r_run(const slh_params *p, const slh_hash_vt *vt,
                    const slh_key *key, const uint8_t *msg, size_t msg_len,
                    const uint8_t *opt, uint32_t skips, bool reject,
                    uint8_t *sig, bool *verifies, uint32_t *skipped) {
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
  return len;
}

// Each case a redundant signature:
//   a. the message's absorption skipped in the first two derivations of R,
//      the same skip at begin and at the switch to pass 2: they agree on an
//      R that does not depend on the message. With SLH_R_THRICE the third
//      derivation, as the second pass starts, differs: refused. Without it
//      the signature is released and verifies: the gap;
//   b. Bonsai: pass 1's search passes over its first acceptable candidate,
//      one fault. The second and the third derivation each replay the
//      search: refused (taking pass 1's candidate would give a valid
//      signature under the next one).
static int r_thrice_test(void) {
  fault_vt.adrs_layout = FAULT_BACKEND.adrs_layout;
  fault_vt.msg_family = FAULT_BACKEND.msg_family;
  uint8_t seed[3 * SLH_MAX_N];
  for (int i = 0; i < 3 * SLH_MAX_N; i++) seed[i] = (uint8_t)(i * 5 + 9);
  const uint8_t msg[] = "SPHINCS-family benchmark message";
  uint8_t msg2[sizeof(msg)];
  memcpy(msg2, msg, sizeof(msg));
  msg2[0] ^= 1;
  static uint8_t sig[SLH_MAX_SIG_BYTES];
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
    bool v1, v2;
    uint32_t k1, k2;
    // a: two messages, the skip in the first two derivations of each.
    size_t l1 = r_run(p, vt, &key, msg, sizeof(msg), sets[i].opt, 2, false, sig,
                      &v1, &k1);
    size_t l2 = r_run(p, vt, &key, msg2, sizeof(msg2), sets[i].opt, 2, false,
                      sig, &v2, &k2);
    bool a = k1 == 2 && k2 == 2;
    if (SLH_R_THRICE) {
      a = a && l1 == 0 && l2 == 0;
    } else {
      a = a && l1 != 0 && l2 != 0 && v1 && v2;
    }
    printf("%s, R's message skipped in two derivations: %s  %s\n", sets[i].name,
           l1 == 0 ? "refused"
                   : (v1 ? "a valid signature released (no SLH_R_THRICE)"
                         : "an invalid signature released"),
           a ? "ok" : "FAIL");
    ok &= a;
  }
#if SLH_HAVE_BONSAI
  {
    // b.
    const slh_params *p = &slh_params_bonsai;
    slh_key key;
    slh_keygen(p, &slh_hash_blake2, &key, seed, NULL);
    bool vg, vf;
    uint32_t kg, kf;
    size_t lg = r_run(p, &slh_hash_blake2, &key, msg, sizeof(msg), NULL, 0,
                      false, sig, &vg, &kg);
    size_t lf = r_run(p, &slh_hash_blake2, &key, msg, sizeof(msg), NULL, 0,
                      true, sig, &vf, &kf);
    // Pass 2's derivation replays the search: refused whatever SLH_R_THRICE.
    bool c = lg != 0 && vg && lf == 0;
    printf("Bonsai, pass 1's first acceptable R passed over: %s  %s\n",
           lf == 0 ? "refused" : "A VALID SIGNATURE UNDER THE NEXT R",
           c ? "ok" : "FAIL");
    ok &= c;
  }
#endif
  return !ok;
}
#endif

#if SLH_HAVE_REDUNDANT
// The top layer's path is released only if it leads to PK.root: a top root
// computed wrong (hook 2048), a top cache with a wrong leaf (which both
// passes would read alike), or a hash context holding a wrong SK.seed while
// the top tree comes from the cache (hook 4096: both passes sign alike under
// it, and the cached leaves do not depend on it), is refused at the first
// pass's top unit, before the second pass writes anything.
static int top_root_test(void) {
  const slh_params *p = &FAULT_SET;
  fault_vt.adrs_layout = FAULT_BACKEND.adrs_layout;
  fault_vt.msg_family = FAULT_BACKEND.msg_family;
  uint8_t seed[3 * SLH_MAX_N];
  for (int i = 0; i < 3 * SLH_MAX_N; i++) seed[i] = (uint8_t)(i * 11 + 2);
  const uint8_t msg[] = "SPHINCS-family benchmark message";
  static uint8_t cache[1u << 16], sig[SLH_MAX_SIG_BYTES];
  if (slh_top_cache_bytes(p) > sizeof(cache)) return 1;
  slh_key key;
  slh_keygen(p, &fault_vt, &key, seed, cache);
  g_fault_at = UINT64_MAX;
  bool ok = true;
  for (int what = 0; what < 4; what++) {
    // 0: the cache as generated; 1: the root computed wrong; 2: a wrong leaf;
    // 3: a wrong SK.seed in the session's hash context, the cache right.
    memset(sig, 0, sizeof(sig));
    slh_test_hits = 0;
    if (what == 1) slh_test_skip = 2048;
    if (what == 3) slh_test_skip = 4096;
    if (what == 2) cache[0] ^= 1;
    slh_sign_session st;
    int r = slh_sign_begin(&st, p, &fault_vt, &key, msg, sizeof(msg), seed,
                           what == 1 ? NULL : cache, sig,
                           SLH_STEPS_FORS_TREES | SLH_STEPS_REDUNDANT)
                ? 1
                : -1;
    unsigned steps = 0;
    bool written = false;
    while (r == 1) {
      r = slh_sign_step(&st);
      steps++;
      // Nothing is in the caller's buffer during the first pass; its last
      // step, the switch, writes R.
      for (size_t j = 0; j < slh_sig_bytes(p); j++) {
        written |= sig[j] != 0 &&
                   (j < p->n ? steps < st.pass_steps : steps <= st.pass_steps);
      }
    }
    size_t l = slh_sign_finish(&st);
    slh_test_skip = 0;
    if (what == 2) cache[0] ^= 1;
    bool good = what == 0 ? r == 0 && l == slh_sig_bytes(p)
                          : r == -1 && l == 0 && steps == p->k + p->d;
    good = good && !written && (what != 1 || (slh_test_hits & 2048) != 0) &&
           (what != 3 || (slh_test_hits & 4096) != 0);
    if (!good) printf("top unit: case %d fails\n", what);
    ok &= good;
  }
  printf(
      "top unit: a wrong root, a wrong cached leaf or a wrong SK.seed under "
      "the cache refused in the first pass  %s\n",
      ok ? "ok" : "FAIL");
  return !ok;
}
#endif

#if SLH_HAVE_REDUNDANT
// The session's pointer to the set changed after begin's checks, inside
// begin (hook 8192): its complement was made before the checks, so begin
// refuses at its end and nothing is in the caller's buffer.
static int begin_pointer_test(void) {
  const slh_params *p = &FAULT_SET;
  fault_vt.adrs_layout = FAULT_BACKEND.adrs_layout;
  fault_vt.msg_family = FAULT_BACKEND.msg_family;
  uint8_t seed[3 * SLH_MAX_N];
  for (int i = 0; i < 3 * SLH_MAX_N; i++) seed[i] = (uint8_t)(i * 13 + 4);
  const uint8_t msg[] = "SPHINCS-family benchmark message";
  static uint8_t sig[SLH_MAX_SIG_BYTES];
  slh_key key;
  slh_keygen(p, &fault_vt, &key, seed, NULL);
  g_fault_at = UINT64_MAX;
  memset(sig, 0, sizeof(sig));
  slh_test_hits = 0;
  slh_test_skip = 8192;
  slh_sign_session st;
  bool began = slh_sign_begin(&st, p, &fault_vt, &key, msg, sizeof(msg), seed,
                              NULL, sig, SLH_STEPS_REDUNDANT);
  slh_test_skip = 0;
  bool written = false;
  for (size_t j = 0; j < sizeof(sig); j++) written |= sig[j] != 0;
  bool ok = !began && !written && (slh_test_hits & 8192) != 0;
  printf("the set's pointer changed after begin's checks: %s  %s\n",
         began ? "BEGAN" : "refused by begin", ok ? "ok" : "FAIL");
  return !ok;
}
#endif

#if SLH_HAVE_REDUNDANT
// SK.prf bound to the key (slh_key_commit): a key whose SK.prf is not the
// one its record was made from (a skipped copy left it zero) is refused by
// begin, before R is derived from it; the session's copy of SK.prf changed
// after begin (what R's replays read) is refused at the switch. Nothing is
// in the caller's buffer either way; the key as made signs.
static int sk_prf_test(void) {
  const slh_params *p = &FAULT_SET;
  fault_vt.adrs_layout = FAULT_BACKEND.adrs_layout;
  fault_vt.msg_family = FAULT_BACKEND.msg_family;
  uint8_t seed[3 * SLH_MAX_N];
  for (int i = 0; i < 3 * SLH_MAX_N; i++) seed[i] = (uint8_t)(i * 17 + 5);
  const uint8_t msg[] = "SPHINCS-family benchmark message";
  static uint8_t sig[SLH_MAX_SIG_BYTES];
  slh_key key;
  slh_keygen(p, &fault_vt, &key, seed, NULL);
  g_fault_at = UINT64_MAX;
  bool ok = true;
  for (int what = 0; what < 4; what++) {
    // 0: the key as made; 1: its SK.prf zeroed; 2: rebound (slh_key_bind)
    // from the bytes it came from, its SK.prf zeroed; 3: the session's
    // SK.prf changed after begin.
    slh_key k = key;
    if (what == 1 || what == 2) memset(k.sk_prf, 0, sizeof(k.sk_prf));
    if (what == 2) slh_key_bind(p, &fault_vt, key.sk_prf, &k);
    memset(sig, 0, sizeof(sig));
    slh_sign_session st;
    bool began = slh_sign_begin(&st, p, &fault_vt, &k, msg, sizeof(msg), seed,
                                NULL, sig, SLH_STEPS_REDUNDANT);
    if (began && what == 3) st.r_sk_prf[0] ^= 1;
    int r = began ? 1 : -1;
    unsigned steps = 0;
    bool written = false;
    while (r == 1) {
      r = slh_sign_step(&st);
      steps++;
      for (size_t j = 0; j < slh_sig_bytes(p); j++) written |= sig[j] != 0;
    }
    size_t l = slh_sign_finish(&st);
    bool good = what == 0   ? began && r == 0 && l == slh_sig_bytes(p)
                : what == 3 ? began && r == -1 && l == 0 &&
                                  steps == p->k + p->d && !written
                            : !began && !written;
    if (!good) printf("SK.prf: case %d fails\n", what);
    ok &= good;
  }
  printf(
      "SK.prf: a key's SK.prf other than its record's refused by begin, the "
      "session's changed refused at the switch  %s\n",
      ok ? "ok" : "FAIL");
  return !ok;
}
#endif

// The parameter set bound to the key (key-binding.md):
//   - each built set's digest is the table's (a mismatch prints the line to
//     put in slh_params.c);
//   - a copy of a set, exact or with wotsc_sum lower, is not admissible (the
//     pointer; the digest), and a key's set digest binds it: keygen and
//     signing under the copy are refused, signing under another built set
//     than the key's is refused;
//   - a set changed after begin's checks, with its inverse kept (a fault
//     past begin's checks): both passes sign with it and agree, and the
//     last step, which hashes the set again, refuses.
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
  size_t l = slh_sign_checked(&copy, &slh_hash_sha2, SLH_SIGN_REDUNDANT, &key,
                              msg, sizeof(msg), seed, NULL, sig);
  bool c3 = l == 0;
#if SLH_HAVE_SHRINCS
  l = slh_sign_checked(&slh_params_shrincs, &slh_hash_sha2, SLH_SIGN_REDUNDANT,
                       &key, msg, sizeof(msg), seed, NULL, sig);
  c3 = c3 && l == 0;
#endif
  printf(
      "a copy of a set, exact or changed: %s; keygen under it %s; signing "
      "under it or another set than the key's: %s  %s\n",
      c1 ? "not admissible" : "ADMITTED", c2 ? "refused" : "NOT REFUSED",
      c3 ? "refused" : "NOT REFUSED", c1 && c2 && c3 ? "ok" : "FAIL");
  ok &= c1 && c2 && c3;
#if SLH_HAVE_REDUNDANT
  // Past begin's checks: the session's set swapped for one that computes
  // the same (sk_len given as n, which 0 means) and encodes differently, its
  // inverse kept, so the passes agree; the digest of the set is what
  // refuses. Swapped in the first pass: at the switch, before the second
  // pass writes anything. Swapped in the second pass: by the last step.
  slh_sign_session st;
  bool c4 = true;
  lower = *p;
  lower.sk_len = p->n;
  for (int late = 0; late < 2; late++) {
    bool good = false;
    if (slh_sign_begin(&st, p, &slh_hash_sha2, &key, msg, sizeof(msg), seed,
                       NULL, sig, SLH_STEPS_REDUNDANT)) {
      unsigned steps = 0, half = st.pass_steps;
      unsigned want = late ? st.steps : half;
      int r = 1;
      while (late && steps < half && r > 0) {
        r = slh_sign_step(&st);
        steps++;
      }
      st.p = &lower;
      st.p_inv = ~(uintptr_t)&lower;
      while (r > 0) {
        r = slh_sign_step(&st);
        steps++;
      }
      size_t lf = r < 0 ? 0 : slh_sign_finish(&st);
      good = lf == 0 && r == -1 && steps == want;
      printf("the set changed past begin's checks, in the %s pass: %s  %s\n",
             late ? "second" : "first",
             lf ? "RELEASED"
                : (steps != want ? "refused elsewhere"
                                 : (late ? "refused by the last step"
                                         : "refused at the switch")),
             good ? "ok" : "FAIL");
    }
    c4 = c4 && good;
  }
  {
    // The pointer alone changed (its inverse not): the next step refuses.
    bool c5 = false;
    if (slh_sign_begin(&st, p, &slh_hash_sha2, &key, msg, sizeof(msg), seed,
                       NULL, sig, SLH_STEPS_REDUNDANT)) {
      st.p = &lower;
      c5 = slh_sign_step(&st) == -1 && slh_sign_finish(&st) == 0;
    }
    printf("the set's pointer changed, its inverse not: %s  %s\n",
           c5 ? "refused at the next step" : "NOT REFUSED", c5 ? "ok" : "FAIL");
    c4 = c4 && c5;
  }
  ok &= c4;
#endif
#if SLH_HAVE_REDUNDANT
  // The backend (key-binding.md): (a) a copy of a table, its bytes the
  // same, is not admissible (keygen refuses it; signing through it is
  // refused); (b) a key made on SHA-2, signed on SHAKE (another family):
  // refused at begin; (c) an equivalent implementation (sha2-opt for a key
  // made on sha2): signs; (d) swapped past begin's checks, its inverse
  // kept, for a table that computes SHA-2's functions but names another
  // family (as a backend with the same tree hash and other message
  // functions would): the passes agree, and the switch refuses (swapped in
  // the first pass) or the last step (in the second); (e) the pointer alone
  // changed, its inverse not: the next step refuses.
  {
    static slh_hash_vt copy, other;
    copy = slh_hash_sha2;
    other = slh_hash_sha2;
    other.suite = 0x7E57A002u;
    slh_test_admit_backend(&other);
    slh_key k2, kc;
    bool a = !slh_keygen(p, &copy, &kc, seed, NULL);
    a = a && slh_sign_checked(p, &copy, SLH_SIGN_REDUNDANT, &key, msg,
                              sizeof(msg), seed, NULL, sig) == 0;
    bool b = slh_sign_checked(p, &slh_hash_shake, SLH_SIGN_REDUNDANT, &key, msg,
                              sizeof(msg), seed, NULL, sig) == 0;
    bool c = slh_sign_checked(p, &slh_hash_sha2_opt, SLH_SIGN_REDUNDANT, &key,
                              msg, sizeof(msg), seed, NULL, sig) != 0;
    bool d = slh_keygen(p, &slh_hash_sha2, &k2, seed, NULL), e = false;
    slh_sign_session sb;
    for (int late = 0; late < 2; late++) {
      bool good = false;
      if (slh_sign_begin(&sb, p, &slh_hash_sha2, &k2, msg, sizeof(msg), seed,
                         NULL, sig, SLH_STEPS_REDUNDANT)) {
        unsigned steps = 0, half = sb.pass_steps;
        unsigned want = late ? sb.steps : half;
        int r = 1;
        while (late && steps < half && r > 0) {
          r = slh_sign_step(&sb);
          steps++;
        }
        sb.hc.vt = &other;
        sb.vt_inv = ~(uintptr_t)&other;
        while (r > 0) {
          r = slh_sign_step(&sb);
          steps++;
        }
        size_t lf = r < 0 ? 0 : slh_sign_finish(&sb);
        good = lf == 0 && r == -1 && steps == want;
      }
      d = d && good;
    }
    if (slh_sign_begin(&sb, p, &slh_hash_sha2, &k2, msg, sizeof(msg), seed,
                       NULL, sig, SLH_STEPS_REDUNDANT)) {
      sb.hc.vt = &other;
      e = slh_sign_step(&sb) == -1 && slh_sign_finish(&sb) == 0;
    }
    printf(
        "backend: a copy of a table %s; another family than the key's %s; an "
        "equivalent implementation %s; another family past begin %s; its "
        "pointer changed, the inverse not %s  %s\n",
        a ? "refused" : "ADMITTED", b ? "refused" : "NOT REFUSED",
        c ? "signs" : "REFUSED",
        d ? "refused at the switch or by the last step"
          : "RELEASED OR REFUSED ELSEWHERE",
        e ? "refused at the next step" : "NOT REFUSED",
        a && b && c && d && e ? "ok" : "FAIL");
    ok &= a && b && c && d && e;
  }
#endif
  return !ok;
}

static double now(void) {
  struct timespec t;
  clock_gettime(CLOCK_MONOTONIC, &t);
  return t.tv_sec + t.tv_nsec * 1e-9;
}

int main(int argc, char **argv) {
  slh_test_admit_backend(&fault_vt);
  int failed = 0;
  // SK.seed, SK.prf and PK.seed of the largest set (slh_keygen).
  uint8_t seed[2 * SLH_MAX_SK + SLH_MAX_N], opt[SLH_MAX_N];
  for (size_t i = 0; i < sizeof(seed); i++) seed[i] = (uint8_t)(i * 13 + 5);
  const uint8_t msg[] = "SPHINCS-family benchmark message";
  static uint8_t sig[SLH_MAX_SIG_BYTES], ref_sig[SLH_MAX_SIG_BYTES];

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
          slh_sign_checked(&bad[i], &slh_hash_sha2, SLH_SIGN_REDUNDANT, &key,
                           msg, sizeof(msg), key.pk_seed, NULL, sig) == 0;
      refused &= !slh_verify(&bad[i], &slh_hash_sha2, key.pk_seed, key.pk_root,
                             msg, sizeof(msg), sig, 7856);
      ok &= refused;
    }
    printf("parameter validity: real sets accepted, 8 invalid refused: %s\n",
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
      &slh_hash_sha2,           &slh_hash_sha2_opt, &slh_hash_sha2_small,
      &slh_hash_shake,          &slh_hash_keccak_c, &slh_hash_blake2,
      &slh_hash_sha2_hw_reseed,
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
        static uint8_t step_sig[SLH_MAX_SIG_BYTES];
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
      &slh_hash_sha2_opt,
      &slh_hash_sha2_hw_reseed,
      &slh_hash_shake,
      &slh_hash_blake2,
  };
  for (size_t i = 0; i < slh_params_count; i++) {
    const slh_params *p = slh_params_all[i];
    if (only && strcmp(only, p->name) != 0) continue;
    for (size_t b = 0; b < sizeof(modes_vt) / sizeof(modes_vt[0]); b++) {
      if (!slh_backend_fits(p, modes_vt[b])) continue;
      static uint8_t plain[SLH_MAX_SIG_BYTES];
      slh_key key;
      memcpy(opt, seed + 7, p->n);
      slh_keygen(p, modes_vt[b], &key, seed, NULL);
      size_t len =
          slh_sign(p, modes_vt[b], &key, msg, sizeof(msg), opt, NULL, plain);
      bool ok = len != 0;
      static const slh_sign_mode modes[] = {SLH_SIGN_REDUNDANT, SLH_SIGN_FAST};
      for (int m = 0; m < 2; m++) {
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
    // (Not leanSPHINCS-160 on its Keccak backend: its unpruned key is 2^20
    // one-time keys.)
    const slh_hash_vt *pv[] = {&slh_hash_sha2_opt, &slh_hash_sha2_hw_reseed,
                               &slh_hash_blake2};
    for (size_t b = 0; b < 3; b++) {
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
  if (only == NULL || strcmp(only, "fault") == 0) {
    failed += fault_test();
#if SLH_HAVE_REDUNDANT
    failed += unit_fault_test();
#endif
#if SLH_HAVE_REDUNDANT && SLH_DECODE_TWICE
    failed += repeat_fault_test();
#endif
#if SLH_MEMORY_CHECK && SLH_HAVE_REDUNDANT
    failed += memory_window_test();
#endif
#if SLH_HAVE_REDUNDANT && SLH_HAVE_VERIFY
    failed += r_twice_test();
#endif
#if SLH_R_TWICE && SLH_HAVE_VERIFY
    failed += r_thrice_test();
#endif
#if SLH_HAVE_REDUNDANT
    failed += top_root_test();
    failed += begin_pointer_test();
    failed += sk_prf_test();
#endif
    failed += params_test();
  }
  printf("%s\n", failed ? "FAILED" : "all ok");
  return failed != 0;
}
