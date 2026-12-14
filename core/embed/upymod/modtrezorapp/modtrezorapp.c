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

#ifdef USE_APP_ARENA

#include <trezor_rtl.h>

#include <io/app_arena.h>
#include <io/app_header.h>
#include <io/app_root.h>

#include "py/mphal.h"
#include "py/objstr.h"
#include "py/runtime.h"

#include "../trezorobj.h"

#include "modtrezorapp-builtin.h"
#include "modtrezorapp-image.h"
#include "modtrezorapp-root.h"

/// package: trezorapp

#ifdef USE_APP_LOADING
/// def create_image(header: AnyBytes, proof: AnyBytes) -> AppImage:
///     """
///     Create a new application image from header and proof.
///     The returned handle can be used to load the rest of the
///     image content and run it.
///     """
static mp_obj_t mod_trezorapp_create_image(mp_obj_t header_obj,
                                           mp_obj_t proof_obj) {
  mp_buffer_info_t header_buf;
  mp_get_buffer_raise(header_obj, &header_buf, MP_BUFFER_READ);

  mp_buffer_info_t proof_buf;
  mp_get_buffer_raise(proof_obj, &proof_buf, MP_BUFFER_READ);

  mp_obj_AppImage_t* o =
      mp_obj_malloc(mp_obj_AppImage_t, &mod_trezorapp_AppImage_type);

  ts_t status = app_arena_create_image(
      header_buf.buf, header_buf.len, proof_buf.buf, proof_buf.len, &o->handle);

  if (ts_eq(status, TS_ENOMEM)) {
    mp_raise_type(&mp_type_AppImageMemoryError);
  } else if (ts_eq(status, TS_EBADMSG)) {
    mp_raise_type(&mp_type_AppImageVerificationError);
  } else if (ts_error(status)) {
    mp_raise_type(&mp_type_AppImageError);
  }

  return MP_OBJ_FROM_PTR(o);
}
static MP_DEFINE_CONST_FUN_OBJ_2(mod_trezorapp_create_image_obj,
                                 mod_trezorapp_create_image);
#endif  // USE_APP_LOADING

/// def create_builtin_image(
///     id: str, version: tuple[int, int, int, int]
/// ) -> AppImage | None:
///     """
///     Create a new application image from the built-in app with the given
///     id, if its version is at least `version` (major, minor, patch, build).
///     Returns None if there is no such built-in app.
///     The stack and heap of the app are allocated on the MicroPython heap
///     and released when the image is deleted.
///     """
static mp_obj_t mod_trezorapp_create_builtin_image(mp_obj_t id_obj,
                                                   mp_obj_t version_obj) {
  size_t id_len = 0;
  const char* id = mp_obj_str_get_data(id_obj, &id_len);

  mp_obj_t* version_items = NULL;
  mp_obj_get_array_fixed_n(version_obj, 4, &version_items);
  uint8_t version[4];
  for (size_t i = 0; i < 4; i++) {
    mp_int_t v = mp_obj_get_int(version_items[i]);
    if (v < 0 || v > UINT8_MAX) {
      mp_raise_ValueError(MP_ERROR_TEXT("Invalid version"));
    }
    version[i] = (uint8_t)v;
  }

  const app_descriptor_t* app =
      app_registrar_find((const uint8_t*)id, id_len, version[0], version[1],
                         version[2], version[3]);
  if (app == NULL) {
    return mp_const_none;
  }

  // The block holds the stack followed by the heap
  size_t mem_size = (size_t)app->stack_size + (size_t)app->heap_size;
  if (mem_size < app->stack_size) {
    // Overflow detected
    mp_raise_type(&mp_type_AppImageError);
  }

  if (builtin_mem_handle != APP_IMAGE_HANDLE_INVALID) {
    // The previous built-in image was not deleted yet
    mp_raise_type(&mp_type_AppImageMemoryError);
  }

  void* mem = m_new_maybe(uint8_t, mem_size);
  if (mem == NULL) {
    mp_raise_type(&mp_type_AppImageMemoryError);
  }

  mp_obj_AppImage_t* o =
      mp_obj_malloc(mp_obj_AppImage_t, &mod_trezorapp_AppImage_type);

  ts_t status = app_arena_create_builtin_image(app, mem, mem_size, &o->handle);

  if (ts_error(status)) {
    m_del(uint8_t, mem, mem_size);
    if (ts_eq(status, TS_ENOMEM)) {
      mp_raise_type(&mp_type_AppImageMemoryError);
    } else {
      mp_raise_type(&mp_type_AppImageError);
    }
  }

  builtin_mem_register(o->handle, mem, mem_size);

  return MP_OBJ_FROM_PTR(o);
}
static MP_DEFINE_CONST_FUN_OBJ_2(mod_trezorapp_create_builtin_image_obj,
                                 mod_trezorapp_create_builtin_image);

typedef struct {
  mp_obj_base_t base;
  app_image_iter_t state;
} mp_obj_AppImageIter_t;

static mp_obj_t mod_trezorapp_images_iternext(mp_obj_t self_in) {
  mp_obj_AppImageIter_t* self = MP_OBJ_TO_PTR(self_in);

  app_image_handle_t handle = APP_IMAGE_HANDLE_INVALID;
  ts_t status = app_arena_next_image(&self->state, &handle);
  if (ts_error(status)) {
    mp_raise_type(&mp_type_AppArenaError);
  }

  if (handle == APP_IMAGE_HANDLE_INVALID) {
    return MP_OBJ_STOP_ITERATION;
  }

  mp_obj_AppImage_t* o =
      mp_obj_malloc(mp_obj_AppImage_t, &mod_trezorapp_AppImage_type);
  o->handle = handle;
  return MP_OBJ_FROM_PTR(o);
}

// clang-format off
static MP_DEFINE_CONST_OBJ_TYPE(mod_trezorapp_AppImageIter_type,
  MP_QSTR_AppImageIter, MP_TYPE_FLAG_ITER_IS_ITERNEXT,
  iter, mod_trezorapp_images_iternext);
// clang-format on

/// def images() -> Iterator[AppImage]:
///     """
///     Return an iterator over all app images in the app arena.
///     """
static mp_obj_t mod_trezorapp_images(void) {
  mp_obj_AppImageIter_t* o =
      mp_obj_malloc(mp_obj_AppImageIter_t, &mod_trezorapp_AppImageIter_type);
  o->state = APP_IMAGE_ITER_INIT;
  return MP_OBJ_FROM_PTR(o);
}
static MP_DEFINE_CONST_FUN_OBJ_0(mod_trezorapp_images_obj,
                                 mod_trezorapp_images);

/// def image_by_handle(handle: int) -> AppImage:
///     """
///     Return the application image with the specified handle.
///     """
static mp_obj_t mod_trezorapp_arena_image_by_handle(mp_obj_t handle_obj) {
  app_image_handle_t handle = mp_obj_get_int(handle_obj);

  app_image_info_t info;
  ts_t status = app_image_get_info(handle, &info);
  if (ts_eq(status, TS_ENOENT)) {
    mp_raise_type(&mp_type_AppImageNotFoundError);
  } else if (ts_error(status)) {
    mp_raise_type(&mp_type_AppImageError);
  }

  mp_obj_AppImage_t* o =
      mp_obj_malloc(mp_obj_AppImage_t, &mod_trezorapp_AppImage_type);
  o->handle = handle;
  return MP_OBJ_FROM_PTR(o);
}
static MP_DEFINE_CONST_FUN_OBJ_1(mod_trezorapp_arena_image_by_handle_obj,
                                 mod_trezorapp_arena_image_by_handle);

/// def clear_event() -> None:
///     """
///     Clear the pending event on the app arena, if any.
///     """
static mp_obj_t mod_trezorapp_arena_clear_event(void) {
  ts_t status = app_arena_clear_event();
  if (ts_error(status)) {
    mp_raise_type(&mp_type_AppArenaError);
  }
  return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_0(mod_trezorapp_arena_clear_event_obj,
                                 mod_trezorapp_arena_clear_event);

/// def image_count() -> int:
///     """
///     Return the number of application images currently
///     loaded in the app arena.
///     """
static mp_obj_t mod_trezorapp_arena_image_count(void) {
  app_arena_info_t info;
  ts_t status = app_arena_get_info(&info);
  if (ts_error(status)) {
    mp_raise_type(&mp_type_AppArenaError);
  }

  return mp_obj_new_int(info.image_count);
}
static MP_DEFINE_CONST_FUN_OBJ_0(mod_trezorapp_arena_image_count_obj,
                                 mod_trezorapp_arena_image_count);

/// def mem_total() -> int:
///     """
///     Return the total memory available in the app arena.
///     """
static mp_obj_t mod_trezorapp_arena_mem_total(void) {
  app_arena_info_t info;
  ts_t status = app_arena_get_info(&info);
  if (ts_error(status)) {
    mp_raise_type(&mp_type_AppArenaError);
  }

  return mp_obj_new_int(info.total_size);
}
static MP_DEFINE_CONST_FUN_OBJ_0(mod_trezorapp_arena_mem_total_obj,
                                 mod_trezorapp_arena_mem_total);

/// def mem_free() -> int:
///     """
///     Return the free memory available in the app arena.
///     """
static mp_obj_t mod_trezorapp_arena_mem_free(void) {
  app_arena_info_t info;
  ts_t status = app_arena_get_info(&info);
  if (ts_error(status)) {
    mp_raise_type(&mp_type_AppArenaError);
  }

  return mp_obj_new_int(info.free_size);
}
static MP_DEFINE_CONST_FUN_OBJ_0(mod_trezorapp_arena_mem_free_obj,
                                 mod_trezorapp_arena_mem_free);

#ifdef USE_APP_LOADING
/// def root_update(root_packet: AnyBytes, state: AppRootState) -> None:
///     """
///     Update the root-of-trust storage with the provided root packet.
///     The root packet is verified for integrity and validity, and its
///     timestamps are checked against the minimum timestamps in `state`
///     before being stored. If the verification fails, an AppArenaError is
///     raised. If the root packet timestamps are newer, `state` is updated
///     accordingly.
///     """
static mp_obj_t mod_trezorapp_root_update(mp_obj_t root_packet_obj,
                                          mp_obj_t root_state_obj) {
  mp_buffer_info_t root_packet_buf;
  mp_get_buffer_raise(root_packet_obj, &root_packet_buf, MP_BUFFER_READ);

  if (!mp_obj_is_type(root_state_obj, &mod_trezorapp_AppRootState_type)) {
    mp_raise_TypeError(MP_ERROR_TEXT("AppRootState required"));
  }

  mp_obj_AppRootState_t* o = MP_OBJ_TO_PTR(root_state_obj);

  ts_t status =
      app_root_update(root_packet_buf.buf, root_packet_buf.len, &o->state);
  if (ts_error(status)) {
    mp_raise_type(&mp_type_AppArenaError);
  }

  return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_2(mod_trezorapp_root_update_obj,
                                 mod_trezorapp_root_update);

/// def root_is_loaded(ring: uint) -> bool:
///     """
///     Return True if a root-of-trust is present for the specified ring,
///     otherwise return False.
///     """
static mp_obj_t mod_trezorapp_root_is_loaded(mp_obj_t ring_obj) {
  mp_uint_t ring = mp_obj_get_uint(ring_obj);
  return mp_obj_new_bool(app_root_is_loaded(ring));
}
static MP_DEFINE_CONST_FUN_OBJ_1(mod_trezorapp_root_is_loaded_obj,
                                 mod_trezorapp_root_is_loaded);

/// def root_timestamp(ring: uint) -> int:
///     """
///     Return the timestamp of the root-of-trust for the specified ring.
///     """
static mp_obj_t mod_trezorapp_root_timestamp(mp_obj_t ring_obj) {
  mp_uint_t ring = mp_obj_get_uint(ring_obj);

  int64_t timestamp = 0;

  ts_t status = app_root_get_timestamp(ring, &timestamp);
  if (ts_error(status)) {
    mp_raise_type(&mp_type_AppArenaError);
  }

  return mp_obj_new_int_from_ll(timestamp);
}
static MP_DEFINE_CONST_FUN_OBJ_1(mod_trezorapp_root_timestamp_obj,
                                 mod_trezorapp_root_timestamp);

/// def app_ring_from_header(header: AnyBytes) -> uint:
///     """
///     Return the application privilege ring from the provided header.
///     """
static mp_obj_t mod_trezorapp_app_ring_from_header(mp_obj_t header_obj) {
  mp_buffer_info_t header_buf;
  mp_get_buffer_raise(header_obj, &header_buf, MP_BUFFER_READ);

  uint8_t app_ring = 0;

  ts_t status =
      app_header_get_app_ring(header_buf.buf, header_buf.len, &app_ring);

  if (ts_error(status)) {
    mp_raise_type(&mp_type_AppArenaError);
  }

  return mp_obj_new_int(app_ring);
}
static MP_DEFINE_CONST_FUN_OBJ_1(mod_trezorapp_app_ring_from_header_obj,
                                 mod_trezorapp_app_ring_from_header);
#endif  // USE_APP_LOADING

static const mp_rom_map_elem_t mod_module_trezorapp_globals_table[] = {
    {MP_ROM_QSTR(MP_QSTR___name__), MP_ROM_QSTR(MP_QSTR_trezorapp)},
    {MP_ROM_QSTR(MP_QSTR_AppImage), MP_ROM_PTR(&mod_trezorapp_AppImage_type)},
    {MP_ROM_QSTR(MP_QSTR_AppRootState),
     MP_ROM_PTR(&mod_trezorapp_AppRootState_type)},
    {MP_ROM_QSTR(MP_QSTR_AppError), MP_ROM_PTR(&mp_type_AppError)},
    {MP_ROM_QSTR(MP_QSTR_AppImageError), MP_ROM_PTR(&mp_type_AppImageError)},
    {MP_ROM_QSTR(MP_QSTR_AppImageNotFoundError),
     MP_ROM_PTR(&mp_type_AppImageNotFoundError)},
    {MP_ROM_QSTR(MP_QSTR_AppImageMemoryError),
     MP_ROM_PTR(&mp_type_AppImageMemoryError)},
    {MP_ROM_QSTR(MP_QSTR_AppImageVerificationError),
     MP_ROM_PTR(&mp_type_AppImageVerificationError)},
    {MP_ROM_QSTR(MP_QSTR_AppArenaError), MP_ROM_PTR(&mp_type_AppArenaError)},
#ifdef USE_APP_LOADING
    {MP_ROM_QSTR(MP_QSTR_create_image),
     MP_ROM_PTR(&mod_trezorapp_create_image_obj)},
#endif
    {MP_ROM_QSTR(MP_QSTR_create_builtin_image),
     MP_ROM_PTR(&mod_trezorapp_create_builtin_image_obj)},
    {MP_ROM_QSTR(MP_QSTR_images), MP_ROM_PTR(&mod_trezorapp_images_obj)},
    {MP_ROM_QSTR(MP_QSTR_image_count),
     MP_ROM_PTR(&mod_trezorapp_arena_image_count_obj)},
    {MP_ROM_QSTR(MP_QSTR_image_by_handle),
     MP_ROM_PTR(&mod_trezorapp_arena_image_by_handle_obj)},
    {MP_ROM_QSTR(MP_QSTR_clear_event),
     MP_ROM_PTR(&mod_trezorapp_arena_clear_event_obj)},
    {MP_ROM_QSTR(MP_QSTR_mem_total),
     MP_ROM_PTR(&mod_trezorapp_arena_mem_total_obj)},
    {MP_ROM_QSTR(MP_QSTR_mem_free),
     MP_ROM_PTR(&mod_trezorapp_arena_mem_free_obj)},
#ifdef USE_APP_LOADING
    {MP_ROM_QSTR(MP_QSTR_root_update),
     MP_ROM_PTR(&mod_trezorapp_root_update_obj)},
    {MP_ROM_QSTR(MP_QSTR_root_is_loaded),
     MP_ROM_PTR(&mod_trezorapp_root_is_loaded_obj)},
    {MP_ROM_QSTR(MP_QSTR_root_timestamp),
     MP_ROM_PTR(&mod_trezorapp_root_timestamp_obj)},
    {MP_ROM_QSTR(MP_QSTR_app_ring_from_header),
     MP_ROM_PTR(&mod_trezorapp_app_ring_from_header_obj)},
#endif
};
static MP_DEFINE_CONST_DICT(mp_module_trezorapp_globals,
                            mod_module_trezorapp_globals_table);

const mp_obj_module_t mp_module_trezorapp = {
    .base = {&mp_type_module},
    .globals = (mp_obj_dict_t*)&mp_module_trezorapp_globals,
};

MP_REGISTER_MODULE(MP_QSTR_trezorapp, mp_module_trezorapp);

#endif  // USE_APP_ARENA
