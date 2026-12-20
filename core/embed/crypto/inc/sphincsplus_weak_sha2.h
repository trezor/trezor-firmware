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

// Force-included into the vendored sphincsplus sha2.c only: its SHA-256
// functions become weak, so a platform with faster hashing links its own
// (sec/hash_processor/stm32u5/sphincsplus_hash.c, on the HASH peripheral)
// and the linker drops these, the 7 KB unrolled compression among them.
// Without such a platform they are used as they are. Only definitions are
// made weak here: a weak reference to a function nothing defines would
// resolve to address zero.

#pragma weak sha256_inc_init
#pragma weak sha256_inc_blocks
#pragma weak sha256_inc_finalize
#pragma weak sha256
#pragma weak SPX_mgf1_256
#pragma weak SPX_seed_state
