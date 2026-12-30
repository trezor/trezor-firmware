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

// SHAKE256 (FIPS 205), SHAKE128 and Keccak-256 share one in-place sponge:
// rate 136 (168 for SHAKE128) and the padding byte differ. SHAKE128 is not
// a FIPS 205 instance: its F, H, T and PRF are SHAKE128, H_msg and PRF_msg
// stay SHAKE256 (SLH_MSG_FAMILY_SHAKE), for comparing the permutation count.
// PK.seed (n bytes) is shorter than the rate, so there is no midstate to
// precompute: F and H are one permutation.

#include <string.h>

#include <sec/slh_hash.h>

#include "memzero.h"
#include "sha3.h"

#if SLH_HASH_KECCAK

// The Keccak-f[1600] implementations, each where the build has it: on
// trezor-crypto's (always), mldsa-native's C (SLH_KECCAK_HAVE_MLDSA: linked
// for ML-DSA, or compiled alone), XKCP's ARMv7-M assembly
// (SLH_KECCAK_HAVE_XKCP, xkcp/) and hardware-wallet-benchmark's Thumb-2
// (SLH_KECCAK_HAVE_ETH, eth/: fetched, not in the repository). A build signs
// on one of them: mldsa-native's by default (SLH_KECCAK_PERM_MLDSA, set by
// build.rs: the fastest on the Safe 7), else the one a define names
// (SLH_KECCAK_ETH, _XKCP; SLH_KECCAK_MLDSA=0: trezor-crypto's); with
// SLH_KECCAK_RUNTIME=1 (benchmark builds) on the one slh_keccak_select picks,
// through a pointer: one indirect call per permutation of 12,000 to 20,000
// instructions. A build without it uses one of the wrappers below (the others:
// unused).

__attribute__((unused)) static void perm_tc(uint64_t s[25]) { keccak_f1600(s); }

#if SLH_KECCAK_HAVE_MLDSA
// mldsa-native's state is 25 little-endian lanes, the same as ours.
void mldsa_keccakf1600_permute(uint64_t *state);
__attribute__((unused)) static void perm_mldsa(uint64_t s[25]) {
  mldsa_keccakf1600_permute(s);
}
#endif

#if SLH_KECCAK_HAVE_XKCP
void slh_keccak_xkcp_f1600(uint64_t s[25]);  // slh_keccak_xkcp.c
__attribute__((unused)) static void perm_xkcp(uint64_t s[25]) {
  slh_keccak_xkcp_f1600(s);
}
#endif

#if SLH_KECCAK_HAVE_ETH
// Its state is bit-interleaved on the device, so each permutation converts
// the 25 lanes in and out.
#include "eth/eth_names.h"
// After the renames, so its declarations take the eth_ names.
#include "eth/keccak.h"

__attribute__((unused)) static void perm_eth(uint64_t s[25]) {
  static bool ready = false;
  if (!ready) {
    keccak_setup();  // the round constants to RAM
    ready = true;
  }
  uint32_t e[50] = {0};
  keccak_absorb(e, (const uint32_t *)s, 50);
  keccak_permute(e);
  keccak_squeeze((uint32_t *)s, e, 50);
}
#endif

#if SLH_KECCAK_ETH && SLH_KECCAK_HAVE_ETH
#define PERM_DEFAULT perm_eth
#elif SLH_KECCAK_XKCP && SLH_KECCAK_HAVE_XKCP
#define PERM_DEFAULT perm_xkcp
#elif SLH_KECCAK_PERM_MLDSA && SLH_KECCAK_HAVE_MLDSA
#define PERM_DEFAULT perm_mldsa
#else
#define PERM_DEFAULT perm_tc
#endif

#if SLH_KECCAK_RUNTIME
static void (*g_perm)(uint64_t s[25]) = PERM_DEFAULT;
// No permutation selected explicitly: the build's own path (with
// SLH_KECCAK_NATIVE_THASH, its one-block hashes).
static bool g_default = true;

static bool select_perm(slh_keccak_impl impl) {
  switch (impl) {
    case SLH_KECCAK_IMPL_DEFAULT:
      g_perm = PERM_DEFAULT;
      return true;
    case SLH_KECCAK_IMPL_TC:
      g_perm = perm_tc;
      return true;
#if SLH_KECCAK_HAVE_MLDSA
    case SLH_KECCAK_IMPL_MLDSA:
      g_perm = perm_mldsa;
      return true;
#endif
#if SLH_KECCAK_HAVE_XKCP
    case SLH_KECCAK_IMPL_XKCP:
      g_perm = perm_xkcp;
      return true;
#endif
#if SLH_KECCAK_HAVE_ETH
    case SLH_KECCAK_IMPL_ETH:
      g_perm = perm_eth;
      return true;
#endif
    default:
      return false;
  }
}

bool slh_keccak_select(slh_keccak_impl impl) {
  if (!select_perm(impl)) return false;
  g_default = impl == SLH_KECCAK_IMPL_DEFAULT;
  return true;
}

static inline void permute(uint64_t *s) {
  slh_keccak_permutations++;
  g_perm(s);
}
#else
static inline void permute(uint64_t *s) {
  slh_keccak_permutations++;
  PERM_DEFAULT(s);
}
#endif

#if SLH_KECCAK_NATIVE_THASH && SLH_KECCAK_HAVE_BI
void slh_keccak_bi_thash_20(uint8_t *out, const uint8_t *seed,
                            const uint8_t *adrs, const uint8_t *in,
                            size_t inlen);

static bool native_thash(const slh_hash_ctx *hc, uint8_t *out,
                         const slh_adrs *adrs, const uint8_t *in,
                         size_t inlen) {
#if SLH_KECCAK_RUNTIME
  // A permutation selected explicitly (benchmark controls, the default's
  // included): the generic sponge on it.
  if (!g_default) return false;
#endif
  if (hc->n != 20 || adrs->len != SLH_ADRS_COMPRESSED ||
      (inlen != 20 && inlen != 24 && inlen != 40)) {
    return false;
  }
  slh_keccak_permutations++;
  slh_keccak_bi_thash_20(out, hc->pk_seed, adrs->b, in, inlen);
  return true;
}
#else
#define native_thash(hc, out, adrs, in, inlen) false
#endif

void slh_keccak_f1600(uint64_t s[25]) { permute(s); }

// The state is 25 little-endian lanes, so on a little-endian core its bytes
// are the rate block's bytes in order: absorbing XORs 8 bytes at a time into
// them, squeezing copies them out. __builtin_memcpy: plain (unaligned) loads
// and stores, also in the freestanding firmware build, where memcpy stays a
// call. Elsewhere, a byte at a time into its lane.
#if defined(__BYTE_ORDER__) && __BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__
#define LANE_BYTES 1
#else
#define LANE_BYTES 0
#endif

#if LANE_BYTES
static inline uint8_t *state_bytes(slh_keccak_state *k) {
  return (uint8_t *)k->s;
}

static inline uint64_t load64(const uint8_t *p) {
  uint64_t v;
  __builtin_memcpy(&v, p, 8);
  return v;
}

static inline void store64(uint8_t *p, uint64_t v) {
  __builtin_memcpy(p, &v, 8);
}

static void xor_bytes(uint8_t *d, const uint8_t *in, size_t n) {
  for (; n >= 8; n -= 8, d += 8, in += 8) {
    store64(d, load64(d) ^ load64(in));
  }
  for (; n > 0; n--) *d++ ^= *in++;
}
#endif

static void sponge_absorb(slh_keccak_state *k, const uint8_t *in,
                          size_t inlen) {
#if LANE_BYTES
  size_t pos = k->pos;
  while (inlen > 0) {
    size_t take = k->rate - pos;
    if (take > inlen) take = inlen;
    xor_bytes(state_bytes(k) + pos, in, take);
    pos += take;
    in += take;
    inlen -= take;
    if (pos == k->rate) {
      permute(k->s);
      pos = 0;
    }
  }
  k->pos = (uint32_t)pos;
#else
  for (size_t i = 0; i < inlen; i++) {
    k->s[k->pos / 8] ^= (uint64_t)in[i] << (8 * (k->pos % 8));
    if (++k->pos == k->rate) {
      permute(k->s);
      k->pos = 0;
    }
  }
#endif
}

// len bytes of the state from byte pos (pos + len <= rate).
static void squeeze_bytes(slh_keccak_state *k, size_t pos, uint8_t *out,
                          size_t len) {
#if LANE_BYTES
  memcpy(out, state_bytes(k) + pos, len);
#else
  for (size_t i = 0; i < len; i++, pos++) {
    out[i] = (uint8_t)(k->s[pos / 8] >> (8 * (pos % 8)));
  }
#endif
}

static void sponge_begin(slh_keccak_state *k, uint8_t pad, uint8_t rate,
                         const slh_hash_ctx *hc, const slh_adrs *adrs) {
  memset(k->s, 0, sizeof(k->s));
  k->pos = 0;
  k->pad = pad;
  k->rate = rate;
  sponge_absorb(k, hc->pk_seed, hc->n);
  sponge_absorb(k, adrs->b, adrs->len);
}

static void sponge_pad(slh_keccak_state *k) {
  k->s[k->pos / 8] ^= (uint64_t)k->pad << (8 * (k->pos % 8));
  k->s[(k->rate - 1u) / 8] ^= (uint64_t)0x80 << (8 * ((k->rate - 1u) % 8));
  permute(k->s);
}

// n <= rate, so one squeeze block suffices.
static void sponge_finish(slh_keccak_state *k, uint8_t *out, size_t n) {
  sponge_pad(k);
  squeeze_bytes(k, 0, out, n);
}

static void seed(slh_hash_ctx *hc) { (void)hc; }

#if SLH_HAVE_LEANSPHINCS128 || SLH_HAVE_LEANSPHINCS160
// Keccak-256 (pad 0x01) or SHAKE256 (pad 0x1f) of the parts, out_len bytes.
static void sponge_parts(uint8_t pad, const uint8_t *const *parts,
                         const size_t *lens, size_t count, uint8_t *out,
                         size_t out_len) {
  slh_keccak_state k;
  memset(&k, 0, sizeof(k));
  k.pad = pad;
  k.rate = 136;
  for (size_t i = 0; i < count; i++) sponge_absorb(&k, parts[i], lens[i]);
  sponge_pad(&k);
  for (size_t done = 0; done < out_len;) {
    if (done != 0) permute(k.s);
    size_t take = out_len - done < k.rate ? out_len - done : k.rate;
    squeeze_bytes(&k, 0, out + done, take);
    done += take;
  }
  memzero(&k, sizeof(k));
}

void slh_keccak256(const uint8_t *const *parts, const size_t *lens,
                   size_t count, uint8_t out[32]) {
  sponge_parts(0x01, parts, lens, count, out, 32);
}

void slh_shake256(const uint8_t *const *parts, const size_t *lens, size_t count,
                  uint8_t *out, size_t out_len) {
  sponge_parts(0x1f, parts, lens, count, out, out_len);
}
#endif

// SHAKE(PK.seed || ADRS || SK.seed), squeezed n bytes at a time: SHAKE256,
// or SHAKE128 for the shake128 backend.
static void prf_start(slh_stream *st, uint8_t rate, const slh_hash_ctx *hc,
                      const slh_adrs *adrs) {
  st->hc = hc;
  slh_keccak_state *k = &st->u.keccak;
  sponge_begin(k, 0x1f, rate, hc, adrs);
  sponge_absorb(k, hc->sk_seed, hc->sk_len);
  sponge_pad(k);
  k->pos = 0;
}

static void prf_next(slh_stream *st, uint8_t *out) {
  slh_keccak_state *k = &st->u.keccak;
  for (size_t left = st->hc->n; left > 0;) {
    if (k->pos == k->rate) {
      permute(k->s);
      k->pos = 0;
    }
    size_t take = k->rate - k->pos;
    if (take > left) take = left;
    squeeze_bytes(k, k->pos, out, take);
    k->pos += (uint32_t)take;
    out += take;
    left -= take;
  }
}

#define VARIANT(NAME, STR, PAD, RATE, PRF_RATE, FAMILY, LAYOUT, SUITE) \
  static void NAME##_thash(const slh_hash_ctx *hc, uint8_t *out,       \
                           const slh_adrs *adrs, const uint8_t *in,    \
                           size_t inlen) {                             \
    if (LAYOUT == SLH_ADRS_COMPRESSED &&                               \
        native_thash(hc, out, adrs, in, inlen)) {                      \
      return;                                                          \
    }                                                                  \
    /* sponge_begin sets every field: no zeroing before it. */         \
    SLH_UNINIT slh_keccak_state k;                                     \
    sponge_begin(&k, PAD, RATE, hc, adrs);                             \
    sponge_absorb(&k, in, inlen);                                      \
    sponge_finish(&k, out, hc->n);                                     \
  }                                                                    \
  static void NAME##_t_begin(slh_stream *st, const slh_hash_ctx *hc,   \
                             const slh_adrs *adrs) {                   \
    st->hc = hc;                                                       \
    sponge_begin(&st->u.keccak, PAD, RATE, hc, adrs);                  \
  }                                                                    \
  static void NAME##_prf_begin(slh_stream *st, const slh_hash_ctx *hc, \
                               const slh_adrs *adrs) {                 \
    prf_start(st, PRF_RATE, hc, adrs);                                 \
  }                                                                    \
  const slh_hash_vt slh_hash_##NAME = {                                \
      .name = STR,                                                     \
      .adrs_layout = LAYOUT,                                           \
      .msg_family = FAMILY,                                            \
      .suite = SUITE,                                                  \
      .seed = seed,                                                    \
      .thash = NAME##_thash,                                           \
      .t_begin = NAME##_t_begin,                                       \
      .t_absorb = t_absorb,                                            \
      .t_finish = t_finish,                                            \
      .prf_begin = NAME##_prf_begin,                                   \
      .prf_next = prf_next,                                            \
      .long_sk = true,                                                 \
  };

static void t_absorb(slh_stream *st, const uint8_t *in, size_t inlen) {
  sponge_absorb(&st->u.keccak, in, inlen);
}

static void t_finish(slh_stream *st, uint8_t *out) {
  sponge_finish(&st->u.keccak, out, st->hc->n);
}

#if SLH_SHAKE_MLDSA
// FIPS 205 SHAKE256 on ML-DSA's sponge: F, H, T and the PRF stream. The
// stream keeps ML-DSA's context in place of ours (the same leading fields).
static slh_mldsa_shake256ctx *mctx(slh_keccak_state *k) {
  return (slh_mldsa_shake256ctx *)(void *)k;
}

static void shake_thash(const slh_hash_ctx *hc, uint8_t *out,
                        const slh_adrs *adrs, const uint8_t *in, size_t inlen) {
  slh_mldsa_shake256ctx c;
  mldsa_shake256_init(&c);
  mldsa_shake256_absorb(&c, hc->pk_seed, hc->n);
  mldsa_shake256_absorb(&c, adrs->b, adrs->len);
  mldsa_shake256_absorb(&c, in, inlen);
  mldsa_shake256_finalize(&c);
  mldsa_shake256_squeeze(out, hc->n, &c);
  mldsa_shake256_release(&c);
}

static void shake_t_begin(slh_stream *st, const slh_hash_ctx *hc,
                          const slh_adrs *adrs) {
  st->hc = hc;
  slh_mldsa_shake256ctx *c = mctx(&st->u.keccak);
  mldsa_shake256_init(c);
  mldsa_shake256_absorb(c, hc->pk_seed, hc->n);
  mldsa_shake256_absorb(c, adrs->b, adrs->len);
}

static void shake_t_absorb(slh_stream *st, const uint8_t *in, size_t inlen) {
  mldsa_shake256_absorb(mctx(&st->u.keccak), in, inlen);
}

static void shake_t_finish(slh_stream *st, uint8_t *out) {
  slh_mldsa_shake256ctx *c = mctx(&st->u.keccak);
  mldsa_shake256_finalize(c);
  mldsa_shake256_squeeze(out, st->hc->n, c);
  mldsa_shake256_release(c);
}

// SHAKE256(PK.seed || ADRS || SK.seed), squeezed n bytes at a time.
static void shake_prf_begin(slh_stream *st, const slh_hash_ctx *hc,
                            const slh_adrs *adrs) {
  st->hc = hc;
  slh_mldsa_shake256ctx *c = mctx(&st->u.keccak);
  mldsa_shake256_init(c);
  mldsa_shake256_absorb(c, hc->pk_seed, hc->n);
  mldsa_shake256_absorb(c, adrs->b, adrs->len);
  mldsa_shake256_absorb(c, hc->sk_seed, hc->sk_len);
  mldsa_shake256_finalize(c);
}

static void shake_prf_next(slh_stream *st, uint8_t *out) {
  mldsa_shake256_squeeze(out, st->hc->n, mctx(&st->u.keccak));
}

const slh_hash_vt slh_hash_shake = {
    .name = "shake",
    .adrs_layout = SLH_ADRS_FULL,
    .msg_family = SLH_MSG_FAMILY_SHAKE,
    .suite = SLH_SUITE_SHAKE,
    .seed = seed,
    .thash = shake_thash,
    .t_begin = shake_t_begin,
    .t_absorb = shake_t_absorb,
    .t_finish = shake_t_finish,
    .prf_begin = shake_prf_begin,
    .prf_next = shake_prf_next,
    .long_sk = true,
};
#else
VARIANT(shake, "shake", 0x1f, 136, 136, SLH_MSG_FAMILY_SHAKE, SLH_ADRS_FULL,
        SLH_SUITE_SHAKE)
#endif
VARIANT(shake128, "shake128", 0x1f, 168, 168, SLH_MSG_FAMILY_SHAKE,
        SLH_ADRS_FULL, SLH_SUITE_SHAKE128)
#if SLH_HAVE_LEANSPHINCS128
VARIANT(keccak, "keccak", 0x01, 136, 136, SLH_MSG_FAMILY_T, SLH_ADRS_FULL,
        SLH_SUITE_KECCAK)
#endif
#if SLH_HAVE_LEANSPHINCS160
// leanSPHINCS-160 (EIP-8141): Keccak-256 over PK.seed || ADRSc || input.
VARIANT(keccak_c, "keccak-c", 0x01, 136, 136, SLH_MSG_FAMILY_T,
        SLH_ADRS_COMPRESSED, SLH_SUITE_KECCAK_C)
#endif

#endif
