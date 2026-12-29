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

// Host test of the persistent fault store (slh_fault_store_optiga.c,
// SLH_FAULT_STORE; docs/core/misc/slh-countermeasures/hardening.md, H9) against
// a model of the Optiga's counter and data object: a signature that ends
// leaves nothing; one that never ends (a power cut) is counted at the next
// begin; a detection counts; an unreadable or failed store refuses; a wipe
// resets, retried.

#include <stdio.h>
#include <string.h>

#include <sec/optiga_commands.h>
#include <sec/slh_sign.h>

// The model: counter 0xE123 (value, threshold) and data object 0xF1E0.
static uint32_t g_ctr, g_limit;
static uint8_t g_obj[16];
static size_t g_obj_len;
// Failures: the next n counts, writes, resets fail; reads of the object.
static int g_fail_count, g_fail_write, g_fail_reset, g_fail_read;

optiga_result optiga_get_data_object(uint16_t oid, bool get_metadata,
                                     uint8_t *data, size_t max_data_size,
                                     size_t *data_size) {
  if (get_metadata) return OPTIGA_ERR;
  if (oid == OPTIGA_OID_COUNTER + 3) {
    if (max_data_size < 8) return OPTIGA_ERR;
    for (int i = 0; i < 4; i++) data[i] = (uint8_t)(g_ctr >> (24 - 8 * i));
    for (int i = 0; i < 4; i++)
      data[4 + i] = (uint8_t)(g_limit >> (24 - 8 * i));
    *data_size = 8;
    return OPTIGA_SUCCESS;
  }
  if (oid == OPTIGA_OID_BIG_DATA) {
    if (g_fail_read > 0) {
      g_fail_read--;
      return OPTIGA_ERR;
    }
    if (max_data_size < g_obj_len) return OPTIGA_ERR;
    memcpy(data, g_obj, g_obj_len);
    *data_size = g_obj_len;
    return OPTIGA_SUCCESS;
  }
  return OPTIGA_ERR;
}

optiga_result optiga_set_data_object(uint16_t oid, bool set_metadata,
                                     const uint8_t *data, size_t data_size) {
  if (set_metadata || oid != OPTIGA_OID_BIG_DATA || data_size > sizeof(g_obj)) {
    return OPTIGA_ERR;
  }
  if (g_fail_write > 0) {
    g_fail_write--;
    return OPTIGA_ERR;
  }
  memcpy(g_obj, data, data_size);
  g_obj_len = data_size;
  return OPTIGA_SUCCESS;
}

optiga_result optiga_count_data_object(uint16_t oid, uint8_t count) {
  if (oid != OPTIGA_OID_COUNTER + 3) return OPTIGA_ERR;
  if (g_fail_count > 0) {
    g_fail_count--;
    return OPTIGA_ERR;
  }
  if (g_ctr + count > g_limit) return OPTIGA_ERR;  // the threshold holds
  g_ctr += count;
  return OPTIGA_SUCCESS;
}

optiga_result optiga_reset_counter(uint16_t oid, uint32_t limit) {
  if (oid != OPTIGA_OID_COUNTER + 3) return OPTIGA_ERR;
  if (g_fail_reset > 0) {
    g_fail_reset--;
    return OPTIGA_ERR;
  }
  g_ctr = 0;
  g_limit = limit;
  return OPTIGA_SUCCESS;
}

void storage_wiped_hook(void);

static int failed;
static void check(const char *what, bool ok) {
  printf("%-56s %s\n", what, ok ? "ok" : "FAIL");
  failed += !ok;
}

int main(void) {
  // A fresh device: the object never written, the counter reset by a wipe.
  g_limit = 0xFFFFFFFFu;
  storage_wiped_hook();
  check("wipe: counter 0, threshold the limit",
        g_ctr == 0 && g_limit == SLH_FAULT_LIMIT_PERSISTENT &&
            slh_fault_persisted() == 0);
  // A signature that ends: nothing counted, the marker clear.
  bool b = slh_fault_store_begin();
  bool set = g_obj_len == 4 && g_obj[3] == 1;
  slh_fault_store_end();
  check("a signature that ends: marker set, then clear, uncounted",
        b && set && g_obj[3] == 0 && slh_fault_persisted() == 0);
  // One that never ends (a power cut): counted at the next begin, once.
  b = slh_fault_store_begin();
  bool b2 = slh_fault_store_begin();  // the next boot's first signature
  slh_fault_store_end();
  bool b3 = slh_fault_store_begin();
  slh_fault_store_end();
  check("a signature that never ends: counted at the next begin",
        b && b2 && b3 && slh_fault_persisted() == 1);
  // A detection counts.
  slh_fault_detected(2);
  check("a detection: counted", slh_fault_persisted() == 2);
  // A marker no signer wrote (garbage): counted.
  memcpy(g_obj, "XYZ\x07", 4);
  b = slh_fault_store_begin();
  slh_fault_store_end();
  check("a marker no signer wrote: counted", b && slh_fault_persisted() == 3);
  // The marker's write fails: refused, and refused after (until reboot).
  g_fail_write = 1;
  b = slh_fault_store_begin();
  b2 = slh_fault_store_begin();
  check("the marker not written: refused, and after",
        !b && !b2 && slh_fault_persisted() == UINT32_MAX);
  // A wipe after resets fail twice: retried, signing again.
  g_fail_reset = 2;
  storage_wiped_hook();
  b = slh_fault_store_begin();
  slh_fault_store_end();
  check("a wipe whose reset fails twice: retried, signs",
        b && slh_fault_persisted() == 0);
  // Three failures: refused until a wipe that works.
  g_fail_reset = 3;
  g_ctr = 5;
  storage_wiped_hook();
  b = slh_fault_store_begin();
  check("a wipe whose reset fails thrice: refused", !b && g_ctr == 5);
  storage_wiped_hook();
  // A count that fails (the stale marker's): refused.
  b = slh_fault_store_begin();  // left set: a power cut
  g_fail_count = 1;
  b2 = slh_fault_store_begin();
  check("a stale marker whose count fails: refused", b && !b2);
  storage_wiped_hook();
  // An unreadable marker: refused.
  g_fail_read = 2;
  b = slh_fault_store_begin();
  check("an unreadable marker: refused", !b);
  storage_wiped_hook();
  // A detection the counter did not take, then the signature ends: the
  // marker stays set, so the next boot's first begin counts it (cleared, the
  // reboot that ends the refusal would have erased the detection).
  b = slh_fault_store_begin();
  g_fail_count = 1;
  slh_fault_detected(1);
  uint32_t ctr = g_ctr;
  slh_fault_store_end();
  check("a detection the counter missed: the marker kept",
        b && g_obj_len == 4 && g_obj[3] == 1 && g_ctr == ctr);
  storage_wiped_hook();
  printf("%s\n", failed ? "FAILED" : "all ok");
  return failed != 0;
}
