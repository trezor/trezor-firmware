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

#include <trezor_types.h>

/**
 * System handles of the BLE driver, shared by its platform implementations:
 * SYSHANDLE_BLE (driver events) and SYSHANDLE_BLE_IFACE_0 (wire protocol).
 * They are built on the driver's public API plus ble_event_pending(), so each
 * platform only provides the I/O.
 */

/**
 * @brief Registers the BLE system handles
 *
 * Called by the platform's ble_init().
 *
 * @return true on success, false otherwise (nothing stays registered)
 */
bool ble_poll_init(void);

/**
 * @brief Unregisters the BLE system handles
 *
 * Called by the platform's ble_deinit().
 */
void ble_poll_deinit(void);

/**
 * @brief Checks whether a BLE event is waiting
 *
 * Provided by the platform driver.
 *
 * @return true if ble_get_event() would return an event, false otherwise
 */
bool ble_event_pending(void);
