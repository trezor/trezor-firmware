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

// SLH_FAULT_STORE on the Optiga, optional hardening: the signer's
// detections in its monotonic counter 0xE123 (the PIN code uses
// 0xE120..0xE122), so a reset does not clear them, and a pending marker in
// data object 0xF1E0 (unused by the firmware), so that a signature that
// never ended cannot evade the count. Built only with SLH_FAULT_STORE=1
// where the signer's world drives the Optiga (secmon on T3W1, the kernel on
// T3B1 and T3T1).
//
// - slh_fault_detected: every detection counted before the refusal returns
//   (slh_steps.c calls it from fault_detected);
// - slh_fault_persisted: the lockout reads the counter;
// - slh_fault_store_begin / slh_fault_store_end: around every signature
//   (slh_secure_bench.c); begin writes the marker, confirmed by reading it
//   back, before anything of the signature is computed, end clears it. A
//   marker begin finds set is a signature that never ended (the power cut
//   when the counter's write started, a crash): counted once, then
//   cleared (docs/core/misc/slh-countermeasures/hardening.md, H9). The marker
//   only charges, it never credits: a glitched clear affects the session
//   it ends, never a count already taken;
// - storage_wiped_hook: a wipe (or a first boot on erased storage) resets
//   the counter to 0, threshold SLH_FAULT_LIMIT_PERSISTENT, and clears the
//   marker; retried, and a reset that does not happen refuses signing.
//
// Fails closed: an unreadable counter or marker, or a detection the Optiga
// did not count, refuses signing until the next wipe (or reboot, for a
// failed count). A power cut after a counted detection but before the
// marker is cleared counts it twice (conservative). Cost: about 115 ms a
// signature (the driver's estimates: a read 23 ms, a write 35 ms; begin
// reads, writes and reads back, end writes), two writes of the marker's
// NVM a signature.
//
// Not here: the objects' access conditions. Writing Optiga metadata can be
// irreversible; production provisioning sets them as for the PIN counters
// (change only from the secure world, metadata locked), after review.

#include <string.h>

#include <trezor_rtl.h>

#include <sec/optiga_commands.h>
#include <sec/slh_sign.h>

#define OID_SLH_FAULT_CTR (OPTIGA_OID_COUNTER + 3)
#define OID_SLH_PENDING (OPTIGA_OID_BIG_DATA + 0)

static const uint8_t PENDING_SET[4] = {'S', 'L', 'H', 1};
static const uint8_t PENDING_CLEAR[4] = {'S', 'L', 'H', 0};

// A detection the Optiga did not count, or a store that could not be read
// or written: signing refused until reboot.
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

// The marker as stored: 1 set, 0 clear (or never written), -1 unreadable or
// anything else.
static int pending(void) {
  uint8_t m[8] = {0};
  size_t size = 0;
  if (optiga_get_data_object(OID_SLH_PENDING, false, m, sizeof(m), &size) !=
      OPTIGA_SUCCESS) {
    return -1;
  }
  if (size == 0) return 0;
  if (size != sizeof(PENDING_SET)) return -1;
  if (memcmp(m, PENDING_SET, sizeof(PENDING_SET)) == 0) return 1;
  if (memcmp(m, PENDING_CLEAR, sizeof(PENDING_CLEAR)) == 0) return 0;
  return -1;
}

bool slh_fault_store_begin(void) {
  if (g_store_failed) return false;
  int was = pending();
  // A signature that never ended (or a marker no signer wrote): counted.
  if (was != 0 &&
      optiga_count_data_object(OID_SLH_FAULT_CTR, 1) != OPTIGA_SUCCESS) {
    g_store_failed = true;
    return false;
  }
  if (optiga_set_data_object(OID_SLH_PENDING, false, PENDING_SET,
                             sizeof(PENDING_SET)) != OPTIGA_SUCCESS ||
      pending() != 1) {
    g_store_failed = true;
    return false;
  }
  return true;
}

void slh_fault_store_end(void) {
  // A detection the counter did not take (g_store_failed): the marker
  // stays set, so the next begin after a reboot counts it. Cleared, the
  // reboot that clears g_store_failed erased the detection: a glitch that
  // also upset the counter's write gave an uncounted try per reboot.
  if (g_store_failed) return;
  // Not cleared (a failed write): counted at the next begin, conservative.
  (void)optiga_set_data_object(OID_SLH_PENDING, false, PENDING_CLEAR,
                               sizeof(PENDING_CLEAR));
}

void storage_wiped_hook(void) {
  // A count that cannot be reset stays (fails closed: the lockout reads it),
  // and the session's flag refuses signing until it can.
  bool ok = false;
  for (int i = 0; i < 3 && !ok; i++) {
    ok = optiga_reset_counter(OID_SLH_FAULT_CTR, SLH_FAULT_LIMIT_PERSISTENT) ==
         OPTIGA_SUCCESS;
  }
  ok = ok && optiga_set_data_object(OID_SLH_PENDING, false, PENDING_CLEAR,
                                    sizeof(PENDING_CLEAR)) == OPTIGA_SUCCESS;
  g_store_failed = !ok;
}
