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
  // A cached top tree: the leaf that signs is still computed (xmss_leaf).
  if (cached) sign += wots_leaf_units(p);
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
// The redundant computation
// ---------------------------------------------------------------------------

#if SLH_HAVE_REDUNDANT
// Every secret before the unit buffer, only public values after it
// (slh_sign_session): a unit copied out with a wrong length carries no key
// bytes.
_Static_assert(offsetof(slh_sign_session, hc) + sizeof(slh_hash_ctx) <=
                   offsetof(slh_sign_session, unit_buf),
               "the hash context lies before the unit buffer");
_Static_assert(offsetof(slh_sign_session, r_sk_prf) + SLH_MAX_SK <=
                   offsetof(slh_sign_session, unit_buf),
               "SK.prf lies before the unit buffer");
#if SLH_R_TWICE
_Static_assert(offsetof(slh_sign_session, r_opt) + SLH_MAX_N <=
                   offsetof(slh_sign_session, unit_buf),
               "SK.prf and opt_rand lie before the unit buffer");
#endif
_Static_assert(offsetof(slh_sign_session, a) >=
                   offsetof(slh_sign_session, unit_buf) + SLH_SIGN_UNIT_MAX,
               "the pass (public) follows the unit buffer");
#endif

__attribute__((weak)) void slh_memory_begin(void) {}

__attribute__((weak)) uint32_t slh_memory_end(void) { return 0; }

// Host tests: faults the hash wrapper cannot inject: bit 128 pass 1's
// derivation of R, bit 2048 the top unit's root (computed wrong), bit 4096
// the hash context set up from a wrong SK.seed, bit 8192 the session's
// pointer to the set changed after begin's checks.
// slh_test_hits: the bits whose hooks acted (a test checks its fault was
// injected).
#ifdef SLH_TEST_HOOKS
uint32_t slh_test_skip, slh_test_hits;
#define TEST_SKIP(bit) ((slh_test_skip & (bit)) != 0)
#define TEST_HIT(bit) (slh_test_hits |= (bit))
#else
#define TEST_SKIP(bit) 0
#define TEST_HIT(bit) ((void)0)
#endif

// R for candidate c (grinding: the pruned sets try candidates until the
// digest's leaves are kept), from SK.prf, opt_rand and the message: the
// base once per grind (r_base: PRF_msg, or ZIP 274's keyed state), then
// each candidate (r_candidate: ZIP 274's own keyed hash; leanSPHINCS-160's
// R0 + c, big-endian modulo 2^(8 n); else c XORed into the last bytes).
#ifdef SLH_TEST_HOOKS
// Host tests: the message's absorption skipped in the next slh_test_r_skip
// derivations of R (the same skip at the same instruction of each),
// slh_test_r_skipped counting them; slh_test_r_reject makes pass 1's search
// pass over its first acceptable candidate.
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
// as pass 2 starts (r_replay).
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

// R, the message digest and the positions into the session. R is not
// written to the caller here (slh_sign_begin and the switch to pass 2 do).
static bool steps_digest(slh_sign_session *s, const slh_params *p,
                         const slh_key *key, const slh_msgv *mv,
                         const uint8_t *opt_rand, uint8_t *r_out) {
  size_t n = p->n;
  uint8_t rc[SLH_MAX_N];
  uint32_t c = 0;
  // Poisoned, not left to the stack: a skipped derivation or copy gives a
  // value pass 2's derivation (another poison) does not repeat.
  bool found = r_search(p, &s->hc, key, opt_rand, mv, 0x3AD2A6u, true, rc,
                        s->a.digest, &c);
  if (found) {
    memcpy(r_out, rc, n);
#if SLH_R_TWICE
    s->r_cand = c;
#endif
  }
  memzero(rc, sizeof(rc));
  return found;
}

#if SLH_R_TWICE
// R derived again, from fresh state: its search replayed from candidate 0
// through the routine begin searched with (r_search). 0 only if the search
// ends at the candidate pass 1 took (r_cand), with the R both passes sign
// with (`r1`) and the digest pass 2 signs with; anything else, a search
// that found nothing included, is a difference.
//   Called at the switch to pass 2 (SLH_R_TWICE, shared-values.md: one
// fault that made R a constant gave valid signatures under an R the
// attacker knows) and once more as pass 2 starts (SLH_R_THRICE).
// The first two derivations are the same instructions at two moments the
// request fixes, so one skip repeated in both (the message's absorption, a
// block's compression) left them agreeing on an R that does not depend on
// the message; the third then still derives the real R, and all three must
// agree. Each replays the whole search: a fault that made pass 1 pass over
// its first acceptable candidate (a valid signature under the next) has to
// be repeated in both replays.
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
      r_search(p, &s->hc, &k, s->r_opt, &s->mv, poison, false, rc, dg, &c) ? 0
                                                                           : 1;
  d |= c ^ s->r_cand;  // the first acceptable candidate is the one taken
  volatile size_t i;
  for (i = 0; i < n; i++) d |= (uint32_t)(rc[i] ^ r1[i]);
  d |= (uint32_t)(i ^ n);  // each loop ran to its end
  for (i = 0; i < m; i++) d |= (uint32_t)(dg[i] ^ s->a.digest[i]);
  d |= (uint32_t)(i ^ m);
  memzero(&k, sizeof(k));
  memzero(rc, sizeof(rc));
  memzero(dg, sizeof(dg));
  return d;
}
#endif

#if SLH_HAVE_REDUNDANT
// The message digest and the positions derived again from R, for a
// redundant second pass: a fault on the ones the first pass used shows as
// a difference between the passes.
static bool steps_redigest(slh_sign_session *s, slh_sign_pass *ps,
                           const uint8_t *r, const uint8_t *pk_root,
                           const slh_msgv *mv) {
  const slh_params *p = s->p;
  positions pos;
  h_msg(p, &s->hc, r, pk_root, mv, ps->digest, digest_bytes(p));
  parse_positions(p, ps->digest, &pos);
  return in_kept(p, &pos);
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

static bool session_intact(const slh_sign_session *s);
static bool begin_body(slh_sign_session *s, const slh_params *p,
                       const slh_hash_vt *vt, const slh_key *key,
                       const uint8_t *pre, size_t pre_len, const uint8_t *msg,
                       size_t msg_len, const uint8_t *opt_rand,
                       const uint8_t *top_cache, uint8_t *sig,
                       slh_sign_steps steps);

// Each operation of a session is a window of the memory check (slh_sign.h,
// slh_memory_begin): an error in it refuses the signature as the operation
// ends; nothing between the operations is seen.
bool slh_sign_begin_pre(slh_sign_session *s, const slh_params *p,
                        const slh_hash_vt *vt, const slh_key *key,
                        const uint8_t *pre, size_t pre_len, const uint8_t *msg,
                        size_t msg_len, const uint8_t *opt_rand,
                        const uint8_t *top_cache, uint8_t *sig,
                        slh_sign_steps steps) {
#if SLH_MEMORY_CHECK
  slh_memory_begin();
#endif
  bool ok = begin_body(s, p, vt, key, pre, pre_len, msg, msg_len, opt_rand,
                       top_cache, sig, steps);
#if SLH_MEMORY_CHECK
  if (slh_memory_end() != 0 && ok) {
    memzero(sig, p->n);  // R, written by steps_digest
    memzero(s, sizeof(*s));
    ok = false;
  }
#endif
  return ok;
}

static bool begin_body(slh_sign_session *s, const slh_params *p,
                       const slh_hash_vt *vt, const slh_key *key,
                       const uint8_t *pre, size_t pre_len, const uint8_t *msg,
                       size_t msg_len, const uint8_t *opt_rand,
                       const uint8_t *top_cache, uint8_t *sig,
                       slh_sign_steps steps) {
  memzero(s, sizeof(*s));
  const slh_msgv mv = msgv(pre, pre_len, msg, msg_len);
  // The parameter set (key-binding.md): stored first, then checked as
  // stored, and only the stored pointer used from here on, so that what is
  // checked is what every computation reads (a fault between a check of the
  // argument and its store went unseen: the store's own pointer then made
  // p_inv). Admissible (one of the build's sets, with its digest) and the
  // key's (the digest keygen recorded): a set the key was not made for is
  // refused. The last step hashes it again.
  // The backend the same, before any call through it
  // (key_ctx, below, is the first): stored, read back, one of the build's
  // tables, and its function family the key's.
  s->p = p;
  s->hc.vt = vt;
  p = *(const slh_params *const volatile *)&s->p;
  vt = *(const slh_hash_vt *const volatile *)&s->hc.vt;
  // Their complements now, before the checks: made at the end of begin, a
  // pointer changed after the checks got a complement that agreed with it,
  // one fault; now such a change disagrees with its complement, at the end
  // of begin and at every step.
  s->p_inv = ~(uintptr_t)p;
  s->vt_inv = ~(uintptr_t)vt;
  if (!slh_params_valid(p)) return false;
  {
    uint8_t dg[32], cm[32];
    uint32_t bad =
        slh_params_inadmissible(p, dg) | slh_backend_inadmissible(vt);
    // And the key's SK.prf, the one R is derived from, the record's
    // (slh_key_commit says why).
    slh_key_commit(dg, bad == 0 ? vt->suite : 0, key->sk_prf, sk_len(p), cm);
    for (size_t i = 0; i < sizeof(cm); i++) bad |= cm[i] ^ key->set_digest[i];
    if (bad != 0) {
      memzero(s, sizeof(*s));
      return false;
    }
    memcpy(s->set_digest, key->set_digest, sizeof(s->set_digest));
  }
#ifdef SLH_TEST_HOOKS
  if (TEST_SKIP(8192)) {  // host tests: the pointer changed after the checks
    s->p = (const slh_params *)((uintptr_t)s->p ^ 4u);
    TEST_HIT(8192);
  }
#endif
  // A build that ships a signer can refuse anything but redundant signing.
  if (SLH_REQUIRE_REDUNDANT && !(steps & SLH_STEPS_REDUNDANT)) return false;
  if ((steps & ~(SLH_STEPS_FORS_ONCE | SLH_STEPS_REDUNDANT)) != 0 ||
      ((steps & SLH_STEPS_REDUNDANT) && !SLH_HAVE_REDUNDANT)) {
    return false;
  }
  if (!key_ctx(&s->hc, p, vt, key)) return false;
#ifdef SLH_TEST_HOOKS
  if (TEST_SKIP(4096)) {  // host tests: the context holds a wrong SK.seed
    slh_key wrong = *key;
    wrong.sk_seed[0] ^= 1;
    if (!key_ctx(&s->hc, p, vt, &wrong)) return false;
    memzero(&wrong, sizeof(wrong));
    TEST_HIT(4096);
  }
#endif
  size_t n = p->n;
  uint8_t r[SLH_MAX_N];  // R as derived
  bool found = steps_digest(s, p, key, &mv, opt_rand, r);
  if (!found) {
    memzero(r, sizeof(r));
    memzero(s, sizeof(*s));
    return false;
  }
  // A single pass writes R now. A redundant signature writes it as the
  // second pass starts, after R was derived again (SLH_R_TWICE): a
  // faulted first derivation can leave SK.prf itself in R (PRF_msg's
  // Keccak permutation skipped: the output is the input), so until R is
  // confirmed nothing derived from the key is in the caller's buffer.
  if (!(SLH_HAVE_REDUNDANT && (steps & SLH_STEPS_REDUNDANT))) {
    memcpy(sig, r, n);
  }
  s->top_cache = top_cache;
  memcpy(s->pk_root, key->pk_root, n);
  s->sig = sig;
  s->off = n;
  s->fors_steps = (steps & SLH_STEPS_FORS_ONCE) ? 1 : p->k;
  s->pass_steps = (uint16_t)(s->fors_steps + p->d);
  s->steps = s->pass_steps;
#if SLH_HAVE_REDUNDANT
  if (steps & SLH_STEPS_REDUNDANT) {
    s->redundant = true;
    s->steps = (uint16_t)(2 * s->pass_steps);
    s->mv = mv;
    // SK.prf, which set_word holds to the key's record again, and R's
    // replays take.
    memcpy(s->r_sk_prf, key->sk_prf, sizeof(s->r_sk_prf));
#if SLH_R_TWICE
    // What else pass 2 derives R again from.
    if (opt_rand != NULL) memcpy(s->r_opt, opt_rand, n);
#endif
    memcpy(s->r, r, n);
  }
#endif
  memzero(r, sizeof(r));
  // The complements were made before the checks (above): the pointers must
  // still agree with them, not be agreed with again here.
  if (!session_intact(s)) {
    memzero(s, sizeof(*s));
    memzero(sig, n);  // R, if a single pass wrote it
    return false;
  }
  for (unsigned i = 0; i < s->steps; i++) s->total += step_units(s, i);
  s->active = true;
  return true;
}

// Layer j's tree and leaf, read from the pass's own digest each time (not
// kept: a fault on the digest changes them in that pass alone), and read a
// second way (positions_diff): a difference refuses.
static bool pass_pos(const slh_params *p, const slh_sign_pass *ps, unsigned j,
                     uint64_t *tree, uint32_t *leaf) {
  positions pos;
  parse_positions(p, ps->digest, &pos);
  *tree = pos.tree[j];
  *leaf = pos.leaf[j];
#if SLH_DECODE_TWICE
  if (positions_diff(p, ps->digest, &pos) != 0) {
    return false;
  }
#endif
  return true;
}

// The FORS public key: T over the pass's k roots.
static void fors_pk(const slh_sign_session *s, const slh_sign_pass *ps,
                    const slh_adrs *roots, uint8_t *out) {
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
#ifdef SLH_TEST_HOOKS
  if (slh_test_repeat & 8) {  // host tests: the index changed, in each pass
    leaf ^= 1;
    slh_test_repeat_hits |= 8;
  }
#endif
#if SLH_DECODE_TWICE
  // The tree's index read a second way, as the digits and the positions
  // are: both passes read it by the same instructions, so a fault whose
  // result depends only on its input gives them the same wrong index, and
  // they agree on the secret of another leaf.
  if (bits_slow(ps->digest, (size_t)i * p->a, p->a) != leaf) return false;
#endif
  uint32_t offset = i << p->a;
  bool bulk = fts_bulk(p, &s->hc);
  if (!bulk) fts_secret(&s->hc, t0, l0, offset + leaf, out);
  if (!fts_tree_slot(&s->hc, ps->roots[i], p->a, t0, l0, offset, bulk, out + n,
                     leaf, bulk ? out : NULL)) {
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
  if (last) {  // the pass's last tree: every root is in
    slh_adrs roots;
    fts_adrs(&s->hc, &roots, SLH_ADRS_FORS_ROOTS, t0, l0);
    fors_pk(s, ps, &roots, ps->node);
  }
  return true;
}

// Unit u of a pass: FORS tree u (u < k), else layer u - k (its WOTS
// signature of the pass's node, its auth path, and the node replaced by
// the layer's root).
static size_t unit_bytes(const slh_params *p, unsigned u) {
  if (u < p->k) return (size_t)(p->a + 1) * p->n;
  return wots_sig_bytes(p) + (size_t)p->height[u - p->k] * p->n;
}

// The pass's next unit into out (at most room bytes), its length in *len.
static bool unit(slh_sign_session *s, slh_sign_pass *ps, uint8_t *out,
                 size_t room, size_t *len) {
  const slh_params *p = s->p;
  unsigned u = ps->unit;
  if (u >= p->k + p->d) return false;  // every unit done: none repeats
  size_t l = unit_bytes(p, u);
  if (l > room) return false;
  ps->unit = (uint16_t)(u + 1);
  *len = l;
  if (u < p->k) return fors_unit(s, ps, u, out, u + 1u == p->k);
  unsigned j = u - p->k;
  bool top = j + 1u == p->d;
  uint64_t tree;
  uint32_t leaf;
  if (!pass_pos(p, ps, j, &tree, &leaf)) return false;
  if (!wots_sign(p, &s->hc, j, tree, leaf, ps->node, out)) {
    return false;
  }
  uint8_t *auth = out + wots_sig_bytes(p);
  if (!top) {
    layer_root(p, &s->hc, j, tree, leaf, auth, ps->node, NULL, NULL);
    return true;
  }
  // The top layer: its path (from the cache, or rebuilt) is released only
  // if it leads to PK.root, so a wrong cached node never leaves; and the
  // leaf that signs is always computed from the session's key (xmss_leaf),
  // so a wrong SK.seed there never signs either.
  uint8_t path[SLH_MAX_TREE_H * SLH_MAX_N];
  layer_root(p, &s->hc, j, tree, leaf, path, ps->node, NULL, s->top_cache);
#ifdef SLH_TEST_HOOKS
  if (TEST_SKIP(2048)) {  // host tests: the top root computed wrong
    ps->node[0] ^= 1;
    TEST_HIT(2048);
  }
#endif
  bool ok = memcmp(ps->node, s->pk_root, p->n) == 0;
  if (ok) memcpy(auth, path, (size_t)p->height[j] * p->n);
  memzero(path, sizeof(path));
  return ok;
}

// Whether a pass has done every unit, exactly once each.
static bool units_done(const slh_sign_session *s, const slh_sign_pass *ps) {
  return ps->unit == s->p->k + s->p->d;
}

#if SLH_HAVE_REDUNDANT
// The bytes of a unit's digest the passes are compared by, its first
// (SLH_UNIT_SHA_LEN, slh_config.h).
#define DIGEST_LEN SLH_UNIT_SHA_LEN

// SHA-256 of a unit's index and bytes: passes that computed different
// units differ even where the bytes would not.
static void unit_digest(uint16_t u, const uint8_t *out, size_t len,
                        uint8_t digest[32]) {
  SHA256_CTX c;
  uint8_t ub[2] = {(uint8_t)(u >> 8), (uint8_t)u};
  sha256_Init(&c);
  sha256_Update(&c, ub, sizeof(ub));
  sha256_Update(&c, out, len);
  sha256_Final(&c, digest);
}

// Recomputation with per-root comparison: Genet's two passes (TCHES 2023),
// each unit's root compared before release (Castelnovi, Martinelli, Prest
// 2018; BIP 363).
// A unit of either pass through the unit buffer. The first pass keeps its
// digest; the second compares its own with it and only then writes the unit
// to sig. Nothing of a unit that differs leaves the session.
static bool run_unit_checked(slh_sign_session *s, size_t room) {
  const slh_params *p = s->p;
  bool second = s->step >= s->pass_steps;
  uint16_t u = s->a.unit;
  if (u >= p->k + p->d) return false;  // every unit done: none repeats
  size_t l = 0;
  bool ok = unit(s, &s->a, s->unit_buf, sizeof(s->unit_buf), &l) && l <= room;
  if (ok) {
    uint8_t h[32];
    unit_digest(u, s->unit_buf, l, h);
    if (!second) {
      memcpy(s->unit_sha[u], h, DIGEST_LEN);
    } else if (memcmp(h, s->unit_sha[u], DIGEST_LEN) == 0) {
      memcpy(s->sig + s->off, s->unit_buf, l);
    } else {
      ok = false;  // the passes differ: a fault
    }
    memzero(h, sizeof(h));
  }
  if (ok) s->off += l;
  memzero(s->unit_buf, sizeof(s->unit_buf));
  return ok;
}
#endif

static bool run_unit(slh_sign_session *s) {
  size_t total = slh_sig_bytes(s->p);
  if (s->off > total) return false;
  size_t l = 0;
#if SLH_HAVE_REDUNDANT
  if (s->redundant) return run_unit_checked(s, total - s->off);
#endif
  // A signer that requires redundancy has no unchecked path.
  if (SLH_REQUIRE_REDUNDANT) return false;
  // The single pass: the unit straight into the caller's buffer.
  if (!unit(s, &s->a, s->sig + s->off, total - s->off, &l)) return false;
  s->off += l;
  return true;
}

// The session's pointers to the parameter set and to the hash backend as
// begin set them (key-binding.md): a flipped pointer stops signing
// instead of changing what both passes compute.
static bool session_intact(const slh_sign_session *s) {
  return ((uintptr_t)s->p ^ s->p_inv) == UINTPTR_MAX &&
         ((uintptr_t)s->hc.vt ^ s->vt_inv) == UINTPTR_MAX;
}

#if SLH_HAVE_REDUNDANT
// 0 when the set the session signed with, hashed again now through the
// session's pointer, the family its backend names and the session's
// SK.prf (the one R's replays read) are the key's (the commitment begin
// copied from the key), else nonzero (key-binding.md): checked where the
// set, the backend and SK.prf were used, not only where they were chosen.
static uint32_t set_word(const slh_sign_session *s) {
  uint8_t dg[32], cm[32];
  slh_params_digest(s->p, dg);
  slh_key_commit(dg, s->hc.vt->suite, s->r_sk_prf, sk_len(s->p), cm);
  uint32_t d = 0;
  for (size_t i = 0; i < sizeof(cm); i++) d |= cm[i] ^ s->set_digest[i];
  return d;
}
#endif

// Ends a session that refuses: the signature so far and the session zeroed.
static int refuse(slh_sign_session *s) {
  memzero(s->sig, slh_sig_bytes(s->p));
  memzero(s, sizeof(*s));
  return -1;
}

static int step_body(slh_sign_session *s);

int slh_sign_step(slh_sign_session *s) {
#if SLH_MEMORY_CHECK
  slh_memory_begin();
#endif
  int r = step_body(s);
#if SLH_MEMORY_CHECK
  // A memory error while the step ran: what it computed, wrote or kept may
  // be wrong.
  if (slh_memory_end() != 0 && r >= 0) r = refuse(s);
#endif
  return r;
}

static int step_body(slh_sign_session *s) {
  if (!s->active) return -1;
  if (!session_intact(s)) {
    // The signature is not wiped: its size would come from a pointer that
    // changed.
    memzero(s, sizeof(*s));
    return -1;
  }
  const slh_params *p = s->p;
  unsigned step = s->step;
  bool ok = true;
#if SLH_HAVE_REDUNDANT
  if (s->redundant) step %= s->pass_steps;  // the second pass repeats the first
#endif
#if SLH_HAVE_REDUNDANT
  if (s->redundant && s->step == s->pass_steps) {
    // The second pass starts: nothing is in the caller's buffer yet.
#if SLH_R_THRICE
    // R derived a third time, its search replayed, in another call than
    // the second: all three agree before anything is released.
    if (r_replay(s, s->r, 0x63B49Cu) != 0) return refuse(s);
#endif
    // R to the caller only now: the first bytes of the signature.
    memcpy(s->sig, s->r, p->n);
  }
#endif
  // The step says how many units; each pass's count says which.
  if (step < s->fors_steps && s->fors_steps == 1) {
    for (unsigned i = 0; i < p->k && ok; i++) ok = run_unit(s);
  } else {
    ok = run_unit(s);
  }
  if (!ok) return refuse(s);
  s->done += step_units(s, s->step);
  s->step++;
#if SLH_HAVE_REDUNDANT
  if (s->redundant && s->step == s->pass_steps) {
    // First pass done, every unit of it: only its unit digests carry over.
    // The second pass signs again into the unit buffer, from the message
    // digest and the positions derived again from R and the message.
    bool first_done = units_done(s, &s->a);
    memzero(&s->a, sizeof(s->a));
    if (!first_done || !steps_redigest(s, &s->a, s->r, s->pk_root, &s->mv)) {
      return refuse(s);
    }
#if SLH_R_TWICE
    // R derived again, against the R pass 1 used: a difference refuses
    // before anything is released.
    if (r_replay(s, s->r, 0xC32D59u) != 0) return refuse(s);
#endif
    // The set and the backend family the first pass computed under are the
    // key's (set_word), before the second pass releases anything.
    if (set_word(s) != 0) return refuse(s);
    s->off = p->n;
  }
  if (s->redundant && s->step == s->steps) {
    // Second pass done (no step of its own a caller could leave out):
    // every unit once and the whole signature, under the set and the
    // backend family the key was made for (set_word).
    bool whole =
        units_done(s, &s->a) && s->off == slh_sig_bytes(p) && set_word(s) == 0;
    if (!whole) return refuse(s);
  }
#endif
  return s->step < s->steps ? 1 : 0;
}

size_t slh_sign_finish(slh_sign_session *s) {
  // Every unit signed once (in both passes), the whole signature. The
  // caller's buffer holds only what the steps released, and its pointer may
  // be stale by now: an unfinished signature is not wiped here.
  bool done = s->active && session_intact(s) && s->step == s->steps &&
              units_done(s, &s->a) && s->off == slh_sig_bytes(s->p);
  size_t len = done ? s->off : 0;
  memzero(s, sizeof(*s));
  return len;
}

void slh_sign_abort(slh_sign_session *s) { memzero(s, sizeof(*s)); }

bool slh_sign_set_output(slh_sign_session *s, uint8_t *sig) {
  if (!s->active) return false;
  s->sig = sig;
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
  // backend (key-binding.md); finish records both in the key, and SK.prf.
  uint8_t dg[32];
  if (slh_params_inadmissible(p, dg) != 0 ||
      slh_backend_inadmissible(vt) != 0) {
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
    prune_up(p, &s->hc, top, 0, s->key.pk_root, NULL);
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
    // stepped key was refused at signing until bound).
    ok = slh_key_bind(s->p, s->hc.vt, s->key.sk_prf, key);
  }
  memzero(s, sizeof(*s));
  return ok;
}

void slh_keygen_abort(slh_keygen_session *s) { memzero(s, sizeof(*s)); }
