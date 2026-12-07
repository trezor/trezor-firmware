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

#include <stdint.h>

// Radio test modes the gateway can reboot into. The values are part of the
// management protocol with the STM32 (MGMT_CMD_REBOOT_TO_TEST_MODE payload).
typedef enum {
  TEST_MODE_NONE = 0x00,
  TEST_MODE_RADIO_TEST = 0x01,
  TEST_MODE_DTM = 0x02,
} test_mode_t;

// Store `mode` in a register that survives a soft reset and reboot.
// Does not return, except for an unknown mode, which is ignored.
void test_mode_reboot_into(test_mode_t mode);

// Read and clear the mode requested before the last reset.
// Returns TEST_MODE_NONE on a normal boot. The request is one-shot: the next
// reset (e.g. the STM32 pulsing the nRF reset pin) boots the gateway again.
test_mode_t test_mode_take(void);

// Run the requested test mode. Does not return; the STM32 leaves the test
// mode by resetting the nRF.
void test_mode_run(test_mode_t mode);
