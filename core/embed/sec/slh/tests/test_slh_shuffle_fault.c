// Host experiment: what the shuffles (SLH_SHUFFLE_*) buy against the same
// fault at the same pass-relative offset in both redundant computations.
//
//   test_slh_shuffle_fault <model> <trials> <seed>
//     model: flip   one bit of the output flipped
//            skip   the call skipped: F and H return their input's first n
//                   bytes (a chain step in place: the value unchanged), PRF
//                   and T leave their output buffer as it was
//            chain  a skipped WOTS chain step (F, WOTS_HASH address): pass 1
//                   at the first chain step at or after the drawn offset,
//                   pass 2 at the same offset if a chain step runs there
//
// Hash calls (F, H, PRF, T) are counted from the start of each pass: the
// first message-digest call of pass 1 (slh_sign_begin; PRF_msg, computed
// once, is outside both passes) and the first call of pass 2 after the
// random pause between the passes (SLH_RANDOM_DELAYS). The two passes do
// not make the same number of message-digest calls before their first
// unit (pass 2 replays R's search, hardening.md H28), so a pass's units
// count from its first unit call: the same offset is the same distance
// into the units' work, which is what an attacker who triggers on a step
// gets. The leading digest calls pair by their index. Per step
// (SLH_REDUNDANT_PER_STEP), offsets count from the start of each of a part's
// two computations (A, B), the unit delays included. The pass is read from
// the signer's session (whole signature: the step; per step: the scratch,
// poisoned only for the second computation). One offset N is drawn
// uniformly over pass 1 (over all A computations); the call at N in pass 1
// (A) and at N in pass 2 (the B of the same part) are both corrupted.
//
// Each run signs deterministically (opt_rand = PK.seed), so the released
// bytes compare with the fault-free signature. Outcome: refused (nothing
// but correct bytes released), clean (the plain signature released), or a
// leak: different bytes released, by the final release or, where the
// caller's buffer receives units as they pass (per unit, per step), by any
// step before a refusal. Leaks are checked with slh_verify (the default
// build's, ref_slh_verify) and for one-time-key exposure: WOTS chain values
// below the correct digit, FORS secrets of another leaf.

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <sec/slh_sign.h>

bool ref_slh_verify(const slh_params *p, const slh_hash_vt *vt,
                    const uint8_t *pk_seed, const uint8_t *pk_root,
                    const uint8_t *msg, size_t msg_len, const uint8_t *sig,
                    size_t sig_len);

#if SLH_REDUNDANT_PER_STEP && !SLH_HARDEN_POISON
#error "the per-step pass tracking reads the scratch poison"
#endif

#define T_JITTER 7  // random delays' dummy F (slh_sign.c)
#define T_MSG_DIGEST 10
#define T_MSG_RANDOM 11
#define POISON 0x5C

enum { M_FLIP, M_SKIP, M_CHAIN };
enum { A_NONE, A_FLIP, A_SKIP };
enum { K_F, K_H, K_PRF, K_T };

// Where a call lands.
enum {
  C_DIGEST,    // H_msg (T calls, ADRS type 10)
  C_FORS,      // FORS PRF, leaves and nodes
  C_FORS_T,    // T_k of the FORS roots
  C_WOTS_SIG,  // the PRF and chain steps of a layer's WOTS signature
  C_LEAF,      // a layer tree's leaves: WOTS key PRF and chain steps
  C_TLEN,      // T_len compressing a leaf's chain ends
  C_NODE,      // a layer tree's H nodes
  C_JITTER,    // a random delay's dummy F
  C_COUNT,
};
static const char *cat_name[C_COUNT] = {"digest", "fors",  "fors_T", "wots_sig",
                                        "leaf",   "T_len", "node",   "jitter"};

static const slh_hash_vt *const g_base = &slh_hash_sha2;
static const slh_params *g_p;

// Pass tracking: the session signing (NULL: not counted), the computation
// of the last counted call (1 pass 1 / A, 2 pass 2 / B), its offset.
static slh_sign_session *g_s;
static int g_comp;
static uint64_t g_off, g_cum1, g_calls[3];
// Per computation: the message-digest calls before its first unit call, and
// whether a unit call was seen.
static uint64_t g_lead[3];
static bool g_units[3];
static uint32_t g_part;  // A computations started
// Per computation: its pass's unit at the last call and the WOTS PRF calls
// in that unit (the first len are the WOTS signature's).
static uint16_t g_unit[3];
static unsigned g_prfs[3];
static uint64_t g_cat_calls[C_COUNT];  // pass 1 / A, the calibration run
// The place of every pass-1 (A) offset in the calibration run: stratified
// draws (the places sit at the same offsets in every run of a build without
// random delays, whatever the orders).
static uint8_t *g_catmap;
static uint64_t g_catmap_len;

static struct {
  int model, state;  // state 0 off, 1 waiting in pass 1, 2 in pass 2, 3 done
  uint64_t target, n;
  uint32_t part;
  int cat1, cat2, fired1, fired2, same, same_step;
  uint32_t type1, step1;
  uint8_t adrs1[32];
} F;

static uint32_t adrs_type(const slh_adrs *a) {
  return a->len == SLH_ADRS_FULL ? a->b[19] : a->b[9];
}
static uint32_t adrs_word(const slh_adrs *a, unsigned w) {
  const uint8_t *p = a->b + (a->len == SLH_ADRS_FULL ? 20 : 10) + 4 * (w - 1);
  return (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 | (uint32_t)p[2] << 8 |
         p[3];
}

// The pass computing now: 0 none, 1 pass 1 / A, 2 pass 2 / B.
static int computation(uint32_t type) {
  if (g_s == NULL || type == T_MSG_RANDOM) return 0;
#if SLH_REDUNDANT_PER_STEP
  if (!g_s->active) return g_s->redundant ? 2 : 1;  // begin: both digests
  return g_s->scratch[sizeof(g_s->scratch) - 1] == POISON ? 2 : 1;
#else
  if (g_comp == 0) return type == T_MSG_DIGEST ? 1 : 0;
  if (g_comp == 2) return 2;
  if (g_s->active && g_s->step >= g_s->pass_steps) {
    return type == T_JITTER ? 0 : 2;  // the pause between the passes: neither
  }
  return 1;
#endif
}

static uint16_t pass_unit(int comp) {
#if SLH_REDUNDANT_PER_STEP
  return comp == 2 ? g_s->b.unit : g_s->a.unit;
#else
  (void)comp;
  return g_s->a.unit;
#endif
}

static int category(int comp, uint32_t type) {
  switch (type) {
    case T_MSG_DIGEST:
      return C_DIGEST;
    case SLH_ADRS_FORS_PRF:
    case SLH_ADRS_FORS_TREE:
      return C_FORS;
    case SLH_ADRS_FORS_ROOTS:
      return C_FORS_T;
    case SLH_ADRS_WOTS_PK:
      return C_TLEN;
    case SLH_ADRS_TREE:
      return C_NODE;
    case T_JITTER:
      return C_JITTER;
    default:
      return g_prfs[comp] <= g_p->wots.len ? C_WOTS_SIG : C_LEAF;
  }
}

// Every hash call: counts it and says what to do with its output.
static int on_call(const slh_adrs *a) {
  uint32_t type = adrs_type(a);
  int comp = computation(type);
  if (comp == 0) return A_NONE;
  if (comp != g_comp) {
    if (comp == 1) g_part++;
    g_comp = comp;
    g_off = 0;
    g_lead[comp] = 0;
    g_units[comp] = false;
  }
  uint16_t u = pass_unit(comp);
  if (u != g_unit[comp]) {
    g_unit[comp] = u;
    g_prfs[comp] = 0;
  }
  if (type == SLH_ADRS_WOTS_PRF) g_prfs[comp]++;
  int cat = category(comp, type);
#if SLH_REDUNDANT_PER_STEP
  uint64_t off = g_off++;
#else
  // Leading digest calls by their index (one pass 1 did not make has no
  // pair), unit calls from the pass's first, after pass 1's leading ones.
  uint64_t off;
  if (cat == C_DIGEST && !g_units[comp]) {
    off = g_lead[comp]++;
    if (comp == 2 && off >= g_lead[1]) off = UINT64_MAX;
  } else {
    g_units[comp] = true;
    off = g_lead[1] + g_off++;
  }
#endif
  g_calls[comp]++;
  int act = F.model == M_FLIP ? A_FLIP : A_SKIP;
  if (comp == 1) {
    uint64_t cum = g_cum1++;
    g_cat_calls[cat]++;
    if (g_catmap != NULL && cum < g_catmap_len) g_catmap[cum] = (uint8_t)cat;
#if SLH_REDUNDANT_PER_STEP
    uint64_t at = cum;  // over all A computations
#else
    uint64_t at = off;
    (void)cum;
#endif
    bool hit =
        F.state == 1 &&
        (F.model == M_CHAIN ? at >= F.target && type == SLH_ADRS_WOTS_HASH
                            : at == F.target);
    if (!hit) return A_NONE;
    F.state = 2;
    F.n = off;
    F.part = g_part;
    F.cat1 = cat;
    F.fired1 = 1;
    F.type1 = type;
    F.step1 = adrs_word(a, 3);
    memcpy(F.adrs1, a->b, sizeof(F.adrs1));
    return act;
  }
#if SLH_REDUNDANT_PER_STEP
  bool here = F.state == 2 && g_part == F.part && off == F.n;
#else
  bool here = F.state == 2 && off == F.n;
#endif
  if (!here) return A_NONE;
  F.state = 3;
  F.cat2 = cat;
  F.same = memcmp(F.adrs1, a->b, sizeof(F.adrs1)) == 0;
  // A chain step of the same index (the chain model's instruction skip).
  F.same_step = type == SLH_ADRS_WOTS_HASH && F.type1 == type &&
                adrs_word(a, 3) == F.step1;
  if (F.model == M_CHAIN && type != SLH_ADRS_WOTS_HASH) return A_NONE;
  F.fired2 = 1;
  return act;
}

static void w_seed(slh_hash_ctx *hc) { g_base->seed(hc); }

static void w_thash(const slh_hash_ctx *hc, uint8_t *out, const slh_adrs *a,
                    const uint8_t *in, size_t inlen) {
  size_t n = hc->n;
  uint8_t in0[SLH_MAX_N], out0[SLH_MAX_N];
  memcpy(in0, in, n);
  memcpy(out0, out, n);
  g_base->thash(hc, out, a, in, inlen);
  int act = on_call(a);
  uint32_t type = adrs_type(a);
  bool prf = type == SLH_ADRS_WOTS_PRF || type == SLH_ADRS_FORS_PRF;
  if (act == A_FLIP) out[0] ^= 1;
  if (act == A_SKIP) memcpy(out, prf ? out0 : in0, n);
}

// T: the address kept from t_begin to t_finish (one stream at a time).
static slh_adrs g_t_adrs;
static void w_t_begin(slh_stream *st, const slh_hash_ctx *hc,
                      const slh_adrs *a) {
  g_t_adrs = *a;
  g_base->t_begin(st, hc, a);
}
static void w_t_absorb(slh_stream *st, const uint8_t *in, size_t inlen) {
  g_base->t_absorb(st, in, inlen);
}
static void w_t_finish(slh_stream *st, uint8_t *out) {
  size_t n = st->hc->n;
  uint8_t out0[SLH_MAX_N];
  memcpy(out0, out, n);
  g_base->t_finish(st, out);
  int act = on_call(&g_t_adrs);
  if (act == A_FLIP) out[0] ^= 1;
  if (act == A_SKIP) memcpy(out, out0, n);
}

// SHA-256 F, H, PRF and T, every call through thash (no slots); the message
// hashes through T (msg_family 0), so a fault can land on the digest too.
// Its own family: the message hashes through T, not FIPS 205's SHA-2
// message functions (hardening.md H33; admitted in main).
static slh_hash_vt wrap_vt = {
    .name = "sha2-T-wrapped",
    .suite = 0x7E57A001u,
    .seed = w_seed,
    .thash = w_thash,
    .t_begin = w_t_begin,
    .t_absorb = w_t_absorb,
    .t_finish = w_t_finish,
};

// ---------------------------------------------------------------------------
// The fault-free signature and the one-time keys it uses
// ---------------------------------------------------------------------------

static slh_key g_key;
static const uint8_t g_msg[] = "shuffle fault experiment message";
static uint8_t g_good[8192];
static size_t g_len;
static uint64_t g_tree[SLH_MAX_D];
static uint32_t g_leaf[SLH_MAX_D];
static uint32_t g_fors_idx[SLH_MAX_K];
// Every value of every signing chain: [layer][chain][step 0 .. w - 1].
static uint8_t g_chain[SLH_MAX_D][64][16][SLH_MAX_N];
static uint8_t g_digit[SLH_MAX_D][64];
static slh_hash_ctx g_hc;

static uint64_t bits_at(const uint8_t *d, size_t start, unsigned count) {
  uint64_t v = 0;
  for (unsigned i = 0; i < count; i++) {
    size_t b = start + i;
    v = (v << 1) | ((d[b / 8] >> (7 - b % 8)) & 1);
  }
  return v;
}

// FIPS 205 positions from the digest.
static void positions(const uint8_t *digest) {
  const slh_params *p = g_p;
  unsigned h = 0;
  for (unsigned j = 0; j < p->d; j++) h += p->height[j];
  size_t md = (p->k * p->a + 7u) / 8;
  unsigned tb = h - p->height[0], lb = p->height[0];
  uint64_t tree = bits_at(digest + md, 0, ((tb + 7) / 8) * 8);
  if (tb < 64) tree &= (1ull << tb) - 1;
  uint32_t leaf =
      (uint32_t)bits_at(digest + md + (tb + 7) / 8, 0, ((lb + 7) / 8) * 8) &
      ((1u << lb) - 1);
  for (unsigned j = 0; j < p->d; j++) {
    g_tree[j] = tree;
    g_leaf[j] = leaf;
    if (j + 1 < p->d) {
      leaf = (uint32_t)(tree & ((1u << p->height[j + 1]) - 1));
      tree >>= p->height[j + 1];
    }
  }
  for (unsigned i = 0; i < p->k; i++) {
    g_fors_idx[i] = (uint32_t)bits_at(digest, i * p->a, p->a);
  }
}

static size_t layer_off(unsigned j) {
  const slh_params *p = g_p;
  size_t off = p->n + (size_t)p->k * (p->a + 1) * p->n;
  for (unsigned i = 0; i < j; i++) {
    off += (size_t)(p->wots.len + p->height[i]) * p->n;
  }
  return off;
}

static void fors_secret(unsigned i, uint32_t x, uint8_t *out) {
  slh_adrs a;
  slh_adrs_init(&a, wrap_vt.adrs_layout);
  slh_adrs_set_layer(&a, 0);
  slh_adrs_set_tree(&a, g_tree[0]);
  slh_adrs_set_type(&a, SLH_ADRS_FORS_PRF);
  slh_adrs_set_word(&a, 1, g_leaf[0]);
  slh_adrs_set_word(&a, 3, (i << g_p->a) + x);
  slh_prf(&g_hc, out, &a);
}

// Chain values of the good signature's WOTS keys and its digits; false if
// the good signature does not match them (the positions are wrong).
static bool one_time_keys(void) {
  const slh_params *p = g_p;
  size_t n = p->n;
  bool ok = true;
  for (unsigned j = 0; j < p->d; j++) {
    for (unsigned i = 0; i < p->wots.len; i++) {
      slh_adrs sk, a;
      slh_adrs_init(&sk, wrap_vt.adrs_layout);
      slh_adrs_set_layer(&sk, j);
      slh_adrs_set_tree(&sk, g_tree[j]);
      a = sk;
      slh_adrs_set_type(&sk, SLH_ADRS_WOTS_PRF);
      slh_adrs_set_word(&sk, 1, g_leaf[j]);
      slh_adrs_set_word(&sk, 2, i);
      slh_adrs_set_type(&a, SLH_ADRS_WOTS_HASH);
      slh_adrs_set_word(&a, 1, g_leaf[j]);
      slh_adrs_set_word(&a, 2, i);
      slh_prf(&g_hc, g_chain[j][i][0], &sk);
      for (unsigned t = 1; t < p->wots.w; t++) {
        slh_chain(&g_hc, g_chain[j][i][t], g_chain[j][i][t - 1], &a, t - 1, 1);
      }
      const uint8_t *v = g_good + layer_off(j) + i * n;
      int d = -1;
      for (unsigned t = 0; t < p->wots.w; t++) {
        if (memcmp(v, g_chain[j][i][t], n) == 0) d = (int)t;
      }
      ok &= d >= 0;
      g_digit[j][i] = (uint8_t)(d < 0 ? 0 : d);
    }
  }
  for (unsigned i = 0; i < p->k; i++) {
    uint8_t s[SLH_MAX_N];
    fors_secret(i, g_fors_idx[i], s);
    ok &= memcmp(s, g_good + n + (size_t)i * (p->a + 1) * n, n) == 0;
  }
  return ok;
}

// One-time-key exposure in the released bytes e (zero: not released):
// chains below their digit, FORS secrets of another leaf.
static void exposure(const uint8_t *e, int *below, int *above, int *fors) {
  const slh_params *p = g_p;
  size_t n = p->n;
  static const uint8_t zero[SLH_MAX_N];
  *below = *above = *fors = 0;
  for (unsigned j = 0; j < p->d; j++) {
    for (unsigned i = 0; i < p->wots.len; i++) {
      const uint8_t *v = e + layer_off(j) + i * n;
      if (memcmp(v, zero, n) == 0 ||
          memcmp(v, g_good + layer_off(j) + i * n, n) == 0) {
        continue;
      }
      for (unsigned t = 0; t < p->wots.w; t++) {
        if (memcmp(v, g_chain[j][i][t], n) == 0) {
          if (t < g_digit[j][i]) (*below)++;
          if (t > g_digit[j][i]) (*above)++;
        }
      }
    }
  }
  for (unsigned i = 0; i < p->k; i++) {
    size_t at = n + (size_t)i * (p->a + 1) * n;
    if (memcmp(e + at, zero, n) == 0 || memcmp(e + at, g_good + at, n) == 0) {
      continue;
    }
    uint8_t s[SLH_MAX_N];
    for (uint32_t x = 0; x < (1u << p->a); x++) {
      fors_secret(i, x, s);
      if (x != g_fors_idx[i] && memcmp(s, e + at, n) == 0) {
        (*fors)++;
        break;
      }
    }
  }
}

// ---------------------------------------------------------------------------
// One redundant signature
// ---------------------------------------------------------------------------

// Whether the caller's buffer receives units as they pass (per step, and
// per unit without the masked release); else only the final release counts
// (the signer's own buffer, or a buffer that holds a one-time pad until the
// last step unmasks it: SLH_MASK_OUTPUT).
#define CALLER_SEES_STEPS \
  (SLH_REDUNDANT_PER_STEP || (SLH_WHOLE_UNIT_CHECK && !SLH_MASK_OUTPUT))

static uint8_t g_sig[8192], g_seen[8192];

// Returns the released length (0: refused); g_seen gets every byte the
// caller could read.
static size_t sign_once(void) {
  slh_sign_session st;
  memset(g_sig, 0, sizeof(g_sig));
  memset(g_seen, 0, sizeof(g_seen));
  g_comp = 0;
  g_off = g_cum1 = g_part = 0;
  memset(g_calls, 0, sizeof(g_calls));
  memset(g_unit, 0xff, sizeof(g_unit));
  memset(g_prfs, 0, sizeof(g_prfs));
  slh_fault_reset();
  g_s = &st;
  int r = slh_sign_begin(&st, g_p, &wrap_vt, &g_key, g_msg, sizeof(g_msg),
                         g_key.pk_seed, NULL, g_sig,
                         SLH_STEPS_FORS_TREES | SLH_STEPS_REDUNDANT)
              ? 1
              : -1;
  while (r == 1) {
    r = slh_sign_step(&st);
    if (CALLER_SEES_STEPS) {
      for (size_t j = 0; j < g_len; j++) {
        if (g_sig[j] != 0) g_seen[j] = g_sig[j];
      }
    }
  }
  size_t l = slh_sign_finish(&st);
  g_s = NULL;
  if (l != 0) memcpy(g_seen, g_sig, l);
  return l;
}

static uint64_t g_rng;
static uint64_t splitmix(void) {
  uint64_t z = (g_rng += 0x9E3779B97F4A7C15ull);
  z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ull;
  z = (z ^ (z >> 27)) * 0x94D049BB133111EBull;
  return z ^ (z >> 31);
}

static const char *build_name(void) {
  return SLH_REDUNDANT_PER_STEP ? "per-step"
         : SLH_WHOLE_UNIT_CHECK ? "unit-check"
                                : "whole";
}

void slh_test_admit_backend(const slh_hash_vt *vt);

int main(int argc, char **argv) {
  slh_test_admit_backend(&wrap_vt);
  if (argc < 4) {
    fprintf(stderr, "usage: %s flip|skip|chain <trials> <seed> [place]\n",
            argv[0]);
    return 2;
  }
  int model = strcmp(argv[1], "flip") == 0    ? M_FLIP
              : strcmp(argv[1], "skip") == 0  ? M_SKIP
              : strcmp(argv[1], "chain") == 0 ? M_CHAIN
                                              : -1;
  if (model < 0) return 2;
  unsigned trials = (unsigned)strtoul(argv[2], NULL, 0);
  g_rng = strtoull(argv[3], NULL, 0);
  g_p = &slh_params_128s;
  wrap_vt.adrs_layout = g_base->adrs_layout;
  uint8_t seed[3 * SLH_MAX_N];
  for (int i = 0; i < 3 * SLH_MAX_N; i++) seed[i] = (uint8_t)(i * 13 + 5);
  if (!slh_keygen(g_p, &wrap_vt, &g_key, seed, NULL)) return 1;
  slh_hash_init(&g_hc, &wrap_vt, g_p->n, g_key.pk_seed, g_key.sk_seed);
  g_len = slh_sig_bytes(g_p);

  // Calibration: the fault-free redundant signature, its pass lengths and
  // positions; the plain one-call signature must be the same bytes.
  F.state = 0;
  F.model = model;
  {
    slh_sign_session st;
    g_s = NULL;
    slh_sign_begin(&st, g_p, &wrap_vt, &g_key, g_msg, sizeof(g_msg),
                   g_key.pk_seed, NULL, g_good, SLH_STEPS_FORS_TREES);
    positions(st.a.digest);
    slh_sign_abort(&st);
  }
  size_t plain = slh_sign(g_p, &wrap_vt, &g_key, g_msg, sizeof(g_msg),
                          g_key.pk_seed, NULL, g_good);
  memset(g_cat_calls, 0, sizeof(g_cat_calls));
  g_catmap_len = 1u << 23;
  g_catmap = calloc(g_catmap_len, 1);
  size_t l = sign_once();
  uint64_t pass1 = g_cum1, pass2 = g_calls[2];
  bool ok = plain == g_len && l == g_len && memcmp(g_sig, g_good, g_len) == 0 &&
            ref_slh_verify(g_p, &wrap_vt, g_key.pk_seed, g_key.pk_root, g_msg,
                           sizeof(g_msg), g_good, g_len) &&
            one_time_keys();
  printf(
      "# build %s verify %d shuffles fors %d wots %d leaves %d chains %d "
      "delays %d model %s trials %u seed %s subtrees %d recheck %d\n",
      build_name(), SLH_HAVE_VERIFY, SLH_SHUFFLE_FORS, SLH_SHUFFLE_WOTS,
      SLH_SHUFFLE_LEAVES, SLH_SHUFFLE_CHAINS, SLH_RANDOM_DELAYS, argv[1],
      trials, argv[3], SLH_SHUFFLE_SUBTREES, SLH_TREE_RECHECK);
  printf(
      "# calibration: pass 1 %llu calls, pass 2 %llu, parts %u, digests "
      "before the units %llu and %llu: %s\n",
      (unsigned long long)pass1, (unsigned long long)pass2, g_part,
      (unsigned long long)g_lead[1], (unsigned long long)g_lead[2],
      ok ? "ok" : "FAIL");
  printf("# pass 1 calls by place:");
  for (int c = 0; c < C_COUNT; c++) {
    printf(" %s %llu", cat_name[c], (unsigned long long)g_cat_calls[c]);
  }
  printf("\n");
  if (!ok) return 1;

  // Stratified: offsets drawn only where the calibration run had the place
  // given (pass 1 / all A computations).
  int strat = -1;
  uint64_t *offs = NULL, noffs = 0;
  if (argc > 4) {
    for (int c = 0; c < C_COUNT; c++) {
      if (strcmp(argv[4], cat_name[c]) == 0) strat = c;
    }
    if (strat < 0 || SLH_RANDOM_DELAYS || pass1 > g_catmap_len) return 2;
    offs = malloc(g_cat_calls[strat] * sizeof(*offs));
    for (uint64_t o = 0; o < pass1; o++) {
      if (g_catmap[o] == strat) offs[noffs++] = o;
    }
    if (noffs == 0) return 2;
    printf("# stratified: %s, %llu offsets\n", cat_name[strat],
           (unsigned long long)noffs);
  }
  free(g_catmap);
  g_catmap = NULL;

  printf(
      "# trial target n part cat1 cat2 same_adrs same_step fired1 fired2 "
      "outcome released valid wots_below wots_above fors_other\n");
  // Outcomes: refused (nothing but correct bytes released), clean (the
  // plain signature), and the leaks: a released signature that verifies
  // (a node off the signing path, faulted alike in both passes, enters the
  // auth path and the root the next layer signs) or does not, or units a
  // refused signature released before its refusal.
  enum { O_REFUSED, O_CLEAN, O_LEAK_VALID, O_LEAK_INVALID, O_LEAK_PARTIAL };
  static const char *outcome_name[5] = {"refused", "clean", "leak_valid",
                                        "leak_invalid", "leak_partial"};
  unsigned count[5] = {0};
  for (unsigned t = 0; t < trials; t++) {
    memset(&F, 0, sizeof(F));
    F.model = model;
    F.state = 1;
    F.cat1 = F.cat2 = -1;
    F.target = strat < 0 ? splitmix() % pass1 : offs[splitmix() % noffs];
    size_t rl = sign_once();
    bool differs = false;
    for (size_t j = 0; j < g_len; j++) {
      differs |= g_seen[j] != 0 && g_seen[j] != g_good[j];
    }
    int outcome, below = 0, above = 0, fors = 0;
    bool valid = false;
    if (rl != 0) {
      valid = ref_slh_verify(g_p, &wrap_vt, g_key.pk_seed, g_key.pk_root, g_msg,
                             sizeof(g_msg), g_sig, rl);
    }
    if (!differs) {
      outcome = rl != 0 ? O_CLEAN : O_REFUSED;
    } else {
      outcome = rl == 0 ? O_LEAK_PARTIAL
                : valid ? O_LEAK_VALID
                        : O_LEAK_INVALID;
      exposure(g_seen, &below, &above, &fors);
    }
    count[outcome]++;
    printf("%u %llu %llu %u %s %s %d %d %d %d %s %zu %d %d %d %d\n", t,
           (unsigned long long)F.target, (unsigned long long)F.n, F.part,
           F.cat1 >= 0 ? cat_name[F.cat1] : "-",
           F.cat2 >= 0 ? cat_name[F.cat2] : "-", F.same, F.same_step, F.fired1,
           F.fired2, outcome_name[outcome], rl, valid, below, above, fors);
    fflush(stdout);
  }
  printf("# summary");
  for (int o = 0; o < 5; o++) printf(" %s %u", outcome_name[o], count[o]);
  printf("\n");
  return 0;
}
