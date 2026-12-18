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

// SLH-DSA benchmark operations, run where the HASH peripheral is
// reachable: secmon on T3W1, the kernel on the other STM32U5 models, the
// emulator process. Benchmark builds only (USE_SLH_BENCH).
//
// The caller lends a work buffer that holds the key, the top-tree cache
// and the last signature, so the secure side keeps no state between calls
// and needs no RAM of its own beyond the signer's stack. The key comes
// from a fixed seed: it is a test key, not a secret.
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
  SLH_SECURE_OP_HASH_CONTEXT_TEST = 9,  // hardware-only context checks
  SLH_SECURE_OP_SIGN_CHECKED = 10,      // software root cross-check and verify
  SLH_SECURE_OP_HASH_PREEMPTION_TEST = 11,  // controlled timer preemption
  // Signing in steps (slh_sign_begin ..), the fixed message with the top
  // tree cached, the signature into the work buffer: BEGIN returns the
  // total progress in hash units, STEP the units done (the total after the
  // last step), FINISH 1 for a complete signature; 0 on failure. The
  // session stays in this world's RAM between the calls.
  SLH_SECURE_OP_SIGN_BEGIN = 12,
  SLH_SECURE_OP_SIGN_STEP = 13,
  SLH_SECURE_OP_SIGN_FINISH = 14,
  SLH_SECURE_OP_HASH_LIVENESS_TEST = 15,  // context registers a restore writes
  SLH_SECURE_OP_HASH_START_BENCH = 16,    // cycles of the HASH digests
  // Key generation in steps (slh_keygen_begin ..), the fixed seed, the
  // cache and key into the work buffer as SLH_SECURE_OP_KEYGEN: BEGIN
  // returns the total, STEP the units done, FINISH 1 with the key stored.
  SLH_SECURE_OP_KEYGEN_BEGIN = 17,
  SLH_SECURE_OP_KEYGEN_STEP = 18,
  SLH_SECURE_OP_KEYGEN_FINISH = 19,
  // What this world (or kernel copy) is built with: SLH_SECURE_FEATURE_*.
  SLH_SECURE_OP_FEATURES = 20,
  // Bus cost of the Tropic chip (secmon only): `variant` L3 Pings of
  // `params` bytes (1..4096), the message and its echo in the work buffer.
  // Returns the pings done; with variant 0, 1 if this world has the chip.
  SLH_SECURE_OP_TROPIC_PING = 21,
  // Cycle profile of one signature (secmon, SLH_PROFILING): PROFILE signs
  // a message varied by the op's top byte (top tree cached unless
  // SLH_SECURE_FLAG_NO_CACHE), PROFILE_GET returns field (top byte) of it
  // in 16-cycle units: 0 total, 1 digest with R grinding, 2 few-time
  // signature, 3 + j layer j whole, 10 + j its WOTS signature (with WOTS+C
  // grinding), 17 + j its tree.
  SLH_SECURE_OP_PROFILE = 22,
  SLH_SECURE_OP_PROFILE_GET = 23,
  // Memory speed in secmon (experiments): `variant` is the test
  // (SLH_MEM_*), `params` the memory (SLH_MEM_AT_*); returns a checksum,
  // the caller times the call. SLH_MEM_ADDR returns the work buffer's
  // address.
  SLH_SECURE_OP_MEM_BENCH = 24,
} slh_secure_op;

enum {
  SLH_MEM_ALU = 0,      // registers only
  SLH_MEM_READ = 1,     // 32-bit reads over 2 KB
  SLH_MEM_RMW = 2,      // read-modify-write over 2 KB (writable memory only)
  SLH_MEM_SHA256 = 3,   // SHA-256 compressions, state on this world's stack
  SLH_MEM_ADDR = 9,     // the work buffer's address
  SLH_MEM_PROBE = 255,  // 1: this world has the op
};
enum {
  SLH_MEM_AT_STACK = 0,  // secmon's stack (SRAM2)
  SLH_MEM_AT_WORK = 1,   // the caller's work buffer
};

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

// Flag ORed into any operation: run it in secmon even if the kernel has
// the variant too, to time the same code from both worlds' RAM. Ignored
// where there is one world.
#define SLH_SECURE_FLAG_IN_SECMON 0x400u

// Flag ORed into SLH_SECURE_OP_SIGN_BEGIN: all of FORS in the first step
// (SLH_STEPS_FORS_ONCE) instead of a step per tree.
#define SLH_SECURE_FLAG_FORS_ONCE 0x200u

// Flag ORed into SLH_SECURE_OP_SIGN_BEGIN: no top tree cache, every tree
// rebuilt (as SLH_SECURE_OP_SIGN_FULL).
#define SLH_SECURE_FLAG_NO_CACHE 0x800u

// Flag ORed into SLH_SECURE_OP_SIGN_BEGIN: SLH_STEPS_REDUNDANT, the
// signature twice and verified.
#define SLH_SECURE_FLAG_REDUNDANT 0x10000u

// SLH_SECURE_OP_FEATURES bits.
#define SLH_SECURE_FEATURE_VERIFY 0x1u
#define SLH_SECURE_FEATURE_REDUNDANT 0x2u  // the redundant computation
#define SLH_SECURE_FEATURE_ROOTS 0x4u      // SLH_SIGN_ROOTS, the sub cache
#define SLH_SECURE_FEATURE_STEPS 0x8u
#define SLH_SECURE_FEATURE_PROBES 0x10u

// Bits ORed into any operation: the kernel's narrowly parametrized copy of
// the signer to run it (1 .. 15, SLH_KERNEL_INSTANCES at build time; 0:
// the generic signer). A build without such copies reports them absent.
#define SLH_SECURE_INSTANCE_SHIFT 12
#define SLH_SECURE_INSTANCE_MASK 0xF000u

#if SLH_KERNEL_INSTANCES && !defined(SLH_INSTANCE)
uint32_t slh_bench_instance(uint32_t op, uint32_t variant, uint32_t params,
                            uint8_t *work, size_t work_len);
#endif

typedef enum {
  SLH_SECURE_SHA2 = 0,      // FIPS 205 SHA-2, trezor-crypto
  SLH_SECURE_SHA2_OPT = 1,  // the same with the chain/leaf slots
  SLH_SECURE_SHAKE = 2,     // FIPS 205 SHAKE, trezor-crypto
  SLH_SECURE_SHA2_HW_SEED_REPLAY_236C =
      3,                       // HASH peripheral, seed block re-sent
  SLH_SECURE_SHA2_HW_CTX = 4,  // HASH peripheral, saved context
  SLH_SECURE_BLAKE2 = 5,       // BLAKE2s / BLAKE2b (Bonsai), trezor-crypto
  SLH_SECURE_SHA2_HW_CTX_EXACT = 6,  // HASH peripheral, a saved context per
                                     // first ADRS word
  SLH_SECURE_VARIANT_COUNT,
} slh_secure_variant;

// FIPS 205 parameter sets, then cost models of the SPHINCS-family drafts
// on the same signer (same trees, one-time and few-time signatures and
// signature size; not their message framing or key derivation).
typedef enum {
  SLH_SECURE_128S = 0,     // SLH-DSA-*-128s
  SLH_SECURE_128F = 1,     // SLH-DSA-*-128f
  SLH_SECURE_SHRINCS = 2,  // SHRINCS stateless fallback
  SLH_SECURE_BONSAI = 3,   // Bonsai regular (pruned) key, n = 20
  SLH_SECURE_LEAN = 4,     // leanSPHINCS standard profile, n = 18
  SLH_SECURE_SHRIMPS = 5,  // SHRIMPS compact instance (64 KB top cache)
  SLH_SECURE_PARAMS_COUNT,
} slh_secure_params;

// For SLH_SECURE_OP_WORK_BYTES, the work buffer the other operations need
// for this variant and parameter set, or 0 if the variant is not built
// here; for SLH_SECURE_OP_WHERE, the world that runs them. Otherwise 1 on
// success and 0 on failure: unknown or unavailable ids, a short buffer, a
// signature that does not verify, a known answer that differs.
//
// The coreapp's entry (a syscall). The kernel runs the operation with its
// own signer when that has the variant and parameter set (each world
// builds its own profile, slh_config.h), else hands it to secmon.
uint32_t slh_secure_bench(uint32_t op, uint32_t variant, uint32_t params,
                          uint8_t *work, size_t work_len);

// The signer of this world (bench/slh_secure_bench.c).
uint32_t slh_bench_local(uint32_t op, uint32_t variant, uint32_t params,
                         uint8_t *work, size_t work_len);

// Kernel of a secmon model: the signer in secmon (an smcall).
uint32_t slh_bench_secmon(uint32_t op, uint32_t variant, uint32_t params,
                          uint8_t *work, size_t work_len);
