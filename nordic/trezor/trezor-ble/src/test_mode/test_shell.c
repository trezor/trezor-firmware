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

// Shell over the STM32 UART, started only in test mode.
//
// Zephyr's serial shell backend claims its UART at boot, but in normal
// operation the gateway keeps that UART idle and opens it only on request
// from the STM32. This minimal transport over the async UART API lets the
// shell come up only after the test mode has been entered.

#include <string.h>

#include <zephyr/device.h>
#include <zephyr/drivers/uart.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>
#include <zephyr/pm/device.h>
#include <zephyr/shell/shell.h>
#include <zephyr/sys/ring_buffer.h>

#include "test_shell.h"

#define LOG_MODULE_NAME test_shell
LOG_MODULE_REGISTER(LOG_MODULE_NAME);

#define RX_CHUNK_SIZE 32
#define RX_RING_SIZE 256
#define TX_BUF_SIZE 64
// Inactivity timeout after which the UART reports a partially filled chunk.
#define RX_TIMEOUT_US 1000

static const struct device *uart = DEVICE_DT_GET(DT_CHOSEN(trezor_trz_uart));

typedef struct {
  shell_transport_handler_t handler;
  void *context;
  bool blocking_tx;
  atomic_t tx_busy;
  uint8_t rx_chunk[2][RX_CHUNK_SIZE];
  uint8_t rx_next;
  struct ring_buf rx_ring;
  uint8_t rx_ring_buf[RX_RING_SIZE];
  uint8_t tx_buf[TX_BUF_SIZE];
} test_shell_transport_t;

static test_shell_transport_t g_transport;

static void uart_cb(const struct device *dev, struct uart_event *evt,
                    void *user_data) {
  test_shell_transport_t *t = user_data;

  switch (evt->type) {
    case UART_TX_DONE:
    case UART_TX_ABORTED:
      atomic_set(&t->tx_busy, 0);
      t->handler(SHELL_TRANSPORT_EVT_TX_RDY, t->context);
      break;

    case UART_RX_RDY:
      // Bytes that do not fit are dropped; the shell is human-paced.
      ring_buf_put(&t->rx_ring, &evt->data.rx.buf[evt->data.rx.offset],
                   evt->data.rx.len);
      t->handler(SHELL_TRANSPORT_EVT_RX_RDY, t->context);
      break;

    case UART_RX_BUF_REQUEST:
      uart_rx_buf_rsp(dev, t->rx_chunk[t->rx_next], RX_CHUNK_SIZE);
      t->rx_next ^= 1;
      break;

    case UART_RX_DISABLED:
      // Keep receiving, e.g. after a line error.
      t->rx_next = 1;
      uart_rx_enable(dev, t->rx_chunk[0], RX_CHUNK_SIZE, RX_TIMEOUT_US);
      break;

    default:
      break;
  }
}

static int transport_init(const struct shell_transport *transport,
                          const void *config,
                          shell_transport_handler_t evt_handler,
                          void *context) {
  ARG_UNUSED(config);
  test_shell_transport_t *t = transport->ctx;

  t->handler = evt_handler;
  t->context = context;
  atomic_set(&t->tx_busy, 0);
  ring_buf_init(&t->rx_ring, sizeof(t->rx_ring_buf), t->rx_ring_buf);

  pm_device_action_run(uart, PM_DEVICE_ACTION_RESUME);

  if (!device_is_ready(uart)) {
    return -ENODEV;
  }

  // Baud rate and flow control come from the devicetree (1 Mbaud, RTS/CTS),
  // as for the gateway's UART link: runtime UART configuration is disabled.
  int err = uart_callback_set(uart, uart_cb, t);
  if (err) {
    return err;
  }

  t->rx_next = 1;
  return uart_rx_enable(uart, t->rx_chunk[0], RX_CHUNK_SIZE, RX_TIMEOUT_US);
}

static int transport_uninit(const struct shell_transport *transport) {
  ARG_UNUSED(transport);
  return -ENOTSUP;
}

static int transport_enable(const struct shell_transport *transport,
                            bool blocking_tx) {
  test_shell_transport_t *t = transport->ctx;

  t->blocking_tx = blocking_tx;
  return 0;
}

static int transport_write(const struct shell_transport *transport,
                           const void *data, size_t length, size_t *cnt) {
  test_shell_transport_t *t = transport->ctx;

  if (t->blocking_tx) {
    // Panic mode: no interrupts to rely on.
    const uint8_t *bytes = data;
    for (size_t i = 0; i < length; i++) {
      uart_poll_out(uart, bytes[i]);
    }
    *cnt = length;
    return 0;
  }

  if (!atomic_cas(&t->tx_busy, 0, 1)) {
    // The shell waits for SHELL_TRANSPORT_EVT_TX_RDY and retries.
    *cnt = 0;
    return 0;
  }

  size_t len = MIN(length, sizeof(t->tx_buf));
  memcpy(t->tx_buf, data, len);

  int err = uart_tx(uart, t->tx_buf, len, SYS_FOREVER_US);
  if (err) {
    atomic_set(&t->tx_busy, 0);
    *cnt = 0;
    return err;
  }

  *cnt = len;
  return 0;
}

static int transport_read(const struct shell_transport *transport, void *data,
                          size_t length, size_t *cnt) {
  test_shell_transport_t *t = transport->ctx;

  // The ring buffer is filled from the UART interrupt.
  unsigned int key = irq_lock();
  *cnt = ring_buf_get(&t->rx_ring, data, length);
  irq_unlock(key);

  return 0;
}

static const struct shell_transport_api transport_api = {
    .init = transport_init,
    .uninit = transport_uninit,
    .enable = transport_enable,
    .write = transport_write,
    .read = transport_read,
};

static struct shell_transport g_shell_transport = {
    .api = &transport_api,
    .ctx = &g_transport,
};

SHELL_DEFINE(test_shell, "trz:~$ ", &g_shell_transport, 0, 0,
             SHELL_FLAG_OLF_CRLF);

int test_shell_start(void) {
  struct shell_backend_config_flags cfg_flags =
      SHELL_DEFAULT_BACKEND_CONFIG_FLAGS;

  return shell_init(&test_shell, NULL, cfg_flags, false, LOG_LEVEL_NONE);
}
