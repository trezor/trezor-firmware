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

#include <sys/bootargs.h>
#include <trezor_model.h>
#include <trezor_rtl.h>

#include <io/notify.h>
#include <sec/image.h>

#include "bootui.h"
#include "rust_ui_bootloader.h"
#include "wire/wire_iface_usb.h"
#include "workflow.h"

workflow_result_t workflow_auto_update(const fw_check_info_t *fw) {
  ui_set_initial_setup(true);

  uint32_t ui_result = CONNECT_CANCEL;

  protob_ios_t ios;

  workflow_ifaces_init(secfalse, &ios);
  notify_send(NOTIFY_UNLOCK);

  workflow_result_t res = screen_connect(true, false, &ui_result);

  // Any user decision on this screen ends the update attempt: cancelling,
  // pressing the button (reported as a pairing request) or declining a host
  // request (wipe, unlock). The caller treats unexpected results as a glitch
  // and erases the storage.
  if (res == WF_CANCELLED ||
      (res == WF_OK_UI_ACTION &&
       (ui_result == CONNECT_CANCEL || ui_result == CONNECT_PAIRING_MODE))) {
    bootargs_set(BOOT_COMMAND_NONE, NULL, 0);
    res = WF_OK_REBOOT_SELECTED;
  }

  notify_send(NOTIFY_LOCK);
  workflow_ifaces_deinit(&ios);
  return res;
}
