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

#include <sec/slh_bench.h>
#include <sec/slh_bonsai.h>
#include <sec/slh_leansphincs128.h>
#include <sec/slh_leansphincs160.h>
#include <sec/slh_secure_bench.h>
#include <sec/slh_shrincs.h>
#include <sec/slh_sign.h>

#include "memzero.h"
#include "sha2.h"

// The benchmark interface is not a production interface (gaps.md G15): it
// takes SK, PK.root and the top cache from the caller, returns SK at key
// generation, signs under the caller's key and reports which check refused
// at which step (a tuning aid for a fault attacker). A production build that
// includes it stops here; nothing else ties the benchmark switch to
// PRODUCTION.
#if SLH_PRODUCTION
#error "the SLH benchmark interface is not for production builds (gaps.md G15)"
#endif

// Backend names in slh_bench_variants, by slh_secure_variant.
static const char *const variant_names[SLH_SECURE_VARIANT_COUNT] = {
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
#if SLH_KECCAK_RUNTIME
    [SLH_SECURE_KECCAK_IMPL_FIRST] = "keccak-tc",
    "keccak-c-tc",
    "rust-keccak-tc",
    "rust-keccak-c-tc",
    "keccak-mldsa",
    "keccak-c-mldsa",
    "rust-keccak-mldsa",
    "rust-keccak-c-mldsa",
    "keccak-xkcp",
    "keccak-c-xkcp",
    "rust-keccak-xkcp",
    "rust-keccak-c-xkcp",
    "keccak-eth",
    "keccak-c-eth",
    "rust-keccak-eth",
    "rust-keccak-c-eth",
#endif
};

// The hash family of each variant: 0 SHA-2, 1 SHAKE, 2 BLAKE2, 3 Keccak
// over ADRS, 4 Keccak over ADRSc; 5 Starknet L1's BLAKE2s (a build with it).
static const uint8_t variant_family[SLH_SECURE_VARIANT_COUNT] = {
    0,
    0,
    1,
    0,
    2,
    0,
    3,
    4,
    0,
    2,
    4,
    0,
    3,
    1,
#if SLH_HASH_BLAKE2S
    [SLH_SECURE_BLAKE2S] = 5,
    5,
#endif
#if SLH_KECCAK_RUNTIME
    [SLH_SECURE_KECCAK_IMPL_FIRST] = 3,
    4,
    3,
    4,
    3,
    4,
    3,
    4,
    3,
    4,
    3,
    4,
    3,
    4,
    3,
    4,
#endif
};

// The Rust signer's variants: the ids from rust-sha2 on (the C signer's
// BLAKE2s variant, added later, has an id after them).
#if SLH_HASH_BLAKE2S
#define IS_RUST_VARIANT(v)                                          \
  ((v) >= SLH_SECURE_RUST_SHA2 && (v) < SLH_SECURE_VARIANT_COUNT && \
   (v) != SLH_SECURE_BLAKE2S)
#else
#define IS_RUST_VARIANT(v) \
  ((v) >= SLH_SECURE_RUST_SHA2 && (v) < SLH_SECURE_VARIANT_COUNT)
#endif

#if SLH_HASH_BLAKE2S
// SLH-BLAKE2s is the two FIPS 205 sets (the backend would compute any set
// of n = 16 with FIPS 205's message hashing; none of those is a scheme).
static bool blake2s_set(uint32_t params) {
#if SLH_HAVE_128F
  if (params == SLH_SECURE_128F) return true;
#endif
  return params == SLH_SECURE_128S;
}
#endif

// By slh_secure_params; NULL where this world's profile leaves a set out.
static const slh_params *const params_list[SLH_SECURE_PARAMS_COUNT] = {
#if SLH_HAVE_128S
    &slh_params_128s,
#else
    NULL,
#endif
#if SLH_HAVE_SHRINCS
    &slh_params_shrincs,
#else
    NULL,
#endif
#if SLH_HAVE_BONSAI
    &slh_params_bonsai,
#else
    NULL,
#endif
#if SLH_HAVE_LEANSPHINCS128
    &slh_params_leansphincs128,
#else
    NULL,
#endif
#if SLH_HAVE_LEANSPHINCS160
    &slh_params_leansphincs160,
#else
    NULL,
#endif
#if SLH_HAVE_128F
    &slh_params_128f,
#endif
#if SLH_HAVE_SHA2HW_SETS
    [SLH_SECURE_BONSAI_SHA2HW] = &slh_params_bonsai_sha2hw,
    &slh_params_leansphincs160_sha2hw,
#endif
};

// Known answers for the fixed seed and message: PK.root, and SHA-256 of
// the deterministic signature (opt_rand = PK.seed), per family and
// parameter set. The SHA-2 128s ones match the vendored sphincsplus (host
// test test_slh_sign); the drafts' are regression values of the signer.
typedef struct {
  uint8_t pk_root[32];
  uint8_t sig_sha256[32];
} known_answer;

#include "slh_secure_bench_vectors.h"

// Official vectors (tests/official_vectors.py). ACVP (SLH-DSA-128s, and
// -128f where built): keygen from SK.seed || SK.prf || PK.seed to
// PK.seed || PK.root, then signing msg with SK and opt_rand to a signature
// of the given SHA-256.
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

// leanSPHINCS-128 (EIP-8504): the key of a 32-byte seed and its signature of a
// 32-byte message (EthLib's known answers).
typedef struct {
  uint8_t seed[32];
  uint8_t pk[32];
  uint8_t msg[32];
  uint8_t sig_sha256[32];
} leansphincs128_vector;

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

#if SLH_RUST
#include <sec/slh_rust.h>

#include "slh_bench_vectors.h"
#endif

static const uint8_t MSG[] = "SLH-DSA benchmark message";

#if SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP && !SLH_WHOLE_UNIT_CHECK
// A checked signature (SLH_STEPS_REDUNDANT, the whole signature) is built
// here, in this world's RAM, out of the caller's reach, and copied to the
// caller's buffer only once checked: an unchecked, possibly faulty
// signature never leaves this world. Per step (SLH_REDUNDANT_PER_STEP) the
// signer writes only checked units, straight to the caller's buffer, as
// does the whole-signature mode checked per unit (SLH_WHOLE_UNIT_CHECK).
#define CHECKED_SIG 1
static uint8_t g_checked_sig[SLH_MAX_SIG_BYTES];
#endif

// The stepped signature in progress (SLH_SECURE_OP_SIGN_BEGIN ..), in this
// world's RAM: the caller can start, continue or end it, not change it.
// The stepped key generation in progress shares its memory: one session
// at a time, the ID saying which (starting either ends the other).
#if SLH_SHARED_SESSIONS
// With the Rust signer in the image, its sessions share the room too: the
// glue defines it, of the larger's size (sec/src/slh_rust.rs, which has
// slh_c_sessions' size from this header), and reads it only while it owns
// it. The owner word, outside the room: 0 here (none, or this signer's),
// the glue's mark while its sessions are there; whoever takes the room
// finds it zeroed.
#include "slh_secure_sessions.h"
extern slh_c_sessions slh_session_room;
extern uint32_t slh_session_room_owner;
#define g_session slh_session_room
#else
static union {
  slh_sign_session sign;
  slh_keygen_session keygen;
} g_session;
#endif
#define g_steps g_session.sign
#define g_keygen g_session.keygen
static uint32_t g_steps_id;  // variant and parameter set + 1; 0: none
static uint32_t g_keygen_id;

#if defined(SLH_TEST_HOOKS) && !defined(__arm__) && SLH_MASK_OUTPUT
// Host tests (test_steps_fuzz): the C signing session's mask key while one
// is in progress, NULL otherwise, so the test can check that every masked
// unit left in the caller's buffer unmasks to the plain one.
const uint8_t *slh_bench_test_mask_key(void);
const uint8_t *slh_bench_test_mask_key(void) {
  return g_steps_id != 0 ? g_steps.mask_key : NULL;
}
#endif

// Ends whichever session is in progress (by its ID: the other's bytes are
// not a session) and zeroes the shared memory.
static void end_sessions(void) {
  if (g_steps_id != 0) slh_sign_abort(&g_steps);
  if (g_keygen_id != 0) slh_keygen_abort(&g_keygen);
  g_steps_id = 0;
  g_keygen_id = 0;
  memzero(&g_session, sizeof(g_session));
#if SLH_SHARED_SESSIONS
  // The room is this signer's (or nobody's) from here: the Rust glue
  // zeroes all of it before it reads it again. Its own sessions were ended
  // before (end_rust_sessions comes first wherever both are called).
  slh_session_room_owner = 0;
#endif
}

static void fixed_seed(uint8_t *seed, size_t len) {
  for (size_t i = 0; i < len; i++) seed[i] = (uint8_t)(i * 13 + 5);
}

static const slh_hash_vt *find_vt(uint32_t variant) {
  if (variant >= SLH_SECURE_VARIANT_COUNT) return NULL;
  if (variant_names[variant] == NULL) return NULL;  // an id not built
  for (size_t i = 0; i < slh_bench_variant_count; i++) {
    if (strcmp(slh_bench_variants[i].name, variant_names[variant]) == 0) {
      return slh_bench_variants[i].vt;
    }
  }
  return NULL;
}

// Work buffer layout: SK.seed || SK.prf || PK.seed || PK.root (4n bytes),
// the top-tree cache, the signature.
// The work buffer: the key (SK.seed, SK.prf of sk_bytes each, PK.seed,
// PK.root of n), the top-tree cache, the signature.
static size_t sk_bytes(const slh_params *p) {
  return p->sk_len != 0 ? p->sk_len : p->n;
}

static size_t key_bytes(const slh_params *p) {
  return 2 * sk_bytes(p) + 2u * p->n;
}

static size_t work_bytes(const slh_params *p) {
  return key_bytes(p) + slh_top_cache_bytes(p) + slh_sig_bytes(p);
}

static void key_load(slh_key *key, const uint8_t *w, const slh_params *p,
                     const slh_hash_vt *vt) {
  size_t sk = sk_bytes(p), n = p->n;
  memset(key, 0, sizeof(*key));
  memcpy(key->sk_seed, w, sk);
  memcpy(key->sk_prf, w + sk, sk);
  memcpy(key->pk_seed, w + 2 * sk, n);
  memcpy(key->pk_root, w + 2 * sk + n, n);
  (void)slh_key_bind(p, vt, key);  // the set and backend it signs with
}

static void key_store(uint8_t *w, const slh_key *key, const slh_params *p) {
  size_t sk = sk_bytes(p), n = p->n;
  memcpy(w, key->sk_seed, sk);
  memcpy(w + sk, key->sk_prf, sk);
  memcpy(w + 2 * sk, key->pk_seed, n);
  memcpy(w + 2 * sk + n, key->pk_root, n);
}

#if SLH_HAVE_SHRINCS
static uint8_t sk_shape(const uint8_t sk[82]) { return sk[64]; }
static uint8_t sk_depth(const uint8_t sk[82]) { return sk[65]; }
#endif

typedef struct {
  const slh_params *p;
  const slh_hash_vt *vt;
  const acvp_vector *v;
} acvp_check_arg;

#if SLH_HAVE_SHRINCS
typedef struct {
  const slh_hash_vt *vt;
  uint8_t pk[48];
} shrincs_check_arg;
#endif

#if SLH_HAVE_VERIFY
// A signature that verifies, and fails to once one byte is changed.
static bool verifies_and_rejects(bool (*check)(const void *, uint8_t *, size_t),
                                 const void *arg, uint8_t *sig, size_t len) {
  if (!check(arg, sig, len)) return false;
  sig[len / 2] ^= 1;
  bool forged = check(arg, sig, len);
  sig[len / 2] ^= 1;
  return !forged;
}

static bool acvp_check(const void *arg, uint8_t *sig, size_t len) {
  const acvp_check_arg *a = arg;
  return slh_verify(a->p, a->vt, a->v->sk + 32, a->v->sk + 48, a->v->msg,
                    a->v->msg_len, sig, len);
}

#if SLH_HAVE_BONSAI && SLH_HASH_BLAKE2
static bool bonsai_check(const void *arg, uint8_t *sig, size_t len) {
  const bonsai_vector *v = arg;
  return bonsai_verify(v->pk, sizeof(v->pk), v->msg, v->msg_len, v->ctx,
                       v->ctx_len, sig, len);
}
#endif

#if SLH_HAVE_LEANSPHINCS160 && SLH_HASH_KECCAK
static bool leansphincs160_check(const void *arg, uint8_t *sig, size_t len) {
  const leansphincs160_vector *v = arg;
  return leansphincs160_verify(v->pk, sizeof(v->pk), v->msg, sizeof(v->msg),
                               sig, len);
}
#endif

#if SLH_HAVE_LEANSPHINCS128 && SLH_HASH_KECCAK
static bool leansphincs128_check(const void *arg, uint8_t *sig, size_t len) {
  const leansphincs128_vector *v = arg;
  return leansphincs128_verify(v->pk, sizeof(v->pk), v->msg, sizeof(v->msg),
                               sig, len);
}
#endif

#if SLH_HAVE_SHRINCS
static bool shrincs_check(const void *arg, uint8_t *sig, size_t len) {
  const shrincs_check_arg *a = arg;
  return shrincs_verify(a->vt, a->pk, (const uint8_t *)"hello", 5, NULL, 0, sig,
                        len);
}
#endif
#else
// Without slh_verify the official vectors are checked by their digests.
#define verifies_and_rejects(check, arg, sig, len) ((void)(arg), true)
#endif  // SLH_HAVE_VERIFY

// The official vectors of a set on one backend; work holds the signature.
static uint32_t official(const slh_params *p, const slh_hash_vt *vt,
                         uint32_t variant, uint32_t params, uint8_t *work,
                         size_t work_len) {
  uint8_t digest[32];
  bool ok = false;
#if SLH_HAVE_128F
  if (params == SLH_SECURE_128S || params == SLH_SECURE_128F) {
#else
  if (params == SLH_SECURE_128S) {
#endif
    if (variant_family[variant] > 1) return 0;
    const acvp_vector *v = &acvp_vectors[variant_family[variant]][0];
#if SLH_HAVE_128F
    if (params == SLH_SECURE_128F) {
      v = &acvp_vectors_128f[variant_family[variant]];
    }
#endif
    if (work_len < v->sig_len) return 0;
    slh_key key;
    slh_keygen(p, vt, &key, v->seed, NULL);
    ok = memcmp(key.pk_seed, v->pk, 16) == 0 &&
         memcmp(key.pk_root, v->pk + 16, 16) == 0;
    memset(&key, 0, sizeof(key));
    memcpy(key.sk_seed, v->sk, 16);
    memcpy(key.sk_prf, v->sk + 16, 16);
    memcpy(key.pk_seed, v->sk + 32, 16);
    memcpy(key.pk_root, v->sk + 48, 16);
    (void)slh_key_bind(p, vt, &key);
    size_t len =
        slh_sign(p, vt, &key, v->msg, v->msg_len, v->opt_rand, NULL, work);
    memzero(&key, sizeof(key));
    sha256_Raw(work, len, digest);
    acvp_check_arg arg = {p, vt, v};
    ok = ok && len == v->sig_len &&
         memcmp(digest, v->sig_sha256, sizeof(digest)) == 0 &&
         verifies_and_rejects(acvp_check, &arg, work, len);
  }
#if SLH_HAVE_SHRINCS
  else if (params == SLH_SECURE_SHRINCS) {
    if (variant_family[variant] != 0) return 0;
    const shrincs_vector *v = &shrincs_official;
    if (work_len < v->sig_len) return 0;
    shrincs_key key;
    uint8_t sk[82];
    ok = shrincs_keygen(vt, v->seed, sk_shape(v->keygen_sk),
                        sk_depth(v->keygen_sk), &key, NULL);
    shrincs_key_serialize(&key, sk);
    ok = ok && memcmp(sk, v->keygen_sk, sizeof(sk)) == 0;
    shrincs_check_arg arg = {vt, {0}};
    shrincs_key_parse(&key, v->sign_sk);
    shrincs_pubkey(&key, arg.pk);
    size_t len =
        shrincs_sign_stateless(vt, &key, (const uint8_t *)"hello", 5, NULL, 0,
                               NULL, NULL, SLH_SIGN_FAST, work);
    memzero(&key, sizeof(key));
    memzero(sk, sizeof(sk));
    sha256_Raw(work, len, digest);
    ok = ok && len == v->sig_len &&
         memcmp(digest, v->sig_sha256, sizeof(digest)) == 0 &&
         verifies_and_rejects(shrincs_check, &arg, work, len);
  }
#endif
#if SLH_HAVE_LEANSPHINCS128 && SLH_HASH_KECCAK
  else if (params == SLH_SECURE_LEANSPHINCS128) {
    const leansphincs128_vector *v = &leansphincs128_official;
    if (variant_family[variant] != 3 || work_len < LEANSPHINCS128_SIG_BYTES)
      return 0;
    slh_key key;
    uint8_t pk[LEANSPHINCS128_PK_BYTES];
    ok = leansphincs128_keygen(v->seed, sizeof(v->seed), &key, NULL);
    leansphincs128_pubkey(&key, pk);
    ok = ok && memcmp(pk, v->pk, sizeof(pk)) == 0;
    size_t len = leansphincs128_sign(&key, v->msg, sizeof(v->msg), NULL,
                                     SLH_SIGN_FAST, work);
    memzero(&key, sizeof(key));
    sha256_Raw(work, len, digest);
    ok = ok && len == LEANSPHINCS128_SIG_BYTES &&
         memcmp(digest, v->sig_sha256, sizeof(digest)) == 0 &&
         verifies_and_rejects(leansphincs128_check, v, work, len);
  }
#endif
#if SLH_HAVE_LEANSPHINCS160 && SLH_HASH_KECCAK
  else if (params == SLH_SECURE_LEANSPHINCS160) {
    const leansphincs160_vector *v = &leansphincs160_official;
    if (variant_family[variant] != 4 || work_len < LEANSPHINCS160_SIG_BYTES)
      return 0;
    // The standard profile's keygen builds 2^10 one-time keys.
    uint8_t *cache = work + LEANSPHINCS160_SIG_BYTES;
    if (work_len < LEANSPHINCS160_SIG_BYTES + slh_top_cache_bytes(p)) return 0;
    slh_key key;
    uint8_t pk[LEANSPHINCS160_PK_BYTES];
    ok = leansphincs160_keygen(v->seed, sizeof(v->seed), &key, cache);
    leansphincs160_pubkey(&key, pk);
    ok = ok && memcmp(pk, v->pk, sizeof(pk)) == 0;
    size_t len = leansphincs160_sign(&key, v->msg, sizeof(v->msg), cache,
                                     SLH_SIGN_FAST, work);
    memzero(&key, sizeof(key));
    sha256_Raw(work, len, digest);
    ok = ok && len == LEANSPHINCS160_SIG_BYTES &&
         memcmp(digest, v->sig_sha256, sizeof(digest)) == 0 &&
         verifies_and_rejects(leansphincs160_check, v, work, len);
  }
#endif
#if SLH_HAVE_BONSAI && SLH_HASH_BLAKE2
  else if (params == SLH_SECURE_BONSAI) {
    const bonsai_vector *v = &bonsai_official;
    if (variant_family[variant] != 2 || work_len < BONSAI_SIG_BYTES) return 0;
    slh_key key;
    uint8_t pk[BONSAI_PK_BYTES];
    ok = bonsai_keygen(v->secret, v->pk_seed, BONSAI_REGULAR, &key, NULL);
    bonsai_pubkey(&key, pk);
    ok = ok && memcmp(pk, v->pk, sizeof(pk)) == 0;
    size_t len = bonsai_sign(BONSAI_REGULAR, &key, v->msg, v->msg_len, v->ctx,
                             v->ctx_len, NULL, SLH_SIGN_FAST, work);
    memzero(&key, sizeof(key));
    sha256_Raw(work, len, digest);
    ok = ok && len == BONSAI_SIG_BYTES &&
         memcmp(digest, v->sig_sha256, sizeof(digest)) == 0 &&
         verifies_and_rejects(bonsai_check, v, work, len);
  }
#endif
  return ok;
}

// SLH_BENCH_PARAMS (experiments only): the parameter sets offered, one bit
// per slh_secure_params (default: every set the profile builds). The
// others report unavailable. Read at run time, so the compiler keeps every
// set's code and the footprint is the unmasked one.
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
// 7.3 KB below this entry with the default sets, 10.4 KB (Bonsai) in the
// CI's four-scheme build and 8.7 KB (128s) in a build with 128f, the C and
// the Rust signer alike; a redundant one 7.2 KB; a fixed 6 KB scrub left the
// deepest frames. On the host (tests, the emulator) the stack is not ours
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
static bool sessions_open(void);
// A signature the persistent store's marker stands for (SLH_FAULT_STORE,
// slh_fault_store_begin): set from before it computes anything until it
// ends, however it ends.
static bool g_store_open;

#if SLH_KECCAK_RUNTIME
// The Rust signer runs on its own Keccak, not the image's, where the
// defines say so (SLH_RUST_EXTERN_KECCAK=0, or SLH_RUST_EXTERN=0 alone; a
// variant preset that leaves the image's out is not seen here).
#if (defined(SLH_RUST_EXTERN_KECCAK) && !SLH_RUST_EXTERN_KECCAK) || \
    (defined(SLH_RUST_EXTERN) && !SLH_RUST_EXTERN &&                \
     !defined(SLH_RUST_EXTERN_KECCAK))
#define RUST_OWN_KECCAK 1
#else
#define RUST_OWN_KECCAK 0
#endif

// A Keccak implementation's variant (SLH_SECURE_KECCAK_IMPL_*): its base
// variant on that permutation, which the call selects and restores after.
static uint32_t keccak_impl_local(uint32_t op, uint32_t variant,
                                  uint32_t params, uint8_t *work,
                                  size_t work_len) {
  if (variant < SLH_SECURE_KECCAK_IMPL_FIRST ||
      variant > SLH_SECURE_KECCAK_IMPL_LAST) {
    return bench_local(op, variant, params, work, work_len);
  }
  static const uint8_t base[4] = {SLH_SECURE_KECCAK, SLH_SECURE_KECCAK_C,
                                  SLH_SECURE_RUST_KECCAK,
                                  SLH_SECURE_RUST_KECCAK_C};
  uint32_t k = variant - SLH_SECURE_KECCAK_IMPL_FIRST;
  if (RUST_OWN_KECCAK && k % 4 >= 2) return 0;
  if (!slh_keccak_select((slh_keccak_impl)(SLH_KECCAK_IMPL_TC + k / 4))) {
    return 0;
  }
  uint32_t r = bench_local(op, base[k % 4], params, work, work_len);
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
  if (g_busy != 0) return 0;  // checked twice: one skip does not enter
  g_busy = BUSY_W;
  // A signature the store's marker stands for: begun (an earlier session,
  // which this one's begin ends, ended first), then ended when no session
  // is left (SLH_FAULT_STORE; weak no-ops without it).
  uint32_t base =
      op & ~(SLH_SECURE_FLAG_USB_MASKED | SLH_SECURE_FLAG_FORS_ONCE |
             SLH_SECURE_FLAG_NO_CACHE | SLH_SECURE_FLAG_REDUNDANT);
  bool signs = base == SLH_SECURE_OP_SIGN_BEGIN || base == SLH_SECURE_OP_SIGN ||
               base == SLH_SECURE_OP_SIGN_FULL;
  uint32_t r = 0;
  if (g_store_open && (signs || !sessions_open())) {
    slh_fault_store_end();
    g_store_open = false;
  }
  if (!signs || (g_store_open = slh_fault_store_begin())) {
    r = keccak_impl_local(op, variant, params, work, work_len);
  } else {
    // The store failed: the earlier session this begin would have ended
    // ends here, so none goes on without a marker.
    end_all();
  }
  if (g_store_open && !sessions_open()) {
    slh_fault_store_end();
    g_store_open = false;
  }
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
                              const slh_params *p, const uint8_t *work) {
  const known_answer *ka = &known_answers[variant_family[variant]][params];
  uint8_t digest[32];
  sha256_Raw(work + key_bytes(p) + slh_top_cache_bytes(p), slh_sig_bytes(p),
             digest);
  return memcmp(work + key_bytes(p) - p->n, ka->pk_root, p->n) == 0 &&
         memcmp(digest, ka->sig_sha256, sizeof(digest)) == 0;
}

#if SLH_RUST
static uint32_t rust_local(uint32_t op, uint32_t variant, uint32_t params,
                           uint8_t *work, size_t work_len);
static void end_rust_sessions(void);
#endif

static uint32_t bench_local(uint32_t op, uint32_t variant, uint32_t params,
                            uint8_t *work, size_t work_len) {
#if SLH_HASH_BLAKE2S
#endif
  if (IS_RUST_VARIANT(variant)) {
#if SLH_RUST
    return rust_local(op, variant, params, work, work_len);
#else
    return 0;
#endif
  }
  bool no_cache = (op & SLH_SECURE_FLAG_NO_CACHE) != 0;
  slh_sign_steps steps = (slh_sign_steps)(((op & SLH_SECURE_FLAG_FORS_ONCE) != 0
                                               ? SLH_STEPS_FORS_ONCE
                                               : 0) |
                                          ((op & SLH_SECURE_FLAG_REDUNDANT) != 0
                                               ? SLH_STEPS_REDUNDANT
                                               : 0));
  op &= ~(SLH_SECURE_FLAG_USB_MASKED | SLH_SECURE_FLAG_FORS_ONCE |
          SLH_SECURE_FLAG_NO_CACHE | SLH_SECURE_FLAG_REDUNDANT);
  // A Rust session in progress ends with a C one starting.
#if SLH_RUST
  if (op == SLH_SECURE_OP_SIGN_BEGIN || op == SLH_SECURE_OP_KEYGEN_BEGIN) {
    end_rust_sessions();
  }
#endif
  const slh_hash_vt *vt = find_vt(variant);
  if (vt == NULL || params >= SLH_SECURE_PARAMS_COUNT ||
      params_list[params] == NULL || (bench_params & (1u << params)) == 0 ||
      !slh_backend_fits(params_list[params], vt)) {
    return 0;
  }
#if SLH_HASH_BLAKE2S
  if (vt == &slh_hash_blake2s && !blake2s_set(params)) return 0;
#endif
  const slh_params *p = params_list[params];
  size_t need = work_bytes(p);
  if (op == SLH_SECURE_OP_WORK_BYTES) {
    return (uint32_t)need;
  }
  if (op == SLH_SECURE_OP_FEATURES) {
    return (SLH_HAVE_VERIFY ? SLH_SECURE_FEATURE_VERIFY : 0) |
           (SLH_HAVE_REDUNDANT ? SLH_SECURE_FEATURE_REDUNDANT : 0) |
           SLH_SECURE_FEATURE_STEPS |
           (SLH_REDUNDANT_PER_STEP ? SLH_SECURE_FEATURE_PER_STEP : 0);
  }
  if (op == SLH_SECURE_OP_WHERE) return where();
  if (op == SLH_SECURE_OP_KAT) {
    for (size_t i = 0; i < slh_bench_variant_count; i++) {
      if (slh_bench_variants[i].vt == vt) {
        return slh_bench_kat(&slh_bench_variants[i]) == SLH_OP_COUNT;
      }
    }
    return 0;
  }
  if (work == NULL || work_len < need) {
    return 0;
  }
  // Again, through a volatile read: one skipped check does not let the
  // writes below run past the caller's buffer.
  volatile size_t checked_len = work_len;
  if (checked_len < need) return 0;

  const size_t n = p->n;
  uint8_t *cache = work + key_bytes(p);
  uint8_t *sig = cache + slh_top_cache_bytes(p);
  const size_t sig_len = slh_sig_bytes(p);
  slh_key key;
  uint32_t ok = 0;

  switch (op) {
    case SLH_SECURE_OP_KEYGEN: {
      uint8_t seed[2 * SLH_MAX_SK + SLH_MAX_N];
      fixed_seed(seed, 2 * sk_bytes(p) + n);
      ok = slh_keygen(p, vt, &key, seed, cache);
      memzero(seed, sizeof(seed));
      key_store(work, &key, p);
    } break;

    case SLH_SECURE_OP_SIGN:
    case SLH_SECURE_OP_SIGN_FULL:
      key_load(&key, work, p, vt);
      ok = slh_sign(p, vt, &key, MSG, sizeof(MSG) - 1, key.pk_seed,
                    op == SLH_SECURE_OP_SIGN ? cache : NULL, sig) == sig_len;
      break;

#if SLH_HAVE_VERIFY
    case SLH_SECURE_OP_VERIFY:
      key_load(&key, work, p, vt);
      ok = slh_verify(p, vt, key.pk_seed, key.pk_root, MSG, sizeof(MSG) - 1,
                      sig, sig_len);
      break;
#endif

    case SLH_SECURE_OP_CHECK:
      ok = check_answers(variant, params, p, work);
      break;

    case SLH_SECURE_OP_SIGN_BEGIN: {
      key_load(&key, work, p, vt);
      end_sessions();
      uint8_t *out = sig;
#if CHECKED_SIG
      if (steps & SLH_STEPS_REDUNDANT) {
        if (sig_len > sizeof(g_checked_sig)) break;
        out = g_checked_sig;
      }
#endif
      if (slh_sign_begin(&g_steps, p, vt, &key, MSG, sizeof(MSG) - 1,
                         key.pk_seed, no_cache ? NULL : cache, out, steps)) {
        g_steps_id = (variant << 8 | params) + 1;
        ok = g_steps.total;
      }
    } break;

    case SLH_SECURE_OP_KEYGEN_BEGIN: {
      uint8_t seed[2 * SLH_MAX_SK + SLH_MAX_N];
      fixed_seed(seed, 2 * sk_bytes(p) + n);
      end_sessions();
      if (slh_keygen_begin(&g_keygen, p, vt, seed, cache)) {
        g_keygen_id = (variant << 8 | params) + 1;
        ok = g_keygen.total;
      }
      memzero(seed, sizeof(seed));
    } break;

    case SLH_SECURE_OP_KEYGEN_STEP:
      if (g_keygen_id == (variant << 8 | params) + 1) {
        g_keygen.top_cache = cache;  // the caller's buffer, as given now
        int r = slh_keygen_step(&g_keygen);
        if (r < 0) {
          g_keygen_id = 0;
        } else {
          ok = g_keygen.done;
        }
      }
      break;

    case SLH_SECURE_OP_KEYGEN_FINISH:
      if (g_keygen_id == (variant << 8 | params) + 1 &&
          slh_keygen_finish(&g_keygen, &key)) {
        key_store(work, &key, p);
        ok = 1;
      } else if (g_keygen_id != 0) {  // not a signature's bytes
        slh_keygen_abort(&g_keygen);
      }
      g_keygen_id = 0;
      break;

    case SLH_SECURE_OP_SIGN_STEP:
      if (g_steps_id == (variant << 8 | params) + 1) {
        // The caller's buffer as given now (refused for a session writing
        // to g_checked_sig).
        slh_sign_set_output(&g_steps, sig);
        // The cache too (it is checked against PK.root before release).
        if (g_steps.top_cache != NULL) g_steps.top_cache = cache;
        int r = slh_sign_step(&g_steps);
        if (r < 0) {
          g_steps_id = 0;
#if CHECKED_SIG
          memzero(g_checked_sig, sizeof(g_checked_sig));
#endif
        } else {
          ok = g_steps.done;
        }
      }
      break;

    case SLH_SECURE_OP_SIGN_FINISH:
      if (g_steps_id == (variant << 8 | params) + 1) {
        bool redundant = g_steps.redundant;
        size_t got = slh_sign_finish(&g_steps);
        ok = got == sig_len;
#if CHECKED_SIG
        // Released only now, checked: an unfinished signature is wiped
        // before the decision, which is made twice.
        if (redundant && !ok) memzero(g_checked_sig, sizeof(g_checked_sig));
        if (redundant && ok && got == sig_len) {
          memcpy(sig, g_checked_sig, sig_len);
        }
        if (redundant) memzero(g_checked_sig, sizeof(g_checked_sig));
#endif
        (void)redundant;
      } else if (g_steps_id != 0) {  // not a keygen's bytes
        slh_sign_abort(&g_steps);
#if CHECKED_SIG
        memzero(g_checked_sig, sizeof(g_checked_sig));
#endif
      }
      g_steps_id = 0;
      break;

    case SLH_SECURE_OP_OFFICIAL:
      ok = official(p, vt, variant, params, work, work_len);
      break;

    default:
      break;
  }
  memzero(&key, sizeof(key));
  return ok;
}

#if SLH_RUST
// ---------------------------------------------------------------------------
// The Rust signer's variants (slh_rust.h): the same operations on the same
// work buffer layout, messages, seeds and known answers as the C ones.
// ---------------------------------------------------------------------------

#if SLH_HASH_SHA2_HW && !defined(SLH_HW_MOCK)
// The Rust HASH peripheral backend's registers (its HASH_BASE) and clock
// (as the C backend's seed()).
#include <trezor_bsp.h>

_Static_assert(HASH_BASE == 0x520C0400UL, "slh_rust.rs: HASH_BASE");
void slh_rust_hash_clock_enable(void) { __HAL_RCC_HASH_CLK_ENABLE(); }
#endif

// The image's one instance, called by its names.
#define RUST(f) slh_rust_##f
#define RUST_LAST(f) slh_rust_##f
#define RUST_INFO SLH_RUST_INFO

// Per instance, by its place (0 in an image of one): why its last operation
// failed (SLH_SECURE_OP_LAST_ERROR, the code of slh_rust.h; 0: none) and
// the steps its signing session ran.
#define RUST_INSTANCES 1
static struct {
  uint32_t error, steps;
} g_rust_diag[RUST_INSTANCES];
static uint32_t g_rust_inst;  // the place of R

// Records why an operation failed: op, reason, step, progress (done of
// total).
static void rust_note(uint32_t op, uint32_t why, uint32_t step, uint32_t done,
                      uint32_t total) {
  uint32_t permille =
      total == 0 ? 0 : (uint32_t)((uint64_t)done * 1000 / total);
  if (permille > 0xfff) permille = 0xfff;
  g_rust_diag[g_rust_inst].error =
      op << 28 | (why & 0xf) << 24 | (step & 0xfff) << 12 | permille;
}

// Whether the image has the Rust variant.
static bool rust_instance(uint32_t *variant) {
#if SLH_HASH_BLAKE2S
  if (*variant == SLH_SECURE_RUST_BLAKE2S) return true;
#endif
#if SLH_RUST_SHAKE
  if (*variant == SLH_SECURE_RUST_SHAKE) return true;
#endif
  return *variant <= SLH_SECURE_RUST_KECCAK;
}

// The Rust signer's key (slh_rust.h): the instance's own layout, from and to
// the work buffer's packed one, as key_load and key_store for the C
// signer's. False for a set the layout does not hold.
// The function family of a Rust variant's backend (hardening.md H33), as
// trezor_slh's Backend::suite gives it: 0 for none.
static uint32_t rust_suite(uint32_t variant) {
  switch (variant) {
    case SLH_SECURE_RUST_SHA2:
    case SLH_SECURE_RUST_SHA2_HW:
      return SLH_SUITE_SHA2;
    case SLH_SECURE_RUST_BLAKE2:
      return SLH_SUITE_ZIP274;
    case SLH_SECURE_RUST_KECCAK_C:
      return SLH_SUITE_KECCAK_C;
    case SLH_SECURE_RUST_KECCAK:
      return SLH_SUITE_KECCAK;
    case SLH_SECURE_RUST_SHAKE:
      return SLH_SUITE_SHAKE;
#if SLH_HASH_BLAKE2S
    case SLH_SECURE_RUST_BLAKE2S:
      return SLH_SUITE_BLAKE2S;
#endif
    default:
      return 0;
  }
}

static bool rust_key_load(uint8_t *key, const uint8_t *w, const slh_params *p,
                          uint32_t variant) {
  size_t sk = sk_bytes(p), n = p->n;
  size_t ks = RUST_INFO.key_sk, kn = RUST_INFO.key_n;
  memzero(key, SLH_RUST_KEY_MAX);
  if (sk > ks || n > kn) return false;
  memcpy(key, w, sk);
  memcpy(key + ks, w + sk, sk);
  memcpy(key + 2 * ks, w + 2 * sk, n);
  memcpy(key + 2 * ks + kn, w + 2 * sk + n, n);
  // The set digest after PK.root (hardening.md H24): the C's and the Rust's
  // are the same bytes for the same set.
  uint8_t dg[32];
  if (slh_params_inadmissible(p, dg) != 0 || rust_suite(variant) == 0) return false;
  slh_key_commit(dg, rust_suite(variant), key + 2 * ks + 2 * kn);
  return true;
}

static void rust_key_store(uint8_t *w, const uint8_t *key,
                           const slh_params *p) {
  size_t sk = sk_bytes(p), n = p->n;
  size_t ks = RUST_INFO.key_sk, kn = RUST_INFO.key_n;
  memcpy(w, key, sk);
  memcpy(w + sk, key + ks, sk);
  memcpy(w + 2 * sk, key + 2 * ks, n);
  memcpy(w + 2 * sk + n, key + 2 * ks + kn, n);
}

static uint32_t g_rust_steps_id;  // variant and parameter set + 1; 0: none
static uint32_t g_rust_keygen_id;
// The sessions' progress (done, total) as their calls gave it.
static uint32_t g_rust_done, g_rust_total;
#if !SLH_RUST_MIN
static uint32_t g_rust_kg_done, g_rust_kg_total;
#endif

static void end_rust_sessions(void) {
  {
    if (g_rust_steps_id != 0) RUST_LAST(sign_abort)(NULL, 0);
#if !SLH_RUST_MIN
    if (g_rust_keygen_id != 0) RUST_LAST(keygen_abort)();
#endif
  }
  g_rust_steps_id = 0;
  g_rust_keygen_id = 0;
}

// The C hash-level known answers (slh_bench_vectors.h) of the family.
static uint32_t rust_kat(const slh_rust_set *set, uint32_t variant) {
  static const char *const family[] = {
      "sha2",    "shake", "blake2", "keccak", "keccak-c",
#if SLH_HASH_BLAKE2S
      "blake2s",
#endif
  };
  const char *name = family[variant_family[variant]];
  uint8_t out[6][20];
  uint32_t n = 0;
#if !SLH_RUST_MIN
  n = RUST(kat)(set, out);
#endif
  for (size_t i = 0; i < sizeof(slh_bench_vectors) / sizeof(*slh_bench_vectors);
       i++) {
    if (n != 0 && strcmp(slh_bench_vectors[i].name, name) == 0) {
      for (int op = 0; op < 6; op++) {
        // The first that differs: F, H, PRF, T, chain, WOTS leaf.
        if (memcmp(out[op], slh_bench_vectors[i].out[op], n) != 0) {
          rust_note(11, 15, (uint32_t)op, 0, 0);
          return 0;
        }
      }
      return 1;
    }
  }
  rust_note(11, 0, 0, 0, 0);
  (void)set;
  return 0;
}

// A signing result as a length: 0 for a refusal.
static size_t rust_len(int32_t r) { return r > 0 ? (size_t)r : 0; }

typedef struct {
  const slh_rust_set *set;
  const uint8_t *pk, *msg;  // PK.seed || PK.root
  size_t msg_len;
} rust_check_arg;

#if SLH_HAVE_VERIFY

// Verification, a rejection recorded.
static uint32_t rust_verify(const slh_rust_set *set, const uint8_t *pk,
                            const uint8_t *msg, size_t msg_len,
                            const uint8_t *sig, size_t sig_len) {
  uint32_t ok = RUST(verify)(set, pk, msg, msg_len, sig, sig_len);
  if (!ok) rust_note(3, 15, 0, 0, 0);
  return ok;
}

#if !SLH_RUST_MIN
static bool rust_check(const void *arg, uint8_t *sig, size_t len) {
  const rust_check_arg *a = arg;
  return rust_verify(a->set, a->pk, a->msg, a->msg_len, sig, len) != 0;
}
#endif

#if SLH_HAVE_SHRINCS && !SLH_RUST_MIN
static bool rust_shrincs_check(const void *arg, uint8_t *sig, size_t len) {
  return RUST(shrincs_verify)(arg, (const uint8_t *)"hello", 5, sig, len);
}
#endif

#if SLH_HAVE_BONSAI && !SLH_RUST_MIN
static bool rust_bonsai_check(const void *arg, uint8_t *sig, size_t len) {
  const bonsai_vector *v = arg;
  return RUST(bonsai_verify)(v->pk, v->msg, v->msg_len, v->ctx, v->ctx_len, sig,
                             len);
}
#endif
#endif

// The official vectors of a set on a Rust variant, as official() checks
// them on a C one; work holds the signature.
#if !SLH_RUST_MIN
static uint32_t rust_official(const slh_params *p, const slh_rust_set *set,
                              uint32_t variant, uint32_t params, uint8_t *work,
                              size_t work_len) {
  // The key packed (SK.seed || SK.prf || PK.seed || PK.root) and the Rust
  // signer's own.
  uint8_t digest[32], key[2 * 32 + 2 * 32], rkey[SLH_RUST_KEY_MAX] = {0};
  bool ok = false;
  size_t len = 0;
#if SLH_RUST_SHAKE
  // SLH-DSA-SHAKE-128s: the SHAKE family's ACVP vector, checked as the
  // SHA-2 one below.
  if (params == SLH_SECURE_128S && variant_family[variant] == 1) {
    const acvp_vector *v = &acvp_vectors[1][0];
    if (work_len < v->sig_len) return 0;
    ok = RUST(keygen)(set, v->seed, 48, rkey, NULL, 0) > 0;
    rust_key_store(key, rkey, p);
    ok = ok && memcmp(key + 32, v->pk, 32) == 0;
    len = rust_key_load(rkey, v->sk, p, variant)
              ? rust_len(RUST(sign)(set, rkey, v->msg, v->msg_len, v->opt_rand,
                                    NULL, 0, 0, work, work_len))
              : 0;
    sha256_Raw(work, len, digest);
    rust_check_arg arg = {set, v->sk + 32, v->msg, v->msg_len};
    ok = ok && len == v->sig_len &&
         memcmp(digest, v->sig_sha256, sizeof(digest)) == 0 &&
         verifies_and_rejects(rust_check, &arg, work, len);
    memzero(key, sizeof(key));
    memzero(rkey, sizeof(rkey));
    return ok;
  }
#endif
#if SLH_HAVE_128F
  if ((params == SLH_SECURE_128S || params == SLH_SECURE_128F) &&
      variant_family[variant] == 0) {
#else
  if (params == SLH_SECURE_128S && variant_family[variant] == 0) {
#endif
    const acvp_vector *v = &acvp_vectors[0][0];
#if SLH_HAVE_128F
    if (params == SLH_SECURE_128F) v = &acvp_vectors_128f[0];
#endif
    if (work_len < v->sig_len) return 0;
    ok = RUST(keygen)(set, v->seed, 48, rkey, NULL, 0) > 0;
    rust_key_store(key, rkey, p);
    ok = ok && memcmp(key + 32, v->pk, 32) == 0;
    len = rust_key_load(rkey, v->sk, p, variant)
              ? rust_len(RUST(sign)(set, rkey, v->msg, v->msg_len, v->opt_rand,
                                    NULL, 0, 0, work, work_len))
              : 0;
    sha256_Raw(work, len, digest);
    rust_check_arg arg = {set, v->sk + 32, v->msg, v->msg_len};
    ok = ok && len == v->sig_len &&
         memcmp(digest, v->sig_sha256, sizeof(digest)) == 0 &&
         verifies_and_rejects(rust_check, &arg, work, len);
  }
#if SLH_HAVE_SHRINCS
  else if (params == SLH_SECURE_SHRINCS && variant_family[variant] == 0) {
    const shrincs_vector *v = &shrincs_official;
    if (work_len < v->sig_len) return 0;
    uint8_t sk[82], pk[48];
    ok = RUST(shrincs_keygen)(v->seed, sk_shape(v->keygen_sk),
                              sk_depth(v->keygen_sk), sk) &&
         memcmp(sk, v->keygen_sk, sizeof(sk)) == 0;
    // PK.seed || stateless root || stateful root (shrincs_pubkey).
    memcpy(pk, v->sign_sk + 32, 32);
    memcpy(pk + 32, v->sign_sk + 66, 16);
    len = RUST(shrincs_sign)(v->sign_sk, (const uint8_t *)"hello", 5, work,
                             work_len);
    memzero(sk, sizeof(sk));
    sha256_Raw(work, len, digest);
    ok = ok && len == v->sig_len &&
         memcmp(digest, v->sig_sha256, sizeof(digest)) == 0 &&
         verifies_and_rejects(rust_shrincs_check, pk, work, len);
  }
#endif
#if SLH_HAVE_LEANSPHINCS160 && SLH_HASH_KECCAK
  else if (params == SLH_SECURE_LEANSPHINCS160 &&
           variant_family[variant] == 4) {
    const leansphincs160_vector *v = &leansphincs160_official;
    uint8_t *cache = work + LEANSPHINCS160_SIG_BYTES;
    size_t cache_len = slh_top_cache_bytes(p);
    if (work_len < LEANSPHINCS160_SIG_BYTES + cache_len) return 0;
    // SK.seed and SK.prf of 32 bytes, PK.seed and PK.root of 20.
    ok = RUST(leansphincs160_keygen)(v->seed, rkey, cache, cache_len);
    rust_key_store(key, rkey, p);
    ok = ok && memcmp(key + 64, v->pk, 40) == 0;
    len = rust_len(RUST(sign)(set, rkey, v->msg, sizeof(v->msg), NULL, cache,
                              cache_len, 0, work, LEANSPHINCS160_SIG_BYTES));
    sha256_Raw(work, len, digest);
    rust_check_arg arg = {set, v->pk, v->msg, sizeof(v->msg)};
    ok = ok && len == LEANSPHINCS160_SIG_BYTES &&
         memcmp(digest, v->sig_sha256, sizeof(digest)) == 0 &&
         verifies_and_rejects(rust_check, &arg, work, len);
  }
#endif
#if SLH_HAVE_LEANSPHINCS128 && SLH_HASH_KECCAK
  else if (params == SLH_SECURE_LEANSPHINCS128 &&
           variant_family[variant] == 3) {
    const leansphincs128_vector *v = &leansphincs128_official;
    uint8_t *cache = work + LEANSPHINCS128_SIG_BYTES;
    size_t cache_len = slh_top_cache_bytes(p);
    if (work_len < LEANSPHINCS128_SIG_BYTES + cache_len) return 0;
    // SK.seed and SK.prf of 32 bytes, PK.seed and PK.root of 16.
    ok = RUST(leansphincs128_keygen)(v->seed, rkey, cache, cache_len);
    rust_key_store(key, rkey, p);
    ok = ok && memcmp(key + 64, v->pk, 32) == 0;
    len = rust_len(RUST(sign)(set, rkey, v->msg, sizeof(v->msg), NULL, cache,
                              cache_len, 0, work, LEANSPHINCS128_SIG_BYTES));
    sha256_Raw(work, len, digest);
    rust_check_arg arg = {set, v->pk, v->msg, sizeof(v->msg)};
    ok = ok && len == LEANSPHINCS128_SIG_BYTES &&
         memcmp(digest, v->sig_sha256, sizeof(digest)) == 0 &&
         verifies_and_rejects(rust_check, &arg, work, len);
  }
#endif
#if SLH_HAVE_BONSAI
  else if (params == SLH_SECURE_BONSAI && variant_family[variant] == 2) {
    const bonsai_vector *v = &bonsai_official;
    if (work_len < BONSAI_SIG_BYTES) return 0;
    ok = RUST(bonsai_keygen)(v->secret, v->pk_seed, rkey);
    rust_key_store(key, rkey, p);
    ok = ok && memcmp(key + 40, v->pk, 40) == 0;
    len = RUST(bonsai_sign)(rkey, v->msg, v->msg_len, v->ctx, v->ctx_len, work,
                            work_len);
    sha256_Raw(work, len, digest);
    ok = ok && len == BONSAI_SIG_BYTES &&
         memcmp(digest, v->sig_sha256, sizeof(digest)) == 0 &&
         verifies_and_rejects(rust_bonsai_check, v, work, len);
  }
#endif
  memzero(key, sizeof(key));
  memzero(rkey, sizeof(rkey));
  (void)p;
  (void)set;
  return ok;
}
#endif  // !SLH_RUST_MIN

static uint32_t rust_local(uint32_t op, uint32_t variant, uint32_t params,
                           uint8_t *work, size_t work_len) {
  // The session id keeps the image's variant (the instance included).
  uint32_t id = (variant << 8 | params) + 1;
  if (!rust_instance(&variant)) return 0;
  if ((op & 0xFF) == SLH_SECURE_OP_RUST_STATS) {
#if SLH_RUST_HW_STATS
    return RUST(stat)(op >> 24);
#else
    return 0;  // no counters
#endif
  }
  bool no_cache = (op & SLH_SECURE_FLAG_NO_CACHE) != 0;
  uint32_t steps =
      ((op & SLH_SECURE_FLAG_FORS_ONCE) != 0 ? SLH_STEPS_FORS_ONCE : 0) |
      ((op & SLH_SECURE_FLAG_REDUNDANT) != 0 ? SLH_STEPS_REDUNDANT : 0);
  op &= ~(SLH_SECURE_FLAG_USB_MASKED | SLH_SECURE_FLAG_FORS_ONCE |
          SLH_SECURE_FLAG_NO_CACHE | SLH_SECURE_FLAG_REDUNDANT);
  if (params >= SLH_SECURE_PARAMS_COUNT || params_list[params] == NULL ||
      (bench_params & (1u << params)) == 0) {
    return 0;
  }
  // The set as the instance computes it, for its calls.
  const slh_rust_set *set = RUST(set_of)(variant, params);
  if (set == NULL) return 0;
  // The C set: its sizes and work buffer layout are the Rust signer's.
  const slh_params *p = params_list[params];
  size_t need = work_bytes(p);
  if (op == SLH_SECURE_OP_WORK_BYTES) return (uint32_t)need;
  if (op == SLH_SECURE_OP_FEATURES) return RUST_INFO.features;
  if (op == SLH_SECURE_OP_WHERE) return where();
  if (op == SLH_SECURE_OP_LAST_ERROR) return g_rust_diag[g_rust_inst].error;
  g_rust_diag[g_rust_inst].error = 0;  // the code says why this one fails
  if (op == SLH_SECURE_OP_KAT) return rust_kat(set, variant);
  if (work == NULL || work_len < need) return 0;
  volatile size_t checked_len = work_len;
  if (checked_len < need) return 0;
  if (op == SLH_SECURE_OP_SIGN_BEGIN || op == SLH_SECURE_OP_KEYGEN_BEGIN) {
    // The Rust signer's own first (its sessions dropped while the room is
    // still its own), then the C's: a C session ends with a Rust one
    // starting.
    end_rust_sessions();
    end_sessions();
  }

  uint8_t *cache = work + key_bytes(p);
  size_t cache_len = slh_top_cache_bytes(p);
  uint8_t *sig = cache + cache_len;
  const size_t sig_len = slh_sig_bytes(p);
  const size_t n = p->n;
  const uint8_t *pk_seed = work + 2 * sk_bytes(p);
  (void)pk_seed;                        // verify only (SLH_HAVE_VERIFY)
  uint8_t key[SLH_RUST_KEY_MAX] = {0};  // the Rust signer's own layout
  uint32_t ok = 0;
  int32_t r = 0;  // the signer's result: above 0, or minus why not
#if SLH_RUST_HW_STATS && SLH_HASH_SHA2_HW && !defined(SLH_HW_MOCK)
  uint32_t t0 = DWT->CYCCNT;
#endif

  switch (op) {
    case SLH_SECURE_OP_KEYGEN: {
      uint8_t seed[2 * 32 + 32];
      fixed_seed(seed, 2 * sk_bytes(p) + n);
      r = RUST(keygen)(set, seed, 2 * sk_bytes(p) + n, key, cache, cache_len);
      memzero(seed, sizeof(seed));
      if (r < 0) rust_note(1, -r, 0, 0, 0);
      ok = r > 0;
      if (ok) rust_key_store(work, key, p);
    } break;

#if !SLH_RUST_MIN
    case SLH_SECURE_OP_SIGN:
    case SLH_SECURE_OP_SIGN_FULL:
      // Deterministic (opt_rand = PK.seed), as the C variants sign.
      if (!rust_key_load(key, work, p, variant)) {
        rust_note(2, 0, 0, 0, 0);  // refused before signing
        break;
      }
      r = RUST(sign)(set, key, MSG, sizeof(MSG) - 1, NULL,
                     op == SLH_SECURE_OP_SIGN ? cache : NULL, cache_len, 0, sig,
                     sig_len);
      if (r < 0) rust_note(2, -r, 0, 0, 0);
      ok = rust_len(r) == sig_len;
      break;
#endif

#if SLH_HAVE_VERIFY
    case SLH_SECURE_OP_VERIFY:
      ok = rust_verify(set, pk_seed, MSG, sizeof(MSG) - 1, sig, sig_len);
      break;
#endif

    case SLH_SECURE_OP_CHECK:
      ok = check_answers(variant, params, p, work);
      if (!ok) {
        // PK.root (14) or, with the key right, the signature (13).
        const known_answer *ka =
            &known_answers[variant_family[variant]][params];
        bool root = memcmp(work + key_bytes(p) - n, ka->pk_root, n) == 0;
        rust_note(10, root ? 13 : 14, 0, 0, 0);
      }
      break;

    case SLH_SECURE_OP_SIGN_BEGIN:
      if (rust_key_load(key, work, p, variant)) {
        g_rust_diag[g_rust_inst].steps = 0;
        r = RUST(sign_begin)(set, key, MSG, sizeof(MSG) - 1,
                             no_cache ? NULL : cache, cache_len, sig, sig_len,
                             steps);
        if (r < 0) rust_note(4, -r, 0, 0, 0);
      } else {
        rust_note(4, 0, 0, 0, 0);  // refused before signing
      }
      ok = r > 0 ? (uint32_t)r : 0;
      g_rust_steps_id = ok != 0 ? id : 0;
      g_rust_done = 0;
      g_rust_total = ok;
      break;

    case SLH_SECURE_OP_SIGN_STEP:
      if (g_rust_steps_id == id) {
        uint32_t step = ++g_rust_diag[g_rust_inst].steps;
        // The caller's buffers as given now.
        r = RUST(sign_step)(MSG, sizeof(MSG) - 1, cache, cache_len, sig,
                            sig_len);
        if (r > 0) {
          ok = g_rust_done = (uint32_t)r;
        } else {
          // The progress before the step; a session that is not active has
          // none (reason 11).
          bool at = r != -11;
          rust_note(5, -r, step, at ? g_rust_done : 0, at ? g_rust_total : 0);
          g_rust_steps_id = 0;
        }
      }
      break;

    case SLH_SECURE_OP_SIGN_FINISH:
      if (g_rust_steps_id == id) {
        r = RUST(sign_finish)(sig, sig_len);
        if (r == 0) {  // unfinished
          rust_note(6, 12, g_rust_diag[g_rust_inst].steps, g_rust_done,
                    g_rust_total);
        } else if (r < 0) {
          rust_note(6, -r, g_rust_diag[g_rust_inst].steps, 0, 0);
        }
        ok = rust_len(r) == sig_len;
      } else {
        end_rust_sessions();
      }
      g_rust_steps_id = 0;
      break;

#if !SLH_RUST_MIN
    case SLH_SECURE_OP_KEYGEN_BEGIN: {
      uint8_t seed[2 * 32 + 32];
      fixed_seed(seed, 2 * sk_bytes(p) + n);
      r = RUST(keygen_begin)(set, seed, 2 * sk_bytes(p) + n);
      memzero(seed, sizeof(seed));
      if (r < 0) rust_note(7, -r, 0, 0, 0);
      ok = r > 0 ? (uint32_t)r : 0;
      g_rust_keygen_id = ok != 0 ? id : 0;
      g_rust_kg_done = 0;
      g_rust_kg_total = ok;
    } break;

    case SLH_SECURE_OP_KEYGEN_STEP:
      if (g_rust_keygen_id == id) {
        r = RUST(keygen_step)(cache, cache_len);
        if (r > 0) {
          ok = g_rust_kg_done = (uint32_t)r;
        } else {
          // The progress before the step.
          if (r < 0) rust_note(8, -r, 0, g_rust_kg_done, g_rust_kg_total);
          g_rust_keygen_id = 0;
        }
      }
      break;

    case SLH_SECURE_OP_KEYGEN_FINISH:
      if (g_rust_keygen_id == id) {
        r = RUST(keygen_finish)(key);
        if (r < 0) rust_note(9, -r, 0, 0, 0);
        ok = r > 0;
        if (ok) rust_key_store(work, key, p);
      } else {
        end_rust_sessions();
      }
      g_rust_keygen_id = 0;
      break;

    case SLH_SECURE_OP_OFFICIAL:
      ok = rust_official(p, set, variant, params, work, work_len);
      if (!ok) rust_note(12, 15, 0, 0, 0);
      break;
#else
    // The production-shaped glue has no keygen in steps (its finish ends
    // what is in progress, as with no session) and no one-call signing,
    // so no official vectors.
    case SLH_SECURE_OP_KEYGEN_FINISH:
      end_rust_sessions();
      break;

    case SLH_SECURE_OP_OFFICIAL:
      rust_note(12, 15, 0, 0, 0);
      break;
#endif

    default:
      break;
  }
#if SLH_RUST_HW_STATS && SLH_HASH_SHA2_HW && !defined(SLH_HW_MOCK)
  RUST(stat_add)(0, DWT->CYCCNT - t0);
#endif
  memzero(key, sizeof(key));
  return ok;
}
#endif  // SLH_RUST

// An open session keeps SK.seed (in its hash context; SK.prf too for
// Bonsai), R, the nonce and the checked signature so far in this world's
// RAM until the next begin or finish. Nothing else in the firmware keeps a
// key past the storage's lock (storage_lock wipes its cached keys), so the
// sessions end with it: on the storage's lock and wipe, on suspend, and
// when nobody stepped them for SLH_IDLE_MS. Each is a refusal of the next
// step, not counted: the caller stopped, nothing was attacked.
static bool sessions_open(void) {
  bool open = g_steps_id != 0 || g_keygen_id != 0;
#if SLH_RUST
  open = open || g_rust_steps_id != 0 || g_rust_keygen_id != 0;
#endif
  return open;
}

// Ends the sessions and wipes what they kept (the caller holds the busy
// word).
static void end_all(void) {
#if SLH_RUST
  end_rust_sessions();  // before end_sessions, which zeroes the shared room
#endif
  end_sessions();
#if CHECKED_SIG
  memzero(g_checked_sig, sizeof(g_checked_sig));
#endif
  g_end_pending = 0;
  idle_rearm();  // none open: the timer stops
  // The store's marker is not cleared here (the timer's interrupt, a lock,
  // a suspend: no Optiga traffic there): the next operation clears it as it
  // enters; none before a power-off, the next begin counts it.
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
// world that runs both them and the signer: secmon, a kernel signer, the
// emulator. The coreapp signer (T2T1, T2B1) sees neither.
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

#if defined(TREZOR_EMULATOR) || defined(SLH_IN_APP)
// The emulator, and a model without secmon: the coreapp runs the signer and
// calls it directly.
uint32_t slh_secure_bench(uint32_t op, uint32_t variant, uint32_t params,
                          uint8_t *work, size_t work_len) {
  return slh_bench_local(op, variant, params, work, work_len);
}
#endif
