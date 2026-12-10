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
#define RF_TEST_MAX_RUN_MS 300000
#define RF_TEST_MAX_DELAY_MS 60000
#define RF_TEST_MAX_GUARD_MS 5000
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
  const rf_test_backend_t *backend;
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
} rf_test_t;

static rf_test_t g_rf_test = {
#ifdef USE_RF_TEST_NRF
    .backend = &rf_test_nrf_backend,
#else
    .backend = &rf_test_stub_backend,
#endif
};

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

// Step parameters, as bits of a key mask
#define KEY_CH (1 << 0)
#define KEY_PWR (1 << 1)
#define KEY_MS (1 << 2)
#define KEY_MASK (1 << 3)
#define KEY_PEER (1 << 4)

typedef struct {
  const char *name;
  rf_test_step_type_t type;
  // Keys that must be present
  uint32_t required;
  // Keys that may be present
  uint32_t optional;
} step_syntax_t;

static const step_syntax_t g_step_syntax[] = {
    {"wait", RF_TEST_STEP_WAIT, KEY_MS, 0},
    {"carrier", RF_TEST_STEP_CARRIER, KEY_CH | KEY_PWR | KEY_MS, 0},
    {"emit", RF_TEST_STEP_EMIT, KEY_CH | KEY_PWR | KEY_MS, KEY_MASK},
    {"rx-packets", RF_TEST_STEP_RX_PACKETS, KEY_CH | KEY_MS | KEY_PEER, 0},
    {"rx-energy", RF_TEST_STEP_RX_ENERGY, KEY_CH | KEY_MS, 0},
};

static bool power_allowed(int64_t power) {
  for (size_t i = 0; i < ARRAY_LENGTH(g_power_levels); i++) {
    if (g_power_levels[i] == power) {
      return true;
    }
  }
  return false;
}

bool rf_test_parse_step(const char *token, rf_test_step_t *step,
                        const char **error) {
  memset(step, 0, sizeof(*step));
  step->mask = UINT32_MAX;

  const char *colon = strchr(token, ':');
  size_t name_len = colon != NULL ? (size_t)(colon - token) : strlen(token);

  const step_syntax_t *syntax = NULL;
  for (size_t i = 0; i < ARRAY_LENGTH(g_step_syntax); i++) {
    if (strlen(g_step_syntax[i].name) == name_len &&
        strncmp(g_step_syntax[i].name, token, name_len) == 0) {
      syntax = &g_step_syntax[i];
      break;
    }
  }
  if (syntax == NULL) {
    *error = "unknown step type";
    return false;
  }
  step->type = syntax->type;

  uint32_t seen = 0;
  const char *p = colon != NULL ? colon + 1 : token + name_len;

  while (colon != NULL && *p != '\0') {
    const char *end = strchr(p, ',');
    size_t len = end != NULL ? (size_t)(end - p) : strlen(p);
    const char *eq = memchr(p, '=', len);
    if (eq == NULL) {
      *error = "expected key=value";
      return false;
    }
    size_t key_len = eq - p;
    const char *val = eq + 1;
    size_t val_len = len - key_len - 1;

    uint32_t key;
    if (key_len == 2 && strncmp(p, "ch", 2) == 0) {
      key = KEY_CH;
    } else if (key_len == 3 && strncmp(p, "pwr", 3) == 0) {
      key = KEY_PWR;
    } else if (key_len == 2 && strncmp(p, "ms", 2) == 0) {
      key = KEY_MS;
    } else if (key_len == 4 && strncmp(p, "mask", 4) == 0) {
      key = KEY_MASK;
    } else if (key_len == 4 && strncmp(p, "peer", 4) == 0) {
      key = KEY_PEER;
    } else {
      *error = "unknown key";
      return false;
    }

    if ((key & (syntax->required | syntax->optional)) == 0) {
      *error = "key not valid for this step type";
      return false;
    }
    if (seen & key) {
      *error = "duplicate key";
      return false;
    }
    seen |= key;

    int64_t num;
    uint64_t hex;
    switch (key) {
      case KEY_CH:
        if (!parse_dec(val, val_len, false, &num) ||
            num > RF_TEST_MAX_CHANNEL) {
          *error = "ch must be 0-80";
          return false;
        }
        step->channel = (uint8_t)num;
        break;
      case KEY_PWR:
        if (!parse_dec(val, val_len, true, &num) || !power_allowed(num)) {
          *error = "pwr must be 4, 0, -4, -8 or -12";
          return false;
        }
        step->power_dbm = (int8_t)num;
        break;
      case KEY_MS:
        if (!parse_dec(val, val_len, false, &num) || num == 0 ||
            num > RF_TEST_MAX_STEP_MS) {
          *error = "ms must be 1-60000";
          return false;
        }
        step->duration_ms = (uint32_t)num;
        break;
      case KEY_MASK:
        if (!parse_hex(val, val_len, &hex) || val_len > 8) {
          *error = "mask must be up to 8 hex digits";
          return false;
        }
        step->mask = (uint32_t)hex;
        break;
      case KEY_PEER:
        if (!parse_hex(val, val_len, &hex) || val_len != 16) {
          *error = "peer must be 16 hex digits";
          return false;
        }
        step->peer_id = hex;
        break;
    }

    p = end != NULL ? end + 1 : val + val_len;
    if (end != NULL && *p == '\0') {
      *error = "trailing comma";
      return false;
    }
  }

  if ((seen & syntax->required) != syntax->required) {
    *error = "missing required key";
    return false;
  }

  return true;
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
    *error = "delay must be 0-60000";
    return false;
  }
  if (plan->guard_ms > RF_TEST_MAX_GUARD_MS) {
    *error = "guard must be 0-5000";
    return false;
  }
  if (rf_test_plan_duration(plan) > RF_TEST_MAX_RUN_MS) {
    *error = "run longer than 300000 ms";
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
    g_rf_test.backend->end();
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

  if (step->type != RF_TEST_STEP_WAIT && !g_rf_test.backend->step_start(step)) {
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
      g_rf_test.backend->step_cancel();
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
      if (!g_rf_test.backend->begin(g_rf_test.plan.run_id)) {
        const char *reason = NULL;
        if (g_rf_test.backend->begin_error != NULL) {
          reason = g_rf_test.backend->begin_error();
        }
        finish(RF_TEST_OUTCOME_FAILED, reason != NULL ? reason : "begin");
        return RF_TEST_NO_DEADLINE;
      }
      g_rf_test.backend_active = true;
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
          g_rf_test.backend->step_poll(&g_rf_test.results[g_rf_test.current]);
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
        g_rf_test.backend->step_cancel();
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

bool rf_test_start(const rf_test_plan_t *plan) {
  if (rf_test_is_active()) {
    return false;
  }

  memcpy(&g_rf_test.plan, plan, sizeof(g_rf_test.plan));
  memset(g_rf_test.results, 0, sizeof(g_rf_test.results));
  g_rf_test.current = 0;
  g_rf_test.outcome = RF_TEST_OUTCOME_NONE;
  g_rf_test.fail_reason = NULL;
  g_rf_test.abort_requested = false;
  g_rf_test.has_run = true;
  g_rf_test.state = RF_STATE_PENDING;
  g_rf_test.deadline = ticks_timeout(RF_TEST_SETTLE_MS);
  show_init();
  return true;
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
  status->backend = g_rf_test.backend->name;
  status->has_device_id = g_rf_test.backend->device_id != NULL &&
                          g_rf_test.backend->device_id(&status->device_id);
}

const rf_test_plan_t *rf_test_last_plan(void) {
  return g_rf_test.has_run ? &g_rf_test.plan : NULL;
}

const rf_test_result_t *rf_test_last_results(void) {
  return g_rf_test.has_run ? g_rf_test.results : NULL;
}

#endif  // USE_RF_TEST
