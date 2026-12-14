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

#include <sec/image_hash_conf.h>
#include <sys/flash.h>
#include <sys/flash_utils.h>
#include <sys/sysevent.h>
#include <sys/systick.h>

#include "protob/protob.h"
#include "wf_image_upload.h"

#ifdef DEBUGLINK
#include "debuglink.h"
#endif

#include "workflow.h"

#define MESSAGE_RX_TIMEOUT 10000

#define FIRMWARE_UPLOAD_CHUNK_RETRY_COUNT 2

// Staging buffer for the chunk in flight; see wf_image_upload.h.
#ifndef TREZOR_EMULATOR
__attribute__((section(".buf")))
#endif
uint32_t chunk_buffer[IMAGE_CHUNK_SIZE / 4];

// Transport-level state of an in-progress upload. Everything here is
// image-type-agnostic; type-specific state lives in the handler.
typedef struct {
  uint32_t image_total;
  uint32_t remaining;  // remaining bytes to upload
  uint32_t block;      // index of currently processed block
  // Bytes the buffer must hold for the chunk to be complete, i.e. the whole
  // block. Every request is derived from it: the block, or - once the block-0
  // header prefetch has landed - the part of it not yet in the buffer.
  uint32_t chunk_expected;
  uint32_t erase_offset;  // offset of flash memory to erase
  int32_t chunk_retry;    // retry counter
  size_t read_offset;     // offset of the next read data in the chunk buffer
  uint32_t chunk_size;    // size of already received chunk data
  bool headers_parsed;  // true once the first chunk's headers are validated and
                        // confirmed
  // Digest of the header as on_headers validated it. Block 0 is checked
  // against it before it is written: its hash in the image covers only the
  // code, so a retried block 0 could otherwise carry different headers than the
  // ones that were validated and confirmed.
  uint8_t headers_digest[IMAGE_HASH_DIGEST_LENGTH];
  uint32_t headers_len;
  bool wireless_transport;          // whether the transport is over BLE
  image_upload_handler_t *handler;  // active image-type handler
} upload_engine_t;

static void upload_data_received(size_t len, void *ctx) {
  upload_engine_t *e = (upload_engine_t *)ctx;

  e->chunk_size += len;
  // update loader only after the update is confirmed
  if (e->headers_parsed) {
    e->handler->ui->progress(
        (int)(1000ULL * (e->block * IMAGE_CHUNK_SIZE + e->chunk_size) /
              e->image_total),
        e->wireless_transport);
  }
}

static void write_image_data(const flash_area_t *area, uint32_t offset,
                             const uint32_t *data, uint32_t size,
                             uint32_t *erase_offset) {
  const uint32_t *src = data;
  uint32_t bytes_remaining = size;
  uint32_t write_offset = offset;

  while (bytes_remaining > 0) {
    // erase flash before writing
    uint32_t bytes_erased = 0;

    if (write_offset >= *erase_offset) {
      // erase the next flash section
      ensure(flash_area_erase_partial(area, *erase_offset, &bytes_erased),
             NULL);
      *erase_offset += bytes_erased;
    } else {
      // some erased space left from the previous round => use it
      bytes_erased = *erase_offset - write_offset;
    }

    // write the received data
    uint32_t bytes_to_write = MIN(bytes_erased, bytes_remaining);
    ensure(flash_unlock_write(), NULL);
    ensure(flash_area_write_data(area, write_offset, src, bytes_to_write),
           NULL);
    ensure(flash_lock_write(), NULL);

    write_offset += bytes_to_write;
    src += bytes_to_write / sizeof(uint32_t);

    bytes_remaining -= bytes_to_write;
  }
}

// Digest of the first `len` bytes of chunk_buffer.
static void image_prefix_digest(uint32_t len,
                                uint8_t digest[IMAGE_HASH_DIGEST_LENGTH]) {
  IMAGE_HASH_CTX ctx;
  IMAGE_HASH_INIT(&ctx);
  IMAGE_HASH_UPDATE(&ctx, (const uint8_t *)chunk_buffer, len);
  IMAGE_HASH_FINAL(&ctx, digest);
}

static upload_status_t process_upload_chunk(protob_io_t *iface,
                                            image_upload_handler_t *handler,
                                            upload_engine_t *e) {
  FirmwareUpload msg;

  const secbool r =
      recv_msg_firmware_upload(iface, &msg, e, upload_data_received,
                               &((uint8_t *)chunk_buffer)[e->read_offset],
                               sizeof(chunk_buffer) - e->read_offset);

  if (sectrue != r || e->chunk_size != e->chunk_expected) {
    send_msg_failure(iface, FailureType_Failure_ProcessError,
                     "Invalid chunk size");
    return UPLOAD_ERR_INVALID_CHUNK_SIZE;
  }

  if (e->block == 0) {
    if (!e->headers_parsed) {
      // first block and headers are not yet parsed -> let the handler validate
      // all headers, signatures, versions and run user confirmation / policy
      size_t validated_len = 0;
      upload_status_t s =
          handler->on_headers(handler, iface, (const uint8_t *)chunk_buffer,
                              e->chunk_size, e->image_total, &validated_len);
      if (s != UPLOAD_OK) {
        // handler has already sent the failure / abort message
        return s;
      }

      e->headers_parsed = true;

      // How much of block 0 the header prefetch already delivered
      const uint32_t prefetched = e->chunk_size;

      if (validated_len > prefetched) {
        // A handler may only pin bytes it was actually given.
        send_msg_failure(iface, FailureType_Failure_ProcessError,
                         "Invalid firmware header");
        return UPLOAD_ERR_INVALID_IMAGE_HEADER;
      }
      e->headers_len = validated_len;
      image_prefix_digest(e->headers_len, e->headers_digest);

      uint32_t chunk_limit =
          (e->remaining > IMAGE_CHUNK_SIZE) ? IMAGE_CHUNK_SIZE : e->remaining;
      // The buffer is complete only once the whole block is in it.
      e->chunk_expected = chunk_limit;

      if (chunk_limit > prefetched) {
        // request the rest of the first block
        e->read_offset = prefetched;
        if (sectrue !=
            send_msg_request_firmware(iface, e->read_offset,
                                      e->chunk_expected - e->read_offset)) {
          return UPLOAD_ERR_COMMUNICATION;
        }
        return UPLOAD_IN_PROGRESS;
      }

      // The prefetch already delivered the whole image
      e->read_offset = 0;
    } else {
      // first block with the headers parsed -> the first chunk is now complete
      e->read_offset = 0;
    }
  }

  // should not happen, but double-check
  if (flash_area_get_address(
          handler->target_area,
          handler->target_offset + e->block * IMAGE_CHUNK_SIZE,
          e->chunk_size) == NULL) {
    send_msg_failure(iface, FailureType_Failure_ProcessError,
                     "Firmware too big");
    return UPLOAD_ERR_FIRMWARE_TOO_BIG;
  }

  if (e->block == 0) {
    uint8_t digest[IMAGE_HASH_DIGEST_LENGTH];
    image_prefix_digest(e->headers_len, digest);
    if (memcmp(digest, e->headers_digest, sizeof(digest)) != 0) {
      // Not a transfer error the retry could fix: the host sent different
      // headers. Abort.
      send_msg_failure(iface, FailureType_Failure_ProcessError,
                       "Firmware headers changed");
      return UPLOAD_ERR_INVALID_IMAGE_HEADER;
    }
  }

  // type-specific per-chunk integrity verification
  upload_status_t cs = handler->on_chunk(
      handler, iface, e->block, (const uint8_t *)chunk_buffer, e->chunk_size);

  if (cs == UPLOAD_ERR_INVALID_CHUNK_HASH) {
    if (e->chunk_retry > 0) {
      --e->chunk_retry;

      // clear chunk buffer
      memset((uint8_t *)&chunk_buffer, 0xFF, IMAGE_CHUNK_SIZE);
      e->chunk_size = 0;
      // Re-fetch the whole block from its start, not just the part that was
      // outstanding: from offset 0 anything less would give on_chunk a
      // truncated block.
      e->read_offset = 0;

      if (sectrue != send_msg_request_firmware(iface,
                                               e->block * IMAGE_CHUNK_SIZE,
                                               e->chunk_expected)) {
        return UPLOAD_ERR_COMMUNICATION;
      }
      return UPLOAD_IN_PROGRESS;
    }

    send_msg_failure(iface, FailureType_Failure_ProcessError,
                     "Invalid chunk hash");
    return UPLOAD_ERR_INVALID_CHUNK_HASH;
  } else if (cs != UPLOAD_OK) {
    // handler has already sent its own failure message
    return cs;
  }

  ensure((e->chunk_size % FLASH_BLOCK_SIZE == 0) * sectrue, NULL);

  write_image_data(handler->target_area,
                   handler->target_offset + e->block * IMAGE_CHUNK_SIZE,
                   chunk_buffer, e->chunk_size, &e->erase_offset);

  e->remaining -= e->chunk_size;

  if (e->remaining > 0) {
    // request the next block
    e->block++;
    e->chunk_retry = FIRMWARE_UPLOAD_CHUNK_RETRY_COUNT;
    e->chunk_expected =
        (e->remaining > IMAGE_CHUNK_SIZE) ? IMAGE_CHUNK_SIZE : e->remaining;

    // clear chunk buffer
    e->chunk_size = 0;
    memset((uint8_t *)&chunk_buffer, 0xFF, IMAGE_CHUNK_SIZE);
    if (sectrue != send_msg_request_firmware(iface, e->block * IMAGE_CHUNK_SIZE,
                                             e->chunk_expected)) {
      return UPLOAD_ERR_COMMUNICATION;
    }
    return UPLOAD_IN_PROGRESS;
  }

  // the whole image is written -> erase the rest (unused part) of the area
  uint32_t bytes_erased = 0;
  do {
    ensure(flash_area_erase_partial(handler->target_area, e->erase_offset,
                                    &bytes_erased),
           NULL);
    e->erase_offset += bytes_erased;
  } while (bytes_erased > 0);

  upload_status_t fs = handler->on_finish(handler, iface);
  if (fs != UPLOAD_OK) {
    // handler has already sent its own failure message
    return fs;
  }
  send_msg_success(iface, NULL);

  return UPLOAD_OK;
}

workflow_result_t run_image_upload(protob_io_t *iface,
                                   image_upload_handler_t *handler,
                                   uint32_t image_size) {
  if ((image_size < IMAGE_INIT_CHUNK_SIZE) ||
      ((image_size % FLASH_BLOCK_SIZE) != 0) ||
      (image_size > handler->max_size)) {
    send_msg_failure(iface, FailureType_Failure_ProcessError,
                     "Wrong firmware size");
    return WF_ERROR;
  }

  upload_engine_t e = {
      .image_total = image_size,
      .remaining = image_size,
      // The size check above guarantees a full init chunk is available.
      .chunk_expected = IMAGE_INIT_CHUNK_SIZE,
      // Start erasing at the base offset so an already-written prefix is
      // preserved.
      .erase_offset = handler->target_offset,
      .chunk_retry = FIRMWARE_UPLOAD_CHUNK_RETRY_COUNT,
      .wireless_transport = iface->wire->wireless,
      .handler = handler,
  };

  // clear chunk buffer
  memset((uint8_t *)&chunk_buffer, 0xFF, IMAGE_CHUNK_SIZE);

  // request the headers of the new image
  if (sectrue != send_msg_request_firmware(iface, 0, e.chunk_expected)) {
    handler->ui->fail(UPLOAD_ERR_COMMUNICATION);
    return WF_ERROR;
  }

  uint32_t msg_deadline = ticks_timeout(MESSAGE_RX_TIMEOUT);

  while (true) {
    sysevents_t awaited = {0};
    sysevents_t signalled = {0};

    const uint32_t wire_flag = 1 << protob_get_iface_flag(iface);

    awaited.read_ready = wire_flag;
#ifdef DEBUGLINK
    awaited.read_ready |= 1 << SYSHANDLE_USB_DEBUG;
#endif

    sysevents_poll(&awaited, &signalled, ticks_timeout(100));

#ifdef DEBUGLINK
    // keep the debuglink responsive while the host uploads
    if (signalled.read_ready & (1 << SYSHANDLE_USB_DEBUG)) {
      debuglink_process();
    }
#endif

    if ((signalled.read_ready & wire_flag) == 0) {
      if (ticks_expired(msg_deadline)) {
        // timeout
        handler->ui->fail(UPLOAD_ERR_COMMUNICATION);
        return WF_ERROR;
      }
      continue;
    }

    uint16_t msg_id = 0;

    if (sectrue != protob_get_msg_header(iface, &msg_id)) {
      // invalid header -> discard
      return WF_ERROR;
    }
    const upload_status_t s = process_upload_chunk(iface, handler, &e);

    msg_deadline = ticks_timeout(MESSAGE_RX_TIMEOUT);

    switch (s) {
      case UPLOAD_OK:
        // last chunk received
        handler->ui->success(e.wireless_transport);
        return handler->success_result;

      case UPLOAD_IN_PROGRESS:
        // wait for the next chunk
        break;

      case UPLOAD_ERR_USER_ABORT:
        return WF_CANCELLED;

      default:
        // the handler decides which failure screen to show (and may not
        // return, e.g. for a locked-bootloader restriction)
        handler->ui->fail(s);
        return WF_ERROR;
    }
  }
}
