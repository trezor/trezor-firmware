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

// Pluggable tweakable hash for the SPHINCS family (SLH-DSA, SHRINCS,
// SHRIMPS, Bonsai). The core above this layer never names a hash function.
//
// Every hot hash in these schemes is Hash(PK.seed || ADRS || data). The
// backend owns that framing, including the ADRS byte layout and any
// precomputation over PK.seed:
//
//   thash   F, H and PRF: short input, one call, no state kept by the caller
//   t_*     T_len and T_k: streamed, so the caller never buffers all chain
//           ends or FORS roots; may use another primitive than thash
//           (SHA-512 in FIPS 205 categories 3/5, BLAKE2b in Bonsai)
//
// H_msg and PRF_msg run once per signature and differ per scheme, so they
// live in the scheme layer, not here.

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

// Limits (SLH_MAX_N, ...) and the backends of the build's profile.
#include <sec/slh_config.h>

// Crypto code builds with -ftrivial-auto-var-init=zero, which zeroes every
// local with an out-of-line memset. Only for buffers fully written before
// they are read.
#if defined(__clang__) || (defined(__GNUC__) && __GNUC__ >= 12)
#define SLH_UNINIT __attribute__((uninitialized))
#else
#define SLH_UNINIT
#endif

// Backends compiled in. Each one enlarges the stream union below only if
// enabled, so a single-backend build pays only for its own state.
#ifndef SLH_HASH_SHA2_HW
#define SLH_HASH_SHA2_HW 0
#endif
// The software SHA-2 backends, sha2 and sha2-opt (bench/slh_bench_sha2.c),
// are benchmark code, and only where SHA-2 has no hardware: a build with
// the HASH backend never has them, whatever it asks for (the host tests'
// mock keeps them as the reference).
#if SLH_HASH_SHA2_HW && !defined(SLH_HW_MOCK)
#undef SLH_HASH_SHA2
#define SLH_HASH_SHA2 0
#undef SLH_HASH_SHA2_OPT
#define SLH_HASH_SHA2_OPT 0
#endif
#ifndef SLH_HASH_SHA2
#define SLH_HASH_SHA2 1
#endif
#ifndef SLH_HASH_KECCAK
#define SLH_HASH_KECCAK 1
#endif
#ifndef SLH_HASH_BLAKE2
#define SLH_HASH_BLAKE2 1
#endif
// sha2-hw-ctx-exact, for benchmarks: built with the HASH backends unless
// SLH_HW_CTX_EXACT = 0.
// The backends the benchmark tables (and so a benchmark build) contain;
// each 0 leaves one out: SLH_HASH_SHA2_OPT software sha2-opt,
// SLH_HW_SEED_REPLAY sha2-hw-seed-replay-236c, SLH_HW_CTX sha2-hw-ctx (and
// sha2-hw-ctx-exact). A build without the benchmarks links only what its
// callers pass.
#ifndef SLH_HASH_SHA2_OPT
#define SLH_HASH_SHA2_OPT SLH_HASH_SHA2
#endif
#ifndef SLH_HW_SEED_REPLAY
#define SLH_HW_SEED_REPLAY SLH_HASH_SHA2_HW
#endif
#ifndef SLH_HW_CTX
#define SLH_HW_CTX SLH_HASH_SHA2_HW
#endif
#ifndef SLH_HW_CTX_EXACT
#define SLH_HW_CTX_EXACT SLH_HW_CTX
#endif

// ADRS in the backend's byte layout, so setting a field is one store and
// hashing it is one copy. FIPS 205 defines both layouts.
//   compressed, 22 B (SHA-2, Bonsai): layer 1 | tree 8 | type 1 | w1 w2 w3 4
//   full, 32 B (SHAKE, Keccak):       layer 4 | tree 12 | type 4 | w1 w2 w3 4
#define SLH_ADRS_COMPRESSED 22
#define SLH_ADRS_FULL 32

typedef struct {
  uint8_t b[SLH_ADRS_FULL];
  uint8_t len;  // SLH_ADRS_COMPRESSED or SLH_ADRS_FULL
} slh_adrs;

// FIPS 205 address types. Bonsai uses the same numbering.
enum {
  SLH_ADRS_WOTS_HASH = 0,
  SLH_ADRS_WOTS_PK = 1,
  SLH_ADRS_TREE = 2,
  SLH_ADRS_FORS_TREE = 3,
  SLH_ADRS_FORS_ROOTS = 4,
  SLH_ADRS_WOTS_PRF = 5,
  SLH_ADRS_FORS_PRF = 6,
};

void slh_adrs_init(slh_adrs *a, uint8_t layout);
void slh_adrs_set_layer(slh_adrs *a, uint32_t layer);
void slh_adrs_set_tree(slh_adrs *a, uint64_t tree);
void slh_adrs_set_type(slh_adrs *a, uint32_t type);  // also clears w1..w3
// w1 = key pair, w2 = chain / tree height, w3 = hash / tree index
void slh_adrs_set_word(slh_adrs *a, unsigned word, uint32_t value);

typedef struct slh_hash_vt slh_hash_vt;

// Per-key hash context: seeds plus what the backend precomputes from
// PK.seed. Lives for the whole operation; not on the hot path's stack.
typedef struct {
  const slh_hash_vt *vt;
  uint8_t n;
  uint8_t pk_seed[SLH_MAX_N];
  uint8_t sk_seed[SLH_MAX_N];
  uint8_t sk_len;  // bytes of SK.seed that PRF takes: n, or 32 (EIP-8504)
  union {
    uint32_t sha256[8];  // SHA-256 state after the padded seed block
    struct {
      uint32_t s[8];  // BLAKE2s-256 state after the seed block
      uint64_t b[8];  // BLAKE2b-512 state after the seed block
    } blake2;
    struct {
      uint32_t hw_block[16];  // seed block, ready for the HASH data register
      uint32_t hw_ctx[22];    // HASH context after it (sha2-hw-ctx)
      bool hw_ctx_ok;         // hw_ctx passed its known-answer check
      bool hw_ctx_exact;      // a context per first ADRS word instead
                              // (sha2-hw-ctx-exact); hw_ctx[0] numbers the key
    };
  } pre;
} slh_hash_ctx;

// Per-primitive states, also used on the stack by thash, so F and H never
// pay for the largest enabled backend's stream.
typedef struct {
  uint32_t h[8];
  uint32_t len;  // bytes absorbed after the starting state
  uint32_t pre;  // bytes the starting state stands for: 64 (seed block) or 0
  uint8_t buf[64];
} slh_sha256_state;  // 104 B

typedef struct {
  uint64_t s[25];
  uint32_t pos;      // byte position in the current rate block
  uint8_t pad;       // 0x1f SHAKE, 0x01 Keccak
} slh_keccak_state;  // 208 B, absorbed in place

#if SLH_HASH_BLAKE2
#include "blake2b.h"
// trezor-crypto's state, which buffers the last block for the final flag.
typedef blake2b_state slh_blake2b_state;  // 248 B
#endif

typedef struct {
  uint32_t csr[38];  // suspended HASH peripheral context
  uint8_t buf[64];   // data not yet written to the peripheral
  uint8_t pending;   // bytes in buf
  bool started;      // the seed block has been written
} slh_hw_state;      // 220 B

// State of one streamed T hash. Sized by the largest enabled backend.
typedef struct {
  const slh_hash_ctx *hc;
  union {
#if SLH_HASH_SHA2
    slh_sha256_state sha256;
#endif
#if SLH_HASH_KECCAK
    slh_keccak_state keccak;
#endif
#if SLH_HASH_BLAKE2
    slh_blake2b_state blake2b;
#endif
#if SLH_HASH_SHA2_HW
    slh_hw_state hw;
#endif
  } u;
} slh_stream;

typedef struct {
  uint8_t len;  // chains: 35 for SLH-DSA-128s, 53 for Bonsai
#if SLH_WOTS_W256
  uint16_t w;  // Winternitz parameter: 4, 8, 16 or 256
#else
  uint8_t w;  // Winternitz parameter: 4, 8 or 16 (16 for SLH-DSA)
#endif
  uint8_t bulk;  // secrets from one stream per key and FORS tree, if the
                 // backend has prf_begin (leanSPHINCS)
} slh_wots_params;

// What a tree build hands out besides the root: the authentication path
// of one leaf, and the Octopus nodes of PORS+FP, given per level as the
// indices to copy out, in signature order (oct_first has height + 1
// entries; oct_next, height entries starting at oct_first, advances).
typedef struct {
  uint8_t *auth;  // NULL: none
  uint32_t auth_leaf;
  uint8_t *oct_out;  // NULL: none
  const uint32_t *oct_node;
  const uint16_t *oct_first;
  uint16_t *oct_next;
  // Bulk secrets (FORS of leanSPHINCS): the secret of auth_leaf, which the
  // signature carries and only the tree build sees. NULL: not wanted.
  uint8_t *sk_out;
} slh_tree_out;

// How a backend hashes messages (H_msg, PRF_msg): FIPS 205 SHA-2 or SHAKE,
// else with its own T. Read from the table, so the signer refers to no
// backend and a build links only the backends its callers use.
enum {
  SLH_MSG_FAMILY_T = 0,
  SLH_MSG_FAMILY_SHA2 = 1,
  SLH_MSG_FAMILY_SHAKE = 2,
};

struct slh_hash_vt {
  const char *name;
  uint8_t adrs_layout;
  uint8_t msg_family;  // SLH_MSG_FAMILY_*
  // Precompute from hc->pk_seed. Called once per key.
  void (*seed)(slh_hash_ctx *hc);
  // out = Hash(PK.seed || ADRS || in)[:n]; inlen <= 2n.
  void (*thash)(const slh_hash_ctx *hc, uint8_t *out, const slh_adrs *adrs,
                const uint8_t *in, size_t inlen);
  // T over PK.seed || ADRS || data, absorbed in pieces.
  void (*t_begin)(slh_stream *st, const slh_hash_ctx *hc, const slh_adrs *adrs);
  void (*t_absorb)(slh_stream *st, const uint8_t *in, size_t inlen);
  void (*t_finish)(slh_stream *st, uint8_t *out);
  // Optional: out = F applied `steps` times to in, with hash addresses
  // start .. start + steps - 1 in w3; adrs holds the rest (type, key pair,
  // chain). WOTS chains are ~86% of all hash calls in SLH-DSA signing, so a
  // backend whose per-call cost is mostly setup (the HASH peripheral) keeps
  // the whole loop. NULL: the core loops over thash.
  void (*chain)(const slh_hash_ctx *hc, uint8_t *out, const uint8_t *in,
                const slh_adrs *adrs, uint32_t start, uint32_t steps);
  // Optional: a whole WOTS key of (layer, tree, keypair) as an XMSS leaf:
  // len chains of w - 1 steps from PRF secrets, compressed by T_len. A
  // backend whose cost is per call keeps the chain values in registers and
  // runs T_len as one pass. NULL: the core's slh_wots_leaf_generic.
  void (*wots_leaf)(const slh_hash_ctx *hc, uint8_t *out,
                    const slh_wots_params *p, uint32_t layer, uint64_t tree,
                    uint32_t keypair);
  // Optional: the FORS leaf at idx, F(PRF(SK.seed)). prf and leaf hold the
  // FORS_PRF and FORS_TREE addresses with layer, tree and key pair set; the
  // slot sets their tree index. NULL: two thash calls.
  void (*fors_leaf)(const slh_hash_ctx *hc, uint8_t *out, slh_adrs *prf,
                    slh_adrs *leaf, uint32_t idx);
  // Optional: a whole FORS or PORS+FP tree of 2^height leaves
  // F(PRF(SK.seed)) at indices offset .., built as the core's treehash
  // builds it: the root, and the nodes `out` asks for. prf and node hold
  // the FORS_PRF and FORS_TREE addresses with layer, tree and key pair.
  // With bulk, the secrets come from one prf_begin stream per tree
  // (word 3 = offset), in leaf order. Returns false if it cannot (the core
  // then builds the tree).
  bool (*fors_tree)(const slh_hash_ctx *hc, uint8_t *root, unsigned height,
                    uint32_t offset, const slh_adrs *prf, const slh_adrs *node,
                    const slh_tree_out *out, bool bulk);
  // Optional: secrets in bulk, as leanSPHINCS derives them. prf_begin
  // starts one SHAKE256 stream over PK.seed || ADRS || SK.seed; prf_next
  // squeezes the next n bytes. Used only by parameter sets that ask for it
  // (slh_wots_params.bulk); NULL: one PRF call per secret.
  void (*prf_begin)(slh_stream *st, const slh_hash_ctx *hc,
                    const slh_adrs *adrs);
  void (*prf_next)(slh_stream *st, uint8_t *out);
  // Benchmarks: the core builds this backend's Merkle trees (XMSS, FORS,
  // PORS+FP) with its streamlined treehash (no profile hooks, address
  // words patched in place, Octopus nodes from a list made once). The
  // plain backends keep the original treehash, for comparison.
  bool opt_tree;
  // PRF takes an SK.seed longer than n (hc->sk_len) on every path; the
  // others are refused for keygen and signing of such a parameter set.
  bool long_sk;
};

// Keccak-f[1600] permutations run by the Keccak backends, for comparing
// with permutation-count cost models.
extern uint32_t slh_keccak_permutations;
#if SLH_HASH_KECCAK
// The Keccak-f[1600] of the SHAKE and Keccak backends (trezor-crypto's, or
// the vendored Thumb-2 one with SLH_KECCAK_ETH), also for the message
// hashes in slh_sign.c, so one permutation serves all of SLH-DSA-SHAKE.
void slh_keccak_f1600(uint64_t s[25]);
#endif

// Other primitive calls, for cost models. [0]: SHA-256 compressions in
// software, digests on the HASH peripheral. [1]: on the HASH peripheral,
// data blocks beyond the two (seed block, data block) of an F. [2]:
// HASH-peripheral digests whose pk_seed || data would fit one block
// unpadded.
extern uint32_t slh_prim_calls[3];

// FIPS 205 SLH-DSA-SHA2 category 1 (n = 16): SHA-256 everywhere.
extern const slh_hash_vt slh_hash_sha2;
// The same with the chain, WOTS-key and FORS-leaf slots filled: one
// compression per F or PRF from a block built once per chain. Same outputs.
extern const slh_hash_vt slh_hash_sha2_opt;
// FIPS 205 SLH-DSA-SHAKE: SHAKE256 everywhere.
extern const slh_hash_vt slh_hash_shake;
// SHAKE layout with Keccak-256 (0x01 padding), output truncated to n.
// Placeholder for an Ethereum-oriented variant until a spec is chosen.
extern const slh_hash_vt slh_hash_keccak;
#if SLH_HASH_BLAKE2
// Bonsai (ZIP 274): BLAKE2s-256 for F/H/PRF, BLAKE2b-512 for T, both from
// a midstate over the padded PK.seed block.
extern const slh_hash_vt slh_hash_blake2;
#endif
#if SLH_HASH_SHA2_HW
#if SLH_HW_STEPS
// SHA-2 category 1 on the STM32U5 HASH peripheral. Secure mode only.
extern const slh_hash_vt slh_hash_sha2_hw;
// The same backend with the wots_leaf and fors_leaf slots filled.
extern const slh_hash_vt slh_hash_sha2_hw_opt;
// sha2-hw-opt with the core's streamlined treehash.
extern const slh_hash_vt slh_hash_sha2_hw_opt2;
// sha2-hw-opt2 with the fors_tree slot: FORS and PORS+FP trees inside the
// driver.
extern const slh_hash_vt slh_hash_sha2_hw_opt3;
// sha2-hw-opt3 with the WOTS chain steps in assembly.
extern const slh_hash_vt slh_hash_sha2_hw_opt4;
#endif  // SLH_HW_STEPS
// sha2-hw-opt4 with the FORS / PORS+FP leaves and nodes in assembly too:
// the seed block re-sent before every digest, the HASH backend to use.
// 236c: an F takes 236 cycles on a Safe 7 (silicon 0x10016476).
extern const slh_hash_vt slh_hash_sha2_hw_seed_replay_236c;
// sha2-hw-seed-replay-236c with its assembly digests resumed from a saved
// HASH context instead of the re-sent seed block; FIPS 205 output.
extern const slh_hash_vt slh_hash_sha2_hw_ctx;
#if SLH_HW_CTX_EXACT
// sha2-hw-ctx with a context captured for each first ADRS word, so the
// registers go back exactly as they were read.
extern const slh_hash_vt slh_hash_sha2_hw_ctx_exact;
#endif
#endif

void slh_hash_init(slh_hash_ctx *hc, const slh_hash_vt *vt, uint8_t n,
                   const uint8_t *pk_seed, const uint8_t *sk_seed);

// SK.seed of len bytes (> n where a parameter set says so).
void slh_hash_set_sk(slh_hash_ctx *hc, const uint8_t *sk_seed, uint8_t len);

// Direct dispatch when only one backend is built, so the compiler can
// inline it; otherwise one indirect call per hash.
#ifdef SLH_HASH_ONLY
#define SLH_VT(hc) (&SLH_HASH_ONLY)
#else
#define SLH_VT(hc) ((hc)->vt)
#endif

static inline void slh_thash(const slh_hash_ctx *hc, uint8_t *out,
                             const slh_adrs *adrs, const uint8_t *in,
                             size_t inlen) {
  SLH_VT(hc)->thash(hc, out, adrs, in, inlen);
}

// PRF(PK.seed, SK.seed, ADRS) has the same shape as F in every variant.
static inline void slh_prf(const slh_hash_ctx *hc, uint8_t *out,
                           const slh_adrs *adrs) {
  SLH_VT(hc)->thash(hc, out, adrs, hc->sk_seed, hc->sk_len);
}

static inline void slh_t_begin(slh_stream *st, const slh_hash_ctx *hc,
                               const slh_adrs *adrs) {
  SLH_VT(hc)->t_begin(st, hc, adrs);
}

static inline void slh_t_absorb(slh_stream *st, const uint8_t *in,
                                size_t inlen) {
  SLH_VT(st->hc)->t_absorb(st, in, inlen);
}

static inline void slh_t_finish(slh_stream *st, uint8_t *out) {
  SLH_VT(st->hc)->t_finish(st, out);
}

// F^steps(in) along one WOTS chain. in and out may alias.
void slh_chain(const slh_hash_ctx *hc, uint8_t *out, const uint8_t *in,
               slh_adrs *adrs, uint32_t start, uint32_t steps);

// Generic loop over thash, also the reference for backend chain slots.
void slh_chain_generic(const slh_hash_ctx *hc, uint8_t *out, const uint8_t *in,
                       const slh_adrs *adrs, uint32_t start, uint32_t steps);

// WOTS public key of one key pair, as an XMSS leaf (FIPS 205 wots_pkGen):
// PRF per chain, full chain, chain ends streamed into T_len, never buffered.
// The same leaf serves WOTS+C, which differs only in signing.
void slh_wots_leaf(const slh_hash_ctx *hc, uint8_t *out,
                   const slh_wots_params *p, uint32_t layer, uint64_t tree,
                   uint32_t keypair);
// The core's WOTS key, also the fallback of a backend's wots_leaf slot.
void slh_wots_leaf_generic(const slh_hash_ctx *hc, uint8_t *out,
                           const slh_wots_params *p, uint32_t layer,
                           uint64_t tree, uint32_t keypair);
