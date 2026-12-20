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

#include <string.h>

#include <sec/slh_hash.h>

#include "memzero.h"

#if SLH_GENERIC_WOTS
void slh_chain_generic(const slh_hash_ctx *hc, uint8_t *out, const uint8_t *in,
                       const slh_adrs *adrs, uint32_t start, uint32_t steps) {
  slh_adrs a = *adrs;
  if (out != in) {
    memcpy(out, in, hc->n);
  }
  for (uint32_t i = start; i < start + steps; i++) {
    slh_adrs_set_word(&a, 3, i);
    slh_thash(hc, out, &a, out, hc->n);
  }
}
#endif

void slh_chain(const slh_hash_ctx *hc, uint8_t *out, const uint8_t *in,
               slh_adrs *adrs, uint32_t start, uint32_t steps) {
#if SLH_GENERIC_WOTS
  if (hc->vt->chain == NULL) {
    slh_chain_generic(hc, out, in, adrs, start, steps);
    return;
  }
#endif
  hc->vt->chain(hc, out, in, adrs, start, steps);
}

void slh_wots_leaf(const slh_hash_ctx *hc, uint8_t *out,
                   const slh_wots_params *p, uint32_t layer, uint64_t tree,
                   uint32_t keypair) {
#if SLH_GENERIC_WOTS
  if (hc->vt->wots_leaf == NULL) {
    slh_wots_leaf_generic(hc, out, p, layer, tree, keypair);
    return;
  }
#endif
  hc->vt->wots_leaf(hc, out, p, layer, tree, keypair);
}

#if SLH_GENERIC_WOTS
void slh_wots_leaf_generic(const slh_hash_ctx *hc, uint8_t *out,
                           const slh_wots_params *p, uint32_t layer,
                           uint64_t tree, uint32_t keypair) {
  slh_adrs a;
  slh_adrs_init(&a, hc->vt->adrs_layout);
  slh_adrs_set_layer(&a, layer);
  slh_adrs_set_tree(&a, tree);

  slh_adrs pk = a;
  slh_adrs_set_type(&pk, SLH_ADRS_WOTS_PK);
  slh_adrs_set_word(&pk, 1, keypair);
  slh_stream st;
  slh_t_begin(&st, hc, &pk);

  slh_adrs sk = a;
  slh_adrs_set_type(&sk, SLH_ADRS_WOTS_PRF);
  slh_adrs_set_word(&sk, 1, keypair);
  slh_adrs_set_type(&a, SLH_ADRS_WOTS_HASH);
  slh_adrs_set_word(&a, 1, keypair);

  const slh_hash_vt *vt = hc->vt;
  bool bulk = p->bulk && vt->prf_begin != NULL;
  slh_stream ps;
  if (bulk) {
    slh_adrs_set_word(&sk, 2, 0);
    vt->prf_begin(&ps, hc, &sk);
  }

  // The chain ends in index order, the chains run in p's order. Bulk
  // secrets come from one stream: all drawn first, in order.
  size_t n = hc->n;
  uint8_t tops[SLH_MAX_WOTS_LEN * SLH_MAX_N];
  if (bulk) {
    for (uint32_t i = 0; i < p->len; i++) vt->prf_next(&ps, tops + i * n);
  }
  unsigned i = slh_wots_first(p);
  for (uint32_t c = 0; c < p->len; c++, i = slh_wots_next(p, i)) {
    uint8_t *node = tops + i * n;
    if (!bulk) {
      slh_adrs_set_word(&sk, 2, i);
      slh_prf(hc, node, &sk);
    }
    slh_adrs_set_word(&a, 2, i);
    slh_chain(hc, node, node, &a, 0, p->w - 1);
  }
  slh_t_absorb(&st, tops, p->len * n);
  slh_t_finish(&st, out);
  memzero(tops, sizeof(tops));
  if (bulk) memzero(&ps, sizeof(ps));
}
#endif
