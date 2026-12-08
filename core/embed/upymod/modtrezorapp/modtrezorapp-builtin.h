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

// Memory block of a built-in app image.
//
// A built-in app's stack and heap live on the MicroPython heap, but the
// kernel uses them for as long as the arena entry exists, and that outlives
// every `AppImage` object: Python keeps only the image handle between
// `ExtAppLoad` and the app's run. The block is therefore owned here, keyed by
// the image handle and kept alive through a GC root pointer, from a
// successful `create_builtin_image()` until `AppImage.delete()`.
//
// One slot is enough: the arena holds at most one image at a time
// (`APP_ARENA_MAX_IMAGES`), and refuses a second one before the block is
// registered.

// Looks up a built-in app by id and minimal version; implemented in Rust
// Returns NULL if there is no such app.
const app_descriptor_t *app_registrar_find(const uint8_t *id, size_t id_len,
                                           uint8_t major, uint8_t minor,
                                           uint8_t patch, uint8_t build);

// The block; a GC root so that it stays allocated without a Python reference
MP_REGISTER_ROOT_POINTER(void *trezorapp_builtin_mem);

// Image the block belongs to, `APP_IMAGE_HANDLE_INVALID` if the slot is free
static app_image_handle_t builtin_mem_handle = APP_IMAGE_HANDLE_INVALID;
// Size of the block in bytes
static size_t builtin_mem_size = 0;

// Registers `mem` of `size` bytes as the block of image `handle`.
// The slot must be free.
static void builtin_mem_register(app_image_handle_t handle, void *mem,
                                 size_t size) {
  MP_STATE_VM(trezorapp_builtin_mem) = mem;
  builtin_mem_handle = handle;
  builtin_mem_size = size;
}

// Wipes and frees the block of image `handle`, if there is one.
// Only to be called once the arena no longer uses the block.
static void builtin_mem_release(app_image_handle_t handle) {
  if (builtin_mem_handle != handle || handle == APP_IMAGE_HANDLE_INVALID) {
    return;
  }

  void *mem = MP_STATE_VM(trezorapp_builtin_mem);
  size_t size = builtin_mem_size;

  MP_STATE_VM(trezorapp_builtin_mem) = NULL;
  builtin_mem_handle = APP_IMAGE_HANDLE_INVALID;
  builtin_mem_size = 0;

  if (mem != NULL) {
    memset(mem, 0, size);
    m_del(uint8_t, mem, size);
  }
}
