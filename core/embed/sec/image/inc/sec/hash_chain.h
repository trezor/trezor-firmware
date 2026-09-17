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

/*
 * Hash chain over chunked data ("smart hashing"), used for a firmware
 * module's code_hash:
 *
 *   seed = H(0x01 || size_le32);  h = seed
 *   for k = n-1 .. 0:  h = H(0x02 || h || chunk_k)   (n = ceil(size / cs))
 *   code_hash = h
 *
 * Folded last -> first, so chunk 0 is outermost and an installer can verify
 * the chunks in order as they arrive. H is the image hash; every digest is
 * IMAGE_HASH_DIGEST_LENGTH bytes. Must match module_code_hash() in
 * python/src/trezorlib/firmware/pq_secure.py byte-for-byte.
 */

/** Chain seed for `size` bytes of data: out = H(0x01 || size_le32). */
void hash_chain_seed(uint32_t size, uint8_t* out);

/** One chain step: out = H(0x02 || h_prev || data). `out` may be `h_prev`. */
void hash_chain_step(const uint8_t* h_prev, const uint8_t* data, size_t len,
                     uint8_t* out);
