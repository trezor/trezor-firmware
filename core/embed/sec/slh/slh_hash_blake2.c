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

// Bonsai (ZIP 274, zpq-blake2-160): F, H and PRF are unkeyed BLAKE2s-256,
// T is unkeyed BLAKE2b-512, each started from PK.seed padded to one block
// and compressed once with the final flag clear. Outputs are truncated to n.

#include <string.h>

#include <sec/slh_hash.h>

#include "blake2b.h"
#include "blake2s.h"

#if SLH_HASH_BLAKE2

// trezor-crypto buffers a full block until more input arrives, because the
// last block needs the final flag. One byte past the seed block forces the
// seed block through the compression; that byte is then dropped.
static void seed(slh_hash_ctx *hc) {
  uint8_t block[128 + 1] = {0};
  memcpy(block, hc->pk_seed, hc->n);

  blake2s_state s;
  blake2s_Init(&s, BLAKE2S_OUTBYTES);
  blake2s_Update(&s, block, 64 + 1);
  memcpy(hc->pre.blake2.s, s.h, sizeof(s.h));

  blake2b_state b;
  blake2b_Init(&b, BLAKE2B_OUTBYTES);
  blake2b_Update(&b, block, 128 + 1);
  memcpy(hc->pre.blake2.b, b.h, sizeof(b.h));
}

static void thash(const slh_hash_ctx *hc, uint8_t *out, const slh_adrs *adrs,
                  const uint8_t *in, size_t inlen) {
  blake2s_state s;
  blake2s_Init(&s, BLAKE2S_OUTBYTES);
  memcpy(s.h, hc->pre.blake2.s, sizeof(s.h));
  s.t[0] = 64;
  blake2s_Update(&s, adrs->b, adrs->len);
  blake2s_Update(&s, in, inlen);
  uint8_t digest[BLAKE2S_OUTBYTES];
  blake2s_Final(&s, digest, sizeof(digest));
  memcpy(out, digest, hc->n);
}

static void t_begin(slh_stream *st, const slh_hash_ctx *hc,
                    const slh_adrs *adrs) {
  st->hc = hc;
  blake2b_state *b = &st->u.blake2b;
  blake2b_Init(b, BLAKE2B_OUTBYTES);
  memcpy(b->h, hc->pre.blake2.b, sizeof(b->h));
  b->t[0] = 128;
  blake2b_Update(b, adrs->b, adrs->len);
}

static void t_absorb(slh_stream *st, const uint8_t *in, size_t inlen) {
  blake2b_Update(&st->u.blake2b, in, inlen);
}

static void t_finish(slh_stream *st, uint8_t *out) {
  uint8_t digest[BLAKE2B_OUTBYTES];
  // Blocks compressed so far after the seed block, plus the final one.
  slh_prim_calls[1] += (uint32_t)((st->u.blake2b.t[0] - 128) / 128) + 1;
  blake2b_Final(&st->u.blake2b, digest, sizeof(digest));
  memcpy(out, digest, st->hc->n);
}

const slh_hash_vt slh_hash_blake2 = {
    .name = "blake2",
    .adrs_layout = SLH_ADRS_COMPRESSED,
    .seed = seed,
    .thash = thash,
    .t_begin = t_begin,
    .t_absorb = t_absorb,
    .t_finish = t_finish,
    .opt_tree = true,
};

#endif
