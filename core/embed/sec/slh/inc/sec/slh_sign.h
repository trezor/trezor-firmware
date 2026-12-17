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

// SLH_MAX_D, SLH_MAX_K, SLH_MAX_TREE_H: slh_config.h, by profile.

typedef enum {
  SLH_FTS_FORS,  // k trees of 2^a leaves, one leaf each
  SLH_FTS_PORS,  // one tree of 2^a leaves, k distinct leaves, octopus path
} slh_fts_kind;

typedef struct {
  const char *name;
  uint8_t n;
  uint8_t d;
  uint8_t height[SLH_MAX_D];  // per layer, bottom (0) to top
  uint8_t live[SLH_MAX_D];    // kept height per layer; < height if pruned
  slh_wots_params wots;
  uint16_t wotsc_sum;  // 0: WOTS with checksum; else WOTS+C digit sum
  uint8_t wotsc_zero;  // WOTS+C: leading digest bits that must be zero
  uint8_t fts;         // slh_fts_kind
  uint8_t k;
  uint8_t a;
  uint8_t pors_nodes;    // PORS+FP: octopus nodes in the signature
  uint8_t sibling_root;  // bytes of a stand-in sibling root after R
  uint8_t sk_len;        // SK.seed and SK.prf bytes; 0: n
  uint8_t msg_mode;      // slh_msg_mode: R and message digest
} slh_params;

typedef enum {
  SLH_MSG_DEFAULT = 0,  // by hash family: FIPS 205 SHA-2 / SHAKE, else T
  SLH_MSG_EIP8504 = 1,  // EIP-8504 leanSPHINCS framing (Keccak-256)
} slh_msg_mode;

// The sets built depend on the profile (slh_config.h).
#if SLH_HAVE_128S
extern const slh_params slh_params_128s;  // FIPS 205 SLH-DSA-*-128s
#endif
#if SLH_HAVE_SHRINCS
extern const slh_params slh_params_shrincs;  // SHRINCS stateless fallback
#endif
#if SLH_HAVE_128F
extern const slh_params slh_params_128f;  // FIPS 205 SLH-DSA-*-128f
#endif
#if SLH_HAVE_BONSAI
extern const slh_params slh_params_bonsai;  // Bonsai regular (pruned) key
#endif
#if SLH_HAVE_LEAN
extern const slh_params slh_params_lean;  // leanSPHINCS standard profile
#endif
#if SLH_HAVE_SHRIMPS
extern const slh_params slh_params_shrimps;  // SHRIMPS compact instance
#endif
#if SLH_HAVE_EIP8504
// EIP-8504 leanSPHINCS (ethereum/EthLib c4474ed): the root key of
// E-SHRINCS. Keccak backends only (32-byte SK.seed); not in
// slh_params_all.
extern const slh_params slh_params_eip8504;
#endif
extern const slh_params *const slh_params_all[];
extern const size_t slh_params_count;

typedef struct {
  uint8_t sk_seed[SLH_MAX_N];
  uint8_t sk_prf[SLH_MAX_N];
  uint8_t pk_seed[SLH_MAX_N];
  uint8_t pk_root[SLH_MAX_N];
} slh_key;

// EIP-8504 key material from its 32-byte seed, as the seed argument of
// slh_keygen: SK.seed (the seed) || SK.prf = Keccak-256("leanSPHINCS" ||
// seed || 0x01) || PK.seed = Keccak-256("leanSPHINCS" || seed || 0x00)[:16].
#if SLH_HAVE_EIP8504
void slh_eip8504_seed(const uint8_t seed[32], uint8_t out[80]);
#endif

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

// seed is SK.seed || SK.prf || PK.seed (3n bytes). Fills top_cache when
// it is not NULL, so signing can skip rebuilding the top tree, as the
// Bonsai and leanSPHINCS signers keep it. False for an invalid parameter
// set (slh_params_valid), with the key zeroed.
bool slh_keygen(const slh_params *p, const slh_hash_vt *vt, slh_key *key,
                const uint8_t *seed, uint8_t *top_cache);

// opt_rand: n bytes (FIPS 205 uses PK.seed for deterministic signing).
// Returns the signature length, or 0 if grinding gave up.
size_t slh_sign(const slh_params *p, const slh_hash_vt *vt, const slh_key *key,
                const uint8_t *msg, size_t msg_len, const uint8_t *opt_rand,
                const uint8_t *top_cache, uint8_t *sig);

#if SLH_HAVE_STEPS
// Signing in steps, so a UI can show progress between them without
// callbacks. slh_sign_begin computes R and the digest (writing R to sig);
// each slh_sign_step signs FORS trees (one per step, or all k in the first
// step: slh_sign_steps) or one hypertree layer and builds its tree, writing
// its part of sig; slh_sign_finish returns the
// signature length (the same bytes as slh_sign) and zeroes the session.
// Progress: done of total, in hash units (a WOTS leaf counts its chain
// steps, a FORS leaf 2, a tree node 1), so it advances evenly in time.
// FORS sets only (not PORS+FP); checked signing as SLH_STEPS_REDUNDANT
// (below), no sub cache.
//
// The session holds the secret hash context and decides what the next
// step signs: keep it where the caller of the signer cannot change it
// (secmon's RAM), sig may be the caller's buffer (written, never read
// back). One session per signature; slh_sign_abort zeroes an unfinished
// one.
#define SLH_SIGN_MAX_DIGEST 96

// How the steps cut FORS. Its trees are 4 to 7% of the work (128f, 128s),
// a layer 30 to 35 times a tree: one point per tree gives progress inside
// FORS at the cost of k more screen updates.
// Flags. SLH_STEPS_REDUNDANT signs as SLH_SIGN_REDUNDANT in steps: the
// signature twice, the passes compared by their SHA-256, then verified in a
// last step; 2 (k + d) + 1 or 2 (1 + d) + 1 steps (needs SLH_HAVE_REDUNDANT;
// the last step compares, and verifies when SLH_HAVE_VERIFY).
// A failed comparison or verification zeroes the signature (step -1). sig
// must then be memory of the signer's world (SLH_MAX_SIG_BYTES): the
// unchecked passes are written there, and the caller of the signer gets a
// copy only after slh_sign_finish, so a faulty pass never leaves it.
typedef enum {
  SLH_STEPS_FORS_TREES = 0,  // a step per FORS tree, then per layer: k + d
  SLH_STEPS_FORS_ONCE = 1,   // all of FORS in one step, then layers: 1 + d
  SLH_STEPS_REDUNDANT = 2,
} slh_sign_steps;

typedef struct {
  const slh_params *p;
  slh_hash_ctx hc;
  uint8_t digest[SLH_SIGN_MAX_DIGEST];
  uint64_t tree[SLH_MAX_D];
  uint32_t leaf[SLH_MAX_D];
  uint8_t node[SLH_MAX_N];              // the root the next layer signs
  uint8_t roots[SLH_MAX_K][SLH_MAX_N];  // FORS roots so far
  const uint8_t *top_cache;
  uint8_t *sig;
  size_t off;  // bytes of sig written
  uint16_t step, steps;
  uint16_t fors_steps;  // steps FORS takes: k, or 1
  uint16_t pass_steps;  // steps of one signature: fors_steps + d
  bool redundant;       // SLH_STEPS_REDUNDANT
  uint8_t first[32];    // SHA-256 of the first pass's signature
  // SLH_STEPS_REDUNDANT: the second pass derives the message digest and
  // the positions again from R (in sig), the message and pk_root, so the
  // passes share none of them; the last step verifies against pk_root.
  uint8_t pk_root[SLH_MAX_N];
  const uint8_t *msg;  // the caller's message, until the session ends
  size_t msg_len;
  uint32_t done, total;  // progress, hash units
  bool active;
} slh_sign_session;

bool slh_sign_begin(slh_sign_session *s, const slh_params *p,
                    const slh_hash_vt *vt, const slh_key *key,
                    const uint8_t *msg, size_t msg_len, const uint8_t *opt_rand,
                    const uint8_t *top_cache, uint8_t *sig,
                    slh_sign_steps steps);

// 1: more steps, 0: the last one done, -1: no session or the step failed
// (the session is zeroed).
int slh_sign_step(slh_sign_session *s);

size_t slh_sign_finish(slh_sign_session *s);

void slh_sign_abort(slh_sign_session *s);

// Key generation in steps, for progress as above: slh_keygen_begin
// derives the key but PK.root; each slh_keygen_step computes a slice of
// the top layer's kept leaves into top_cache (required; 8 steps, fewer
// with fewer leaves), the last also hashing PK.root from them;
// slh_keygen_finish hands out the key (the same as slh_keygen's, the cache
// filled alike) and zeroes the session. Progress: done of total, hash
// units. The session holds the secret key: keep it in the signer's world.
typedef struct {
  const slh_params *p;
  slh_hash_ctx hc;
  slh_key key;
  uint8_t *top_cache;
  uint32_t next;  // the next leaf to compute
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
#endif  // SLH_HAVE_STEPS

// Cache of the layer below the top, indexed by the top-layer leaf a
// signature uses. That layer's tree under top leaf i and the top WOTS
// signature over its root never change, so a signer can store them and
// skip both on a later signature through the same top leaf. get returns
// true with pointers to a stored entry; after a miss, put receives the
// new entry, built in fill_leaves and fill_sig. A hit is checked before
// use: the stored signature must turn the root built from the stored
// leaves into the top-tree leaf, so a stale, corrupt or forged entry is
// refused (rejected is set and signing returns 0). Needs top_cache and at
// least two layers. Only SLH_SIGN_ROOTS signatures fill entries: their root
// below the top is built twice before it is signed, so a faulted root is
// never stored; other modes only use stored entries.
typedef struct {
  bool (*get)(void *ctx, uint32_t top_leaf, const uint8_t **leaves,
              const uint8_t **top_sig);
  void (*put)(void *ctx, uint32_t top_leaf, const uint8_t *leaves,
              const uint8_t *top_sig);
  void *ctx;
  uint8_t *fill_leaves;  // slh_sub_cache_leaves_bytes(p), or NULL: no fill
  uint8_t *fill_sig;     // slh_sub_cache_sig_bytes(p), or NULL: no fill
  bool hit;              // out: this signature used a stored entry
  bool rejected;         // out: a stored entry failed its check
} slh_sub_cache;

size_t slh_sub_cache_leaves_bytes(const slh_params *p);
size_t slh_sub_cache_sig_bytes(const slh_params *p);

// Fault protection. One fault while a lower tree is built makes a WOTS key
// sign a second root, and the faulty signature still verifies (Genet,
// TCHES 2023), so only redundancy stops that grafting attack.
typedef enum {
  SLH_SIGN_FAST,       // one pass, no check: slh_sign
  SLH_SIGN_VERIFIED,   // one pass, verified against PK.root before release
                       // (SLH_HAVE_VERIFY)
  SLH_SIGN_REDUNDANT,  // two passes compared, then verified when
                       // SLH_HAVE_VERIFY (SLH_HAVE_REDUNDANT)
  SLH_SIGN_ROOTS,      // every signed root built twice and compared, then
                       // verified: the top tree, signed by no one, once
} slh_sign_mode;

// slh_sign with the checks of mode. SLH_SIGN_REDUNDANT signs a second time
// with vt2 (NULL: vt again), SLH_SIGN_ROOTS builds each signed root a second
// time with vt2; vt2 must compute the same function as vt,
// e.g. sha2-hw-opt and sha2-hw, and compares the two signatures through
// their SHA-256 digests, so it needs no second signature buffer. Returns
// the signature length, or 0 with sig zeroed if signing or a check failed.
// sig must be memory of the signer's world (SLH_MAX_SIG_BYTES): the
// unchecked signature is written there first; release a copy afterwards.
size_t slh_sign_checked(const slh_params *p, const slh_hash_vt *vt,
                        const slh_hash_vt *vt2, slh_sign_mode mode,
                        const slh_key *key, const uint8_t *msg, size_t msg_len,
                        const uint8_t *opt_rand, const uint8_t *top_cache,
                        slh_sub_cache *sub, uint8_t *sig);

// USB while slh_keygen, slh_sign, slh_sign_checked and slh_verify run.
// SLH_USB_MASKED (the default): the USB interrupt is disabled in the NVIC
// for the whole computation and re-enabled afterwards if it was enabled;
// other interrupts stay on. Saves about 8% of the time on the Safe 7, but
// the host gets no USB service until the computation ends. SLH_USB_ON
// leaves it alone. Devices without the guard (host, emulator) ignore it.
typedef enum {
  SLH_USB_MASKED = 0,
  SLH_USB_ON = 1,
} slh_usb_policy;

void slh_set_usb_policy(slh_usb_policy policy);
slh_usb_policy slh_get_usb_policy(void);
// Whether the guard holds the USB interrupt masked right now.
bool slh_usb_quiet_active(void);

#if SLH_HAVE_VERIFY
bool slh_verify(const slh_params *p, const slh_hash_vt *vt,
                const uint8_t *pk_seed, const uint8_t *pk_root,
                const uint8_t *msg, size_t msg_len, const uint8_t *sig,
                size_t sig_len);
#endif
