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

#include <sec/boot_header.h>
#include <sec/firmware_manifest.h>
#include <sec/image_hash_conf.h>
#include <sys/bootargs.h>
#include <sys/flash.h>
#include <sys/systick.h>

#include "bootui.h"
#include "fw_check.h"
#include "protob/protob.h"
#include "wf_image_upload.h"
#include "workflow.h"

// Target transport block size; the block is rounded to a whole number of
// hash chunks, capped by IMAGE_CHUNK_SIZE and floored to FW_MANIFEST_REGION.
// One inline intermediate hash is sent per block (see fwt_on_headers).
#define FW_TRANSPORT_BLOCK_TARGET (64 * 1024)

// Phase 2: stream the whole [secmon | kernel+coreapp] image into the firmware
// area under BOOT_COMMAND_CONTINUE_UPGRADE (new boot header already installed
// by the boardloader) and verify it as a tree against firmware_root. No
// re-prompt: confirmed and keep-seed decided in phase 1.

typedef struct {
  image_upload_handler_t base;
  // Manifest authenticated in on_headers, copied out of chunk_buffer.
  uint8_t manifest_buf[FW_MANIFEST_REGION];
  const firmware_manifest_t *manifest;
  // Streaming verify cursor (see fwt_on_chunk).
  size_t cur_module;   // module currently being verified
  uint32_t cur_chunk;  // next chunk index (within cur_module) to verify
  uint8_t
      expected[IMAGE_HASH_DIGEST_LENGTH];  // running hash (starts at code_hash)
} fwt_upload_handler_t;

static upload_status_t fwt_on_headers(image_upload_handler_t *base,
                                      protob_io_t *iface, const uint8_t *buf,
                                      size_t len, size_t *validated_len) {
  // Block 0 cannot be retried here and the image is verified later,
  // so nothing needs pinning: leave *validated_len at 0.
  UNUSED(validated_len);
  fwt_upload_handler_t *h = (fwt_upload_handler_t *)base;

  // The image starts with the firmware manifest (TRZD).
  const firmware_manifest_t *manifest = (const firmware_manifest_t *)buf;
  if (len < sizeof(firmware_manifest_t) ||
      manifest->magic != FW_MANIFEST_MAGIC) {
    send_msg_failure(iface, FailureType_Failure_ProcessError,
                     "Invalid firmware image");
    return UPLOAD_ERR_INVALID_IMAGE_HEADER;
  }
  size_t manifest_len = firmware_manifest_size(manifest);
  if (manifest_len > FW_MANIFEST_REGION || manifest_len > len) {
    send_msg_failure(iface, FailureType_Failure_ProcessError,
                     "Invalid firmware manifest");
    return UPLOAD_ERR_INVALID_IMAGE_HEADER;
  }

  // Authenticate the manifest against the installed firmware_root before
  // anything is written; the per-variant proof follows the manifest.
  const boot_header_auth_t *bl = boot_header_auth_get(BOOTLOADER_START);
  if (bl == NULL) {
    send_msg_failure(iface, FailureType_Failure_ProcessError,
                     "Invalid boot header");
    return UPLOAD_ERR_INVALID_IMAGE_HEADER;
  }
  merkle_proof_node_t root;
  memcpy(root.bytes, bl->firmware_root.bytes, sizeof(root.bytes));
  const merkle_proof_node_t *proof = NULL;
  size_t proof_count = 0;
  if (sectrue !=
          firmware_manifest_read_proof(manifest, len, &proof, &proof_count) ||
      sectrue != firmware_manifest_authentic(manifest, manifest_len, proof,
                                             proof_count, &root)) {
    send_msg_failure(iface, FailureType_Failure_ProcessError,
                     "Invalid firmware manifest");
    return UPLOAD_ERR_INVALID_IMAGE_HEADER_SIG;
  }

  // firmware_root admits every variant of the release; bind the install to
  // the variant confirmed in phase 1 (the installed firmware_type, trusted
  // because the boot-header region is write-protected from firmware).
  const boot_header_unauth_t *bl_unauth = boot_header_unauth_get(bl);
  if (bl_unauth == NULL) {
    send_msg_failure(iface, FailureType_Failure_ProcessError,
                     "Invalid boot header");
    return UPLOAD_ERR_INVALID_IMAGE_HEADER;
  }
  if (manifest->firmware_variant != bl_unauth->firmware_type) {
    send_msg_failure(iface, FailureType_Failure_ProcessError,
                     "Firmware variant mismatch");
    return UPLOAD_ERR_INVALID_IMAGE_HEADER;
  }

  memcpy(h->manifest_buf, buf, manifest_len);
  h->manifest = (const firmware_manifest_t *)h->manifest_buf;

  // Same layout checks as phase 1 and boot, before any erase/write.
  if (sectrue != firmware_manifest_layout_valid(h->manifest, base->max_size) ||
      sectrue !=
          firmware_manifest_block_aligned(h->manifest, FLASH_BLOCK_SIZE)) {
    send_msg_failure(iface, FailureType_Failure_ProcessError,
                     "Invalid firmware manifest");
    return UPLOAD_ERR_INVALID_IMAGE_HEADER;
  }
  // Hash chunk size: FLASH_BLOCK_SIZE-aligned, fits the staging buffer, and
  // the same for every module (the transport uses a single block size).
  const uint32_t cs = h->manifest->entries[0].chunk_size;
  if (cs == 0 || cs > IMAGE_CHUNK_SIZE || (cs % FLASH_BLOCK_SIZE) != 0) {
    send_msg_failure(iface, FailureType_Failure_ProcessError,
                     "Invalid firmware manifest");
    return UPLOAD_ERR_INVALID_IMAGE_HEADER;
  }
  for (size_t i = 1; i < h->manifest->module_count; i++) {
    if (h->manifest->entries[i].chunk_size != cs) {
      send_msg_failure(iface, FailureType_Failure_ProcessError,
                       "Mixed module chunk sizes not supported");
      return UPLOAD_ERR_INVALID_IMAGE_HEADER;
    }
  }
  // Transport block: whole hash chunks up to FW_TRANSPORT_BLOCK_TARGET, capped
  // by IMAGE_CHUNK_SIZE, at least the header prefetch (FW_MANIFEST_REGION ==
  // init_chunk_size).
  const uint32_t max_chunks =
      IMAGE_CHUNK_SIZE / cs;  // >= 1 (cs <= IMAGE_CHUNK_SIZE)
  uint32_t block_chunks =
      FW_TRANSPORT_BLOCK_TARGET / cs;  // whole chunks per target
  if (block_chunks < 1) block_chunks = 1;
  if (block_chunks > max_chunks) block_chunks = max_chunks;
  while (block_chunks * cs < FW_MANIFEST_REGION && block_chunks < max_chunks) {
    block_chunks++;  // ensure the block covers the header prefetch
  }
  base->block_size = block_chunks * cs;
  // Inline verification needs one segment per module (+ header); more than
  // the plan holds would fall back to flat streaming, so reject explicitly.
  if ((size_t)h->manifest->module_count + 1 > IMAGE_UPLOAD_MAX_SEGMENTS) {
    send_msg_failure(iface, FailureType_Failure_ProcessError,
                     "Too many firmware modules");
    return UPLOAD_ERR_INVALID_IMAGE_HEADER;
  }
  h->cur_module = 0;
  h->cur_chunk = 0;
  memcpy(h->expected, h->manifest->entries[0].code_hash.bytes,
         sizeof(h->expected));

  // Pre-confirmed in phase 1.
  ui_screen_install_start(iface->wire->wireless);
  return UPLOAD_OK;
}

// Verify one transport block against the module's hash chain before it is
// written. A block is m = ceil(len/cs) chunks; only a module's final chunk may
// be partial. `prev_hash` is the chain value after the block (the module's
// last block derives it as the seed H(0x01||size) instead). The block is
// folded last->first from that value and must reach `expected`; the
// whole-tree verify in on_finish remains the authoritative backstop.
static upload_status_t fwt_on_chunk(image_upload_handler_t *base,
                                    protob_io_t *iface, uint32_t image_offset,
                                    const uint8_t *data, size_t len,
                                    const uint8_t *prev_hash) {
  fwt_upload_handler_t *h = (fwt_upload_handler_t *)base;
  const firmware_manifest_t *m = h->manifest;

  // The manifest region (segment 0) is authenticated by the leaf fold.
  if (image_offset < m->entries[0].addr) {
    return UPLOAD_OK;
  }

  // Blocks must arrive in strict module/chunk order.
  if (h->cur_module >= m->module_count) {
    send_msg_failure(iface, FailureType_Failure_ProcessError,
                     "vtree: unexpected chunk");
    return UPLOAD_ERR_INVALID_IMAGE_HEADER_SIG;
  }
  const firmware_manifest_entry_t *e = &m->entries[h->cur_module];
  const uint32_t cs = e->chunk_size;  // != 0 (validated in on_headers)
  const uint32_t n =
      (e->size + cs - 1) / cs;             // chunk count (last may be partial)
  const uint32_t off = h->cur_chunk * cs;  // module-relative block start
  const uint32_t remaining =
      e->size - off;  // bytes left (cur_chunk < n => > 0)
  // A non-tail block is whole chunks; the tail block may be any length.
  const bool tail =
      (len == remaining);  // block reaches the module's last chunk
  if (image_offset != e->addr + off || len == 0 || len > remaining ||
      (!tail && (len % cs) != 0)) {
    send_msg_failure(iface, FailureType_Failure_ProcessError,
                     "vtree: unexpected chunk");
    return UPLOAD_ERR_INVALID_IMAGE_HEADER_SIG;
  }
  const uint32_t mchunks = (len + cs - 1) / cs;  // chunks in this block (ceil)

  // Chain value after this block: derived seed for the tail, inline otherwise.
  uint8_t e_end[IMAGE_HASH_DIGEST_LENGTH];
  if (tail) {
    firmware_module_chain_seed(e->size, e_end);
  } else {
    if (prev_hash == NULL) {
      send_msg_failure(iface, FailureType_Failure_ProcessError,
                       "vtree: missing chunk hash");
      return UPLOAD_ERR_INVALID_IMAGE_HEADER_SIG;
    }
    memcpy(e_end, prev_hash, sizeof(e_end));
  }
  // Fold last->first, the same chain as the manifest's code_hash.
  uint8_t chain[IMAGE_HASH_DIGEST_LENGTH];
  memcpy(chain, e_end, sizeof(chain));
  for (uint32_t j = mchunks; j-- > 0;) {
    const uint32_t coff = off + j * cs;  // module-relative chunk offset
    const uint32_t clen = (e->size - coff < cs) ? (e->size - coff) : cs;
    firmware_module_chain_step(chain, data + (size_t)j * cs, clen, chain);
  }
  if (memcmp(chain, h->expected, sizeof(chain)) != 0) {
    // Retryable: terminal once the engine's retries are spent.
    return UPLOAD_ERR_INVALID_CHUNK_HASH;
  }

  memcpy(h->expected, e_end, sizeof(h->expected));
  h->cur_chunk += mchunks;
  if (h->cur_chunk >= n) {
    h->cur_module++;
    h->cur_chunk = 0;
    if (h->cur_module < m->module_count) {
      memcpy(h->expected, m->entries[h->cur_module].code_hash.bytes,
             sizeof(h->expected));
    }
  }
  return UPLOAD_OK;
}

// Segment 0 is the manifest region (== init_chunk_size), segments 1.. one per
// module so every block starts on a chunk boundary. Returns 0 (flat stream)
// if the count exceeds `max`. Entry ranges were validated in fwt_on_headers.
static size_t fwt_plan_segments(image_upload_handler_t *base,
                                uint32_t image_size, image_segment_t *out,
                                size_t max) {
  UNUSED(image_size);
  const fwt_upload_handler_t *h = (const fwt_upload_handler_t *)base;
  const firmware_manifest_t *m = h->manifest;
  size_t n = (size_t)m->module_count + 1;  // +1 for the header region
  if (m->module_count == 0 || n > max) {
    return 0;
  }
  out[0].offset = 0;
  out[0].length = FW_MANIFEST_REGION;
  for (size_t i = 0; i < m->module_count; i++) {
    out[i + 1].offset = m->entries[i].addr;
    out[i + 1].length = m->entries[i].size;
  }
  return n;
}

static upload_status_t fwt_on_finish(image_upload_handler_t *base,
                                     protob_io_t *iface) {
  fwt_upload_handler_t *h = (fwt_upload_handler_t *)base;
  // A short stream leaves the cursor behind.
  if (h->cur_module != h->manifest->module_count) {
    send_msg_failure(iface, FailureType_Failure_ProcessError,
                     "vtree: incomplete firmware stream");
    return UPLOAD_ERR_INVALID_IMAGE_HEADER_SIG;
  }
  // Authoritative whole-tree verify against the installed firmware_root.
  firmware_tree_info_t info = {0};
  if (sectrue != firmware_verify_tree(&info)) {
    // Diagnostic breakdown: name the failing module, else blame the fold.
    const firmware_manifest_t *man =
        (const firmware_manifest_t *)(uintptr_t)FIRMWARE_START;
    for (size_t i = 0; man->magic == FW_MANIFEST_MAGIC && i < man->module_count;
         i++) {
      const firmware_manifest_entry_t *e = &man->entries[i];
      if (sectrue != firmware_verify_manifest_entry(e, FIRMWARE_START)) {
        send_msg_failure(iface, FailureType_Failure_ProcessError,
                         e->module_type == FW_MODULE_SECMON
                             ? "vtree: secmon module bad"
                             : "vtree: app/module bad");
        return UPLOAD_ERR_INVALID_IMAGE_HEADER_SIG;
      }
    }
    send_msg_failure(iface, FailureType_Failure_ProcessError,
                     "vtree: fold/authenticity failed");
    return UPLOAD_ERR_INVALID_IMAGE_HEADER_SIG;
  }
  // Update installed; clear the auto-continue command.
  bootargs_set(BOOT_COMMAND_NONE, NULL, 0);
  return UPLOAD_OK;
}

static void fwt_ui_progress(int permille, bool wireless) {
  ui_screen_install_progress_upload(permille, wireless);
}

static void fwt_ui_success(bool wireless) {
  ui_screen_install_progress_upload(1000, wireless);
  ui_screen_done(4, sectrue);
  ui_screen_done(3, secfalse);
  systick_delay_ms(1000);
  ui_screen_done(2, secfalse);
  systick_delay_ms(1000);
  ui_screen_done(1, secfalse);
  systick_delay_ms(1000);
}

static void fwt_ui_fail(upload_status_t status) {
  UNUSED(status);
  ui_screen_fail();
}

static const image_upload_ui_t fwt_upload_ui = {
    .progress = fwt_ui_progress,
    .success = fwt_ui_success,
    .fail = fwt_ui_fail,
};

workflow_result_t workflow_firmware_update(protob_io_t *iface) {
  // Phase 2 only follows phase 1; a bare FirmwareErase must not erase a valid
  // firmware.
  if (bootargs_get_command() != BOOT_COMMAND_CONTINUE_UPGRADE) {
    send_msg_failure(iface, FailureType_Failure_ProcessError,
                     "Firmware update must begin with FirmwareBegin");
    ui_screen_fail();
    return WF_ERROR;
  }

  FirmwareErase msg;
  if (sectrue != recv_msg_firmware_erase(iface, &msg)) {
    ui_screen_fail();  // recv already failed (no wire Failure to send)
    return WF_ERROR;
  }

  // Static to keep the manifest copy off the stack; zeroed because it
  // persists across retries within one boot.
  static fwt_upload_handler_t handler;
  memset(&handler, 0, sizeof(handler));
  handler.base = (image_upload_handler_t){
      .target_area = &FIRMWARE_AREA,
      .max_size = FIRMWARE_MAXSIZE,
      .success_result = WF_OK_FIRMWARE_INSTALLED,
      .ui = &fwt_upload_ui,
      .on_headers = fwt_on_headers,
      .on_chunk = fwt_on_chunk,
      .on_finish = fwt_on_finish,
      .plan_segments = fwt_plan_segments,
      // Prefetch only the manifest region; block_size is set in
      // fwt_on_headers.
      .init_chunk_size = FW_MANIFEST_REGION,
  };

  return run_image_upload(iface, &handler.base,
                          msg.has_length ? msg.length : 0);
}

#endif  // PQ_SECURE_BOOT
