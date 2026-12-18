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

#ifdef KERNEL_MODE

#include <trezor_bsp.h>
#include <trezor_rtl.h>

#include <io/ble_chan.h>
#include <io/ble_console.h>
#include <io/nrf.h>

#include "../ble_poll.h"

typedef struct {
  ble_chan_t chan;
} ble_console_driver_t;

static ble_console_driver_t g_ble_console = {0};

// Interrupt context: inter-MCU frame on NRF_SERVICE_CONSOLE
static void ble_console_rx(const uint8_t *data, uint32_t len) {
  ble_chan_rx(&g_ble_console.chan, data, len);
}

bool ble_console_init(void) {
  ble_console_driver_t *drv = &g_ble_console;

  if (drv->chan.initialized) {
    return true;
  }

  // The nRF exposes the console service because this build sets the console
  // flag in the advertising-on command (see ble.c); nothing to request here.
  if (!ble_chan_init(&drv->chan, NRF_SERVICE_CONSOLE, ble_console_rx)) {
    return false;
  }

  if (!ble_console_poll_init()) {
    ble_chan_deinit(&drv->chan);
    return false;
  }

  return true;
}

void ble_console_deinit(void) {
  ble_console_driver_t *drv = &g_ble_console;

  if (!drv->chan.initialized) {
    return;
  }

  ble_console_poll_deinit();
  ble_chan_deinit(&drv->chan);
}

void ble_console_set_intr(uint8_t byte, ble_console_intr_cb_t callback) {
  ble_chan_set_intr(&g_ble_console.chan, byte, callback);
}

bool ble_console_can_read(void) {
  return ble_chan_can_read(&g_ble_console.chan);
}

uint32_t ble_console_read(uint8_t *data, uint16_t max_len) {
  return ble_chan_read(&g_ble_console.chan, data, max_len);
}

bool ble_console_can_write(void) {
  return ble_chan_can_write(&g_ble_console.chan);
}

bool ble_console_write(const uint8_t *data, uint16_t len) {
  return ble_chan_write(&g_ble_console.chan, data, len);
}

void ble_console_get_stats(ble_console_stats_t *stats) {
  ble_chan_get_stats(&g_ble_console.chan, stats);
}

#endif  // KERNEL_MODE
