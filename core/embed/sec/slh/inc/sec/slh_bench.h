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

// Fixed-input operations shared by the host test, the prodtest cycle
// benchmark and the benchmark app, so all three measure and check the
// same thing.

#include <sec/slh_hash.h>

typedef enum {
  SLH_OP_F,           // thash over n bytes
  SLH_OP_H,           // thash over 2n bytes
  SLH_OP_PRF,         // thash over SK.seed
  SLH_OP_T35,         // streamed T over 35 nodes in uneven pieces
  SLH_OP_CHAIN,       // 15 chain steps from hash address 3
  SLH_OP_LEAF,        // WOTS leaf
  SLH_OP_TLEN,        // streamed T over the scheme's chain count, node by node
  SLH_OP_CHAIN_FULL,  // w - 1 chain steps from 0, as in key generation
  SLH_OP_COUNT,
} slh_bench_op;

typedef struct {
  const char *name;
  const slh_hash_vt *vt;
  uint8_t n;
  slh_wots_params wots;
} slh_bench_variant;

// SLH-DSA-128s shape (n = 16, w = 16, 35 chains) for SHA-2, SHAKE and
// Keccak; Bonsai's (n = 20, w = 8, 53 chains) for BLAKE2.
extern const slh_bench_variant slh_bench_variants[];
extern const size_t slh_bench_variant_count;

extern const char *const slh_bench_op_names[SLH_OP_COUNT];

// Runs op `calls` times on fixed inputs; out receives the last result.
void slh_bench_run(const slh_bench_variant *v, slh_bench_op op, uint32_t calls,
                   uint8_t out[SLH_MAX_N]);

// Checks ops F .. LEAF against vectors from the hashlib reference. The HW
// backend is checked against the SHA-2 vectors. Returns SLH_OP_COUNT on
// success, else the first op that differs (or SLH_OP_F if no vectors).
slh_bench_op slh_bench_kat(const slh_bench_variant *v);

#if SLH_HASH_SHA2_HW && !defined(SLH_HW_MOCK)
// On-device checks of the HASH context restore (tests/slh_hw_context_probe.c).
// Each fills its record even when a digest mismatches or the engine stalls.
// The first word of work seeds the inputs of the context test (0: the
// fixed default).
bool slh_hw_context_test(uint8_t *work, size_t work_len);
bool slh_hw_liveness_test(uint8_t *work, size_t work_len);
bool slh_hw_start_bench(uint8_t *work, size_t work_len);
#endif

#if defined(SLH_HW_TIM6_PROBE) && SLH_HW_TIM6_PROBE && defined(SECMON) && \
    defined(TREZOR_MODEL_T3W1) && (!defined(SLH_HW_C) || !SLH_HW_C)
bool slh_hw_preemption_test(uint8_t *work, size_t work_len);
#endif
