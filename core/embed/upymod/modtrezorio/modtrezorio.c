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

#include <unistd.h>

#include "py/mphal.h"
#include "py/objstr.h"
#include "py/runtime.h"

#if MICROPY_PY_TREZORIO

#ifdef USE_BUTTON
#include <io/button.h>
#endif

#ifdef USE_TOUCH
#include <io/touch.h>
#endif

#include <io/usb.h>

#define CHECK_PARAM_RANGE(value, minimum, maximum) \
  if (value < minimum || value > maximum) {        \
    const char *msg = (#value " is out of range"); \
    mp_raise_ValueError((mp_rom_error_text_t)msg); \
  }

#include "../trezorobj.h"

// clang-format off
#include "modtrezorio-usb.h"
#include "modtrezorio-usb-if.h"
// clang-format on
#ifdef USE_SD_CARD
#include "modtrezorio-fatfs.h"
#include "modtrezorio-sdcard.h"
#endif
#ifdef USE_HAPTIC
#include "modtrezorio-haptic.h"
#endif
#ifdef USE_TOUCH
#include "modtrezorio-touch.h"
#endif
#ifdef USE_RGB_LED
#include "modtrezorio-rgb_led.h"
#endif
#ifdef USE_POWER_MANAGER
#include "modtrezorio-pm.h"
#endif
#ifdef USE_IPC
#include "modtrezorio-ipc.h"
#endif
#include "modtrezorio-poll.h"

/// package: trezorio.__init__
/// from . import (
///     app_cache,
///     ble,
///     fatfs,
///     haptic,
///     ipc,
///     pm,
///     rgb_led,
///     sdcard,
///     touch,
/// )

/// POLL_READ: int  # wait until interface is readable and return read data
/// POLL_WRITE: int  # wait until interface is writable
///
/// BLE: int  # interface id of the BLE events
/// BLE_EVENT: int # interface id for BLE events
///
/// PM_EVENT: int  # interface id for power manager events
///
/// NFC_EVENT: int  # interface id for NFC events
/// NFC_CONNECTED: int  # connected to new tag
/// NFC_DISCONNECTED: int  # disconnected from tag
/// NFC_TRANSCEIVE_DONE: int  # transceive operation complete
///
/// IPC2_EVENT: int  # interface id for IPC2 events
///
/// APP_ARENA_EVENT: int  # interface id for app arena events
///
/// TOUCH: int  # interface id of the touch events
/// TOUCH_START: int  # event id of touch start event
/// TOUCH_MOVE: int  # event id of touch move event
/// TOUCH_END: int  # event id of touch end event

/// BUTTON: int  # interface id of button events
/// BUTTON_PRESSED: int  # button down event
/// BUTTON_RELEASED: int  # button up event
/// BUTTON_LEFT: int  # button number of left button
/// BUTTON_RIGHT: int  # button number of right button

/// USB_EVENT: int # interface id for USB events

/// WireInterface = USBIF | BLEIF
/// USBIF_WIRE: int  # interface id of the USB wire interface
/// USBIF_DEBUG: int  # interface id of the USB debug interface
/// USBIF_WEBAUTHN: int  # interface id of the USB WebAuthn

static const mp_rom_map_elem_t mp_module_trezorio_globals_table[] = {
    {MP_ROM_QSTR(MP_QSTR___name__), MP_ROM_QSTR(MP_QSTR_trezorio)},

#ifdef USE_SD_CARD
    {MP_ROM_QSTR(MP_QSTR_fatfs), MP_ROM_PTR(&mod_trezorio_fatfs_module)},
    {MP_ROM_QSTR(MP_QSTR_sdcard), MP_ROM_PTR(&mod_trezorio_sdcard_module)},
#endif

#ifdef USE_HAPTIC
    {MP_ROM_QSTR(MP_QSTR_haptic), MP_ROM_PTR(&mod_trezorio_haptic_module)},
#endif

#ifdef USE_RGB_LED
    {MP_ROM_QSTR(MP_QSTR_rgb_led), MP_ROM_PTR(&mod_trezorio_rgb_led_module)},
#endif

#ifdef USE_BLE
    {MP_ROM_QSTR(MP_QSTR_BLE_EVENT), MP_ROM_INT(SYSHANDLE_BLE)},
#endif
#ifdef USE_TOUCH
    {MP_ROM_QSTR(MP_QSTR_TOUCH), MP_ROM_INT(SYSHANDLE_TOUCH)},
    {MP_ROM_QSTR(MP_QSTR_TOUCH_START), MP_ROM_INT((TOUCH_START >> 24) & 0xFFU)},
    {MP_ROM_QSTR(MP_QSTR_TOUCH_MOVE), MP_ROM_INT((TOUCH_MOVE >> 24) & 0xFFU)},
    {MP_ROM_QSTR(MP_QSTR_TOUCH_END), MP_ROM_INT((TOUCH_END >> 24) & 0xFFU)},
    {MP_ROM_QSTR(MP_QSTR_touch), MP_ROM_PTR(&mod_trezorio_touch_module)},
#endif
#ifdef USE_BUTTON
    {MP_ROM_QSTR(MP_QSTR_BUTTON), MP_ROM_INT(SYSHANDLE_BUTTON)},
    {MP_ROM_QSTR(MP_QSTR_BUTTON_PRESSED), MP_ROM_INT(BTN_EVENT_DOWN)},
    {MP_ROM_QSTR(MP_QSTR_BUTTON_RELEASED), MP_ROM_INT(BTN_EVENT_UP)},
    {MP_ROM_QSTR(MP_QSTR_BUTTON_LEFT), MP_ROM_INT(BTN_LEFT)},
    {MP_ROM_QSTR(MP_QSTR_BUTTON_RIGHT), MP_ROM_INT(BTN_RIGHT)},
#endif
#ifdef USE_POWER_MANAGER
    {MP_ROM_QSTR(MP_QSTR_pm), MP_ROM_PTR(&mod_trezorio_pm_module)},
    {MP_ROM_QSTR(MP_QSTR_PM_EVENT), MP_ROM_INT(SYSHANDLE_POWER_MANAGER)},
#endif
#ifdef USE_NFC
    {MP_ROM_QSTR(MP_QSTR_NFC_EVENT), MP_ROM_INT(SYSHANDLE_NFC)},
    {MP_ROM_QSTR(MP_QSTR_NFC_CONNECTED), MP_ROM_INT(NFC_EVENT_CONNECTED)},
    {MP_ROM_QSTR(MP_QSTR_NFC_DISCONNECTED), MP_ROM_INT(NFC_EVENT_DISCONNECTED)},
    {MP_ROM_QSTR(MP_QSTR_NFC_TRANSCEIVE_DONE),
     MP_ROM_INT(NFC_EVENT_TRANSCEIVE_DONE)},
#endif
#ifdef USE_IPC
    {MP_ROM_QSTR(MP_QSTR_IPC2_EVENT), MP_ROM_INT(SYSHANDLE_IPC2)},
    {MP_ROM_QSTR(MP_QSTR_ipc_send), MP_ROM_PTR(&mod_trezorio_ipc_send_obj)},
#endif
#ifdef USE_APP_LOADING
    {MP_ROM_QSTR(MP_QSTR_APP_ARENA_EVENT), MP_ROM_INT(SYSHANDLE_APP_ARENA)},
#endif
    {MP_ROM_QSTR(MP_QSTR_USB), MP_ROM_PTR(&mod_trezorio_USB_type)},
    {MP_ROM_QSTR(MP_QSTR_USBIF), MP_ROM_PTR(&mod_trezorio_USBIF_type)},
    {MP_ROM_QSTR(MP_QSTR_USBIF_WIRE), MP_ROM_INT(SYSHANDLE_USB_WIRE)},
    {MP_ROM_QSTR(MP_QSTR_USBIF_DEBUG), MP_ROM_INT(SYSHANDLE_USB_DEBUG)},
    {MP_ROM_QSTR(MP_QSTR_USBIF_WEBAUTHN), MP_ROM_INT(SYSHANDLE_USB_WEBAUTHN)},

    {MP_ROM_QSTR(MP_QSTR_poll), MP_ROM_PTR(&mod_trezorio_poll_obj)},
    {MP_ROM_QSTR(MP_QSTR_POLL_READ), MP_ROM_INT(POLL_READ)},
    {MP_ROM_QSTR(MP_QSTR_POLL_WRITE), MP_ROM_INT(POLL_WRITE)},

    {MP_ROM_QSTR(MP_QSTR_USB_EVENT), MP_ROM_INT(SYSHANDLE_USB)},
};

static MP_DEFINE_CONST_DICT(mp_module_trezorio_globals,
                            mp_module_trezorio_globals_table);

const mp_obj_module_t mp_module_trezorio = {
    .base = {&mp_type_module},
    .globals = (mp_obj_dict_t *)&mp_module_trezorio_globals,
};

MP_REGISTER_MODULE(MP_QSTR_trezorio, mp_module_trezorio);

#endif  // MICROPY_PY_TREZORIO
