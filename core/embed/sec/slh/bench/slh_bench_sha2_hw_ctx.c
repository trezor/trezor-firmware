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

// The HASH backends that resume from a saved context (sha2-hw-ctx,
// sha2-hw-ctx-exact): benchmark code, built from the backend's source apart
// from the framework's part (sha2-hw-seed-replay-236c). The shared static
// helpers compile here too; the ones the context restore does not use are
// dropped.

#pragma GCC diagnostic ignored "-Wunused-function"
#define SLH_HW_CTX_PART 1
#include "../stm32u5/slh_hash_sha2_hw.c"
