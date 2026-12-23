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

#include <sec/slh_sign.h>

// The benchmark dispatcher's stepped sessions (slh_secure_bench.c): a
// signature or a key generation in progress, one at a time, in the signer's
// world. Here, on its own, for the Rust signer's glue (sec/src/slh_rust.rs,
// through bindgen): where both signers are in an image they share one room
// of the larger's size (SLH_SHARED_SESSIONS), as a kernel that runs the
// signer has no RAM for two.
typedef union {
  slh_sign_session sign;
  slh_keygen_session keygen;
} slh_c_sessions;
