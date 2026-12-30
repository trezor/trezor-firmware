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

// Part of slh_signer.c, not built on its own.

#include "slh_core.h"

// ---------------------------------------------------------------------------
// Signing in steps (slh_sign.h), the one signing engine: R and the digest,
// then FORS (a tree per step, or all at once), then a layer per step.
// ---------------------------------------------------------------------------

#if SLH_PROGRESS_BY_WORK
// Hash units of one WOTS leaf (secrets, chains, T) and of a tree with
// 2^live leaves of `leaf` units each, plus the pruned levels' surrogates.
static uint32_t wots_leaf_units(const slh_params *p) {
  return p->wots.len * p->wots.w + 1;
}

static uint32_t tree_units(unsigned live, unsigned height, uint32_t leaf) {
  uint32_t leaves = (uint32_t)1 << live;
  return leaves * leaf + (leaves - 1) + 2 * (height - live);
}

// Steps 0 .. fors_steps - 1 are FORS: a tree each (the last also hashing
// the roots), or all k trees and the roots in one (SLH_STEPS_FORS_ONCE);
// then the layers.
static uint32_t pass_units(const slh_sign_session *s, unsigned step);

static uint32_t step_units(const slh_sign_session *s, unsigned step) {
  if (s->redundant) return pass_units(s, step % s->pass_steps);
  return pass_units(s, step);
}

static uint32_t pass_units(const slh_sign_session *s, unsigned step) {
  const slh_params *p = s->p;
  uint32_t tree = tree_units(p->a, p->a, 2);
  if (step < s->fors_steps) {
    if (s->fors_steps == 1) return p->k * tree + p->k;
    return step + 1u == p->k ? tree + p->k : tree;
  }
  unsigned j = step - s->fors_steps;
  bool cached = j + 1u == p->d && s->top_cache != NULL;
  uint32_t sign = p->wots.len * (p->wots.w - 1) / 2;
  return sign +
         tree_units(p->live[j], p->height[j], cached ? 0 : wots_leaf_units(p));
}
#else
// Progress by steps, not the hash work in them (the small build).
static uint32_t step_units(const slh_sign_session *s, unsigned step) {
  (void)s;
  (void)step;
  return 1;
}
#endif

// ---------------------------------------------------------------------------
// Fault detection and hardening of the redundant computation
// ---------------------------------------------------------------------------

// The session's mode and release token as words: a flipped bit makes none
// of them.
#define REDUNDANT_W 0xA53C5AC3u
#define SINGLE_W 0x3CA5C35Au
#define CHECKED_W 0xC35AA53Cu

static uint32_t g_faults;  // detections since boot

__attribute__((weak)) void slh_fault_detected(uint32_t count) { (void)count; }

__attribute__((weak)) uint32_t slh_fault_persisted(void) { return 0; }

__attribute__((weak)) bool slh_fault_store_begin(void) { return true; }

__attribute__((weak)) void slh_fault_store_end(void) {}

__attribute__((weak)) void slh_memory_begin(void) {}

__attribute__((weak)) uint32_t slh_memory_errors(void) { return 0; }

__attribute__((weak)) uint32_t slh_memory_end(void) { return 0; }

#if SLH_HARDEN_LOCKOUT
// 0 while signing is allowed, all ones once a limit is reached: the RAM
// count against SLH_FAULT_LIMIT and (`store`, SLH_FAULT_STORE) the
// persistent count against its limit, without a branch (hardening.md H3). Read
// at begin, at every step and in the final check's verdict and token, so a
// skipped branch at begin does not unlock the signer; what no check can see
// is a skipped count itself.
static uint32_t lockout_word(bool store) {
  // In 64 bits: in 32, a count with its top bit set (one flipped bit) read
  // as under the limit.
  uint32_t w =
      (uint32_t)((int64_t)((int64_t)SLH_FAULT_LIMIT - 1 - (int64_t)g_faults) >>
                 63);
#if SLH_FAULT_STORE
  if (store) {
    uint32_t c = slh_fault_persisted();
    w |= (uint32_t)((int64_t)((int64_t)SLH_FAULT_LIMIT_PERSISTENT - 1 -
                              (int64_t)c) >>
                    63);
  }
#else
  (void)store;
#endif
  return w;
}
#endif

// The memory errors of the signature so far (SLH_MEMORY_CHECK), 0 without
// the check: the windows of its earlier operations (begin, the steps),
// which the session keeps, and the current one's.
#if SLH_MEMORY_CHECK
#define MEMORY_ERRORS(s) ((s)->mem_err | slh_memory_errors())
#else
#define MEMORY_ERRORS(s) 0u
#endif

#if SLH_COUNT_REFUSALS
// A detection marked at the start of every step, cleared by a step that
// completes or by the detection counted.
#define PENDING_W 0xA53C5AC3u
static uint32_t g_pending;
// Set by the detection a step (or slh_sign_begin) counted, cleared when
// either starts: each counts at most once, and a glitch on that check can
// only count twice, never not at all.
#define COUNTED_W 0x3CA55AC3u
static uint32_t g_counted;
#endif

uint32_t slh_fault_count(void) {
#if SLH_COUNT_REFUSALS
  return g_faults + (g_pending != 0);
#else
  return g_faults;
#endif
}

uint32_t slh_fault_detections(void) { return g_faults; }

void slh_fault_note(void) {
  g_faults++;
  slh_fault_detected(g_faults);
}

void slh_fault_reset(void) {
  g_faults = 0;
#if SLH_COUNT_REFUSALS
  g_pending = 0;
  g_counted = 0;
#endif
}

// The count lives in RAM, so a reset clears it. It could instead be kept
// as a persistent detection (written only when a fault is detected, never
// in normal use) that refuses signing until some other event clears it
// (not yet specified or agreed; possibly a wipe); slh_fault_detected is
// the place for that.
static void fault_detected(void) {
#if SLH_COUNT_REFUSALS
  g_pending = 0;                       // this detection is the pending one
  if (g_counted == COUNTED_W) return;  // this step counted already
  g_counted = COUNTED_W;
#endif
  g_faults++;
  slh_fault_detected(g_faults);
}

// Host tests: a second fault on top of the one the hash wrapper injects,
// bit 1 skipping the second computation, bit 2 the comparison's verdict,
// bit 4 every digest of a unit, bit 16 the update of the unit's bytes in
// every digest of it (both the per-root recomputation's), bit 8 one byte of
// the released copy changed after it was made, bit 32 one byte of a
// released unit changed after every check of it passed (what the block
// route leaves: the final verification's to refuse), bit 64 the final
// check's refusal, bit 128 pass 1's derivation of R, bit 256 the lockout's
// branch at begin, bit 512 the store of pass 2's derivation of R, bit 1024
// the final verification, bit 2048 the top unit's root (computed wrong),
// bit 4096 the mask key's draw, bit 8192 the absorption of its seed, bit
// 16384 the derivation of the keystream's key, bit 32768 the second pass's
// draw of the FORS order.
// slh_test_hits: the bits whose hooks acted (a test checks its fault was
// injected).
#ifdef SLH_TEST_HOOKS
uint32_t slh_test_skip, slh_test_hits;
#if SLH_HAVE_REDUNDANT && SLH_REDUNDANT_PER_STEP
slh_test_part slh_test_parts[SLH_TEST_PARTS];
uint32_t slh_test_nparts;
#endif
#define TEST_SKIP(bit) ((slh_test_skip & (bit)) != 0)
#define TEST_HIT(bit) (slh_test_hits |= (bit))
#else
#define TEST_SKIP(bit) 0
#define TEST_HIT(bit) ((void)0)
#endif

// The first pass of whole-signature mode, hash only (SLH_WHOLE_PASS1_HASH).
#define WHOLE_HASH1 \
  (SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP && SLH_WHOLE_PASS1_HASH)

// Whole-signature mode checked per unit (SLH_WHOLE_UNIT_CHECK).
#define WHOLE_UNITCK \
  (SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP && SLH_WHOLE_UNIT_CHECK)

#if SLH_HAVE_REDUNDANT
// The verdict on two digests as a word: OK_WORD only if they agree. A
// difference turns it into another value arithmetically, not by a branch,
// and a compare loop cut short does too, so one skipped instruction or
// flipped flag does not make "differ" read as "agree".
#define OK_WORD 0x5AC3A53Cu
// The bytes of a digest the passes are compared by, its first: all 32, or
// in the per-root recomputation as many as its table keeps of a unit's
// (SLH_UNIT_SHA_LEN, slh_config.h). A build has one mode and so one length:
// the comparison's bound and the infection's input are constants in the
// code, not a count in a register that a fault could shorten.
#define DIGEST_LEN (WHOLE_UNITCK ? SLH_UNIT_SHA_LEN : 32)
static uint32_t agree_word(const uint8_t x[DIGEST_LEN],
                           const uint8_t y[DIGEST_LEN]) {
  uint32_t d = 0;
  volatile uint32_t i;
  for (i = 0; i < DIGEST_LEN; i++) d |= (uint32_t)(x[i] ^ y[i]);
  d |= i ^ (uint32_t)DIGEST_LEN;  // the loop ran to its end
  return OK_WORD + d * 0x01000193u;
}

// The release token from the final check, encoded positively: CHECKED_W
// only when w2, the error word read again from memory, is OK_WORD, and the
// folds agree and no late memory error was read. Its history (hardening.md
// H19): XORed as CHECKED_W ^ w2 ^ ok_word ^ vw2 ^ vr2, the agreement word's
// offset (OK_WORD + D) ^ OK_WORD equalled the folds' difference D whenever
// the addition carried nowhere, and one skipped `if (ok)` set it; ORed as
// CHECKED_W ^ (differences), it was CHECKED_W whenever the differences were
// not computed, and one glitch over `if (ok)` and the seven instructions
// after it left their register at 0 (the fault simulation's final step, the
// Bonsai, leanSPHINCS-160 and SHRINCS builds). Now w2 goes in itself, so
// the token is right only where the word is (w2 holds every term of the
// check, the verification's difference included), and the folds' difference
// and the late memory errors are added after an odd multiplication, never
// XORed, and rotated (an odd multiple keeps the top bit alone, and adding
// the top bit flips it as XOR does: D = 0x80000000 cancelled for every odd
// constant): no carry pattern cancels them against w2's offset (checked for
// every carry-free D and every memory-error value below 2^16), a skipped
// addend leaves the w2 term to decide, and a skipped `e |= vw ^ vr` with a
// skipped `if (ok)` still leaves the product.
static inline uint32_t token_word(uint32_t w2, uint32_t va, uint32_t vb,
                                  uint32_t me) {
  uint32_t x = ((va ^ vb) | me) * 0x9E3779B1u;
  return ((CHECKED_W ^ OK_WORD) ^ w2) + ((x << 13) | (x >> 19));
}

#if SLH_HARDEN_INFECT
// Randomized infective computation (Gierlichs, Schmidt, Tunstall 2012; the
// nonce answers the breaks of deterministic infection, Lomne, Roche,
// Thillard 2012 and Battistello, Giraud 2013).
// Infects buf with the difference of the two digests: buf ^= K(x) ^ K(y),
// K keyed with SK.seed and the signature's nonce. Agreeing digests leave
// buf as it is; differing ones turn it into noise nobody without the key can
// remove, so a release that skips the comparison releases nothing of a faulty
// computation. Of the digests it takes the bytes the comparison does: the
// mask is nothing exactly where the comparison agrees.
static void infect(const slh_hash_ctx *hc, const uint8_t nonce[32],
                   const uint8_t x[DIGEST_LEN], const uint8_t y[DIGEST_LEN],
                   uint8_t *buf, size_t len) {
  for (uint32_t blk = 0; blk * 32 < len; blk++) {
    uint8_t in[32 + DIGEST_LEN + 4], kx[32], ky[32];
    memcpy(in, nonce, 32);
    slh_store32(in + 32 + DIGEST_LEN, blk);
    memcpy(in + 32, x, DIGEST_LEN);
    hmac_sha256(hc->sk_seed, hc->n, in, sizeof(in), kx);
    memcpy(in + 32, y, DIGEST_LEN);
    hmac_sha256(hc->sk_seed, hc->n, in, sizeof(in), ky);
    size_t take = len - blk * 32 < 32 ? len - blk * 32 : 32;
    for (size_t j = 0; j < take; j++) buf[blk * 32 + j] ^= kx[j] ^ ky[j];
    memzero(kx, sizeof(kx));
    memzero(ky, sizeof(ky));
  }
}

// What the second computation finds where a skipped first one would leave
// its bytes: never a computation's output.
#define POISON 0x5C
#endif  // SLH_HARDEN_INFECT

#endif  // SLH_HAVE_REDUNDANT

// R for candidate c (grinding: the pruned sets try candidates until the
// digest's leaves are kept), from SK.prf, opt_rand and the message: the
// base once per grind (r_base: PRF_msg, or ZIP 274's keyed state), then
// each candidate (r_candidate: ZIP 274's own keyed hash; leanSPHINCS-160's
// R0 + c, big-endian modulo 2^(8 n); else c XORed into the last bytes).
#ifdef SLH_TEST_HOOKS
// Host tests: the message's absorption skipped in the next slh_test_r_skip
// derivations of R (the same skip at the same instruction of each:
// gaps.md G33), slh_test_r_skipped counting them; slh_test_r_reject makes
// pass 1's search pass over its first acceptable candidate (gaps.md G29,
// route F).
uint32_t slh_test_r_skip, slh_test_r_skipped, slh_test_r_reject;
#endif

static void r_base(const slh_params *p, const slh_hash_ctx *hc,
                   const slh_key *key, const uint8_t *opt_rand,
                   const slh_msgv *mv, uint8_t r[SLH_MAX_N], void *rnd) {
#ifdef SLH_TEST_HOOKS
  slh_msgv none = *mv;
  if (slh_test_r_skip != 0) {
    slh_test_r_skip--;
    slh_test_r_skipped++;
    none.pre_len = 0;
    none.msg_len = 0;
    mv = &none;
  }
#endif
#if SLH_HAVE_BONSAI
  if (zip274(p)) {
    zip_rnd_begin((blake2b_state *)rnd, hc, key->sk_prf, mv);
    return;
  }
#endif
  (void)rnd;
  prf_msg(p, hc, key, opt_rand, mv, r);
}

static void r_candidate(const slh_params *p, const uint8_t r[SLH_MAX_N],
                        const void *rnd, uint32_t c, uint8_t rc[SLH_MAX_N]) {
  size_t n = p->n;
#if SLH_HAVE_BONSAI
  if (zip274(p)) {
    zip_rnd((const blake2b_state *)rnd, c, rc, n);
    return;
  }
#endif
  (void)rnd;
  memcpy(rc, r, n);
  if (SLH_HAVE_LEANSPHINCS160 && p->msg_mode == SLH_MSG_LEANSPHINCS160) {
    uint32_t carry = c;
    for (unsigned i = n; i-- > 0 && carry;) {
      carry += rc[i];
      rc[i] = (uint8_t)carry;
      carry >>= 8;
    }
  } else {
    for (unsigned i = 0; i < 4 && c; i++) {
      rc[n - 1 - i] ^= (uint8_t)(c >> (8 * i));
    }
  }
}

#if SLH_HAVE_BONSAI
typedef blake2b_state r_state;
#else
typedef uint8_t r_state;
#endif

// The search for R: the base from SK.prf, opt_rand and the message, then
// the candidates in order until one's digest keeps every layer's leaf (the
// pruned sets; the first candidate elsewhere). That candidate's R into rc,
// its digest into digest (m bytes), its index into *cand; false if none is
// found. One routine for every place that searches: slh_sign_begin, whose
// result the passes sign with, and the replays at the switch to pass 2 and
// in the final check (r_replay).
// `poison`: what the buffers start as, three bytes (R0, ZIP 274's base
// state, a candidate), other values in each derivation, so that a skipped
// derivation or copy leaves nothing another one repeats. `first` (host
// tests): begin's search, which the hooks act on.
__attribute__((noinline)) static bool r_search(
    const slh_params *p, const slh_hash_ctx *hc, const slh_key *key,
    const uint8_t *opt_rand, const slh_msgv *mv, uint32_t poison, bool first,
    uint8_t rc[SLH_MAX_N], uint8_t *digest, uint32_t *cand) {
  size_t m = digest_bytes(p);
  positions pos;
  uint8_t r[SLH_MAX_N];
  memset(r, (uint8_t)poison, sizeof(r));
  bool found = false;
  r_state rnd;
  memset(&rnd, (uint8_t)(poison >> 8), sizeof(rnd));
  (void)first;
  if (!(first && TEST_SKIP(128))) {
    r_base(p, hc, key, opt_rand, mv, r, &rnd);
  } else {  // host tests: the first derivation skipped
    TEST_HIT(128);
    memset(&rnd, 0, sizeof(rnd));
  }
  uint32_t c;
  for (c = 0; c < R_MAX_TRIES; c++) {
    memset(rc, (uint8_t)(poison >> 16), SLH_MAX_N);
    r_candidate(p, r, &rnd, c, rc);
    h_msg(p, hc, rc, key->pk_root, mv, digest, m);
    parse_positions(p, digest, &pos);
#ifdef SLH_TEST_HOOKS
    if (first && slh_test_r_reject != 0 && in_kept(p, &pos)) {
      slh_test_r_reject = 0;  // host tests: this candidate passed over
      continue;
    }
#endif
    if (in_kept(p, &pos)) {
      found = true;
      break;
    }
  }
  *cand = c;
  memzero(r, sizeof(r));
  memzero(&rnd, sizeof(rnd));
  memzero(&pos, sizeof(pos));
  return found;
}

// R, the message digest and the positions into the session, R into sig.
static bool steps_digest(slh_sign_session *s, const slh_params *p,
                         const slh_key *key, const slh_msgv *mv,
                         const uint8_t *opt_rand, uint8_t *sig,
                         uint8_t *r_out) {
  size_t n = p->n;
  uint8_t rc[SLH_MAX_N];
  uint32_t c = 0;
  // Poisoned, not left to the stack: a skipped derivation or copy gives a
  // value pass 2's derivation (another poison) does not repeat.
  bool found = r_search(p, &s->hc, key, opt_rand, mv, 0x3AD2A6u, true, rc,
                        s->a.digest, &c);
  if (found) {
    memcpy(sig, rc, n);
    memcpy(r_out, rc, n);
#if SLH_R_TWICE
    s->r_cand = c;
#endif
  }
  memzero(rc, sizeof(rc));
  return found;
}

#if SLH_MASK_OUTPUT
// What rel_e holds until the final check stores its word: an error.
#define REL_UNSET 0x3CC35AA5u
#endif

#if SLH_R_TWICE
// What r_diff holds until pass 2 derives R again: a difference.
#define R_UNSET 0xA55AC33Cu

// R derived again, from fresh state: its search replayed from candidate 0
// through the routine begin searched with (r_search). 0 only if the search
// ends at the candidate pass 1 took (r_cand), with the R both passes sign
// with (`r1`) and the digest pass 2 signs with; anything else, a search
// that found nothing included, is a difference.
//   Called at the switch to pass 2 (SLH_R_TWICE, hardening.md H2: one fault
// that made R a constant gave valid signatures under an R the attacker
// knows) and once more in the final check (SLH_R_THRICE, hardening.md H28).
// The first two derivations are the same instructions at two moments the
// request fixes, so one skip repeated in both (the message's absorption, a
// block's compression) left them agreeing on an R that does not depend on
// the message; the third then still derives the real R, and all three must
// agree. Each replays the whole search: a fault that made pass 1 pass over
// its first acceptable candidate (a valid signature under the next) has to
// be repeated in both replays.
//   The R in the caller's buffer is not compared here: a caller may change
// it between steps, and that is not a fault (hardening.md H6);
// caller_changed compares it with r1 before the final verification.
// `poison`: this derivation's patterns (r_search). Not inlined: the
// derivations are separate executions of one copy of the code.
__attribute__((noinline)) static uint32_t r_replay(const slh_sign_session *s,
                                                   const uint8_t *r1,
                                                   uint32_t poison) {
  const slh_params *p = s->p;
  size_t n = p->n, m = digest_bytes(p);
  slh_key k;
  memzero(&k, sizeof(k));
  memcpy(k.sk_prf, s->r_sk_prf, sizeof(k.sk_prf));
  memcpy(k.pk_root, s->pk_root, sizeof(k.pk_root));
  uint8_t rc[SLH_MAX_N], dg[MAX_DIGEST];
  memset(dg, (uint8_t)~poison, sizeof(dg));
  uint32_t c = 0;
  // "Differ" unless the search ends at an acceptable candidate.
  uint32_t d =
      r_search(p, &s->hc, &k, s->r_opt, &s->mv, poison, false, rc, dg, &c)
          ? 0
          : R_UNSET;
  d |= c ^ s->r_cand;  // the first acceptable candidate is the one taken
  volatile size_t i;
  for (i = 0; i < n; i++) d |= (uint32_t)(rc[i] ^ r1[i]);
  d |= (uint32_t)(i ^ n);  // each loop ran to its end
  for (i = 0; i < m; i++) d |= (uint32_t)(dg[i] ^ s->a.digest[i]);
  d |= (uint32_t)(i ^ m);
  memzero(&k, sizeof(k));
  memzero(rc, sizeof(rc));
  memzero(dg, sizeof(dg));
  return d * 0x01010101u;  // odd: nonzero for any difference
}
#endif

#if SLH_HAVE_REDUNDANT
// The message digest and the positions derived again from R in sig, for a
// redundant second pass: a fault on the ones the first pass used shows as
// a difference between the passes. (R itself is not derived again: a
// fault on it before the digest gives a valid signature with another
// randomizer, after it a digest that verify rejects.)
static bool steps_redigest(slh_sign_session *s, slh_sign_pass *ps,
                           const uint8_t *r, const uint8_t *pk_root,
                           const slh_msgv *mv) {
  const slh_params *p = s->p;
  positions pos;
  h_msg(p, &s->hc, r, pk_root, mv, ps->digest, digest_bytes(p));
  parse_positions(p, ps->digest, &pos);
  return in_kept(p, &pos);
}

// SHA-256 of a message's prefix and bytes: to tell that the caller changed
// it between the passes.
__attribute__((unused)) static void msgv_sha(const slh_msgv *mv,
                                             uint8_t out[32]) {
  SHA256_CTX c;
  sha256_Init(&c);
  sha256_Update(&c, mv->pre, mv->pre_len);
  sha256_Update(&c, mv->msg, mv->msg_len);
  sha256_Final(&c, out);
}
#endif

#if SLH_HAVE_VERIFY
// FNV-1a fold of a root, byte 0 before the loop (see verify_word).
static uint32_t fold_root(const uint8_t *x, size_t n) {
  uint32_t h = (0x811C9DC5u ^ x[0]) * 0x01000193u;
  volatile uint32_t i;
  for (i = 1; i < n; i++) h = (h ^ x[i]) * 0x01000193u;
  return h;
}
#endif

bool slh_sign_begin(slh_sign_session *s, const slh_params *p,
                    const slh_hash_vt *vt, const slh_key *key,
                    const uint8_t *msg, size_t msg_len, const uint8_t *opt_rand,
                    const uint8_t *top_cache, uint8_t *sig,
                    slh_sign_steps steps) {
  return slh_sign_begin_pre(s, p, vt, key, NULL, 0, msg, msg_len, opt_rand,
                            top_cache, sig, steps);
}

static bool begin_body(slh_sign_session *s, const slh_params *p,
                       const slh_hash_vt *vt, const slh_key *key,
                       const uint8_t *pre, size_t pre_len, const uint8_t *msg,
                       size_t msg_len, const uint8_t *opt_rand,
                       const uint8_t *top_cache, uint8_t *sig,
                       slh_sign_steps steps);

// Each operation of a session is a window of the memory check (slh_sign.h,
// slh_memory_begin): what it saw goes into the session, which the final
// check reads; nothing between the operations is seen.
bool slh_sign_begin_pre(slh_sign_session *s, const slh_params *p,
                        const slh_hash_vt *vt, const slh_key *key,
                        const uint8_t *pre, size_t pre_len, const uint8_t *msg,
                        size_t msg_len, const uint8_t *opt_rand,
                        const uint8_t *top_cache, uint8_t *sig,
                        slh_sign_steps steps) {
#if SLH_MEMORY_CHECK
  slh_memory_begin();
  uint32_t faults = g_faults;
#endif
  bool ok = begin_body(s, p, vt, key, pre, pre_len, msg, msg_len, opt_rand,
                       top_cache, sig, steps);
#if SLH_MEMORY_CHECK
  uint32_t e = slh_memory_end();
  if (ok) {
    s->mem_err |= e;
  } else if (e != 0 && g_faults == faults) {
    // Refused with a memory error in the window: counted here, as no final
    // check will see it (hardening.md H27).
    fault_detected();
  }
#endif
  return ok;
}

#if SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP && SLH_MASK_OUTPUT
#define MASK_BOOT_W 0xB0075EEDu
// len bytes (a multiple of 4) from the RNG into out, checked to have landed
// (hardening.md H26): out starts as poison, and every word must differ from
// it, the words must not all be equal, and the loop must have run to its
// end. False otherwise (a skipped draw or store, an RNG stuck on a value).
// A true word equal to the poison is a 2^-32 chance per word.
static bool mask_draw(uint8_t *out, size_t len) {
  memset(out, 0x6D, len);
  volatile size_t i;
  for (i = 0; i < len; i += 4) {
#ifdef SLH_TEST_HOOKS
    if (TEST_SKIP(4096)) {  // host tests: the draw skipped
      TEST_HIT(4096);
      continue;
    }
#endif
    slh_store32(out + i, slh_rand32());
  }
  uint32_t bad = (uint32_t)(i ^ len), same = 1;
  uint32_t first = slh_load32(out);
  for (size_t j = 0; j < len; j += 4) {
    uint32_t w = slh_load32(out + j);
    bad |= (uint32_t)(w == 0x6D6D6D6Du);
    same &= (uint32_t)(w == first);
  }
  return bad == 0 && same == 0;
}
#endif

static bool begin_body(slh_sign_session *s, const slh_params *p,
                       const slh_hash_vt *vt, const slh_key *key,
                       const uint8_t *pre, size_t pre_len, const uint8_t *msg,
                       size_t msg_len, const uint8_t *opt_rand,
                       const uint8_t *top_cache, uint8_t *sig,
                       slh_sign_steps steps) {
  memzero(s, sizeof(*s));
  const slh_msgv mv = msgv(pre, pre_len, msg, msg_len);
#if SLH_COUNT_REFUSALS
  // A refusal whose count a fault skipped.
  g_counted = 0;
  if (g_pending != 0) fault_detected();
  g_counted = 0;
#endif
  // The parameter set (hardening.md H24): stored first, then checked as
  // stored, and only the stored pointer used from here on, so that what is
  // checked is what every computation reads (a fault between a check of the
  // argument and its store went unseen: the store's own pointer then made
  // p_inv). Admissible (one of the build's sets, with its digest) and the
  // key's (the digest keygen recorded): a set the key was not made for is
  // refused and counted. The final check hashes it again.
  // The backend the same (hardening.md H33), before any call through it
  // (key_ctx, below, is the first): stored, read back, one of the build's
  // tables, and its function family the key's.
  s->p = p;
  s->hc.vt = vt;
  p = *(const slh_params *const volatile *)&s->p;
  vt = *(const slh_hash_vt *const volatile *)&s->hc.vt;
  // Their complements now, before the checks: made at the end of begin, a
  // pointer changed after the checks got a complement that agreed with it,
  // one fault; now such a change disagrees with its complement at the next
  // step (hardening.md H33).
  s->p_inv = ~(uintptr_t)p;
  s->vt_inv = ~(uintptr_t)vt;
  if (!slh_params_valid(p)) return false;
  {
    uint8_t dg[32], cm[32];
    uint32_t bad = slh_params_inadmissible(p, dg) | slh_backend_inadmissible(vt);
    slh_key_commit(dg, bad == 0 ? vt->suite : 0, cm);
    for (size_t i = 0; i < sizeof(cm); i++) bad |= cm[i] ^ key->set_digest[i];
    if (bad != 0) {
      memzero(s, sizeof(*s));
      fault_detected();
      return false;
    }
    memcpy(s->set_digest, key->set_digest, sizeof(s->set_digest));
  }
#if SLH_HARDEN_LOCKOUT
  if (g_faults >= SLH_FAULT_LIMIT) {  // too many detected
#ifdef SLH_TEST_HOOKS
    if (TEST_SKIP(256)) {  // host tests: this branch skipped
      TEST_HIT(256);
    } else
#endif
      return false;
  }
#endif
#if SLH_FAULT_STORE
  // Too many detected since the last wipe (or the store unreadable): read
  // twice, through two calls, apart from the RAM count's check.
  if (slh_fault_persisted() >= SLH_FAULT_LIMIT_PERSISTENT) return false;
#endif
#if SLH_HARDEN_LOCKOUT
  // Read again, as a word: one skipped branch above does not let a locked
  // signer begin (hardening.md H3).
  if (lockout_word(true) != 0) return false;
#endif
  // A build that ships a signer can refuse anything but redundant signing.
  if (SLH_REQUIRE_REDUNDANT && !(steps & SLH_STEPS_REDUNDANT)) return false;
  if ((steps & ~(SLH_STEPS_FORS_ONCE | SLH_STEPS_REDUNDANT)) != 0 ||
      ((steps & SLH_STEPS_REDUNDANT) && !SLH_HAVE_REDUNDANT)) {
    return false;
  }
  if (!key_ctx(&s->hc, p, vt, key)) return false;
  size_t n = p->n;
  uint8_t r[SLH_MAX_N];  // R as derived, not as read back from sig
  bool found = steps_digest(s, p, key, &mv, opt_rand, sig, r);
  if (!found) {
    memzero(s, sizeof(*s));
    return false;
  }
  s->top_cache = top_cache;
  memcpy(s->pk_root, key->pk_root, n);
#if SLH_HAVE_VERIFY
  // PK.root's fold for the final verification (verify_word), held here: the
  // final check folds no root itself, so no call there can be skipped to
  // leave one word in the register the other comes from.
  s->pk_fold = ~fold_root(s->pk_root, n);
  s->vfold = ~s->pk_fold;
#endif
  // The cache as given now: one changed later is the caller's (refused
  // before the top unit, uncounted), not a fault.
  if (top_cache != NULL) {
    sha256_Raw(top_cache, slh_top_cache_bytes(p), s->cache_sha);
  }
  // The top cache leads to PK.root before anything is signed: a wrong one
  // is refused here, uncounted (the caller's), so that a mismatch at the top
  // unit later, with the cache unchanged (cache_unchanged), is a fault and
  // counts. Without this a top-unit refusal of pass 1 was never counted: free
  // tries to calibrate a fault on the layer trees (hardening.md H21, route C).
  // One top root from the cached leaves a signature (2^live H calls).
  if (top_cache != NULL) {
    uint8_t root[SLH_MAX_N];
    bool good = layer_root(p, &s->hc, p->d - 1, 0, 0, NULL, root, NULL,
                           top_cache, false) &&
                memcmp(root, key->pk_root, n) == 0;
    memzero(root, sizeof(root));
    if (!good) {
      memzero(s, sizeof(*s));
      memzero(sig, n);  // R, written by steps_digest
      return false;
    }
  }
  s->sig = sig;
  s->off = n;
  s->fors_steps = (steps & SLH_STEPS_FORS_ONCE) ? 1 : p->k;
  s->pass_steps = (uint16_t)(s->fors_steps + p->d);
  s->steps = s->pass_steps;
#if SLH_HAVE_REDUNDANT && SLH_REDUNDANT_PER_STEP
  if (steps & SLH_STEPS_REDUNDANT) {
    // The second pass's digest and positions, derived again from R (in
    // sig): both must agree now, and each pass then keeps its own.
    s->redundant = true;
    // The message cannot change within this call: a difference is a fault
    // (no hash of the message taken after the fact to excuse it: one fault
    // there would uncount a detection).
    bool differ = !steps_redigest(s, &s->b, r, key->pk_root, &mv) ||
                  memcmp(&s->a, &s->b, sizeof(s->a)) != 0;
    if (differ) {
      memzero(s, sizeof(*s));
      memzero(sig, n);  // R, written by steps_digest
      fault_detected();
      return false;
    }
  }
#elif SLH_HAVE_REDUNDANT
  if (steps & SLH_STEPS_REDUNDANT) {
    s->redundant = true;
    s->steps = (uint16_t)(2 * s->pass_steps);
    s->mv = mv;
#if !SLH_COUNT_REFUSALS
    msgv_sha(&mv, s->msg_sha);  // to tell a changed message
#endif
#if SLH_R_TWICE
    // What pass 2 derives R again from.
    memcpy(s->r_sk_prf, key->sk_prf, sizeof(s->r_sk_prf));
    if (opt_rand != NULL) memcpy(s->r_opt, opt_rand, n);
    // "Differ" until pass 2's derivation says otherwise: a skipped
    // derivation or store of its result leaves a difference, never "agree"
    // (0 was "agree": one skipped store voided the check).
    s->r_diff = R_UNSET;
#endif
#if SLH_WHOLE_UNIT_CHECK
    memcpy(s->r, r, n);
#endif
#if SLH_MASK_OUTPUT
    {
      // K (hardening.md H26): unique per session even across boots, or the
      // session refused and counted. The masked bytes are a one-time pad
      // only while K never repeats: a clean release with the same K gives
      // the keystream, and with it every aborted session's buffer. K used to
      // repeat across boots with one skip (the count restarts at boot, and a
      // skipped draw left the poison, a skipped absorption of the seed left
      // SK.prf alone). Now: the draw is checked to have landed
      // (mask_draw), a secret drawn once per boot goes in too (so the count
      // and the boot secret make K unique across boots even with a session's
      // draw skipped), and K is derived twice through separate calls and
      // compared.
      static uint32_t mask_count;
      static uint8_t mask_boot[32];
      static uint32_t mask_boot_w;  // MASK_BOOT_W once mask_boot is drawn
      uint8_t seed[36];
      bool drawn = mask_draw(seed, 32);
      if (mask_boot_w != MASK_BOOT_W) {
        drawn = drawn && mask_draw(mask_boot, sizeof(mask_boot));
        if (drawn) mask_boot_w = MASK_BOOT_W;
      }
      slh_store32(seed + 32, ++mask_count);
      uint8_t k2[32];
      SHA256_CTX c;
      sha256_Init(&c);
#ifdef SLH_TEST_HOOKS
      if (TEST_SKIP(8192)) {  // host tests: the seed's absorption skipped
        TEST_HIT(8192);
      } else
#endif
        sha256_Update(&c, seed, sizeof(seed));
      sha256_Update(&c, mask_boot, sizeof(mask_boot));
      sha256_Update(&c, key->sk_prf, sizeof(key->sk_prf));
      sha256_Final(&c, s->mask_base);
      // The same bytes again, split another way, in a separate context.
      SHA256_CTX c2;
      sha256_Init(&c2);
      sha256_Update(&c2, seed, 17);
      sha256_Update(&c2, seed + 17, sizeof(seed) - 17);
      sha256_Update(&c2, mask_boot, 32);
      sha256_Update(&c2, key->sk_prf, sizeof(key->sk_prf));
      sha256_Final(&c2, k2);
      uint32_t kd = 0;
      for (size_t i = 0; i < sizeof(k2); i++) kd |= s->mask_base[i] ^ k2[i];
      // K_m, the key the keystream uses, twice as well. Derived once, into
      // the zeroed session, one skipped call left it zero (the hash's last
      // step) or public (K's absorption): the caller then unmasked every
      // unit as it was written, and the session ended uncounted, its output
      // noise (the release key is derived apart). Each derivation starts
      // from its own pattern, K's bytes and a constant: left underived they
      // differ.
      memcpy(s->mask_key, s->mask_base, sizeof(s->mask_key));
#ifdef SLH_TEST_HOOKS
      if (TEST_SKIP(16384)) {  // host tests: K_m's derivation skipped
        TEST_HIT(16384);
        memzero(s->mask_key, sizeof(s->mask_key));
      } else
#endif
        mask_key(s->mask_key, s->mask_base, key->pk_root, n, 0);
      memset(k2, 0x6D, sizeof(k2));
      mask_key(k2, s->mask_base, key->pk_root, n, 0);
      for (size_t i = 0; i < sizeof(k2); i++) kd |= s->mask_key[i] ^ k2[i];
      memzero(seed, sizeof(seed));
      memzero(k2, sizeof(k2));
      memzero(&c, sizeof(c));
      memzero(&c2, sizeof(c2));
      if (!drawn || kd != 0 || mask_boot_w != MASK_BOOT_W) {
        memzero(s, sizeof(*s));
        memzero(sig, n);  // R, written by steps_digest
        fault_detected();
        return false;
      }
      // Until the final verification computes one: no root's key.
      for (size_t i = 0; i < n; i++) s->vroot[i] = (uint8_t)~key->pk_root[i];
      // Until the final check stores its word: an error, so a skipped
      // check or store releases noise.
      s->rel_e = REL_UNSET;
      // R, the first bytes the caller's buffer holds.
      mask_xor(s->mask_key, 0, sig, sig, n, 0x5A);
    }
#endif
#if SLH_WHOLE_PASS1_HASH
    // The first pass writes nothing: whatever the buffer held before (an
    // earlier signature of this message, say) could stand in for a skipped
    // second pass, so it is poisoned once, now.
    memset(sig + n, 0x5C, slh_sig_bytes(p) - n);
    sha256_Init(&s->run);
    sha256_Update(&s->run, sig, n);  // R, as the buffer will start
#endif
  }
#endif
#ifdef SLH_NEED_RNG
#if SLH_HAVE_REDUNDANT && SLH_HARDEN_INFECT
  if (s->redundant) {
    for (size_t i = 0; i < sizeof(s->nonce); i += 4) {
      slh_store32(s->nonce + i, slh_rand32());
    }
  }
#endif
#endif
#if SLH_SHUFFLE_FORS
  // No order until one is drawn: see the switch to pass 2.
  memset(s->fors_perm, 0xFF, sizeof(s->fors_perm));
  if (!shuffle(s->fors_perm, p->k)) {  // the first pass's order
    fault_detected();
    memzero(s, sizeof(*s));
    memzero(sig, n);  // R, written by steps_digest (hardening.md H12)
    return false;
  }
  TEST_ORDER(1, s->fors_perm, p->k);
#endif
  s->mode_w = s->redundant ? REDUNDANT_W : SINGLE_W;
  // The complements were made before the checks (above): the pointers must
  // still agree with them, not be agreed with again here.
  if ((((uintptr_t)s->p ^ s->p_inv) | ((uintptr_t)s->hc.vt ^ s->vt_inv)) !=
      UINTPTR_MAX) {
    memzero(s, sizeof(*s));
    memzero(sig, n);  // R, written by steps_digest (hardening.md H12)
    fault_detected();
    return false;
  }
  s->sig_inv = ~(uintptr_t)sig;
  for (unsigned i = 0; i < s->steps; i++) s->total += step_units(s, i);
  s->active = true;
  return true;
}

// Layer j's tree and leaf, read from the pass's own digest each time (not
// kept: a fault on the digest changes them in that pass alone), and read a
// second way (positions_diff): a difference is counted and refuses.
static bool pass_pos(const slh_params *p, const slh_sign_pass *ps, unsigned j,
                     uint64_t *tree, uint32_t *leaf) {
  positions pos;
  parse_positions(p, ps->digest, &pos);
  *tree = pos.tree[j];
  *leaf = pos.leaf[j];
#if SLH_DECODE_TWICE
  if (positions_diff(p, ps->digest, &pos) != 0) {
    fault_detected();
    return false;
  }
#endif
  return true;
}

// The FORS public key: T over the pass's k roots.
__attribute__((noinline)) static void fors_pk(const slh_sign_session *s,
                                              const slh_sign_pass *ps,
                                              const slh_adrs *roots,
                                              uint8_t *out) {
  slh_stream st;
  slh_t_begin(&st, &s->hc, roots);
  for (unsigned t = 0; t < s->p->k; t++) {
    slh_t_absorb(&st, ps->roots[t], s->p->n);
  }
  slh_t_finish(&st, out);
}

// FORS tree i: its secret leaf and auth path into out, its root kept in
// the pass; the pass's last tree also hashes the roots into the FORS
// public key.
static bool fors_unit(slh_sign_session *s, slh_sign_pass *ps, unsigned i,
                      uint8_t *out, bool last) {
  const slh_params *p = s->p;
  size_t n = p->n;
  uint64_t t0;
  uint32_t l0;
  if (!pass_pos(p, ps, 0, &t0, &l0)) return false;
  uint32_t leaf = (uint32_t)bits(ps->digest, i * p->a, p->a);
  uint32_t offset = i << p->a;
  bool bulk = fts_bulk(p, &s->hc);
  if (!bulk) fts_secret(&s->hc, t0, l0, offset + leaf, out);
#if SLH_SHUFFLE_SUBTREES
  // The tree's subtrees in a random order, the levels above them hashed
  // twice (hardening.md H30); a stream of bulk secrets has one order.
  if (!bulk) {
    if (!fts_tree_shuffled(&s->hc, ps->roots[i], p->a, t0, l0, offset, out + n,
                           leaf)) {
      return false;
    }
  } else
#endif
      if (!fts_tree_slot(&s->hc, ps->roots[i], p->a, t0, l0, offset, bulk,
                         out + n, leaf, bulk ? out : NULL)) {
    fts_leaf_ctx f;
    fts_leaf_init(&f, &s->hc, t0, l0, offset, bulk);
    f.want = leaf;
    f.sk_out = bulk ? out : NULL;
    slh_adrs a;
    fts_adrs(&s->hc, &a, SLH_ADRS_FORS_TREE, t0, l0);
    tree_build(&s->hc, ps->roots[i], p->a, &a, offset, fts_leaf, &f, out + n,
               leaf);
    memzero(&f, sizeof(f));
  }
  if (last) {  // the pass's last tree, whichever it is: every root is in
    slh_adrs roots;
    fts_adrs(&s->hc, &roots, SLH_ADRS_FORS_ROOTS, t0, l0);
    fors_pk(s, ps, &roots, ps->node);
#ifdef SLH_TEST_HOOKS
    // Host tests (repeat bit 2048): this hash wrong in every computation
    // (the verifier's too: verify_root); bit 4096: its second hash alike.
    if (slh_test_repeat & 2048) {
      ps->node[0] ^= 1;
      slh_test_repeat_hits |= 2048;
    }
#endif
#if SLH_TREE_RECHECK
    // Hashed again (hardening.md H29): the FORS public key is the last hash
    // of a pass's FORS units, at a fixed point no order moves, and the
    // verifier makes it with the same code: the same skip in both passes
    // and in the verifier had the bottom WOTS key sign a wrong FORS public
    // key (gaps.md G4: three faults). A second hash into a poisoned node,
    // compared; a difference refuses, counts and spoils the key.
    slh_adrs roots2;  // built word by word, not by fts_adrs
    slh_adrs_init(&roots2, s->hc.vt->adrs_layout);
    slh_adrs_set_tree(&roots2, t0);
    slh_adrs_set_type(&roots2, SLH_ADRS_FORS_ROOTS);
    slh_adrs_set_word(&roots2, 1, l0);
    uint8_t again[SLH_MAX_N];
    memset(again, 0xE7, sizeof(again));
    fors_pk(s, ps, &roots2, again);
#ifdef SLH_TEST_HOOKS
    if ((slh_test_repeat & 2048) && (slh_test_repeat & 4096)) {
      again[0] ^= 1;
      slh_test_repeat_hits |= 4096;
    }
#endif
    uint32_t d = node_diff(again, ps->node, n);
    memzero(again, sizeof(again));
    ps->node[0] ^= (uint8_t)d;  // by value too, past a skipped branch
    if (d != 0) {
      fault_detected();
      return false;
    }
#endif
  }
  return true;
}

#if SLH_SHUFFLE_FORS
_Static_assert(SLH_MAX_K <= 8 * sizeof(slh_fors_set),
               "fors_done has a bit per tree");
#endif

// The FORS tree a pass computes as its unit u (u < k): the pass's
// shuffled order with SLH_SHUFFLE_FORS, else u. Not range checked: each
// use checks it.
static unsigned fors_tree_of(const slh_sign_session *s, unsigned u) {
#if SLH_SHUFFLE_FORS
  return s->fors_perm[u];
#else
  (void)s;
  return u;
#endif
}

// Unit u of a pass: FORS tree u (u < k), else layer u - k (its WOTS
// signature of the pass's node, its auth path, and the node replaced by
// the layer's root).
static size_t unit_bytes(const slh_params *p, unsigned u) {
  if (u < p->k) return (size_t)(p->a + 1) * p->n;
  return wots_sig_bytes(p) + (size_t)p->height[u - p->k] * p->n;
}

// Where unit u goes in the signature: a FORS tree at its tree's place (the
// trees may run in any order), a layer at the bytes written so far.
static size_t unit_place(const slh_sign_session *s, unsigned u) {
  const slh_params *p = s->p;
  if (SLH_SHUFFLE_FORS && u < p->k) {
    return p->n + (size_t)fors_tree_of(s, u) * (p->a + 1) * p->n;
  }
  return s->off;
}

// Whether the top cache is the one begin hashed; a different one marks the
// session changed by its caller (its refusal uncounted). Checked before the
// top layer's unit is computed, never after a mismatch.
static bool cache_unchanged(slh_sign_session *s) {
  if (s->top_cache == NULL) return true;
  uint8_t d[32];
  sha256_Raw(s->top_cache, slh_top_cache_bytes(s->p), d);
  bool same = memcmp(d, s->cache_sha, sizeof(d)) == 0;
  memzero(d, sizeof(d));
  if (!same) s->changed = true;
  return same;
}

// The pass's next unit into out (at most room bytes), its length in *len.
// Not inlined: each pass loads the parameters and its count itself, so
// one faulted load or register cannot steer both passes alike.
__attribute__((noinline)) static bool unit(slh_sign_session *s,
                                           slh_sign_pass *ps, uint8_t *out,
                                           size_t room, size_t *len) {
  const slh_params *p = s->p;
  unsigned u = ps->unit;
  if (u >= p->k + p->d) return false;  // every unit done: none repeats
  size_t l = unit_bytes(p, u);
  if (l > room) return false;
  ps->unit = (uint16_t)(u + 1);
  *len = l;
  if (u < p->k) {
    unsigned t = fors_tree_of(s, u);
#if SLH_SHUFFLE_FORS
    // Each tree once per pass, and only the signature's: a faulted order
    // fails before it computes or writes anything.
    if (t >= p->k || ((ps->fors_done >> t) & 1u)) {
      fault_detected();
      return false;
    }
    ps->fors_done |= (slh_fors_set)1 << t;
#endif
#if defined(SLH_TEST_HOOKS) && SLH_SHUFFLE_SUBTREES
    slh_test_fors_first = u == 0;  // host tests: the pass's first FORS unit
#endif
    return fors_unit(s, ps, t, out, u + 1u == p->k);
  }
  unsigned j = u - p->k;
  bool top = j + 1u == p->d;
  uint64_t tree;
  uint32_t leaf;
  if (!pass_pos(p, ps, j, &tree, &leaf)) return false;
  if (!wots_sign(p, &s->hc, j, tree, leaf, ps->node, out)) {
    return false;
  }
  uint8_t *auth = out + wots_sig_bytes(p);
  if (!top)
    return layer_root(p, &s->hc, j, tree, leaf, auth, ps->node, NULL, NULL,
                      true);
  // The top layer: its path (from the cache, or rebuilt) is released only
  // if it leads to PK.root, so a wrong cached node never leaves.
  if (!cache_unchanged(s)) return false;
  uint8_t path[SLH_MAX_TREE_H * SLH_MAX_N];
  bool built = layer_root(p, &s->hc, j, tree, leaf, path, ps->node, NULL,
                          s->top_cache, true);
#ifdef SLH_TEST_HOOKS
  if (built && TEST_SKIP(2048)) {  // host tests: the top root computed wrong
    ps->node[0] ^= 1;
    TEST_HIT(2048);
  }
#endif
  bool ok = built && memcmp(ps->node, s->pk_root, p->n) == 0;
  if (ok) memcpy(auth, path, (size_t)p->height[j] * p->n);
  // A mismatch is a fault: the cache led to PK.root at begin and is
  // unchanged since (without a cache the tree is the key's), so only a
  // fault makes the root differ now. A failed build counted itself.
  if (built && !ok) fault_detected();
  memzero(path, sizeof(path));
  return ok;
}

// Whether a pass has done every unit, exactly once each.
static bool units_done(const slh_sign_session *s, const slh_sign_pass *ps) {
  return ps->unit == s->p->k + s->p->d;
}

#if SLH_HAVE_REDUNDANT && (SLH_REDUNDANT_PER_STEP || SLH_WHOLE_UNIT_CHECK)
// What a digest's count of bytes absorbed is before the digest sets it: a
// skipped call leaves it, and it is never 0.
#define MISS_UNSET 0xA5C3A55Au

// SHA-256 of a part's unit, index and bytes: passes that computed
// different parts differ even where the bytes would not. *miss becomes 0
// if the hash took all of them (the index and len bytes), else nonzero: a
// skipped update leaves the digest computed over fewer bytes, the same in
// every digest so skipped, and the comparisons alone would agree on it
// (fault campaign call_skips.py: the update of the unit's bytes skipped in
// all three digests of a unit). The callers add *miss to the verdict.
static void unit_digest(uint16_t u, uint16_t i, const uint8_t *out, size_t len,
                        uint8_t digest[32], uint32_t *miss) {
#if WHOLE_UNITCK
  // Host tests: a fault left the digest uncomputed, here and wherever else
  // it is taken.
  if (TEST_SKIP(4)) {
    TEST_HIT(4);
    return;
  }
#endif
  SHA256_CTX c;
  uint8_t ub[4] = {(uint8_t)(u >> 8), (uint8_t)u, (uint8_t)(i >> 8),
                   (uint8_t)i};
  sha256_Init(&c);
  sha256_Update(&c, ub, sizeof(ub));
#if WHOLE_UNITCK
  // Host tests: the update of the unit's bytes skipped, here and wherever
  // else it is made.
  if (TEST_SKIP(16))
    TEST_HIT(16);
  else
#endif
    sha256_Update(&c, out, len);
  // Read before the final step, which wipes the context.
  *miss = (uint32_t)(c.bitcount >> 3) ^ (uint32_t)(sizeof(ub) + len);
  sha256_Final(&c, digest);
}
#endif

#if SLH_HAVE_REDUNDANT && (SLH_REDUNDANT_PER_STEP || SLH_WHOLE_PASS1_HASH)
// Parts of unit u, each staged and compared on its own: a FORS tree is one
// (secret leaf and path); a layer is its WOTS+C counter (with the digits),
// its chains one by one, then its auth path.
static unsigned unit_parts(const slh_params *p, unsigned u) {
  return u < p->k ? 1u : 2u + p->wots.len;
}

// Part i of the pass's unit into out (*len bytes); digits carry the pass's
// chain lengths from part 0 to its chains. The unit's last part moves the
// pass's own count. Not inlined, as unit().
__attribute__((noinline)) static bool part(slh_sign_session *s,
                                           slh_sign_pass *ps, unsigned i,
                                           uint8_t *digits, uint8_t *out,
                                           size_t *len) {
  const slh_params *p = s->p;
  unsigned u = ps->unit;
  size_t n = p->n;
  if (u >= p->k + p->d || i >= unit_parts(p, u)) return false;
  if (u < p->k) {
    *len = unit_bytes(p, u);
#if defined(SLH_TEST_HOOKS) && SLH_SHUFFLE_SUBTREES
    slh_test_fors_first = u == 0;  // host tests: the pass's first FORS unit
#endif
    if (!fors_unit(s, ps, u, out, u + 1u == p->k)) return false;
    ps->unit = (uint16_t)(u + 1);
    return true;
  }
  unsigned j = u - p->k;
  bool top = j + 1u == p->d;
  uint64_t tree;
  uint32_t leaf;
  if (!pass_pos(p, ps, j, &tree, &leaf)) return false;
  if (i == 0) {
    *len = WOTSC_SUM(p) ? 4 : 0;
    return wots_digits(p, &s->hc, j, tree, leaf, ps->node, out, digits);
  }
  if (i <= p->wots.len) {
    *len = n;
    wots_chain(p, &s->hc, j, tree, leaf, i - 1, digits[i - 1], out);
    return true;
  }
  *len = (size_t)p->height[j] * n;
  if (top && !cache_unchanged(s)) {
    memzero(out, *len);
    return false;
  }
  if (!layer_root(p, &s->hc, j, tree, leaf, out, ps->node, NULL,
                  top ? s->top_cache : NULL, true)) {
    memzero(out, *len);
    return false;
  }
  ps->unit = (uint16_t)(u + 1);
  // The top layer's path is released only if it leads to PK.root, so a
  // wrong cached node never leaves (not counted as a fault: the cache, or
  // PK.root itself, may be the caller's).
  if (top && memcmp(ps->node, s->pk_root, n) != 0) {
    memzero(out, *len);
    return false;
  }
  return true;
}
#endif

#if SLH_HAVE_REDUNDANT && SLH_REDUNDANT_PER_STEP
// Interleaved subtree recomputation (Castelnovi, Martinelli, Prest 2018;
// BIP 363), part by part.
// Part i of the next unit, computed by both passes into the scratch and
// written to sig only if both agree on its unit, index and bytes (compared
// twice, so one skipped comparison does not release it).
static bool check_part(slh_sign_session *s, unsigned i, uint8_t *da,
                       uint8_t *db, bool last) {
  size_t total = slh_sig_bytes(s->p);
  if (s->off > total) return false;
  size_t room = total - s->off;
  uint8_t h[2][32];
  size_t la = 0, lb = 0;
  uint16_t ua = s->a.unit, ub = s->b.unit;
  if (i == 0) JITTER(&s->hc, SLH_JITTER_UNIT_BITS);
  bool ok = part(s, &s->a, i, da, s->scratch, &la);
  uint32_t miss_a = MISS_UNSET, miss_b = MISS_UNSET;
  unit_digest(ua, (uint16_t)i, s->scratch, la, h[0], &miss_a);
#ifdef SLH_TEST_HOOKS
  static uint8_t test_a[SLH_SIGN_PART_MAX];
  memcpy(test_a, s->scratch, sizeof(test_a));
#endif
#if SLH_HARDEN_POISON
  // A skipped second computation leaves poison, not the first's bytes.
  memset(s->scratch, POISON, sizeof(s->scratch));
#endif
  if (!TEST_SKIP(1)) {
    if (i == 0) JITTER(&s->hc, SLH_JITTER_UNIT_BITS);
    ok = part(s, &s->b, i, db, s->scratch, &lb) && ok;
  } else {
    TEST_HIT(1);
    if (last) s->b.unit++;  // the attacker's best case: the count moves
    lb = la;
  }
  unit_digest(ub, (uint16_t)i, s->scratch, lb, h[1], &miss_b);
#ifdef SLH_TEST_HOOKS
  if (memcmp(h[0], h[1], 32) != 0 && slh_test_nparts < SLH_TEST_PARTS) {
    slh_test_part *t = &slh_test_parts[slh_test_nparts++];
    t->off = s->off;
    t->len = lb;
    memcpy(t->a, test_a, sizeof(t->a));
    memcpy(t->b, s->scratch, sizeof(t->b));
  }
#endif
  // Both digests over all of their bytes, and equal.
  uint32_t w = agree_word(h[0], h[1]) + miss_a + miss_b;
#if SLH_HARDEN_COUNTS
  // Both passes on the same part, of one length; each count moved by one
  // with the unit's last part, else not at all.
  uint16_t step = last ? 1 : 0;
  w += (uint32_t)(la ^ lb) + (uint32_t)(ua ^ ub) +
       (uint32_t)(s->a.unit ^ (uint16_t)(ua + step)) +
       (uint32_t)(s->b.unit ^ (uint16_t)(ub + step));
#endif
#if SLH_HARDEN_INFECT
  infect(&s->hc, s->nonce, h[0], h[1], s->scratch, lb);
#endif
  if (TEST_SKIP(2)) {
    w = OK_WORD;
    TEST_HIT(2);
  }
  volatile uint32_t w2 = w;  // checked again, from memory
  bool copy_bad = false;
  ok = ok && w == OK_WORD && lb <= room && lb <= sizeof(s->scratch);
  if (ok && w2 == OK_WORD) {
    uint8_t *dst = s->sig + s->off;
    memcpy(dst, s->scratch, lb);
#ifdef SLH_TEST_HOOKS
    if (TEST_SKIP(8) && lb != 0) {  // the copy differs from what was compared
      dst[lb / 2] ^= 1;
      TEST_HIT(8);
    }
#endif
#if SLH_HARDEN_COPY
    // The bytes released are the ones compared.
    uint8_t hc2[32];
    uint32_t miss_c = MISS_UNSET;
    unit_digest(ub, (uint16_t)i, dst, lb, hc2, &miss_c);
    if (agree_word(hc2, h[0]) + miss_c != OK_WORD && !TEST_SKIP(2)) {
      memzero(dst, lb);
      ok = false;
      copy_bad = true;
    }
#endif
    if (ok) s->off += lb;
  } else {
    ok = false;
  }
  // A refusal for a difference is a fault; a copy that differs from what
  // was compared too.
  if (!ok && (w != OK_WORD || copy_bad)) fault_detected();
  memzero(s->scratch, sizeof(s->scratch));
  memzero(h, sizeof(h));
  return ok;
}
#endif

// The next unit into sig, within the signature's size. With
// SLH_REDUNDANT_PER_STEP: computed by both passes into the scratch, and
// written to sig only if both agree on its index and bytes (compared twice,
// so one skipped comparison does not release it).
// Whether the session writes to the signer's own buffer (whole-signature
// redundant mode), which it may wipe at any time.
static bool secure_output(const slh_sign_session *s) {
  return SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP && !WHOLE_UNITCK &&
         s->mode_w == REDUNDANT_W;
}

// The session's mode and parameter pointer as begin set them: a flipped
// bool, word or pointer stops signing instead of changing what it checks.
static bool session_intact(const slh_sign_session *s) {
  bool mode = s->mode_w == REDUNDANT_W ? s->redundant
              : s->mode_w == SINGLE_W  ? !s->redundant
                                       : false;
  return mode && ((uintptr_t)s->p ^ s->p_inv) == UINTPTR_MAX &&
         ((uintptr_t)s->hc.vt ^ s->vt_inv) == UINTPTR_MAX &&
         ((uintptr_t)s->sig ^ s->sig_inv) == UINTPTR_MAX;
}

#if WHOLE_UNITCK
// Whether the session is single-pass, read again from memory. Only this lets
// run_unit take its unchecked path, so a fault on the dispatch's load or
// compare ends in the checked path or a refusal, not there. The constant is
// read from memory: as a literal the optimizer compares the second read with
// the register the dispatch compared (equal on that path), which a skipped
// compare leaves holding the other mode.
static bool single_confirmed(const slh_sign_session *s) {
  static const volatile uint32_t single = SINGLE_W;
  volatile const uint32_t *mode = &s->mode_w;
  volatile const bool *redundant = &s->redundant;
  return *mode == single && !*redundant;
}
#endif

#if WHOLE_HASH1
// The next unit of the first pass, part by part through the scratch into
// the running digest; nothing is written to sig, only its length counted.
static bool run_unit_hashed(slh_sign_session *s, size_t room) {
  const slh_params *p = s->p;
  unsigned u = s->a.unit;
  if (u >= p->k + p->d) return false;  // every unit done: none repeats
  unsigned parts = unit_parts(p, u);
  uint8_t digits[WOTS_MAX_LEN];
  size_t total = 0;
  bool ok = true;
  JITTER(&s->hc, SLH_JITTER_UNIT_BITS);
  for (unsigned i = 0; i < parts && ok; i++) {
    size_t l = 0;
    ok = part(s, &s->a, i, digits, s->scratch, &l);
    total += l;
    ok = ok && l <= sizeof(s->scratch) && total <= room;
    if (ok) sha256_Update(&s->run, s->scratch, l);
  }
  memzero(s->scratch, sizeof(s->scratch));
  memzero(digits, sizeof(digits));
  if (ok) s->off += total;
  return ok;
}
#endif

#if WHOLE_UNITCK
// What a unit's digest holds before it is computed, per place it is taken.
#define UNSET_PASS1 0xA5
#define UNSET_PASS2 0x5A
#define UNSET_COPY 0xC3

// Recomputation with per-root comparison: Genet's two passes (TCHES 2023),
// each unit's root compared before release (Castelnovi, Martinelli, Prest
// 2018; BIP 363).
#if !SLH_COUNT_REFUSALS
static bool msg_unchanged(const slh_sign_session *s);
#endif

// A unit of either pass through the unit buffer. The first pass keeps its
// digest; the second compares its own with it (the verdict a word, checked
// twice; the bytes infected by any difference) and only then writes the
// unit to sig, checking the copy.
static bool run_unit_checked(slh_sign_session *s, size_t room) {
  const slh_params *p = s->p;
  bool second = s->step >= s->pass_steps;
  uint16_t u = s->a.unit;
  if (u >= p->k + p->d) return false;  // every unit done: none repeats
  // The unit's identity, the same in both passes whatever their order: a
  // FORS tree's index, else the unit's.
  uint16_t id = u < p->k ? (uint16_t)fors_tree_of(s, u) : u;
  size_t place = unit_place(s, u), total = slh_sig_bytes(p);
  // A faulted FORS order indexes no digest and places no byte outside the
  // signature.
  if ((u < p->k && id >= p->k) || place > total) {
    fault_detected();
    return false;
  }
  uint32_t faults = g_faults;  // one fault, counted once
  size_t l = 0;
  bool ok;
  JITTER(&s->hc, SLH_JITTER_UNIT_BITS);
  if (TEST_SKIP(1) && second) {
    // Host tests: the second pass's unit skipped, its count moved anyway.
    TEST_HIT(1);
    l = unit_bytes(p, u);
    s->a.unit++;
    memset(s->unit_buf, 0x5C, sizeof(s->unit_buf));
    ok = true;
  } else {
    ok = unit(s, &s->a, s->unit_buf, sizeof(s->unit_buf), &l);
  }
  ok = ok && l <= room && l <= sizeof(s->unit_buf) && l <= total - place;
  // A unit's digest is taken in three places: for the table, for the
  // verdict and for the copy check. Each starts from its own pattern, and a
  // table entry never written is zero: a digest that a fault left
  // uncomputed (its call skipped, or the hash's last step) agrees with none
  // of the others left so, where zeros everywhere would all agree.
  uint8_t h[32];
  if (!second) {
    if (ok) {
      uint32_t miss = MISS_UNSET;
      memset(h, UNSET_PASS1, sizeof(h));
      unit_digest(id, 0, s->unit_buf, l, h, &miss);
      // A digest over fewer bytes than the unit's is not kept: the unit is
      // refused, and as a fault.
      ok = ok && miss == 0;
      if (ok) {
        memcpy(s->unit_sha[id], h, DIGEST_LEN);  // its first bytes are kept
        s->off += l;
      }
#if !SLH_COUNT_REFUSALS
      if (!ok && g_faults == faults) fault_detected();
#endif
      memzero(h, sizeof(h));
    }
    memzero(s->unit_buf, sizeof(s->unit_buf));
    return ok;
  }
  uint32_t miss = MISS_UNSET;
  memset(h, UNSET_PASS2, sizeof(h));
  unit_digest(id, 0, s->unit_buf, l, h, &miss);
  // Equal to the first pass's, and over all of the unit's bytes.
  uint32_t w = agree_word(h, s->unit_sha[id]) + miss;
#if SLH_HARDEN_COUNTS
  // The pass moved by exactly one unit, of the unit's length.
  w += (uint32_t)(s->a.unit ^ (uint16_t)(u + 1)) +
       (uint32_t)(l ^ unit_bytes(p, u));
#endif
#if SLH_HARDEN_INFECT
  infect(&s->hc, s->nonce, s->unit_sha[id], h, s->unit_buf, l);
#endif
  if (TEST_SKIP(2)) {
    w = OK_WORD;
    TEST_HIT(2);
  }
  // The second verdict and the copy check compare with OK_WORD read from
  // memory. As a literal the optimizer compares them with the register the
  // first check used (equal on that path), so one skipped branch, or a skipped
  // load of the literal, made all three agree on a faulty unit.
  static const volatile uint32_t ok_word = OK_WORD;
  volatile uint32_t w2 = w;  // checked again, from memory
  bool copy_bad = false;
  ok = ok && w == OK_WORD;
  if (ok && w2 == ok_word) {
    uint8_t *dst = s->sig + place;
#if SLH_MASK_OUTPUT
    mask_xor(s->mask_key, place, dst, s->unit_buf, l, 0x3C);
#else
    memcpy(dst, s->unit_buf, l);
#endif
#ifdef SLH_TEST_HOOKS
    if (TEST_SKIP(8) && l != 0) {  // the copy differs from what was compared
      dst[l / 2] ^= 1;
      TEST_HIT(8);
    }
#endif
#if SLH_HARDEN_COPY
    // The bytes released are the ones compared.
    uint8_t hc2[32];
    uint32_t miss_c = MISS_UNSET;
    memset(hc2, UNSET_COPY, sizeof(hc2));
#if SLH_MASK_OUTPUT
    // The bytes as the release will unmask them: the keystream generated
    // again, apart from the write's (another poison), so a skipped
    // generation on either side does not agree with the other.
    mask_xor(s->mask_key, place, s->unit_buf, dst, l, 0xC5);
    unit_digest(id, 0, s->unit_buf, l, hc2, &miss_c);
#else
    unit_digest(id, 0, dst, l, hc2, &miss_c);
#endif
    if (agree_word(hc2, s->unit_sha[id]) + miss_c != ok_word && !TEST_SKIP(2)) {
      memzero(dst, l);
      ok = false;
      copy_bad = true;
    }
    memzero(hc2, sizeof(hc2));
#endif
#ifdef SLH_TEST_HOOKS
    if (ok && TEST_SKIP(32) && l != 0) {  // changed past its checks
      dst[l / 2] ^= 1;
      TEST_HIT(32);
    }
#endif
    if (ok) s->off += l;
  } else {
    ok = false;
  }
  // A message the caller changed between the passes is not a fault; a copy
  // that differs from what was compared always is.
#if SLH_COUNT_REFUSALS
  // A copy that differs from what was compared; any other refusal the step
  // counts.
  if (!ok && g_faults == faults && copy_bad) fault_detected();
#else
  // Every mismatch counts but where the caller changed what the unit reads
  // (its top cache), told before the unit was computed; pass 2 does not
  // read the message (its digest was derived at the switch, after the
  // message was checked).
  if (!ok && g_faults == faults &&
      (copy_bad || ((w != OK_WORD || w2 != ok_word) && !s->changed))) {
    fault_detected();
  }
#endif
  memzero(s->unit_buf, sizeof(s->unit_buf));
  memzero(h, sizeof(h));
  return ok;
}
#endif

static bool run_unit(slh_sign_session *s) {
  size_t total = slh_sig_bytes(s->p);
  if (s->off > total) return false;
#if SLH_HAVE_REDUNDANT && SLH_REDUNDANT_PER_STEP
  if (s->mode_w == REDUNDANT_W) {
    const slh_params *p = s->p;
    unsigned u = s->a.unit;
    if (u >= p->k + p->d) return false;  // every unit done: none repeats
    unsigned parts = unit_parts(p, u);
    uint8_t da[WOTS_MAX_LEN],
        db[WOTS_MAX_LEN];  // each pass's chain lengths, for this layer
    bool ok = true;
    for (unsigned i = 0; i < parts && ok; i++) {
      ok = check_part(s, i, da, db, i + 1 == parts);
    }
    memzero(da, sizeof(da));
    memzero(db, sizeof(db));
    return ok;
  }
#endif
  size_t l = 0;
#if WHOLE_HASH1
  if (s->mode_w == REDUNDANT_W && s->step < s->pass_steps) {
    return run_unit_hashed(s, total - s->off);
  }
#endif
#if WHOLE_UNITCK
  // Anything but a confirmed single-pass session goes the checked way, a
  // faulted load or compare of the mode included: the old test (redundant
  // checked, everything else unchecked) let one skipped load of mode_w
  // release a pass-2 unit unchecked. A signer that requires redundancy has no
  // unchecked path at all.
  if (s->mode_w != SINGLE_W) return run_unit_checked(s, total - s->off);
  if (SLH_REQUIRE_REDUNDANT || !single_confirmed(s)) {
    fault_detected();
    return false;
  }
#endif
#if SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP
  if (TEST_SKIP(1) && s->redundant && s->step >= s->pass_steps) {
    // Host tests: the second pass's unit skipped, its count moved anyway.
    TEST_HIT(1);
    s->off += unit_bytes(s->p, s->a.unit);
    s->a.unit++;
    return true;
  }
#endif
  if (s->redundant) JITTER(&s->hc, SLH_JITTER_UNIT_BITS);
  // A shuffled FORS tree goes to its place: the room is counted from there.
  size_t place = unit_place(s, s->a.unit);
  if (place > total) {
    fault_detected();
    return false;
  }
  if (!unit(s, &s->a, s->sig + place, total - place, &l)) {
    return false;
  }
  s->off += l;
  return true;
}

#if SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP
#if !SLH_COUNT_REFUSALS
// Whether the caller's message is still the one begin hashed.
static bool msg_unchanged(const slh_sign_session *s) {
  uint8_t d[32];
  msgv_sha(&s->mv, d);
  bool same = memcmp(d, s->msg_sha, sizeof(d)) == 0;
  memzero(d, sizeof(d));
  return same;
}
#endif

// The final comparison, run by the step that completes the second pass (no
// step of its own a caller could leave out): both passes equal and (with
// SLH_HAVE_VERIFY) the signature verifies. Sets the token finish needs.
#if WHOLE_UNITCK && SLH_FINAL_VERIFY
// The fault-injection scenario this stops: the attacker corrupts one block
// of a unit as it is written (a glitch that flips a word of a chain value or
// a node) and skips that block's compression, or its copy into the hash
// input, in each of the three digests that guard the unit: the first pass's,
// the second pass's and the copy check's. Three instruction skips and the
// corruption (call_skips.py --partial 60: 2 of 182,415 fault combinations in
// this signer, 2 of 135,650 in the Rust one). Every digest then hashed the
// same bytes without the corrupted block, all comparisons agree, and the
// session would release the faulty signature. A random bit flip leaks
// nothing (a garbled copy of values a correct signature shows). The danger
// is a structured fault: a WOTS chain cut short while it is computed
// releases chain values below the signed ones (or a FORS leaf from a wrong
// index, a FORS secret no signature shows). The upper layers' WOTS keys
// sign the same subtree root in every signature, so such values collect
// over repeated faulty signatures until the attacker can sign another root
// with that key, graft a tree of their own and forge any message (the
// grafting fault attack on SPHINCS+: Castelnovi, Martinelli, Prest 2018).
// No SK.seed leaks; the outcome is forgery. The verification recomputes
// every chain and tree from the released bytes to PK.root, so any changed
// value fails it and the signature is refused; getting past it takes a
// fault in the verification too. The block route's unit is in fact refused
// a step earlier, by caller_changed (its bytes differ from pass 1's digest
// in the caller's buffer), uncounted: the signer cannot tell it from a
// caller's change (hardening.md H6); nothing is released either way.
#endif

#if SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP && \
    ((WHOLE_UNITCK && SLH_FINAL_VERIFY) || (!WHOLE_UNITCK && SLH_HAVE_VERIFY))
// The verdict of the final verification without a constant that means
// "verified". It was a word, VERIFY_OK_W if verify_body returned true and 0
// otherwise; the fault simulation of the final step (fisim, prephase.py
// --final) found two single skipped instructions that released a signature
// that does not verify: the call to verify_body (r0 kept a pointer, read as
// true) and the load of VERIFY_OK_W in the caller (the register kept a value
// that made the sum come out right). Now both sides are folds of data: the
// root the verifier computed and PK.root, each folded on its own (FNV-1a),
// and they must agree three times: in the final word, from memory, and in
// the release token (a failed verification leaves a token finish refuses).
// verify_word returns its fold's complement and the caller compares it with the
// complement of PK.root's: a register left over from the other fold (the two
// consecutive skips of a call and its argument the simulation found next) never
// matches. A skipped call or early return leaves the root at PK.root's
// complement; a cut-short loop, a skipped load or a skipped step of either fold
// leaves two different words (byte 0 is folded before the loop, so even a loop
// that never runs depends on the data; the loop's count is not folded, as a
// skipped fold of it left a word of the count alone, the same in both); a wrong
// root folds to PK.root's fold with probability 2^-32.

// The complement of the fold of the root the finished signature leads to
// (fold_root), computed from the bytes in the caller's buffer. Not inlined: a
// skipped call returns whatever r0 held, which is not that word.
__attribute__((noinline)) static uint32_t verify_word(slh_sign_session *s) {
  const size_t n = s->p->n;
  uint8_t root[SLH_MAX_N];
  for (size_t i = 0; i < sizeof(root); i++) root[i] = (uint8_t)~s->pk_root[i];
#ifdef SLH_TEST_HOOKS
  if (TEST_SKIP(1024)) {  // host tests: the verification skipped
    TEST_HIT(1024);
#if SLH_MASK_OUTPUT
    memcpy(s->vroot, root, n);
#endif
    s->vfold = ~fold_root(root, n);
    return s->vfold;
  }
#endif
#if SLH_MASK_OUTPUT
  // The caller's buffer read through the keystream; the root kept for the
  // release's key.
  const slh_unmask um = {s->mask_key, s->unit_buf};
  (void)verify_root(s->p, s->hc.vt, s->hc.pk_seed, s->pk_root, &s->mv, s->sig,
                    s->off, root, &um, true);
  memcpy(s->vroot, root, n);
  memzero(s->unit_buf, sizeof(s->unit_buf));
#else
  (void)verify_root(s->p, s->hc.vt, s->hc.pk_seed, s->pk_root, &s->mv, s->sig,
                    s->off, root, NULL, true);
#endif
  // Stored here, by the verification: a skipped call leaves PK.root's
  // complemented fold (begin), which never agrees.
  s->vfold = ~fold_root(root, n);
  return s->vfold;
}
#endif

#if WHOLE_UNITCK && !SLH_COUNT_REFUSALS
// Whether the caller changed what it was given or holds (hardening.md H6): the
// message, R or a released unit in its buffer (read through the mask)
// against pass 1's digests. Taken before the final verification, so that a
// fault on it cannot uncount the verification's detection: a refusal it
// causes releases nothing, and getting a release and evading the count
// need conflicting faults in one attempt.
static bool caller_changed(slh_sign_session *s) {
  const slh_params *p = s->p;
  size_t n = p->n;
  bool changed = !msg_unchanged(s);
  uint8_t r[SLH_MAX_N];
#if SLH_MASK_OUTPUT
  mask_xor(s->mask_key, 0, r, s->sig, n, 0x2E);
#else
  memcpy(r, s->sig, n);
#endif
  changed |= memcmp(r, s->r, n) != 0;
  memzero(r, sizeof(r));
  size_t place = n;
  for (unsigned id = 0; id < p->k + p->d; id++) {
    size_t l = unit_bytes(p, id);
#if SLH_MASK_OUTPUT
    mask_xor(s->mask_key, place, s->unit_buf, s->sig + place, l, 0xE1);
#else
    memcpy(s->unit_buf, s->sig + place, l);
#endif
    uint8_t h[32];
    uint32_t miss = MISS_UNSET;
    memset(h, UNSET_COPY, sizeof(h));
    unit_digest(id, 0, s->unit_buf, l, h, &miss);
    changed |= agree_word(h, s->unit_sha[id]) + miss != OK_WORD;
    memzero(h, sizeof(h));
    place += l;
  }
  memzero(s->unit_buf, sizeof(s->unit_buf));
  if (changed) s->changed = true;
  return changed;
}
#endif

// 0 when the set the session signed with, hashed again now through the
// session's pointer, is the key's (the digest begin copied from the key),
// else nonzero (hardening.md H24): checked where the set was used, not only
// where it was chosen, into the error word and the release key.
static uint32_t set_word(const slh_sign_session *s) {
  // The set and the backend's family (hardening.md H33), again.
  uint8_t dg[32], cm[32];
  slh_params_digest(s->p, dg);
  slh_key_commit(dg, s->hc.vt->suite, cm);
  uint32_t d = 0;
  for (size_t i = 0; i < sizeof(cm); i++) d |= cm[i] ^ s->set_digest[i];
  return d;
}

static bool final_check(slh_sign_session *s) {
  const slh_params *p = s->p;
  (void)p;
  // The set, hashed again (set_word); a difference is a fault.
  uint32_t sw = set_word(s);
#ifdef SLH_TEST_HOOKS
  if (TEST_SKIP(65536)) {  // host tests: this word zeroed
    TEST_HIT(65536);
    sw = 0;
  }
#endif
  // One fault, counted once: the verifier counts a decoding difference
  // itself, and the refusal below would count it again.
  uint32_t faults = g_faults;
  (void)faults;
  // The verdict's terms are ORed into one error word, then added to
  // OK_WORD once: summed, two of them cancelled (a corrected memory error,
  // 1, plus R's difference, all ones, is 0), and a signature under a
  // faulted R was released. An error word is 0 only if every term is.
#if WHOLE_UNITCK
  // What only a fault changes, never the caller: the second pass's count
  // and length, a memory error, R as derived twice. Counted before the
  // caller's changes are told, so none of them ends as an uncounted
  // refusal (hardening.md H5: that would be a free probe).
  uint32_t me = MEMORY_ERRORS(s);
  uint32_t e = (uint32_t)(s->a.unit ^ (uint16_t)(p->k + p->d)) |
               (uint32_t)(s->off ^ slh_sig_bytes(p)) | me | sw;
#if SLH_R_TWICE
  e |= s->r_diff;  // R as derived twice
#endif
#if !SLH_COUNT_REFUSALS
  if (e != 0) fault_detected();
  // The caller's changes, told next: refused, uncounted.
  if (caller_changed(s)) return false;
#endif
#if SLH_R_THRICE
  // R derived a third time, its search replayed (r_replay). It reads the
  // message, so it comes after the caller's changes were told: a difference
  // now is a fault, counted below, and enters the release key.
  uint32_t r3 = r_replay(s, s->r, 0x63B49Cu);
  e |= r3;
#else
  uint32_t r3 = 0;
#endif
  (void)r3;
#if SLH_HARDEN_LOCKOUT
  e |= lockout_word(true);  // still under the limits, the store read again
#endif
#if SLH_FINAL_VERIFY
  // Both words come from the session, none from a call here (hardening.md
  // H19). With two calls, one glitch over the second call left the first
  // one's word in the register the second comes from, and both checks and
  // the token agreed: PK.root folded first, a skipped verify_word (the Rust
  // small build's final step); the verification first, a skipped fold and
  // its inversion (the C Bonsai build's: 3 instructions). Now PK.root's
  // fold is begin's, and the verification stores its own: a skipped call
  // leaves vfold at PK.root's complemented fold.
  uint32_t vw = verify_word(s);
  uint32_t vr = s->pk_fold;
  e |= vw ^ vr;
  // Checked again, and the token built, from the session's words.
  const volatile uint32_t *vw2 = &s->vfold, *vr2 = &s->pk_fold;
#endif
  // The memory errors again, after the slow part (the caller's changes,
  // the store, the verification): an error raised there is a fault too,
  // counted below, not only a spoiled token (an uncounted refusal: hardening.md
  // H5).
  uint32_t me2 = MEMORY_ERRORS(s);
  e |= me2;
  uint32_t w = OK_WORD + e;
  // The second check compares with OK_WORD read from memory (as in
  // run_unit_checked: as a literal the optimizer compared it with the
  // register of the first check).
  static const volatile uint32_t ok_word = OK_WORD;
  volatile uint32_t w2 = w;
  bool ok = w == OK_WORD && units_done(s, &s->a) && w2 == ok_word;
#if SLH_FINAL_VERIFY
  ok = ok && *vw2 == *vr2;
#endif
#if !SLH_COUNT_REFUSALS
  // Every unit agreed with its first pass, nothing above differed, and the
  // signature does not verify, or memory flipped while it was checked: a
  // fault (with SLH_COUNT_REFUSALS the step counts it), once.
#if SLH_FINAL_VERIFY
  if ((vw != vr || (me2 | r3) != 0) && g_faults == faults) fault_detected();
#else
  if ((me2 | r3) != 0 && g_faults == faults) fault_detected();
#endif
#endif
#if SLH_MASK_OUTPUT
  // The release key's word (hardening.md H1): the error word itself, every
  // term of the verdict as this check saw it. It held only what a verifying
  // signature does not show (R, memory errors, the set): the lockout and
  // the pass's counts then gated the bytes through one branch.
  // The set and backend recomputed once more for it (hardening.md H33): the
  // error word's term (sw) and this one come from two computations, so a
  // fault that zeroes one still leaves the release key wrong.
  s->rel_e = e | set_word(s);
#endif
  if (ok) {  // the token, gated by value as well
#if SLH_FINAL_VERIFY
    s->checked_w = token_word(w2, *vw2, *vr2, MEMORY_ERRORS(s));
#else
    s->checked_w = token_word(w2, 0, 0, MEMORY_ERRORS(s));
#endif
  }
  return ok;
#else
#if !SLH_COUNT_REFUSALS
  // The message, told first (hardening.md H4): changed, refused uncounted.
  if (!msg_unchanged(s)) return false;
#endif
  uint8_t second[32];
  sha256_Raw(s->sig, s->off, second);
  // The passes' difference as an error word: agree_word's offset from
  // OK_WORD (d * an odd constant, 0 only for d = 0).
  uint32_t e = (agree_word(second, s->first) - OK_WORD) | sw;
#if SLH_HARDEN_COUNTS
  // The second pass did every unit once.
  e |= (uint32_t)(s->a.unit ^ (uint16_t)(p->k + p->d)) |
       (uint32_t)(s->off ^ slh_sig_bytes(p));
#endif
#if SLH_HARDEN_INFECT
  // The buffer is the signature infected by any difference, so a skipped
  // verdict releases noise.
  infect(&s->hc, s->nonce, s->first, second, s->sig, s->off);
#endif
  if (TEST_SKIP(2)) {
    e = 0;
    TEST_HIT(2);
  }
  // No memory error during the signature (read again for the token).
  e |= MEMORY_ERRORS(s);
#if SLH_R_TWICE
  e |= s->r_diff;  // R as derived twice
#endif
#if SLH_R_THRICE
  e |= r_replay(s, s->sig, 0x63B49Cu);  // and a third time
#endif
#if SLH_HARDEN_LOCKOUT
  e |= lockout_word(true);  // still under the limits, the store read again
#endif
#if SLH_HAVE_VERIFY
  // The verification's verdict as two folds that must agree (verify_word),
  // in the error word too, so that the token carries it in w2 (token_word);
  // both from the session (see the per-root branch).
  uint32_t vw = verify_word(s);
  uint32_t vr = s->pk_fold;
  const volatile uint32_t *vw2 = &s->vfold, *vr2 = &s->pk_fold;
  e |= vw ^ vr;
#endif
  uint32_t w = OK_WORD + e;
  static const volatile uint32_t ok_word = OK_WORD;
  volatile uint32_t w2 = w;  // checked again, from memory
  bool ok = w == OK_WORD;
  bool faulty = !ok;
  // The memory errors again, after the verification (counted below).
  uint32_t me2 = MEMORY_ERRORS(s);
  // Checked again: one skipped comparison does not release it.
  ok = ok && units_done(s, &s->a) && w2 == ok_word && me2 == 0;
#if SLH_HAVE_VERIFY
  ok = ok && *vw2 == *vr2;
  // The passes agreed and the signature does not verify: a fault too.
  faulty = faulty || vw != vr;
#endif
  faulty = faulty || me2 != 0;
  memzero(second, sizeof(second));
#if SLH_COUNT_REFUSALS
  (void)faulty;  // the step counts the refusal
#else
  // The message was checked before the comparison (above): a difference
  // now is a fault.
  if (faulty && g_faults == faults) fault_detected();
#endif
  if (ok) {  // the token, gated by value as well
#if SLH_HAVE_VERIFY
    s->checked_w = token_word(w2, *vw2, *vr2, MEMORY_ERRORS(s));
#else
    s->checked_w = token_word(w2, 0, 0, MEMORY_ERRORS(s));
#endif
  }
  return ok;
#endif
}
#endif

// A refusal of a started session: counted (once per step).
#if SLH_COUNT_REFUSALS
#define REFUSED() fault_detected()
#else
#define REFUSED() ((void)0)
#endif

static int step_body(slh_sign_session *s);

int slh_sign_step(slh_sign_session *s) {
#if SLH_MEMORY_CHECK
  slh_memory_begin();
  uint32_t faults = g_faults;
  // What the earlier windows saw: a step that ends the session zeroes it.
  uint32_t before = s->active ? s->mem_err : 0;
#endif
  int r = step_body(s);
#if SLH_MEMORY_CHECK
  uint32_t e = slh_memory_end() | before;
  if (s->active) {
    s->mem_err |= e;
  } else if (e != 0 && g_faults == faults) {
    // The step ended the session with a memory error in its window, and
    // counted nothing for it: counted here (hardening.md H27). It was
    // dropped with the session: a double-bit flip made at the same step
    // boundary in both passes was never counted.
    fault_detected();
  }
#endif
  return r;
}

static int step_body(slh_sign_session *s) {
  if (!s->active) return -1;
#if SLH_HARDEN_LOCKOUT
  // The lockout read at every step too (hardening.md H3): reached since begin
  // (by this session's or another's detection), the session ends,
  // uncounted (the detections were counted).
  if (lockout_word(false) != 0) {
    if (s->sig != NULL && session_intact(s)) {
      memzero(s->sig, slh_sig_bytes(s->p));
    }
    memzero(s, sizeof(*s));
    return -1;
  }
#endif
  if (!session_intact(s)) {
    fault_detected();
    // Wiped only through pointers that are still the ones begin set: a
    // flipped sig would zero memory elsewhere.
    if (s->sig != NULL && ((uintptr_t)s->p ^ s->p_inv) == UINTPTR_MAX &&
        ((uintptr_t)s->sig ^ s->sig_inv) == UINTPTR_MAX) {
      memzero(s->sig, slh_sig_bytes(s->p));
    }
    memzero(s, sizeof(*s));
    return -1;
  }
  const slh_params *p = s->p;
#if SLH_COUNT_REFUSALS
  g_counted = 0;
  g_pending = PENDING_W;  // cleared only by a step that completes
#endif
  unsigned step = s->step;
  bool ok = true;
#if SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP
  if (s->mode_w == REDUNDANT_W) {
    step %= s->pass_steps;  // the second pass repeats the first
  }
#endif
  // The step says how many units; each pass's count says which.
  if (step < s->fors_steps && s->fors_steps == 1) {
    for (unsigned i = 0; i < p->k && ok; i++) ok = run_unit(s);
  } else {
    ok = run_unit(s);
  }
  if (!ok) {
    REFUSED();
    memzero(s->sig, slh_sig_bytes(p));
    memzero(s, sizeof(*s));
    return -1;
  }
  s->done += step_units(s, s->step);
  s->step++;
#if SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP
  if (s->mode_w == REDUNDANT_W && s->step == s->steps && !final_check(s)) {
#ifdef SLH_TEST_HOOKS
    if (TEST_SKIP(64)) {  // the refusal skipped: what is released then
      TEST_HIT(64);
    } else
#endif
    {
      REFUSED();
      memzero(s->sig, slh_sig_bytes(p));
      memzero(s, sizeof(*s));
      return -1;
    }
  }
#if SLH_MASK_OUTPUT
  if (s->mode_w == REDUNDANT_W && s->step == s->steps) {
    // The release, in this step (finish is a call the caller times): the
    // buffer unmasked with the key of the root the final verification
    // computed. It equals the mask's only if that root is PK.root, so a
    // skipped check (its root left at ~PK.root) or a signature that does
    // not verify comes out as keystream noise, not as a faulty signature.
    // The key also takes what only a fault changes and a verifying signature
    // does not show: R as derived twice and the memory errors, the word the
    // final check stored (rel_e, an error until then). Each entered the
    // final check's verdict, but that is one branch: skipped, a valid
    // signature under a faulted R (hardening.md H2) or over flipped memory
    // (hardening.md H5) came out readable. Now any of them leaves noise, by
    // value. The stored word, not a fresh read: an error raised after the token
    // was set made the key another while finish reported the full length.
    uint8_t rk[32];
    mask_key(rk, s->mask_base, s->vroot, p->n, s->rel_e);
    mask_xor(rk, 0, s->sig, s->sig, s->off, 0x96);
    memzero(rk, sizeof(rk));
    memzero(s->mask_base, sizeof(s->mask_base));
  }
#endif
  if (s->mode_w == REDUNDANT_W && s->step == s->pass_steps) {
    // First pass done: keep its digest, sign again into the same buffer,
    // from the message digest and the positions derived again (a message
    // changed in between fails the comparison).
    bool first_done = units_done(s, &s->a);
#if WHOLE_UNITCK
    // The first pass left only its unit digests; R comes from the session.
    const uint8_t *r = s->r;
#elif WHOLE_HASH1
    // The first pass left only its digest; the buffer still holds poison.
    sha256_Final(&s->run, s->first);
    const uint8_t *r = s->sig;
#else
    sha256_Raw(s->sig, s->off, s->first);
#if SLH_HARDEN_POISON
    // A unit the second pass skips leaves poison, not the first's bytes.
    memset(s->sig + p->n, POISON, s->off - p->n);
#endif
    const uint8_t *r = s->sig;
#endif
    // A random pause: the second pass starts at no fixed offset from the
    // first.
    JITTER(&s->hc, SLH_JITTER_PASS_BITS);
    // Nothing of the first pass carries over: roots and node too.
    memzero(s->a.roots, sizeof(s->a.roots));
    memzero(s->a.node, sizeof(s->a.node));
    // The digest too: a skipped redigest must not leave pass 1's, which
    // would pass in_kept and give pass 2 the same positions unchecked.
    memzero(s->a.digest, sizeof(s->a.digest));
    s->a.unit = 0;
    s->a.fors_done = 0;
    bool drawn = true;
#if SLH_SHUFFLE_FORS
    // No order until one is drawn. The session still held pass 1's, a valid
    // one: a skipped draw here had pass 2 build its trees in pass 1's
    // order, and the same fault at the same moment of both passes landed on
    // the same tree every time, not 1 time in k. Left undrawn it now names
    // no tree, refused and counted at the first FORS unit.
    memset(s->fors_perm, 0xFF, sizeof(s->fors_perm));
#ifdef SLH_TEST_HOOKS
    if (TEST_SKIP(32768)) {  // host tests: the second pass's draw skipped
      TEST_HIT(32768);
    } else
#endif
      drawn = shuffle(s->fors_perm, p->k);  // the second pass's own order
    TEST_ORDER(1, s->fors_perm, p->k);
#endif
#if !SLH_COUNT_REFUSALS
    // The message checked before pass 2 derives anything from it (hardening.md
    // H4): changed, the caller's doing, refused uncounted; unchanged, every
    // difference after this is a fault.
    if (!msg_unchanged(s)) {
      memzero(s->sig, slh_sig_bytes(p));
      memzero(s, sizeof(*s));
      return -1;
    }
#endif
    bool again =
        drawn && first_done && steps_redigest(s, &s->a, r, s->pk_root, &s->mv);
    if (!again) {
#if SLH_COUNT_REFUSALS
      REFUSED();
#else
      fault_detected();
#endif
      memzero(s->sig, slh_sig_bytes(p));
      memzero(s, sizeof(*s));
      return -1;
    }
#if SLH_R_TWICE
    // R derived again (SLH_R_TWICE), against the R pass 1 used.
    s->r_diff = TEST_SKIP(512) ? s->r_diff : r_replay(s, r, 0xC32D59u);
#ifdef SLH_TEST_HOOKS
    if (TEST_SKIP(512)) TEST_HIT(512);  // host tests: the store skipped
#endif
#endif
    s->off = p->n;
  }
#endif
#if SLH_COUNT_REFUSALS
  g_pending = 0;  // the step completed
#endif
  return s->step < s->steps ? 1 : 0;
}

size_t slh_sign_finish(slh_sign_session *s) {
  // Every unit signed once (both passes, per step), the whole signature.
  bool done = s->active && session_intact(s) && s->step == s->steps &&
              units_done(s, &s->a) && s->off == slh_sig_bytes(s->p);
#if SLH_HAVE_REDUNDANT && SLH_REDUNDANT_PER_STEP
  done = done && (s->mode_w != REDUNDANT_W || units_done(s, &s->b));
#elif SLH_HAVE_REDUNDANT
  // The final comparison passed: its token, not the step count, read twice
  // from memory.
  volatile const uint32_t *tok = &s->checked_w;
  done = done && (s->mode_w != REDUNDANT_W || *tok == CHECKED_W);
#endif
  // An unfinished signature in the signer's own buffer is wiped; a
  // caller's buffer (single or per-step mode) holds only what steps
  // released, and its pointer may be stale by now.
#if SLH_COUNT_REFUSALS
  // Finished before its last step (slh_sign_abort cancels): a refusal.
  if (!done && s->active) {
    g_counted = 0;
    fault_detected();
  }
#elif SLH_MEMORY_CHECK
  // Finished early with memory errors collected (hardening.md H27).
  if (!done && s->active && s->mem_err != 0) fault_detected();
#endif
#if SLH_MEMORY_CHECK
  // Done, with a memory error raised after the final check (the release
  // runs in the last step, after it; the last window closed later): counted
  // and refused, as the released bytes may be wrong (hardening.md H27). A
  // flag present at the final check already refused there.
  if (done && s->active && s->mem_err != 0) {
    fault_detected();
    done = false;
    memzero(s->sig, slh_sig_bytes(s->p));
  }
#endif
  if (!done && s->active && secure_output(s)) {
    memzero(s->sig, slh_sig_bytes(s->p));
  }
  size_t len = done ? s->off : 0;
#if SLH_HAVE_REDUNDANT && !SLH_REDUNDANT_PER_STEP
  if (s->mode_w == REDUNDANT_W && *tok != CHECKED_W) len = 0;
#endif
  memzero(s, sizeof(*s));
  return len;
}

void slh_sign_abort(slh_sign_session *s) {
#if SLH_MEMORY_CHECK
  // Memory errors the session collected and no final check will count
  // (hardening.md H27).
  if (s->active && s->mem_err != 0) fault_detected();
#endif
  if (s->active && secure_output(s)) memzero(s->sig, slh_sig_bytes(s->p));
  memzero(s, sizeof(*s));
}

bool slh_sign_set_output(slh_sign_session *s, uint8_t *sig) {
  // A whole-signature redundant session writes only to the signer's own
  // buffer: two separate checks refuse to repoint it.
  if (!s->active || secure_output(s)) return false;
  if (s->mode_w == REDUNDANT_W && !SLH_REDUNDANT_PER_STEP && !WHOLE_UNITCK) {
    return false;
  }
  s->sig = sig;
  s->sig_inv = ~(uintptr_t)sig;
  return true;
}

// ---------------------------------------------------------------------------
// Key generation in steps (slh_sign.h): the top layer's kept leaves into
// the cache, a slice per step, the last also hashing the root from it.
// ---------------------------------------------------------------------------

#define KEYGEN_STEPS 8

// Leaves [first, end) of step i of s->steps, over the 2^live kept leaves.
static uint32_t keygen_slice_end(const slh_keygen_session *s, unsigned i) {
  uint32_t leaves = (uint32_t)1 << s->p->live[s->p->d - 1];
  return (uint32_t)(((uint64_t)leaves * (i + 1)) / s->steps);
}

static uint32_t keygen_step_units(const slh_keygen_session *s, unsigned i) {
#if !SLH_PROGRESS_BY_WORK
  (void)s;
  (void)i;
  return 1;
#else
  const slh_params *p = s->p;
  uint32_t first = i == 0 ? 0 : keygen_slice_end(s, i - 1);
  uint32_t u = (keygen_slice_end(s, i) - first) * wots_leaf_units(p);
  if (i + 1u == s->steps) {
    u += tree_units(p->live[p->d - 1], p->height[p->d - 1], 0);
  }
  return u;
#endif
}

bool slh_keygen_begin(slh_keygen_session *s, const slh_params *p,
                      const slh_hash_vt *vt, const uint8_t *seed,
                      uint8_t *top_cache) {
  memzero(s, sizeof(*s));
  if (top_cache == NULL) return false;
  // Only an admissible set and backend, before any call through the
  // backend (hardening.md H24, H33); finish records both in the key.
  uint8_t dg[32];
  if (slh_params_inadmissible(p, dg) != 0 || slh_backend_inadmissible(vt) != 0) {
    return false;
  }
  bool ok = keygen_key(p, vt, &s->key, &s->hc, seed);
  if (!ok) {
    memzero(s, sizeof(*s));
    return false;
  }
  uint32_t leaves = (uint32_t)1 << p->live[p->d - 1];
  s->p = p;
  s->top_cache = top_cache;
  s->steps = (uint16_t)(leaves < KEYGEN_STEPS ? leaves : KEYGEN_STEPS);
  for (unsigned i = 0; i < s->steps; i++) s->total += keygen_step_units(s, i);
  s->active = true;
  return true;
}

int slh_keygen_step(slh_keygen_session *s) {
  if (!s->active || s->step >= s->steps) {
    memzero(s, sizeof(*s));
    return -1;
  }
  const slh_params *p = s->p;
  unsigned top = p->d - 1u;
  uint32_t end = keygen_slice_end(s, s->step);
  // The cache is the caller's: only written. PK.root comes from the
  // leaves as computed here, folded in this session (treehash), never
  // from the cache read back.
  slh_adrs a;
  slh_adrs_init(&a, s->hc.vt->adrs_layout);
  slh_adrs_set_layer(&a, top);
  slh_adrs_set_type(&a, SLH_ADRS_TREE);
  for (uint32_t idx = s->next; idx < end; idx++) {
    uint8_t node[SLH_MAX_N], pair[2 * SLH_MAX_N];
    slh_wots_leaf(&s->hc, node, &p->wots, top, 0, idx);
    memcpy(s->top_cache + (size_t)idx * p->n, node, p->n);
    unsigned h = 0;
    while (s->th_sp > 0 && s->th_h[s->th_sp - 1] == h) {
      memcpy(pair, s->th[s->th_sp - 1], p->n);
      memcpy(pair + p->n, node, p->n);
      tree_node(&s->hc, node, pair, &a, h + 1, 0, idx >> (h + 1));
      s->th_sp--;
      h++;
    }
    memcpy(s->th[s->th_sp], node, p->n);
    s->th_h[s->th_sp++] = (uint8_t)h;
  }
  if (s->step + 1u == s->steps) {
    if (s->th_sp != 1 || s->th_h[0] != p->live[top]) {
      memzero(s, sizeof(*s));
      return -1;
    }
    memcpy(s->key.pk_root, s->th[0], p->n);
    // False: a surrogate derived two ways differed (counted): no key.
    if (!prune_up(p, &s->hc, top, 0, s->key.pk_root, NULL)) {
      memzero(s, sizeof(*s));
      return -1;
    }
  }
  s->next = end;
  s->done += keygen_step_units(s, s->step);
  s->step++;
  return s->step < s->steps ? 1 : 0;
}

bool slh_keygen_finish(slh_keygen_session *s, slh_key *key) {
  bool ok = s->active && s->step == s->steps;
  if (ok) {
    *key = s->key;
    // The set and backend family the key was made for (it had none: a
    // stepped key was refused at signing until bound; hardening.md H33).
    ok = slh_key_bind(s->p, s->hc.vt, key);
  }
  memzero(s, sizeof(*s));
  return ok;
}

void slh_keygen_abort(slh_keygen_session *s) { memzero(s, sizeof(*s)); }
