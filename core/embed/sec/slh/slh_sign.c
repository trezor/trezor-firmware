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
// Trees
// ---------------------------------------------------------------------------

// H over left || right into the parent at (level, idx); adrs carries the
// layer, tree, type and key pair; offset is FORS's index of this tree's
// first leaf.
static void tree_node(const slh_hash_ctx *hc, uint8_t *out, const uint8_t *pair,
                      slh_adrs *adrs, unsigned level, uint32_t offset,
                      uint32_t idx) {
  slh_adrs_set_word(adrs, 2, level);
  slh_adrs_set_word(adrs, 3, (offset >> level) + idx);
  slh_thash(hc, out, adrs, pair, 2 * hc->n);
}

static inline void ncpy_opt(uint8_t *d, const uint8_t *s, size_t n) {
  switch (n) {
    case 16:
      __builtin_memcpy(d, s, 16);
      break;
#if SLH_MAX_N >= 20
    case 18:
      __builtin_memcpy(d, s, 18);
      break;
    case 20:
      __builtin_memcpy(d, s, 20);
      break;
#endif
    default:
      memcpy(d, s, n);
  }
}

static inline void adrs_be32(uint8_t *p, uint32_t v) {
  p[0] = (uint8_t)(v >> 24);
  p[1] = (uint8_t)(v >> 16);
  p[2] = (uint8_t)(v >> 8);
  p[3] = (uint8_t)v;
}

// ---------------------------------------------------------------------------
// Randomness: shuffles and random delays
// ---------------------------------------------------------------------------

#ifdef SLH_NEED_RNG
#ifdef SLH_HW_MOCK
// Host tests: any sequence will do.
static uint32_t slh_rand32(void) {
  static uint32_t x = 0x9E3779B9u;
  x ^= x << 13;
  x ^= x >> 17;
  x ^= x << 5;
  return x;
}
#else
#include <sys/rng.h>
static uint32_t slh_rand32(void) { return rng_get(); }
#endif
#endif

#if SLH_MASK_OUTPUT
// The masked release's keystream (slh_config.h, SLH_MASK_OUTPUT): block b
// of a key is SHA-256(key || b), 32 bytes, b the block of the byte's offset
// in the signature (not its address or the order of writing: the FORS
// units are shuffled and the caller may move its buffer between steps).
// dst = src XOR keystream over [off, off + len); in place if dst == src.
// The block buffer starts as `poison`, a value each caller picks apart from
// the others', so a skipped block computation in two calls does not agree.
static void mask_xor(const uint8_t key[32], size_t off, uint8_t *dst,
                     const uint8_t *src, size_t len, uint8_t poison) {
  uint8_t ks[32];
  memset(ks, poison, sizeof(ks));
  size_t blk = SIZE_MAX;
  for (size_t i = 0; i < len; i++) {
    size_t o = off + i;
    if (o / 32 != blk) {
      blk = o / 32;
      uint8_t ctr[4];
      slh_store32(ctr, (uint32_t)blk);
      SHA256_CTX c;
      sha256_Init(&c);
      sha256_Update(&c, key, 32);
      sha256_Update(&c, ctr, sizeof(ctr));
      sha256_Final(&c, ks);
    }
    dst[i] = src[i] ^ ks[o % 32];
  }
  memzero(ks, sizeof(ks));
}

// A key from a base key, a value and an error word: SHA-256(base || x ||
// e, big-endian). The mask's key takes e = 0; the release's takes the
// errors the final check found, so any of them makes it another key.
static void mask_key(uint8_t out[32], const uint8_t base[32], const uint8_t *x,
                     size_t xlen, uint32_t e) {
  uint8_t eb[4];
  slh_store32(eb, e);
  SHA256_CTX c;
  sha256_Init(&c);
  sha256_Update(&c, base, 32);
  sha256_Update(&c, x, xlen);
  sha256_Update(&c, eb, sizeof(eb));
  sha256_Final(&c, out);
}
#endif

#if SLH_HAVE_VERIFY
// A part of the signature as the verifier reads it: in place, or (a masked
// release's final verification) unmasked into um->buf, which holds one part
// at a time: each is used before the next is read.
static const uint8_t *sig_part(const slh_unmask *um, const uint8_t *sig,
                               size_t off, size_t len) {
#if SLH_MASK_OUTPUT
  if (um != NULL) {
    mask_xor(um->key, off, um->buf, sig + off, len, 0xA3);
    return um->buf;
  }
#else
  (void)um, (void)len;
#endif
  return sig + off;
}
#endif

#if SLH_SHUFFLE_ANY || SLH_RANDOM_DELAYS
// Random bits from the hardware RNG, k <= 16 at a time from 32-bit words
// (the RNG waits for every word).
static uint32_t g_pool, g_pool_bits;
static uint32_t rand_bits(unsigned k) {
  if (g_pool_bits < k) {
    g_pool = slh_rand32();
    g_pool_bits = 32;
  }
  uint32_t r = g_pool & ((1u << k) - 1u);
  g_pool = k < 32 ? g_pool >> k : 0;
  g_pool_bits -= k;
  return r;
}
#endif

#if SLH_SHUFFLE_ANY
#ifdef SLH_TEST_HOOKS
// Host tests: faults on the orders. slh_test_draw_raw leaves the next
// draw unreduced. The slh_test_order_at-th order (from 1) of the kind in
// slh_test_order (1 FORS, 2 WOTS, 3 a layer tree's parts, 5 a FORS tree's
// subtrees) gets its last
// index out of range (slh_test_order_fault 1) or equal to its first (2),
// or starts with its highest index twice (3: the last bit of a set of
// indices done, refused at the order's second entry).
// The slh_test_stride_at-th shuffled leaf (from 1) gets a stride sharing a
// factor with len. slh_test_leaf_log records the first leaves signing
// builds, index and chain order.
uint32_t slh_test_draw_raw, slh_test_order, slh_test_order_at,
    slh_test_order_fault, slh_test_stride_at;
uint32_t slh_test_leaf_log[1024], slh_test_leaf_n;
static void test_order(uint32_t kind, uint8_t *perm, unsigned n) {
  if (slh_test_order != kind || slh_test_order_at == 0 ||
      --slh_test_order_at != 0) {
    return;
  }
  if (slh_test_order_fault == 3 && n >= 2) {
    unsigned at = 0;
    while (perm[at] != n - 1) at++;
    perm[at] = perm[0];
    perm[0] = perm[1] = (uint8_t)(n - 1);
    return;
  }
  perm[n - 1] = slh_test_order_fault == 1 ? 200 : perm[0];
}
#define TEST_ORDER(kind, perm, n) test_order(kind, perm, n)
#else
#define TEST_ORDER(kind, perm, n) ((void)0)
#endif

// A fresh random order of 0 .. n - 1, n >= 1 (Fisher-Yates, hardware RNG,
// 16 bits a draw: a bias below 2^-10 for n <= 64). False if a draw falls
// outside the order (a fault that skips the reduction would otherwise swap
// with a byte anywhere in memory) or if the loop did not run to its end.
static bool shuffle(uint8_t *perm, unsigned n) {
  for (unsigned i = 0; i < n; i++) perm[i] = (uint8_t)i;
  volatile unsigned at;
  for (at = n - 1; at > 0 && at < n; at--) {
    unsigned i = at;
    uint32_t r = rand_bits(16);
    // Checked as stored, not as derived.
    volatile unsigned j = (r * (i + 1u)) >> 16;
#ifdef SLH_TEST_HOOKS
    if (slh_test_draw_raw) {
      j = r | 0x100u;
      slh_test_draw_raw = 0;
    }
#endif
    unsigned jj = j;
    if (jj > i) return false;
    uint8_t t = perm[i];
    perm[i] = perm[jj];
    perm[jj] = t;
  }
  // Ran to its end: cut short it left the plain order from there down, a
  // valid order that is the same in both passes.
  return at == 0;
}
#endif

#if SLH_RANDOM_DELAYS

// 0 .. 2^k - 1 dummy F calls on random input, the output dropped.
__attribute__((noinline)) static void jitter(const slh_hash_ctx *hc,
                                             unsigned k) {
  uint32_t r = rand_bits(k);
  if (r == 0) return;
  slh_adrs a;
  slh_adrs_init(&a, hc->vt->adrs_layout);
  slh_adrs_set_type(&a, 7);  // no FIPS 205 address type
  uint8_t in[SLH_MAX_N], out[SLH_MAX_N];
  for (size_t i = 0; i < hc->n; i++) in[i] = (uint8_t)rand_bits(8);
  while (r-- != 0) {
    slh_adrs_set_word(&a, 3, r);
    slh_thash(hc, out, &a, in, hc->n);
  }
}
#endif
// Root of 2^height leaves, keeping one pending node per level, and with
// auth the authentication path of auth_leaf. The height and index words of
// adrs (its last 8 bytes in both layouts) are patched in place and H is
// called through the backend directly.
static void tree_build(const slh_hash_ctx *hc, uint8_t *root, unsigned height,
                       slh_adrs *adrs, uint32_t offset, leaf_fn leaf,
                       void *lctx, uint8_t *auth, uint32_t auth_leaf) {
  const slh_hash_vt *vt = hc->vt;
  size_t n = hc->n;
  uint8_t *w2 = adrs->b + adrs->len - 8, *w3 = adrs->b + adrs->len - 4;
  uint8_t stack[SLH_MAX_TREE_H * SLH_MAX_N];
  uint8_t pair[2 * SLH_MAX_N];
  for (uint32_t i = 0; i < (1u << height); i++) {
    leaf(lctx, i, pair + n);
    uint32_t idx = i;
    for (unsigned level = 0;; level++, idx >>= 1) {
      if (auth != NULL && idx == ((auth_leaf >> level) ^ 1)) {
        ncpy_opt(auth + level * n, pair + n, n);
      }
      if (level == height) {
        ncpy_opt(root, pair + n, n);
        return;
      }
      if ((idx & 1) == 0) {
        ncpy_opt(stack + level * n, pair + n, n);
        break;
      }
      ncpy_opt(pair, stack + level * n, n);
#if SLH_HASH_BLAKE2S
      // The packed layout has other offsets and byte order: its setters.
      if (adrs->len == SLH_ADRS_PACKED) {
        slh_adrs_set_word(adrs, 2, level + 1);
        slh_adrs_set_word(adrs, 3, (offset >> (level + 1)) + (idx >> 1));
      } else
#endif
      {
        adrs_be32(w2, level + 1);
        adrs_be32(w3, (offset >> (level + 1)) + (idx >> 1));
      }
      vt->thash(hc, pair + n, adrs, pair, 2 * n);
    }
  }
}

#if SLH_HAVE_VERIFY  // only verification climbs to a root
// Root from a node at leaf, climbing height levels with the path.
static void climb(const slh_hash_ctx *hc, uint8_t *node, uint32_t leaf,
                  const uint8_t *auth, unsigned height, slh_adrs *adrs,
                  uint32_t offset) {
  size_t n = hc->n;
  uint8_t pair[2 * SLH_MAX_N];
  for (unsigned z = 0; z < height; z++) {
    if ((leaf >> z) & 1) {
      memcpy(pair, auth + z * n, n);
      memcpy(pair + n, node, n);
    } else {
      memcpy(pair, node, n);
      memcpy(pair + n, auth + z * n, n);
    }
    tree_node(hc, node, pair, adrs, z + 1, offset, leaf >> (z + 1));
  }
}
#endif

// ---------------------------------------------------------------------------
// WOTS and WOTS+C
// ---------------------------------------------------------------------------

static void wots_adrs(const slh_hash_ctx *hc, slh_adrs *a, uint32_t type,
                      unsigned layer, uint64_t tree, uint32_t keypair) {
  slh_adrs_init(a, hc->vt->adrs_layout);
  slh_adrs_set_layer(a, layer);
  slh_adrs_set_tree(a, tree);
  slh_adrs_set_type(a, type);
  slh_adrs_set_word(a, 1, keypair);
}

static void fault_detected(void);  // with the steps (slh_steps.c)

#ifdef SLH_TEST_HOOKS
// Host tests: the same fault in every computation of a signature (both
// passes and the verifier), as a fault whose result depends only on its
// inputs repeats: bit 1 the checksum's shift skipped (wots_digits), bit 2
// layer 1's leaf left 0 (parse_positions, a skipped store).
// slh_test_repeat_hits: the bits whose hooks changed something.
uint32_t slh_test_repeat, slh_test_repeat_hits;
// Repeat bit 64: the WOTS+C zero test skipped in the search and in the
// verifier (hardening.md H25).
#define ZERO_SKIPPED() ((slh_test_repeat & 64) != 0)
#else
#define ZERO_SKIPPED() false
#endif

#if SLH_DECODE_TWICE
// The digits decoded a second, different way: one bit at a time from src
// (msg for WOTS, the encoding for WOTS+C, from bit off), the checksum
// digits straight from the sum, without the shift wots_digits applies
// (WOTS), or the sum checked (WOTS+C). 0 when they agree with digits.
//
// Why: wots_digits runs unshuffled at a fixed point of each layer unit in
// both passes, and the final verification runs it again on the same root,
// so a fault whose result depends only on its inputs repeats in all three:
// a skipped `csum <<= shift` moves a checksum digit down and releases a
// chain value below the signed one (the leak one signature is enough for),
// an early exit from the digit loop lowers a message digit (an independent
// review of the code, docs/core/misc/slh-countermeasures/attacks.md). With
// this check each of the three computations needs a second fault, here.
static uint32_t digits_diff(const slh_params *p, const uint8_t *src,
                            unsigned off, const uint8_t *digits) {
  unsigned lw = log2_w(p), w = p->wots.w, len = p->wots.len;
  unsigned m = WOTSC_SUM(p) ? len : 8 * p->n / lw;  // digits from src
  uint32_t d = 0, sum = 0;
  // WOTS+C: the leading bits before off must be zero too (hardening.md
  // H25): decoded once, a zero test skipped in both passes and the
  // verifier signed a counter below the first acceptable one with another
  // digit vector, and the first-counter scan passed it.
  for (size_t b = 0; b < off; b++) d |= (src[b >> 3] >> (7 - (b & 7))) & 1u;
  size_t at = off;
  volatile unsigned i;
  for (i = 0; i < m; i++) {
    uint32_t v = 0;
    for (unsigned b = 0; b < lw; b++, at++) {
      v = (v << 1) | ((src[at >> 3] >> (7 - (at & 7))) & 1u);
    }
    d |= v ^ digits[i];
    sum += WOTSC_SUM(p) ? v : w - 1 - v;
  }
  d |= i ^ m;  // the loop ran to its end
  if (WOTSC_SUM(p)) return d | (sum ^ (uint32_t)WOTSC_SUM(p));
  unsigned len2 = len - m;
  for (i = 0; i < len2; i++) {
    d |= ((sum >> ((len2 - 1 - i) * lw)) & (w - 1)) ^ digits[m + i];
  }
  return d | (i ^ len2);
}
#endif

#ifdef SLH_TEST_HOOKS
// Host tests: the value a WOTS+C encoding of the bottom layer's key hashes,
// as a copy that did not happen leaves it (zeros): repeat bit 131072 in the
// search and in the verifier's first hash, 262144 in the second hash of
// each (hardening.md H32).
static const uint8_t *wotsc_value(const uint8_t *msg, unsigned layer,
                                  uint32_t bit) {
  static const uint8_t none[SLH_MAX_N];
  if ((slh_test_repeat & bit) == 0 || layer != 0) return msg;
  slh_test_repeat_hits |= bit;
  return none;
}
#define WOTSC_VALUE(msg, layer, bit) wotsc_value(msg, layer, bit)
#else
#define WOTSC_VALUE(msg, layer, bit) (msg)
#endif

// The WOTS+C encoding of msg under key (layer, tree, keypair) at counter c,
// from an input and an address of its own: nothing kept between counters.
// The verifier's hash, and the second hash of an encoding the search or
// the verifier accepted (SLH_DECODE_TWICE).
//   Why a second hash: the search (wots_digits) and the verifier each copied
// the value once into the encoding's input. That copy not made in pass 1,
// pass 2 and the verifier left all three agreeing on a counter and a digit
// vector that do not depend on the value: the key signed a second digit
// vector, three faults at the start of a unit, where no order moves them
// (hardening.md H32; the second decoding reads the encoding, not the value).
// The second hash copies the value by another call into a buffer with
// another poison, so a copy missing in both gives two encodings, and
// digits_diff refuses: six faults.
__attribute__((noinline, unused)) static void wotsc_enc(
    const slh_params *p, const slh_hash_ctx *hc, unsigned layer, uint64_t tree,
    uint32_t keypair, const uint8_t *msg, uint32_t c, uint8_t poison,
    uint8_t enc[32]) {
#if SLH_HAVE_BONSAI
  if (zip274(p)) {
    zip_digits z;
    memset(z.block, poison, sizeof(z.block));
    zip_digits_init(&z, hc, layer, tree, keypair, msg);
    zip_digit_hash(&z, c, enc);
    return;
  }
#endif
  slh_adrs a;
  wots_adrs(hc, &a, ADRS_WOTSC_ENCODE, layer, tree, keypair);
  uint8_t in[SLH_MAX_N + 4];
  memset(in, poison, sizeof(in));
  memcpy(in, msg, p->n);
  slh_store32(in + p->n, c);
  slh_thash(hc, enc, &a, in, p->n + 4);
}

#if SLH_DECODE_TWICE
// What the digits of an accepted WOTS+C encoding differ by from those of
// the encoding hashed again (wotsc_enc): 0 when they agree.
static uint32_t wotsc_again(const slh_params *p, const slh_hash_ctx *hc,
                            unsigned layer, uint64_t tree, uint32_t keypair,
                            const uint8_t *msg, uint32_t c,
                            const uint8_t *digits) {
  uint8_t again[32];
  memset(again, 0x2C, sizeof(again));  // a skipped call leaves no encoding
  wotsc_enc(p, hc, layer, tree, keypair, WOTSC_VALUE(msg, layer, 262144), c,
            0xB4, again);
  return digits_diff(p, again, WOTSC_ZERO(p), digits);
}
#endif

// Chain lengths for msg. WOTS: base w digits and checksum, as FIPS 205.
// WOTS+C: grinds a 4-byte counter (written to ctr) until the encoding's
// leading bits are zero and its digits sum to the target. Both checked by
// digits_diff: a difference is counted as a fault and refuses.
static bool wots_digits(const slh_params *p, const slh_hash_ctx *hc,
                        unsigned layer, uint64_t tree, uint32_t keypair,
                        const uint8_t *msg, uint8_t *ctr, uint8_t *digits) {
  unsigned lw = log2_w(p);
  unsigned len = p->wots.len;
  if (WOTSC_SUM(p) == 0) {
    unsigned len1 = 8 * p->n / lw;
    unsigned len2 = len - len1;
    uint32_t csum = 0;
    for (unsigned i = 0; i < len1; i++) {
      digits[i] = (uint8_t)bits(msg, i * lw, lw);
      csum += p->wots.w - 1 - digits[i];
    }
    unsigned shift = (8 - (len2 * lw) % 8) % 8;
#ifdef SLH_TEST_HOOKS
    if ((slh_test_repeat & 1) && shift != 0) {
      shift = 0;
      slh_test_repeat_hits |= 1;
    }
#endif
    csum <<= shift;
    uint8_t cb[4];
    slh_store32(cb, csum);
    unsigned cbytes = (len2 * lw + 7) / 8;
    for (unsigned i = 0; i < len2; i++) {
      digits[len1 + i] = (uint8_t)bits(cb + 4 - cbytes, i * lw, lw);
    }
#if SLH_DECODE_TWICE
    if (digits_diff(p, msg, 0, digits) != 0) {
      fault_detected();
      return false;
    }
#endif
    return true;
  }
  slh_adrs a;
  wots_adrs(hc, &a, ADRS_WOTSC_ENCODE, layer, tree, keypair);
  uint8_t in[SLH_MAX_N + 4];
  uint8_t enc[32];
  const uint8_t *v = WOTSC_VALUE(msg, layer, 131072);
  memcpy(in, v, p->n);
#if SLH_HAVE_BONSAI
  zip_digits z;
  if (zip274(p)) zip_digits_init(&z, hc, layer, tree, keypair, v);
#endif
#ifdef SLH_TEST_HOOKS
  bool passed_over = false;
#endif
  for (uint32_t c = 0; c < WOTSC_MAX_TRIES; c++) {
    slh_store32(in + p->n, c);
#if SLH_HAVE_BONSAI
    if (zip274(p)) {
      zip_digit_hash(&z, c, enc);
    } else
#endif
    {
      slh_thash(hc, enc, &a, in, p->n + 4);
    }
    if (WOTSC_ZERO(p) && bits(enc, 0, WOTSC_ZERO(p)) != 0 && !ZERO_SKIPPED()) {
      continue;
    }
    unsigned sum = 0;
    if (lw == 4 && WOTSC_ZERO(p) == 0 && (len & 1u) == 0) {
      // Each byte holds two base-16 digits, most significant nibble first.
      for (unsigned i = 0; i < len; i += 2) {
        uint8_t b = enc[i / 2];
        digits[i] = b >> 4;
        digits[i + 1] = b & 15u;
        sum += digits[i] + digits[i + 1];
      }
    } else {
      for (unsigned i = 0; i < len; i++) {
        digits[i] = (uint8_t)bits(enc, WOTSC_ZERO(p) + i * lw, lw);
        sum += digits[i];
      }
    }
    if (sum == WOTSC_SUM(p)) {
#ifdef SLH_TEST_HOOKS
      // Host tests (repeat bit 64): a counter with a leading bit set, its
      // digits summing to the target, taken.
      if (WOTSC_ZERO(p) && bits(enc, 0, WOTSC_ZERO(p)) != 0) {
        slh_test_repeat_hits |= 64;
      }
      // Host tests (repeat bit 32): the key's first acceptable counter
      // passed over in every pass, a later one taken (hardening.md H23).
      if ((slh_test_repeat & 32) && !passed_over) {
        passed_over = true;
        slh_test_repeat_hits |= 32;
        continue;
      }
#endif
#if SLH_DECODE_TWICE
      // Decoded a second way, and from the encoding hashed again.
      if ((digits_diff(p, enc, WOTSC_ZERO(p), digits) |
           wotsc_again(p, hc, layer, tree, keypair, msg, c, digits)) != 0) {
        fault_detected();
        return false;
      }
#endif
      memcpy(ctr, in + p->n, 4);
      return true;
    }
  }
  return false;
}

// Signs msg with key pair (layer, tree, keypair); sig gets [counter] and
// the chain values.
static bool wots_sign(const slh_params *p, const slh_hash_ctx *hc,
                      unsigned layer, uint64_t tree, uint32_t keypair,
                      const uint8_t *msg, uint8_t *sig) {
  uint8_t digits[WOTS_MAX_LEN];
  uint8_t *chains = sig + (WOTSC_SUM(p) ? 4 : 0);
  if (!wots_digits(p, hc, layer, tree, keypair, msg, sig, digits)) {
    return false;
  }
  slh_adrs sk, a;
  wots_adrs(hc, &sk, SLH_ADRS_WOTS_PRF, layer, tree, keypair);
  wots_adrs(hc, &a, SLH_ADRS_WOTS_HASH, layer, tree, keypair);
  bool bulk = BULK(p) && hc->vt->prf_begin != NULL;
  slh_stream ps;
  if (bulk) hc->vt->prf_begin(&ps, hc, &sk);
  // Each chain from its secret in this world's memory: sig may be the
  // caller's, and only the value at the digit may reach it, never the
  // secret or a step below the digit.
  uint8_t v[SLH_MAX_N];
#if SLH_SHUFFLE_WOTS
  // The chains in a fresh order (bulk secrets come from one stream: in
  // order). Each chain is checked at use, in range and not yet done: a
  // faulted order fails before it reads a digit or writes a chain outside
  // the signature, and cannot leave a chain unwritten.
  uint8_t order[WOTS_MAX_LEN];
  uint32_t done[(WOTS_MAX_LEN + 31) / 32] = {0};
  if (!bulk) {
    if (!shuffle(order, p->wots.len)) {
      fault_detected();
      return false;
    }
    TEST_ORDER(2, order, p->wots.len);
  }
#endif
  for (unsigned c = 0; c < p->wots.len; c++) {
    unsigned i = c;
#if SLH_SHUFFLE_WOTS
    if (!bulk) {
      i = order[c];
      if (i >= p->wots.len || ((done[i / 32] >> (i % 32)) & 1u)) {
        fault_detected();
        memzero(v, sizeof(v));
        return false;
      }
      done[i / 32] |= 1u << (i % 32);
    }
#endif
    if (bulk) {
      hc->vt->prf_next(&ps, v);
    } else {
      slh_adrs_set_word(&sk, 2, i);
      slh_prf(hc, v, &sk);
    }
    slh_adrs_set_word(&a, 2, i);
    JITTER(hc, 1);
    slh_chain(hc, v, v, &a, 0, digits[i]);
    memcpy(chains + i * p->n, v, p->n);
  }
  memzero(v, sizeof(v));
  if (bulk) memzero(&ps, sizeof(ps));
  return true;
}

#if SLH_HAVE_REDUNDANT && (SLH_REDUNDANT_PER_STEP || SLH_WHOLE_PASS1_HASH)
// WOTS chain i's value at its digit, as wots_sign computes each, from its
// secret in this world's memory: per step, one chain is staged at a time.
static void wots_chain(const slh_params *p, const slh_hash_ctx *hc,
                       unsigned layer, uint64_t tree, uint32_t keypair,
                       unsigned i, uint8_t digit, uint8_t *out) {
  slh_adrs sk, a;
  wots_adrs(hc, &sk, SLH_ADRS_WOTS_PRF, layer, tree, keypair);
  wots_adrs(hc, &a, SLH_ADRS_WOTS_HASH, layer, tree, keypair);
  uint8_t v[SLH_MAX_N];
  if (BULK(p) && hc->vt->prf_begin != NULL) {
    // Bulk secrets come from one stream: chain i's is its output i.
    slh_stream ps;
    hc->vt->prf_begin(&ps, hc, &sk);
    for (unsigned c = 0; c <= i; c++) hc->vt->prf_next(&ps, v);
    memzero(&ps, sizeof(ps));
  } else {
    slh_adrs_set_word(&sk, 2, i);
    slh_prf(hc, v, &sk);
  }
  slh_adrs_set_word(&a, 2, i);
  JITTER(hc, 1);
  slh_chain(hc, v, v, &a, 0, digit);
  memcpy(out, v, p->n);
  memzero(v, sizeof(v));
}
#endif

#if WOTSC_FIRST
// 0 when the WOTS+C encoding enc is acceptable (its first WOTSC_ZERO bits
// zero, its digits summing to WOTSC_SUM), all ones otherwise. Written apart
// from the search's test (wots_digits) so that one fault does not repeat in
// both: one bit at a time, each weighted by its place in its digit, no
// digits, no branch on the encoding.
static uint32_t wotsc_reject_mask(const slh_params *p, const uint8_t *enc) {
  const unsigned lw = log2_w(p), zero = WOTSC_ZERO(p);
  const unsigned nbits = p->wots.len * lw;
  uint32_t z = 0, sum = 0;
  for (unsigned b = 0; b < zero; b++) z |= (enc[b / 8] >> (7 - b % 8)) & 1u;
  for (unsigned i = 0; i < nbits; i++) {
    unsigned b = zero + i;
    uint32_t bit = (enc[b / 8] >> (7 - b % 8)) & 1u;
    sum += bit << (lw - 1 - i % lw);
  }
  uint32_t d = z | (sum ^ WOTSC_SUM(p));
  return 0u - ((d | (0u - d)) >> 31);
}

// Nonzero when a counter below c is acceptable for the key (layer, tree,
// keypair) and message msg, or c is past the search's limit: the signer
// takes the first acceptable counter, so such a signature is not its own.
// msg and c are the values the verification itself read and goes on to
// use. A loop cut short is caught by its count.
static uint32_t wotsc_not_first(const slh_params *p, const slh_hash_ctx *hc,
                                unsigned layer, uint64_t tree, uint32_t keypair,
                                const uint8_t *msg, uint32_t c) {
  if (c >= WOTSC_MAX_TRIES) return 1;
  uint8_t enc[32];
  uint32_t found = 0;
#if SLH_HAVE_BONSAI
  zip_digits z;
  if (zip274(p)) zip_digits_init(&z, hc, layer, tree, keypair, msg);
#endif
  slh_adrs a;
  wots_adrs(hc, &a, ADRS_WOTSC_ENCODE, layer, tree, keypair);
  uint8_t in[SLH_MAX_N + 4];
  memcpy(in, msg, p->n);
  volatile uint32_t i;
  for (i = 0; i < c; i++) {
#if SLH_HAVE_BONSAI
    if (zip274(p)) {
      zip_digit_hash(&z, i, enc);
    } else
#endif
    {
      slh_store32(in + p->n, i);
      slh_thash(hc, enc, &a, in, p->n + 4);
    }
    found |= ~wotsc_reject_mask(p, enc);
  }
  found |= i ^ c;
  return found;
}

#ifdef SLH_TEST_HOOKS
// Host tests (test_slh_sign.c, wotsc_first_test): the encoding of key
// (layer, tree, keypair) for msg at counter c; whether it is acceptable by
// the search's test (the return) and by wotsc_reject_mask (*second); the
// scan.
bool slh_test_wotsc_enc(const slh_params *p, const slh_hash_vt *vt,
                        const uint8_t *pk_seed, unsigned layer, uint64_t tree,
                        uint32_t keypair, const uint8_t *msg, uint32_t c,
                        bool *second) {
  slh_hash_ctx hc;
  slh_hash_init(&hc, vt, p->n, pk_seed, NULL);
  uint8_t enc[32];
  wotsc_enc(p, &hc, layer, tree, keypair, msg, c, 0, enc);
  *second = wotsc_reject_mask(p, enc) == 0;
  const unsigned lw = log2_w(p);
  if (WOTSC_ZERO(p) && bits(enc, 0, WOTSC_ZERO(p)) != 0) return false;
  unsigned sum = 0;
  for (unsigned i = 0; i < p->wots.len; i++) {
    sum += (unsigned)bits(enc, WOTSC_ZERO(p) + i * lw, lw);
  }
  return sum == WOTSC_SUM(p);
}

bool slh_test_wotsc_mask(const slh_params *p, const uint8_t enc[32]) {
  return wotsc_reject_mask(p, enc) == 0;
}

uint32_t slh_test_wotsc_not_first(const slh_params *p, const slh_hash_vt *vt,
                                  const uint8_t *pk_seed, unsigned layer,
                                  uint64_t tree, uint32_t keypair,
                                  const uint8_t *msg, uint32_t c) {
  slh_hash_ctx hc;
  slh_hash_init(&hc, vt, p->n, pk_seed, NULL);
  return wotsc_not_first(p, &hc, layer, tree, keypair, msg, c);
}
#endif
#endif

#if SLH_HAVE_VERIFY
// The leaf (WOTS public key) that sig commits msg to. first: the signer's
// own final verification, which takes only the first acceptable WOTS+C
// counter (WOTSC_FIRST).
static bool wots_pk_from_sig(const slh_params *p, const slh_hash_ctx *hc,
                             unsigned layer, uint64_t tree, uint32_t keypair,
                             const uint8_t *msg, const uint8_t *sig,
                             uint8_t *leaf, bool first) {
  uint8_t digits[WOTS_MAX_LEN];
  const uint8_t *chains = sig + (WOTSC_SUM(p) ? 4 : 0);
  if (WOTSC_SUM(p) == 0) {
    if (!wots_digits(p, hc, layer, tree, keypair, msg, NULL, digits)) {
      return false;
    }
  } else {
    // Recompute the encoding at the signed counter only.
    uint8_t enc[32];
    wotsc_enc(p, hc, layer, tree, keypair, WOTSC_VALUE(msg, layer, 131072),
              slh_load32(sig), 0x3D, enc);
    unsigned lw = log2_w(p), sum = 0;
    if (WOTSC_ZERO(p) && bits(enc, 0, WOTSC_ZERO(p)) != 0 && !ZERO_SKIPPED()) {
      return false;
    }
    for (unsigned i = 0; i < p->wots.len; i++) {
      digits[i] = (uint8_t)bits(enc, WOTSC_ZERO(p) + i * lw, lw);
      sum += digits[i];
    }
    if (sum != WOTSC_SUM(p)) return false;
#if SLH_DECODE_TWICE
    if ((digits_diff(p, enc, WOTSC_ZERO(p), digits) |
         wotsc_again(p, hc, layer, tree, keypair, msg, slh_load32(sig),
                     digits)) != 0) {
      fault_detected();
      return false;
    }
#endif
#if WOTSC_FIRST
    if (first && wotsc_not_first(p, hc, layer, tree, keypair, msg,
                                 slh_load32(sig)) != 0) {
      return false;
    }
#endif
  }
#if !WOTSC_FIRST
  (void)first;
#endif
  slh_adrs a, pk;
  wots_adrs(hc, &a, SLH_ADRS_WOTS_HASH, layer, tree, keypair);
  wots_adrs(hc, &pk, SLH_ADRS_WOTS_PK, layer, tree, keypair);
  slh_stream st;
  slh_t_begin(&st, hc, &pk);
  uint8_t node[SLH_MAX_N];
  for (unsigned i = 0; i < p->wots.len; i++) {
    slh_adrs_set_word(&a, 2, i);
    slh_chain(hc, node, chains + i * p->n, &a, digits[i],
              p->wots.w - 1 - digits[i]);
    slh_t_absorb(&st, node, p->n);
  }
  slh_t_finish(&st, leaf);
  return true;
}
#endif  // SLH_HAVE_VERIFY

typedef struct {
  const slh_params *p;
  const slh_hash_ctx *hc;
  unsigned layer;
  uint64_t tree;
  uint8_t *cache_out;       // keygen: record the top leaves
  const uint8_t *cache_in;  // signing: read the top leaves
  bool sign;                // the shuffled orders
} xmss_ctx;

#if SLH_SHUFFLE_CHAINS
static unsigned gcd(unsigned a, unsigned b) {
  while (b != 0) {
    unsigned t = a % b;
    a = b;
    b = t;
  }
  return a;
}

// A random cyclic order of a key's chains (Prest, Thillard: the chains are
// independent): a uniform start and a stride coprime to len, so each chain
// once. One RNG word per leaf, not one per chain.
static void chain_order(slh_wots_params *w) {
  unsigned len = w->len;
  if (len < 2) return;
  uint32_t r = rand_bits(16), q = rand_bits(16);
  unsigned stride = 1 + ((q * (len - 1u)) >> 16);
  while (gcd(stride, len) != 1) stride = stride + 1 < len ? stride + 1 : 1;
  w->start = (uint8_t)((r * len) >> 16);
  w->stride = (uint8_t)stride;
#ifdef SLH_TEST_HOOKS
  if (slh_test_stride_at != 0 && --slh_test_stride_at == 0) {
    for (unsigned s = 2; s < len; s++) {
      if (gcd(s, len) != 1) {
        w->stride = (uint8_t)s;
        break;
      }
    }
  }
#endif
}
#endif

static void xmss_leaf(void *ctx, uint32_t idx, uint8_t *out) {
  xmss_ctx *x = ctx;
  size_t n = x->p->n;
  slh_wots_params w = x->p->wots;
#if SLH_SHUFFLE_CHAINS
  if (x->sign && x->cache_in == NULL) chain_order(&w);
#endif
#if defined(SLH_TEST_HOOKS) && SLH_SHUFFLE_ANY
  if (x->sign && slh_test_leaf_n < 1024) {
    slh_test_leaf_log[slh_test_leaf_n++] =
        idx | (uint32_t)w.start << 16 | (uint32_t)w.stride << 24;
  }
#endif
  if (x->cache_in != NULL) {
    memcpy(out, x->cache_in + idx * n, n);
    return;
  }
  JITTER(x->hc, SLH_JITTER_LEAF_BITS);
  slh_wots_leaf(x->hc, out, &w, x->layer, x->tree, idx);
  if (x->cache_out != NULL) memcpy(x->cache_out + idx * n, out, n);
}

#if SLH_SHUFFLED_BUILD
// Parts per level of the cut: 2^CUT_BITS nodes are kept, not the 2^h
// leaves a whole random order would keep.
#define CUT_BITS 5

#if SLH_TREE_RECHECK
// The bytes two nodes differ in, ORed into a word below 256: 0 only if all
// n agree and the loop ran to its end.
static uint32_t node_diff(const uint8_t *x, const uint8_t *y, size_t n) {
  uint32_t d = 0;
  volatile size_t i;
  for (i = 0; i < n; i++) d |= (uint32_t)(x[i] ^ y[i]);
  return d | (uint32_t)(i ^ n);
}
#endif

// What a shuffled build is given, the same in every part of it.
typedef struct {
  const slh_hash_ctx *hc;
  slh_adrs *adrs;  // the tree's: layer, tree, type (FORS: its key pair too)
  leaf_fn leaf;    // the node at height leaf_h over the leaf index given
  void *lctx;
  uint8_t *auth;  // NULL: no path
  uint32_t auth_leaf;
  uint8_t leaf_h;  // 0: leaf gives a leaf; else a subtree's root (with the
                   // path's nodes inside it written by leaf itself)
  bool recheck;    // SLH_TREE_RECHECK: every level hashed again
#if SLH_TREE_RECHECK
  // The same address built another way, for the second hashes: built once
  // and shared, one skipped store in it (the tree word left 0) gave a
  // node and its second hash the same wrong address, and the verifier,
  // which builds its own as the first is built, a third.
  slh_adrs *adrs2;
  // What leaf was called for: how many, and the sum of their indices.
  uint32_t built, built_at;
  // What the second hashes found in any part of the tree (below 256).
  uint32_t diff;
#endif
#ifdef SLH_TEST_HOOKS
  uint8_t kind;  // slh_test_order's: 3 a layer tree, 5 a FORS tree
#endif
} shuffled;

// Root of the subtree of 2^height leaves from first (a multiple of
// 2^height), with auth's nodes inside it (Prest, Thillard: a fault at a
// fixed point of the build should hit random work). The subtree is cut
// into 2^f parts (f <= CUT_BITS), built in a random order, each the same
// way down to what leaf gives; then the cut's levels, each level's H calls
// in a random order too. Every slot of the build holds a uniformly random
// leaf. False on a faulted order or a level that differs when hashed again
// (counted).
//
// Every level hashed again (SLH_TREE_RECHECK, hardening.md H29): near the
// root a level has few parents (16, 8, 4, 2, 1), so its random order hides
// little. The same H call skipped, or its output wrong, in both passes
// lands on the same parent with probability 1/parents, and unless that
// parent lies above the signing leaf (1/parents again) the wrong node
// reaches the authentication path and the root alike: both passes agree,
// the final verification climbs the released path to the same root, and
// the layer above signs a foreign root (the grafting route). That was 1/4
// an attempt one level below the root, then 3/16, 7/64 and 15/256, for two
// faults and nothing counted on a success (gaps.md G31). Now, once a
// level's parents are written, each is hashed again from its two children:
// in index order, through its own call, into a poisoned scratch node, and
// compared with the parent where the next level (or, for the root, the
// caller) reads it; the path's sibling is compared where it was copied to.
// A difference refuses and counts, and goes into the root by value, so a
// skipped verdict leaves a root the released path does not lead to (the
// final verification refuses it). A wrong inner node then takes two faults
// a pass, four in all, at every level and in every part. The root is
// hashed into its place: a copy of it, skipped in both passes, left what
// the buffer held. What the orders still decide is a wrong leaf, the same
// in both passes with probability 2^-height: the shuffle's limit, not this
// check's. The top layer is left out (its root is compared with PK.root).
// Cost: 2^height - 1 H calls a tree (128s: 511 beside about 300,000).
#ifdef SLH_TEST_HOOKS
// Host tests (slh_test_repeat 8, 16, 128): the kept height of layer 0's
// tree while it is built (0 otherwise), so the hooks act on its outermost
// call only, at its first cut level: bit 8 the store of the level's first
// H call skipped (its parent keeps what the buffer held), bit 16 that call's
// output wrong, bit 128 the second hash of that parent wrong alike (with
// 16: the two faults a pass that the check leaves), each at a fixed point
// of every computation.
static unsigned slh_test_tree_h;
#endif
static bool tree_shuffled(shuffled *t, uint8_t *root, unsigned height,
                          uint32_t first) {
  const slh_hash_ctx *hc = t->hc;
  size_t n = hc->n;
  unsigned top = height - t->leaf_h;  // levels above what leaf gives
  unsigned f = top < CUT_BITS ? top : CUT_BITS, sub = height - f;
  unsigned count = 1u << f;
  if (f == 0) return false;  // no level to hash the root: not a tree
  uint8_t nodes[(1u << CUT_BITS) * SLH_MAX_N];
  uint8_t up[(1u << (CUT_BITS - 1)) * SLH_MAX_N];
  uint8_t order[1u << CUT_BITS];
#if SLH_TREE_RECHECK
  // The parts' nodes start as a fresh random value. A part never built (its
  // call skipped, its levels cut short) left what the buffer held: zeros,
  // the same in both passes whenever they built the same part there, 1 in
  // 32 (not the 2^-height of a leaf). It leaves another value in each pass
  // now, which the passes' comparison refuses.
  uint32_t fresh = slh_rand32();
  for (size_t i = 0; i < count * n; i++) {
    nodes[i] = (uint8_t)(fresh >> (8 * (i & 3)));
  }
#endif
  bool ok = shuffle(order, count);
  if (!ok) fault_detected();
#ifdef SLH_TEST_HOOKS
  test_order(t->kind, order, count);
#endif
  uint32_t done = 0;
  for (unsigned c = 0; c < count && ok; c++) {
    unsigned part = order[c];
    // Each part once, and only this subtree's.
    if (part >= count || ((done >> part) & 1u)) {
      fault_detected();
      ok = false;
      break;
    }
    done |= 1u << part;
    uint32_t at = first + ((uint32_t)part << sub);
#ifdef SLH_TEST_HOOKS
    // Host tests, the first part the hooked tree's outermost call builds, at
    // a fixed point of every computation: never built (repeat bit 32768:
    // its node keeps what the buffer held), or built from its neighbour's
    // leaves (65536).
    if (height == slh_test_tree_h && c == 0) {
      if (slh_test_repeat & 32768) {
        slh_test_repeat_hits |= 32768;
        continue;
      }
      if (slh_test_repeat & 65536) {
        at = first + ((uint32_t)(part ^ 1u) << sub);
        slh_test_repeat_hits |= 65536;
      }
    }
#endif
    if (sub == t->leaf_h) {
#if SLH_TREE_RECHECK
      t->built++;
      t->built_at += at;
#endif
      t->leaf(t->lctx, at, nodes + part * n);
    } else {
      ok = tree_shuffled(t, nodes + part * n, sub, at);
    }
  }
#if SLH_TREE_RECHECK
  // Every part done: the loop was not left early.
  if (ok && done != (uint32_t)(((uint64_t)1 << count) - 1u)) {
    fault_detected();
    ok = false;
  }
#endif
  bool path = t->auth != NULL && (t->auth_leaf >> height) == (first >> height);
  // A level's parents go into the other buffer, which then holds the level:
  // each parent is written only by its own H call, in the level's random
  // order. The level was copied from one buffer to the other, in index order
  // at a fixed point after the H calls, the same in both passes: one skipped
  // store there left a stale node that only the authentication path
  // carries, both passes and the final verification agreed on a wrong root,
  // and the layer above signed it (hardening.md H21, route A: two faults,
  // nothing counted).
  uint8_t *cur = nodes, *nxt = up;
#if SLH_TREE_RECHECK
  uint32_t diff = 0;
#endif
  volatile unsigned lv;
  for (lv = 0; lv < f && ok; lv++) {
    unsigned l = lv;
    unsigned level = sub + l, pairs = count >> (l + 1);
    // The last level's one parent is the root, hashed into its place.
    uint8_t *out = pairs == 1 ? root : nxt;
    unsigned sib = (((t->auth_leaf - first) >> level) ^ 1u) & (2 * pairs - 1);
    if (path) memcpy(t->auth + level * n, cur + sib * n, n);
    ok = shuffle(order, pairs);
    if (!ok) fault_detected();
    done = 0;
#ifdef SLH_TEST_HOOKS
    unsigned hooked = pairs;  // the parent a hook acted on (pairs: none)
    (void)hooked;
#endif
    for (unsigned c = 0; c < pairs && ok; c++) {
      unsigned k = order[c];
      if (k >= pairs || ((done >> k) & 1u)) {
        fault_detected();
        ok = false;
        break;
      }
      done |= 1u << k;
#ifdef SLH_TEST_HOOKS
      // Host tests: the store of the level's first H call skipped (its
      // parent keeps what the buffer held), at a fixed point of every
      // computation.
      if ((slh_test_repeat & 8) && height == slh_test_tree_h && l == 0 &&
          c == 0) {
        uint8_t lost[SLH_MAX_N];
        tree_node(hc, lost, cur + 2 * k * n, t->adrs, level + 1, 0,
                  (first >> (level + 1)) + k);
        slh_test_repeat_hits |= 8;
        continue;
      }
#endif
      tree_node(hc, out + k * n, cur + 2 * k * n, t->adrs, level + 1, 0,
                (first >> (level + 1)) + k);
#ifdef SLH_TEST_HOOKS
      // Host tests: that call's output wrong, at the same fixed point.
      if ((slh_test_repeat & 16) && height == slh_test_tree_h && l == 0 &&
          c == 0) {
        out[k * n] ^= 1;
        hooked = k;
        slh_test_repeat_hits |= 16;
      }
#endif
    }
#if SLH_TREE_RECHECK
    if (ok && t->recheck) {
      uint8_t again[SLH_MAX_N];
      volatile unsigned k;
      for (k = 0; k < pairs; k++) {
        // Poisoned: a skipped call leaves no node.
        memset(again, 0xE7, sizeof(again));
        tree_node(hc, again, cur + 2 * k * n, t->adrs2, level + 1, 0,
                  (first >> (level + 1)) + k);
#ifdef SLH_TEST_HOOKS
        // Host tests: the second hash of the hooked parent wrong alike.
        if ((slh_test_repeat & 128) && k == hooked) {
          again[0] ^= 1;
          slh_test_repeat_hits |= 128;
        }
#endif
        diff |= node_diff(again, out + k * n, n);
      }
      diff |= k ^ pairs;  // the loop ran to its end
      if (path) diff |= node_diff(t->auth + level * n, cur + sib * n, n);
      memzero(again, sizeof(again));
    }
#endif
    uint8_t *x = cur;
    cur = nxt;
    nxt = x;
  }
#if SLH_TREE_RECHECK
  // Every level done (the root written), and nothing differed.
  diff |= lv ^ f;
  if (ok && diff != 0) {
    fault_detected();
    ok = false;
  }
  // By value too (diff < 256): past a skipped branch above, the root is not
  // the one the path leads to. A part's root off the signing path is wrong
  // already and reaches path and root alike, so the difference also goes
  // up to the whole tree's root (tree_shuffled_all).
  root[0] ^= (uint8_t)diff;
  t->diff |= diff;
#endif
  memzero(nodes, sizeof(nodes));
  memzero(up, sizeof(up));
  return ok;
}

// A whole shuffled tree, and that every leaf (FORS: every subtree) of it
// was built, once each: their count and the sum of their indices. A part
// built from another part's leaves (its first index wrong) is a valid
// subtree in the wrong place, the same in both passes 1 time in 32, and
// hashing its parents twice agrees with it; the sum does not. False
// (counted) otherwise, the root spoiled.
static bool tree_shuffled_all(shuffled *t, uint8_t *root, unsigned height,
                              uint32_t first) {
#if SLH_TREE_RECHECK
  t->built = 0;
  t->built_at = 0;
  t->diff = 0;
#endif
  bool ok = tree_shuffled(t, root, height, first);
#if SLH_TREE_RECHECK
  uint32_t cnt = 1u << (height - t->leaf_h);
  uint32_t sum = cnt * first +
                 (uint32_t)((((uint64_t)cnt * (cnt - 1u)) / 2u) << t->leaf_h);
  uint32_t d = (t->built ^ cnt) | (t->built_at ^ sum) | t->diff;
  root[0] ^= (uint8_t)(d | d >> 8 | d >> 16 | d >> 24);
  if (ok && d != 0) {
    fault_detected();
    ok = false;
  }
#endif
  return ok;
}
#endif

// Root of layer j's tree and, with auth, the path of leaf. The kept
// subtree (2^live leaves, the first ones) is built; above it the root is
// hashed with one surrogate per pruned level, a pseudorandom value derived
// from SK.seed, as leanSPHINCS does: the authentication path carries the
// surrogates like any node, so a verifier cannot tell a pruned tree.

static bool layer_root(const slh_params *p, const slh_hash_ctx *hc, unsigned j,
                       uint64_t tree, uint32_t leaf, uint8_t *auth,
                       uint8_t *root, uint8_t *cache_out,
                       const uint8_t *cache_in, bool sign) {
  xmss_ctx x = {p, hc, j, tree, cache_out, cache_in, sign};
  slh_adrs a;
  slh_adrs_init(&a, hc->vt->adrs_layout);
  slh_adrs_set_layer(&a, j);
  slh_adrs_set_tree(&a, tree);
  slh_adrs_set_type(&a, SLH_ADRS_TREE);
#if SLH_SHUFFLE_LEAVES
  if (sign) {
#ifdef SLH_TEST_HOOKS
    slh_test_tree_h = j == 0 && !(slh_test_repeat & 512) ? p->live[j] : 0;
#endif
#if SLH_TREE_RECHECK
    slh_adrs a2;  // the second hashes': built by another call
    wots_adrs(hc, &a2, SLH_ADRS_TREE, j, tree, 0);
#endif
    // The top layer's root is compared with PK.root: no second hash there.
    shuffled t = {
        .hc = hc,
        .adrs = &a,
        .leaf = xmss_leaf,
        .lctx = &x,
        .auth = auth,
        .auth_leaf = leaf,
        .leaf_h = 0,
        .recheck = SLH_TREE_RECHECK && j + 1u < p->d,
#if SLH_TREE_RECHECK
        .adrs2 = &a2,
#endif
#ifdef SLH_TEST_HOOKS
        .kind = 3,
#endif
    };
    bool built = tree_shuffled_all(&t, root, p->live[j], 0);
#ifdef SLH_TEST_HOOKS
    slh_test_tree_h = 0;
#endif
    if (!built) return false;
  } else
#endif
  {
    tree_build(hc, root, p->live[j], &a, 0, xmss_leaf, &x, auth, leaf);
  }
  return prune_up(p, hc, j, tree, root, auth);
}

// Above a pruned tree's kept subtree: root hashed with one sibling per
// pruned level (derived, not built), each into auth if given. False (and
// counted) if a surrogate's two derivations differ.
//
// Each surrogate is derived twice, the second time from an address built
// another way, into a buffer poisoned with another value. Derived once, at a
// fixed point after the kept subtree, one fault there in each pass (a
// skipped address word, a skipped store) gave both passes the same wrong
// surrogate; the authentication path carries it, so the final verification
// agreed on the wrong root and the layer above signed it (hardening.md H21,
// route B; Bonsai's pruned lower layers). Now the fault must hit both
// derivations alike in each pass: four faults, two of them inside the shared
// hash. Bulk schemes draw the surrogates from one stream (leanSPHINCS-160,
// whose only pruned layer is the top one, checked against PK.root).
static bool prune_up(const slh_params *p, const slh_hash_ctx *hc, unsigned j,
                     uint64_t tree, uint8_t *root, uint8_t *auth) {
  size_t n = p->n;
  uint32_t diff = 0;
  if (SLH_HAVE_PRUNING && p->live[j] < p->height[j]) {
    slh_adrs a;
    slh_adrs_init(&a, hc->vt->adrs_layout);
    slh_adrs_set_layer(&a, j);
    slh_adrs_set_tree(&a, tree);
    slh_adrs_set_type(&a, SLH_ADRS_TREE);
    slh_adrs s;
    slh_adrs_init(&s, hc->vt->adrs_layout);
    slh_adrs_set_layer(&s, j);
    slh_adrs_set_tree(&s, tree);
    slh_adrs_set_type(&s, ADRS_SURROGATE);
    // The second derivation's address: copied from the layer's and
    // retyped, not built from scratch as the first one's.
    slh_adrs s2 = a;
    slh_adrs_set_type(&s2, ADRS_SURROGATE);
    bool bulk = BULK(p) && hc->vt->prf_begin != NULL;
    slh_stream st;
    if (bulk) hc->vt->prf_begin(&st, hc, &s);
    uint8_t pair[2 * SLH_MAX_N], chk[SLH_MAX_N];
    for (unsigned z = p->live[j]; z < p->height[j]; z++) {
      memcpy(pair, root, n);
      memset(pair + n, 0x93, n);
      memset(chk, 0x39, n);
      if (bulk) {
        hc->vt->prf_next(&st, pair + n);
        memcpy(chk, pair + n, n);
#if SLH_HAVE_BONSAI
      } else if (zip274(p)) {
        zip_sibling(hc, j, tree, z, pair + n);
        slh_adrs z2 = a;  // ZIP 274's sibling address: the tree's, words 2, 3
        slh_adrs_set_word(&z2, 2, z);
        slh_adrs_set_word(&z2, 3, 1);
        zip_sibling_adrs(hc, &z2, chk);
#endif
      } else {
        slh_adrs_set_word(&s, 3, z);
        slh_prf(hc, pair + n, &s);
        slh_adrs_set_word(&s2, 3, z);
        slh_prf(hc, chk, &s2);
      }
#ifdef SLH_TEST_HOOKS
      // Host tests: the first derivation wrong, in every computation, below
      // the top layer (whose root is checked against PK.root).
      if ((slh_test_repeat & 4) && j + 1 < p->d) {
        pair[n] ^= 1;
        slh_test_repeat_hits |= 4;
      }
#endif
      for (size_t i = 0; i < n; i++) diff |= (uint32_t)(pair[n + i] ^ chk[i]);
      if (auth != NULL) memcpy(auth + z * n, pair + n, n);
      tree_node(hc, root, pair, &a, z + 1, 0, 0);
#ifdef SLH_TEST_HOOKS
      // Host tests (repeat bit 8192): the last pruned level's hash wrong
      // below the top layer, in every computation (the verifier's too:
      // verify_root); bit 16384: its second hash wrong alike.
      bool hooked =
          (slh_test_repeat & 8192) && j + 1u < p->d && z + 1u == p->height[j];
      if (hooked) {
        root[0] ^= 1;
        slh_test_repeat_hits |= 8192;
      }
#endif
#if SLH_TREE_RECHECK
      // Hashed again, below the top layer (hardening.md H29): this root is
      // the one the layer above signs, at a fixed point after the kept
      // subtree, and the verifier hashes it with the same code.
      if (j + 1u < p->d) {
        slh_adrs a2;  // built by another call than the first hash's
        wots_adrs(hc, &a2, SLH_ADRS_TREE, j, tree, 0);
        memset(chk, 0xE7, sizeof(chk));
        tree_node(hc, chk, pair, &a2, z + 1, 0, 0);
#ifdef SLH_TEST_HOOKS
        if (hooked && (slh_test_repeat & 16384)) {
          chk[0] ^= 1;
          slh_test_repeat_hits |= 16384;
        }
#endif
        diff |= node_diff(chk, root, n);
      }
#endif
    }
    memzero(pair, sizeof(pair));
    memzero(chk, sizeof(chk));
    if (bulk) memzero(&st, sizeof(st));
  }
  // By value too (diff < 256): past a skipped branch below, the root is not
  // the one the path leads to.
  root[0] ^= (uint8_t)diff;
  if (diff != 0) {
    fault_detected();
    return false;
  }
  return true;
}

// ---------------------------------------------------------------------------
// FORS
// ---------------------------------------------------------------------------

static void fts_adrs(const slh_hash_ctx *hc, slh_adrs *a, uint32_t type,
                     uint64_t tree, uint32_t keypair) {
  wots_adrs(hc, a, type, 0, tree, keypair);
}

static void fts_secret(const slh_hash_ctx *hc, uint64_t tree, uint32_t keypair,
                       uint32_t idx, uint8_t *out) {
  slh_adrs a;
  fts_adrs(hc, &a, SLH_ADRS_FORS_PRF, tree, keypair);
  slh_adrs_set_word(&a, 3, idx);
  slh_prf(hc, out, &a);
}

#if SLH_HAVE_VERIFY  // a FORS leaf from a revealed secret
static void fts_leaf_from_secret(const slh_hash_ctx *hc, uint64_t tree,
                                 uint32_t keypair, uint32_t idx,
                                 const uint8_t *sk, uint8_t *out) {
  slh_adrs a;
  fts_adrs(hc, &a, SLH_ADRS_FORS_TREE, tree, keypair);
  slh_adrs_set_word(&a, 3, idx);
  slh_thash(hc, out, &a, sk, hc->n);
}
#endif

// leanSPHINCS-style bulk secrets for FORS trees.
static bool fts_bulk(const slh_params *p, const slh_hash_ctx *hc) {
  return BULK(p) && hc->vt->prf_begin != NULL;
}

static void fts_leaf_init(fts_leaf_ctx *f, const slh_hash_ctx *hc,
                          uint64_t tree, uint32_t keypair, uint32_t offset,
                          bool bulk) {
  f->hc = hc;
  f->offset = offset;
  f->bulk = bulk;
  f->sk_out = NULL;
  fts_adrs(hc, &f->prf, SLH_ADRS_FORS_PRF, tree, keypair);
  fts_adrs(hc, &f->leaf, SLH_ADRS_FORS_TREE, tree, keypair);
  if (bulk) {
    slh_adrs_set_word(&f->prf, 3, offset);
    hc->vt->prf_begin(&f->ps, hc, &f->prf);
  }
}

static void fts_leaf(void *ctx, uint32_t idx, uint8_t *out) {
  fts_leaf_ctx *f = ctx;
  const slh_hash_vt *vt = f->hc->vt;
  uint32_t i = f->offset + idx;
  uint8_t sk[SLH_MAX_N];
  // By the leaf's own index: a subtree's leaves count from its first.
  if ((i & 15) == 0) JITTER(f->hc, SLH_JITTER_LEAF_BITS);
  if (f->bulk) {
    vt->prf_next(&f->ps, sk);
    if (f->sk_out != NULL && idx == f->want) ncpy(f->sk_out, sk, f->hc->n);
  } else if (vt->fors_leaf != NULL) {
    vt->fors_leaf(f->hc, out, &f->prf, &f->leaf, i);
    return;
  } else {
    slh_adrs_set_word(&f->prf, 3, i);
    slh_prf(f->hc, sk, &f->prf);
  }
  slh_adrs_set_word(&f->leaf, 3, i);
  slh_thash(f->hc, out, &f->leaf, sk, f->hc->n);
  memzero(sk, sizeof(sk));
}

// ---------------------------------------------------------------------------
// Index layout
// ---------------------------------------------------------------------------

// FIPS 205 tree and leaf index from the digest, then each layer's leaf
// restricted to its kept subtree.
static void parse_positions(const slh_params *p, const uint8_t *digest,
                            positions *pos) {
  // Layers above d stay zero: the passes' positions are compared whole.
  memset(pos, 0, sizeof(*pos));
#if SLH_HAVE_BONSAI
  if (zip274(p)) {
    // ZIP 274: J from bits [k a, k a + h) of D; each layer takes its leaf
    // from J's low bits and hands the rest up as the tree.
    uint64_t j = bits(digest, (size_t)p->k * p->a, total_height(p));
    for (unsigned l = 0; l < p->d; l++) {
      pos->leaf[l] = (uint32_t)(j & ((1u << p->height[l]) - 1));
      j >>= p->height[l];
      pos->tree[l] = j;
    }
    return;
  }
#endif
  unsigned tree_bits = total_height(p) - p->height[0];
  const uint8_t *t = digest + fts_digest_bytes(p);
  const uint8_t *l = t + (tree_bits + 7) / 8;
  uint64_t idx_tree = 0;
  for (unsigned i = 0; i < (tree_bits + 7) / 8; i++) {
    idx_tree = (idx_tree << 8) | t[i];
  }
  if (tree_bits < 64) idx_tree &= ((uint64_t)1 << tree_bits) - 1;
  uint32_t idx_leaf = 0;
  for (unsigned i = 0; i < (p->height[0] + 7u) / 8; i++) {
    idx_leaf = (idx_leaf << 8) | l[i];
  }
  idx_leaf &= (1u << p->height[0]) - 1;

  uint32_t leaf[SLH_MAX_D];
  leaf[0] = idx_leaf;
  for (unsigned j = 1; j < p->d; j++) {
    leaf[j] = (uint32_t)(idx_tree & ((1u << p->height[j]) - 1));
    idx_tree >>= p->height[j];
  }
  uint64_t tree = 0;
  for (int j = p->d - 1; j >= 0; j--) {
    pos->tree[j] = tree;
    pos->leaf[j] = leaf[j];
#ifdef SLH_TEST_HOOKS
    if ((slh_test_repeat & 2) && j == 1 && leaf[j] != 0) {
      pos->leaf[j] = 0;
      slh_test_repeat_hits |= 2;
    }
#endif
    tree = (tree << p->height[j]) | leaf[j];
  }
}

#if SLH_DECODE_TWICE
// nbits of digest from bit at, one bit at a time (positions_diff).
static uint64_t bits_slow(const uint8_t *digest, size_t at, unsigned nbits) {
  uint64_t v = 0;
  for (unsigned b = 0; b < nbits; b++, at++) {
    v = (v << 1) | ((digest[at >> 3] >> (7 - (at & 7))) & 1u);
  }
  return v;
}

// The positions read a second, different way: the whole index from the
// digest one bit at a time, then each layer's leaf its low bits and its
// tree the rest. 0 when they agree with pos. Why: as with digits_diff, the
// positions are derived at a fixed point of each unit in both passes and
// again by the verifier, so one skipped store (a leaf left 0: the key signs
// a foreign root, and the signature still verifies) repeats in all three.
static uint32_t positions_diff(const slh_params *p, const uint8_t *digest,
                               const positions *pos) {
  // The bottom layer's leaf and the tree index above it (at most 63 bits:
  // the whole index of 128f, 66 bits, does not fit a word).
  uint64_t it;
  uint32_t il;
#if SLH_HAVE_BONSAI
  if (zip274(p)) {
    uint64_t j = bits_slow(digest, (size_t)p->k * p->a, total_height(p));
    il = (uint32_t)(j & ((1u << p->height[0]) - 1));
    it = j >> p->height[0];
  } else
#endif
  {
    unsigned tree_bits = total_height(p) - p->height[0];
    unsigned tb = (tree_bits + 7) / 8, lb = (p->height[0] + 7u) / 8;
    size_t t = 8 * fts_digest_bytes(p);
    it = bits_slow(digest, t + 8 * tb - tree_bits, tree_bits);
    il = (uint32_t)bits_slow(digest, t + 8 * tb + 8 * lb - p->height[0],
                             p->height[0]);
  }
  uint32_t d = pos->leaf[0] ^ il;
  d |= (uint32_t)(pos->tree[0] ^ it) | (uint32_t)((pos->tree[0] ^ it) >> 32);
  volatile unsigned l;
  for (l = 1; l < p->d; l++) {
    uint64_t t = it >> p->height[l];
    d |= pos->leaf[l] ^ (uint32_t)(it & ((1u << p->height[l]) - 1));
    d |= (uint32_t)(pos->tree[l] ^ t) | (uint32_t)((pos->tree[l] ^ t) >> 32);
    it = t;
  }
  return d | (l ^ p->d);
}
#endif

// Whether every layer's leaf lies in its kept subtree. A pruned signer
// grinds R until it does; the verifier reads full indices and never knows.
static bool in_kept(const slh_params *p, const positions *pos) {
  if (!SLH_HAVE_PRUNING) return true;
  for (unsigned j = 0; j < p->d; j++) {
    if (pos->leaf[j] >> p->live[j]) return false;
  }
  return true;
}

// A FORS tree through the backend's fors_tree slot, when it has one and
// the secrets are not drawn in bulk. False: build it with tree_build.
static bool fts_tree_slot(const slh_hash_ctx *hc, uint8_t *root,
                          unsigned height, uint64_t tree, uint32_t keypair,
                          uint32_t offset, bool bulk, uint8_t *auth,
                          uint32_t auth_leaf, uint8_t *sk_out) {
  const slh_hash_vt *vt = hc->vt;
  // With jitter, the core's walk, whose leaves have the hook.
  if (SLH_RANDOM_DELAYS || vt->fors_tree == NULL) return false;
  slh_adrs prf, node;
  fts_adrs(hc, &prf, SLH_ADRS_FORS_PRF, tree, keypair);
  fts_adrs(hc, &node, SLH_ADRS_FORS_TREE, tree, keypair);
  slh_tree_out out = {auth, auth_leaf, sk_out};
  return vt->fors_tree(hc, root, height, offset, &prf, &node, &out, bulk);
}

#if SLH_SHUFFLE_SUBTREES
// A FORS tree's subtrees for the shuffled build.
typedef struct {
  const slh_hash_ctx *hc;
  uint64_t tree;
  uint32_t keypair;
  unsigned height;  // of a subtree
  uint8_t *auth;
  uint32_t leaf;  // the revealed leaf, counted over the key pair's trees
#ifdef SLH_TEST_HOOKS
  bool hook;  // the next subtree built is a pass's first
#endif
} fts_part_ctx;

// The root of the subtree of 2^height leaves from leaf index at, with the
// path's nodes inside it if the revealed leaf is there: through the
// backend's FORS routine where it has one, as a whole tree is.
static void fts_part(void *ctx, uint32_t at, uint8_t *out) {
  fts_part_ctx *c = ctx;
  bool here = ((c->leaf ^ at) >> c->height) == 0;
  uint8_t *auth = here ? c->auth : NULL;
  uint32_t leaf = here ? c->leaf - at : 0;
  if (!fts_tree_slot(c->hc, out, c->height, c->tree, c->keypair, at, false,
                     auth, leaf, NULL)) {
    fts_leaf_ctx f;
    fts_leaf_init(&f, c->hc, c->tree, c->keypair, at, false);
    slh_adrs a;
    fts_adrs(c->hc, &a, SLH_ADRS_FORS_TREE, c->tree, c->keypair);
    tree_build(c->hc, out, c->height, &a, at, fts_leaf, &f, auth, leaf);
    memzero(&f, sizeof(f));
  }
#ifdef SLH_TEST_HOOKS
  // Host tests (repeat bit 1024): the first subtree a pass builds gets a
  // wrong root, at a fixed point of every pass.
  if (c->hook && (slh_test_repeat & 1024)) {
    out[0] ^= 1;
    slh_test_repeat_hits |= 1024;
  }
  c->hook = false;
#endif
}

#ifdef SLH_TEST_HOOKS
// Host tests: set by a pass's first FORS unit (slh_steps.c), for that tree.
static bool slh_test_fors_first;
#endif

static bool fts_tree_shuffled(const slh_hash_ctx *hc, uint8_t *root,
                              unsigned height, uint64_t tree, uint32_t keypair,
                              uint32_t offset, uint8_t *auth, uint32_t leaf) {
  unsigned sub = height > CUT_BITS ? height - CUT_BITS : 0;
  fts_part_ctx c = {.hc = hc,
                    .tree = tree,
                    .keypair = keypair,
                    .height = sub,
                    .auth = auth,
                    .leaf = offset + leaf};
  slh_adrs a;
  fts_adrs(hc, &a, SLH_ADRS_FORS_TREE, tree, keypair);
#if SLH_TREE_RECHECK
  slh_adrs a2;  // the second hashes': built word by word, not by fts_adrs
  slh_adrs_init(&a2, hc->vt->adrs_layout);
  slh_adrs_set_tree(&a2, tree);
  slh_adrs_set_type(&a2, SLH_ADRS_FORS_TREE);
  slh_adrs_set_word(&a2, 1, keypair);
#endif
  shuffled t = {
      .hc = hc,
      .adrs = &a,
      .leaf = fts_part,
      .lctx = &c,
      .auth = auth,
      .auth_leaf = offset + leaf,
      .leaf_h = (uint8_t)sub,
      .recheck = SLH_TREE_RECHECK,
#if SLH_TREE_RECHECK
      .adrs2 = &a2,
#endif
#ifdef SLH_TEST_HOOKS
      .kind = 5,
#endif
  };
#ifdef SLH_TEST_HOOKS
  // Host tests (repeat bit 512): bits 8, 16 and 128 act on the pass's first
  // FORS tree, not on layer 0's.
  c.hook = slh_test_fors_first;
  slh_test_tree_h = slh_test_fors_first && (slh_test_repeat & 512) ? height : 0;
  slh_test_fors_first = false;
#endif
  bool ok = tree_shuffled_all(&t, root, height, offset);
#ifdef SLH_TEST_HOOKS
  slh_test_tree_h = 0;
#endif
  return ok;
}
#endif

// ---------------------------------------------------------------------------
// Keygen, sign, verify
// ---------------------------------------------------------------------------

// The key but PK.root, and the hash context for its top layer.
static bool keygen_key(const slh_params *p, const slh_hash_vt *vt, slh_key *key,
                       slh_hash_ctx *ctx, const uint8_t *seed) {
  size_t n = p->n;
  memset(key, 0, sizeof(*key));
  if (!slh_params_valid(p)) return false;
  size_t sl = sk_len(p);
  memcpy(key->sk_seed, seed, sl);
  memcpy(key->sk_prf, seed + sl, sl);
  memcpy(key->pk_seed, seed + 2 * sl, n);
  slh_hash_ctx hc;
  if (!key_ctx(&hc, p, vt, key)) {
    memzero(key, sizeof(*key));
    return false;
  }
  *ctx = hc;
  memzero(&hc, sizeof(hc));
  return true;
}

static bool keygen_body(const slh_params *p, const slh_hash_vt *vt,
                        slh_key *key, const uint8_t *seed, uint8_t *top_cache) {
  slh_hash_ctx hc;
  // Only an admissible set and backend, before any call through the
  // backend (hardening.md H24, H33); the key records both (slh_key_commit).
  uint8_t dg[32];
  if (slh_params_inadmissible(p, dg) != 0) return false;
  if (slh_backend_inadmissible(vt) != 0) return false;
  if (!keygen_key(p, vt, key, &hc, seed)) return false;
  // False: a pruned level's surrogate derived two ways differed (counted).
  bool ok = layer_root(p, &hc, p->d - 1, 0, 0, NULL, key->pk_root, top_cache,
                       NULL, false);
  slh_key_commit(dg, vt->suite, key->set_digest);
  memzero(&hc, sizeof(hc));
  if (!ok) memzero(key, sizeof(*key));
  return ok;
}

// A signature in one call: the steps (below) in a loop, all of FORS in the
// first.
static size_t sign_steps(const slh_params *p, const slh_hash_vt *vt,
                         const slh_key *key, const slh_msgv *mv,
                         const uint8_t *opt_rand, const uint8_t *top_cache,
                         uint8_t *sig, slh_sign_steps steps) {
  slh_sign_session s;
  if (!slh_sign_begin_pre(&s, p, vt, key, mv->pre, mv->pre_len, mv->msg,
                          mv->msg_len, opt_rand, top_cache, sig,
                          steps | SLH_STEPS_FORS_ONCE)) {
    return 0;
  }
  int r;
  while ((r = slh_sign_step(&s)) > 0) {
  }
  if (r < 0) return 0;  // the step zeroed the session
  return slh_sign_finish(&s);
}

#if SLH_HAVE_VERIFY
#endif

static size_t sign_checked_body(const slh_params *p, const slh_hash_vt *vt,
                                slh_sign_mode mode, const slh_key *key,
                                const slh_msgv *mv, const uint8_t *opt_rand,
                                const uint8_t *top_cache, uint8_t *sig) {
  // An invalid set has no defined signature size to wipe on failure.
  if (!slh_params_valid(p)) return 0;
  // The modes this build has: SLH_SIGN_VERIFIED needs verify, the redundant
  // one the redundant computation.
  if ((mode == SLH_SIGN_VERIFIED && !SLH_HAVE_VERIFY) ||
      (mode == SLH_SIGN_REDUNDANT && !SLH_HAVE_REDUNDANT)) {
    return 0;
  }
  // SLH_SIGN_REDUNDANT is the stepped redundant signature: two passes
  // compared (whole, then verified with SLH_HAVE_VERIFY; or per unit with
  // SLH_REDUNDANT_PER_STEP).
  size_t len = sign_steps(
      p, vt, key, mv, opt_rand, top_cache, sig,
      mode == SLH_SIGN_REDUNDANT ? SLH_STEPS_REDUNDANT : SLH_STEPS_FORS_TREES);
#if SLH_HAVE_VERIFY
  if (len != 0 && mode == SLH_SIGN_VERIFIED &&
      !verify_body(p, vt, key->pk_seed, key->pk_root, mv, sig, len)) {
    len = 0;
  }
#endif
  if (len == 0 && mode != SLH_SIGN_FAST) memzero(sig, slh_sig_bytes(p));
  return len;
}

#if SLH_HAVE_VERIFY
// The root the signature leads to, written to root only when the signature
// is well formed (its length, the parameters, every WOTS key) and the whole
// path was computed: an early return leaves root as the caller set it. The
// comparison with PK.root is the caller's (verify_body; the signer's final
// verification compares folds of both, slh_steps.c verify_word). pk_root is
// still an input: H_msg takes it.
static bool verify_root(const slh_params *p, const slh_hash_vt *vt,
                        const uint8_t *pk_seed, const uint8_t *pk_root,
                        const slh_msgv *mv, const uint8_t *sig, size_t sig_len,
                        uint8_t root[SLH_MAX_N], const slh_unmask *um,
                        bool first) {
  size_t n = p->n;
  if (!slh_params_valid(p) || sig_len != slh_sig_bytes(p)) return false;
  if (!slh_backend_fits(p, vt)) return false;
  slh_hash_ctx hc;
  slh_hash_init(&hc, vt, p->n, pk_seed, NULL);
  uint8_t digest[MAX_DIGEST];
  h_msg(p, &hc, sig_part(um, sig, 0, n), pk_root, mv, digest, digest_bytes(p));
  size_t off = n;
  const uint8_t *in;
  positions pos;
  parse_positions(p, digest, &pos);
#if SLH_DECODE_TWICE
  if (positions_diff(p, digest, &pos) != 0) {
    fault_detected();
    return false;
  }
#endif
  uint8_t node[SLH_MAX_N];

  slh_adrs roots;
  fts_adrs(&hc, &roots, SLH_ADRS_FORS_ROOTS, pos.tree[0], pos.leaf[0]);
  slh_stream st;
  slh_t_begin(&st, &hc, &roots);
  for (unsigned i = 0; i < p->k; i++) {
    uint32_t leaf = (uint32_t)bits(digest, i * p->a, p->a);
    uint32_t offset = i << p->a;
    uint8_t root[SLH_MAX_N];
    in = sig_part(um, sig, off, (p->a + 1) * n);
    fts_leaf_from_secret(&hc, pos.tree[0], pos.leaf[0], offset + leaf, in,
                         root);
    slh_adrs a;
    fts_adrs(&hc, &a, SLH_ADRS_FORS_TREE, pos.tree[0], pos.leaf[0]);
    climb(&hc, root, leaf, in + n, p->a, &a, offset);
    slh_t_absorb(&st, root, n);
    off += (p->a + 1) * n;
  }
  slh_t_finish(&st, node);
#ifdef SLH_TEST_HOOKS
  // Host tests (repeat bit 2048): the FORS public key's hash wrong, as in
  // each pass (slh_steps.c fors_unit).
  if (slh_test_repeat & 2048) node[0] ^= 1;
#endif

  for (unsigned j = 0; j < p->d; j++) {
    uint8_t leaf_node[SLH_MAX_N];
    in = sig_part(um, sig, off, wots_sig_bytes(p));
    if (!wots_pk_from_sig(p, &hc, j, pos.tree[j], pos.leaf[j], node, in,
                          leaf_node, first)) {
      return false;
    }
    off += wots_sig_bytes(p);
    slh_adrs a;
    slh_adrs_init(&a, vt->adrs_layout);
    slh_adrs_set_layer(&a, j);
    slh_adrs_set_tree(&a, pos.tree[j]);
    slh_adrs_set_type(&a, SLH_ADRS_TREE);
    in = sig_part(um, sig, off, (size_t)p->height[j] * n);
    climb(&hc, leaf_node, pos.leaf[j], in, p->height[j], &a, 0);
#ifdef SLH_TEST_HOOKS
    // Host tests (repeat bit 8192): the last pruned level's hash wrong
    // below the top layer, as in each pass (prune_up).
    if ((slh_test_repeat & 8192) && j + 1u < p->d &&
        p->live[j] < p->height[j]) {
      leaf_node[0] ^= 1;
    }
#endif
    memcpy(node, leaf_node, n);
    off += (size_t)p->height[j] * n;
  }
  memcpy(root, node, n);
  return true;
}

static bool verify_body(const slh_params *p, const slh_hash_vt *vt,
                        const uint8_t *pk_seed, const uint8_t *pk_root,
                        const slh_msgv *mv, const uint8_t *sig,
                        size_t sig_len) {
  uint8_t root[SLH_MAX_N];
  return verify_root(p, vt, pk_seed, pk_root, mv, sig, sig_len, root, NULL,
                     false) &&
         memcmp(root, pk_root, p->n) == 0;
}
#endif  // SLH_HAVE_VERIFY

bool slh_keygen(const slh_params *p, const slh_hash_vt *vt, slh_key *key,
                const uint8_t *seed, uint8_t *top_cache) {
  return keygen_body(p, vt, key, seed, top_cache);
}

// A message without a prefix (an empty one: no NULL pointer to the hashes).
static const uint8_t NO_PRE[1] = {0};

static slh_msgv msgv(const uint8_t *pre, size_t pre_len, const uint8_t *msg,
                     size_t msg_len) {
  slh_msgv mv = {pre != NULL ? pre : NO_PRE, pre != NULL ? pre_len : 0, msg,
                 msg_len};
  return mv;
}

size_t slh_sign(const slh_params *p, const slh_hash_vt *vt, const slh_key *key,
                const uint8_t *msg, size_t msg_len, const uint8_t *opt_rand,
                const uint8_t *top_cache, uint8_t *sig) {
  const slh_msgv mv = msgv(NULL, 0, msg, msg_len);
  return sign_steps(p, vt, key, &mv, opt_rand, top_cache, sig,
                    SLH_STEPS_FORS_TREES);
}

size_t slh_sign_checked(const slh_params *p, const slh_hash_vt *vt,
                        slh_sign_mode mode, const slh_key *key,
                        const uint8_t *msg, size_t msg_len,
                        const uint8_t *opt_rand, const uint8_t *top_cache,
                        uint8_t *sig) {
  return slh_sign_checked_pre(p, vt, mode, key, NULL, 0, msg, msg_len, opt_rand,
                              top_cache, sig);
}

size_t slh_sign_checked_pre(const slh_params *p, const slh_hash_vt *vt,
                            slh_sign_mode mode, const slh_key *key,
                            const uint8_t *pre, size_t pre_len,
                            const uint8_t *msg, size_t msg_len,
                            const uint8_t *opt_rand, const uint8_t *top_cache,
                            uint8_t *sig) {
  const slh_msgv mv = msgv(pre, pre_len, msg, msg_len);
  return sign_checked_body(p, vt, mode, key, &mv, opt_rand, top_cache, sig);
}

#if SLH_HAVE_VERIFY
bool slh_verify(const slh_params *p, const slh_hash_vt *vt,
                const uint8_t *pk_seed, const uint8_t *pk_root,
                const uint8_t *msg, size_t msg_len, const uint8_t *sig,
                size_t sig_len) {
  return slh_verify_pre(p, vt, pk_seed, pk_root, NULL, 0, msg, msg_len, sig,
                        sig_len);
}

bool slh_verify_pre(const slh_params *p, const slh_hash_vt *vt,
                    const uint8_t *pk_seed, const uint8_t *pk_root,
                    const uint8_t *pre, size_t pre_len, const uint8_t *msg,
                    size_t msg_len, const uint8_t *sig, size_t sig_len) {
  const slh_msgv mv = msgv(pre, pre_len, msg, msg_len);
  return verify_body(p, vt, pk_seed, pk_root, &mv, sig, sig_len);
}
#endif  // SLH_HAVE_VERIFY
