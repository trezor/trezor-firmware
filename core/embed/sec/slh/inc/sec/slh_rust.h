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

#pragma once

// The Rust SLH signer (rust/trezor-slh) in this world, behind the benchmark
// dispatcher (sec/src/slh_rust.rs). Its caller is trusted: a pointer is
// valid for its length and not NULL, but where noted (a cache: none;
// opt_rand: deterministic). Variants
// and sets are the slh_secure_variant and slh_secure_params ids. A key is
// the signer's own (trezor_slh::Key) in SLH_RUST_KEY_MAX bytes of the
// caller's: SK.seed and SK.prf in key_sk bytes each, then PK.seed and
// PK.root in key_n bytes each (slh_rust_info), the rest of each zero, then
// its record of the set, the hash family it signs with and SK.prf
// (key_bind writes it). pk is PK.seed || PK.root.
//
// An int32_t result is above 0 when done (1, a length or a progress), else
// the refusal: minus its reason (1..10, trezor_slh::Error in order:
// InvalidParams, BackendMismatch, Unsupported, BadLength, BufferTooSmall,
// Grinding, RootMismatch, Fault, NotRedundant, Inactive), or 0 with none to
// give. Other results are 0 on failure.

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

// SLH_RUST_GLUE=min in the defines: the production-shaped glue (keygen,
// signing in steps, verify; SLH_RUST_MIN marks their entry points below),
// to measure the signer alone. The dispatcher refuses the rest.
#define SLH_RUST_GLUE_min 1
#define SLH_RUST_GLUE_IS_(x) SLH_RUST_GLUE_##x
#define SLH_RUST_GLUE_IS(x) SLH_RUST_GLUE_IS_(x)
#if defined(SLH_RUST_GLUE) && SLH_RUST_GLUE_IS(SLH_RUST_GLUE)
#define SLH_RUST_MIN 1
#else
#define SLH_RUST_MIN 0
#endif

// A parameter set on its hash backend as the signer computes it
// (slh_rust.rs, Set): from set_of() (NULL: none), for the calls that take
// it.
typedef struct slh_rust_set slh_rust_set;

// What the signer is built with: SLH_SECURE_FEATURE_* bits, and its key's
// layout.
typedef struct {
  uint32_t features;
  uint8_t key_sk;
  uint8_t key_n;
} slh_rust_info;

// A set's sizes in bytes: n, SK.seed and SK.prf, the top cache, the
// signature.
typedef struct {
  uint16_t n;
  uint16_t sk;
  uint32_t cache;
  uint32_t sig;
} slh_rust_sizes;

#define SLH_RUST_KEY_MAX 160

// The entry points, F(result, name, parameters); in SLH_RUST_MIN builds
// only those of SLH_RUST_ENTRIES_MIN exist.
//
// set_sizes: the set's sizes; 1.
// key_bind: binds a key put together from its parts to the set, and to
// SK.prf as sk_prf holds it (the bytes the key's SK.prf was copied from, so
// that a copy that went wrong is refused at signing) (the record after
// PK.root); 1.
// stat, stat_add: the HASH backend's counters with SLH_RUST_HW_STATS=1
// (slh_rust.rs, stats): 0 operation cycles, 1 digests, 2/3 thash
// cycles/calls, 4/5 T stream, 6/7 chain slot, 8/9 WOTS leaf, 10/11 FORS
// leaf, 12/13 FORS tree, 14 SR polls; stat(0xff) resets.
// kat: F, H, PRF, T35, chain and WOTS leaf of fixed inputs into out[op]; n.
// keygen: the key of seed, the top cache filled (cache NULL: none); 1.
// sign: mode 0 fast (one pass), 1 redundant; the signature's length.
// sign_begin, _step, _finish, _abort: signing in steps (steps: 1 all of
// FORS in the first step, 2 redundant): the total progress, the progress
// done after a step, the signature's length at the end (0: unfinished, the
// signature's buffer zeroed).
// keygen_begin, _step, _finish, _abort: keygen in steps alike; its step and
// finish give 0 with no session.
// shrincs_*, bonsai_*, leansphincs160_keygen: the schemes, for their
// official vectors.
#define SLH_RUST_ENTRIES_MIN(F)                                            \
  F(const slh_rust_set *, set_of, (uint32_t variant, uint32_t params))     \
  F(uint32_t, set_sizes, (const slh_rust_set *set, slh_rust_sizes *out))   \
  F(uint32_t, key_bind,                                                    \
    (const slh_rust_set *set, uint8_t *key, const uint8_t *sk_prf))        \
  F(int32_t, keygen,                                                       \
    (const slh_rust_set *set, const uint8_t *seed, size_t seed_len,        \
     uint8_t *key, uint8_t *cache, size_t cache_len))                      \
  F(uint32_t, verify,                                                      \
    (const slh_rust_set *set, const uint8_t *pk, const uint8_t *msg,       \
     size_t msg_len, const uint8_t *sig, size_t sig_len))                  \
  F(int32_t, sign_begin,                                                   \
    (const slh_rust_set *set, const uint8_t *key, const uint8_t *msg,      \
     size_t msg_len, const uint8_t *cache, size_t cache_len, uint8_t *sig, \
     size_t sig_len, uint32_t steps))                                      \
  F(int32_t, sign_step,                                                    \
    (const uint8_t *msg, size_t msg_len, const uint8_t *cache,             \
     size_t cache_len, uint8_t *sig, size_t sig_len))                      \
  F(int32_t, sign_finish, (uint8_t *sig, size_t sig_len))                  \
  F(void, sign_abort, (void))

#define SLH_RUST_ENTRIES_FULL(F)                                              \
  F(uint32_t, stat, (uint32_t i))                                             \
  F(void, stat_add, (uint32_t i, uint32_t v))                                 \
  F(uint32_t, kat, (const slh_rust_set *set, uint8_t (*out)[20]))             \
  F(int32_t, sign,                                                            \
    (const slh_rust_set *set, const uint8_t *key, const uint8_t *msg,         \
     size_t msg_len, const uint8_t *opt_rand, const uint8_t *cache,           \
     size_t cache_len, uint32_t mode, uint8_t *sig, size_t sig_len))          \
  F(int32_t, keygen_begin,                                                    \
    (const slh_rust_set *set, const uint8_t *seed, size_t seed_len))          \
  F(int32_t, keygen_step, (uint8_t *cache, size_t cache_len))                 \
  F(int32_t, keygen_finish, (uint8_t *key))                                   \
  F(void, keygen_abort, (void))                                               \
  F(uint32_t, shrincs_keygen,                                                 \
    (const uint8_t *seed, uint8_t shape, uint8_t depth, uint8_t *sk))         \
  F(size_t, shrincs_sign,                                                     \
    (const uint8_t *sk, const uint8_t *msg, size_t msg_len, uint8_t *sig,     \
     size_t sig_len))                                                         \
  F(uint32_t, shrincs_verify,                                                 \
    (const uint8_t *pk, const uint8_t *msg, size_t msg_len,                   \
     const uint8_t *sig, size_t sig_len))                                     \
  F(uint32_t, bonsai_keygen,                                                  \
    (const uint8_t *secret, const uint8_t *s, uint8_t *key))                  \
  F(size_t, bonsai_sign,                                                      \
    (const uint8_t *key, const uint8_t *msg, size_t msg_len,                  \
     const uint8_t *ctx, size_t ctx_len, uint8_t *sig, size_t sig_len))       \
  F(uint32_t, bonsai_verify,                                                  \
    (const uint8_t *pk, const uint8_t *msg, size_t msg_len,                   \
     const uint8_t *ctx, size_t ctx_len, const uint8_t *sig, size_t sig_len)) \
  F(uint32_t, leansphincs160_keygen,                                          \
    (const uint8_t *seed, uint8_t *key, uint8_t *cache, size_t cache_len))

// Why the last operation failed (SLH_SECURE_OP_LAST_ERROR; the dispatcher
// makes it of the results): bits 28..31 the operation (1 keygen, 2 sign,
// 3 verify, 4..6 sign begin, step, finish, 7..9 keygen begin, step, finish,
// 10 check, 11 hash-level known answers, 12 official vectors), 24..27 the
// reason (1..10 as above; 0 refused before signing, 11 unfinished, 12
// signature differs, 13 PK.root differs, 14 rejected / differs), 12..23 the
// step (stepped: steps run; known answers: the operation), 0..11 the
// progress then, per mille. 0: none.

extern const slh_rust_info SLH_RUST_INFO;
#define SLH_RUST_F(result, name, parameters) result slh_rust_##name parameters;
SLH_RUST_ENTRIES_MIN(SLH_RUST_F)
#if !SLH_RUST_MIN
SLH_RUST_ENTRIES_FULL(SLH_RUST_F)
#endif
#undef SLH_RUST_F

// The HASH peripheral's clock (slh_secure_bench.c), for the HASH backend.
void slh_rust_hash_clock_enable(void);
