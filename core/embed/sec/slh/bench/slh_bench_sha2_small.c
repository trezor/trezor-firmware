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

// sha2-small (SLH_SMALL): the plain SHA-2 instance on trezor-crypto's
// SHA-256 compression, which the rest of the firmware links anyway.

#include <sec/slh_hash.h>

#if SLH_HASH_SHA2_SMALL
#define SLH_SHA2_VT slh_hash_sha2_small
#define SLH_SHA2_NAME "sha2-small"
#define SLH_SHA2_TC_COMPRESS 1
#include "slh_bench_sha2.c"
#endif
