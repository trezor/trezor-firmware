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

// One SPHINCS-family signer over the pluggable hash layer, with the
// structure as run-time parameters: per-layer tree heights with pruning,
// WOTS with a checksum or WOTS+C, FORS or PORS+FP.
//
// With the 128s parameters and the SHA-2 or SHAKE backend this is
// FIPS 205 SLH-DSA over the raw message (no context framing), byte for
// byte as the vendored sphincsplus. Every other combination is a cost
// model of the named scheme: same hypertree, one-time and few-time
// signatures, signature size and hash calls, but not its message framing,
// key derivation or pruned-root encoding, so its signatures do not verify
// under that scheme's own verifier.

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include <sec/slh_hash.h>

#include "sha2.h"

// SLH_MAX_D, SLH_MAX_K, SLH_MAX_TREE_H: slh_config.h, by profile.

typedef struct {
  const char *name;
  uint8_t n;
  uint8_t d;
  uint8_t height[SLH_MAX_D];  // per layer, bottom (0) to top
  uint8_t live[SLH_MAX_D];    // kept height per layer; < height if pruned
  slh_wots_params wots;
  uint16_t wotsc_sum;  // 0: WOTS with checksum; else WOTS+C digit sum
  uint8_t wotsc_zero;  // WOTS+C: leading digest bits that must be zero
  uint8_t k;           // FORS: k trees of 2^a leaves
  uint8_t a;
  uint8_t sk_len;    // SK.seed and SK.prf bytes; 0: n
  uint8_t msg_mode;  // slh_msg_mode: R and message digest
} slh_params;

typedef enum {
  SLH_MSG_DEFAULT = 0,  // by hash family: FIPS 205 SHA-2 / SHAKE, else T
  SLH_MSG_LEANSPHINCS128 =
      1,  // leanSPHINCS-128 (EIP-8504) framing (Keccak-256)
  // ZIP 274 Bonsai: the randomizer, digest, positions, digit hash and
  // derived siblings of the ZIP, on BLAKE2 whatever the backend; msg is M'
  // (slh_bonsai.c frames it); opt_rand is ignored, signing is deterministic.
  SLH_MSG_ZIP274 = 2,
  // leanSPHINCS-160 (EIP-8141; ethereum/lean-sphincs): FIPS 205's framing of M
  // under its context, R0 from SK.prf counted up until the top leaf is
  // kept, the digest Keccak-256 (Keccak backend with ADRSc).
  SLH_MSG_LEANSPHINCS160 = 3,
} slh_msg_mode;

// The sets built depend on the profile (slh_config.h).
#if SLH_HAVE_128S
extern const slh_params slh_params_128s;  // FIPS 205 SLH-DSA-*-128s
#endif
#if SLH_HAVE_128F
extern const slh_params slh_params_128f;  // FIPS 205 SLH-DSA-*-128f
#endif
#if SLH_HAVE_128_24
extern const slh_params slh_params_128_24;  // SP 800-230 SLH-DSA-*-128-24
#endif
#if SLH_HAVE_SHRINCS
extern const slh_params slh_params_shrincs;  // SHRINCS stateless fallback
#endif
#if SLH_HAVE_BONSAI
extern const slh_params slh_params_bonsai;  // Bonsai (ZIP 274) regular key
// Bonsai high-volume ("custody") key: every tree in full, 2^16 top leaves.
// Not in slh_params_all: its keygen builds 65,536 one-time keys.
extern const slh_params slh_params_bonsai_custody;
#endif
#if SLH_HAVE_LEANSPHINCS160
// leanSPHINCS-160 (EIP-8141; ethereum/lean-sphincs 27c690a), the standard
// profile: the top tree keeps 2^10 of its 2^20 leaves.
extern const slh_params slh_params_leansphincs160;
#endif
#if SLH_HAVE_SHA2HW_SETS
// The trees of Bonsai and of leanSPHINCS-160 on SHA-256 (benchmark builds).
extern const slh_params slh_params_bonsai_sha2hw;
extern const slh_params slh_params_leansphincs160_sha2hw;
#endif
#if SLH_HAVE_LEANSPHINCS128
// leanSPHINCS-128 (EIP-8504; ethereum/EthLib c4474ed): the root key of
// E-SHRINCS. Keccak backends only (32-byte SK.seed); not in
// slh_params_all.
extern const slh_params slh_params_leansphincs128;
#endif
extern const slh_params *const slh_params_all[];
extern const size_t slh_params_count;

// Signature limits. Every set but 128s and 128f is designed for a limited
// number of signatures per key. The limit holds over every copy of the key
// (each device restored from the same seed), and no verifier can enforce it:
//
//   slh_params_      limit per key                  source
//   128s             2^64 signatures                FIPS 205
//   128f             2^64 signatures                FIPS 205
//   128s, 128f on    2^64 signatures                the sets are FIPS 205's;
//   slh_hash_blake2s                                SLH-BLAKE2s-128s and -128f
//                                                   are Starknet L1's own
//                                                   construction, not FIPS 205
//   128_24           2^24 signatures ("strict")     SP 800-230 (draft)
//   shrincs          2^40 signatures                BIP 363, stateless path
//   bonsai           2^21 signatures                ZIP 274, regular key
//   bonsai_custody   2^28 signatures                ZIP 274, high-volume key
//   leansphincs160          130,687 signing requests       leanSPHINCS-160
//   (EIP-8141),
//                                                   standard profile
//   leansphincs128          2^30 signatures                leanSPHINCS (EthLib)
//
// (leanSPHINCS's automated profile, not built here: 33,981,680 requests.)
//
// What the specifications ask of the signer:
// - leanSPHINCS-160, EIP-8141: every request counts, repeats and requests that
//   return no signature included (130,687 is 36 requests a day for ten
//   years). Signers must track the total across all devices and rotate the
//   key before the limit.
// - ZIP 274: a signer MUST NOT exceed the budget, counted across all copies
//   of the key; one that could exceed the high-volume budget MUST count in
//   storage that survives restarts and restores. The budget is not a cliff:
//   a regular key at eight times its budget still holds about 141 bits.
// - SP 800-230: users must ensure that the limit is never exceeded during
//   the key's lifetime.
// - EthLib: the signer does not count its signatures, so the caller must.
//
// Not covered: this signer counts nothing. No signing request is recorded
// per key, none is refused at a limit, and a key restored from its seed (or
// held by a second device) has no record of what it has signed already.
//
// TODO: before a limited set signs outside the benchmark
// - a per-key counter in storage that survives power loss, advanced when a
//   request starts (slh_sign_begin) and not when a signature is released: a
//   refused or aborted request counts too;
// - refusal at the set's limit, and the remaining budget reported to the
//   caller, so the wallet can rotate the key in time;
// - a rule for a key whose count is unknown, restored from the seed or
//   shared by several devices: a fresh key per restore or per device, a
//   count the host supplies and the user confirms, or the budget split
//   between the copies.
typedef struct {
  uint8_t sk_seed[SLH_MAX_SK];
  uint8_t sk_prf[SLH_MAX_SK];
  uint8_t pk_seed[SLH_MAX_N];
  uint8_t pk_root[SLH_MAX_N];
  // The set and the backend's function family the key was made for
  // (slh_key_commit over slh_params_digest and slh_hash_vt.suite): keygen
  // writes it, slh_key_bind for a key put together from its parts; signing
  // refuses a set or a backend family that differs (hardening.md H24, H33).
  uint8_t set_digest[32];
} slh_key;

// A message as two parts hashed one after the other: a prefix (a scheme's
// framing, as BIP 363's 0 || len(ctx) || ctx || sf_root) and the caller's
// bytes, so that a message of any length is never copied to be framed.
// pre may be NULL when pre_len is 0.
typedef struct {
  const uint8_t *pre;
  size_t pre_len;
  const uint8_t *msg;
  size_t msg_len;
} slh_msgv;

// The parameter set as data (hardening.md H24): SHA-256 of a canonical
// encoding of every field but the name. A set is admissible when it is one
// of the sets this build has (the pointer) and its digest is that set's in
// the build's table of admissible sets (slh_params.c): 0, else nonzero;
// digest gets the set's digest either way.
void slh_params_digest(const slh_params *p, uint8_t digest[32]);
uint32_t slh_params_inadmissible(const slh_params *p, uint8_t digest[32]);
// The hash backend (hardening.md H33): 0 when vt is one of the tables this
// build has (by address) and names its function family, else nonzero.
uint32_t slh_backend_inadmissible(const slh_hash_vt *vt);
// What a key records (slh_key.set_digest): SHA-256 of a tag, the set's
// digest and the backend's function family (slh_hash_vt.suite), so that the
// key is bound to the functions it is signed with, not to one
// implementation of them.
void slh_key_commit(const uint8_t set_digest[32], uint32_t suite,
                    uint8_t out[32]);
// Binds a key put together from its parts (stored, from test vectors) to
// set p on backend vt: false, and the key's digest cleared, for a set or a
// backend not admissible.
bool slh_key_bind(const slh_params *p, const slh_hash_vt *vt, slh_key *key);

size_t slh_sig_bytes(const slh_params *p);
// Bytes of the top-layer cache: the 2^live leaves of the top tree.
size_t slh_top_cache_bytes(const slh_params *p);

// Whether the core implements parameter set p and its buffers hold it: n
// 16..SLH_MAX_N; 1..SLH_MAX_D layers of height 1..SLH_MAX_TREE_H with kept
// heights 1..height and at most 64 tree-index bits; WOTS with w = 8 or 16,
// at most 64 chains, the FIPS 205 chain count for plain WOTS, and for
// WOTS+C an encoding that fits n bytes and a reachable target sum; FORS or
// PORS+FP with k 1..SLH_MAX_K and a 1..SLH_MAX_TREE_H; a message digest of
// at most 96 bytes. Keygen, signing and verification refuse any other set
// instead of computing a wrong signature (a digit width other than 3 or 4
// bits, for example, would be silently wrong).
bool slh_params_valid(const slh_params *p);

// Whether backend vt computes set p as specified: within the backend's n
// and SK.seed length, ZIP 274 (Bonsai) on BLAKE2 alone and leanSPHINCS-128
// (leanSPHINCS) on Keccak-256 alone, the hashes they specify; those two
// backends compute no other set.
bool slh_backend_fits(const slh_params *p, const slh_hash_vt *vt);

// seed is SK.seed || SK.prf || PK.seed (2 sk_len + n bytes). Fills top_cache
// when it is not NULL, so signing can skip rebuilding the top tree, as the
// Bonsai and leanSPHINCS signers keep it. False for an invalid parameter
// set (slh_params_valid), with the key zeroed.
bool slh_keygen(const slh_params *p, const slh_hash_vt *vt, slh_key *key,
                const uint8_t *seed, uint8_t *top_cache);

// opt_rand: n bytes (FIPS 205 uses PK.seed for deterministic signing).
// Returns the signature length, or 0 if grinding gave up.
size_t slh_sign(const slh_params *p, const slh_hash_vt *vt, const slh_key *key,
                const uint8_t *msg, size_t msg_len, const uint8_t *opt_rand,
                const uint8_t *top_cache, uint8_t *sig);

// Signing in steps, so a UI can show progress between them without
// callbacks. slh_sign_begin computes R and the digest (writing R to sig);
// each slh_sign_step signs FORS trees (one per step, or all k in the first
// step: slh_sign_steps) or one hypertree layer and builds its tree, writing
// its part of sig; slh_sign_finish returns the
// signature length (the same bytes as slh_sign) and zeroes the session.
// Progress: done of total, in hash units (a WOTS leaf counts its chain
// steps, a FORS leaf 2, a tree node 1), so it advances evenly in time.
// Checked signing as SLH_STEPS_REDUNDANT (below). slh_sign and
// slh_sign_checked run the same steps in one call.
// Signing requests are not counted (Signature limits, above).
//
// The session holds the secret hash context and decides what the next
// step signs: keep it where the caller of the signer cannot change it
// (secmon's RAM), sig may be the caller's buffer. It is written, and read
// back once: with SLH_FINAL_VERIFY (the default per-root mode) the last
// step verifies the finished signature from sig, so sig must hold every
// byte written to it until then. One session per signature;
// slh_sign_abort zeroes an unfinished one.
// The largest message digest the build's limits allow: the few-time
// indices, the tree index and the bottom leaf index (FIPS 205 layout).
#define SLH_SIGN_MAX_DIGEST               \
  ((SLH_MAX_K * SLH_MAX_TREE_H + 7) / 8 + \
   (SLH_MAX_D * SLH_MAX_TREE_H + 7) / 8 + (SLH_MAX_TREE_H + 7) / 8)

// How the steps cut FORS. Its trees are 4 to 7% of the work (128f, 128s),
// a layer 30 to 35 times a tree: one point per tree gives progress inside
// FORS at the cost of k more screen updates.
// Flags. SLH_STEPS_REDUNDANT signs as SLH_SIGN_REDUNDANT in steps (needs
// SLH_HAVE_REDUNDANT), in one of two ways (SLH_REDUNDANT_PER_STEP):
//  - 0, the whole signature: twice, the passes compared by their SHA-256
//    and verified (SLH_HAVE_VERIFY) by the step that completes the second
//    pass; 2 (k + d) or 2 (1 + d) steps. sig must
//    be memory of the signer's world (SLH_MAX_SIG_BYTES): the unchecked
//    passes are written there, and the caller of the signer gets a copy
//    only after slh_sign_finish, so a faulty pass never leaves it.
//  - 1, per unit (a FORS tree, a layer): each part of it (a FORS tree's
//    secret leaf and path; a layer's WOTS+C counter, each WOTS chain value,
//    then its auth path) computed twice into the session's scratch
//    (SLH_SIGN_PART_MAX bytes), from two copies of the digest, FORS roots
//    and signed node, compared, and only then written to sig, which may be
//    the caller's buffer; k + d or 1 + d steps, each twice the work; no
//    verification.
// The default is neither: the per-root recomputation (SLH_WHOLE_UNIT_CHECK,
// slh_config.h), two passes of k + d or 1 + d steps each, every unit of the
// second compared with the first's digest before it is written to sig,
// which may be the caller's buffer; with SLH_FINAL_VERIFY (on by default)
// the step that completes the second pass verifies the finished signature,
// read back from sig, before the session may release it.
// A failed comparison or verification zeroes the signature (step -1).
typedef enum {
  SLH_STEPS_FORS_TREES = 0,  // a step per FORS tree, then per layer: k + d
  SLH_STEPS_FORS_ONCE = 1,   // all of FORS in one step, then layers: 1 + d
  SLH_STEPS_REDUNDANT = 2,
} slh_sign_steps;

// A bit per FORS tree: 32, or 64 in a build whose limit allows more trees
// (SLH-DSA-*-128f has 33).
#if SLH_MAX_K > 32
typedef uint64_t slh_fors_set;
#else
typedef uint32_t slh_fors_set;
#endif

// What one pass of a signature carries from step to step.
typedef struct {
  uint8_t digest[SLH_SIGN_MAX_DIGEST];  // the positions are read from it
  uint8_t node[SLH_MAX_N];              // the root the next layer signs
  uint8_t roots[SLH_MAX_K][SLH_MAX_N];  // FORS roots so far
  // The pass's next unit (FORS tree u < k, else layer u - k): the pass's
  // own count says what it computes, not the session's step, so one fault
  // on the step cannot make both passes repeat or skip a unit.
  uint16_t unit;
  // The FORS trees this pass computed (bit t: tree t), so a faulted order
  // can neither repeat a tree nor leave one out.
  slh_fors_set fors_done;
} slh_sign_pass;

// The largest part a redundant step stages: a FORS tree's secret leaf and
// auth path (also more than a layer's auth path, a chain value or the WOTS+C
// counter).
#define SLH_SIGN_PART_MAX ((SLH_MAX_TREE_H + 1) * SLH_MAX_N)

// The largest unit: a layer's WOTS+C counter, WOTS signature and auth path,
// or a FORS tree's secret leaf and auth path.
#define SLH_SIGN_UNIT_MAX                                    \
  (4 + (SLH_MAX_WOTS_LEN + SLH_MAX_TREE_H) * SLH_MAX_N >     \
           (SLH_MAX_TREE_H + 1) * SLH_MAX_N                  \
       ? 4 + (SLH_MAX_WOTS_LEN + SLH_MAX_TREE_H) * SLH_MAX_N \
       : (SLH_MAX_TREE_H + 1) * SLH_MAX_N)

#ifdef SLH_TEST_HOOKS
// Host tests: the parts where the two computations differed, both
// versions, so a test can tell a faulty part released from noise.
typedef struct {
  size_t off, len;
  uint8_t a[SLH_SIGN_PART_MAX], b[SLH_SIGN_PART_MAX];
} slh_test_part;
#define SLH_TEST_PARTS 16
extern slh_test_part slh_test_parts[SLH_TEST_PARTS];
extern uint32_t slh_test_nparts;
#endif

typedef struct {
  const slh_params *p;
  slh_hash_ctx hc;
  slh_sign_pass a;  // the pass (the first of two per unit, per step)
#if SLH_HAVE_REDUNDANT && SLH_REDUNDANT_PER_STEP
  slh_sign_pass b;  // the second, apart from the first
#endif
#if SLH_HAVE_REDUNDANT && (SLH_REDUNDANT_PER_STEP || SLH_WHOLE_PASS1_HASH)
  uint8_t scratch[SLH_SIGN_PART_MAX];  // a part, until compared or hashed
#endif
  const uint8_t *top_cache;
  uint8_t *sig;
  size_t off;  // bytes of sig written
  uint16_t step, steps;
  uint16_t fors_steps;  // steps FORS takes: k, or 1
  uint16_t pass_steps;  // steps of one signature: fors_steps + d
  bool redundant;       // SLH_STEPS_REDUNDANT
  // The same as words (fault hardening): a flipped bool or step count
  // cannot turn the checks off or skip the final comparison.
  uint32_t mode_w;     // REDUNDANT_W or SINGLE_W
  uint32_t checked_w;  // CHECKED_W once the final comparison passed
  uint32_t mem_err;    // memory errors in the operations so far
  // The top cache as begin found it (SHA-256), and whether the caller has
  // changed what it gave (the cache, the message, the released units): a
  // refusal then is no detection (hardening.md H6, H7), decided before the work
  // that could be faulted, never after a detection.
  uint8_t cache_sha[32];
  bool changed;
  uintptr_t p_inv;    // ~(uintptr_t)p, from the stored pointer
  uintptr_t vt_inv;   // ~(uintptr_t)hc.vt, the same
  uintptr_t sig_inv;  // ~(uintptr_t)sig
  // The key's set digest as begin copied it: the final check compares the
  // set it signed with, hashed again, against it (hardening.md H24).
  uint8_t set_digest[32];
  // The top layer's root must equal it before its auth path is released
  // (cached nodes are checked: ZIP 274, "Signing").
  uint8_t pk_root[SLH_MAX_N];
#if SLH_HAVE_VERIFY
  // The final verification's two words, held in the session (slh_steps.c,
  // verify_word): PK.root's fold, computed at begin, and the fold of the
  // root the verification computed, stored by the verification itself
  // (until then PK.root's complemented).
  uint32_t pk_fold;
  uint32_t vfold;
#endif
#if SLH_SHUFFLE_FORS
  uint8_t fors_perm[SLH_MAX_K];  // the pass's order of the FORS trees
#endif
#if SLH_HAVE_REDUNDANT && SLH_HARDEN_INFECT
  // Fresh from the RNG per signature, in every infection mask and
  // keystream, never released: no mask repeats across signatures, so two
  // releases cannot cancel one.
  uint8_t nonce[32];
#endif
#if SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP
  uint8_t first[32];    // SHA-256 of the first pass's signature
  uint8_t msg_sha[32];  // SHA-256 of the message, to tell it changed
  // SLH_STEPS_REDUNDANT: the second pass derives the message digest and
  // the positions again from R (in sig), the message and pk_root, so the
  // passes share none of them; the signature recomputation's last step
  // verifies against pk_root (the per-root recomputation verifies nothing
  // at the end: only the top layer's root is compared with pk_root).
  slh_msgv mv;  // the caller's message and prefix, until the session ends
#if SLH_WHOLE_PASS1_HASH
  SHA256_CTX run;  // the first pass: R and its parts so far
#endif
#if SLH_WHOLE_UNIT_CHECK
  // The first pass, per unit: the first bytes of its SHA-256 (slh_config.h
  // says why not all of them).
  uint8_t unit_sha[SLH_MAX_K + SLH_MAX_D][SLH_UNIT_SHA_LEN];
  uint8_t unit_buf[SLH_SIGN_UNIT_MAX];  // a unit, until compared
  uint8_t r[SLH_MAX_N];  // R, kept: the caller's buffer is theirs
#endif
#if SLH_R_TWICE
  // R derived again in pass 2 (slh_config.h): what it takes, the candidate
  // pass 1 found (grinding), and the difference, 0 when they agree.
  uint8_t r_sk_prf[SLH_MAX_SK];
  uint8_t r_opt[SLH_MAX_N];
  uint32_t r_cand;
  uint32_t r_diff;
#endif
#if SLH_MASK_OUTPUT
  // The masked release (slh_config.h): K, from the RNG, SK.prf and a count;
  // K_m = SHA-256(K || PK.root), the keystream every byte written to sig is
  // XORed with; the root the final verification computed, whose key
  // unmasks the release.
  uint8_t mask_base[32];
  uint8_t mask_key[32];
  uint8_t vroot[SLH_MAX_N];
  // The release key's error word, as the final check saw it (REL_UNSET
  // until then).
  uint32_t rel_e;
#endif
#endif
  uint32_t done, total;  // progress, hash units
  bool active;
} slh_sign_session;

bool slh_sign_begin(slh_sign_session *s, const slh_params *p,
                    const slh_hash_vt *vt, const slh_key *key,
                    const uint8_t *msg, size_t msg_len, const uint8_t *opt_rand,
                    const uint8_t *top_cache, uint8_t *sig,
                    slh_sign_steps steps);
// The same with the message as a prefix and the caller's bytes (slh_msgv):
// both stay the caller's, unchanged, until the session ends.
bool slh_sign_begin_pre(slh_sign_session *s, const slh_params *p,
                        const slh_hash_vt *vt, const slh_key *key,
                        const uint8_t *pre, size_t pre_len, const uint8_t *msg,
                        size_t msg_len, const uint8_t *opt_rand,
                        const uint8_t *top_cache, uint8_t *sig,
                        slh_sign_steps steps);

// 1: more steps, 0: the last one done, -1: no session or the step failed
// (the session is zeroed).
int slh_sign_step(slh_sign_session *s);

size_t slh_sign_finish(slh_sign_session *s);

// Faults the redundant computation detected since boot. At SLH_FAULT_LIMIT
// (SLH_HARDEN_LOCKOUT) signing is refused: slh_sign_begin returns false.
// slh_fault_detected, weak, is called with the new count on every
// detection: the firmware can persist it across reboots and lock or wipe
// (a count kept only in RAM restarts at every reset).
uint32_t slh_fault_count(void);
void slh_fault_detected(uint32_t count);
// The other signer in the image (the Rust one, sec/src/slh_rust.rs) counts
// its detections here too, so one count in RAM and one persistent store
// lock both (hardening.md H8): slh_fault_note adds a detection (and persists
// it, slh_fault_detected); slh_fault_detections is the count without a
// pending refusal.
void slh_fault_note(void);
uint32_t slh_fault_detections(void);
// SLH_FAULT_STORE's pending marker (weak: none; slh_fault_store_optiga.c):
// slh_fault_store_begin before a signature computes anything (false: the
// store refuses, signing refused), slh_fault_store_end when it ends, however
// it ends; a marker found set at the next begin counts (hardening.md H9).
bool slh_fault_store_begin(void);
void slh_fault_store_end(void);
// Memory errors during a signature (weak: none). Each operation of a
// session (slh_sign_begin, every slh_sign_step) is a window:
// slh_memory_begin opens it, slh_memory_end closes it and returns what it
// saw, which the session keeps; the final check (a redundant session) reads
// the session's and the current window's (slh_memory_errors) twice, into
// its verdict and into the release token, and anything but 0 refuses the
// signature and counts a fault. On the STM32U5: SRAM2's ECC flags
// (stm32u5/slh_memory_ecc.c).
void slh_memory_begin(void);
uint32_t slh_memory_errors(void);
uint32_t slh_memory_end(void);
// SLH_FAULT_STORE: the detections the persistent store holds (weak, 0 by
// default; the Optiga counter's value where the signer runs with one;
// UINT32_MAX when it cannot be read). slh_sign_begin refuses at
// SLH_FAULT_LIMIT_PERSISTENT.
uint32_t slh_fault_persisted(void);
// Host tests only.
void slh_fault_reset(void);

void slh_sign_abort(slh_sign_session *s);

// Points the session's output at the caller's buffer as given for this
// step (single, per-step and per-unit modes, whose output is the
// caller's). Refused (false) for a whole-signature redundant session,
// which writes only to the signer's own buffer. The buffer is the whole
// signature, the same bytes every step (at whatever address the caller
// passes it): nothing is copied over, and with SLH_FINAL_VERIFY the last
// step reads the finished signature back from it, so a buffer that lost
// what earlier steps wrote gets the signature refused.
bool slh_sign_set_output(slh_sign_session *s, uint8_t *sig);

// Key generation in steps, for progress as above: slh_keygen_begin
// derives the key but PK.root; each slh_keygen_step computes a slice of
// the top layer's kept leaves into top_cache (required, written only; 8
// steps, fewer with fewer leaves), folding them into PK.root in the
// session as they come, so a cache the caller changes cannot choose it;
// slh_keygen_finish hands out the key (the same as slh_keygen's, the cache
// filled alike) and zeroes the session. Progress: done of total, hash
// units. The session holds the secret key: keep it in the signer's world.
typedef struct {
  const slh_params *p;
  slh_hash_ctx hc;
  slh_key key;
  uint8_t *top_cache;
  uint32_t next;  // the next leaf to compute
  // Treehash of the leaves so far: nodes waiting for a sibling, and their
  // heights (at most one per height).
  uint8_t th[SLH_MAX_TREE_H + 1][SLH_MAX_N];
  uint8_t th_h[SLH_MAX_TREE_H + 1];
  uint8_t th_sp;
  uint16_t step, steps;
  uint32_t done, total;  // progress, hash units
  bool active;
} slh_keygen_session;

bool slh_keygen_begin(slh_keygen_session *s, const slh_params *p,
                      const slh_hash_vt *vt, const uint8_t *seed,
                      uint8_t *top_cache);

// 1: more steps, 0: the last one done, -1: no session.
int slh_keygen_step(slh_keygen_session *s);

// The key once every step is done (true); the session is zeroed.
bool slh_keygen_finish(slh_keygen_session *s, slh_key *key);

void slh_keygen_abort(slh_keygen_session *s);

// Fault protection. One fault while a lower tree is built makes a WOTS key
// sign a second root, and the faulty signature still verifies (Genet,
// TCHES 2023), so only redundancy stops that grafting attack. BIP 363
// (Security, Computation Faults) makes it a MUST where faults are a
// concern: SLH_SIGN_REDUNDANT is the default (0) and the mode to ship;
// the others are for benchmarks.
typedef enum {
  SLH_SIGN_REDUNDANT,  // two passes compared (SLH_HAVE_REDUNDANT); the
                       // signature recomputation (SLH_REDUNDANCY_SIGNATURE)
                       // then verifies when SLH_HAVE_VERIFY, the default
                       // per-root recomputation does not
  SLH_SIGN_VERIFIED,   // one pass, verified against PK.root before release
                       // (SLH_HAVE_VERIFY); not a fault countermeasure
  SLH_SIGN_FAST,       // one pass, no check: slh_sign
} slh_sign_mode;

// slh_sign with the checks of mode. SLH_SIGN_REDUNDANT is the stepped
// SLH_STEPS_REDUNDANT in one call: the passes are compared through their
// SHA-256 digests, so it needs no second signature buffer. Returns the
// signature length, or 0 with sig zeroed if signing or a check failed.
// For SLH_SIGN_REDUNDANT, without SLH_REDUNDANT_PER_STEP, and
// SLH_SIGN_VERIFIED, sig must be memory of the signer's world
// (SLH_MAX_SIG_BYTES): the unchecked signature is written there first;
// release a copy afterwards. With it, SLH_SIGN_REDUNDANT writes only
// checked bytes to sig.
size_t slh_sign_checked(const slh_params *p, const slh_hash_vt *vt,
                        slh_sign_mode mode, const slh_key *key,
                        const uint8_t *msg, size_t msg_len,
                        const uint8_t *opt_rand, const uint8_t *top_cache,
                        uint8_t *sig);
size_t slh_sign_checked_pre(const slh_params *p, const slh_hash_vt *vt,
                            slh_sign_mode mode, const slh_key *key,
                            const uint8_t *pre, size_t pre_len,
                            const uint8_t *msg, size_t msg_len,
                            const uint8_t *opt_rand, const uint8_t *top_cache,
                            uint8_t *sig);

#if SLH_HAVE_VERIFY
bool slh_verify(const slh_params *p, const slh_hash_vt *vt,
                const uint8_t *pk_seed, const uint8_t *pk_root,
                const uint8_t *msg, size_t msg_len, const uint8_t *sig,
                size_t sig_len);
bool slh_verify_pre(const slh_params *p, const slh_hash_vt *vt,
                    const uint8_t *pk_seed, const uint8_t *pk_root,
                    const uint8_t *pre, size_t pre_len, const uint8_t *msg,
                    size_t msg_len, const uint8_t *sig, size_t sig_len);
#endif
