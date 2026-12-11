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

// RF test backend on the nRF radio test mode.
//
// begin() switches the nRF to its radio test mode and stops BLE; the nRF
// driver stays up for the UART only. Each step is one `rft_*` command of the
// nRF test shell, answered by a single line starting with "RFT " (see
// nordic/trezor/trezor-ble/src/test_mode/rf_steps.c). The shell echoes the
// commands and prints prompts; everything except the "RFT " lines is ignored.
// end() resets the nRF, which boots the BLE gateway again, and restarts BLE.

#include <trezor_rtl.h>

#include <io/ble.h>
#include <io/nrf.h>
#include <rtl/printf.h>
#include <rtl/strutils.h>
#include <sys/irq.h>
#include <sys/systick.h>

#include "rf_test.h"

#ifdef USE_BLE_CONSOLE
#include <io/ble_console.h>
#include "prodtest_ble.h"
#endif

#ifdef USE_RF_TEST_NRF

// Version of the nRF step protocol this backend speaks
#define RFT_VERSION 1

// The nRF reboots into the test mode and its image is validated by MCUboot
// first; the debug image needs a few seconds
#define READY_TIMEOUT_MS 8000
#define READY_RETRY_MS 500
// Time to collect late answers to the repeated info requests
#define READY_DRAIN_MS 100
#define SEND_TIMEOUT_MS 100

// Receive buffer, filled from the UART interrupt (power of two)
#define RX_BUF_SIZE 512
#define LINE_SIZE 192

typedef struct {
  uint8_t rx_buf[RX_BUF_SIZE];
  volatile uint32_t rx_head;
  volatile uint32_t rx_tail;
  volatile bool rx_overflow;

  char line[LINE_SIZE];
  size_t line_len;
  bool line_truncated;

  uint32_t run_id;
  bool active;
  bool step_running;
  rf_test_step_type_t step_type;

  bool has_device_id;
  uint64_t device_id;

  // Bytes received while waiting for the test shell
  uint32_t ready_rx_bytes;
  // Info requests sent / accepted by the UART (flow control) while waiting
  uint32_t ready_tx_tries;
  uint32_t ready_tx_ok;
  const char *begin_error;
  char begin_error_buf[48];
} rf_nrf_t;

static rf_nrf_t g_rf_nrf;

// Called from the UART interrupt
static void rx_byte(uint8_t byte) {
  rf_nrf_t *b = &g_rf_nrf;
  uint32_t next = (b->rx_head + 1) & (RX_BUF_SIZE - 1);
  if (next == b->rx_tail) {
    b->rx_overflow = true;
    return;
  }
  b->rx_buf[b->rx_head] = byte;
  b->rx_head = next;
  b->ready_rx_bytes++;
}

static void rx_reset(void) {
  rf_nrf_t *b = &g_rf_nrf;
  irq_key_t key = irq_lock();
  b->rx_tail = b->rx_head;
  b->rx_overflow = false;
  irq_unlock(key);
  b->line_len = 0;
  b->line_truncated = false;
}

// Returns the next "RFT ..." line received from the nRF, or NULL. The
// returned string is valid until the next call.
static const char *read_rft_line(void) {
  rf_nrf_t *b = &g_rf_nrf;

  while (b->rx_tail != b->rx_head) {
    char c = (char)b->rx_buf[b->rx_tail];
    b->rx_tail = (b->rx_tail + 1) & (RX_BUF_SIZE - 1);

    if (c == '\r' || c == '\n') {
      b->line[b->line_len] = '\0';
      bool truncated = b->line_truncated;
      b->line_len = 0;
      b->line_truncated = false;

      // The marker may follow a prompt or terminal control sequences
      const char *rft = strstr(b->line, "RFT ");
      if (rft != NULL && !truncated) {
        return rft;
      }
      continue;
    }

    if (b->line_len < LINE_SIZE - 1) {
      b->line[b->line_len++] = c;
    } else {
      b->line_truncated = true;
    }
  }

  return NULL;
}

static bool send_line(const char *line) {
  return nrf_send_uart_data((const uint8_t *)line, strlen(line),
                            SEND_TIMEOUT_MS);
}

// Parses "<key>=<int>" fields of `line` into `result`. Returns false on an
// unknown key or a malformed value.
static bool parse_fields(const char *line, rf_test_result_t *result) {
  char buf[LINE_SIZE];
  strncpy(buf, line, sizeof(buf) - 1);
  buf[sizeof(buf) - 1] = '\0';

  char *next = buf;
  while (*next != '\0') {
    char *tok = next;
    char *space = strchr(tok, ' ');
    if (space != NULL) {
      *space = '\0';
      next = space + 1;
    } else {
      next = tok + strlen(tok);
    }
    if (*tok == '\0') {
      continue;
    }

    char *eq = strchr(tok, '=');
    if (eq == NULL) {
      return false;
    }
    *eq = '\0';
    const char *key = tok;
    const char *val = eq + 1;

    int32_t num;
    if (!cstr_parse_int32(val, 10, &num)) {
      return false;
    }

    if (strcmp(key, "tx") == 0) {
      result->tx_frames = (uint32_t)num;
    } else if (strcmp(key, "good") == 0) {
      result->rx_good = (uint32_t)num;
    } else if (strcmp(key, "crc") == 0) {
      result->rx_crc_error = (uint32_t)num;
    } else if (strcmp(key, "foreign") == 0) {
      result->rx_foreign = (uint32_t)num;
    } else if (strcmp(key, "dup") == 0) {
      result->rx_duplicate = (uint32_t)num;
    } else if (strcmp(key, "first") == 0) {
      result->first_seq = (uint32_t)num;
    } else if (strcmp(key, "last") == 0) {
      result->last_seq = (uint32_t)num;
    } else if (strcmp(key, "rssi_n") == 0) {
      result->rssi_count = (uint32_t)num;
    } else if (strcmp(key, "rssi_min") == 0) {
      result->rssi_min = (int8_t)num;
    } else if (strcmp(key, "rssi_avg") == 0) {
      result->rssi_avg = (int16_t)num;
    } else if (strcmp(key, "rssi_max") == 0) {
      result->rssi_max = (int8_t)num;
    } else {
      return false;
    }
  }
  return true;
}

// Parses "RFT INFO <version> <16 hex digits>"
static bool parse_info(const char *line, uint64_t *device_id) {
  uint32_t version;
  char id[17] = {0};
  const char *p = line + strlen("RFT INFO ");
  const char *space = strchr(p, ' ');
  if (space == NULL || (size_t)(space - p) > 4) {
    return false;
  }
  char ver[5] = {0};
  memcpy(ver, p, space - p);
  if (!cstr_parse_uint32(ver, 10, &version) || version != RFT_VERSION) {
    return false;
  }
  if (strlen(space + 1) != 16) {
    return false;
  }
  memcpy(id, space + 1, 16);

  uint32_t hi, lo;
  char half[9] = {0};
  memcpy(half, id, 8);
  if (!cstr_parse_uint32(half, 16, &hi) ||
      !cstr_parse_uint32(id + 8, 16, &lo)) {
    return false;
  }
  *device_id = ((uint64_t)hi << 32) | lo;
  return true;
}

// Waits for the test shell and reads the device ID
static bool wait_ready(void) {
  rf_nrf_t *b = &g_rf_nrf;
  uint32_t deadline = ticks_timeout(READY_TIMEOUT_MS);

  while (!ticks_expired(deadline)) {
    // A send that timed out while the nRF was booting (flow control) must
    // not leave the reception stopped
    nrf_test_uart_open(rx_byte);
    // The leading line end discards a partial line received while booting
    b->ready_tx_tries++;
    if (send_line("\rrft_info\r")) {
      b->ready_tx_ok++;
    }

    uint32_t retry = ticks_timeout(READY_RETRY_MS);
    while (!ticks_expired(retry)) {
      const char *line = read_rft_line();
      if (line != NULL && strncmp(line, "RFT INFO ", 9) == 0) {
        b->has_device_id = parse_info(line, &b->device_id);
        if (!b->has_device_id) {
          b->begin_error = "nrf-protocol";
          return false;
        }
        // Discard the answers to the earlier retries
        systick_delay_ms(READY_DRAIN_MS);
        rx_reset();
        return true;
      }
    }
  }

  // Nothing at all from the nRF, or a shell without the rft_* commands (an
  // nRF firmware without the RF test steps). The counters tell a stalled
  // transmission (nRF not receiving, flow control) from a dead reception.
  snprintf_(b->begin_error_buf, sizeof(b->begin_error_buf),
            "%s tx=%lu/%lu rx=%lu",
            b->ready_rx_bytes == 0 ? "nrf-silent" : "nrf-no-answer",
            (unsigned long)b->ready_tx_ok, (unsigned long)b->ready_tx_tries,
            (unsigned long)b->ready_rx_bytes);
  b->begin_error = b->begin_error_buf;
  return false;
}

#ifdef USE_BLE_CONSOLE
// Longer than the console's credit timeout, which ends the wait anyway
#define CONSOLE_DRAIN_TIMEOUT_MS 1500

// The run's acknowledgement is the last packet sent on the BLE console and
// may still be on its way to the host; the nRF credits it back once it has
// left the air interface. Rebooting the nRF before that would lose it.
static void wait_console_drained(void) {
  uint32_t deadline = ticks_timeout(CONSOLE_DRAIN_TIMEOUT_MS);

  while (!ticks_expired(deadline)) {
    ble_state_t state = {0};
    ble_get_state(&state);
    if (!state.connected || ble_console_can_write()) {
      return;
    }
    systick_delay_ms(1);
  }
}
#endif

static void restore_ble(void) {
  rf_nrf_t *b = &g_rf_nrf;

  nrf_test_uart_close();
  // The test mode request is one-shot: a reset boots the gateway again
  nrf_reboot();
  nrf_deinit();
  ble_init();
#ifdef USE_BLE_CONSOLE
  // ble_init() starts from defaults; bring the console back as at boot
  // (static address, pairing mode) so the host can reconnect for the results.
  prodtest_ble_console_start();
#endif

  b->active = false;
  b->step_running = false;
}

static bool nrf_begin(uint32_t run_id) {
  rf_nrf_t *b = &g_rf_nrf;

  memset(b, 0, sizeof(*b));
  b->run_id = run_id;

#ifdef USE_BLE_CONSOLE
  wait_console_drained();
#endif

  // Needs the running gateway (BLE initialized)
  if (!nrf_test_reboot_to_test_mode(NRF_TEST_MODE_RADIO_TEST)) {
    b->begin_error = "nrf-test-mode";
    return false;
  }

  // Stop BLE; keep the nRF driver for its UART only. The nRF is already
  // rebooting into the test mode and does not serve the SPI link.
#ifdef USE_BLE_CONSOLE
  // nrf_init() below clears the nRF driver's listeners; take the console
  // channel down with BLE so restore_ble() registers it again.
  ble_console_deinit();
#endif
  ble_deinit();
  nrf_init();
  nrf_test_uart_open(rx_byte);
  b->active = true;

  if (!wait_ready()) {
    restore_ble();
    return false;
  }
  return true;
}

static bool nrf_step_start(const rf_test_step_t *step) {
  rf_nrf_t *b = &g_rf_nrf;
  char cmd[96];

  switch (step->type) {
    case RF_TEST_STEP_CARRIER:
      snprintf_(cmd, sizeof(cmd), "rft_carrier %u %d %lu\r",
                (unsigned)step->channel, (int)step->power_dbm,
                (unsigned long)step->duration_ms);
      break;
    case RF_TEST_STEP_EMIT:
      snprintf_(cmd, sizeof(cmd), "rft_emit %08lx %08lx %u %d %lu\r",
                (unsigned long)step->block_id, (unsigned long)step->mask,
                (unsigned)step->channel, (int)step->power_dbm,
                (unsigned long)step->duration_ms);
      break;
    case RF_TEST_STEP_RX_PACKETS:
      snprintf_(cmd, sizeof(cmd), "rft_rxp %08lx%08lx %u %lu\r",
                (unsigned long)(step->peer_id >> 32),
                (unsigned long)(step->peer_id & 0xFFFFFFFF),
                (unsigned)step->channel, (unsigned long)step->duration_ms);
      break;
    case RF_TEST_STEP_RX_ENERGY:
      snprintf_(cmd, sizeof(cmd), "rft_rxe %u %lu\r", (unsigned)step->channel,
                (unsigned long)step->duration_ms);
      break;
    case RF_TEST_STEP_WAIT:
    default:
      return false;
  }

  rx_reset();
  if (!send_line(cmd)) {
    return false;
  }
  b->step_type = step->type;
  b->step_running = true;
  return true;
}

static rf_test_poll_t nrf_step_poll(rf_test_result_t *result) {
  rf_nrf_t *b = &g_rf_nrf;

  if (!b->step_running) {
    return RF_TEST_POLL_ERROR;
  }

  if (b->rx_overflow) {
    b->step_running = false;
    return RF_TEST_POLL_ERROR;
  }

  const char *line;
  while ((line = read_rft_line()) != NULL) {
    if (strncmp(line, "RFT ERR", 7) == 0) {
      b->step_running = false;
      return RF_TEST_POLL_ERROR;
    }
    if (strcmp(line, "RFT OK") == 0) {
      b->step_running = false;
      return RF_TEST_POLL_DONE;
    }
    if (strncmp(line, "RFT OK ", 7) == 0) {
      b->step_running = false;
      return parse_fields(line + 7, result) ? RF_TEST_POLL_DONE
                                            : RF_TEST_POLL_ERROR;
    }
    // Other "RFT " lines (late info answers) are ignored
  }

  return RF_TEST_POLL_BUSY;
}

static void nrf_step_cancel(void) {
  // The nRF runs a step to its end; end() resets it
  g_rf_nrf.step_running = false;
}

static void nrf_end(void) {
  if (g_rf_nrf.active) {
    restore_ble();
  }
}

static const char *nrf_begin_error(void) { return g_rf_nrf.begin_error; }

static bool nrf_identify(uint64_t *id) {
  nrf_info_t info = {0};
  if (!nrf_get_info(&info)) {
    return false;
  }
  uint64_t value = 0;
  for (size_t i = 0; i < sizeof(info.device_id); i++) {
    value = (value << 8) | info.device_id[i];
  }
  // All zero: nRF firmware without the device ID in its info response
  if (value == 0) {
    return false;
  }
  *id = value;
  return true;
}

static bool nrf_device_id(uint64_t *id) {
  if (!g_rf_nrf.has_device_id) {
    return false;
  }
  *id = g_rf_nrf.device_id;
  return true;
}

const rf_test_backend_t rf_test_nrf_backend = {
    .name = "nrf",
    .identify = nrf_identify,
    .begin = nrf_begin,
    .step_start = nrf_step_start,
    .step_poll = nrf_step_poll,
    .step_cancel = nrf_step_cancel,
    .end = nrf_end,
    .device_id = nrf_device_id,
    .begin_error = nrf_begin_error,
};

#endif  // USE_RF_TEST_NRF
