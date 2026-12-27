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

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include <sec/slh_config.h>  // the sets this world builds (SLH_HAVE_128F)
#include <sec/slh_hash.h>    // and the backends (SLH_HASH_BLAKE2S)

// SLH_RUST_SHAKE=1 (SLH_DEFINES_SECURE, with the Rust signer): FIPS 205
// SLH-DSA-SHAKE-128s on the Rust signer too, the variant rust-shake (xtask
// builds its SHAKE256 backend: sec's slh_rust_shake). Off by default.
#ifndef SLH_RUST_SHAKE
#define SLH_RUST_SHAKE 0
#endif

// SLH-DSA benchmark operations, run by the signer: secmon on models with
// one, the coreapp on the others, the emulator process. Benchmark builds
// only (USE_SLH_BENCH).
//
// The caller lends a work buffer that holds the key, the top-tree cache
// and the last signature, so the secure side keeps no state between calls
// beyond a stepped session. The key comes from a fixed seed: it is a test
// key, not a secret.
//
// All backends of one hash family compute the same FIPS 205 function, so
// they produce the same key and signature; SLH_SECURE_OP_CHECK compares
// them with known answers.

typedef enum {
  SLH_SECURE_OP_WORK_BYTES = 0,  // work buffer size; 0: unavailable here
  SLH_SECURE_OP_KAT = 1,         // hash-level known answers (F .. WOTS leaf)
  SLH_SECURE_OP_KEYGEN = 2,      // key from the fixed seed, cache filled
  SLH_SECURE_OP_SIGN = 3,        // sign the fixed message, top tree cached
  SLH_SECURE_OP_SIGN_FULL = 4,   // the same, every tree rebuilt
  SLH_SECURE_OP_VERIFY = 5,      // verify the signature in the buffer
  SLH_SECURE_OP_CHECK = 6,       // key and signature against known answers
  SLH_SECURE_OP_WHERE = 7,       // where it runs: SLH_SECURE_IN_*; 0: nowhere
  SLH_SECURE_OP_OFFICIAL = 8,    // official vectors: NIST ACVP, SHRINCS BIP
  // Signing in steps (slh_sign_begin ..), the fixed message with the top
  // tree cached, the signature into the work buffer: BEGIN returns the
  // total progress in hash units, STEP the units done (the total after the
  // last step), FINISH 1 for a complete signature; 0 on failure. The
  // session stays in this world's RAM between the calls.
  SLH_SECURE_OP_SIGN_BEGIN = 12,
  SLH_SECURE_OP_SIGN_STEP = 13,
  SLH_SECURE_OP_SIGN_FINISH = 14,
  // Key generation in steps (slh_keygen_begin ..), the fixed seed, the
  // cache and key into the work buffer as SLH_SECURE_OP_KEYGEN: BEGIN
  // returns the total, STEP the units done, FINISH 1 with the key stored.
  SLH_SECURE_OP_KEYGEN_BEGIN = 17,
  SLH_SECURE_OP_KEYGEN_STEP = 18,
  SLH_SECURE_OP_KEYGEN_FINISH = 19,
  // What this world is built with: SLH_SECURE_FEATURE_*.
  SLH_SECURE_OP_FEATURES = 20,
  // The Rust variants: why the last operation failed (slh_rust.h); 0 none.
  SLH_SECURE_OP_LAST_ERROR = 21,
  // The Rust HASH backend's counters (SLH_RUST_HW_STATS=1), counter i in
  // bits 24..31 (0xff resets; slh_rust.h); 0 without them.
  SLH_SECURE_OP_RUST_STATS = 22,
} slh_secure_op;

typedef enum {
  SLH_SECURE_IN_KERNEL = 1,
  SLH_SECURE_IN_SECMON = 2,
  SLH_SECURE_IN_EMULATOR = 3,
  SLH_SECURE_IN_APP = 4,  // the coreapp of a model without secmon
} slh_secure_where;

// Flag ORed into SLH_SECURE_OP_SIGN or SLH_SECURE_OP_SIGN_FULL: the
// kernel masks the USB interrupt in the NVIC for the whole call (the link
// stays up and the host is NAKed), to measure what USB interrupts cost a
// signature. Ignored by slh_secure_bench() itself and on the emulator.
#define SLH_SECURE_FLAG_USB_MASKED 0x100u

// Flag ORed into SLH_SECURE_OP_SIGN_BEGIN: all of FORS in the first step
// (SLH_STEPS_FORS_ONCE) instead of a step per tree.
#define SLH_SECURE_FLAG_FORS_ONCE 0x200u

// Flag ORed into SLH_SECURE_OP_SIGN_BEGIN: no top tree cache, every tree
// rebuilt (as SLH_SECURE_OP_SIGN_FULL).
#define SLH_SECURE_FLAG_NO_CACHE 0x800u

// Flag ORed into SLH_SECURE_OP_SIGN_BEGIN: SLH_STEPS_REDUNDANT, the
// signature checked as SLH_REDUNDANT_PER_STEP builds it.
#define SLH_SECURE_FLAG_REDUNDANT 0x10000u

// SLH_SECURE_OP_FEATURES bits.
#define SLH_SECURE_FEATURE_VERIFY 0x1u
#define SLH_SECURE_FEATURE_REDUNDANT 0x2u  // the redundant computation
#define SLH_SECURE_FEATURE_STEPS 0x8u      // always
#define SLH_SECURE_FEATURE_PER_STEP 0x20u  // SLH_REDUNDANT_PER_STEP

typedef enum {
  SLH_SECURE_SHA2 = 0,            // FIPS 205 SHA-2, trezor-crypto
  SLH_SECURE_SHA2_OPT = 1,        // the same with the chain/leaf slots
  SLH_SECURE_SHAKE = 2,           // FIPS 205 SHAKE, trezor-crypto
  SLH_SECURE_SHA2_HW_RESEED = 3,  // HASH peripheral, seed block
  SLH_SECURE_BLAKE2 = 4,          // BLAKE2s / BLAKE2b (Bonsai), trezor-crypto
  SLH_SECURE_SHA2_SMALL = 5,  // FIPS 205 SHA-2 on trezor-crypto's compression
  SLH_SECURE_KECCAK = 6,      // Keccak-256 over ADRS (leanSPHINCS-128)
  SLH_SECURE_KECCAK_C = 7,    // Keccak-256 over ADRSc (leanSPHINCS-160)
  // The Rust signer (rust/trezor-slh, SLH_RUST builds): SHA-2 (sha2-opt
  // or sha2-small as the build), BLAKE2 (Bonsai), Keccak-256 over ADRSc
  // (leanSPHINCS-160), the HASH peripheral (sha2-hw-reseed), Keccak-256 over
  // ADRS (leanSPHINCS-128); each where the build has it.
  SLH_SECURE_RUST_SHA2 = 8,
  SLH_SECURE_RUST_BLAKE2 = 9,
  SLH_SECURE_RUST_KECCAK_C = 10,
  SLH_SECURE_RUST_SHA2_HW = 11,
  SLH_SECURE_RUST_KECCAK = 12,
  // The Rust signer on FIPS 205 SHAKE256 (an id of its own: SLH_RUST_SHAKE
  // builds).
  SLH_SECURE_RUST_SHAKE = 13,
#if SLH_HASH_BLAKE2S
  // Starknet L1's BLAKE2s instantiation (SLH_HASH_BLAKE2S): SLH-BLAKE2s-128s
  // and, in a signer with that set, SLH-BLAKE2s-128f. The C signer; the
  // Rust signer.
  SLH_SECURE_BLAKE2S = 14,
  SLH_SECURE_RUST_BLAKE2S = 15,
#endif
#if SLH_KECCAK_RUNTIME
  // Benchmark builds that compare the Keccak-f[1600] implementations
  // (SLH_KECCAK_RUNTIME=1): keccak, keccak-c, rust-keccak and rust-keccak-c
  // on each, FIRST + 4 * i + those four, i: trezor-crypto (-tc),
  // mldsa-native (-mldsa), XKCP (-xkcp), hardware-wallet-benchmark (-eth).
  // Each where the build has the implementation (and, for the Rust signer,
  // where it runs on the image's permutation).
  SLH_SECURE_KECCAK_IMPL_FIRST = 16,
  SLH_SECURE_KECCAK_IMPL_LAST = 31,
#endif
  SLH_SECURE_VARIANT_COUNT,
} slh_secure_variant;

// FIPS 205 SLH-DSA-128s, the SHRINCS fallback, Bonsai (ZIP 274, on BLAKE2)
// and leanSPHINCS-128 and leanSPHINCS-160 (on Keccak-256); FIPS 205
// SLH-DSA-128f (id 5) in a signer built with it (SLH_HAVE_128F: the other
// worlds pass the id on).
typedef enum {
  SLH_SECURE_128S = 0,            // SLH-DSA-*-128s
  SLH_SECURE_SHRINCS = 1,         // SHRINCS stateless fallback
  SLH_SECURE_BONSAI = 2,          // Bonsai regular (pruned) key, n = 20
  SLH_SECURE_LEANSPHINCS128 = 3,  // leanSPHINCS-128 as EIP-8504 specifies it
  SLH_SECURE_LEANSPHINCS160 =
      4,  // leanSPHINCS-160 as EIP-8141 pins it, standard
#if SLH_HAVE_128F
  SLH_SECURE_128F = 5,  // SLH-DSA-*-128f
#endif
#if SLH_HAVE_SHA2HW_SETS
  // The trees of Bonsai and of leanSPHINCS-160 (EIP-8141) on SHA-256
  // (benchmark builds; the SHA-2 backends only).
  SLH_SECURE_BONSAI_SHA2HW = 6,
  SLH_SECURE_LEANSPHINCS160_SHA2HW = 7,
#endif
  SLH_SECURE_PARAMS_COUNT,
} slh_secure_params;

// For SLH_SECURE_OP_WORK_BYTES, the work buffer the other operations need
// for this variant and parameter set, or 0 if the variant is not built
// here; for SLH_SECURE_OP_WHERE, the world that runs them. Otherwise 1 on
// success and 0 on failure: unknown or unavailable ids, a short buffer, a
// signature that does not verify, a known answer that differs.
//
// The coreapp's entry: a syscall the kernel hands to secmon or runs itself
// (USE_SLH_KERNEL_SIGNER), or the signer itself where the coreapp runs it.
uint32_t slh_secure_bench(uint32_t op, uint32_t variant, uint32_t params,
                          uint8_t *work, size_t work_len);

// Whether an operation is running in this world: secmon refuses every other
// secure call meanwhile (a non-secure interrupt calling in would otherwise
// reach the HASH engine or the signer's state mid-signature).
bool slh_bench_active(void);

// Ends any stepped session, C or Rust, and wipes what it kept (SK.seed, R,
// the signature so far). The storage's lock and wipe, suspend and the idle
// timeout (SLH_IDLE_MS) call it. While an operation runs (an interrupt into
// it) it ends them as that operation leaves and returns false.
bool slh_sessions_end(void);

// The signer of this world (bench/slh_secure_bench.c).
uint32_t slh_bench_local(uint32_t op, uint32_t variant, uint32_t params,
                         uint8_t *work, size_t work_len);

// Kernel of a secmon model: the signer in secmon (an smcall).
uint32_t slh_bench_secmon(uint32_t op, uint32_t variant, uint32_t params,
                          uint8_t *work, size_t work_len);
