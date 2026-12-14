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

#pragma once

// Cycle profile of one slh_sign, per part of the tree. Filled only while
// slh_profile_clock is set (prodtest slh-profile); otherwise each hook is
// one test of a null pointer.

#include <stdint.h>

#include <sec/slh_config.h>

// Without SLH_PROFILING the hooks are empty and the struct is one entry.
#if SLH_PROFILING
#define SLH_PROF_LAYERS 7
#define SLH_PROF_TREES 18
#else
#define SLH_PROF_LAYERS 1
#define SLH_PROF_TREES 1
#endif

typedef struct {
  uint64_t total;  // the whole slh_sign
  uint64_t msg;    // PRF_msg, H_msg and any grinding of R
  // FORS (or the one PORS+FP tree), per tree
  uint64_t fts_total;
  uint64_t fts_prf[SLH_PROF_TREES];   // secret leaves (PRF)
  uint64_t fts_f[SLH_PROF_TREES];     // leaf values (F)
  uint64_t fts_node[SLH_PROF_TREES];  // Merkle nodes (H)
  uint64_t fts_tree[SLH_PROF_TREES];  // the whole treehash of the tree
  uint32_t fts_leaves[SLH_PROF_TREES], fts_nodes[SLH_PROF_TREES];
  uint64_t fts_tk;  // T_k over the roots
  // hypertree, per layer (0 = bottom)
  uint64_t ht_total[SLH_PROF_LAYERS];  // WOTS signature + tree
  uint64_t ht_wsign[SLH_PROF_LAYERS];  // WOTS signature of the root below
  uint64_t ht_tree[SLH_PROF_LAYERS];   // the whole treehash of the layer
  uint64_t ht_leaf[SLH_PROF_LAYERS];   // all WOTS key calls
  uint64_t ht_prf[SLH_PROF_LAYERS];    // inside keys: PRF secrets
  uint64_t ht_chain[SLH_PROF_LAYERS];  // inside keys: chains
  uint64_t ht_t[SLH_PROF_LAYERS];      // inside keys: T_len
  uint64_t ht_node[SLH_PROF_LAYERS];   // Merkle nodes (H)
  uint64_t ht_ext[SLH_PROF_LAYERS];    // pruned levels above the kept tree
  uint32_t ht_leaves[SLH_PROF_LAYERS], ht_nodes[SLH_PROF_LAYERS];
} slh_profile;

extern slh_profile slh_prof;
// Cycles, extended past the 32-bit counter by the caller.
extern uint64_t (*slh_profile_clock)(void);

// Where the shared helpers (treehash, the WOTS key, the FORS leaf) add
// their cycles while a part is being profiled; NULL = nowhere.
extern uint64_t *slh_prof_leaf, *slh_prof_node, *slh_prof_prf, *slh_prof_chain,
    *slh_prof_t, *slh_prof_f;
extern uint32_t *slh_prof_nleaf, *slh_prof_nnode;

#if SLH_PROFILING
static inline uint64_t slh_prof_now(void) {
  return slh_profile_clock ? slh_profile_clock() : 0;
}

static inline void slh_prof_add(uint64_t *acc, uint64_t t0) {
  if (slh_profile_clock && acc) *acc += slh_profile_clock() - t0;
}

static inline void slh_prof_count(uint32_t *n) {
  if (slh_profile_clock && n) (*n)++;
}
#else
static inline uint64_t slh_prof_now(void) { return 0; }
static inline void slh_prof_add(uint64_t *acc, uint64_t t0) {
  (void)acc;
  (void)t0;
}
static inline void slh_prof_count(uint32_t *n) { (void)n; }
#endif
