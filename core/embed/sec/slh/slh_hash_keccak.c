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

// SHAKE256 (FIPS 205) and Keccak-256 share one in-place sponge with rate
// 136; only the padding byte differs. PK.seed (n bytes) is shorter than the
// rate, so there is no midstate to precompute: F and H are one permutation.

#include <string.h>

#include <sec/slh_hash.h>

#include "sha3.h"

#if SLH_HASH_KECCAK

#define RATE 136

static inline void permute(uint64_t *s);

void slh_keccak_f1600(uint64_t s[25]) { permute(s); }

#if SLH_KECCAK_ETH
// Local benchmarking only (eth/ORIGIN.md): the vendored Keccak-f[1600]
// (Thumb-2 on the device). Its state is bit-interleaved there, so each
// permutation converts the 25 lanes in and out.
#include "eth/eth_names.h"
// After the renames, so its declarations take the eth_ names.
#include "eth/keccak.h"

static inline void permute(uint64_t *s) {
  static bool ready = false;
  if (!ready) {
    keccak_setup();
    ready = true;
  }
  slh_keccak_permutations++;
  uint32_t e[50] = {0};
  keccak_absorb(e, (const uint32_t *)s, 50);
  keccak_permute(e);
  keccak_squeeze((uint32_t *)s, e, 50);
}
#else
static inline void permute(uint64_t *s) {
  slh_keccak_permutations++;
  keccak_f1600(s);
}
#endif

static void sponge_absorb(slh_keccak_state *k, const uint8_t *in,
                          size_t inlen) {
  for (size_t i = 0; i < inlen; i++) {
    k->s[k->pos / 8] ^= (uint64_t)in[i] << (8 * (k->pos % 8));
    if (++k->pos == RATE) {
      permute(k->s);
      k->pos = 0;
    }
  }
}

static void sponge_begin(slh_keccak_state *k, uint8_t pad,
                         const slh_hash_ctx *hc, const slh_adrs *adrs) {
  memset(k->s, 0, sizeof(k->s));
  k->pos = 0;
  k->pad = pad;
  sponge_absorb(k, hc->pk_seed, hc->n);
  sponge_absorb(k, adrs->b, adrs->len);
}

// n <= RATE, so one squeeze block suffices.
static void sponge_finish(slh_keccak_state *k, uint8_t *out, size_t n) {
  k->s[k->pos / 8] ^= (uint64_t)k->pad << (8 * (k->pos % 8));
  k->s[(RATE - 1) / 8] ^= (uint64_t)0x80 << (8 * ((RATE - 1) % 8));
  permute(k->s);
  for (size_t i = 0; i < n; i++) {
    out[i] = (uint8_t)(k->s[i / 8] >> (8 * (i % 8)));
  }
}

static void seed(slh_hash_ctx *hc) { (void)hc; }

// SHAKE256(PK.seed || ADRS || SK.seed), squeezed n bytes at a time.
static void prf_begin(slh_stream *st, const slh_hash_ctx *hc,
                      const slh_adrs *adrs) {
  st->hc = hc;
  slh_keccak_state *k = &st->u.keccak;
  sponge_begin(k, 0x1f, hc, adrs);
  sponge_absorb(k, hc->sk_seed, hc->sk_len);
  k->s[k->pos / 8] ^= (uint64_t)0x1f << (8 * (k->pos % 8));
  k->s[(RATE - 1) / 8] ^= (uint64_t)0x80 << (8 * ((RATE - 1) % 8));
  permute(k->s);
  k->pos = 0;
}

static void prf_next(slh_stream *st, uint8_t *out) {
  slh_keccak_state *k = &st->u.keccak;
  for (size_t i = 0; i < st->hc->n; i++) {
    if (k->pos == RATE) {
      permute(k->s);
      k->pos = 0;
    }
    out[i] = (uint8_t)(k->s[k->pos / 8] >> (8 * (k->pos % 8)));
    k->pos++;
  }
}

#define VARIANT(NAME, PAD, FAMILY)                                   \
  static void NAME##_thash(const slh_hash_ctx *hc, uint8_t *out,     \
                           const slh_adrs *adrs, const uint8_t *in,  \
                           size_t inlen) {                           \
    slh_keccak_state k;                                              \
    sponge_begin(&k, PAD, hc, adrs);                                 \
    sponge_absorb(&k, in, inlen);                                    \
    sponge_finish(&k, out, hc->n);                                   \
  }                                                                  \
  static void NAME##_t_begin(slh_stream *st, const slh_hash_ctx *hc, \
                             const slh_adrs *adrs) {                 \
    st->hc = hc;                                                     \
    sponge_begin(&st->u.keccak, PAD, hc, adrs);                      \
  }                                                                  \
  const slh_hash_vt slh_hash_##NAME = {                              \
      .name = #NAME,                                                 \
      .adrs_layout = SLH_ADRS_FULL,                                  \
      .msg_family = FAMILY,                                          \
      .seed = seed,                                                  \
      .thash = NAME##_thash,                                         \
      .t_begin = NAME##_t_begin,                                     \
      .t_absorb = t_absorb,                                          \
      .t_finish = t_finish,                                          \
      .prf_begin = prf_begin,                                        \
      .prf_next = prf_next,                                          \
      .long_sk = true,                                               \
  };

static void t_absorb(slh_stream *st, const uint8_t *in, size_t inlen) {
  sponge_absorb(&st->u.keccak, in, inlen);
}

static void t_finish(slh_stream *st, uint8_t *out) {
  sponge_finish(&st->u.keccak, out, st->hc->n);
}

VARIANT(shake, 0x1f, SLH_MSG_FAMILY_SHAKE)
VARIANT(keccak, 0x01, SLH_MSG_FAMILY_T)

#endif
