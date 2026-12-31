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

// Build configuration of the signer. build.rs picks the profile per world;
// any switch below can be set from the build (SLH_DEFINES,
// SLH_DEFINES_SECURE).

// Profiles: the schemes a world builds unless its build says otherwise.
//   (default)                 all four: SLH-DSA-128s, SHRINCS, Bonsai and
//                             leanSPHINCS-160 (the emulator, the host tests)
//   SLH_PROFILE_128S_SHRINCS  SLH-DSA-128s and the SHRINCS fallback (secmon,
//                             a kernel or coreapp signer)
#if defined(SLH_PROFILE_128S_SHRINCS)
#define SLH_PROF_FULL 0
#if SLH_HASH_SHA2_HW && !defined(SLH_HASH_KECCAK)
#define SLH_HASH_KECCAK 0  // the HASH peripheral: no SHAKE
#endif
#else
#define SLH_PROF_FULL 1
#endif

// Parameter sets (slh_params.c), each a switch:
//   SLH_HAVE_128S            FIPS 205 SLH-DSA-*-128s (SHA-2, SHAKE)
//   SLH_HAVE_SHRINCS         the SHRINCS stateless fallback (BIP 363), SHA-2
//   SLH_HAVE_BONSAI          Bonsai (ZIP 274), with its BLAKE2 backend
//   SLH_HAVE_LEANSPHINCS160  leanSPHINCS-160 as EIP-8141 pins it, standard
//                            profile, Keccak-256 over ADRSc
#ifndef SLH_HAVE_128S
#define SLH_HAVE_128S 1
#endif
#ifndef SLH_HAVE_SHRINCS
#define SLH_HAVE_SHRINCS 1
#endif
#ifndef SLH_HAVE_BONSAI
#define SLH_HAVE_BONSAI SLH_PROF_FULL
#endif
#ifndef SLH_HAVE_LEANSPHINCS160
#define SLH_HAVE_LEANSPHINCS160 SLH_PROF_FULL
#endif

// The limits that size stack frames and per-key state: the largest of the
// sets built. They follow the sets and are not set on their own.
//                     n   layers  FORS       tree heights  WOTS chains
//   128s              16  7       14 x 2^12  9             35
//   SHRINCS           16  5       10 x 2^13  9             35
//   Bonsai            20  3       18 x 2^10  8, 8, 16      53
//   leanSPHINCS-160   20  3       17 x 2^10  5, 5, 20      40
#if defined(SLH_MAX_N) || defined(SLH_MAX_D) || defined(SLH_MAX_K) || \
    defined(SLH_MAX_TREE_H) || defined(SLH_MAX_WOTS_LEN)
#error "the SLH_MAX_* limits follow the sets built (SLH_HAVE_*)"
#endif
#define SLH_MAX_N (SLH_HAVE_BONSAI || SLH_HAVE_LEANSPHINCS160 ? 20 : 16)
#define SLH_MAX_D (SLH_HAVE_128S ? 7 : SLH_HAVE_SHRINCS ? 5 : 3)
#define SLH_MAX_K (SLH_HAVE_BONSAI ? 18 : SLH_HAVE_LEANSPHINCS160 ? 17 : 14)
// A layer's height or a FORS tree's (a).
#define SLH_MAX_TREE_H \
  (SLH_HAVE_LEANSPHINCS160 ? 20 : SLH_HAVE_BONSAI ? 16 : 13)
#define SLH_MAX_WOTS_LEN \
  (SLH_HAVE_BONSAI ? 53 : SLH_HAVE_LEANSPHINCS160 ? 40 : 35)
// SK.seed and SK.prf: n bytes, 32 in leanSPHINCS-160.
#define SLH_MAX_SK (SLH_HAVE_LEANSPHINCS160 ? 32 : SLH_MAX_N)

// leanSPHINCS-160's one-block F, H and WOTS+C hashes on the Thumb-2 Keccak
// (slh_keccak_bi_thumb2.S, device builds): the same outputs, about a third
// fewer cycles per permutation on the Safe 7 (sign 10.9 s -> 7.4 s with the
// lane-wise sponge). 0: the generic sponge for every hash.
#ifndef SLH_KECCAK_NATIVE_THASH
#define SLH_KECCAK_NATIVE_THASH SLH_HAVE_LEANSPHINCS160
#endif

// Building blocks of the sets above (0: left out, those sets refused).
#ifndef SLH_HAVE_WOTSC  // WOTS+C: the drafts
#define SLH_HAVE_WOTSC (SLH_HAVE_BONSAI || SLH_HAVE_LEANSPHINCS160)
#endif
#ifndef SLH_HAVE_PRUNING  // trees with fewer kept leaves: the drafts
#define SLH_HAVE_PRUNING (SLH_HAVE_BONSAI || SLH_HAVE_LEANSPHINCS160)
#endif
#ifndef SLH_HAVE_BULK  // secrets from one stream per tree: leanSPHINCS
#define SLH_HAVE_BULK SLH_HAVE_LEANSPHINCS160
#endif

// Implementation: fast (0, the default) or small (1); the same signatures.
//            HASH peripheral              software SHA-2      progress
//   fast     -O2, its own FORS tree walk  sha2-opt            by hash work
//   small    -Os, the core's FORS walk    sha2-small          by steps
// sha2-opt has an unrolled compression and the chain and WOTS-key slots;
// sha2-small uses trezor-crypto's compression and the generic paths.
#ifndef SLH_SMALL
#define SLH_SMALL 0
#endif
// The progress the steps report: by the hash work each step does (fast),
// or one unit per step (small).
#ifndef SLH_PROGRESS_BY_WORK
#define SLH_PROGRESS_BY_WORK (!SLH_SMALL)
#endif

// Signer parts: slh_verify and the redundant computation. BIP 363 requires a
// fault countermeasure, so a shipped signer keeps SLH_HAVE_REDUNDANT and
// sets SLH_REQUIRE_REDUNDANT (refuses single-pass signing).
//
// The rule: a production build (the firmware's PRODUCTION=1,
// core/embed/models/build.rs) signs redundantly only. There
// SLH_REQUIRE_REDUNDANT defaults to 1, and a build that turns it or
// SLH_HAVE_REDUNDANT off does not compile. Development builds (and the
// benchmark's single-pass operations) may leave it off, the default there.
#if defined(PRODUCTION) && PRODUCTION
#define SLH_PRODUCTION 1
#else
#define SLH_PRODUCTION 0
#endif
#ifndef SLH_HAVE_VERIFY
#define SLH_HAVE_VERIFY 1
#endif
#ifndef SLH_HAVE_REDUNDANT
#define SLH_HAVE_REDUNDANT 1
#endif
#ifndef SLH_REQUIRE_REDUNDANT
#define SLH_REQUIRE_REDUNDANT SLH_PRODUCTION
#endif
#if SLH_PRODUCTION && !(SLH_HAVE_REDUNDANT && SLH_REQUIRE_REDUNDANT)
#error \
    "production builds sign redundantly only: SLH_HAVE_REDUNDANT and SLH_REQUIRE_REDUNDANT must be 1"
#endif

// The redundant computation (SLH_HAVE_REDUNDANT): per-root recomputation.
// Two passes; pass 1 keeps a digest per unit (FORS tree, layer: bytes of
// its SHA-256, SLH_UNIT_SHA_LEN below) and writes nothing, pass 2
// recomputes each unit and writes it to the caller's buffer only if it
// matches. Genet (TCHES 2023) with the per-root comparison of Castelnovi,
// Martinelli, Prest (PQCrypto 2018) and BIP 363.

// R derived again (docs/core/misc/slh-countermeasures/shared-values.md).
// R = PRF_msg(SK.prf, opt_rand, M) was
// derived once and pass 2 reused it, so one fault that makes
// it a constant (a skipped PRF, its copy, the absorption of SK.prf or of
// the message) gives a fully valid signature with an R the attacker knows:
// it computes the digest of any message before it is signed, grinds
// messages offline and steers every signature onto one FORS instance (a
// forgery for leanSPHINCS-160 and Bonsai, about 2,000 glitched
// signatures). Pass 2 derives R again from SK.prf, opt_rand and the
// message, through its own call, and a difference from the R pass 1 used
// refuses before anything is released: R itself is written to the caller's
// buffer only as pass 2 starts. Cost: one PRF_msg (4 SHA-256
// compressions for a 32-byte message) and, for the pruned sets, R's search once
// more (see SLH_R_THRICE); SK.prf and opt_rand kept in the session.
//   On for every set. Steering a signature onto a chosen FORS instance is
// practical only for a small hypertree (Bonsai and leanSPHINCS-160, 2^20-2^23
// kept leaves; 128s and SHRINCS take 2^45 to 2^63), but a faulted R can
// also carry SK.prf out in any set: with PRF_msg's Keccak permutation
// skipped, SHAKE's output is its input, whose first bytes are SK.prf (R of
// SLH-DSA-SHAKE-128s is then SK.prf, in a signature that verifies), and a
// key copy cut short keys the SHA-2 sets' HMAC with a few of its bytes,
// which a search over R gives away. Derived once, such an R is released.
#ifndef SLH_R_TWICE
#define SLH_R_TWICE SLH_HAVE_REDUNDANT
#endif
#if SLH_R_TWICE && !SLH_HAVE_REDUNDANT
#error "SLH_R_TWICE needs the redundant computation (its second pass)"
#endif
// R derived a third time. SLH_R_TWICE's two derivations
// run the same instructions on the same inputs at two known moments (begin
// and the switch to pass 2): the same skip in both (the message's
// absorption, one block's compression, the peripheral's word load) makes
// them agree on an R that no longer depends on the message, and the
// signature verifies (two faults a signature).
// The second pass's first step derives R once more, from fresh state and
// in another call than the second derivation, and replays its search from
// candidate 0: the first acceptable candidate must be the one pass 1 took,
// its R the one both passes sign with, and its digest the one pass 2
// signs. All three derivations must agree (two of three would let the two
// faulted ones outvote the third); a difference refuses, and only then is
// R written to the caller's buffer, before the first unit. A wrong R then
// takes three
// faults whatever instruction is skipped, with no second implementation of
// the hash (no flash for one, and SHA-2 stays on the peripheral). Pass 2's
// derivation replays the search too (one routine for both, r_replay), which
// ends the trust in pass 1's candidate: one fault that rejected the first
// acceptable candidate gave a valid signature under the next; three now. Cost:
// R's search twice more, at the switch and as the second pass starts: one
// PRF_msg and one H_msg each where nothing is pruned; Bonsai about 512
// candidates a search, leanSPHINCS-160 about 1,024 (a digest each).
//   Not built: checks of each hash state's absorbed length. They catch a
//   skipped update call, not a skip inside the primitive, so the route
//   stays at three faults with or without them, for code in every hash
//   family of both signers.
#ifndef SLH_R_THRICE
#define SLH_R_THRICE SLH_R_TWICE
#endif
#if SLH_R_THRICE && !SLH_R_TWICE
#error "SLH_R_THRICE adds a third derivation to SLH_R_TWICE's two"
#endif

// How many bytes of each unit's SHA-256 the per-root recomputation keeps
// from pass 1 and compares in pass 2: 8. The table has k + d entries (25
// with every set built: 800 B of the session at 32 bytes, 200 B at 8).
//   What the length decides: a unit that a fault changed in the second pass
//   only is released if its digest happens to agree with the first pass's
//   in these bytes, 2^-64 a try at 8. A try is a fault injected into a
//   signature on the device, never a computation: the unit worth releasing
//   (a one-time key's second signature, another FORS secret) holds values
//   the attacker does not have, so its digest cannot be worked out ahead
//   and no fault or message chosen for it; and a miss is a refusal. It is
//   no collision search either: the stored digest is one given value, not
//   one of a pair to be found. The same fault in both passes agrees at any
//   length. Reviewed independently (2026-12-23): no route found on which 8
//   bytes give more than 2^-64 a try.
//   4 bytes is possible, and the range below takes it: a try is still a
//   fault on the device, and 2^-32 a try is one release in about 136 years
//   of nothing but faulted signatures at one a second (128s takes seven).
//   Not recommended: that is near 1% a year against one device
//   from single faults, where 8 bytes leave 2^-39; and it saves only 4 more
//   bytes an entry (220 B of the 1,760). No production build compiles with
//   fewer than 8.
//   32 keeps every byte.
#ifndef SLH_UNIT_SHA_LEN
#define SLH_UNIT_SHA_LEN 8
#endif
#if SLH_UNIT_SHA_LEN < 4 || SLH_UNIT_SHA_LEN > 32
#error "SLH_UNIT_SHA_LEN: 4 to 32 bytes of each unit's SHA-256"
#endif
#if SLH_PRODUCTION && SLH_UNIT_SHA_LEN < 8
#error "production builds keep 8 bytes or more of each unit's SHA-256"
#endif

// The WOTS digits and the leaf positions decoded a second, different way
// in the signer (digits_diff, positions_diff, in slh_sign.c); a difference
// refuses. They are derived at a fixed point of each unit in
// both passes, so a fault whose result depends only on its inputs (a
// skipped shift, a skipped store) repeats in both and the passes agree;
// with this each pass needs a second fault
// (docs/core/misc/slh-countermeasures/attacks.md). For WOTS+C the second
// decoding checks the leading zero bits and the digits' sum too.
#ifndef SLH_DECODE_TWICE
#define SLH_DECODE_TWICE 1
#endif
// The platform's memory-error flags read over each operation of a
// signature (slh_memory_begin, slh_memory_end: SRAM2's ECC on the STM32U5);
// an error refuses. A double-bit laser flip that ECC detects but
// nothing reported went into the signature.
#ifndef SLH_MEMORY_CHECK
#define SLH_MEMORY_CHECK 1
#endif

// The production rule (above) holds for every countermeasure, not only the
// two passes: each closes a route one fault takes, and the second pass does
// not close it. Off, R's replays let a single skipped Keccak permutation put
// SK.prf in the signature as R (shared-values.md); the second decoding, a
// repeated skipped shift that releases a chain value below the signed one;
// the memory check, a bit flipped in RAM that both passes read. A
// development or benchmark build may still turn any of them off.
#if SLH_PRODUCTION && \
    !(SLH_R_TWICE && SLH_R_THRICE && SLH_DECODE_TWICE && SLH_MEMORY_CHECK)
#error \
    "production builds keep every countermeasure: SLH_R_TWICE, SLH_R_THRICE, SLH_DECODE_TWICE and SLH_MEMORY_CHECK must be 1"
#endif

// The largest signature of the sets built (slh_sig_bytes). SHRINCS counts
// its indicator byte (1 + 5,776 B).
#define SLH_SIG_MAX_(a, b) ((a) > (b) ? (a) : (b))
#define SLH_MAX_SIG_BYTES                                                  \
  SLH_SIG_MAX_(                                                            \
      SLH_SIG_MAX_(SLH_HAVE_128S ? 7856 : 0, SLH_HAVE_SHRINCS ? 5777 : 0), \
      SLH_SIG_MAX_(SLH_HAVE_BONSAI ? 7812 : 0,                             \
                   SLH_HAVE_LEANSPHINCS160 ? 6772 : 0))
