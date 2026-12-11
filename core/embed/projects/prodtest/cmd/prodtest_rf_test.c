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

#include <trezor_rtl.h>

#include <rtl/cli.h>
#include <rtl/printf.h>
#include <rtl/strutils.h>

#include "prodtest_error_codes.h"
#include "rf_test.h"

#ifdef USE_RF_TEST

// Run IDs are exactly 8 hex digits
static bool parse_run_id(const char *arg, uint32_t *run_id) {
  size_t len = strlen(arg);
  if (len != 8) {
    return false;
  }
  for (size_t i = 0; i < len; i++) {
    char c = arg[i];
    if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') ||
          (c >= 'A' && c <= 'F'))) {
      return false;
    }
  }
  return cstr_parse_uint32(arg, 16, run_id);
}

static void prodtest_rf_test_run(cli_t *cli) {
  if (cli_arg_count(cli) != 2) {
    cli_error_arg_count(cli);
    return;
  }

  uint32_t run_id = 0;
  if (!parse_run_id(cli_arg(cli, "run-id"), &run_id)) {
    cli_error_arg(cli, "Run ID must be 8 hex digits.");
    return;
  }

  static rf_test_plan_t plan;
  rf_test_parse_error_t err;
  if (!rf_test_parse_script(run_id, cli_arg(cli, "script"), &plan, &err)) {
    if (err.item > 0) {
      cli_error_arg(cli, "Item %u '%.*s': %s.", (unsigned)err.item,
                    (int)err.text_len, err.text, err.message);
    } else {
      cli_error_arg(cli, "Invalid script: %s.", err.message);
    }
    return;
  }

  rf_test_start_t start = rf_test_start(&plan);
  switch (start) {
    case RF_TEST_START_OK:
    case RF_TEST_START_REPEATED:
      break;
    case RF_TEST_START_BUSY:
      cli_error(cli, PRODTEST_ERR_RF_TEST_BUSY, "A test run is in progress.");
      return;
    case RF_TEST_START_CONFLICT:
      cli_error(cli, PRODTEST_ERR_RF_TEST_CONFLICT,
                "Run %08lX was submitted with a different script.",
                (unsigned long)run_id);
      return;
    case RF_TEST_START_NO_DEVICE_ID:
      cli_error(cli, PRODTEST_ERR_RF_TEST_NO_DEVICE_ID,
                "Could not read the radio device ID.");
      return;
  }

  rf_test_status_t status;
  rf_test_get_status(&status);
  cli_trace(cli, "Backend: %s", status.backend);
  if (start == RF_TEST_START_REPEATED) {
    // Answered as the original submission; the run is not restarted
    cli_trace(cli, "Repeated: %s %u/%u",
              status.active ? "running" : rf_test_outcome_name(status.outcome),
              (unsigned)status.steps_done, (unsigned)status.step_count);
  }
  // Everything the host needs before the link may go down:
  // <version> <run-id> <uid> <steps> <duration-ms>
  cli_ok(cli, "%d %08lX %08lX%08lX %u %lu", RF_TEST_PROTOCOL_VERSION,
         (unsigned long)run_id, (unsigned long)(status.device_id >> 32),
         (unsigned long)(status.device_id & 0xFFFFFFFF),
         (unsigned)plan.step_count,
         (unsigned long)rf_test_plan_duration(&plan));
}

// Reports the radio's device ID, which receivers of the emitted frames
// filter on
static void trace_device_id(cli_t *cli, const rf_test_status_t *status) {
  if (status->has_device_id) {
    cli_trace(cli, "Device ID: %08lX%08lX",
              (unsigned long)(status->device_id >> 32),
              (unsigned long)(status->device_id & 0xFFFFFFFF));
  }
}

static void prodtest_rf_test_status(cli_t *cli) {
  if (cli_arg_count(cli) > 0) {
    cli_error_arg_count(cli);
    return;
  }

  rf_test_status_t status;
  rf_test_get_status(&status);
  cli_trace(cli, "Backend: %s", status.backend);
  trace_device_id(cli, &status);

  if (!status.has_run) {
    cli_ok(cli, "idle");
    return;
  }

  const char *state =
      status.active ? "running" : rf_test_outcome_name(status.outcome);

  if (status.fail_reason != NULL) {
    cli_ok(cli, "%s %08lX %u/%u %s", state, (unsigned long)status.run_id,
           (unsigned)status.steps_done, (unsigned)status.step_count,
           status.fail_reason);
  } else {
    cli_ok(cli, "%s %08lX %u/%u", state, (unsigned long)status.run_id,
           (unsigned)status.steps_done, (unsigned)status.step_count);
  }
}

// Prints one record: <i> <type> <status> <ch> <pwr> [<values>...], with "-"
// for a channel or power that does not apply to the step
static void print_step_result(cli_t *cli, size_t index,
                              const rf_test_step_t *step,
                              const rf_test_result_t *r) {
  const char *type = rf_test_step_type_name(step->type);
  const char *status = rf_test_step_status_name(r->status);
  unsigned idx = (unsigned)index;

  char ch[4] = "-";
  if (step->type != RF_TEST_STEP_WAIT) {
    snprintf_(ch, sizeof(ch), "%u", (unsigned)step->channel);
  }
  char pwr[5] = "-";
  if (step->type == RF_TEST_STEP_CARRIER || step->type == RF_TEST_STEP_EMIT) {
    snprintf_(pwr, sizeof(pwr), "%d", step->power_dbm);
  }

  if (r->status != RF_TEST_STEP_OK) {
    cli_progress(cli, "%u %s %s %s %s", idx, type, status, ch, pwr);
    return;
  }

  switch (step->type) {
    case RF_TEST_STEP_WAIT:
    case RF_TEST_STEP_CARRIER:
      cli_progress(cli, "%u %s %s %s %s", idx, type, status, ch, pwr);
      break;
    case RF_TEST_STEP_EMIT:
      // <block> <tx>
      cli_progress(cli, "%u %s %s %s %s %08lX %lu", idx, type, status, ch, pwr,
                   (unsigned long)step->block_id, (unsigned long)r->tx_frames);
      break;
    case RF_TEST_STEP_RX_PACKETS:
      // <good> <crc> <foreign> <dup> <first> <last>
      // <rssi_n> <rssi_min> <rssi_avg> <rssi_max>
      cli_progress(cli, "%u %s %s %s %s %lu %lu %lu %lu %lu %lu %lu %d %d %d",
                   idx, type, status, ch, pwr, (unsigned long)r->rx_good,
                   (unsigned long)r->rx_crc_error, (unsigned long)r->rx_foreign,
                   (unsigned long)r->rx_duplicate, (unsigned long)r->first_seq,
                   (unsigned long)r->last_seq, (unsigned long)r->rssi_count,
                   r->rssi_min, r->rssi_avg, r->rssi_max);
      break;
    case RF_TEST_STEP_RX_ENERGY:
      // <rssi_n> <rssi_min> <rssi_avg> <rssi_max>
      cli_progress(cli, "%u %s %s %s %s %lu %d %d %d", idx, type, status, ch,
                   pwr, (unsigned long)r->rssi_count, r->rssi_min, r->rssi_avg,
                   r->rssi_max);
      break;
  }
}

static void prodtest_rf_test_result(cli_t *cli) {
  if (cli_arg_count(cli) != 1) {
    cli_error_arg_count(cli);
    return;
  }

  uint32_t run_id = 0;
  if (!parse_run_id(cli_arg(cli, "run-id"), &run_id)) {
    cli_error_arg(cli, "Run ID must be 8 hex digits.");
    return;
  }

  rf_test_status_t status;
  rf_test_get_status(&status);
  const rf_test_plan_t *plan = rf_test_last_plan();
  const rf_test_result_t *results = rf_test_last_results();

  if (plan == NULL || status.run_id != run_id) {
    cli_error(cli, PRODTEST_ERR_RF_TEST_NO_RUN, "No results for run %08lX.",
              (unsigned long)run_id);
    return;
  }

  if (status.active) {
    cli_error(cli, PRODTEST_ERR_RF_TEST_RUNNING, "Run %08lX is in progress.",
              (unsigned long)run_id);
    return;
  }

  // Opening record with the number of step records that follow
  cli_progress(cli, "run %08lX %08lX%08lX %u", (unsigned long)run_id,
               (unsigned long)(status.device_id >> 32),
               (unsigned long)(status.device_id & 0xFFFFFFFF),
               (unsigned)plan->step_count);

  for (size_t i = 0; i < plan->step_count; i++) {
    print_step_result(cli, i, &plan->steps[i], &results[i]);
  }

  if (status.fail_reason != NULL) {
    cli_ok(cli, "%08lX %s %u/%u %s", (unsigned long)run_id,
           rf_test_outcome_name(status.outcome), (unsigned)status.steps_done,
           (unsigned)status.step_count, status.fail_reason);
  } else {
    cli_ok(cli, "%08lX %s %u/%u", (unsigned long)run_id,
           rf_test_outcome_name(status.outcome), (unsigned)status.steps_done,
           (unsigned)status.step_count);
  }
}

static void prodtest_rf_test_abort(cli_t *cli) {
  if (cli_arg_count(cli) > 0) {
    cli_error_arg_count(cli);
    return;
  }

  if (!rf_test_abort()) {
    cli_error(cli, PRODTEST_ERR_RF_TEST_NOT_RUNNING,
              "No test run in progress.");
    return;
  }

  // Finish the abort now, so that rf-test-status reflects it immediately
  rf_test_poll();
  cli_ok(cli, "");
}

// clang-format off

PRODTEST_CLI_CMD(
  .name = "rf-test-run",
  .func = prodtest_rf_test_run,
  .info = "Start an autonomous RF test run",
  .args = "<run-id> <script>"
);

PRODTEST_CLI_CMD(
  .name = "rf-test-status",
  .func = prodtest_rf_test_status,
  .info = "Show the state of the last RF test run",
  .args = ""
);

PRODTEST_CLI_CMD(
  .name = "rf-test-result",
  .func = prodtest_rf_test_result,
  .info = "Read the results of a finished RF test run",
  .args = "<run-id>"
);

PRODTEST_CLI_CMD(
  .name = "rf-test-abort",
  .func = prodtest_rf_test_abort,
  .info = "Abort the running RF test run",
  .args = ""
);

#endif  // USE_RF_TEST
