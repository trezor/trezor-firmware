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

#include <string.h>

#include <sec/slh_secure_bench.h>

#include "memzero.h"
#include "sha2.h"

// The benchmark interface is not a production interface: it takes SK,
// PK.root and the top cache from the caller, returns SK at key generation,
// signs under the caller's key and reports which check refused at which
// step (a tuning aid for a fault attacker). A production build that includes
// it stops here; nothing else ties the benchmark switch to PRODUCTION.
#if defined(PRODUCTION) && PRODUCTION
#error "the SLH benchmark interface is not for production builds"
#endif

#if SLH_RUST
// This world runs the signer (rust/trezor-slh behind sec/src/slh_rust.rs).

#include <sec/slh_keccak.h>
#include <sec/slh_rust.h>

#include "slh_bench_vectors.h"

// The hash family of each variant: 0 SHA-2, 1 SHAKE, 2 BLAKE2, 3 Keccak
// over ADRSc.
static const uint8_t variant_family[SLH_SECURE_VARIANT_COUNT] = {
    0, 0, 1, 2, 3,
#if SLH_KECCAK_RUNTIME
    3, 3, 3, 3,
#endif
};

// Known answers for the fixed seed and message: PK.root, and SHA-256 of
// the deterministic signature (opt_rand = PK.seed), per family and
// parameter set.
typedef struct {
  uint8_t pk_root[32];
  uint8_t sig_sha256[32];
} known_answer;

#include "slh_secure_bench_vectors.h"

// Official vectors. ACVP (SLH-DSA-128s): keygen from SK.seed || SK.prf ||
// PK.seed to PK.seed || PK.root, then signing msg with SK and opt_rand to a
// signature of the given SHA-256.
typedef struct {
  uint8_t seed[48];
  uint8_t pk[32];
  uint8_t sk[64];
  uint8_t opt_rand[16];
  const uint8_t *msg;
  uint16_t msg_len;
  uint16_t sig_len;
  uint8_t sig_sha256[32];
} acvp_vector;

// SHRINCS: keygen of the seed to the BIP's secret key (which holds the
// public key); the stateless (deterministic) signature of "hello" with the
// BIP's signing key.
typedef struct {
  uint8_t seed[48];
  uint8_t keygen_sk[82];
  uint8_t sign_sk[82];
  uint16_t sig_len;
  uint8_t sig_sha256[32];
} shrincs_vector;

// leanSPHINCS-160 (EIP-8141): the standard-profile key of a 32-byte seed and
// its signature of a 40-byte message (lean-sphincs's Tests/Spec.lean).
typedef struct {
  uint8_t seed[32];
  uint8_t pk[40];
  uint8_t msg[40];
  uint8_t sig_sha256[32];
} leansphincs160_vector;

// ZIP 274 (Bonsai): the regular key of the secret K and PK.seed S, and its
// (deterministic) signature of msg under ctx.
typedef struct {
  uint8_t secret[40];
  uint8_t pk_seed[20];
  uint8_t pk[40];
  const uint8_t *msg;
  uint16_t msg_len;
  const uint8_t *ctx;
  uint16_t ctx_len;
  uint8_t sig_sha256[32];
} bonsai_vector;

#include "slh_secure_bench_official.h"

static const uint8_t MSG[] = "SLH-DSA benchmark message";

static void fixed_seed(uint8_t *seed, size_t len) {
  for (size_t i = 0; i < len; i++) seed[i] = (uint8_t)(i * 13 + 5);
}

// The work buffer: the key (SK.seed, SK.prf of sk bytes each, PK.seed,
// PK.root of n), the top-tree cache, the signature.
static size_t key_bytes(const slh_rust_sizes *z) {
  return 2u * z->sk + 2u * z->n;
}

static size_t work_bytes(const slh_rust_sizes *z) {
  return key_bytes(z) + z->cache + z->sig;
}

// SLH_BENCH_PARAMS (experiments only): the parameter sets offered, one bit
// per slh_secure_params (default: every set the signer has). The others
// report unavailable. Read at run time, so the compiler keeps every set's
// code and the footprint is the unmasked one.
#ifndef SLH_BENCH_PARAMS
#define SLH_BENCH_PARAMS 0xFFFFFFFFu
#endif
static volatile const uint32_t bench_params = SLH_BENCH_PARAMS;

static uint32_t bench_local(uint32_t op, uint32_t variant, uint32_t params,
                            uint8_t *work, size_t work_len);

// One operation at a time: a non-secure interrupt that calls in again while
// an operation runs (and would replace the session under it) is refused.
//
// After every operation the stack below this entry is zeroed: the signers'
// frames hold hash states, PRF outputs and chain values. In every embedded
// world (secmon, the kernel, the coreapp: each runs on its own stack
// section) all of it, from the section's start up to the stack pointer
// (clear_unused_stack), so the scrub does not depend on how deep a build
// goes. Measured in Unicorn (tests/stack_scrub_unicorn.py, which also checks
// that nothing is left), a single-pass signature in T3W1 secmon reaches
// 7.3 KB below this entry with the default sets and 10.4 KB (Bonsai) with
// every scheme; a redundant one 7.2 KB; a fixed 6 KB scrub left the deepest
// frames. On the host (tests, the emulator) the stack is not ours
// to clear: SLH_STACK_SCRUB bytes, over that worst case. In an embedded
// world the fixed scrub runs only if the stack pointer is outside the
// section, and keeps the old 6 KB there: a coreapp's stack is 16 KB on the
// F4 models, and a 12 KB scrub below the signer's entry ran off it (the
// benchmark crashed on T2B1).
// A session nobody stepped for this long ends (milliseconds; 0: no
// timeout), where the world has the system timer: secmon and a kernel
// signer, not the coreapp signer nor the emulator; host tests with a fake.
#ifndef SLH_IDLE_MS
#define SLH_IDLE_MS 5000
#endif
#ifndef SLH_IDLE_TIMER
#if SLH_IDLE_MS > 0 && !defined(SLH_IN_APP) &&          \
    ((defined(__arm__) && !defined(TREZOR_EMULATOR)) || \
     defined(SLH_TEST_HOOKS))
#define SLH_IDLE_TIMER 1
#else
#define SLH_IDLE_TIMER 0
#endif
#endif
#if SLH_IDLE_TIMER
#if defined(SLH_TEST_HOOKS) && !defined(__arm__)
// Host tests: tests/fake_systimer.c.
typedef struct systimer systimer_t;
typedef void (*systimer_callback_t)(void *context);
systimer_t *systimer_create(systimer_callback_t callback, void *context);
void systimer_set(systimer_t *timer, uint32_t delay_ms);
bool systimer_unset(systimer_t *timer);
#else
#include <sys/systimer.h>
#endif
#endif

#if defined(__arm__) && !defined(TREZOR_EMULATOR)
#include <sys/linker_utils.h>
#include <sys/stack_utils.h>
#define SLH_SCRUB_STACK_SECTION 1
#else
#define SLH_SCRUB_STACK_SECTION 0
#endif

#ifndef SLH_STACK_SCRUB
#define SLH_STACK_SCRUB (SLH_SCRUB_STACK_SECTION ? 6144 : 12288)
#endif

// The fixed scrub: its own frame, so the section's scrub below does not
// reserve it.
__attribute__((noinline)) static void stack_scrub_fixed(void) {
  volatile uint8_t below[SLH_STACK_SCRUB];
  for (size_t i = 0; i < sizeof(below); i++) below[i] = 0;
}

__attribute__((noinline)) static void stack_scrub(void) {
#if SLH_SCRUB_STACK_SECTION
  // clear_unused_stack zeroes from the section's start to its stack
  // pointer: only when that is inside the section (a call on another stack
  // would run it off).
  uintptr_t sp;
  __asm__ volatile("mov %0, sp" : "=r"(sp));
  if (sp > (uintptr_t)&_stack_section_start &&
      sp <= (uintptr_t)&_stack_section_end) {
    clear_unused_stack();
    return;
  }
#endif
  stack_scrub_fixed();
}

#define BUSY_W 0xB5A3C61Eu
static volatile uint32_t g_busy;  // BUSY_W while an operation runs
// A storage lock or a suspend that came while an operation ran (an
// interrupt into it): the operation ends the sessions as it leaves.
static volatile uint32_t g_end_pending;
static void idle_rearm(void);
static void end_all(void);

#if SLH_KECCAK_RUNTIME
// The signer runs on its own Keccak, not the image's, where the defines say
// so (SLH_RUST_EXTERN_KECCAK=0, or SLH_RUST_EXTERN=0 alone; a variant
// preset that leaves the image's out is not seen here).
#if (defined(SLH_RUST_EXTERN_KECCAK) && !SLH_RUST_EXTERN_KECCAK) || \
    (defined(SLH_RUST_EXTERN) && !SLH_RUST_EXTERN &&                \
     !defined(SLH_RUST_EXTERN_KECCAK))
#define RUST_OWN_KECCAK 1
#else
#define RUST_OWN_KECCAK 0
#endif

// A Keccak implementation's variant (SLH_SECURE_KECCAK_IMPL_*): rust-keccak-c
// on that permutation, which the call selects and restores after.
static uint32_t keccak_impl_local(uint32_t op, uint32_t variant,
                                  uint32_t params, uint8_t *work,
                                  size_t work_len) {
  if (variant < SLH_SECURE_KECCAK_IMPL_FIRST ||
      variant > SLH_SECURE_KECCAK_IMPL_LAST) {
    return bench_local(op, variant, params, work, work_len);
  }
  uint32_t k = variant - SLH_SECURE_KECCAK_IMPL_FIRST;
  if (RUST_OWN_KECCAK) return 0;
  if (!slh_keccak_select((slh_keccak_impl)(SLH_KECCAK_IMPL_TC + k))) {
    return 0;
  }
  uint32_t r =
      bench_local(op, SLH_SECURE_RUST_KECCAK_C, params, work, work_len);
  slh_keccak_select(SLH_KECCAK_IMPL_DEFAULT);
  return r;
}
#else
#define keccak_impl_local bench_local
#endif

bool slh_bench_active(void) { return g_busy != 0; }

uint32_t slh_bench_local(uint32_t op, uint32_t variant, uint32_t params,
                         uint8_t *work, size_t work_len) {
  if (g_busy != 0) return 0;
  g_busy = BUSY_W;
  uint32_t r = keccak_impl_local(op, variant, params, work, work_len);
  // Before the scrub, so that nothing of these frames is left either.
  if (g_end_pending != 0) end_all();
  idle_rearm();
  stack_scrub();
  g_busy = 0;
  // A lock that came in an interrupt after the check above.
  if (g_end_pending != 0) (void)slh_sessions_end();
  return r;
}

static uint32_t where(void) {
#if defined(SECMON)
  return SLH_SECURE_IN_SECMON;
#elif defined(TREZOR_EMULATOR)
  return SLH_SECURE_IN_EMULATOR;
#elif defined(SLH_IN_APP)
  return SLH_SECURE_IN_APP;
#else
  return SLH_SECURE_IN_KERNEL;
#endif
}

// The known answers of the benchmark key (PK.root after the key's other
// parts) and signature in the work buffer, by the variant's family.
static uint32_t check_answers(uint32_t variant, uint32_t params,
                              const slh_rust_sizes *z, const uint8_t *work) {
  const known_answer *ka = &known_answers[variant_family[variant]][params];
  uint8_t digest[32];
  sha256_Raw(work + key_bytes(z) + z->cache, z->sig, digest);
  return memcmp(work + key_bytes(z) - z->n, ka->pk_root, z->n) == 0 &&
         memcmp(digest, ka->sig_sha256, sizeof(digest)) == 0;
}

#if SLH_HASH_SHA2_HW && !defined(SLH_HW_MOCK)
// The HASH peripheral backend's registers (its HASH_BASE) and clock.
#include <trezor_bsp.h>

_Static_assert(HASH_BASE == 0x520C0400UL, "slh_rust.rs: HASH_BASE");
void slh_rust_hash_clock_enable(void) { __HAL_RCC_HASH_CLK_ENABLE(); }
#endif

// Why the last operation failed (SLH_SECURE_OP_LAST_ERROR, the code of
// slh_rust.h; 0: none) and the steps the signing session ran.
static uint32_t g_error, g_steps;

// Records why an operation failed: op, reason, step, progress (done of
// total).
static void note(uint32_t op, uint32_t why, uint32_t step, uint32_t done,
                 uint32_t total) {
  uint32_t permille =
      total == 0 ? 0 : (uint32_t)((uint64_t)done * 1000 / total);
  if (permille > 0xfff) permille = 0xfff;
  g_error = op << 28 | (why & 0xf) << 24 | (step & 0xfff) << 12 | permille;
}

// The signer's key (slh_rust.h): its own layout, from and to the work
// buffer's packed one, bound to the set it signs with. False for a set the
// layout does not hold or the signer does not admit.
static bool key_load(uint8_t *key, const uint8_t *w, const slh_rust_set *set,
                     const slh_rust_sizes *z) {
  size_t sk = z->sk, n = z->n;
  size_t ks = SLH_RUST_INFO.key_sk, kn = SLH_RUST_INFO.key_n;
  memzero(key, SLH_RUST_KEY_MAX);
  if (sk > ks || n > kn) return false;
  memcpy(key, w, sk);
  memcpy(key + ks, w + sk, sk);
  memcpy(key + 2 * ks, w + 2 * sk, n);
  memcpy(key + 2 * ks + kn, w + 2 * sk + n, n);
  // SK.prf as the work buffer holds it: a copy above that went wrong is
  // refused at signing.
  return slh_rust_key_bind(set, key, w + sk) != 0;
}

static void key_store(uint8_t *w, const uint8_t *key, const slh_rust_sizes *z) {
  size_t sk = z->sk, n = z->n;
  size_t ks = SLH_RUST_INFO.key_sk, kn = SLH_RUST_INFO.key_n;
  memcpy(w, key, sk);
  memcpy(w + sk, key + ks, sk);
  memcpy(w + 2 * sk, key + 2 * ks, n);
  memcpy(w + 2 * sk + n, key + 2 * ks + kn, n);
}

// The stepped sessions in progress (in the glue's RAM: the caller can
// start, continue or end one, not change it): variant and parameter set +
// 1; 0: none.
static uint32_t g_steps_id;
static uint32_t g_keygen_id;
// The sessions' progress (done, total) as their calls gave it.
static uint32_t g_done, g_total;
#if !SLH_RUST_MIN
static uint32_t g_kg_done, g_kg_total;
#endif

static void end_sessions(void) {
  if (g_steps_id != 0) slh_rust_sign_abort();
#if !SLH_RUST_MIN
  if (g_keygen_id != 0) slh_rust_keygen_abort();
#endif
  g_steps_id = 0;
  g_keygen_id = 0;
}

// The hash-level known answers (slh_bench_vectors.h) of the family.
static uint32_t kat(const slh_rust_set *set, uint32_t variant) {
  static const char *const family[] = {"sha2", "shake", "blake2", "keccak-c"};
  const char *name = family[variant_family[variant]];
  uint8_t out[6][20];
  uint32_t n = 0;
#if !SLH_RUST_MIN
  n = slh_rust_kat(set, out);
#endif
  for (size_t i = 0; i < sizeof(slh_bench_vectors) / sizeof(*slh_bench_vectors);
       i++) {
    if (n != 0 && strcmp(slh_bench_vectors[i].name, name) == 0) {
      for (int op = 0; op < 6; op++) {
        // The first that differs: F, H, PRF, T, chain, WOTS leaf.
        if (memcmp(out[op], slh_bench_vectors[i].out[op], n) != 0) {
          note(11, 14, (uint32_t)op, 0, 0);
          return 0;
        }
      }
      return 1;
    }
  }
  note(11, 0, 0, 0, 0);
  (void)set;
  return 0;
}

// A signing result as a length: 0 for a refusal.
static size_t sig_len_of(int32_t r) { return r > 0 ? (size_t)r : 0; }

// Verification, a rejection recorded.
static uint32_t verify(const slh_rust_set *set, const uint8_t *pk,
                       const uint8_t *msg, size_t msg_len, const uint8_t *sig,
                       size_t sig_len) {
  uint32_t ok = slh_rust_verify(set, pk, msg, msg_len, sig, sig_len);
  if (!ok) note(3, 14, 0, 0, 0);
  return ok;
}

#if !SLH_RUST_MIN
static uint8_t sk_shape(const uint8_t sk[82]) { return sk[64]; }
static uint8_t sk_depth(const uint8_t sk[82]) { return sk[65]; }

// A signature that verifies, and fails to once one byte is changed.
static bool verifies_and_rejects(bool (*check)(const void *, uint8_t *, size_t),
                                 const void *arg, uint8_t *sig, size_t len) {
  if (!(SLH_RUST_INFO.features & SLH_SECURE_FEATURE_VERIFY)) return true;
  if (!check(arg, sig, len)) return false;
  sig[len / 2] ^= 1;
  bool forged = check(arg, sig, len);
  sig[len / 2] ^= 1;
  return !forged;
}

typedef struct {
  const slh_rust_set *set;
  const uint8_t *pk, *msg;  // PK.seed || PK.root
  size_t msg_len;
} check_arg;

static bool set_check(const void *arg, uint8_t *sig, size_t len) {
  const check_arg *a = arg;
  return verify(a->set, a->pk, a->msg, a->msg_len, sig, len) != 0;
}

static bool shrincs_check(const void *arg, uint8_t *sig, size_t len) {
  return slh_rust_shrincs_verify(arg, (const uint8_t *)"hello", 5, sig, len);
}

static bool bonsai_check(const void *arg, uint8_t *sig, size_t len) {
  const bonsai_vector *v = arg;
  return slh_rust_bonsai_verify(v->pk, v->msg, v->msg_len, v->ctx, v->ctx_len,
                                sig, len);
}

// The official vectors of a set on a variant; work holds the signature (and
// leanSPHINCS-160's top cache after it).
static uint32_t official(const slh_rust_sizes *z, const slh_rust_set *set,
                         uint32_t variant, uint32_t params, uint8_t *work,
                         size_t work_len) {
  // The key packed (SK.seed || SK.prf || PK.seed || PK.root) and the
  // signer's own.
  uint8_t digest[32], key[2 * 32 + 2 * 32], rkey[SLH_RUST_KEY_MAX] = {0};
  uint32_t family = variant_family[variant];
  bool ok = false;
  size_t len = 0;
  if (work_len < z->sig) return 0;
  if (params == SLH_SECURE_128S && family <= 1) {
    // NIST ACVP, the SHA-2 or the SHAKE set's.
    const acvp_vector *v = &acvp_vectors[family][0];
    ok = slh_rust_keygen(set, v->seed, 48, rkey, NULL, 0) > 0;
    key_store(key, rkey, z);
    ok = ok && memcmp(key + 32, v->pk, 32) == 0;
    len =
        key_load(rkey, v->sk, set, z)
            ? sig_len_of(slh_rust_sign(set, rkey, v->msg, v->msg_len,
                                       v->opt_rand, NULL, 0, 0, work, work_len))
            : 0;
    sha256_Raw(work, len, digest);
    check_arg arg = {set, v->sk + 32, v->msg, v->msg_len};
    ok = ok && len == v->sig_len &&
         memcmp(digest, v->sig_sha256, sizeof(digest)) == 0 &&
         verifies_and_rejects(set_check, &arg, work, len);
  } else if (params == SLH_SECURE_SHRINCS && family == 0) {
    const shrincs_vector *v = &shrincs_official;
    uint8_t sk[82], pk[48];
    ok = slh_rust_shrincs_keygen(v->seed, sk_shape(v->keygen_sk),
                                 sk_depth(v->keygen_sk), sk) &&
         memcmp(sk, v->keygen_sk, sizeof(sk)) == 0;
    // PK.seed || stateless root || stateful root.
    memcpy(pk, v->sign_sk + 32, 32);
    memcpy(pk + 32, v->sign_sk + 66, 16);
    len = slh_rust_shrincs_sign(v->sign_sk, (const uint8_t *)"hello", 5, work,
                                work_len);
    memzero(sk, sizeof(sk));
    sha256_Raw(work, len, digest);
    ok = ok && len == v->sig_len &&
         memcmp(digest, v->sig_sha256, sizeof(digest)) == 0 &&
         verifies_and_rejects(shrincs_check, pk, work, len);
  } else if (params == SLH_SECURE_LEANSPHINCS160 && family == 3) {
    const leansphincs160_vector *v = &leansphincs160_official;
    // The standard profile's keygen builds 2^10 one-time keys: the cache
    // after the signature.
    if (work_len < (size_t)z->sig + z->cache) return 0;
    uint8_t *cache = work + z->sig;
    // SK.seed and SK.prf of 32 bytes, PK.seed and PK.root of 20.
    ok = slh_rust_leansphincs160_keygen(v->seed, rkey, cache, z->cache);
    key_store(key, rkey, z);
    ok = ok && memcmp(key + 64, v->pk, 40) == 0;
    len = sig_len_of(slh_rust_sign(set, rkey, v->msg, sizeof(v->msg), NULL,
                                   cache, z->cache, 0, work, z->sig));
    sha256_Raw(work, len, digest);
    check_arg arg = {set, v->pk, v->msg, sizeof(v->msg)};
    ok = ok && len == z->sig &&
         memcmp(digest, v->sig_sha256, sizeof(digest)) == 0 &&
         verifies_and_rejects(set_check, &arg, work, len);
  } else if (params == SLH_SECURE_BONSAI && family == 2) {
    const bonsai_vector *v = &bonsai_official;
    ok = slh_rust_bonsai_keygen(v->secret, v->pk_seed, rkey);
    key_store(key, rkey, z);
    ok = ok && memcmp(key + 40, v->pk, 40) == 0;
    len = slh_rust_bonsai_sign(rkey, v->msg, v->msg_len, v->ctx, v->ctx_len,
                               work, work_len);
    sha256_Raw(work, len, digest);
    ok = ok && len == z->sig &&
         memcmp(digest, v->sig_sha256, sizeof(digest)) == 0 &&
         verifies_and_rejects(bonsai_check, v, work, len);
  }
  memzero(key, sizeof(key));
  memzero(rkey, sizeof(rkey));
  return ok;
}
#endif  // !SLH_RUST_MIN

static uint32_t bench_local(uint32_t op, uint32_t variant, uint32_t params,
                            uint8_t *work, size_t work_len) {
  uint32_t id = (variant << 8 | params) + 1;
  if (variant >= SLH_SECURE_VARIANT_COUNT) return 0;
  if ((op & 0xFF) == SLH_SECURE_OP_RUST_STATS) {
#if SLH_RUST_HW_STATS
    return slh_rust_stat(op >> 24);
#else
    return 0;  // no counters
#endif
  }
  bool no_cache = (op & SLH_SECURE_FLAG_NO_CACHE) != 0;
  // The signer's steps: 1 all of FORS in the first, 2 redundant.
  uint32_t steps = ((op & SLH_SECURE_FLAG_FORS_ONCE) != 0 ? 1u : 0) |
                   ((op & SLH_SECURE_FLAG_REDUNDANT) != 0 ? 2u : 0);
  op &= ~(SLH_SECURE_FLAG_USB_MASKED | SLH_SECURE_FLAG_FORS_ONCE |
          SLH_SECURE_FLAG_NO_CACHE | SLH_SECURE_FLAG_REDUNDANT);
  if (params >= SLH_SECURE_PARAMS_COUNT ||
      (bench_params & (1u << params)) == 0) {
    return 0;
  }
  // The set as the signer computes it, and its sizes.
  const slh_rust_set *set = slh_rust_set_of(variant, params);
  slh_rust_sizes z;
  if (set == NULL || !slh_rust_set_sizes(set, &z)) return 0;
  size_t need = work_bytes(&z);
  if (op == SLH_SECURE_OP_WORK_BYTES) return (uint32_t)need;
  if (op == SLH_SECURE_OP_FEATURES) return SLH_RUST_INFO.features;
  if (op == SLH_SECURE_OP_WHERE) return where();
  if (op == SLH_SECURE_OP_LAST_ERROR) return g_error;
  g_error = 0;  // the code says why this one fails
  if (op == SLH_SECURE_OP_KAT) return kat(set, variant);
  if (work == NULL || work_len < need) return 0;
  if (op == SLH_SECURE_OP_SIGN_BEGIN || op == SLH_SECURE_OP_KEYGEN_BEGIN) {
    end_sessions();  // one session at a time
  }

  uint8_t *cache = work + key_bytes(&z);
  size_t cache_len = z.cache;
  uint8_t *sig = cache + cache_len;
  const size_t sig_len = z.sig;
  const size_t seed_len = 2u * z.sk + z.n;
  const uint8_t *pk_seed = work + 2u * z.sk;
  uint8_t key[SLH_RUST_KEY_MAX] = {0};  // the signer's own layout
  uint32_t ok = 0;
  int32_t r = 0;  // the signer's result: above 0, or minus why not
#if SLH_RUST_HW_STATS && SLH_HASH_SHA2_HW && !defined(SLH_HW_MOCK)
  uint32_t t0 = DWT->CYCCNT;
#endif

  switch (op) {
    case SLH_SECURE_OP_KEYGEN: {
      uint8_t seed[2 * 32 + 32];
      fixed_seed(seed, seed_len);
      r = slh_rust_keygen(set, seed, seed_len, key, cache, cache_len);
      memzero(seed, sizeof(seed));
      if (r < 0) note(1, -r, 0, 0, 0);
      ok = r > 0;
      if (ok) key_store(work, key, &z);
    } break;

#if !SLH_RUST_MIN
    case SLH_SECURE_OP_SIGN:
    case SLH_SECURE_OP_SIGN_FULL:
      // One pass, deterministic (opt_rand = PK.seed).
      if (!key_load(key, work, set, &z)) {
        note(2, 0, 0, 0, 0);  // refused before signing
        break;
      }
      r = slh_rust_sign(set, key, MSG, sizeof(MSG) - 1, NULL,
                        op == SLH_SECURE_OP_SIGN ? cache : NULL, cache_len, 0,
                        sig, sig_len);
      if (r < 0) note(2, -r, 0, 0, 0);
      ok = sig_len_of(r) == sig_len;
      break;
#endif

    case SLH_SECURE_OP_VERIFY:
      ok = verify(set, pk_seed, MSG, sizeof(MSG) - 1, sig, sig_len);
      break;

    case SLH_SECURE_OP_CHECK:
      ok = check_answers(variant, params, &z, work);
      if (!ok) {
        // PK.root (14) or, with the key right, the signature (13).
        const known_answer *ka =
            &known_answers[variant_family[variant]][params];
        bool root = memcmp(work + key_bytes(&z) - z.n, ka->pk_root, z.n) == 0;
        note(10, root ? 12 : 13, 0, 0, 0);
      }
      break;

    case SLH_SECURE_OP_SIGN_BEGIN:
      if (key_load(key, work, set, &z)) {
        g_steps = 0;
        r = slh_rust_sign_begin(set, key, MSG, sizeof(MSG) - 1,
                                no_cache ? NULL : cache, cache_len, sig,
                                sig_len, steps);
        if (r < 0) note(4, -r, 0, 0, 0);
      } else {
        note(4, 0, 0, 0, 0);  // refused before signing
      }
      ok = r > 0 ? (uint32_t)r : 0;
      g_steps_id = ok != 0 ? id : 0;
      g_done = 0;
      g_total = ok;
      break;

    case SLH_SECURE_OP_SIGN_STEP:
      if (g_steps_id == id) {
        uint32_t step = ++g_steps;
        // The caller's buffers as given now.
        r = slh_rust_sign_step(MSG, sizeof(MSG) - 1, cache, cache_len, sig,
                               sig_len);
        if (r > 0) {
          ok = g_done = (uint32_t)r;
        } else {
          // The progress before the step; a session that is not active has
          // none (reason 10).
          bool at = r != -10;
          note(5, -r, step, at ? g_done : 0, at ? g_total : 0);
          g_steps_id = 0;
        }
      }
      break;

    case SLH_SECURE_OP_SIGN_FINISH:
      if (g_steps_id == id) {
        r = slh_rust_sign_finish(sig, sig_len);
        if (r == 0) {  // unfinished
          note(6, 11, g_steps, g_done, g_total);
        } else if (r < 0) {
          note(6, -r, g_steps, 0, 0);
        }
        ok = sig_len_of(r) == sig_len;
      } else {
        end_sessions();
      }
      g_steps_id = 0;
      break;

#if !SLH_RUST_MIN
    case SLH_SECURE_OP_KEYGEN_BEGIN: {
      uint8_t seed[2 * 32 + 32];
      fixed_seed(seed, seed_len);
      r = slh_rust_keygen_begin(set, seed, seed_len);
      memzero(seed, sizeof(seed));
      if (r < 0) note(7, -r, 0, 0, 0);
      ok = r > 0 ? (uint32_t)r : 0;
      g_keygen_id = ok != 0 ? id : 0;
      g_kg_done = 0;
      g_kg_total = ok;
    } break;

    case SLH_SECURE_OP_KEYGEN_STEP:
      if (g_keygen_id == id) {
        r = slh_rust_keygen_step(cache, cache_len);
        if (r > 0) {
          ok = g_kg_done = (uint32_t)r;
        } else {
          // The progress before the step.
          if (r < 0) note(8, -r, 0, g_kg_done, g_kg_total);
          g_keygen_id = 0;
        }
      }
      break;

    case SLH_SECURE_OP_KEYGEN_FINISH:
      if (g_keygen_id == id) {
        r = slh_rust_keygen_finish(key);
        if (r < 0) note(9, -r, 0, 0, 0);
        ok = r > 0;
        if (ok) key_store(work, key, &z);
      } else {
        end_sessions();
      }
      g_keygen_id = 0;
      break;

    case SLH_SECURE_OP_OFFICIAL:
      ok = official(&z, set, variant, params, work, work_len);
      if (!ok) note(12, 14, 0, 0, 0);
      break;
#else
    // The production-shaped glue has no keygen in steps (its finish ends
    // what is in progress, as with no session) and no one-call signing,
    // so no official vectors.
    case SLH_SECURE_OP_KEYGEN_FINISH:
      end_sessions();
      break;

    case SLH_SECURE_OP_OFFICIAL:
      note(12, 14, 0, 0, 0);
      break;
#endif

    default:
      break;
  }
#if SLH_RUST_HW_STATS && SLH_HASH_SHA2_HW && !defined(SLH_HW_MOCK)
  slh_rust_stat_add(0, DWT->CYCCNT - t0);
#endif
  memzero(key, sizeof(key));
  return ok;
}

// An open session keeps SK.seed (in its hash context; SK.prf too where R
// is derived again) and R in this world's RAM until the next begin or
// finish. Nothing else in the firmware keeps a key past the storage's lock
// (storage_lock wipes its cached keys), so the sessions end with it: on the
// storage's lock and wipe, on suspend, and when nobody stepped them for
// SLH_IDLE_MS. Each is a refusal of the next step.
#if SLH_IDLE_TIMER
static bool sessions_open(void) { return g_steps_id != 0 || g_keygen_id != 0; }
#endif

// Ends the sessions and wipes what they kept (the caller holds the busy
// word).
static void end_all(void) {
  end_sessions();
  g_end_pending = 0;
  idle_rearm();  // none open: the timer stops
}

// end_all, unless an operation runs (an interrupt came into it): then
// nothing, false.
static bool end_if_idle(void) {
  if (g_busy != 0) return false;
  g_busy = BUSY_W;
  end_all();
  g_busy = 0;
  return true;
}

bool slh_sessions_end(void) {
  if (end_if_idle()) return true;
  g_end_pending = 1;  // the running operation ends them as it leaves
  return false;
}

#if !defined(SLH_IN_APP)
// The storage's lock and wipe (storage.c) and suspend (suspend_io.c) in the
// world that runs both them and the signer: secmon, a kernel signer. The
// coreapp signer (T2T1, T2B1) sees neither.
void storage_lock_hook(void) { (void)slh_sessions_end(); }
void suspend_secure_drivers_hook(void) { (void)slh_sessions_end(); }
#endif

#if SLH_IDLE_TIMER
// The idle timeout: a one-shot timer, set again as every operation leaves
// a session open, stopped when none is. It fires in the timer interrupt and
// ends nothing while an operation runs (that operation sets it again as it
// leaves), so a caller stepping on ends no session of its own.
static systimer_t *g_idle;

static void idle_expired(void *context) {
  (void)context;
  (void)end_if_idle();
}

static void idle_rearm(void) {
  if (!sessions_open()) {
    if (g_idle != NULL) (void)systimer_unset(g_idle);
    return;
  }
  if (g_idle == NULL) g_idle = systimer_create(idle_expired, NULL);
  if (g_idle == NULL) {
    // No timer to end it: the session ends as the operation leaves (fails
    // closed, the next step is refused).
    g_end_pending = 1;
    return;
  }
  systimer_set(g_idle, SLH_IDLE_MS);
}
#else
static void idle_rearm(void) {}
#endif

#else   // !SLH_RUST
// A world built with the benchmark but without the signer (the emulator; a
// build with SLH_RUST=0, the footprint's base): nothing is available.

bool slh_bench_active(void) { return false; }

bool slh_sessions_end(void) { return true; }

uint32_t slh_bench_local(uint32_t op, uint32_t variant, uint32_t params,
                         uint8_t *work, size_t work_len) {
  (void)op;
  (void)variant;
  (void)params;
  (void)work;
  (void)work_len;
  return 0;
}
#endif  // SLH_RUST

#if defined(TREZOR_EMULATOR) || defined(SLH_IN_APP)
// The emulator, and a model without secmon: the coreapp calls this world's
// signer directly.
uint32_t slh_secure_bench(uint32_t op, uint32_t variant, uint32_t params,
                          uint8_t *work, size_t work_len) {
  return slh_bench_local(op, variant, params, work, work_len);
}
#endif
