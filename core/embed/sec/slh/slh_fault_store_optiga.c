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

// SLH_FAULT_STORE on the Optiga: the signer's detections in its monotonic
// counter 0xE123 (the PIN code uses 0xE120..0xE122), so a reset does not
// clear them. Built only with SLH_FAULT_STORE=1 where the signer's world
// drives the Optiga (secmon on T3W1, the kernel on T3B1 and T3T1).
//
// - slh_fault_detected: every detection counted before the refusal returns
//   (slh_steps.c calls it from fault_detected);
// - slh_fault_persisted: slh_sign_begin's lockout reads the counter;
// - storage_wiped_hook: a wipe (or a first boot on erased storage) resets
//   it to 0, threshold SLH_FAULT_LIMIT_PERSISTENT.
//
// Fails closed: an unreadable counter, or a detection the Optiga did not
// count, refuses signing until the next wipe (or reboot, for a failed
// count). The counter's access conditions are not set here: writing
// Optiga metadata can be irreversible; production provisioning sets them,
// as for the PIN counters (change only from the secure world, metadata
// locked).

#include <trezor_rtl.h>

#include <sec/optiga_commands.h>
#include <sec/slh_sign.h>

#define OID_SLH_FAULT_CTR (OPTIGA_OID_COUNTER + 3)

// A detection the Optiga did not count: signing refused until reboot.
static bool g_store_failed;

void slh_fault_detected(uint32_t count) {
  (void)count;
  if (optiga_count_data_object(OID_SLH_FAULT_CTR, 1) != OPTIGA_SUCCESS) {
    g_store_failed = true;
  }
}

uint32_t slh_fault_persisted(void) {
  uint8_t counter[8] = {0};
  size_t size = 0;
  if (g_store_failed ||
      optiga_get_data_object(OID_SLH_FAULT_CTR, false, counter, sizeof(counter),
                             &size) != OPTIGA_SUCCESS ||
      size != sizeof(counter)) {
    return UINT32_MAX;
  }
  // The value, big-endian, then the threshold.
  return (uint32_t)counter[0] << 24 | (uint32_t)counter[1] << 16 |
         (uint32_t)counter[2] << 8 | counter[3];
}

void storage_wiped_hook(void) {
  // A count that cannot be reset stays (fails closed: the lockout reads it).
  (void)optiga_reset_counter(OID_SLH_FAULT_CTR, SLH_FAULT_LIMIT_PERSISTENT);
  g_store_failed = false;
}
