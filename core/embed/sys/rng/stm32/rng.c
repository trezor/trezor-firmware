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

// Disable stack protection so RNG functions can run before it is initialized.
#pragma GCC optimize("no-stack-protector")

#include <trezor_rtl.h>

#include <sys/rng.h>
#include <sys/rng_use_flags.h>

#include "rand.h"

#ifdef SECURE_MODE

void rng_fill_buffer(void* buffer, size_t buffer_size) {
  uint32_t* dst = (uint32_t*)buffer;
  size_t remaining = buffer_size;

  while (remaining >= sizeof(uint32_t)) {
    ts_t status = rng_get_unchecked(dst++);
    ensure_ok(status, "RNG error");
    remaining -= sizeof(uint32_t);
  }

  if (remaining > 0) {
    uint32_t r;
    ts_t status = rng_get_unchecked(&r);
    ensure_ok(status, "RNG error");
    memcpy(dst, &r, remaining);
  }

  rng_use_flag_set(RNG_TYPE_MCU);
}

#endif  // SECURE_MODE

// Implements random_buffer() function declared in crypto/rand.h
// as a wrapper for rng_fill_buffer().
void random_buffer(uint8_t* buf, size_t len) { rng_fill_buffer(buf, len); }
