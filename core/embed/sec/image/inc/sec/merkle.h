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

#include <trezor_types.h>

/**
 * Merkle proof node (SHA-256 digest)
 */
typedef struct {
  uint8_t bytes[32];
} merkle_proof_node_t;

/**
 * @brief Merkle LEAF hash H(0x00 || data); counterpart of the 0x01-tagged
 *        internal node.
 *
 * @param data  bytes to commit
 * @param len   length of @p data
 * @param out   [out] the resulting leaf
 */
void merkle_leaf_hash(const uint8_t* data, size_t len,
                      merkle_proof_node_t* out);

/**
 * @brief Combines two nodes into their parent: H(0x01 || min(a,b) || max(a,b)).
 *        The pair is sorted, so a co-path carries no left/right position.
 *        In-place safe (out == a or out == b).
 *
 * @param a    one child
 * @param b    the other child
 * @param out  [out] the parent node
 */
void merkle_node_hash(const merkle_proof_node_t* a,
                      const merkle_proof_node_t* b, merkle_proof_node_t* out);

/**
 * @brief Folds a leaf up through its co-path and compares the result with
 *        `expected_root`. For trees whose leaf is not merkle_leaf_hash() of
 *        one buffer; otherwise use merkle_tree_verify().
 *
 * @param leaf           the leaf node
 * @param proof          co-path from the leaf up to the root
 * @param proof_count    number of co-path nodes
 * @param expected_root  the trusted root
 * @return sectrue iff the fold reaches `expected_root`
 */
secbool merkle_tree_verify_leaf(const merkle_proof_node_t* leaf,
                                const merkle_proof_node_t* proof,
                                size_t proof_count,
                                const merkle_proof_node_t* expected_root);

/**
 * @brief Verifies that `data` is committed in the tree with root
 *        `expected_root`: folds the leaf H(0x00 || data) through `proof`.
 *        Proves commitment only; whatever identifies the leaf's role must be
 *        inside `data`.
 *
 * @param data           the committed bytes
 * @param data_size      length of `data`, nonzero
 * @param proof          co-path from the leaf up to the root
 * @param proof_count    number of co-path nodes
 * @param expected_root  the trusted root
 * @return sectrue iff the fold reaches `expected_root`
 */
secbool merkle_tree_verify(const uint8_t* data, size_t data_size,
                           const merkle_proof_node_t* proof, size_t proof_count,
                           const merkle_proof_node_t* expected_root);
