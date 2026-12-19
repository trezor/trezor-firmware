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
//   (default)                 every parameter set: n <= 32, d <= 7,
//                             k <= 24, tree heights <= 24, WOTS chains <= 53
//                             (the emulator, the host tests)
//   SLH_PROFILE_128S_SHRINCS  SLH-DSA-128s and the SHRINCS fallback only:
//                             n = 16, d <= 7, k <= 14, heights <= 13,
//                             chains <= 35 (secmon, a coreapp signer)

#if defined(SLH_PROFILE_128S_SHRINCS)
#define SLH_PROF_N 16
#define SLH_PROF_D 7
#define SLH_PROF_K 14
#define SLH_PROF_TREE_H 13
#define SLH_PROF_WOTS_LEN 35
#define SLH_PROF_DRAFTS 0  // Bonsai, leanSPHINCS
#define SLH_PROF_EIP8504 0
// With the HASH peripheral, no SHAKE.
#if SLH_HASH_SHA2_HW && !defined(SLH_HASH_KECCAK)
#define SLH_HASH_KECCAK 0
#endif
#ifndef SLH_HASH_BLAKE2
#define SLH_HASH_BLAKE2 0  // Bonsai's hash; no Bonsai here
#endif
#else
#define SLH_PROF_N 32
#define SLH_PROF_D 7
#define SLH_PROF_K 24
#define SLH_PROF_TREE_H 24
#define SLH_PROF_WOTS_LEN 53
#define SLH_PROF_DRAFTS 1
#define SLH_PROF_EIP8504 1
#endif

// Each limit can be set from the build instead (sec/slh/build.rs:
// SLH_DEFINES, SLH_DEFINES_SECURE), to measure what a larger profile costs;
// core/tools/slh_experiments.py does.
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
#ifndef SLH_HAVE_EIP8504
#define SLH_HAVE_EIP8504 SLH_PROF_EIP8504
#endif

// Code only some sets need, compiled when one of them is built (or set
// to 0 to leave it out; a set that needs it is then refused).
#ifndef SLH_HAVE_WOTSC  // WOTS+C: the drafts and EIP-8504
#define SLH_HAVE_WOTSC (SLH_HAVE_BONSAI || SLH_HAVE_LEAN || SLH_HAVE_EIP8504)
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
// mode); SLH_HAVE_REDUNDANT the redundant computation (SLH_SIGN_REDUNDANT,
// SLH_STEPS_REDUNDANT: the signature twice, the passes compared, then
// verified when SLH_HAVE_VERIFY). A shipped signer keeps
// SLH_HAVE_REDUNDANT: BIP 363 requires a fault countermeasure.
#ifndef SLH_HAVE_VERIFY
#define SLH_HAVE_VERIFY 1
#endif
#ifndef SLH_HAVE_REDUNDANT
#define SLH_HAVE_REDUNDANT 1
#endif
// The redundant computation, named after the work it follows:
//  - signature recomputation (Genet, "On Protecting SPHINCS+ Against Fault
//    Attacks", TCHES 2023(2); RFC 9814, section 5): the whole signature
//    twice, compared at the end (SLH_REDUNDANT_PER_STEP=0 with
//    SLH_WHOLE_UNIT_CHECK=0; SLH_WHOLE_PASS1_HASH: the first pass hashed
//    only);
//  - recomputation with per-root comparison, the default: Genet's two
//    passes, a pass apart, with each subtree root compared before it is
//    released, as Castelnovi, Martinelli, Prest ("Grafting Trees",
//    PQCrypto 2018) and BIP 363 ("computing intermediate XMSS roots twice
//    and comparing the results") ask (SLH_WHOLE_UNIT_CHECK);
//  - interleaved subtree recomputation (Castelnovi, Martinelli, Prest 2018;
//    BIP 363): each part twice, back to back (SLH_REDUNDANT_PER_STEP=1).
// All three release through a randomized infective computation (after
// Gierlichs, Schmidt, Tunstall, LATINCRYPT 2012, keyed with a fresh nonce
// because the deterministic schemes fell to Lomne, Roche, Thillard,
// FDTC 2012 and Battistello, Giraud, FDTC 2013): SLH_FAULT_HARDENING.
//
// How the redundant computation checks (slh_sign.h, SLH_STEPS_REDUNDANT):
// 0 the whole signature (by default checked per unit,
// SLH_WHOLE_UNIT_CHECK), built in a buffer of the signer's world
// (SLH_MAX_SIG_BYTES) and verified; 1 each FORS tree and layer, through a
// scratch of SLH_SIGN_PART_MAX bytes in the session (a part of a unit at a
// time), written straight to
// the caller's buffer once checked (the same time; no verification).
#ifndef SLH_REDUNDANT_PER_STEP
#define SLH_REDUNDANT_PER_STEP 0
#endif
// Whole-signature mode (SLH_REDUNDANT_PER_STEP=0): the first pass only
// hashes its units, part by part through a scratch of SLH_SIGN_PART_MAX
// bytes, and never writes the signature buffer, which is poisoned once at
// the start; the second pass writes it, and its hash is compared with the
// first's. Nothing of the first pass is left in the buffer to poison or to
// stand in for a skipped second pass.
#ifndef SLH_WHOLE_PASS1_HASH
#define SLH_WHOLE_PASS1_HASH 0
#endif
// Whole-signature mode (SLH_REDUNDANT_PER_STEP=0), checked per unit: the
// first pass keeps only a SHA-256 of each unit (a FORS tree, a layer); the
// second, seconds later, computes each unit again into a buffer of one
// unit, compares it with the first pass's digest and only then writes it to
// the caller's buffer (infected on a difference, its copy checked). The
// passes stay apart in time; the signature is never held whole.
// The default: the two computations a pass apart (seconds), at about 1 KB
// of RAM over per step instead of the 7.9 KB signature buffer.
#ifndef SLH_WHOLE_UNIT_CHECK
#define SLH_WHOLE_UNIT_CHECK (!SLH_REDUNDANT_PER_STEP && !SLH_WHOLE_PASS1_HASH)
#endif
#if SLH_WHOLE_UNIT_CHECK && SLH_WHOLE_PASS1_HASH
#error "SLH_WHOLE_UNIT_CHECK and SLH_WHOLE_PASS1_HASH exclude each other"
#endif
// Shuffling (Prest, Thillard, PQShield 2024): independent work done in a
// fresh random order every pass, so the same fault at the same moment in
// both computations lands on different work. SLH_SHUFFLE_FORS: the order of
// the k FORS trees (whole-signature modes; each tree still goes to its own
// place, the FORS key still hashes the roots in index order).
// SLH_SHUFFLE_WOTS: the order of the chains of every WOTS signature.
// Both on by default (the FORS order wherever trees are released by place).
#ifndef SLH_SHUFFLE_FORS
#define SLH_SHUFFLE_FORS \
  (SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP && !SLH_WHOLE_PASS1_HASH)
#endif
#ifndef SLH_SHUFFLE_WOTS
#define SLH_SHUFFLE_WOTS 1
#endif
#if SLH_SHUFFLE_FORS && (SLH_REDUNDANT_PER_STEP || SLH_WHOLE_PASS1_HASH)
#error "SLH_SHUFFLE_FORS needs a whole-signature mode that releases by place"
#endif

// Random delays (jitter), so a second fault matching the first is harder
// to time: dummy F calls (random input, an address type FIPS 205 does not
// use) through the backend, so a delay draws power like real work and has
// no edge to synchronize on. 0 .. 2^bits - 1 of them, drawn from the
// hardware RNG: per WOTS leaf of a tree and every 16th FORS leaf
// (SLH_JITTER_LEAF_BITS), per WOTS chain signed (1 bit), before every unit
// of a redundant signature (SLH_JITTER_UNIT_BITS) and between the passes of
// the whole-signature modes (SLH_JITTER_PASS_BITS). FORS trees go through
// the core's walk (the backend's has no hook).
#ifndef SLH_RANDOM_DELAYS
#define SLH_RANDOM_DELAYS 0
#endif
#ifndef SLH_JITTER_LEAF_BITS
#define SLH_JITTER_LEAF_BITS 2  // 0..3 F: about 0.3% of a WOTS leaf
#endif
#ifndef SLH_JITTER_UNIT_BITS
#define SLH_JITTER_UNIT_BITS 8  // 0..255 F
#endif
#ifndef SLH_JITTER_PASS_BITS
#define SLH_JITTER_PASS_BITS 15  // 0..32767 F: up to about 50 ms
#endif
// Hardening of the redundant computation against two faults (one
// corrupting a computation, one skipping the other or the comparison):
// the second computation's buffer poisoned first, the passes' unit counts
// checked, the decision a 32-bit word checked again at release, the
// released bytes infected by the difference of the two digests (unchanged
// when they agree, keyed noise when not) and the copy checked; detected
// faults counted (SLH_FAULT_LIMIT, slh_fault_detected). 0: the PoC
// comparison alone, to measure what the hardening costs.
#ifndef SLH_FAULT_HARDENING
#define SLH_FAULT_HARDENING 1
#endif
// A shipped signer: only redundant signing (SLH_STEPS_REDUNDANT); the fast
// and single-pass modes are refused. 0 in benchmark builds.
#ifndef SLH_REQUIRE_REDUNDANT
#define SLH_REQUIRE_REDUNDANT 0
#endif
#ifndef SLH_FAULT_LIMIT
#define SLH_FAULT_LIMIT 3
#endif
// Progress of stepped signing and keygen: SLH_STEPS_UNIFORM=1 counts steps
// instead of weighting each by its hash work (a coarser bar, less code);
// SLH_STEPS_FORS_ONE=1 always signs FORS in one step.
#ifndef SLH_STEPS_UNIFORM
#define SLH_STEPS_UNIFORM 0
#endif
#ifndef SLH_STEPS_FORS_ONE
#define SLH_STEPS_FORS_ONE 0
#endif

// The largest signature of the sets built (slh_sig_bytes), for a buffer
// that holds one inside the signer's world. SHRINCS counts its indicator
// byte: shrincs_sign_stateless writes 1 + 5,776 B (SHRINCS_SL_SIG_BYTES).
#define SLH_SIG_MAX_(a, b) ((a) > (b) ? (a) : (b))
#define SLH_MAX_SIG_BYTES                                                     \
  SLH_SIG_MAX_(                                                               \
      SLH_SIG_MAX_(SLH_HAVE_128S ? 7856 : 0, SLH_HAVE_SHRINCS ? 5777 : 0),    \
      SLH_SIG_MAX_(                                                           \
          SLH_SIG_MAX_(SLH_HAVE_BONSAI ? 7812 : 0, SLH_HAVE_LEAN ? 5646 : 0), \
          SLH_HAVE_EIP8504 ? 7740 : 0))
