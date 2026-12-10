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
#include <rtl/strutils.h>

#include "prodtest_error_codes.h"
#include "rf_test.h"

#ifdef USE_RF_TEST

// Defaults of the optional run parameters
#define DEFAULT_DELAY_MS 3000
#define DEFAULT_GUARD_MS 200

// Parses "<name>=<decimal>" into `value`. Returns false if `arg` is not a
// parameter called `name`; sets `*ok` to false if the value is malformed.
static bool parse_run_param(const char *arg, const char *name, uint32_t *value,
                            bool *ok) {
  size_t name_len = strlen(name);
  if (strncmp(arg, name, name_len) != 0 || arg[name_len] != '=') {
    return false;
  }
  const char *val = arg + name_len + 1;
  *ok = val[0] >= '0' && val[0] <= '9' && strlen(val) <= 9 &&
        cstr_parse_uint32(val, 10, value);
  return true;
}

static bool parse_run_id(const char *arg, uint32_t *run_id) {
  size_t len = strlen(arg);
  if (len == 0 || len > 8) {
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
  static rf_test_plan_t plan;
  memset(&plan, 0, sizeof(plan));
  plan.delay_ms = DEFAULT_DELAY_MS;
  plan.guard_ms = DEFAULT_GUARD_MS;

  size_t argc = cli_arg_count(cli);
  if (argc < 2) {
    cli_error_arg_count(cli);
    return;
  }

  if (!parse_run_id(cli_nth_arg(cli, 0), &plan.run_id)) {
    cli_error_arg(cli, "Run ID must be 1-8 hex digits.");
    return;
  }

  size_t n = 1;
  // Optional run parameters come before the steps
  for (; n < argc; n++) {
    const char *arg = cli_nth_arg(cli, n);
    bool ok = true;
    if (parse_run_param(arg, "delay", &plan.delay_ms, &ok) ||
        parse_run_param(arg, "guard", &plan.guard_ms, &ok)) {
      if (!ok) {
        cli_error_arg(cli, "Invalid value of '%s'.", arg);
        return;
      }
      continue;
    }
    break;
  }

  for (; n < argc; n++) {
    if (plan.step_count >= RF_TEST_MAX_STEPS) {
      cli_error_arg(cli, "Too many steps (max %d).", RF_TEST_MAX_STEPS);
      return;
    }
    const char *error = NULL;
    if (!rf_test_parse_step(cli_nth_arg(cli, n), &plan.steps[plan.step_count],
                            &error)) {
      cli_error_arg(cli, "Step %d '%s': %s.", (int)plan.step_count + 1,
                    cli_nth_arg(cli, n), error);
      return;
    }
    plan.step_count++;
  }

  const char *error = NULL;
  if (!rf_test_plan_check(&plan, &error)) {
    cli_error_arg(cli, "Invalid run: %s.", error);
    return;
  }

  if (!rf_test_start(&plan)) {
    cli_error(cli, PRODTEST_ERR_RF_TEST_BUSY, "A test run is in progress.");
    return;
  }

  rf_test_status_t status;
  rf_test_get_status(&status);
  cli_trace(cli, "Backend: %s", status.backend);
  cli_ok(cli, "%08lX %lu", (unsigned long)plan.run_id,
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

static void print_step_result(cli_t *cli, size_t index,
                              const rf_test_step_t *step,
                              const rf_test_result_t *r) {
  const char *type = rf_test_step_type_name(step->type);
  const char *status = rf_test_step_status_name(r->status);
  unsigned idx = (unsigned)index + 1;

  if (r->status != RF_TEST_STEP_OK) {
    cli_progress(cli, "%u %s %s", idx, type, status);
    return;
  }

  switch (step->type) {
    case RF_TEST_STEP_WAIT:
    case RF_TEST_STEP_CARRIER:
      cli_progress(cli, "%u %s %s", idx, type, status);
      break;
    case RF_TEST_STEP_EMIT:
      cli_progress(cli, "%u %s %s tx=%lu", idx, type, status,
                   (unsigned long)r->tx_frames);
      break;
    case RF_TEST_STEP_RX_PACKETS:
      cli_progress(cli,
                   "%u %s %s good=%lu crc=%lu foreign=%lu dup=%lu first=%lu "
                   "last=%lu rssi_n=%lu rssi_min=%d rssi_avg=%d rssi_max=%d",
                   idx, type, status, (unsigned long)r->rx_good,
                   (unsigned long)r->rx_crc_error, (unsigned long)r->rx_foreign,
                   (unsigned long)r->rx_duplicate, (unsigned long)r->first_seq,
                   (unsigned long)r->last_seq, (unsigned long)r->rssi_count,
                   r->rssi_min, r->rssi_avg, r->rssi_max);
      break;
    case RF_TEST_STEP_RX_ENERGY:
      cli_progress(cli,
                   "%u %s %s rssi_n=%lu rssi_min=%d rssi_avg=%d rssi_max=%d",
                   idx, type, status, (unsigned long)r->rssi_count, r->rssi_min,
                   r->rssi_avg, r->rssi_max);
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
    cli_error_arg(cli, "Run ID must be 1-8 hex digits.");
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

  trace_device_id(cli, &status);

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
  .args = "<run-id> [delay=<ms>] [guard=<ms>] <step>..."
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
