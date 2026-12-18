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

#if defined(SECMON) && defined(USE_TROPIC)
#include <sec/tropic.h>
#endif
#include <string.h>

#include <sec/slh_bench.h>
#include <sec/slh_secure_bench.h>
#include <sec/slh_shrincs.h>
#include <sec/slh_sign.h>

#include "memzero.h"
#include "sha2.h"

// Backend names in slh_bench_variants, by slh_secure_variant.
static const char *const variant_names[SLH_SECURE_VARIANT_COUNT] = {
    "sha2",
    "sha2-opt",
    "shake",
    "sha2-hw-seed-replay-236c",
    "sha2-hw-ctx",
    "blake2",
    "sha2-hw-ctx-exact",
};

// The hash family of each variant: 0 SHA-2, 1 SHAKE, 2 BLAKE2.
static const uint8_t variant_family[SLH_SECURE_VARIANT_COUNT] = {
    0, 0, 1, 0, 0, 2, 0,
};

// By slh_secure_params; NULL where this world's profile leaves a set out.
static const slh_params *const params_list[SLH_SECURE_PARAMS_COUNT] = {
#if SLH_HAVE_128S
    &slh_params_128s,
#else
    NULL,
#endif
#if SLH_HAVE_128F
    &slh_params_128f,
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
#if SLH_HAVE_LEAN
    &slh_params_lean,
#else
    NULL,
#endif
#if SLH_HAVE_SHRIMPS
    &slh_params_shrimps,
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

#include "slh_secure_bench_official.h"

static const uint8_t MSG[] = "SLH-DSA benchmark message";

// The stepped signature in progress (SLH_SECURE_OP_SIGN_BEGIN ..), in this
// world's RAM: the caller can start, continue or end it, not change it.
#if SLH_HAVE_REDUNDANT && (SLH_HAVE_STEPS || SLH_HAVE_ROOTS)
#define CHECKED_SIG 1
// A checked signature (slh_sign_checked, SLH_STEPS_REDUNDANT) is built here,
// in this world's RAM, out of the caller's reach, and copied to the caller's
// buffer only once checked: an unchecked, possibly faulty signature never
// leaves this world. The kernel's narrow copies share the generic signer's
// buffer (one signer runs at a time), sized for the largest signature of
// any copy.
// (The generic signer's sets are to cover the copies'; a copy whose
// signature would not fit refuses checked signing.)
#if defined(SLH_INSTANCE)
extern uint8_t checked_sig_shared[];
extern const size_t checked_sig_shared_bytes;
#define CHECKED_SIG_BYTES checked_sig_shared_bytes
#else
uint8_t checked_sig_shared[SLH_MAX_SIG_BYTES];
const size_t checked_sig_shared_bytes = sizeof(checked_sig_shared);
#define CHECKED_SIG_BYTES sizeof(checked_sig_shared)
#endif
#define g_checked_sig checked_sig_shared
#endif

#if SLH_HAVE_STEPS
static slh_sign_session g_steps;
static uint32_t g_steps_id;  // variant and parameter set + 1; 0: none
// The stepped key generation in progress, as g_steps.
static slh_keygen_session g_keygen;
static uint32_t g_keygen_id;
#endif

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
static size_t work_bytes(const slh_params *p) {
  return 4u * p->n + slh_top_cache_bytes(p) + slh_sig_bytes(p);
}

static void key_load(slh_key *key, const uint8_t *w, size_t n) {
  memset(key, 0, sizeof(*key));
  memcpy(key->sk_seed, w, n);
  memcpy(key->sk_prf, w + n, n);
  memcpy(key->pk_seed, w + 2 * n, n);
  memcpy(key->pk_root, w + 3 * n, n);
}

static void key_store(uint8_t *w, const slh_key *key, size_t n) {
  memcpy(w, key->sk_seed, n);
  memcpy(w + n, key->sk_prf, n);
  memcpy(w + 2 * n, key->pk_seed, n);
  memcpy(w + 3 * n, key->pk_root, n);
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
  if (params == SLH_SECURE_128S || params == SLH_SECURE_128F) {
    if (variant_family[variant] > 1) return 0;
    const acvp_vector *v = &acvp_vectors[variant_family[variant]][params];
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
  return ok;
}

#if SLH_PROFILING && defined(SECMON)
#include <trezor_bsp.h>

#include <sec/slh_profile.h>

// The cycle counter for slh_profile_clock, extended past its 32 bits (it
// wraps after 26.8 s at 160 MHz; the hooks run every few milliseconds).
static uint32_t prof_last;
static uint64_t prof_high;

static void prof_start(void) {
  CoreDebug->DEMCR |= CoreDebug_DEMCR_TRCENA_Msk;
  DWT->CTRL |= DWT_CTRL_CYCCNTENA_Msk;
  prof_last = DWT->CYCCNT;
  prof_high = 0;
}

static uint64_t prof_clock(void) {
  uint32_t now = DWT->CYCCNT;
  if (now < prof_last) prof_high += 1ull << 32;
  prof_last = now;
  return prof_high | now;
}
#endif

// SLH_BENCH_PARAMS (experiments only): the parameter sets offered, one bit
// per slh_secure_params (default: every set the profile builds). The
// others report unavailable, so the firmware lists only these benchmarks:
// a profile with SLH-DSA-128f in secmon adds more names than THP's
// BenchmarkNames buffer holds. 0x2: 128f only. Read at run time, so the
// compiler keeps every set's code and the footprint is the unmasked one.
#ifndef SLH_BENCH_PARAMS
#define SLH_BENCH_PARAMS 0xFFFFFFFFu
#endif
static volatile const uint32_t bench_params = SLH_BENCH_PARAMS;

// SLH_BENCH_STACK_PAD (experiments only): moves the signer's stack down by
// at least that many bytes, to see what the placement of its stack data
// costs. Not set, slh_bench_local is the function below itself.
#ifndef SLH_BENCH_STACK_PAD
#define SLH_BENCH_STACK_PAD 0
#endif

// SLH_SECURE_OP_MEM_BENCH (secmon): the same loops on different memories,
// so that their times differ only by the memory they use.
#define MEM_SPAN 2048u
#define ROR32(x, n) (((x) >> (n)) | ((x) << (32 - (n))))
static const uint32_t MEM_K[64] = {
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1,
    0x923f82a4, 0xab1c5ed5, 0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3,
    0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786,
    0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147,
    0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13,
    0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b,
    0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a,
    0x5b9cca4f, 0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208,
    0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2};
static uint32_t mem_loop_read(const volatile uint32_t *p, unsigned reps) {
  uint32_t sum = 0;
  for (unsigned r = 0; r < reps; r++) {
    for (unsigned i = 0; i < MEM_SPAN / 4; i++) sum += p[i];
  }
  return sum | 1u;
}

static uint32_t mem_loop_rmw(volatile uint32_t *p, unsigned reps) {
  for (unsigned r = 0; r < reps; r++) {
    for (unsigned i = 0; i < MEM_SPAN / 4; i++) p[i] = p[i] + i;
  }
  return p[0] | 1u;
}

static uint32_t mem_bench(uint32_t test, uint32_t at, uint8_t *work,
                          size_t work_len) {
  if (test == SLH_MEM_PROBE) return 1;
  if (test == SLH_MEM_ADDR) return (uint32_t)(uintptr_t)work;
  if (test == SLH_MEM_ALU) {
    uint32_t x = 1;
    for (unsigned i = 0; i < 2000000u; i++) {
      x = x * 1664525u + 1013904223u;
      x ^= x >> 13;
    }
    return x | 1u;
  }
  uint32_t stack_buf[MEM_SPAN / 4];
  volatile uint32_t *p = NULL;
  bool writable = false;
  // Only memory secmon may touch: its stack and the caller's buffer (the
  // fixed addresses of other SRAMs fault in secmon).
  switch (at) {
    case SLH_MEM_AT_STACK:
      memset(stack_buf, 0, sizeof(stack_buf));
      p = stack_buf;
      writable = true;
      break;
    case SLH_MEM_AT_WORK:
      if (work == NULL || work_len < MEM_SPAN) return 0;
      p = (volatile uint32_t *)(void *)work;
      writable = true;
      break;
    default:
      return 0;
  }
  uint32_t r = 0;
  if (test == SLH_MEM_SHA256 && writable) {
    // SHA-256 compressions with the message schedule (the signer's busiest
    // memory) where p points.
    uint32_t st[8] = {1, 2, 3, 4, 5, 6, 7, 8};
    for (unsigned n = 0; n < 4000u; n++) {
      for (unsigned i = 0; i < 16; i++) p[i] = n + i;
      for (unsigned i = 16; i < 64; i++) {
        uint32_t w15 = p[i - 15], w2 = p[i - 2];
        uint32_t s0 = ROR32(w15, 7) ^ ROR32(w15, 18) ^ (w15 >> 3);
        uint32_t s1 = ROR32(w2, 17) ^ ROR32(w2, 19) ^ (w2 >> 10);
        p[i] = p[i - 16] + s0 + p[i - 7] + s1;
      }
      uint32_t a = st[0], b = st[1], c = st[2], d = st[3], e = st[4], f = st[5],
               g = st[6], h = st[7];
      for (unsigned i = 0; i < 64; i++) {
        uint32_t t1 = h + (ROR32(e, 6) ^ ROR32(e, 11) ^ ROR32(e, 25)) +
                      ((e & f) ^ (~e & g)) + MEM_K[i] + p[i];
        uint32_t t2 = (ROR32(a, 2) ^ ROR32(a, 13) ^ ROR32(a, 22)) +
                      ((a & b) ^ (a & c) ^ (b & c));
        h = g;
        g = f;
        f = e;
        e = d + t1;
        d = c;
        c = b;
        b = a;
        a = t1 + t2;
      }
      st[0] += a;
      st[1] += b;
      st[2] += c;
      st[3] += d;
      st[4] += e;
      st[5] += f;
      st[6] += g;
      st[7] += h;
    }
    r = st[0] | 1u;
  } else if (test == SLH_MEM_READ) {
    r = mem_loop_read(p, 1000u);
  } else if (test == SLH_MEM_RMW && writable) {
    r = mem_loop_rmw(p, 1000u);
  }
  if (p == stack_buf) memzero(stack_buf, sizeof(stack_buf));
  return r;
}

#if SLH_BENCH_STACK_PAD > 0
static uint32_t bench_local(uint32_t op, uint32_t variant, uint32_t params,
                            uint8_t *work, size_t work_len);

uint32_t slh_bench_local(uint32_t op, uint32_t variant, uint32_t params,
                         uint8_t *work, size_t work_len) {
  // An array the compiler must keep in this frame, below which the
  // signer's frames then start.
  volatile uint8_t pad[SLH_BENCH_STACK_PAD];
  pad[0] = 0;
  uint32_t r = bench_local(op, variant, params, work, work_len);
  return r + pad[0];
}

__attribute__((noinline)) static uint32_t bench_local(uint32_t op,
                                                      uint32_t variant,
                                                      uint32_t params,
                                                      uint8_t *work,
                                                      size_t work_len) {
#else
uint32_t slh_bench_local(uint32_t op, uint32_t variant, uint32_t params,
                         uint8_t *work, size_t work_len) {
#endif
  if ((op & SLH_SECURE_INSTANCE_MASK) != 0) {
#if SLH_KERNEL_INSTANCES && !defined(SLH_INSTANCE)
    return slh_bench_instance(op, variant, params, work, work_len);
#else
    return 0;  // no such copy here
#endif
  }
  // The kernel's business.
#if SLH_HAVE_STEPS
  bool no_cache = (op & SLH_SECURE_FLAG_NO_CACHE) != 0;
  slh_sign_steps steps = (slh_sign_steps)(((op & SLH_SECURE_FLAG_FORS_ONCE) != 0
                                               ? SLH_STEPS_FORS_ONCE
                                               : 0) |
                                          ((op & SLH_SECURE_FLAG_REDUNDANT) != 0
                                               ? SLH_STEPS_REDUNDANT
                                               : 0));
#endif
  // The top byte: a message variant (PROFILE) or a field (PROFILE_GET).
  const uint32_t arg8 = op >> 24;
  const bool no_cache_flag = (op & SLH_SECURE_FLAG_NO_CACHE) != 0;
  (void)arg8;
  (void)no_cache_flag;
  op &= ~(SLH_SECURE_FLAG_USB_MASKED | SLH_SECURE_FLAG_IN_SECMON |
          SLH_SECURE_FLAG_FORS_ONCE | SLH_SECURE_FLAG_NO_CACHE |
          SLH_SECURE_FLAG_REDUNDANT | 0xFF000000u);
  if (op == SLH_SECURE_OP_MEM_BENCH) {
    return mem_bench(variant, params, work, work_len);
  }
  if (op == SLH_SECURE_OP_TROPIC_PING) {
#if defined(SECMON) && defined(USE_TROPIC)
    if (variant == 0) return 1;
    if (work == NULL || params == 0 || params > 4096 ||
        work_len < 2 * (size_t)params) {
      return 0;
    }
    for (uint32_t i = 0; i < variant; i++) {
      if (!tropic_ping(work, work + params, (uint16_t)params)) return i;
    }
    return variant;
#else
    return 0;
#endif
  }
  const slh_hash_vt *vt = find_vt(variant);
  if (vt == NULL || params >= SLH_SECURE_PARAMS_COUNT ||
      params_list[params] == NULL || (bench_params & (1u << params)) == 0) {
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
           (SLH_HAVE_ROOTS ? SLH_SECURE_FEATURE_ROOTS : 0) |
           (SLH_HAVE_STEPS ? SLH_SECURE_FEATURE_STEPS : 0) |
           (SLH_HW_PROBES ? SLH_SECURE_FEATURE_PROBES : 0);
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
#if SLH_BENCH_VERIFY_ONLY
  // Footprint of a verifier alone (measurements): only verify is
  // reachable, so the linker drops signing, keygen and the hash-level
  // known answers.
  if (op != SLH_SECURE_OP_VERIFY || work == NULL || work_len < need) {
    return 0;
  }
  {
    slh_key vkey;
    key_load(&vkey, work, p->n);
    const uint8_t *vsig = work + 4 * p->n + slh_top_cache_bytes(p);
    return slh_verify(p, vt, vkey.pk_seed, vkey.pk_root, MSG, sizeof(MSG) - 1,
                      vsig, slh_sig_bytes(p));
  }
#endif
  if (op == SLH_SECURE_OP_KAT) {
    for (size_t i = 0; i < slh_bench_variant_count; i++) {
      if (slh_bench_variants[i].vt == vt) {
        return slh_bench_kat(&slh_bench_variants[i]) == SLH_OP_COUNT;
      }
    }
    return 0;
  }
#if SLH_HASH_SHA2_HW && SLH_HW_CTX && SLH_HW_PROBES && !defined(SLH_HW_MOCK)
  if (variant == SLH_SECURE_SHA2_HW_CTX) {
    if (op == SLH_SECURE_OP_HASH_CONTEXT_TEST) {
      return slh_hw_context_test(work, work_len);
    }
    if (op == SLH_SECURE_OP_HASH_LIVENESS_TEST) {
      return slh_hw_liveness_test(work, work_len);
    }
    if (op == SLH_SECURE_OP_HASH_START_BENCH) {
      return slh_hw_start_bench(work, work_len);
    }
  }
#endif
#if defined(SLH_HW_TIM6_PROBE) && SLH_HW_TIM6_PROBE && defined(SECMON) && \
    defined(TREZOR_MODEL_T3W1) && (!defined(SLH_HW_C) || !SLH_HW_C)
  if (op == SLH_SECURE_OP_HASH_PREEMPTION_TEST &&
      variant == SLH_SECURE_SHA2_HW_CTX) {
    return work == NULL || slh_hw_preemption_test(work, work_len);
  }
#endif
  if (work == NULL || work_len < need) {
    return 0;
  }

  const size_t n = p->n;
  uint8_t *cache = work + 4 * n;
  uint8_t *sig = cache + slh_top_cache_bytes(p);
  const size_t sig_len = slh_sig_bytes(p);
  slh_key key;
  uint32_t ok = 0;

  switch (op) {
    case SLH_SECURE_OP_KEYGEN: {
      uint8_t seed[3 * SLH_MAX_N];
      fixed_seed(seed, 3 * n);
      ok = slh_keygen(p, vt, &key, seed, cache);
      memzero(seed, sizeof(seed));
      key_store(work, &key, n);
    } break;

#if SLH_PROFILING && defined(SECMON)
    case SLH_SECURE_OP_PROFILE: {
      uint8_t msg[sizeof(MSG) - 1];
      memcpy(msg, MSG, sizeof(msg));
      msg[0] ^= (uint8_t)arg8;
      key_load(&key, work, n);
      memset(&slh_prof, 0, sizeof(slh_prof));
      prof_start();
      slh_profile_clock = prof_clock;
      ok = slh_sign(p, vt, &key, msg, sizeof(msg), key.pk_seed,
                    no_cache_flag ? NULL : cache, sig) == sig_len;
      slh_profile_clock = NULL;
    } break;

    case SLH_SECURE_OP_PROFILE_GET: {
      uint64_t c = 0;
      if (arg8 == 0)
        c = slh_prof.total;
      else if (arg8 == 1)
        c = slh_prof.msg;
      else if (arg8 == 2)
        c = slh_prof.fts_total;
      else if (arg8 < 10)
        c = slh_prof.ht_total[(arg8 - 3) % SLH_PROF_LAYERS];
      else if (arg8 < 17)
        c = slh_prof.ht_wsign[(arg8 - 10) % SLH_PROF_LAYERS];
      else if (arg8 < 24)
        c = slh_prof.ht_tree[(arg8 - 17) % SLH_PROF_LAYERS];
      return (uint32_t)(c >> 4);
    }
#endif

    case SLH_SECURE_OP_SIGN:
    case SLH_SECURE_OP_SIGN_FULL:
      key_load(&key, work, n);
      ok = slh_sign(p, vt, &key, MSG, sizeof(MSG) - 1, key.pk_seed,
                    op == SLH_SECURE_OP_SIGN ? cache : NULL, sig) == sig_len;
      break;

#if SLH_HAVE_ROOTS && SLH_HAVE_VERIFY
    case SLH_SECURE_OP_SIGN_CHECKED: {
      const slh_hash_vt *reference = find_vt(SLH_SECURE_SHA2_OPT);
      if (params != SLH_SECURE_128S || reference == NULL ||
          (variant != SLH_SECURE_SHA2_HW_SEED_REPLAY_236C &&
           variant != SLH_SECURE_SHA2_HW_CTX &&
           variant != SLH_SECURE_SHA2_HW_CTX_EXACT)) {
        break;
      }
      if (sig_len > CHECKED_SIG_BYTES) break;
      key_load(&key, work, n);
      ok = slh_sign_checked(p, vt, reference, SLH_SIGN_ROOTS, &key, MSG,
                            sizeof(MSG) - 1, key.pk_seed, NULL, NULL,
                            g_checked_sig) == sig_len &&
           slh_verify(p, reference, key.pk_seed, key.pk_root, MSG,
                      sizeof(MSG) - 1, g_checked_sig, sig_len);
      // Released only now, checked.
      if (ok) memcpy(sig, g_checked_sig, sig_len);
      memzero(g_checked_sig, CHECKED_SIG_BYTES);
    } break;
#endif

#if SLH_HAVE_VERIFY
    case SLH_SECURE_OP_VERIFY:
      key_load(&key, work, n);
      ok = slh_verify(p, vt, key.pk_seed, key.pk_root, MSG, sizeof(MSG) - 1,
                      sig, sig_len);
      break;
#endif

    case SLH_SECURE_OP_CHECK: {
      const known_answer *ka = &known_answers[variant_family[variant]][params];
      uint8_t digest[32];
      sha256_Raw(sig, sig_len, digest);
      ok = memcmp(work + 3 * n, ka->pk_root, n) == 0 &&
           memcmp(digest, ka->sig_sha256, sizeof(digest)) == 0;
    } break;

#if SLH_HAVE_STEPS
    case SLH_SECURE_OP_SIGN_BEGIN: {
      key_load(&key, work, n);
      slh_sign_abort(&g_steps);
      g_steps_id = 0;
      uint8_t *out = sig;
#if SLH_HAVE_REDUNDANT
      if (steps & SLH_STEPS_REDUNDANT) {
        if (sig_len > CHECKED_SIG_BYTES) break;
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
      uint8_t seed[3 * SLH_MAX_N];
      fixed_seed(seed, 3 * n);
      slh_keygen_abort(&g_keygen);
      g_keygen_id = 0;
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
        key_store(work, &key, n);
        ok = 1;
      } else {
        slh_keygen_abort(&g_keygen);
      }
      g_keygen_id = 0;
      break;

    case SLH_SECURE_OP_SIGN_STEP:
      if (g_steps_id == (variant << 8 | params) + 1) {
        if (!g_steps.redundant) {
          g_steps.sig = sig;  // the caller's buffer, as given now
        }
        int r = slh_sign_step(&g_steps);
        if (r < 0) {
          g_steps_id = 0;
        } else {
          ok = g_steps.done;
        }
      }
      break;

    case SLH_SECURE_OP_SIGN_FINISH:
      if (g_steps_id == (variant << 8 | params) + 1) {
        bool redundant = g_steps.redundant;
        ok = slh_sign_finish(&g_steps) == sig_len;
#if SLH_HAVE_REDUNDANT
        // Released only now, checked.
        if (redundant && ok) memcpy(sig, g_checked_sig, sig_len);
        if (redundant) memzero(g_checked_sig, CHECKED_SIG_BYTES);
#endif
        (void)redundant;
      } else {
        slh_sign_abort(&g_steps);
#if SLH_HAVE_REDUNDANT
        memzero(g_checked_sig, CHECKED_SIG_BYTES);
#endif
      }
      g_steps_id = 0;
      break;

#endif  // SLH_HAVE_STEPS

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
