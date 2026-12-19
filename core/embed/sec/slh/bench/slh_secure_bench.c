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
#include <sec/slh_eip8141.h>
#include <sec/slh_eip8504.h>
#include <sec/slh_secure_bench.h>
#include <sec/slh_shrincs.h>
#include <sec/slh_sign.h>

#include "memzero.h"
#include "sha2.h"

// Backend names in slh_bench_variants, by slh_secure_variant.
static const char *const variant_names[SLH_SECURE_VARIANT_COUNT] = {
    "sha2",   "sha2-opt",   "shake",  "sha2-hw-reseed",
    "blake2", "sha2-small", "keccak", "keccak-c",
};

// The hash family of each variant: 0 SHA-2, 1 SHAKE, 2 BLAKE2, 3 Keccak
// over ADRS, 4 Keccak over ADRSc.
static const uint8_t variant_family[SLH_SECURE_VARIANT_COUNT] = {
    0, 0, 1, 0, 2, 0, 3, 4,
};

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
#if SLH_HAVE_EIP8504
    &slh_params_eip8504,
#else
    NULL,
#endif
#if SLH_HAVE_EIP8141
    &slh_params_eip8141,
#else
    NULL,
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

// Official vectors (tests/official_vectors.py). ACVP: keygen from
// SK.seed || SK.prf || PK.seed to PK.seed || PK.root, then signing msg
// with SK and opt_rand to a signature of the given SHA-256.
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

// EIP-8504 (leanSPHINCS): the key of a 32-byte seed and its signature of a
// 32-byte message (EthLib's known answers).
typedef struct {
  uint8_t seed[32];
  uint8_t pk[32];
  uint8_t msg[32];
  uint8_t sig_sha256[32];
} eip8504_vector;

// EIP-8141 (leanSPHINCS): the standard-profile key of a 32-byte seed and
// its signature of a 40-byte message (lean-sphincs's Tests/Spec.lean).
typedef struct {
  uint8_t seed[32];
  uint8_t pk[40];
  uint8_t msg[40];
  uint8_t sig_sha256[32];
} eip8141_vector;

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
static union {
  slh_sign_session sign;
  slh_keygen_session keygen;
} g_session;
#define g_steps g_session.sign
#define g_keygen g_session.keygen
static uint32_t g_steps_id;  // variant and parameter set + 1; 0: none
static uint32_t g_keygen_id;

// Ends whichever session is in progress (by its ID: the other's bytes are
// not a session) and zeroes the shared memory.
static void end_sessions(void) {
  if (g_steps_id != 0) slh_sign_abort(&g_steps);
  if (g_keygen_id != 0) slh_keygen_abort(&g_keygen);
  g_steps_id = 0;
  g_keygen_id = 0;
  memzero(&g_session, sizeof(g_session));
}

static void fixed_seed(uint8_t *seed, size_t len) {
  for (size_t i = 0; i < len; i++) seed[i] = (uint8_t)(i * 13 + 5);
}

static const slh_hash_vt *find_vt(uint32_t variant) {
  if (variant >= SLH_SECURE_VARIANT_COUNT) return NULL;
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

static void key_load(slh_key *key, const uint8_t *w, const slh_params *p) {
  size_t sk = sk_bytes(p), n = p->n;
  memset(key, 0, sizeof(*key));
  memcpy(key->sk_seed, w, sk);
  memcpy(key->sk_prf, w + sk, sk);
  memcpy(key->pk_seed, w + 2 * sk, n);
  memcpy(key->pk_root, w + 2 * sk + n, n);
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

#if SLH_HAVE_EIP8141 && SLH_HASH_KECCAK
static bool eip8141_check(const void *arg, uint8_t *sig, size_t len) {
  const eip8141_vector *v = arg;
  return eip8141_verify(v->pk, sizeof(v->pk), v->msg, sizeof(v->msg), sig, len);
}
#endif

#if SLH_HAVE_EIP8504 && SLH_HASH_KECCAK
static bool eip8504_check(const void *arg, uint8_t *sig, size_t len) {
  const eip8504_vector *v = arg;
  return eip8504_verify(v->pk, sizeof(v->pk), v->msg, sizeof(v->msg), sig, len);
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
  if (params == SLH_SECURE_128S) {
    if (variant_family[variant] > 1) return 0;
    const acvp_vector *v = &acvp_vectors[variant_family[variant]][0];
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
#if SLH_HAVE_EIP8504 && SLH_HASH_KECCAK
  else if (params == SLH_SECURE_EIP8504) {
    const eip8504_vector *v = &eip8504_official;
    if (variant_family[variant] != 3 || work_len < EIP8504_SIG_BYTES) return 0;
    slh_key key;
    uint8_t pk[EIP8504_PK_BYTES];
    ok = eip8504_keygen(v->seed, sizeof(v->seed), &key, NULL);
    eip8504_pubkey(&key, pk);
    ok = ok && memcmp(pk, v->pk, sizeof(pk)) == 0;
    size_t len =
        eip8504_sign(&key, v->msg, sizeof(v->msg), NULL, SLH_SIGN_FAST, work);
    memzero(&key, sizeof(key));
    sha256_Raw(work, len, digest);
    ok = ok && len == EIP8504_SIG_BYTES &&
         memcmp(digest, v->sig_sha256, sizeof(digest)) == 0 &&
         verifies_and_rejects(eip8504_check, v, work, len);
  }
#endif
#if SLH_HAVE_EIP8141 && SLH_HASH_KECCAK
  else if (params == SLH_SECURE_EIP8141) {
    const eip8141_vector *v = &eip8141_official;
    if (variant_family[variant] != 4 || work_len < EIP8141_SIG_BYTES) return 0;
    // The standard profile's keygen builds 2^10 one-time keys.
    uint8_t *cache = work + EIP8141_SIG_BYTES;
    if (work_len < EIP8141_SIG_BYTES + slh_top_cache_bytes(p)) return 0;
    slh_key key;
    uint8_t pk[EIP8141_PK_BYTES];
    ok = eip8141_keygen(v->seed, sizeof(v->seed), &key, cache);
    eip8141_pubkey(&key, pk);
    ok = ok && memcmp(pk, v->pk, sizeof(pk)) == 0;
    size_t len =
        eip8141_sign(&key, v->msg, sizeof(v->msg), cache, SLH_SIGN_FAST, work);
    memzero(&key, sizeof(key));
    sha256_Raw(work, len, digest);
    ok = ok && len == EIP8141_SIG_BYTES &&
         memcmp(digest, v->sig_sha256, sizeof(digest)) == 0 &&
         verifies_and_rejects(eip8141_check, v, work, len);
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
// The signer's deepest stack (slh_footprint.py: 4.2 KB) plus margin: what
// its frames left of secrets (hash states, PRF outputs, chain values) is
// overwritten after every operation.
#ifndef SLH_STACK_SCRUB
#define SLH_STACK_SCRUB 6144
#endif

__attribute__((noinline)) static void stack_scrub(void) {
  volatile uint8_t below[SLH_STACK_SCRUB];
  for (size_t i = 0; i < sizeof(below); i++) below[i] = 0;
}

#define BUSY_W 0xB5A3C61Eu
static volatile uint32_t g_busy;  // BUSY_W while an operation runs

bool slh_bench_active(void) { return g_busy != 0; }

uint32_t slh_bench_local(uint32_t op, uint32_t variant, uint32_t params,
                         uint8_t *work, size_t work_len) {
  if (g_busy != 0) return 0;
  if (g_busy != 0) return 0;  // checked twice: one skip does not enter
  g_busy = BUSY_W;
  uint32_t r = bench_local(op, variant, params, work, work_len);
  stack_scrub();
  g_busy = 0;
  return r;
}

static uint32_t bench_local(uint32_t op, uint32_t variant, uint32_t params,
                            uint8_t *work, size_t work_len) {
  bool no_cache = (op & SLH_SECURE_FLAG_NO_CACHE) != 0;
  slh_sign_steps steps = (slh_sign_steps)(((op & SLH_SECURE_FLAG_FORS_ONCE) != 0
                                               ? SLH_STEPS_FORS_ONCE
                                               : 0) |
                                          ((op & SLH_SECURE_FLAG_REDUNDANT) != 0
                                               ? SLH_STEPS_REDUNDANT
                                               : 0));
  op &= ~(SLH_SECURE_FLAG_USB_MASKED | SLH_SECURE_FLAG_FORS_ONCE |
          SLH_SECURE_FLAG_NO_CACHE | SLH_SECURE_FLAG_REDUNDANT);
  const slh_hash_vt *vt = find_vt(variant);
  if (vt == NULL || params >= SLH_SECURE_PARAMS_COUNT ||
      params_list[params] == NULL || (bench_params & (1u << params)) == 0 ||
      !slh_backend_fits(params_list[params], vt)) {
    return 0;
  }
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
  if (op == SLH_SECURE_OP_WHERE) {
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
      key_load(&key, work, p);
      ok = slh_sign(p, vt, &key, MSG, sizeof(MSG) - 1, key.pk_seed,
                    op == SLH_SECURE_OP_SIGN ? cache : NULL, sig) == sig_len;
      break;

#if SLH_HAVE_VERIFY
    case SLH_SECURE_OP_VERIFY:
      key_load(&key, work, p);
      ok = slh_verify(p, vt, key.pk_seed, key.pk_root, MSG, sizeof(MSG) - 1,
                      sig, sig_len);
      break;
#endif

    case SLH_SECURE_OP_CHECK: {
      const known_answer *ka = &known_answers[variant_family[variant]][params];
      uint8_t digest[32];
      sha256_Raw(sig, sig_len, digest);
      ok = memcmp(work + key_bytes(p) - n, ka->pk_root, n) == 0 &&
           memcmp(digest, ka->sig_sha256, sizeof(digest)) == 0;
    } break;

    case SLH_SECURE_OP_SIGN_BEGIN: {
      key_load(&key, work, p);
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

#if defined(TREZOR_EMULATOR) || defined(SLH_IN_APP)
// The emulator, and a model without secmon: the coreapp runs the signer and
// calls it directly.
uint32_t slh_secure_bench(uint32_t op, uint32_t variant, uint32_t params,
                          uint8_t *work, size_t work_len) {
  return slh_bench_local(op, variant, params, work, work_len);
}
#endif
