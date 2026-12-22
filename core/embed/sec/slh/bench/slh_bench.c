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

#include <sec/slh_bench.h>

#include "slh_bench_vectors.h"

// The backends the benchmarks run: FIPS 205 SHA-2 in software, fast
// (sha2-opt) or small (sha2-small, SLH_SMALL), SHAKE and BLAKE2 in software,
// and SHA-2 on the STM32U5 HASH peripheral (sha2-hw-reseed). The plain sha2
// backend is the host tests' reference.
const slh_bench_variant slh_bench_variants[] = {
#if SLH_HASH_SHA2 && SLH_HASH_SHA2_OPT
    {"sha2-opt", &slh_hash_sha2_opt, 16, {35, 16, 0, 0, 0}},
#endif
#if SLH_HASH_SHA2 && SLH_HASH_SHA2_SMALL
    {"sha2-small", &slh_hash_sha2_small, 16, {35, 16, 0, 0, 0}},
#endif
#if SLH_HASH_KECCAK
    {"shake", &slh_hash_shake, 16, {35, 16, 0, 0, 0}},
#if SLH_HAVE_LEANSPHINCS128
    {"keccak", &slh_hash_keccak, 16, {35, 16, 0, 0, 0}},
#endif
#if SLH_HAVE_LEANSPHINCS160
    {"keccak-c", &slh_hash_keccak_c, 16, {35, 16, 0, 0, 0}},
#endif
#endif
#if SLH_HASH_BLAKE2
    // Bonsai's shape: n = 20, WOTS w 8 with 53 chains.
    {"blake2", &slh_hash_blake2, 20, {53, 8, 0, 0, 0}},
#endif
#if SLH_HASH_BLAKE2S
    // Starknet L1's BLAKE2s (SLH-BLAKE2s-128s, -128f).
    {"blake2s", &slh_hash_blake2s, 16, {35, 16, 0, 0, 0}},
#endif
#if SLH_HASH_SHA2_HW
    {"sha2-hw-reseed", &slh_hash_sha2_hw_reseed, 16, {35, 16, 0, 0, 0}},
#endif
};

const size_t slh_bench_variant_count =
    sizeof(slh_bench_variants) / sizeof(slh_bench_variants[0]);

const char *const slh_bench_op_names[SLH_OP_COUNT] = {
    "f", "h", "prf", "t35", "chain", "leaf", "tlen", "chain-full",
};

static void fixture(const slh_bench_variant *v, slh_hash_ctx *hc, uint8_t *data,
                    size_t data_len) {
  uint8_t pk[SLH_MAX_N], sk[SLH_MAX_N];
  for (size_t i = 0; i < data_len; i++) data[i] = (uint8_t)(7 * i + 1);
  for (unsigned i = 0; i < v->n; i++) {
    pk[i] = (uint8_t)i;
    sk[i] = (uint8_t)(0x80 + i);
  }
  slh_hash_init(hc, v->vt, v->n, pk, sk);
}

static void adrs_tree_node(const slh_bench_variant *v, slh_adrs *a) {
  slh_adrs_init(a, v->vt->adrs_layout);
  slh_adrs_set_layer(a, 3);
  slh_adrs_set_tree(a, 0x0102030405060708ull);
  slh_adrs_set_type(a, SLH_ADRS_FORS_TREE);
  slh_adrs_set_word(a, 1, 7);
  slh_adrs_set_word(a, 2, 9);
  slh_adrs_set_word(a, 3, 0x1234);
}

static void adrs_chain(const slh_bench_variant *v, slh_adrs *a) {
  slh_adrs_init(a, v->vt->adrs_layout);
  slh_adrs_set_layer(a, 2);
  slh_adrs_set_tree(a, 0x1122334455667788ull);
  slh_adrs_set_type(a, SLH_ADRS_WOTS_HASH);
  slh_adrs_set_word(a, 1, 5);
  slh_adrs_set_word(a, 2, 6);
}

void slh_bench_run(const slh_bench_variant *v, slh_bench_op op, uint32_t calls,
                   uint8_t out[SLH_MAX_N]) {
  static uint8_t data[SLH_MAX_WOTS_LEN * SLH_MAX_N];
  slh_hash_ctx hc;
  fixture(v, &hc, data, sizeof(data));
  slh_adrs a;
  if (op == SLH_OP_CHAIN || op == SLH_OP_CHAIN_FULL) {
    adrs_chain(v, &a);
  } else {
    adrs_tree_node(v, &a);
  }
  static const size_t pieces[] = {1, 5, 17, 64, 3, 128, 63, 0, 200};
  for (uint32_t c = 0; c < calls; c++) {
    switch (op) {
      case SLH_OP_F:
        slh_thash(&hc, out, &a, data, v->n);
        break;
      case SLH_OP_H:
        slh_thash(&hc, out, &a, data, 2 * v->n);
        break;
      case SLH_OP_PRF:
        slh_prf(&hc, out, &a);
        break;
      case SLH_OP_T35: {
        slh_stream st;
        slh_t_begin(&st, &hc, &a);
        size_t done = 0, total = 35u * v->n;
        for (unsigned i = 0; done < total; i = (i + 1) % 9) {
          size_t take = pieces[i] < total - done ? pieces[i] : total - done;
          slh_t_absorb(&st, data + done, take);
          done += take;
        }
        slh_t_finish(&st, out);
        break;
      }
      case SLH_OP_CHAIN:
        slh_chain(&hc, out, data, &a, 3, 15);
        break;
      case SLH_OP_LEAF:
        slh_wots_leaf(&hc, out, &v->wots, 4, 0x0a0b0c0d0eull, 77);
        break;
      case SLH_OP_TLEN: {
        slh_stream st;
        slh_t_begin(&st, &hc, &a);
        for (unsigned i = 0; i < v->wots.len; i++) {
          slh_t_absorb(&st, data + i * v->n, v->n);
        }
        slh_t_finish(&st, out);
        break;
      }
      case SLH_OP_CHAIN_FULL:
        slh_chain(&hc, out, data, &a, 0, v->wots.w - 1);
        break;
      default:
        break;
    }
  }
}

slh_bench_op slh_bench_kat(const slh_bench_variant *v) {
  // Every SHA-2 backend computes SLH-DSA-SHA2, so they share its vectors.
  const char *name = v->name;
  if (strncmp(name, "sha2", 4) == 0) {
    name = "sha2";
  }
  const slh_bench_vector *vec = NULL;
  for (size_t i = 0; i < sizeof(slh_bench_vectors) / sizeof(*slh_bench_vectors);
       i++) {
    if (strcmp(slh_bench_vectors[i].name, name) == 0) {
      vec = &slh_bench_vectors[i];
    }
  }
  if (vec == NULL) {
    return SLH_OP_F;
  }
  for (int op = SLH_OP_F; op <= SLH_OP_LEAF; op++) {
    uint8_t out[SLH_MAX_N];
    slh_bench_run(v, op, 1, out);
    if (memcmp(out, vec->out[op], v->n) != 0) {
      return op;
    }
  }
  return SLH_OP_COUNT;
}
