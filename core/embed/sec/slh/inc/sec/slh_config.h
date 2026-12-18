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

// Compile-time limits of the signer and the parameter sets built, by
// profile (sec/slh/build.rs sets it per project). Stack frames and the
// per-key state are sized by these limits, so a smaller profile needs
// less RAM:
//
//   (default)                 every parameter set: n <= 32, d <= 22,
//                             k <= 33, tree heights <= 24, WOTS chains <= 53
//   SLH_PROFILE_ALL_BUT_128F  every set but SLH-DSA-128f (and EIP-8504):
//                             n <= 20, d <= 7, k <= 18, heights <= 18,
//                             chains <= 53 (the kernel)
//   SLH_PROFILE_128S_SHRINCS  SLH-DSA-128s and the SHRINCS fallback only:
//                             n = 16, d <= 7, k <= 14, heights <= 13,
//                             chains <= 35 (secmon)

#if defined(SLH_PROFILE_128S_SHRINCS)
#define SLH_PROF_N 16
#define SLH_PROF_D 7
#define SLH_PROF_K 14
#define SLH_PROF_TREE_H 13
#define SLH_PROF_WOTS_LEN 35
#define SLH_PROF_128F 0
#define SLH_PROF_DRAFTS 0  // Bonsai, leanSPHINCS, SHRIMPS
#define SLH_PROF_EIP8504 0
// With the HASH peripheral, no SHAKE: the kernel's profile has it. The
// software SHA-2 backends stay, so the same code can be timed in both
// worlds (secmon's stack in SRAM2, the kernel's in SRAM5 on T3W1).
#if SLH_HASH_SHA2_HW && !defined(SLH_HASH_KECCAK)
#define SLH_HASH_KECCAK 0
#endif
#ifndef SLH_HASH_BLAKE2
#define SLH_HASH_BLAKE2 0  // Bonsai's hash; no Bonsai here
#endif
#elif defined(SLH_PROFILE_ALL_BUT_128F)
#define SLH_PROF_N 20
#define SLH_PROF_D 7
#define SLH_PROF_K 18
#define SLH_PROF_TREE_H 18
#define SLH_PROF_WOTS_LEN 53
#define SLH_PROF_128F 0
#define SLH_PROF_DRAFTS 1
#define SLH_PROF_EIP8504 0
#else
#define SLH_PROF_N 32
#define SLH_PROF_D 22
#define SLH_PROF_K 33
#define SLH_PROF_TREE_H 24
#define SLH_PROF_WOTS_LEN 53
#define SLH_PROF_128F 1
#define SLH_PROF_DRAFTS 1
#define SLH_PROF_EIP8504 1
#endif

// Each limit can be set from the build instead (sec/slh/build.rs:
// SLH_DEFINES, SLH_DEFINES_SECURE, SLH_DEFINES_NONSECURE), to measure what
// a larger profile costs; core/tools/slh_experiments.py does.
#ifndef SLH_MAX_N
#define SLH_MAX_N SLH_PROF_N
#endif
#ifndef SLH_MAX_D
#define SLH_MAX_D SLH_PROF_D
#endif
#ifndef SLH_MAX_K
#define SLH_MAX_K SLH_PROF_K
#endif
#ifndef SLH_MAX_TREE_H
#define SLH_MAX_TREE_H SLH_PROF_TREE_H
#endif
#ifndef SLH_MAX_WOTS_LEN
#define SLH_MAX_WOTS_LEN SLH_PROF_WOTS_LEN
#endif
#ifndef SLH_HAVE_128F
#define SLH_HAVE_128F SLH_PROF_128F
#endif
// SLH-DSA-128s is in every profile; 0 leaves it out, for a build sized to
// another set alone (the SHRINCS fallback: d <= 5, k <= 10).
#ifndef SLH_HAVE_128S
#define SLH_HAVE_128S 1
#endif
#ifndef SLH_HAVE_DRAFTS
#define SLH_HAVE_DRAFTS SLH_PROF_DRAFTS
#endif
// The SHRINCS fallback and each draft can be left out on its own, for a
// build sized to a few sets: every set built must fit the limits (its
// layer table has SLH_MAX_D entries: Bonsai and leanSPHINCS have 3, the
// fallback 5, 128s 7).
#ifndef SLH_HAVE_SHRINCS
#define SLH_HAVE_SHRINCS 1
#endif
#ifndef SLH_HAVE_BONSAI
#define SLH_HAVE_BONSAI SLH_HAVE_DRAFTS
#endif
#ifndef SLH_HAVE_LEAN
#define SLH_HAVE_LEAN SLH_HAVE_DRAFTS
#endif
#ifndef SLH_HAVE_SHRIMPS
#define SLH_HAVE_SHRIMPS SLH_HAVE_DRAFTS
#endif
#ifndef SLH_HAVE_EIP8504
#define SLH_HAVE_EIP8504 SLH_PROF_EIP8504
#endif

// Code only some sets need, compiled when one of them is built (or set
// to 0 to leave it out; a set that needs it is then refused).
#ifndef SLH_HAVE_PORS  // PORS+FP few-time signatures: SHRIMPS
#define SLH_HAVE_PORS SLH_HAVE_SHRIMPS
#endif
#ifndef SLH_HAVE_WOTSC  // WOTS+C: the drafts and EIP-8504
#define SLH_HAVE_WOTSC \
  (SLH_HAVE_BONSAI || SLH_HAVE_LEAN || SLH_HAVE_SHRIMPS || SLH_HAVE_EIP8504)
#endif
#ifndef SLH_HAVE_PRUNING  // trees with fewer kept leaves: Bonsai, leanSPHINCS
#define SLH_HAVE_PRUNING (SLH_HAVE_BONSAI || SLH_HAVE_LEAN)
#endif
#ifndef SLH_HAVE_BULK  // secrets from one stream per tree: leanSPHINCS
#define SLH_HAVE_BULK SLH_HAVE_LEAN
#endif

// Parts of the signer a build can leave out (each 1 by default):
// SLH_HAVE_VERIFY slh_verify, and verification before release in
// slh_sign_checked (SLH_SIGN_VERIFIED; the last check of the redundant
// modes); SLH_HAVE_REDUNDANT the redundant computation (SLH_SIGN_REDUNDANT,
// SLH_STEPS_REDUNDANT: the signature twice, the passes compared, then
// verified when SLH_HAVE_VERIFY), SLH_HAVE_ROOTS of it SLH_SIGN_ROOTS and
// the sub cache;
// SLH_HAVE_STEPS the stepped signing and key
// generation; SLH_HW_PROBES the HASH context probes of the benchmarks.
#ifndef SLH_HAVE_VERIFY
#define SLH_HAVE_VERIFY 1
#endif
// Measurements: the benchmark harness reaches only slh_verify, so a build
// links the verifier alone (its footprint without signing and keygen).
// Progress of stepped signing and keygen: SLH_STEPS_UNIFORM=1 counts steps
// instead of weighting each by its hash work (a coarser bar, less code);
// SLH_STEPS_FORS_ONE=1 always signs FORS in one step.
#ifndef SLH_STEPS_UNIFORM
#define SLH_STEPS_UNIFORM 0
#endif
#ifndef SLH_STEPS_FORS_ONE
#define SLH_STEPS_FORS_ONE 0
#endif
#ifndef SLH_BENCH_VERIFY_ONLY
#define SLH_BENCH_VERIFY_ONLY 0
#endif

// The largest signature of the sets built (slh_sig_bytes), for a buffer
// that holds one inside the signer's world. SHRINCS counts its indicator
// byte: shrincs_sign_stateless writes 1 + 5,776 B (SHRINCS_SL_SIG_BYTES).
#define SLH_SIG_MAX_(a, b) ((a) > (b) ? (a) : (b))
#define SLH_MAX_SIG_BYTES                                              \
  SLH_SIG_MAX_(SLH_SIG_MAX_(SLH_SIG_MAX_(SLH_HAVE_128S ? 7856 : 0,     \
                                         SLH_HAVE_128F ? 17088 : 0),   \
                            SLH_SIG_MAX_(SLH_HAVE_SHRINCS ? 5777 : 0,  \
                                         SLH_HAVE_BONSAI ? 7812 : 0)), \
               SLH_SIG_MAX_(SLH_HAVE_LEAN ? 5646 : 0,                  \
                            SLH_SIG_MAX_(SLH_HAVE_SHRIMPS ? 2564 : 0,  \
                                         SLH_HAVE_EIP8504 ? 7740 : 0)))
#ifdef SLH_HAVE_CHECKED
#error "SLH_HAVE_CHECKED is now SLH_HAVE_REDUNDANT (and SLH_HAVE_VERIFY)"
#endif
#ifndef SLH_HAVE_REDUNDANT
#define SLH_HAVE_REDUNDANT 1
#endif
// SLH_SIGN_ROOTS (each signed root built a second time) and the sub cache,
// apart from SLH_SIGN_REDUNDANT.
#ifndef SLH_HAVE_ROOTS
#define SLH_HAVE_ROOTS SLH_HAVE_REDUNDANT
#endif
#if SLH_HAVE_ROOTS && !SLH_HAVE_REDUNDANT
#error "SLH_HAVE_ROOTS needs SLH_HAVE_REDUNDANT"
#endif
#ifndef SLH_HAVE_STEPS
#define SLH_HAVE_STEPS 1
#endif
#ifndef SLH_HW_PROBES
#define SLH_HW_PROBES 1
#endif

// WOTS with w = 256 (E-SHRINCS's L2 rolling key, SHRINCS-B): w becomes a
// 16-bit field. Off by default.
#ifndef SLH_WOTS_W256
#define SLH_WOTS_W256 0
#endif

// The default profile also keeps the measurement scaffolding: the HASH
// driver's intermediate backends (sha2-hw .. sha2-hw-opt4) and the cycle
// profile of slh_sign (slh_profile.h).
// SLH_PROFILING=1 also keeps the cycle profile in a narrower profile (e.g.
// secmon's, for the grinding benchmark).
#if !defined(SLH_PROFILE_128S_SHRINCS) && !defined(SLH_PROFILE_ALL_BUT_128F)
#define SLH_HW_STEPS 1
#ifndef SLH_PROFILING
#define SLH_PROFILING 1
#endif
#else
#define SLH_HW_STEPS 0
#ifndef SLH_PROFILING
#define SLH_PROFILING 0
#endif
#endif
