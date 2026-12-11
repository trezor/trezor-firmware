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

// Autonomous RF test run.
//
// On a BLE-only device the prodtest console runs over BLE, and the link goes
// down as soon as the nRF leaves the gateway firmware for the radio test. A
// run is therefore submitted as a whole sequence, executed from the prodtest
// main loop without the console, and its results are kept in RAM until the
// host reconnects and asks for them.
//
// The main MCU owns the schedule: it validates the sequence up front, drives
// the display (for camera/OCR synchronization of external test equipment),
// enforces timeouts and always returns the nRF to normal operation at the end.
// The radio work itself is delegated to a backend.

#include <trezor_types.h>

// Available on devices with the nRF, and in the emulator of such models
// (stub backend)
#if defined(USE_BLE) ||          \
    (defined(TREZOR_EMULATOR) && \
     (defined(TREZOR_MODEL_T3W1) || defined(TREZOR_MODEL_T3T2)))
#define USE_RF_TEST
#endif

// Version of the run protocol, confirmed in the rf-test-run response
#define RF_TEST_PROTOCOL_VERSION 1

// Maximum number of steps in one run
#define RF_TEST_MAX_STEPS 128

// Maximum length of a run script
#define RF_TEST_MAX_SCRIPT_LEN 2048

// Returned by rf_test_poll() when no timed action is pending
#define RF_TEST_NO_DEADLINE UINT32_MAX

typedef enum {
  // Radio idle for the given time
  RF_TEST_STEP_WAIT,
  // Unmodulated carrier
  RF_TEST_STEP_CARRIER,
  // Test frames, keyed on and off in 20 ms slots by a 32-bit mask
  RF_TEST_STEP_EMIT,
  // Receive and count test frames of a given transmitter
  RF_TEST_STEP_RX_PACKETS,
  // Sample the channel energy (RSSI)
  RF_TEST_STEP_RX_ENERGY,
} rf_test_step_type_t;

typedef struct {
  rf_test_step_type_t type;
  // Channel 0-80, frequency 2400 + channel MHz
  uint8_t channel;
  // Transmit power in dBm (carrier, emit)
  int8_t power_dbm;
  // Step duration in milliseconds
  uint32_t duration_ms;
  // On/off mask of 20 ms slots, bit 0 first (emit)
  uint32_t mask;
  union {
    // Device ID of the expected transmitter (rx-packets)
    uint64_t peer_id;
    // Block ID carried by the emitted frames (emit): the run ID plus the
    // number of emit steps before this one, modulo 2^32. Set by the parser.
    uint32_t block_id;
  };
} rf_test_step_t;

typedef enum {
  // Step not started (run ended before it)
  RF_TEST_STEP_SKIPPED,
  RF_TEST_STEP_OK,
  // Backend reported an error
  RF_TEST_STEP_ERROR,
  // Backend did not finish in time
  RF_TEST_STEP_TIMEOUT,
  // Run aborted during the step
  RF_TEST_STEP_ABORTED,
} rf_test_step_status_t;

typedef struct {
  rf_test_step_status_t status;
  // Frames sent (emit)
  uint32_t tx_frames;
  // Frame counters (rx-packets)
  uint32_t rx_good;
  uint32_t rx_crc_error;
  uint32_t rx_foreign;
  uint32_t rx_duplicate;
  uint32_t first_seq;
  uint32_t last_seq;
  // RSSI statistics in dBm (rx-packets, rx-energy)
  uint32_t rssi_count;
  int8_t rssi_min;
  int8_t rssi_max;
  int16_t rssi_avg;
} rf_test_result_t;

typedef enum {
  // Step still running
  RF_TEST_POLL_BUSY,
  // Step finished, result filled
  RF_TEST_POLL_DONE,
  // Step failed
  RF_TEST_POLL_ERROR,
} rf_test_poll_t;

typedef struct {
  // Name reported by rf-test-status
  const char *name;
  // Reads the device ID of the radio while it is still in normal operation.
  // Called when a run is submitted, so that the ID can be confirmed before
  // the console (possibly over BLE) goes down.
  bool (*identify)(uint64_t *id);
  // Hands the radio over to the test (BLE stops). Called once per run.
  bool (*begin)(uint32_t run_id);
  // Starts a radio step (never RF_TEST_STEP_WAIT)
  bool (*step_start)(const rf_test_step_t *step);
  // Reports the progress of the started step
  rf_test_poll_t (*step_poll)(rf_test_result_t *result);
  // Stops the started step early
  void (*step_cancel)(void);
  // Returns the radio to normal BLE operation. Called once after begin().
  void (*end)(void);
  // Device ID reported by the radio test mode, checked against the one from
  // identify(). Returns false if not known (yet). May be NULL.
  bool (*device_id)(uint64_t *id);
  // Short reason of the last begin() failure, or NULL
  const char *(*begin_error)(void);
} rf_test_backend_t;

typedef enum {
  RF_TEST_OUTCOME_NONE,
  RF_TEST_OUTCOME_DONE,
  RF_TEST_OUTCOME_ABORTED,
  RF_TEST_OUTCOME_FAILED,
} rf_test_outcome_t;

typedef struct {
  uint32_t run_id;
  // Script the plan was parsed from; identifies the plan of a run
  char script[RF_TEST_MAX_SCRIPT_LEN + 1];
  // Countdown before the first step
  uint32_t delay_ms;
  // Idle gap around every step
  uint32_t guard_ms;
  size_t step_count;
  rf_test_step_t steps[RF_TEST_MAX_STEPS];
} rf_test_plan_t;

typedef struct {
  // Static description of the problem
  const char *message;
  // 1-based index of the offending item, 0 if the script as a whole is wrong
  size_t item;
  // The offending item (not NUL-terminated)
  const char *text;
  size_t text_len;
} rf_test_parse_error_t;

// Parses and validates a run script, a single string without spaces:
//
//   v1;<item>;<item>;...
//
// Items are positional ':'-separated fields: the optional settings
// delay:<ms> and guard:<ms>, and the steps wait:<ms>,
// carrier:<ch>:<pwr>:<ms>, emit:<ch>:<pwr>:<ms>[:<mask>],
// rx-packets:<ch>:<peer>:<ms> and rx-energy:<ch>:<ms>.
bool rf_test_parse_script(uint32_t run_id, const char *script,
                          rf_test_plan_t *plan, rf_test_parse_error_t *err);

// Total duration of a plan in milliseconds (countdown, steps and gaps)
uint32_t rf_test_plan_duration(const rf_test_plan_t *plan);

// Validates the plan limits. On failure returns false and sets `error`.
bool rf_test_plan_check(const rf_test_plan_t *plan, const char **error);

typedef enum {
  // Plan accepted, the run starts from rf_test_poll()
  RF_TEST_START_OK,
  // The same run (ID and plan) was already accepted; nothing changes
  RF_TEST_START_REPEATED,
  // A different run is in progress
  RF_TEST_START_BUSY,
  // The run ID was already used with a different plan
  RF_TEST_START_CONFLICT,
  // The device ID of the radio could not be read
  RF_TEST_START_NO_DEVICE_ID,
} rf_test_start_t;

// Submits a validated plan. A new run is queued and starts from
// rf_test_poll() once the caller's response has been sent. Submitting the
// last run again (same ID and plan) is answered as the original submission
// without running anything, so that a host can safely retry after a lost
// response.
rf_test_start_t rf_test_start(const rf_test_plan_t *plan);

// Requests the running test to stop. Returns false if nothing is running.
bool rf_test_abort(void);

// True from rf_test_start() until the run has finished
bool rf_test_is_active(void);

// Advances the run. Call from the main loop. Returns the number of
// milliseconds until it needs to be called again, or RF_TEST_NO_DEADLINE.
uint32_t rf_test_poll(void);

typedef struct {
  bool has_run;
  bool active;
  rf_test_outcome_t outcome;
  uint32_t run_id;
  // Steps finished so far (including a failed one)
  size_t steps_done;
  size_t step_count;
  // Reason of a failed run, or NULL
  const char *fail_reason;
  const char *backend;
  // Device ID of the radio, read when the run was accepted
  bool has_device_id;
  uint64_t device_id;
} rf_test_status_t;

void rf_test_get_status(rf_test_status_t *status);

// Plan and result of the last run, NULL before the first run
const rf_test_plan_t *rf_test_last_plan(void);
const rf_test_result_t *rf_test_last_results(void);

const char *rf_test_step_type_name(rf_test_step_type_t type);
const char *rf_test_step_status_name(rf_test_step_status_t status);
const char *rf_test_outcome_name(rf_test_outcome_t outcome);

// Backend that simulates the radio (no nRF involved)
extern const rf_test_backend_t rf_test_stub_backend;

// Backend that runs the steps in the radio test mode of the nRF firmware
#if defined(USE_BLE) && defined(USE_SMP) && !defined(TREZOR_EMULATOR)
#define USE_RF_TEST_NRF
extern const rf_test_backend_t rf_test_nrf_backend;
#endif
