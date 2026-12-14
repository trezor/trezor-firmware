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
#include <sec/slh_profile.h>

#include "memzero.h"

// The profile of slh_sign (slh_profile.h); here because every build that
// signs or builds a WOTS key links this file.
slh_profile slh_prof;
uint64_t (*slh_profile_clock)(void);
uint64_t *slh_prof_leaf, *slh_prof_node, *slh_prof_prf, *slh_prof_chain,
    *slh_prof_t, *slh_prof_f;
uint32_t *slh_prof_nleaf, *slh_prof_nnode;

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

void slh_chain(const slh_hash_ctx *hc, uint8_t *out, const uint8_t *in,
               slh_adrs *adrs, uint32_t start, uint32_t steps) {
  const slh_hash_vt *vt = SLH_VT(hc);
  if (vt->chain != NULL) {
    vt->chain(hc, out, in, adrs, start, steps);
  } else {
    slh_chain_generic(hc, out, in, adrs, start, steps);
  }
}

void slh_wots_leaf(const slh_hash_ctx *hc, uint8_t *out,
                   const slh_wots_params *p, uint32_t layer, uint64_t tree,
                   uint32_t keypair) {
  const slh_hash_vt *vt = SLH_VT(hc);
  if (vt->wots_leaf != NULL) {
    vt->wots_leaf(hc, out, p, layer, tree, keypair);
  } else {
    slh_wots_leaf_generic(hc, out, p, layer, tree, keypair);
  }
}

void slh_wots_leaf_generic(const slh_hash_ctx *hc, uint8_t *out,
                           const slh_wots_params *p, uint32_t layer,
                           uint64_t tree, uint32_t keypair) {
  slh_adrs a;
  slh_adrs_init(&a, SLH_VT(hc)->adrs_layout);
  slh_adrs_set_layer(&a, layer);
  slh_adrs_set_tree(&a, tree);

  slh_adrs pk = a;
  slh_adrs_set_type(&pk, SLH_ADRS_WOTS_PK);
  slh_adrs_set_word(&pk, 1, keypair);
  slh_stream st;
  uint64_t tt = slh_prof_now();
  slh_t_begin(&st, hc, &pk);
  slh_prof_add(slh_prof_t, tt);

  slh_adrs sk = a;
  slh_adrs_set_type(&sk, SLH_ADRS_WOTS_PRF);
  slh_adrs_set_word(&sk, 1, keypair);
  slh_adrs_set_type(&a, SLH_ADRS_WOTS_HASH);
  slh_adrs_set_word(&a, 1, keypair);

  const slh_hash_vt *vt = SLH_VT(hc);
  bool bulk = p->bulk && vt->prf_begin != NULL;
  slh_stream ps;
  if (bulk) {
    uint64_t t0 = slh_prof_now();
    slh_adrs_set_word(&sk, 2, 0);
    vt->prf_begin(&ps, hc, &sk);
    slh_prof_add(slh_prof_prf, t0);
  }

  uint8_t node[SLH_MAX_N];
  for (uint32_t i = 0; i < p->len; i++) {
    uint64_t t0 = slh_prof_now();
    if (bulk) {
      vt->prf_next(&ps, node);
    } else {
      slh_adrs_set_word(&sk, 2, i);
      slh_prf(hc, node, &sk);
    }
    slh_prof_add(slh_prof_prf, t0);
    slh_adrs_set_word(&a, 2, i);
    t0 = slh_prof_now();
    slh_chain(hc, node, node, &a, 0, p->w - 1);
    slh_prof_add(slh_prof_chain, t0);
    t0 = slh_prof_now();
    slh_t_absorb(&st, node, hc->n);
    slh_prof_add(slh_prof_t, t0);
  }
  tt = slh_prof_now();
  slh_t_finish(&st, out);
  slh_prof_add(slh_prof_t, tt);
  memzero(node, sizeof(node));
  if (bulk) memzero(&ps, sizeof(ps));
}
