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
// any name below can be set from the build (SLH_DEFINES,
// SLH_DEFINES_SECURE).

// Profiles: the limits that size stack frames and per-key state.
//   (default)                 every set but 128-24 and 128f: n <= 32,
//                             d <= 7, k <= 24, heights <= 24, WOTS chains
//                             <= 53 (the emulator, the host tests)
//   SLH_PROFILE_128S_SHRINCS  SLH-DSA-128s and the SHRINCS fallback: n = 16,
//                             d <= 7, k <= 14, heights <= 13, chains <= 35
//                             (secmon, a coreapp signer)
#if defined(SLH_PROFILE_128S_SHRINCS)
#define SLH_PROF_N 16
#define SLH_PROF_D 7
#define SLH_PROF_K 14
#define SLH_PROF_TREE_H 13
#define SLH_PROF_WOTS_LEN 35
#define SLH_PROF_LEANSPHINCS160 0  // leanSPHINCS-160 as EIP-8141 pins it
#if SLH_HASH_SHA2_HW && !defined(SLH_HASH_KECCAK)
#define SLH_HASH_KECCAK 0  // the HASH peripheral: no SHAKE
#endif
#else
#define SLH_PROF_N 32
#define SLH_PROF_D 7
#define SLH_PROF_K 24
#define SLH_PROF_TREE_H 24
#define SLH_PROF_WOTS_LEN 53
#define SLH_PROF_LEANSPHINCS160 1
#endif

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

// Parameter sets. Each set built must fit the limits (128s has 7 layers,
// the SHRINCS fallback 5, Bonsai and leanSPHINCS 3, 128f 22). A set's
// switch raises no limit: a build that turns on a set beyond its profile's
// limits sets them too (SLH_MAX_*), and does not compile otherwise.
#ifndef SLH_HAVE_128S
#define SLH_HAVE_128S 1
#endif
#ifndef SLH_HAVE_SHRINCS
#define SLH_HAVE_SHRINCS 1
#endif
// Bonsai (ZIP 274) and leanSPHINCS-128 as EIP-8504 specifies it (EthLib):
// off in every profile, SLH_HAVE_BONSAI=1 and SLH_HAVE_LEANSPHINCS128=1 build
// them (Bonsai with its BLAKE2 backend).
#ifndef SLH_HAVE_BONSAI
#define SLH_HAVE_BONSAI 0
#endif
// SLH-DSA-SHA2-128-24 (NIST SP 800-230 initial public draft): at most 2^24
// signatures per key, one tree of height 22, FORS 6 x 2^24, w 4. Off in
// every profile; SLH_HAVE_128_24=1 with SLH_MAX_WOTS_LEN=68 builds it (and
// SLH_MAX_TREE_H=24 in secmon's profile). Signing rebuilds the 2^22-leaf
// tree unless the caller keeps keygen's 64 MB cache.
#ifndef SLH_HAVE_128_24
#define SLH_HAVE_128_24 0
#endif
#if SLH_HAVE_128_24 && (SLH_MAX_WOTS_LEN < 68 || SLH_MAX_TREE_H < 24)
#error "SLH_HAVE_128_24 needs SLH_MAX_WOTS_LEN >= 68 and SLH_MAX_TREE_H >= 24"
#endif
// SLH-DSA-*-128f (FIPS 205): 22 layers of height 3, FORS 33 x 2^6, w 16,
// on the hash backends of 128s; 17,088-byte signatures, up to 2^64 per key.
// Off in every profile; SLH_HAVE_128F=1 with SLH_MAX_D=22 and SLH_MAX_K=33
// builds it. With more than 32 FORS trees a pass's set of trees done is 64
// bits wide (slh_fors_set, slh_sign.h).
#ifndef SLH_HAVE_128F
#define SLH_HAVE_128F 0
#endif
#if SLH_HAVE_128F && (SLH_MAX_D < 22 || SLH_MAX_K < 33)
#error "SLH_HAVE_128F needs SLH_MAX_D >= 22 and SLH_MAX_K >= 33"
#endif
#ifndef SLH_HAVE_LEANSPHINCS160
#define SLH_HAVE_LEANSPHINCS160 SLH_PROF_LEANSPHINCS160
#endif
#ifndef SLH_HAVE_LEANSPHINCS128
#define SLH_HAVE_LEANSPHINCS128 0
#endif
// leanSPHINCS-160's one-block F, H and WOTS+C hashes on the Thumb-2 Keccak
// (slh_keccak_bi_thumb2.S, device builds): the same outputs, about a third
// fewer cycles per permutation on the Safe 7 (sign 10.9 s -> 7.4 s with the
// lane-wise sponge). 0: the generic sponge for every hash.
#ifndef SLH_KECCAK_NATIVE_THASH
#define SLH_KECCAK_NATIVE_THASH SLH_HAVE_LEANSPHINCS160
#endif
// Benchmark builds that compare the hashes (the CI's SHA-256 page): the
// trees of Bonsai and of leanSPHINCS-160 (EIP-8141, standard profile) on
// SHA-256 in FIPS 205's SHA-2 instantiation (n = 20, SK.seed and SK.prf of
// n bytes, FIPS 205's SHA-2 message hashing), on the HASH peripheral or in
// software. Not the schemes: ZIP 274 and EIP-8141 verify neither.
#ifndef SLH_HAVE_SHA2HW_SETS
#define SLH_HAVE_SHA2HW_SETS 0
#endif
#if SLH_HAVE_SHA2HW_SETS && \
    !(SLH_HAVE_BONSAI && SLH_HAVE_LEANSPHINCS160 && SLH_MAX_N >= 20)
#error "SLH_HAVE_SHA2HW_SETS needs Bonsai's and leanSPHINCS-160's trees"
#endif
// SK.seed and SK.prf: n bytes, 32 in both leanSPHINCS sets.
#define SLH_MAX_SK                                                        \
  ((SLH_HAVE_LEANSPHINCS128 || SLH_HAVE_LEANSPHINCS160) && SLH_MAX_N < 32 \
       ? 32                                                               \
       : SLH_MAX_N)

// Building blocks of the sets above (0: left out, those sets refused).
#ifndef SLH_HAVE_WOTSC  // WOTS+C: the drafts and leanSPHINCS-128
#define SLH_HAVE_WOTSC \
  (SLH_HAVE_BONSAI || SLH_HAVE_LEANSPHINCS128 || SLH_HAVE_LEANSPHINCS160)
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

// Signer parts: slh_verify (also the check before release of
// SLH_SIGN_VERIFIED) and the redundant computation. BIP 363 requires a
// fault countermeasure, so a shipped signer keeps SLH_HAVE_REDUNDANT and
// sets SLH_REQUIRE_REDUNDANT (refuses single-pass signing).
//
// The rule: a production build (the firmware's PRODUCTION=1,
// core/embed/models/build.rs) signs redundantly only. There
// SLH_REQUIRE_REDUNDANT defaults to 1, and a build that turns it or
// SLH_HAVE_REDUNDANT off does not compile. Development builds (and the
// benchmark's single-pass operations) may leave it off, the default there.
// The Rust signer (rust/trezor-slh) has the same rule, through sec's
// `production` feature.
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

// Redundant computation, chosen by its name in the literature
// (SLH_REDUNDANCY; with SLH_HAVE_REDUNDANT):
//   SLH_REDUNDANCY_PER_ROOT (default): per-root recomputation. Two passes a
//     pass apart; pass 1 keeps a digest per unit (FORS tree, layer: bytes of
//     its SHA-256, SLH_UNIT_SHA_LEN below), pass 2 recomputes each unit and
//     releases it only if it matches. Genet (TCHES 2023) with the per-root
//     comparison of Castelnovi, Martinelli, Prest (PQCrypto 2018) and
//     BIP 363.
//   SLH_REDUNDANCY_SIGNATURE: signature recomputation. The whole signature
//     twice in a buffer of the signer's world, compared at the end (Genet;
//     RFC 9814, section 5).
//   SLH_REDUNDANCY_SIGNATURE_HASHED: signature recomputation with pass 1
//     only hashed (no first signature buffer).
//   SLH_REDUNDANCY_INTERLEAVED: interleaved subtree recomputation. Each
//     part twice, back to back (Castelnovi, Martinelli, Prest; BIP 363).
// The code's own switches follow from it and are not set directly:
// SLH_WHOLE_UNIT_CHECK (per root), SLH_WHOLE_PASS1_HASH (hashed),
// SLH_REDUNDANT_PER_STEP (interleaved).
#define SLH_REDUNDANCY_PER_ROOT 1
#define SLH_REDUNDANCY_SIGNATURE 2
#define SLH_REDUNDANCY_SIGNATURE_HASHED 3
#define SLH_REDUNDANCY_INTERLEAVED 4
#ifndef SLH_REDUNDANCY
#define SLH_REDUNDANCY SLH_REDUNDANCY_PER_ROOT
#endif
#if SLH_REDUNDANCY < SLH_REDUNDANCY_PER_ROOT || \
    SLH_REDUNDANCY > SLH_REDUNDANCY_INTERLEAVED
#error \
    "SLH_REDUNDANCY: SLH_REDUNDANCY_PER_ROOT, _SIGNATURE, _SIGNATURE_HASHED or _INTERLEAVED"
#endif
#if defined(SLH_REDUNDANT_PER_STEP) || defined(SLH_WHOLE_PASS1_HASH) || \
    defined(SLH_WHOLE_UNIT_CHECK)
#error "the redundancy mode is chosen by SLH_REDUNDANCY (SLH_REDUNDANCY_*)"
#endif
#define SLH_REDUNDANT_PER_STEP (SLH_REDUNDANCY == SLH_REDUNDANCY_INTERLEAVED)
#define SLH_WHOLE_PASS1_HASH (SLH_REDUNDANCY == SLH_REDUNDANCY_SIGNATURE_HASHED)
#define SLH_WHOLE_UNIT_CHECK (SLH_REDUNDANCY == SLH_REDUNDANCY_PER_ROOT)

// The per-root recomputation's last step verifies the finished signature
// against PK.root (the caller's buffer, where its units are: trusted, and
// read back here) before the session may release it. Each unit was compared
// with its first-pass digest before it was written there, but a fault that
// corrupts one block of a unit and skips that block's compression (or its
// copy into the hash) in all three of its digests passes every comparison
// (call_skips.py --partial: 3 skips and the fault). Such a unit does not
// verify. A fault whose signature still verifies (a grafted tree: one fault
// in both passes) is the comparisons' to catch, not this. One verification
// a signature (T3W1, the HASH peripheral: about 7 ms for 128s, 16 ms for
// 128f); the verifier is already there (SLH_HAVE_VERIFY).
#ifndef SLH_FINAL_VERIFY
#define SLH_FINAL_VERIFY (SLH_HAVE_VERIFY && SLH_WHOLE_UNIT_CHECK)
#endif
#if SLH_FINAL_VERIFY && !SLH_HAVE_VERIFY
#error "SLH_FINAL_VERIFY needs the verifier (SLH_HAVE_VERIFY)"
#endif

// Masked release (docs/core/misc/slh-countermeasures/hardening.md, H1). The
// per-root mode writes every checked unit to the caller's buffer at once,
// and the final verification runs only at the last step: a caller who
// reads a faulty unit and then aborts never meets it, and nothing counts.
// With the mask every byte written there (R and the units) is XORed with a
// keystream whose key only the session holds; the final verification reads
// the buffer through it, and the last step unmasks the buffer with a key
// derived from the root the verifier computed, so only a signature that
// verifies comes out readable (a skipped check, an abort or a refusal leave
// a one-time pad). Cost: three keystream passes over the signature (about
// 740 SHA-256 compressions for 128s), 64 bytes of session.
#ifndef SLH_MASK_OUTPUT
#define SLH_MASK_OUTPUT                                                 \
  (SLH_FINAL_VERIFY && SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP && \
   SLH_WHOLE_UNIT_CHECK)
#endif
// R derived again (hardening.md, H2). R = PRF_msg(SK.prf, opt_rand, M) was
// derived once; pass 2 and the verifier reuse it, so one fault that makes
// it a constant (a skipped PRF, its copy, the absorption of SK.prf or of
// the message) gives a fully valid signature with an R the attacker knows:
// it computes the digest of any message before it is signed, grinds
// messages offline and steers every signature onto one FORS instance (a
// forgery for leanSPHINCS-160 and Bonsai, about 2,000 glitched
// signatures). Pass 2 derives R again from SK.prf, opt_rand and the
// message, through its own call, and the difference from the R pass 1 used
// and from the R in the signature enters the final check's verdict and the
// release token. Cost: one PRF_msg (4 SHA-256 compressions for a 32-byte
// message) and, for the pruned sets, R's search once more (see
// SLH_R_THRICE); SK.prf and opt_rand kept in the session. On by default only
// where a set it matters for is built: steering a signature onto a chosen
// FORS instance is practical only for a small hypertree (Bonsai and
// leanSPHINCS-160, 2^20-2^23 kept leaves; leanSPHINCS-128, 2^26 leaves:
// about 2^26 hashes a query); 128s, 128f and SHRINCS take 2^45 to 2^66.
#ifndef SLH_R_TWICE
#define SLH_R_TWICE                                 \
  (SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP && \
   (SLH_HAVE_BONSAI || SLH_HAVE_LEANSPHINCS160 || SLH_HAVE_LEANSPHINCS128))
#endif
#if SLH_R_TWICE && !(SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP)
#error "SLH_R_TWICE needs a whole-signature redundant mode (its final check)"
#endif
// R derived a third time (hardening.md, H28). SLH_R_TWICE's two derivations
// run the same instructions on the same inputs at two known moments (begin
// and the switch to pass 2): the same skip in both (the message's
// absorption, one block's compression, the peripheral's word load) makes
// them agree on an R that no longer depends on the message; the signature
// verifies and nothing is counted (two faults a signature; gaps.md G33).
// The final check derives R once more, from fresh state, and replays its
// search from candidate 0: the first acceptable candidate must be the one
// pass 1 took, its R the one both passes signed with, and its digest the
// one pass 2 signed. All three derivations must agree (two of three would
// let the two faulted ones outvote the third), and the difference enters
// the verdict and the release key by value. A wrong R then takes three
// faults whatever instruction is skipped, with no second implementation of
// the hash (no flash for one, and SHA-2 stays on the peripheral). Pass 2's
// derivation replays the search too (one routine for both, r_replay), which
// ends the trust in pass 1's candidate: one fault that rejected the first
// acceptable candidate gave a valid signature under the next (gaps.md G29,
// route F); three now. Cost: R's search twice more, at the switch and in
// the last step: one PRF_msg and one H_msg each where nothing is pruned;
// Bonsai about 512 candidates a search, leanSPHINCS-160 about 1,024 (a
// digest each).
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

#if SLH_MASK_OUTPUT && !(SLH_FINAL_VERIFY && SLH_HAVE_REDUNDANT && \
                         !SLH_REDUNDANT_PER_STEP && SLH_WHOLE_UNIT_CHECK)
#error "SLH_MASK_OUTPUT needs the per-root mode and its final verification"
#endif

// How many bytes of each unit's SHA-256 the per-root recomputation keeps
// from pass 1 and compares in pass 2: 8. The table has k + d entries (55
// with 128f's limits: 1,760 B of the session at 32 bytes, 440 B at 8), and
// with every byte kept 128f beside the 20-byte sets did not fit the T3T1
// kernel's RAM.
//   What the length decides: a unit that a fault changed in the second pass
//   only is released if its digest happens to agree with the first pass's
//   in these bytes, 2^-64 a try at 8. A try is a fault injected into a
//   signature on the device, never a computation: the unit worth releasing
//   (a one-time key's second signature, another FORS secret) holds values
//   the attacker does not have, so its digest cannot be worked out ahead
//   and no fault or message chosen for it; and a miss is a refusal, which
//   the lockout counts (SLH_FAULT_LIMIT a boot). It is no collision search
//   either: the stored digest is one given value, not one of a pair to be
//   found. The same fault in both passes agrees at any length: the shuffles
//   and the delays are there for that, not the digest. Reviewed
//   independently (2026-12-23): no route found on which 8 bytes give more
//   than 2^-64 a try.
//   4 bytes is possible, and the range below takes it: a try is still a
//   fault on the device, and 2^-32 a try is one release in about 136 years
//   of nothing but faulted 128f signatures (a second each; 128s takes
//   seven). Not recommended: that is near 1% a year against one device
//   from single faults, where 8 bytes leave 2^-39; the lockout does not
//   close the gap, as it counts a boot's refusals and a reset starts it
//   again (the persistent count, SLH_FAULT_STORE, would: 10 tries a wipe);
//   and it saves only 4 more bytes an entry (220 B of the 1,760). No
//   production build compiles with fewer than 8.
//   32 keeps every byte (the signer before this switch).
// The digests that are not per unit (msg_sha, the signature recomputation's
// first) stay 32 bytes: 64 B a session, and the message is the caller's
// choice, where 8 bytes of a digest can be made to collide (2^32 work).
#ifndef SLH_UNIT_SHA_LEN
#define SLH_UNIT_SHA_LEN 8
#endif
#if SLH_UNIT_SHA_LEN < 4 || SLH_UNIT_SHA_LEN > 32
#error "SLH_UNIT_SHA_LEN: 4 to 32 bytes of each unit's SHA-256"
#endif
#if SLH_PRODUCTION && SLH_UNIT_SHA_LEN < 8
#error "production builds keep 8 bytes or more of each unit's SHA-256"
#endif

// Comparison hardening against a second fault that skips a computation or
// the comparison: poison, unit counts, the verdict as a word checked twice,
// release through an infective computation keyed with a per-signature nonce
// (Gierlichs, Schmidt, Tunstall 2012), copy check, release token, and a
// lockout after SLH_FAULT_LIMIT detected faults.
#ifndef SLH_FAULT_HARDENING
#define SLH_FAULT_HARDENING 1
#endif
// Its parts, each on with it; a build can leave one out:
//   SLH_HARDEN_INFECT   release through the infective computation (nonce)
//   SLH_HARDEN_COUNTS   unit counts and lengths folded into the verdict word
//   SLH_HARDEN_COPY     the released bytes hashed again after the copy
//   SLH_HARDEN_POISON   the buffer poisoned before the second computation
//   SLH_HARDEN_LOCKOUT  signing refused after SLH_FAULT_LIMIT detections
// The verdict as a word read twice and the release token are always on.
#ifndef SLH_HARDEN_INFECT
#define SLH_HARDEN_INFECT SLH_FAULT_HARDENING
#endif
#ifndef SLH_HARDEN_COUNTS
#define SLH_HARDEN_COUNTS SLH_FAULT_HARDENING
#endif
#ifndef SLH_HARDEN_COPY
#define SLH_HARDEN_COPY SLH_FAULT_HARDENING
#endif
#ifndef SLH_HARDEN_POISON
#define SLH_HARDEN_POISON SLH_FAULT_HARDENING
#endif
#ifndef SLH_HARDEN_LOCKOUT
#define SLH_HARDEN_LOCKOUT SLH_FAULT_HARDENING
#endif
#ifndef SLH_FAULT_LIMIT
#define SLH_FAULT_LIMIT 3
#endif
// The WOTS digits and the leaf positions decoded a second, different way,
// in the signer and in the verifier (digits_diff, positions_diff, in
// slh_sign.c); a difference refuses and counts. They are derived at a fixed
// point of each unit in both passes and again by the final verification, so
// a fault whose result depends only on its inputs (a skipped shift, a
// skipped store) repeats in all three and the comparisons agree; with this
// each of the three needs a second fault
// (docs/core/misc/slh-countermeasures/attacks.md). The WOTS+C digits come
// from a hash of the value, and its input was built once: an accepted
// encoding is hashed again from an input of its own and the digits compared
// with that one too (wotsc_enc; hardening.md H32). Cost: one more encoding
// hash a WOTS+C signature and verification.
#ifndef SLH_DECODE_TWICE
#define SLH_DECODE_TWICE 1
#endif
// The signer's final verification accepts a WOTS+C counter only as the
// first acceptable one of its key (hardening.md H23): every lower counter is
// hashed again and must be unacceptable by a second test, written apart
// from the search's (bit by bit, no digits: wotsc_reject_mask), and a
// counter past the search's limit is refused. The signer always takes the
// first acceptable counter. One fault on it in each pass (the passes then
// agree on a later counter, with other digits) had a key sign one root
// with two digit vectors, and that signature verifies: each chain whose
// digit grew gives a forger the steps between. With this, the scan must
// be faulted too: three faults. Only the signer's own check: slh_verify
// accepts any acceptable counter, as the specifications do. Cost: the
// search's hashes once more, in the last step (Bonsai about 4,100 a key,
// leanSPHINCS-160 about 2,000, three keys a signature).
#ifndef SLH_WOTSC_FIRST
#define SLH_WOTSC_FIRST 1
#endif
// The platform's memory-error flags read over each redundant signature
// (slh_memory_begin, slh_memory_errors: SRAM2's ECC on the STM32U5); an
// error refuses and counts. A double-bit laser flip that ECC detects but
// nothing reported went into the signature.
#ifndef SLH_MEMORY_CHECK
#define SLH_MEMORY_CHECK 1
#endif
// Every refusal of a started signing session counts toward the lockout,
// fail-closed. Each step first marks a detection pending, cleared only by
// a step that completes; a refusal counts it at once, and one whose count
// a fault skipped is counted by the next slh_sign_begin; an unfinished
// session counts at slh_sign_finish. No exemption: off, a mismatch the code
// can blame on the caller (a message changed between the passes, a wrong
// top cache) is not counted, and one more fault (fault simulation: 7% of
// single glitches, 14% of register bit flips) can make a detection look
// like it, a refusal the lockout never sees. On, it trusts the callers (the
// kernel, the coreapp) not to change the message or the top cache during a
// signature: that counts too. The top cache is checked against PK.root in
// slh_sign_begin (a wrong one refused there, not counted). +108 B (T3W1
// secmon, CI's default schemes), 8 B of RAM. Off by default: a decision
// for production (docs/core/misc/slh-countermeasures/lockout.md).
#ifndef SLH_COUNT_REFUSALS
#define SLH_COUNT_REFUSALS 0
#endif
// The detections kept across resets: every detection is counted in a
// persistent store (the Optiga's monotonic counter 0xE123 where the signer
// runs with it, slh_fault_store_optiga.c) before the refusal returns, and
// slh_sign_begin refuses once the store holds SLH_FAULT_LIMIT_PERSISTENT;
// a wipe resets it (storage_wiped_hook). Fails closed: a count the store
// cannot read, or a detection it could not count, refuses signing until
// the next wipe or reboot. The RAM limit (SLH_FAULT_LIMIT, per boot) stays.
// Off by default: a decision for production, with the counter's access
// conditions provisioned as the PIN counters' are.
#ifndef SLH_FAULT_STORE
#define SLH_FAULT_STORE 0
#endif
#ifndef SLH_FAULT_LIMIT_PERSISTENT
#define SLH_FAULT_LIMIT_PERSISTENT 10
#endif
#if SLH_FAULT_STORE && !SLH_HARDEN_LOCKOUT
#error "SLH_FAULT_STORE keeps the lockout's count (SLH_HARDEN_LOCKOUT)"
#endif
#if SLH_COUNT_REFUSALS && !SLH_HARDEN_LOCKOUT
// Counting is for the lockout: without it, there is nothing to count for.
#undef SLH_COUNT_REFUSALS
#define SLH_COUNT_REFUSALS 0
#endif

// Shuffling: a fresh random order every pass, so the same fault at the same
// moment lands on different work. After T. Prest and A. Thillard
// (PQShield), "Attacking and Protecting SLH-DSA against Fault Injections",
// IHP talk, Oct. 2024 (slides only:
// https://tprest.github.io/pdf/slides/fault-ihp-2024.pdf), who shuffle every
// independent operation; this is coarser: the FORS trees (modes that
// release a tree by its place) and the chains of each WOTS signature.
#ifndef SLH_SHUFFLE_FORS
#define SLH_SHUFFLE_FORS \
  (SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP && !SLH_WHOLE_PASS1_HASH)
#endif
// SLH_SHUFFLE_WOTS shuffles a WOTS signature signed whole: not in the
// per-step mode (each chain a part of its own, computed twice back to
// back, where the order would not move the second computation) nor the
// first pass of SLH_WHOLE_PASS1_HASH; random delays cover those
// (docs/core/misc/slh-countermeasures/shuffles.md).
#ifndef SLH_SHUFFLE_WOTS
#define SLH_SHUFFLE_WOTS 1
#endif
// The layer trees as signing builds them: the leaves in a random two-level
// order (the tree cut into 2^5 subtrees built in a random order, each the
// same way; every slot of the build then holds a uniformly random leaf, for
// 2^5 nodes per cut level instead of a whole level), and the chains of each
// leaf's WOTS key in a random cyclic order (a random start and a stride
// coprime to len, one RNG word per leaf). Keygen keeps the plain order.
#ifndef SLH_SHUFFLE_LEAVES
#define SLH_SHUFFLE_LEAVES 1
#endif
#ifndef SLH_SHUFFLE_CHAINS
#define SLH_SHUFFLE_CHAINS 1
#endif
#if SLH_SHUFFLE_FORS && (SLH_REDUNDANT_PER_STEP || SLH_WHOLE_PASS1_HASH)
#error "SLH_SHUFFLE_FORS needs a mode that releases FORS trees by place"
#endif
// Each FORS tree built as the layer trees are (hardening.md H30, gaps.md
// G32): cut into 2^5 subtrees built in a random order (each by the
// backend's FORS routine, so SHA-2 stays on the peripheral), then the five
// levels above them, each level's H calls in a random order and hashed
// again (SLH_TREE_RECHECK). A FORS tree was built bottom-up in index order,
// and SLH_SHUFFLE_FORS orders only the trees: the same fault at the same
// moment of both passes landed on the same node whenever they built the
// same tree there, 1 in k. Any node off the revealed leaf's own path then
// goes into the authentication path and the root alike, the passes agree,
// the final verification follows them and the bottom WOTS key signs a
// second FORS key: with an honest signature through the same bottom leaf
// the grafting route (practical for Bonsai, leanSPHINCS-160 and 128-24,
// whose hypertrees are small). Now the two passes must also build the same
// subtree at that moment: 1 in 32 k (128s: 1 in 448, Bonsai: 1 in 576), as
// rare as the same leaf of a layer tree, the misses counted; a wrong node
// in the five levels above takes four faults. Not for the sets that draw a
// tree's secrets from one sequential stream (leanSPHINCS-160: a subtree out
// of order would squeeze the stream from its start); they keep the
// sequential build and 1 in k.
//   Evaluated, not built: a third, independent build of each tree, its root
//   compared with the released opening's (three faults for any node, every
//   set). It costs one more FORS pass a signature, about 18% of Bonsai's
//   and 22% of leanSPHINCS-160's signing time with a cached top tree, while
//   a wrong leaf of a layer tree stays at two faults (2^-height an
//   attempt): it would raise one route above the rest.
// Cost: 31 more H calls and 57 draws a tree; no session state.
#ifndef SLH_SHUFFLE_SUBTREES
#define SLH_SHUFFLE_SUBTREES 1
#endif
// The shuffled tree build (tree_shuffled, slh_sign.c): the layer trees' and
// the FORS trees'.
#define SLH_SHUFFLED_BUILD (SLH_SHUFFLE_LEAVES || SLH_SHUFFLE_SUBTREES)
// Every inner node of a shuffled tree hashed a second time and compared
// (hardening.md H29, gaps.md G31): near a root a level has 16, 8, 4, 2 or 1
// parents, so its random order hides little, and the same H call skipped or
// wrong in both passes put the same wrong node into the authentication
// path and the root (1/4 an attempt one level below the root; both passes
// and the final verification agree, the layer above signs a foreign root).
// With it a wrong inner node takes two faults a pass, four in all; what the
// orders still decide is a wrong leaf, 2^-height an attempt. tree_shuffled
// says how. The same second hash for the two other last hashes of a root
// that sit at a fixed point: the FORS public key and each pruned level
// below the top layer (the root-hash route: the same skip in both passes
// and the verifier, three faults; five with this). Cost: 2^height - 1 H
// calls a layer tree and pass below the top layer (128s: 511 beside about
// 300,000; under 0.3% for every set), one compression of the FORS roots,
// one node of stack.
#ifndef SLH_TREE_RECHECK
#define SLH_TREE_RECHECK SLH_SHUFFLED_BUILD
#endif
#if SLH_TREE_RECHECK && !SLH_SHUFFLED_BUILD
#error \
    "SLH_TREE_RECHECK is the shuffled build's (SLH_SHUFFLE_LEAVES, SLH_SHUFFLE_SUBTREES)"
#endif

// Random delays, off by default: 0 .. 2^bits - 1 dummy F calls (random input,
// an address type FIPS 205 does not use) per WOTS leaf and every 16th FORS
// leaf, per unit, and between passes.
#ifndef SLH_RANDOM_DELAYS
#define SLH_RANDOM_DELAYS 0
#endif
#ifndef SLH_JITTER_LEAF_BITS
#define SLH_JITTER_LEAF_BITS 2
#endif
#ifndef SLH_JITTER_UNIT_BITS
#define SLH_JITTER_UNIT_BITS 8
#endif
#ifndef SLH_JITTER_PASS_BITS
#define SLH_JITTER_PASS_BITS 15  // up to about 50 ms
#endif

// The largest signature of the sets built (slh_sig_bytes). SHRINCS counts
// its indicator byte (1 + 5,776 B); 128f's is 17,088 B.
#define SLH_SIG_MAX_(a, b) ((a) > (b) ? (a) : (b))
#define SLH_MAX_SIG_BYTES_                                                 \
  SLH_SIG_MAX_(                                                            \
      SLH_SIG_MAX_(SLH_HAVE_128S ? 7856 : 0, SLH_HAVE_SHRINCS ? 5777 : 0), \
      SLH_SIG_MAX_(SLH_SIG_MAX_(SLH_HAVE_BONSAI ? 7812 : 0,                \
                                SLH_HAVE_LEANSPHINCS160 ? 6772 : 0),       \
                   SLH_HAVE_LEANSPHINCS128 ? 7740 : 0))
#define SLH_MAX_SIG_BYTES \
  SLH_SIG_MAX_(SLH_HAVE_128F ? 17088 : 0, SLH_MAX_SIG_BYTES_)
