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

#include <trezor_rtl.h>

#include <io/ble.h>
#include <sys/sysevent_source.h>

#ifdef USE_BLE_CONSOLE
#include <io/ble_console.h>
#endif

#include "ble_poll.h"

// ----------------------------------------------------------------------
// SYSHANDLE_BLE: driver events

// Until we need to poll BLE events from multiple tasks, the logic here can
// remain very simple. If this assumption changes, the logic will need to be
// updated (e.g., task-local storage with an independent queue for each task).

static void on_ble_poll(void *context, bool read_awaited, bool write_awaited) {
  UNUSED(context);
  UNUSED(write_awaited);

  if (read_awaited) {
    bool ready = ble_event_pending();
    syshandle_signal_read_ready(SYSHANDLE_BLE, &ready);
  }
}

static bool on_ble_check_read_ready(void *context, systask_id_t task_id,
                                    void *param) {
  UNUSED(context);
  UNUSED(task_id);

  return *(bool *)param;
}

static const syshandle_vmt_t g_ble_handle_vmt = {
    .task_created = NULL,
    .task_killed = NULL,
    .check_read_ready = on_ble_check_read_ready,
    .check_write_ready = NULL,
    .poll = on_ble_poll,
};

// ----------------------------------------------------------------------
// Packet interfaces: one per system handle

typedef struct {
  syshandle_t handle;
  bool (*can_read)(void);
  bool (*can_write)(void);
  // Only for handles that are read and written through the system handle;
  // the wire protocol has its own syscalls.
  uint32_t (*read)(uint8_t *data, uint16_t max_len);
  bool (*write)(const uint8_t *data, uint16_t len);
  uint16_t packet_size;
} ble_poll_iface_t;

// Only one task can read or write at a time. Therefore, we can assume that
// only one task is waiting for events and keep the logic simple.

static void on_iface_poll(void *context, bool read_awaited,
                          bool write_awaited) {
  const ble_poll_iface_t *iface = (const ble_poll_iface_t *)context;

  if (read_awaited && iface->can_read()) {
    syshandle_signal_read_ready(iface->handle, NULL);
  }

  if (write_awaited && iface->can_write()) {
    syshandle_signal_write_ready(iface->handle, NULL);
  }
}

static bool on_iface_check_read_ready(void *context, systask_id_t task_id,
                                      void *param) {
  UNUSED(task_id);
  UNUSED(param);

  return ((const ble_poll_iface_t *)context)->can_read();
}

static bool on_iface_check_write_ready(void *context, systask_id_t task_id,
                                       void *param) {
  UNUSED(task_id);
  UNUSED(param);

  return ((const ble_poll_iface_t *)context)->can_write();
}

static const syshandle_vmt_t g_ble_iface_handle_vmt = {
    .task_created = NULL,
    .task_killed = NULL,
    .check_read_ready = on_iface_check_read_ready,
    .check_write_ready = on_iface_check_write_ready,
    .poll = on_iface_poll,
};

#ifdef USE_BLE_CONSOLE

static ssize_t on_iface_read(void *context, void *buffer, size_t buffer_size) {
  const ble_poll_iface_t *iface = (const ble_poll_iface_t *)context;

  if (buffer_size > UINT16_MAX) {
    buffer_size = UINT16_MAX;
  }
  return (ssize_t)iface->read(buffer, (uint16_t)buffer_size);
}

static ssize_t on_iface_write(void *context, const void *data,
                              size_t data_size) {
  const ble_poll_iface_t *iface = (const ble_poll_iface_t *)context;

  if (data_size > iface->packet_size) {
    data_size = iface->packet_size;
  }
  return iface->write(data, (uint16_t)data_size) ? (ssize_t)data_size : 0;
}

// Packet interfaces read and written through the system handle
static const syshandle_vmt_t g_ble_packet_handle_vmt = {
    .task_created = NULL,
    .task_killed = NULL,
    .check_read_ready = on_iface_check_read_ready,
    .check_write_ready = on_iface_check_write_ready,
    .poll = on_iface_poll,
    .read = on_iface_read,
    .write = on_iface_write,
};

#endif  // USE_BLE_CONSOLE

// Wire protocol
static const ble_poll_iface_t g_ble_wire_iface = {
    .handle = SYSHANDLE_BLE_IFACE_0,
    .can_read = ble_can_read,
    .can_write = ble_can_write,
};

#ifdef USE_BLE_CONSOLE
static const ble_poll_iface_t g_ble_console_iface = {
    .handle = SYSHANDLE_BLE_CONSOLE,
    .can_read = ble_console_can_read,
    .can_write = ble_console_can_write,
    .read = ble_console_read,
    .write = ble_console_write,
    .packet_size = BLE_CONSOLE_PACKET_SIZE,
};
#endif

// ----------------------------------------------------------------------

bool ble_poll_init(void) {
  if (!syshandle_register(SYSHANDLE_BLE, &g_ble_handle_vmt, NULL)) {
    return false;
  }

  if (!syshandle_register(SYSHANDLE_BLE_IFACE_0, &g_ble_iface_handle_vmt,
                          (void *)&g_ble_wire_iface)) {
    syshandle_unregister(SYSHANDLE_BLE);
    return false;
  }

  return true;
}

void ble_poll_deinit(void) {
  syshandle_unregister(SYSHANDLE_BLE_IFACE_0);
  syshandle_unregister(SYSHANDLE_BLE);
}

#ifdef USE_BLE_CONSOLE
bool ble_console_poll_init(void) {
  return syshandle_register(SYSHANDLE_BLE_CONSOLE, &g_ble_packet_handle_vmt,
                            (void *)&g_ble_console_iface);
}

void ble_console_poll_deinit(void) {
  syshandle_unregister(SYSHANDLE_BLE_CONSOLE);
}
#endif

#endif  // KERNEL_MODE
