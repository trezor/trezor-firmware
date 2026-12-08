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

#include <trezor_model.h>
#include <trezor_rtl.h>

#include <rtl/sizedefs.h>

#include <io/app_arena.h>
#include <io/app_header.h>
#include <io/app_root.h>
#include <sys/applet.h>
#include <sys/sysevent_source.h>

#include <sha2.h>

#ifdef USE_TRUSTZONE
#include <sys/trustzone.h>
#endif

#include <stdlib.h>

#include "app_loader.h"

// Maximum number of application images that can be loaded in the arena
// at the same time. If more images are needed, this can be increased
// but the implementation of area memory management needs to be revisited.
#define APP_ARENA_MAX_IMAGES 1

// TLS for event handling
typedef struct {
  bool event_pending;
} app_arena_tls_t;

// Information about a loaded application image in the arena
typedef struct {
  // Handle of the loaded image
  app_image_handle_t handle;

  // Contains a copy of the image header or builtin app descriptor
  uint8_t header_copy[APP_HEADER_MAX_SIZE];

  // Points to the built-in app's descriptor in header_copy, or is NULL
  // if the image is not built in.
  const app_descriptor_t* descriptor;

  // Set if image was fully loaded and verified
  bool ready;
  // Copy of the ready flag (FIH)
  bool ready_fih;

  // Set if image is currently running
  bool running;

  // Reserved memory for the application
  void* mem_ptr;
  // Reserved memory size
  size_t mem_size;

#ifdef USE_APP_LOADING
  // Points to the external app's verified header in header_copy, or is NULL
  // if there is no verified external app header.
  const app_header_t* header;

  // Number of bytes of the image loaded into the reserved memory
  // (the rest of the reserved memory is used for rwdata)
  size_t written_bytes;
  // Hash of the next chunk
  sha256_digest_t chunk_hash;
  // App fingerprint (hash of the image header)
  sha256_digest_t fingerprint;
#endif  // USE_APP_LOADING

  // Applet associated with the application
  applet_t applet;

} app_arena_entry_t;

#define IS_BUILTIN_APP(entry) ((entry)->descriptor != NULL)
#define IS_EXTERNAL_APP(entry) ((entry)->header != NULL)

typedef struct {
  // Indicates whether the arena is initialized
  bool initialized;

#ifdef USE_APP_LOADING
  // Base pointer to the arena memory
  uint8_t* mem_ptr;
  // Total size of the arena memory
  size_t mem_size;
  // Amount of arena memory currently used by loaded images
  size_t mem_used;
#endif  // USE_APP_LOADING

  // TLS for event handling
  app_arena_tls_t tls[SYSTASK_MAX_TASKS];
  // Set if a systask associated with any loaded image has been killed
  bool task_killed;

  // Next handle value to assign for a new image.
  // Handles are never reused, so this is just incremented for each new image.
  app_image_handle_t next_handle;

  // Slots for loaded images
  app_arena_entry_t images[APP_ARENA_MAX_IMAGES];

} app_arena_t;

static app_arena_t g_app_arena = {
    .initialized = false,
};

static const syshandle_vmt_t g_app_arena_handle_vmt;

ts_t app_arena_init(void) {
  app_arena_t* arena = &g_app_arena;

  if (arena->initialized) {
    return TS_OK;
  }

  TSH_DECLARE;

  memset(arena, 0, sizeof(app_arena_t));

  arena->next_handle = APP_IMAGE_HANDLE_INVALID + 1;

#ifdef USE_APP_LOADING

#ifdef TREZOR_EMULATOR
  arena->mem_size = 64 * 1024 * 1024;
  arena->mem_ptr = malloc(arena->mem_size);
  TSH_CHECK(arena->mem_ptr != NULL, TS_ENOMEM);
#else
  arena->mem_size = APP_ARENA_RAM_SIZE;
  arena->mem_ptr = (uint8_t*)APP_ARENA_RAM_START;
  TSH_CHECK(arena->mem_ptr != NULL, TS_ENOMEM);

#ifdef USE_TRUSTZONE
  // Allow unprivileged access to app arena memory
  tz_set_sram_unpriv(APP_ARENA_RAM_START, APP_ARENA_RAM_SIZE, true);
#endif

#endif

  ts_t status = app_root_init();
  TSH_CHECK_OK(status);

#endif  // USE_APP_LOADING

  bool ok =
      syshandle_register(SYSHANDLE_APP_ARENA, &g_app_arena_handle_vmt, arena);
  TSH_CHECK(ok, TS_EINVAL);

  arena->initialized = true;

cleanup:
  TSH_RETURN;
}

ts_t app_arena_get_info(app_arena_info_t* info) {
  TSH_DECLARE;

  app_arena_t* arena = &g_app_arena;

  TSH_CHECK(arena->initialized, TS_ENOINIT);
  TSH_CHECK_ARG(info != NULL);

  memset(info, 0, sizeof(*info));

  size_t image_count = 0;
  for (size_t i = 0; i < ARRAY_LENGTH(arena->images); i++) {
    if (arena->images[i].handle != APP_IMAGE_HANDLE_INVALID) {
      image_count++;
    }
  }

#ifdef USE_APP_LOADING
  info->total_size = arena->mem_size;
  info->free_size = arena->mem_size - arena->mem_used;
#endif  // USE_APP_LOADING

  info->image_count = image_count;

cleanup:
  TSH_RETURN;
}

ts_t app_arena_next_image(size_t* state, app_image_handle_t* handle) {
  TSH_DECLARE;

  app_arena_t* arena = &g_app_arena;

  TSH_CHECK_ARG(state != NULL);
  TSH_CHECK_ARG(handle != NULL);

  *handle = APP_IMAGE_HANDLE_INVALID;

  TSH_CHECK(arena->initialized, TS_ENOINIT);

  size_t idx = *state;

  // Find the next valid image
  while (idx < ARRAY_LENGTH(arena->images)) {
    app_arena_entry_t* entry = &arena->images[idx++];
    if (entry->handle != APP_IMAGE_HANDLE_INVALID) {
      *handle = entry->handle;
      break;
    }
  }

  *state = idx;

cleanup:
  TSH_RETURN;
}

static app_arena_entry_t* app_arena_find_empty_entry(app_arena_t* arena) {
  for (size_t i = 0; i < ARRAY_LENGTH(arena->images); i++) {
    if (arena->images[i].handle == APP_IMAGE_HANDLE_INVALID) {
      return &arena->images[i];
    }
  }
  return NULL;
}

#ifdef USE_APP_LOADING
ts_t app_arena_create_image(const void* header, size_t header_size,
                            const sha256_digest_t* proof, size_t proof_size,
                            app_image_handle_t* handle) {
  TSH_DECLARE;
  ts_t status;

  app_arena_t* arena = &g_app_arena;

  TSH_CHECK(arena->initialized, TS_ENOINIT);
  TSH_CHECK_ARG(header != NULL);
  TSH_CHECK_ARG(header_size <= APP_HEADER_MAX_SIZE);
  TSH_CHECK_ARG(handle != NULL);
  TSH_CHECK_ARG(proof != NULL || proof_size == 0);
  TSH_CHECK_ARG(IS_ALIGNED(proof_size, sizeof(sha256_digest_t)));

  *handle = APP_IMAGE_HANDLE_INVALID;

  TSH_CHECK(arena->mem_used < arena->mem_size, TS_ENOMEM);

  app_arena_entry_t* entry = app_arena_find_empty_entry(arena);
  TSH_CHECK(entry != NULL, TS_ENOMEM);

  memset(entry, 0, sizeof(*entry));

  memcpy(entry->header_copy, header, header_size);
  entry->header = app_header_verify(entry->header_copy, header_size);
  TSH_CHECK(entry->header != NULL, TS_EBADMSG);
  entry->chunk_hash = entry->header->chunk_hash;

  // Calculate header hash
  sha256_digest_t fingerprint;
  SHA256_CTX ctx;
  sha256_Init(&ctx);
  sha256_Update(&ctx, entry->header_copy, entry->header->header_size);
  sha256_Final(&ctx, (uint8_t*)&fingerprint);

  entry->fingerprint = fingerprint;

  // Verify the signature of the header
  secbool signature_valid = secfalse;
  status = app_header_verify_signature(entry->header, proof, proof_size,
                                       &signature_valid);
  TSH_CHECK_OK(status);
  TSH_CHECK(signature_valid == sectrue, TS_EBADMSG);

  secbool volatile signature_valid_fih = signature_valid;  // FIH
  TSH_CHECK(signature_valid_fih == sectrue, TS_EBADMSG);   // FIH

  // Allocate memory, for simplicity, we allow only using the whole arena.
  entry->mem_ptr = arena->mem_ptr + arena->mem_used;
  entry->mem_size = arena->mem_size - arena->mem_used;
  arena->mem_used += entry->mem_size;
  // Assign a new handle and mark the entry as loading
  entry->handle = arena->next_handle++;
  entry->ready = entry->ready_fih = false;
  entry->running = false;

  *handle = entry->handle;

cleanup:
  TSH_RETURN;
}
#endif  // USE_APP_LOADING

ts_t app_arena_create_builtin_image(const app_descriptor_t* app, void* mem_ptr,
                                    size_t mem_size,
                                    app_image_handle_t* handle) {
  TSH_DECLARE;

  app_arena_t* arena = &g_app_arena;

  TSH_CHECK(arena->initialized, TS_ENOINIT);
  TSH_CHECK_ARG(app != NULL);

  TSH_CHECK_ARG(mem_ptr != NULL);

  app_arena_entry_t* entry = app_arena_find_empty_entry(arena);
  TSH_CHECK(entry != NULL, TS_ENOMEM);

  memset(entry, 0, sizeof(*entry));

  memcpy(entry->header_copy, app, sizeof(*app));
  entry->descriptor = (const app_descriptor_t*)entry->header_copy;

  entry->mem_ptr = mem_ptr;
  entry->mem_size = mem_size;

  // Assign a new handle and mark the entry as ready
  entry->handle = arena->next_handle++;
  entry->ready = entry->ready_fih = true;
  entry->running = false;

  *handle = entry->handle;

cleanup:
  TSH_RETURN;
}

#ifdef USE_APP_LOADING
static void app_arena_configure_mpu(const app_arena_entry_t* entry) {
#ifndef TREZOR_EMULATOR
  applet_layout_t layout = {
      .data1 = {.start = (uintptr_t)entry->mem_ptr, .size = entry->mem_size},
  };
  mpu_set_active_applet(&layout, false);
#endif
}
#endif

static void app_arena_restore_mpu(void) {
#ifndef TREZOR_EMULATOR
  systask_set_mpu(systask_active());
#endif
}

static app_arena_entry_t* find_image_by_handle(app_image_handle_t handle) {
  app_arena_t* arena = &g_app_arena;

  if (!arena->initialized || handle == APP_IMAGE_HANDLE_INVALID) {
    return NULL;
  }

  for (size_t i = 0; i < ARRAY_LENGTH(arena->images); i++) {
    app_arena_entry_t* entry = &arena->images[i];
    if (entry->handle == handle) {
      return entry;
    }
  }

  return NULL;
}

ts_t app_image_get_info(app_image_handle_t handle, app_image_info_t* info) {
  TSH_DECLARE;

  app_arena_t* arena = &g_app_arena;

  TSH_CHECK(arena->initialized, TS_ENOINIT);
  TSH_CHECK_ARG(info != NULL);

  app_arena_entry_t* entry = find_image_by_handle(handle);
  TSH_CHECK(entry != NULL, TS_ENOENT);

  memset(info, 0, sizeof(*info));

  info->ready = entry->ready;
  info->running = entry->running;

#ifdef USE_APP_LOADING
  if (IS_EXTERNAL_APP(entry)) {
    info->code_size = entry->header->code_size;
    info->data_size = entry->header->data_size;
    info->chunk_size = entry->header->chunk_size;
    info->version = entry->header->version;
    info->fingerprint = entry->fingerprint;
    info->ring = entry->header->app_ring;
    memcpy(info->id, entry->header->id, sizeof(info->id));
    memcpy(info->name, entry->header->app_name, sizeof(info->name));
    memcpy(info->vendor, entry->header->vendor_name, sizeof(info->vendor));
    memcpy(info->curves, entry->header->curves, sizeof(info->curves));
    memcpy(info->paths, entry->header->paths, sizeof(info->paths));
  } else
#endif  // USE_APP_LOADING
    if (IS_BUILTIN_APP(entry)) {
      info->version = entry->descriptor->version;
      info->ring = entry->descriptor->app_ring;
      memcpy(info->id, entry->descriptor->id, sizeof(info->id));
      memcpy(info->name, entry->descriptor->app_name, sizeof(info->name));
      memcpy(info->vendor, entry->descriptor->vendor_name,
             sizeof(info->vendor));
      memcpy(info->curves, entry->descriptor->curves, sizeof(info->curves));
      memcpy(info->paths, entry->descriptor->paths, sizeof(info->paths));
    }

  if (entry->running) {
    info->task_id = systask_id(&entry->applet.task);
  }

cleanup:
  TSH_RETURN;
}

ts_t app_image_delete(app_image_handle_t handle) {
  TSH_DECLARE;
  ts_t status;

  app_arena_t* arena = &g_app_arena;

  TSH_CHECK(arena->initialized, TS_ENOINIT);

  app_arena_entry_t* entry = find_image_by_handle(handle);
  TSH_CHECK(entry != NULL, TS_ENOENT);

  status = app_image_stop(handle);
  TSH_CHECK_OK(status);

#ifdef USE_APP_LOADING
  if (IS_EXTERNAL_APP(entry)) {
    // Free the allocated memory
    arena->mem_used -= entry->mem_size;
  }
#endif  // USE_APP_LOADING

  // Invalidate the entry
  memset(entry, 0, sizeof(*entry));

cleanup:
  TSH_RETURN;
}

#ifdef USE_APP_LOADING
ts_t app_image_write_chunk(app_image_handle_t handle, const void* data,
                           size_t size, const sha256_digest_t* hash) {
  TSH_DECLARE;
  ts_t status;

  app_arena_t* arena = &g_app_arena;

  TSH_CHECK(arena->initialized, TS_ENOINIT);
  TSH_CHECK_ARG(data != NULL);
  TSH_CHECK_ARG(size > 0);
  TSH_CHECK_ARG(hash != NULL);

  app_arena_entry_t* entry = find_image_by_handle(handle);
  TSH_CHECK(entry != NULL, TS_ENOENT);

  // Do not allow writing to an image that is already marked as ready
  TSH_CHECK(!entry->ready, TS_EINVAL);
  TSH_CHECK(!entry->ready_fih, TS_EINVAL);

  // Check that the new data fits in the reserved memory and does
  // not exceed the code size specified in the header
  TSH_CHECK(entry->written_bytes + size >= entry->written_bytes, TS_ENOMEM);
  TSH_CHECK(entry->written_bytes + size <= entry->mem_size, TS_ENOMEM);
  TSH_CHECK(entry->written_bytes + size <= entry->header->code_size,
            TS_EBADMSG);

  // Calculate chunk hash
  sha256_digest_t digest;
  SHA256_CTX ctx;
  sha256_Init(&ctx);
  sha256_Update(&ctx, (const uint8_t*)hash, sizeof(*hash));
  sha256_Update(&ctx, data, size);
  sha256_Final(&ctx, (uint8_t*)&digest);

  // Compare the calculated hash with the expected one
  volatile int cmp1 = memcmp(&digest, &entry->chunk_hash, sizeof(digest));
  TSH_CHECK(cmp1 == 0, TS_EBADMSG);
  // FIH
  volatile int cmp2 =
      memcmp(&entry->chunk_hash, &digest, sizeof(entry->chunk_hash));
  TSH_CHECK(cmp2 == 0, TS_EBADMSG);

  entry->chunk_hash = *hash;

  const uint8_t* src = data;
  const uint8_t* src_end = src + size;
  uint8_t* dst = (uint8_t*)entry->mem_ptr + entry->written_bytes;

  while (src < src_end) {
    uint8_t temp[256];

    size_t bytes_to_copy = MIN((size_t)(src_end - src), sizeof(temp));

    // We are copying data between two memory areas that are not
    // accessible at the same time due to MPU restrictions.
    memcpy(temp, src, bytes_to_copy);
    app_arena_configure_mpu(entry);
    memcpy(dst, temp, bytes_to_copy);
    app_arena_restore_mpu();

    src += bytes_to_copy;
    dst += bytes_to_copy;
  }

  entry->written_bytes += size;

  if (entry->written_bytes == entry->header->code_size) {
    // All data has been written, verify the payload integrity
    app_arena_configure_mpu(entry);
    status = app_loader_verify_payload(entry->header, entry->mem_ptr,
                                       entry->written_bytes);
    app_arena_restore_mpu();
    TSH_CHECK_OK(status);

    entry->ready = entry->ready_fih = true;
  }

cleanup:
  TSH_RETURN;
}
#endif  // USE_APP_LOADING

ts_t app_image_run(app_image_handle_t handle, systask_id_t* task_id) {
  TSH_DECLARE;
  ts_t status;

  app_arena_t* arena = &g_app_arena;

  TSH_CHECK(arena->initialized, TS_ENOINIT);
  TSH_CHECK_ARG(task_id != NULL);
  *task_id = 0;

  app_arena_entry_t* entry = find_image_by_handle(handle);
  TSH_CHECK(entry != NULL, TS_ENOENT);

  // Check that the image is ready to be run
  TSH_CHECK(entry->ready, TS_EINVAL);
  TSH_CHECK(entry->ready_fih, TS_EINVAL);

  if (entry->running) {
    *task_id = entry->applet.task.id;
  } else {
    applet_unload(&entry->applet);

#ifdef USE_APP_LOADING
    if (IS_EXTERNAL_APP(entry)) {
      void* code = entry->mem_ptr;
      void* data = (uint8_t*)entry->mem_ptr + entry->written_bytes;
      size_t data_size = entry->mem_size - entry->written_bytes;

      app_arena_configure_mpu(entry);

      status = app_loader_prepare_applet(entry->header, code, data, data_size,
                                         &entry->applet);
      TSH_CHECK_OK(status);
    } else
#endif  // USE_APP_LOADING
      if (IS_BUILTIN_APP(entry)) {
        status = app_loader_prepare_builtin_applet(
            entry->descriptor, entry->mem_ptr, entry->mem_size, &entry->applet);
        TSH_CHECK_OK(status);

      } else {
        TSH_RAISE(TS_EINVAL);
      }

    entry->running = true;
    applet_run(&entry->applet);

    *task_id = entry->applet.task.id;
  }

cleanup:
  app_arena_restore_mpu();
  TSH_RETURN;
}

ts_t app_image_stop(app_image_handle_t handle) {
  TSH_DECLARE;

  app_arena_t* arena = &g_app_arena;

  TSH_CHECK(arena->initialized, TS_ENOINIT);

  app_arena_entry_t* entry = find_image_by_handle(handle);
  TSH_CHECK(entry != NULL, TS_ENOENT);

  applet_unload(&entry->applet);
  memset(&entry->applet, 0, sizeof(entry->applet));
  entry->running = false;

cleanup:
  TSH_RETURN;
}

ts_t app_image_get_pminfo(app_image_handle_t handle,
                          systask_postmortem_t* pminfo) {
  TSH_DECLARE;

  app_arena_t* arena = &g_app_arena;

  TSH_CHECK(arena->initialized, TS_ENOINIT);
  TSH_CHECK_ARG(pminfo != NULL);

  app_arena_entry_t* entry = find_image_by_handle(handle);
  TSH_CHECK(entry != NULL, TS_ENOENT);

  *pminfo = entry->applet.task.pminfo;

cleanup:
  TSH_RETURN;
}

ts_t app_arena_clear_event(void) {
  TSH_DECLARE;

  app_arena_t* arena = &g_app_arena;

  TSH_CHECK(arena->initialized, TS_ENOINIT);

  systask_id_t task_id = systask_id(systask_active());
  arena->tls[task_id].event_pending = false;

cleanup:
  TSH_RETURN;
}

// ---- app_arena event handling ----

static void on_task_created(void* context, systask_id_t task_id) {
  app_arena_t* arena = (app_arena_t*)context;

  if (!arena->initialized) {
    return;
  }

  // Just clear the TLS for the new task
  memset(&arena->tls[task_id], 0, sizeof(arena->tls[task_id]));
}

static void on_task_killed(void* context, systask_id_t task_id) {
  app_arena_t* arena = (app_arena_t*)context;

  if (!arena->initialized) {
    return;
  }

  for (size_t i = 0; i < ARRAY_LENGTH(arena->images); i++) {
    app_arena_entry_t* entry = &arena->images[i];
    if (entry->running && entry->applet.task.id == task_id) {
      entry->running = false;
      arena->task_killed = true;
      break;
    }
  }
}

static void on_event_poll(void* context, bool read_awaited,
                          bool write_awaited) {
  app_arena_t* arena = (app_arena_t*)context;

  UNUSED(write_awaited);

  if (read_awaited) {
    syshandle_signal_read_ready(SYSHANDLE_APP_ARENA, &arena->task_killed);
    arena->task_killed = false;
  }
}

static bool on_check_read_ready(void* context, systask_id_t task_id,
                                void* param) {
  app_arena_t* arena = (app_arena_t*)context;

  bool task_killed = *(bool*)param;
  if (task_killed) {
    arena->tls[task_id].event_pending = true;
  }

  return arena->tls[task_id].event_pending;
}

static const syshandle_vmt_t g_app_arena_handle_vmt = {
    .task_created = on_task_created,
    .task_killed = on_task_killed,
    .check_read_ready = on_check_read_ready,
    .check_write_ready = NULL,
    .poll = on_event_poll,
};

#endif  // KERNEL_MODE
