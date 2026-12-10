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

// RF test backend that simulates the radio, so that the run flow, the
// display and the host tooling can be developed without the nRF test mode.
// Every step takes its nominal duration and returns made-up but plausible
// results derived from the step parameters.

#include <trezor_rtl.h>

#include <sys/systick.h>

#include "rf_test.h"

#ifdef USE_RF_TEST

// Air time of one test frame plus radio turnaround, in microseconds
#define STUB_FRAME_US 470
// Slot length of the emit on/off mask
#define STUB_SLOT_MS 20

static struct {
  bool active;
  rf_test_step_t step;
  uint32_t end;
} g_stub;

// Made-up device ID of the simulated radio
#define STUB_DEVICE_ID 0x5354554200000001ULL

static bool stub_identify(uint64_t *id) {
  *id = STUB_DEVICE_ID;
  return true;
}

static bool stub_begin(uint32_t run_id) {
  UNUSED(run_id);
  return true;
}

static bool stub_step_start(const rf_test_step_t *step) {
  g_stub.active = true;
  g_stub.step = *step;
  g_stub.end = ticks_timeout(step->duration_ms);
  return true;
}

// Number of 20 ms slots enabled by `mask` during `duration_ms`
static uint32_t enabled_slots(uint32_t mask, uint32_t duration_ms) {
  uint32_t slots = duration_ms / STUB_SLOT_MS;
  uint32_t count = 0;
  for (uint32_t i = 0; i < slots; i++) {
    if (mask & (1UL << (i % 32))) {
      count++;
    }
  }
  return count;
}

static void stub_fill(rf_test_result_t *result) {
  const rf_test_step_t *step = &g_stub.step;
  // Pretend the signal gets weaker towards the top of the band
  int8_t rssi = (int8_t)(-45 - step->channel / 8);

  switch (step->type) {
    case RF_TEST_STEP_EMIT:
      result->tx_frames = enabled_slots(step->mask, step->duration_ms) *
                          (STUB_SLOT_MS * 1000 / STUB_FRAME_US);
      break;

    case RF_TEST_STEP_RX_PACKETS: {
      uint32_t frames = step->duration_ms * 1000 / STUB_FRAME_US;
      result->rx_good = frames - frames / 50;
      result->rx_crc_error = frames / 100;
      result->rx_foreign = 0;
      result->rx_duplicate = 0;
      result->first_seq = 1;
      result->last_seq = frames;
      result->rssi_count = result->rx_good;
      result->rssi_min = rssi - 3;
      result->rssi_max = rssi + 2;
      result->rssi_avg = rssi;
      break;
    }

    case RF_TEST_STEP_RX_ENERGY:
      // One sample per millisecond, background noise
      result->rssi_count = step->duration_ms;
      result->rssi_min = -98;
      result->rssi_max = -86;
      result->rssi_avg = -94;
      break;

    case RF_TEST_STEP_WAIT:
    case RF_TEST_STEP_CARRIER:
      break;
  }
}

static rf_test_poll_t stub_step_poll(rf_test_result_t *result) {
  if (!g_stub.active) {
    return RF_TEST_POLL_ERROR;
  }
  if (!ticks_expired(g_stub.end)) {
    return RF_TEST_POLL_BUSY;
  }
  g_stub.active = false;
  stub_fill(result);
  return RF_TEST_POLL_DONE;
}

static void stub_step_cancel(void) { g_stub.active = false; }

static void stub_end(void) { g_stub.active = false; }

const rf_test_backend_t rf_test_stub_backend = {
    .name = "stub",
    .identify = stub_identify,
    .begin = stub_begin,
    .step_start = stub_step_start,
    .step_poll = stub_step_poll,
    .step_cancel = stub_step_cancel,
    .end = stub_end,
    .device_id = NULL,
    .begin_error = NULL,
};

#endif  // USE_RF_TEST
