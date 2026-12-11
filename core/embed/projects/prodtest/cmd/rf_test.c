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

#include <rtl/printf.h>
#include <rust_ui_prodtest.h>
#include <sys/systick.h>

#include "rf_test.h"

#ifdef USE_RF_TEST

// Highest channel number (2480 MHz)
#define RF_TEST_MAX_CHANNEL 80
// Limits of one step and of a whole run
#define RF_TEST_MAX_STEP_MS 60000
#define RF_TEST_MAX_RUN_MS 7200000
#define RF_TEST_MAX_DELAY_MS 3600000
#define RF_TEST_MAX_GUARD_MS 5000
// Defaults of the optional delay and guard items
#define RF_TEST_DEFAULT_DELAY_MS 3000
#define RF_TEST_DEFAULT_GUARD_MS 200
// Time given to the console to send the response to rf-test-run before the
// radio (and with it a BLE console) goes away
#define RF_TEST_SETTLE_MS 200
// Extra time a backend gets beyond the step duration
#define RF_TEST_STEP_MARGIN_MS 2000
// How often a running radio step is polled
#define RF_TEST_STEP_POLL_MS 10

// Transmit power levels accepted in a plan
static const int8_t g_power_levels[] = {4, 0, -4, -8, -12};

typedef enum {
  RF_STATE_IDLE,
  // Queued, waiting for the response to be sent
  RF_STATE_PENDING,
  // Radio taken, counting down to the first step
  RF_STATE_COUNTDOWN,
  // Idle gap before the next step (or after the last one)
  RF_STATE_GUARD,
  RF_STATE_STEP,
  RF_STATE_FINISHED,
} rf_state_t;

typedef struct {
  rf_state_t state;
  rf_test_outcome_t outcome;
  const char *fail_reason;
  bool has_run;
  bool backend_active;
  volatile bool abort_requested;
  rf_test_plan_t plan;
  rf_test_result_t results[RF_TEST_MAX_STEPS];
  // Index of the current (or next) step
  size_t current;
  // End of the countdown, gap or step
  uint32_t deadline;
  // Hard limit of the current radio step
  uint32_t step_timeout;
  // Last countdown value shown on the display
  uint32_t countdown_shown;
  // Device ID of the radio read when the run was accepted
  uint64_t device_id;
} rf_test_t;

// Zero-initialized, so that the plan and results take no flash
static rf_test_t g_rf_test;

#ifdef USE_RF_TEST_NRF
static const rf_test_backend_t *const g_backend = &rf_test_nrf_backend;
#else
static const rf_test_backend_t *const g_backend = &rf_test_stub_backend;
#endif

// ---------------------------------------------------------------------------
// Names

const char *rf_test_step_type_name(rf_test_step_type_t type) {
  switch (type) {
    case RF_TEST_STEP_WAIT:
      return "wait";
    case RF_TEST_STEP_CARRIER:
      return "carrier";
    case RF_TEST_STEP_EMIT:
      return "emit";
    case RF_TEST_STEP_RX_PACKETS:
      return "rx-packets";
    case RF_TEST_STEP_RX_ENERGY:
      return "rx-energy";
  }
  return "?";
}

const char *rf_test_step_status_name(rf_test_step_status_t status) {
  switch (status) {
    case RF_TEST_STEP_SKIPPED:
      return "skipped";
    case RF_TEST_STEP_OK:
      return "ok";
    case RF_TEST_STEP_ERROR:
      return "error";
    case RF_TEST_STEP_TIMEOUT:
      return "timeout";
    case RF_TEST_STEP_ABORTED:
      return "aborted";
  }
  return "?";
}

const char *rf_test_outcome_name(rf_test_outcome_t outcome) {
  switch (outcome) {
    case RF_TEST_OUTCOME_NONE:
      return "none";
    case RF_TEST_OUTCOME_DONE:
      return "done";
    case RF_TEST_OUTCOME_ABORTED:
      return "aborted";
    case RF_TEST_OUTCOME_FAILED:
      return "failed";
  }
  return "?";
}

// Short step names for the display
static const char *step_display_name(rf_test_step_type_t type) {
  switch (type) {
    case RF_TEST_STEP_WAIT:
      return "WAIT";
    case RF_TEST_STEP_CARRIER:
      return "CW";
    case RF_TEST_STEP_EMIT:
      return "TX";
    case RF_TEST_STEP_RX_PACKETS:
      return "RXP";
    case RF_TEST_STEP_RX_ENERGY:
      return "RXE";
  }
  return "?";
}

// ---------------------------------------------------------------------------
// Parsing

// Parses `len` decimal digits, optionally preceded by '-' if `is_signed`
static bool parse_dec(const char *s, size_t len, bool is_signed,
                      int64_t *value) {
  bool negative = false;
  if (is_signed && len > 0 && s[0] == '-') {
    negative = true;
    s++;
    len--;
  }
  if (len == 0 || len > 9) {
    return false;
  }
  int64_t v = 0;
  for (size_t i = 0; i < len; i++) {
    if (s[i] < '0' || s[i] > '9') {
      return false;
    }
    v = v * 10 + (s[i] - '0');
  }
  *value = negative ? -v : v;
  return true;
}

// Parses 1 to 16 hexadecimal digits without a prefix
static bool parse_hex(const char *s, size_t len, uint64_t *value) {
  if (len == 0 || len > 16) {
    return false;
  }
  uint64_t v = 0;
  for (size_t i = 0; i < len; i++) {
    char c = s[i];
    uint8_t digit;
    if (c >= '0' && c <= '9') {
      digit = c - '0';
    } else if (c >= 'a' && c <= 'f') {
      digit = c - 'a' + 10;
    } else if (c >= 'A' && c <= 'F') {
      digit = c - 'A' + 10;
    } else {
      return false;
    }
    v = (v << 4) | digit;
  }
  *value = v;
  return true;
}

// Step syntax: name and number of fields after it
typedef struct {
  const char *name;
  rf_test_step_type_t type;
  size_t min_fields;
  size_t max_fields;
} step_syntax_t;

static const step_syntax_t g_step_syntax[] = {
    // wait:<ms>
    {"wait", RF_TEST_STEP_WAIT, 1, 1},
    // carrier:<ch>:<pwr>:<ms>
    {"carrier", RF_TEST_STEP_CARRIER, 3, 3},
    // emit:<ch>:<pwr>:<ms>[:<mask>]
    {"emit", RF_TEST_STEP_EMIT, 3, 4},
    // rx-packets:<ch>:<peer>:<ms>
    {"rx-packets", RF_TEST_STEP_RX_PACKETS, 3, 3},
    // rx-energy:<ch>:<ms>
    {"rx-energy", RF_TEST_STEP_RX_ENERGY, 2, 2},
};

static bool power_allowed(int64_t power) {
  for (size_t i = 0; i < ARRAY_LENGTH(g_power_levels); i++) {
    if (g_power_levels[i] == power) {
      return true;
    }
  }
  return false;
}

// Maximum number of ':'-separated fields in one item, including its name
#define MAX_ITEM_FIELDS 6

typedef struct {
  const char *p;
  size_t len;
} field_t;

static bool field_is(const field_t *f, const char *name) {
  return f->len == strlen(name) && strncmp(f->p, name, f->len) == 0;
}

static bool parse_channel(const field_t *f, uint8_t *channel,
                          const char **error) {
  int64_t num;
  if (!parse_dec(f->p, f->len, false, &num) || num > RF_TEST_MAX_CHANNEL) {
    *error = "channel must be 0-80";
    return false;
  }
  *channel = (uint8_t)num;
  return true;
}

static bool parse_power(const field_t *f, int8_t *power, const char **error) {
  int64_t num;
  if (!parse_dec(f->p, f->len, true, &num) || !power_allowed(num)) {
    *error = "power must be 4, 0, -4, -8 or -12";
    return false;
  }
  *power = (int8_t)num;
  return true;
}

static bool parse_ms(const field_t *f, uint32_t max, uint32_t *ms,
                     const char **error, const char *range_error) {
  int64_t num;
  if (!parse_dec(f->p, f->len, false, &num) || num > max) {
    *error = range_error;
    return false;
  }
  *ms = (uint32_t)num;
  return true;
}

// Parses a step item; fields[0] is its name
static bool parse_step(const field_t *fields, size_t count,
                       rf_test_step_t *step, const char **error) {
  const step_syntax_t *syntax = NULL;
  for (size_t i = 0; i < ARRAY_LENGTH(g_step_syntax); i++) {
    if (field_is(&fields[0], g_step_syntax[i].name)) {
      syntax = &g_step_syntax[i];
      break;
    }
  }
  if (syntax == NULL) {
    *error = "unknown item";
    return false;
  }

  size_t n = count - 1;
  if (n < syntax->min_fields || n > syntax->max_fields) {
    *error = "wrong number of fields";
    return false;
  }

  memset(step, 0, sizeof(*step));
  step->type = syntax->type;
  step->mask = UINT32_MAX;

  const field_t *f = &fields[1];
  const field_t *ms = NULL;
  uint64_t hex;

  switch (syntax->type) {
    case RF_TEST_STEP_WAIT:
      ms = &f[0];
      break;
    case RF_TEST_STEP_CARRIER:
    case RF_TEST_STEP_EMIT:
      if (!parse_channel(&f[0], &step->channel, error) ||
          !parse_power(&f[1], &step->power_dbm, error)) {
        return false;
      }
      ms = &f[2];
      if (n == 4) {
        if (f[3].len > 8 || !parse_hex(f[3].p, f[3].len, &hex)) {
          *error = "mask must be 1-8 hex digits";
          return false;
        }
        step->mask = (uint32_t)hex;
      }
      break;
    case RF_TEST_STEP_RX_PACKETS:
      if (!parse_channel(&f[0], &step->channel, error)) {
        return false;
      }
      if (f[1].len != 16 || !parse_hex(f[1].p, f[1].len, &hex)) {
        *error = "peer must be 16 hex digits";
        return false;
      }
      step->peer_id = hex;
      ms = &f[2];
      break;
    case RF_TEST_STEP_RX_ENERGY:
      if (!parse_channel(&f[0], &step->channel, error)) {
        return false;
      }
      ms = &f[1];
      break;
  }

  if (!parse_ms(ms, RF_TEST_MAX_STEP_MS, &step->duration_ms, error,
                "duration must be 1-60000 ms")) {
    return false;
  }
  if (step->duration_ms == 0) {
    *error = "duration must be 1-60000 ms";
    return false;
  }
  return true;
}

bool rf_test_parse_script(uint32_t run_id, const char *script,
                          rf_test_plan_t *plan, rf_test_parse_error_t *err) {
  memset(plan, 0, sizeof(*plan));
  memset(err, 0, sizeof(*err));
  plan->run_id = run_id;
  plan->delay_ms = RF_TEST_DEFAULT_DELAY_MS;
  plan->guard_ms = RF_TEST_DEFAULT_GUARD_MS;

  size_t script_len = strlen(script);
  if (script_len > RF_TEST_MAX_SCRIPT_LEN) {
    err->message = "script too long";
    return false;
  }
  memcpy(plan->script, script, script_len);

  bool seen_delay = false;
  bool seen_guard = false;
  // Emit steps so far: the k-th one transmits the block ID run + k
  uint32_t emits = 0;
  const char *p = script;

  for (size_t item = 1;; item++) {
    const char *end = strchr(p, ';');
    size_t len = end != NULL ? (size_t)(end - p) : strlen(p);
    err->item = item;
    err->text = p;
    err->text_len = len;

    if (len == 0) {
      err->message = "empty item";
      return false;
    }

    // Split into fields
    field_t fields[MAX_ITEM_FIELDS];
    size_t count = 0;
    const char *f = p;
    const char *item_end = p + len;
    while (true) {
      const char *colon = memchr(f, ':', item_end - f);
      const char *f_end = colon != NULL ? colon : item_end;
      if (count == MAX_ITEM_FIELDS) {
        err->message = "too many fields";
        return false;
      }
      if (f_end == f) {
        err->message = "empty field";
        return false;
      }
      fields[count].p = f;
      fields[count].len = f_end - f;
      count++;
      if (colon == NULL) {
        break;
      }
      f = colon + 1;
    }

    if (item == 1) {
      // The version comes first, so that the rest can be read accordingly
      if (count != 1 || fields[0].len < 2 || fields[0].p[0] != 'v') {
        err->message = "script must start with the version (v1)";
        return false;
      }
      int64_t version;
      if (!parse_dec(fields[0].p + 1, fields[0].len - 1, false, &version) ||
          version != RF_TEST_PROTOCOL_VERSION) {
        err->message = "unsupported version";
        return false;
      }
    } else if (field_is(&fields[0], "delay")) {
      if (seen_delay) {
        err->message = "duplicate delay";
        return false;
      }
      seen_delay = true;
      if (count != 2) {
        err->message = "wrong number of fields";
        return false;
      }
      if (!parse_ms(&fields[1], RF_TEST_MAX_DELAY_MS, &plan->delay_ms,
                    &err->message, "delay must be 0-3600000 ms")) {
        return false;
      }
    } else if (field_is(&fields[0], "guard")) {
      if (seen_guard) {
        err->message = "duplicate guard";
        return false;
      }
      seen_guard = true;
      if (count != 2) {
        err->message = "wrong number of fields";
        return false;
      }
      if (!parse_ms(&fields[1], RF_TEST_MAX_GUARD_MS, &plan->guard_ms,
                    &err->message, "guard must be 0-5000 ms")) {
        return false;
      }
    } else {
      if (plan->step_count >= RF_TEST_MAX_STEPS) {
        err->message = "too many steps";
        return false;
      }
      rf_test_step_t *step = &plan->steps[plan->step_count];
      if (!parse_step(fields, count, step, &err->message)) {
        return false;
      }
      if (step->type == RF_TEST_STEP_EMIT) {
        step->block_id = run_id + emits++;
      }
      plan->step_count++;
    }

    if (end == NULL) {
      break;
    }
    p = end + 1;
  }

  // Limits of the whole run
  memset(err, 0, sizeof(*err));
  return rf_test_plan_check(plan, &err->message);
}

uint32_t rf_test_plan_duration(const rf_test_plan_t *plan) {
  // Saturates instead of overflowing; rf_test_plan_check() rejects the result
  uint64_t total = (uint64_t)plan->delay_ms + plan->guard_ms;
  for (size_t i = 0; i < plan->step_count; i++) {
    total += (uint64_t)plan->steps[i].duration_ms + plan->guard_ms;
  }
  return total > UINT32_MAX ? UINT32_MAX : (uint32_t)total;
}

bool rf_test_plan_check(const rf_test_plan_t *plan, const char **error) {
  if (plan->step_count == 0) {
    *error = "no steps";
    return false;
  }
  if (plan->step_count > RF_TEST_MAX_STEPS) {
    *error = "too many steps";
    return false;
  }
  if (plan->delay_ms > RF_TEST_MAX_DELAY_MS) {
    *error = "delay must be 0-3600000";
    return false;
  }
  if (plan->guard_ms > RF_TEST_MAX_GUARD_MS) {
    *error = "guard must be 0-5000";
    return false;
  }
  if (rf_test_plan_duration(plan) > RF_TEST_MAX_RUN_MS) {
    *error = "run longer than 7200000 ms";
    return false;
  }
  return true;
}

// ---------------------------------------------------------------------------
// Display

static void show(const char *text) {
  screen_prodtest_show_text(text, strlen(text));
}

static void show_countdown(uint32_t seconds) {
  char text[64];
  snprintf_(text, sizeof(text), "RF %08lX READY %lu",
            (unsigned long)g_rf_test.plan.run_id, (unsigned long)seconds);
  show(text);
}

// Shown while the backend takes over the radio, which can take several seconds
static void show_init(void) {
  char text[64];
  snprintf_(text, sizeof(text), "RF %08lX INIT",
            (unsigned long)g_rf_test.plan.run_id);
  show(text);
}

// Shows the step `index` (0-based) in the phase `phase`
static void show_step(const char *phase, size_t index) {
  const rf_test_step_t *step = &g_rf_test.plan.steps[index];
  char text[64];
  if (step->type == RF_TEST_STEP_WAIT) {
    snprintf_(text, sizeof(text), "RF %08lX %u/%u %s %s",
              (unsigned long)g_rf_test.plan.run_id, (unsigned)(index + 1),
              (unsigned)g_rf_test.plan.step_count, phase,
              step_display_name(step->type));
  } else {
    snprintf_(text, sizeof(text), "RF %08lX %u/%u %s %s ch%u",
              (unsigned long)g_rf_test.plan.run_id, (unsigned)(index + 1),
              (unsigned)g_rf_test.plan.step_count, phase,
              step_display_name(step->type), (unsigned)step->channel);
  }
  show(text);
}

static void show_last_guard(void) {
  char text[64];
  snprintf_(text, sizeof(text), "RF %08lX %u/%u GUARD",
            (unsigned long)g_rf_test.plan.run_id,
            (unsigned)g_rf_test.plan.step_count,
            (unsigned)g_rf_test.plan.step_count);
  show(text);
}

static void show_finished(void) {
  char text[64];
  const char *outcome = "DONE";
  if (g_rf_test.outcome == RF_TEST_OUTCOME_ABORTED) {
    outcome = "ABORT";
  } else if (g_rf_test.outcome == RF_TEST_OUTCOME_FAILED) {
    outcome = "FAIL";
  }
  snprintf_(text, sizeof(text), "RF %08lX %s %u/%u",
            (unsigned long)g_rf_test.plan.run_id, outcome,
            (unsigned)g_rf_test.current, (unsigned)g_rf_test.plan.step_count);
  show(text);
}

// ---------------------------------------------------------------------------
// Run state machine

static uint32_t remaining_ms(uint32_t deadline) {
  int32_t diff = (int32_t)(deadline - systick_ms());
  return diff > 0 ? (uint32_t)diff : 0;
}

static void finish(rf_test_outcome_t outcome, const char *reason) {
  if (g_rf_test.backend_active) {
    g_backend->end();
    g_rf_test.backend_active = false;
  }
  g_rf_test.outcome = outcome;
  g_rf_test.fail_reason = reason;
  g_rf_test.state = RF_STATE_FINISHED;
  show_finished();
}

static void enter_guard(void) {
  g_rf_test.state = RF_STATE_GUARD;
  g_rf_test.deadline = ticks_timeout(g_rf_test.plan.guard_ms);
  if (g_rf_test.current < g_rf_test.plan.step_count) {
    // Radio idle before the step shown
    show_step("GUARD", g_rf_test.current);
  } else {
    // Radio idle after the last step
    show_last_guard();
  }
}

static void start_step(void) {
  const rf_test_step_t *step = &g_rf_test.plan.steps[g_rf_test.current];

  // Update the display before the radio starts, so that nothing is drawn
  // during the measurement itself
  show_step("RUN", g_rf_test.current);

  g_rf_test.state = RF_STATE_STEP;
  g_rf_test.deadline = ticks_timeout(step->duration_ms);
  g_rf_test.step_timeout =
      ticks_timeout(step->duration_ms + RF_TEST_STEP_MARGIN_MS);

  if (step->type != RF_TEST_STEP_WAIT && !g_backend->step_start(step)) {
    g_rf_test.results[g_rf_test.current].status = RF_TEST_STEP_ERROR;
    g_rf_test.current++;
    finish(RF_TEST_OUTCOME_FAILED, "step-start");
  }
}

static void complete_step(void) {
  g_rf_test.results[g_rf_test.current].status = RF_TEST_STEP_OK;
  g_rf_test.current++;
  enter_guard();
}

static void handle_abort(void) {
  if (g_rf_test.state == RF_STATE_STEP) {
    const rf_test_step_t *step = &g_rf_test.plan.steps[g_rf_test.current];
    if (step->type != RF_TEST_STEP_WAIT) {
      g_backend->step_cancel();
    }
    g_rf_test.results[g_rf_test.current].status = RF_TEST_STEP_ABORTED;
    g_rf_test.current++;
  }
  finish(RF_TEST_OUTCOME_ABORTED, NULL);
}

uint32_t rf_test_poll(void) {
  if (g_rf_test.abort_requested) {
    g_rf_test.abort_requested = false;
    if (rf_test_is_active()) {
      handle_abort();
    }
  }

  switch (g_rf_test.state) {
    case RF_STATE_IDLE:
    case RF_STATE_FINISHED:
      return RF_TEST_NO_DEADLINE;

    case RF_STATE_PENDING:
      if (!ticks_expired(g_rf_test.deadline)) {
        return remaining_ms(g_rf_test.deadline);
      }
      if (!g_backend->begin(g_rf_test.plan.run_id)) {
        const char *reason = NULL;
        if (g_backend->begin_error != NULL) {
          reason = g_backend->begin_error();
        }
        finish(RF_TEST_OUTCOME_FAILED, reason != NULL ? reason : "begin");
        return RF_TEST_NO_DEADLINE;
      }
      g_rf_test.backend_active = true;
      if (g_backend->device_id != NULL) {
        // The test mode must run on the radio confirmed to the host
        uint64_t id = 0;
        if (!g_backend->device_id(&id) || id != g_rf_test.device_id) {
          finish(RF_TEST_OUTCOME_FAILED, "nrf-id");
          return RF_TEST_NO_DEADLINE;
        }
      }
      g_rf_test.state = RF_STATE_COUNTDOWN;
      g_rf_test.deadline = ticks_timeout(g_rf_test.plan.delay_ms);
      g_rf_test.countdown_shown = UINT32_MAX;
      return 0;

    case RF_STATE_COUNTDOWN: {
      uint32_t left = remaining_ms(g_rf_test.deadline);
      if (left == 0) {
        enter_guard();
        return 0;
      }
      // Whole seconds left, rounded up
      uint32_t seconds = (left + 999) / 1000;
      if (seconds != g_rf_test.countdown_shown) {
        g_rf_test.countdown_shown = seconds;
        show_countdown(seconds);
      }
      // Wake up at the next change of the shown value
      uint32_t next = left - (seconds - 1) * 1000;
      return next;
    }

    case RF_STATE_GUARD:
      if (!ticks_expired(g_rf_test.deadline)) {
        return remaining_ms(g_rf_test.deadline);
      }
      if (g_rf_test.current >= g_rf_test.plan.step_count) {
        finish(RF_TEST_OUTCOME_DONE, NULL);
        return RF_TEST_NO_DEADLINE;
      }
      start_step();
      return 0;

    case RF_STATE_STEP: {
      const rf_test_step_t *step = &g_rf_test.plan.steps[g_rf_test.current];
      if (step->type == RF_TEST_STEP_WAIT) {
        if (ticks_expired(g_rf_test.deadline)) {
          complete_step();
          return 0;
        }
        return remaining_ms(g_rf_test.deadline);
      }
      rf_test_poll_t poll =
          g_backend->step_poll(&g_rf_test.results[g_rf_test.current]);
      if (poll == RF_TEST_POLL_DONE) {
        complete_step();
        return 0;
      }
      if (poll == RF_TEST_POLL_ERROR) {
        g_rf_test.results[g_rf_test.current].status = RF_TEST_STEP_ERROR;
        g_rf_test.current++;
        finish(RF_TEST_OUTCOME_FAILED, "step-error");
        return RF_TEST_NO_DEADLINE;
      }
      if (ticks_expired(g_rf_test.step_timeout)) {
        g_backend->step_cancel();
        g_rf_test.results[g_rf_test.current].status = RF_TEST_STEP_TIMEOUT;
        g_rf_test.current++;
        finish(RF_TEST_OUTCOME_FAILED, "step-timeout");
        return RF_TEST_NO_DEADLINE;
      }
      return RF_TEST_STEP_POLL_MS;
    }
  }

  return RF_TEST_NO_DEADLINE;
}

rf_test_start_t rf_test_start(const rf_test_plan_t *plan) {
  if (g_rf_test.has_run && plan->run_id == g_rf_test.plan.run_id) {
    // The same run is the same script, byte for byte
    if (strcmp(plan->script, g_rf_test.plan.script) == 0) {
      return RF_TEST_START_REPEATED;
    }
    return RF_TEST_START_CONFLICT;
  }

  if (rf_test_is_active()) {
    return RF_TEST_START_BUSY;
  }

  uint64_t device_id = 0;
  if (!g_backend->identify(&device_id)) {
    return RF_TEST_START_NO_DEVICE_ID;
  }

  memcpy(&g_rf_test.plan, plan, sizeof(g_rf_test.plan));
  g_rf_test.device_id = device_id;
  memset(g_rf_test.results, 0, sizeof(g_rf_test.results));
  g_rf_test.current = 0;
  g_rf_test.outcome = RF_TEST_OUTCOME_NONE;
  g_rf_test.fail_reason = NULL;
  g_rf_test.abort_requested = false;
  g_rf_test.has_run = true;
  g_rf_test.state = RF_STATE_PENDING;
  g_rf_test.deadline = ticks_timeout(RF_TEST_SETTLE_MS);
  show_init();
  return RF_TEST_START_OK;
}

bool rf_test_abort(void) {
  if (!rf_test_is_active()) {
    return false;
  }
  g_rf_test.abort_requested = true;
  return true;
}

bool rf_test_is_active(void) {
  return g_rf_test.state != RF_STATE_IDLE &&
         g_rf_test.state != RF_STATE_FINISHED;
}

void rf_test_get_status(rf_test_status_t *status) {
  memset(status, 0, sizeof(*status));
  status->has_run = g_rf_test.has_run;
  status->active = rf_test_is_active();
  status->outcome = g_rf_test.outcome;
  status->run_id = g_rf_test.plan.run_id;
  status->steps_done = g_rf_test.current;
  status->step_count = g_rf_test.plan.step_count;
  status->fail_reason = g_rf_test.fail_reason;
  status->backend = g_backend->name;
  status->has_device_id = g_rf_test.has_run;
  status->device_id = g_rf_test.device_id;
}

const rf_test_plan_t *rf_test_last_plan(void) {
  return g_rf_test.has_run ? &g_rf_test.plan : NULL;
}

const rf_test_result_t *rf_test_last_results(void) {
  return g_rf_test.has_run ? g_rf_test.results : NULL;
}

#endif  // USE_RF_TEST
