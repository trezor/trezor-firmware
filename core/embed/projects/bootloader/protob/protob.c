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

#include <pb.h>
#include <pb_decode.h>

#include <sec/image.h>
#include <sec/unit_properties.h>

#if LOCKABLE_BOOTLOADER
#include <sec/secret.h>
#endif

#ifdef USE_POWER_MANAGER
#include <io/power_manager.h>
#endif

#include "../version.h"
#include "../version_check.h"
#include "memzero.h"
#include "pb/messages.pb.h"
#include "protob.h"
#include "protob_common.h"
#include "wire/codec_v1.h"

secbool send_user_abort(protob_io_t *iface, const char *msg) {
  MSG_SEND_INIT(Failure);
  MSG_SEND_ASSIGN_VALUE(code, FailureType_Failure_ActionCancelled);
  MSG_SEND_ASSIGN_STRING(message, msg);
  return MSG_SEND(Failure);
}

secbool send_msg_failure(protob_io_t *iface, FailureType type,
                         const char *msg) {
  MSG_SEND_INIT(Failure);
  MSG_SEND_ASSIGN_VALUE(code, type);
  MSG_SEND_ASSIGN_STRING(message, msg);
  return MSG_SEND(Failure);
}

secbool send_msg_success(protob_io_t *iface, const char *msg) {
  MSG_SEND_INIT(Success);
  if (msg != NULL) {
    MSG_SEND_ASSIGN_STRING(message, msg);
  }
  return MSG_SEND(Success);
}

secbool send_msg_features(protob_io_t *iface, const fw_check_info_t *fw) {
  MSG_SEND_INIT(Features);
  MSG_SEND_ASSIGN_STRING(vendor, "trezor.io");
  // The installed release under pq_secure_boot (see
  // bootloader_reported_version); the code's own version goes separately.
  const uint32_t version = bootloader_reported_version();
  MSG_SEND_ASSIGN_REQUIRED_VALUE(major_version, version & 0xFF);
  MSG_SEND_ASSIGN_REQUIRED_VALUE(minor_version, (version >> 8) & 0xFF);
  MSG_SEND_ASSIGN_REQUIRED_VALUE(patch_version, (version >> 16) & 0xFF);
  MSG_SEND_ASSIGN_VALUE(build_version, (version >> 24) & 0xFF);
#ifdef PQ_SECURE_BOOT
  MSG_SEND_ASSIGN_VALUE(bootloader_code_major, VERSION_MAJOR);
  MSG_SEND_ASSIGN_VALUE(bootloader_code_minor, VERSION_MINOR);
  MSG_SEND_ASSIGN_VALUE(bootloader_code_patch, VERSION_PATCH);
  MSG_SEND_ASSIGN_VALUE(bootloader_code_build, VERSION_BUILD);
#endif
  MSG_SEND_ASSIGN_VALUE(bootloader_mode, true);
  MSG_SEND_ASSIGN_STRING(model, MODEL_NAME);
  MSG_SEND_ASSIGN_STRING(internal_model, MODEL_INTERNAL_NAME);
  if (fw != NULL && fw->header_present == sectrue) {
    MSG_SEND_ASSIGN_VALUE(firmware_present, true);
    MSG_SEND_ASSIGN_VALUE(fw_major, (fw->ui.firmware_version & 0xFF));
    MSG_SEND_ASSIGN_VALUE(fw_minor, ((fw->ui.firmware_version >> 8) & 0xFF));
    MSG_SEND_ASSIGN_VALUE(fw_patch, ((fw->ui.firmware_version >> 16) & 0xFF));
    MSG_SEND_ASSIGN_VALUE(fw_build, ((fw->ui.firmware_version >> 24) & 0xFF));
    if (fw->ui.vendor_str != NULL) {
      MSG_SEND_ASSIGN_STRING_LEN(fw_vendor, fw->ui.vendor_str,
                                 fw->ui.vendor_str_len);
    }
    MSG_SEND_ASSIGN_VALUE(firmware_corrupted, sectrue != fw->firmware_present);
  } else {
    MSG_SEND_ASSIGN_VALUE(firmware_present, false);
    MSG_SEND_ASSIGN_VALUE(firmware_corrupted, false);
  }
  if (unit_properties()->color_is_valid) {
    MSG_SEND_ASSIGN_VALUE(unit_color, unit_properties()->color);
  }
  if (unit_properties()->packaging_is_valid) {
    MSG_SEND_ASSIGN_VALUE(unit_packaging, unit_properties()->packaging);
  }
  if (unit_properties()->btconly_is_valid) {
    MSG_SEND_ASSIGN_VALUE(unit_btconly, unit_properties()->btconly);
  }

#if LOCKABLE_BOOTLOADER
  MSG_SEND_ASSIGN_VALUE(bootloader_locked,
                        (secret_bootloader_locked() == sectrue));
#endif

  // Always reported; an absent field means a bootloader predating it.
#ifdef PQ_SECURE_BOOT
  MSG_SEND_ASSIGN_VALUE(firmware_scheme,
                        FirmwareScheme_FirmwareScheme_PqSecure);
#else
  MSG_SEND_ASSIGN_VALUE(firmware_scheme, FirmwareScheme_FirmwareScheme_Cosi);
#endif

#ifdef USE_POWER_MANAGER
  pm_state_t state = {0};
  if (PM_OK == pm_get_state(&state)) {
    MSG_SEND_ASSIGN_VALUE(soc, state.soc);
    MSG_SEND_ASSIGN_VALUE(usb_connected, state.usb_connected);
    MSG_SEND_ASSIGN_VALUE(wireless_connected, state.wireless_connected);
  }
#endif

  return MSG_SEND(Features);
}

secbool recv_msg_initialize(protob_io_t *iface, Initialize *msg) {
  MSG_RECV_INIT(Initialize);
  secbool result = MSG_RECV(Initialize);
  memcpy(msg, &msg_recv, sizeof(Initialize));
  return result;
}

secbool recv_msg_get_features(protob_io_t *iface, GetFeatures *msg) {
  MSG_RECV_INIT(GetFeatures);
  secbool result = MSG_RECV(GetFeatures);
  memcpy(msg, &msg_recv, sizeof(GetFeatures));
  return result;
}

secbool recv_msg_wipe_device(protob_io_t *iface, WipeDevice *msg) {
  MSG_RECV_INIT(WipeDevice);
  secbool result = MSG_RECV(WipeDevice);
  memcpy(msg, &msg_recv, sizeof(WipeDevice));
  return result;
}

secbool recv_msg_ping(protob_io_t *iface, Ping *msg) {
  MSG_RECV_INIT(Ping);
  secbool result = MSG_RECV(Ping);
  memcpy(msg, &msg_recv, sizeof(Ping));
  return result;
}

secbool recv_msg_firmware_erase(protob_io_t *iface, FirmwareErase *msg) {
  MSG_RECV_INIT(FirmwareErase);
  secbool result = MSG_RECV(FirmwareErase);
  memcpy(msg, &msg_recv, sizeof(FirmwareErase));
  return result;
}

secbool send_msg_request_firmware(protob_io_t *iface, uint32_t offset,
                                  uint32_t length, FirmwareStream stream) {
  MSG_SEND_INIT(FirmwareRequest);
  MSG_SEND_ASSIGN_REQUIRED_VALUE(offset, offset);
  MSG_SEND_ASSIGN_REQUIRED_VALUE(length, length);
  // The primary stream is the default, omitted on the wire.
  if (stream != FirmwareStream_FirmwareStream_Primary) {
    MSG_SEND_ASSIGN_VALUE(stream, stream);
  }
  return MSG_SEND(FirmwareRequest);
}

typedef struct {
  void (*cb)(size_t len, void *ctx);
  void *ctx;
  uint8_t *buffer;
  size_t buffer_size;
} payload_ctx_t;

/* we don't use secbool/sectrue/secfalse here as it is a nanopb api */
static bool read_payload(pb_istream_t *stream, const pb_field_t *field,
                         void **arg) {
  payload_ctx_t *payload_ctx = (payload_ctx_t *)*arg;
#define BUFSIZE 32768

  if (stream->bytes_left > payload_ctx->buffer_size) {
    return false;
  }

  uint32_t bytes_written = 0;

  while (stream->bytes_left) {
    uint32_t received =
        stream->bytes_left > BUFSIZE ? BUFSIZE : stream->bytes_left;

    // notify of received data
    payload_ctx->cb(received, payload_ctx->ctx);

    // read data
    if (!pb_read(stream, (pb_byte_t *)(payload_ctx->buffer + bytes_written),
                 (received))) {
      return false;
    }
    bytes_written += received;
  }

  return true;
}

secbool recv_msg_firmware_upload(protob_io_t *iface, FirmwareUpload *msg,
                                 void *ctx,
                                 void (*data_cb)(size_t len, void *ctx),
                                 uint8_t *buffer, size_t buffer_size) {
  payload_ctx_t payload_ctx = {
      .cb = data_cb, .ctx = ctx, .buffer = buffer, .buffer_size = buffer_size};

  MSG_RECV_INIT(FirmwareUpload);
  MSG_RECV_CALLBACK(payload, read_payload, &payload_ctx);
  secbool result = MSG_RECV(FirmwareUpload);
  memcpy(msg, &msg_recv, sizeof(FirmwareUpload));
  return result;
}

#ifdef PQ_SECURE_BOOT
typedef struct {
  uint8_t *buffer;
  size_t buffer_size;
  size_t len;  // out: number of bytes decoded into buffer
} buf_ctx_t;

// Decodes a bytes field straight into a caller-provided buffer.
static bool read_into_buffer(pb_istream_t *stream, const pb_field_t *field,
                             void **arg) {
  UNUSED(field);
  buf_ctx_t *c = (buf_ctx_t *)*arg;
  if (stream->bytes_left > c->buffer_size) {
    return false;
  }
  c->len = stream->bytes_left;
  return pb_read(stream, (pb_byte_t *)c->buffer, stream->bytes_left);
}

secbool recv_msg_firmware_begin(protob_io_t *iface, FirmwareBegin *msg,
                                uint8_t *bh_buf, size_t bh_size, size_t *bh_len,
                                uint8_t *manifest_buf, size_t manifest_size,
                                size_t *manifest_len, uint8_t *mp_buf,
                                size_t mp_size, size_t *mp_len, uint8_t *ch_buf,
                                size_t ch_size, size_t *ch_len,
                                firmware_begin_nrf_t *nrf) {
  buf_ctx_t bh_ctx = {.buffer = bh_buf, .buffer_size = bh_size, .len = 0};
  buf_ctx_t manifest_ctx = {
      .buffer = manifest_buf, .buffer_size = manifest_size, .len = 0};
  buf_ctx_t mp_ctx = {.buffer = mp_buf, .buffer_size = mp_size, .len = 0};
  buf_ctx_t ch_ctx = {.buffer = ch_buf, .buffer_size = ch_size, .len = 0};
  buf_ctx_t cp_ctx = {0};
  buf_ctx_t ih_ctx = {0};

  MSG_RECV_INIT(FirmwareBegin);
  MSG_RECV_CALLBACK(boot_header, read_into_buffer, &bh_ctx);
  MSG_RECV_CALLBACK(manifest, read_into_buffer, &manifest_ctx);
  MSG_RECV_CALLBACK(manifest_proof, read_into_buffer, &mp_ctx);
  MSG_RECV_CALLBACK(bootloader_code_hash, read_into_buffer, &ch_ctx);
  if (nrf != NULL) {
    cp_ctx.buffer = nrf->co_path_buf;
    cp_ctx.buffer_size = nrf->co_path_size;
    ih_ctx.buffer = nrf->image_hash_buf;
    ih_ctx.buffer_size = nrf->image_hash_size;
    MSG_RECV_CALLBACK(nrf_co_path, read_into_buffer, &cp_ctx);
    MSG_RECV_CALLBACK(nrf_image_hash, read_into_buffer, &ih_ctx);
  }
  secbool result = MSG_RECV(FirmwareBegin);
  memcpy(msg, &msg_recv, sizeof(FirmwareBegin));
  *bh_len = bh_ctx.len;
  *manifest_len = manifest_ctx.len;
  *mp_len = mp_ctx.len;
  *ch_len = ch_ctx.len;
  if (nrf != NULL) {
    nrf->co_path_len = cp_ctx.len;
    nrf->image_hash_len = ih_ctx.len;
  }
  return result;
}

#endif

void recv_msg_unknown(protob_io_t *iface) {
  codec_flush(iface->wire, iface->msg_size, iface->buf);
  send_msg_failure(iface, FailureType_Failure_UnexpectedMessage,
                   "Unexpected message");
}

void protob_init(protob_io_t *iface, wire_iface_t *wire) {
  memset(iface, 0, sizeof(protob_io_t));
  iface->wire = wire;
}

uint32_t protob_get_iface_flag(protob_io_t *iface) {
  return iface->wire->poll_iface_id;
}

secbool protob_get_msg_header(protob_io_t *iface, uint16_t *msg_id) {
  iface->wire->read(iface->buf, iface->wire->rx_packet_size);
  return codec_parse_header(iface->buf, msg_id, &iface->msg_size);
}
