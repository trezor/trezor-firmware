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

// The STM32U5 HASH engine as sphincsplus_hash.c drives it, for the host
// tests: SHA-256 of 8-bit data, written as little-endian words (the engine
// swaps their bytes), the last word's valid bits in NBLW. It also checks
// the driver's protocol: INIT first, at most 16 words queued before the
// wait for input room, the digest read only after the final calculation.

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "sha2.h"

static uint8_t msg[4096];
static size_t words;
static int started, waited, done;
static uint8_t digest[32];

static void fail(const char *what) {
  printf("engine protocol: %s\n", what);
  exit(1);
}

void hw_init(void) {
  words = 0;
  started = 1;
  waited = 0;
  done = 0;
}

void hw_din(uint32_t w) {
  if (!started) fail("data before INIT");
  if (words >= 17 && !waited) fail("more than 17 words before the wait");
  if (words * 4 + 4 > sizeof(msg)) fail("message too long");
  for (int i = 0; i < 4; i++) msg[words * 4 + i] = (uint8_t)(w >> (8 * i));
  words++;
}

void hw_wait_input(void) {
  if (words != 17) fail("wait for input room not after 17 words");
  waited = 1;
}

void hw_final(uint32_t nblw_bits) {
  if (!started || words == 0) fail("final calculation without data");
  if (nblw_bits % 8 != 0 || nblw_bits >= 32) fail("NBLW");
  size_t len = words * 4 - (nblw_bits ? (32 - nblw_bits) / 8 : 0);
  sha256_Raw(msg, len, digest);
  done = 1;
  started = 0;
}

uint32_t hw_hr(int i) {
  if (!done) fail("digest read before the final calculation");
  return (uint32_t)digest[4 * i] << 24 | (uint32_t)digest[4 * i + 1] << 16 |
         (uint32_t)digest[4 * i + 2] << 8 | digest[4 * i + 3];
}
