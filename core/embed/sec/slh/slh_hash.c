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

#include "slh_hash_internal.h"

uint32_t slh_keccak_permutations;
uint32_t slh_prim_calls[3];

// Field offsets: {layer, tree (last 8 bytes), type, w1}. Fields are
// big-endian; layer and type are one byte in the compressed layout.
#define OFS(a, full, compressed) \
  ((a)->len == SLH_ADRS_FULL ? (full) : (compressed))

void slh_adrs_init(slh_adrs *a, uint8_t layout) {
  memset(a->b, 0, sizeof(a->b));
  a->len = layout;
}

void slh_adrs_set_layer(slh_adrs *a, uint32_t layer) {
  if (a->len == SLH_ADRS_FULL) {
    slh_store32(a->b, layer);
  } else {
    a->b[0] = (uint8_t)layer;
  }
}

void slh_adrs_set_tree(slh_adrs *a, uint64_t tree) {
  uint8_t *p = a->b + OFS(a, 8, 1);
  slh_store32(p, (uint32_t)(tree >> 32));
  slh_store32(p + 4, (uint32_t)tree);
}

void slh_adrs_set_type(slh_adrs *a, uint32_t type) {
  uint8_t *w = a->b + OFS(a, 20, 10);
  if (a->len == SLH_ADRS_FULL) {
    slh_store32(a->b + 16, type);
  } else {
    a->b[9] = (uint8_t)type;
  }
  memset(w, 0, 12);
}

void slh_adrs_set_word(slh_adrs *a, unsigned word, uint32_t value) {
  slh_store32(a->b + OFS(a, 20, 10) + 4 * (word - 1), value);
}

void slh_hash_init(slh_hash_ctx *hc, const slh_hash_vt *vt, uint8_t n,
                   const uint8_t *pk_seed, const uint8_t *sk_seed) {
  memset(hc, 0, sizeof(*hc));
  hc->vt = vt;
  hc->n = n;
  memcpy(hc->pk_seed, pk_seed, n);
  hc->sk_len = n;
  if (sk_seed != NULL) {
    memcpy(hc->sk_seed, sk_seed, n);
  }
  vt->seed(hc);
}

void slh_hash_set_sk(slh_hash_ctx *hc, const uint8_t *sk_seed, uint8_t len) {
  memcpy(hc->sk_seed, sk_seed, len);
  hc->sk_len = len;
}
