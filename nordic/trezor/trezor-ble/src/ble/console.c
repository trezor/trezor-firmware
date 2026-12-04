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

// BLE console service.
//
// A second GATT service, separate from the wire-protocol service in
// service.c, that carries an opaque byte console between the STM32 and a
// bonded host: the prodtest CLI on production-test firmware, debug logs on
// debug firmware. The nRF does not interpret the bytes. Framing and flow
// control are the auxiliary channel's (aux_chan.h); this file is the
// instance: its UUIDs, attribute table, thread and inter-MCU service id
// (NRF_SERVICE_CONSOLE).
//
// The service exists only while the STM32 asks for it with the console bit
// of the advertising-on command (prodtest, debug builds); production STM32
// firmware never sets it, so a production nRF image carrying this code
// exposes nothing.

#include <zephyr/bluetooth/conn.h>
#include <zephyr/bluetooth/gatt.h>
#include <zephyr/bluetooth/uuid.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>

#include "aux_chan.h"
#include "ble_internal.h"

LOG_MODULE_REGISTER(ble_console);

static K_SEM_DEFINE(console_ready, 0, 1);
static aux_chan_state_t console_state;

static const aux_chan_t console_chan;

static void console_ccc_cfg_changed(const struct bt_gatt_attr *attr,
                                    uint16_t value) {
  LOG_DBG("Console notifications turned %s",
          value == BT_GATT_CCC_NOTIFY ? "on" : "off");
}

static ssize_t console_on_receive(struct bt_conn *conn,
                                  const struct bt_gatt_attr *attr,
                                  const void *buf, uint16_t len,
                                  uint16_t offset, uint8_t flags) {
  return aux_chan_on_receive(&console_chan, buf, len);
}

static void console_on_sent(struct bt_conn *conn, void *user_data) {
  aux_chan_sent(&console_chan, user_data);
}

static void console_disconnected(struct bt_conn *conn, uint8_t reason) {
  aux_chan_link_lost(&console_chan);
}

BT_CONN_CB_DEFINE(console_conn_callbacks) = {
    .disconnected = console_disconnected,
};

static struct bt_gatt_attr console_attrs[] = {
    BT_GATT_PRIMARY_SERVICE(BT_UUID_TRZ_CONSOLE_SERVICE),
    BT_GATT_CHARACTERISTIC(BT_UUID_TRZ_CONSOLE_TX, BT_GATT_CHRC_NOTIFY,
                           BT_GATT_PERM_READ_ENCRYPT, NULL, NULL, NULL),
    BT_GATT_CCC(console_ccc_cfg_changed,
                BT_GATT_PERM_READ_ENCRYPT | BT_GATT_PERM_WRITE_ENCRYPT),
    BT_GATT_CHARACTERISTIC(
        BT_UUID_TRZ_CONSOLE_RX,
        BT_GATT_CHRC_WRITE | BT_GATT_CHRC_WRITE_WITHOUT_RESP,
        BT_GATT_PERM_READ_ENCRYPT | BT_GATT_PERM_WRITE_ENCRYPT, NULL,
        console_on_receive, NULL),
};

static struct bt_gatt_service console_svc = BT_GATT_SERVICE(console_attrs);

// Index of the TX characteristic value attribute: [0] service, [1] TX
// declaration, [2] TX value, [3] CCC, [4] RX declaration, [5] RX value.
static const aux_chan_t console_chan = {
    .name = "console",
    .service_id = NRF_SERVICE_CONSOLE,
    .svc = &console_svc,
    .tx_attr = &console_attrs[2],
    .on_sent = console_on_sent,
    .ready = &console_ready,
    .state = &console_state,
    .stream = true,
};

void console_init(void) { aux_chan_init(&console_chan); }

int console_set_enabled(bool enable) {
  return aux_chan_set_enabled(&console_chan, enable);
}

bool console_enabled(void) { return aux_chan_is_enabled(&console_chan); }

static void console_write_thread(void) { aux_chan_write_thread(&console_chan); }

K_THREAD_DEFINE(console_write_thread_id, CONFIG_DEFAULT_THREAD_STACK_SIZE,
                console_write_thread, NULL, NULL, NULL, 7, 0, 0);
