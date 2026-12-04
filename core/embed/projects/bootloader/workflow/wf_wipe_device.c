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

#include <trezor_model.h>
#include <trezor_rtl.h>

#include <io/notify.h>
#include <sys/flash_utils.h>

#ifdef USE_BLE
#include <io/ble.h>
#endif

#ifdef USE_BACKUP_RAM
#include <sec/backup_ram.h>
#endif

#ifdef USE_RGB_LED
#include <io/rgb_led.h>
#endif

#include <sys/systick.h>

#include "bootui.h"
#include "protob.h"
#include "rust_ui_bootloader.h"
#include "workflow.h"

#if defined(PQ_SECURE_BOOT) && defined(USE_BOOT_UCB)
#include "wf_ucb_stage.h"
#endif

static void send_error_conditionally(protob_io_t* iface, const char* msg) {
  if (iface != NULL) {
    send_msg_failure(iface, FailureType_Failure_ProcessError, msg);
  }
}

#ifdef USE_BLE
bool wipe_bonds(protob_io_t* iface) {
  ble_state_t state = {0};
  ble_get_state(&state);

  if (!state.state_known) {
    send_error_conditionally(iface, "Could not read BLE status");
    screen_wipe_fail();
    return false;
  }

  if (!ble_erase_bonds()) {
    send_error_conditionally(iface, "Could not issue BLE command");
    screen_wipe_fail();
    return false;
  }

  uint32_t deadline = ticks_timeout(300);

  while (true) {
    ble_get_state(&state);
    if (state.peer_count == 0) {
      break;
    }
    if (ticks_expired(deadline)) {
      send_error_conditionally(iface, "Could not erase bonds");
      screen_wipe_fail();
      return false;
    }
  }

  return true;
}
#endif

secbool factory_reset(protob_io_t* iface,
                      flash_progress_callback_t progress_cb) {
  secbool result = erase_device(progress_cb);
  if (sectrue != result) {
    send_error_conditionally(iface, "Could not erase flash");
  }

#if defined(PQ_SECURE_BOOT) && defined(USE_BOOT_UCB)
  // The tree layout tells an installed firmware by the boot header's
  // firmware_type, so clear it too. Must come after the erase: the staging area
  // lives in the firmware region's tail.
  if (sectrue == result && sectrue != ucb_stage_clear_firmware_type()) {
    send_error_conditionally(iface, "Could not clear the firmware type");
    result = secfalse;
  }
#endif

#ifdef USE_BACKUP_RAM
  if (!backup_ram_erase_protected()) {
    return secfalse;
  }
#endif

  // sending success earlier to notify host before bonds deletion causes
  // disconnect
  if (iface != NULL) {
    send_msg_success(iface, NULL);
    systick_delay_ms(100);
  }

#ifdef USE_BLE
  // On the boot path BLE may still be starting up.
  ble_wait_until_ready();
  if (!wipe_bonds(iface)) {
    return secfalse;
  }
#endif

  return result;
}

workflow_result_t workflow_wipe_device(protob_io_t* iface) {
  WipeDevice msg_recv;
  if (iface != NULL) {
    recv_msg_wipe_device(iface, &msg_recv);
  }

#ifdef USE_RGB_LED
  rgb_led_set_color(RGBLED_RED);
#endif

  confirm_result_t response = ui_screen_wipe_confirm();

#ifdef USE_RGB_LED
  rgb_led_set_color(RGBLED_OFF);
#endif

  if (CONFIRM != response) {
    if (iface != NULL) {
      send_user_abort(iface, "Wipe cancelled");
    }
    return WF_CANCELLED;
  }
  ui_screen_wipe();

  notify_send(NOTIFY_WIPE);

  if (sectrue != factory_reset(iface, ui_screen_wipe_progress)) {
    screen_wipe_fail();
    return WF_ERROR;
  }

  screen_wipe_success();
  return WF_OK_DEVICE_WIPED;
}
