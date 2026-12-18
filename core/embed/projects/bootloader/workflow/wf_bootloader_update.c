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

// Must stay at top level: it #undefs the model's flash address constants.
#ifdef TREZOR_EMULATOR
#include "../emulator.h"
#endif

#ifdef PQ_SECURE_BOOT

#include <sys/flash.h>

#include "bootui.h"
#include "protob/protob.h"
#include "wf_bootloader_update.h"
#include "wf_image_upload.h"
#include "wf_ucb_stage.h"

// Phase-1 stream of new bootloader code into the staging area, right after
// the staged boot header. Verified as a whole by ucb_stage_verify afterwards.

static upload_status_t blcode_on_headers(image_upload_handler_t *base,
                                         protob_io_t *iface, const uint8_t *buf,
                                         size_t len, size_t *validated_len) {
  // Block 0 cannot be retried here and the image is verified later,
  // so nothing needs pinning: leave *validated_len at 0.
  UNUSED(validated_len);
  UNUSED(base);
  UNUSED(iface);
  UNUSED(buf);
  UNUSED(len);
  return UPLOAD_OK;
}

static upload_status_t blcode_on_chunk(image_upload_handler_t *base,
                                       protob_io_t *iface,
                                       uint32_t image_offset,
                                       const uint8_t *data, size_t len,
                                       const uint8_t *prev_hash) {
  UNUSED(base);
  UNUSED(iface);
  UNUSED(image_offset);
  UNUSED(data);
  UNUSED(len);
  UNUSED(prev_hash);
  return UPLOAD_OK;
}

static upload_status_t blcode_on_finish(image_upload_handler_t *base,
                                        protob_io_t *iface) {
  UNUSED(base);
  UNUSED(iface);
  return UPLOAD_OK;
}

static void blcode_ui_progress(int permille, bool wireless) {
  ui_screen_install_progress_upload(permille, wireless);
}

static void blcode_ui_success(bool wireless) {
  ui_screen_install_progress_upload(1000, wireless);
}

static void blcode_ui_fail(upload_status_t status) {
  UNUSED(status);
  ui_screen_fail();
}

static const image_upload_ui_t blcode_upload_ui = {
    .progress = blcode_ui_progress,
    .success = blcode_ui_success,
    .fail = blcode_ui_fail,
};

workflow_result_t workflow_bootloader_update(protob_io_t *iface,
                                             uint32_t header_size,
                                             secbool full_bootloader,
                                             uint32_t code_length,
                                             merkle_proof_node_t *model_root,
                                             uint32_t *code_address) {
  if (sectrue == full_bootloader) {
    // The stream suppresses its own Success; phase 1 sends a single terminal
    // one once everything is staged.
    image_upload_handler_t handler = {
        .target_area = &STAGING_AREA,
        .target_offset = header_size,
        .max_size = BOOTLOADER_MAXSIZE,
        .success_result = WF_OK,
        .suppress_success = true,
        .ui = &blcode_upload_ui,
        .on_headers = blcode_on_headers,
        .on_chunk = blcode_on_chunk,
        .on_finish = blcode_on_finish,
    };
    if (WF_OK != run_image_upload(iface, &handler, code_length)) {
      // run_image_upload already showed the failure / abort screen.
      return WF_ERROR;
    }
  }
  // Verify the staged bootloader; the install is not armed yet.
  if (UPLOAD_OK !=
      ucb_stage_verify(&STAGING_AREA,
                       /*header_only=*/(sectrue != full_bootloader), iface,
                       model_root, code_address)) {
    ui_screen_fail();  // ucb_stage_verify sent its own wire Failure
    return WF_ERROR;
  }
  return WF_OK;
}

#endif  // PQ_SECURE_BOOT
