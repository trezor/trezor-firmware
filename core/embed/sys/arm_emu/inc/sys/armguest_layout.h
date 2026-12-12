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

#pragma once

// Guest layouts (32-bit pointers and `size_t`, 1-byte enums) of the kernel
// structs ARM guests (see sys/armguest.h) exchange with the kernel. The ARM
// emulator accesses guest memory through these mirrors; the ARM firmware
// build behind it checks them against its own layouts
// (arm_emu/armguest_layout_check.c). Only fixed-size types, so the host lays
// them out alike.

#include <trezor_types.h>

#include <io/gfx_color.h>
#include <sys/systask.h>

#ifdef USE_APP_LOADING
#include <io/app_arena.h>
#endif

typedef uint32_t g_ptr_t;
typedef uint32_t g_size_t;

// `log_source_t`
typedef struct {
  g_ptr_t name;
  g_size_t name_len;
} g_log_source_t;
_Static_assert(sizeof(g_log_source_t) == 8, "guest log_source_t");

// `ipc_message_t`
typedef struct {
  systask_id_t remote;
  uint16_t service;
  uint16_t message_id;
  g_ptr_t data;
  g_size_t size;
} g_ipc_message_t;
_Static_assert(sizeof(g_ipc_message_t) == 16, "guest ipc_message_t");

// `boot_image_t`
typedef struct {
  g_ptr_t image_ptr;
  g_size_t image_size;
#ifndef USE_BOOT_UCB
  uint8_t hash_00[32];
  uint8_t hash_FF[32];
#endif
} g_boot_image_t;

// `display_fb_info_t`
typedef struct {
  g_ptr_t ptr;
  g_size_t size;
  g_size_t stride;
} g_fb_info_t;
_Static_assert(sizeof(g_fb_info_t) == 12, "guest display_fb_info_t");

// `gfx_bitblt_t`
typedef struct {
  g_ptr_t dst_row;
  uint16_t dst_stride;
  uint16_t dst_x;
  uint16_t dst_y;
  uint16_t height;
  uint16_t width;
  g_ptr_t src_row;
  uint16_t src_stride;
  uint16_t src_x;
  uint16_t src_y;
  gfx_color_t src_fg;
  gfx_color_t src_bg;
  uint8_t src_alpha;
  uint8_t src_downscale;
} g_bitblt_t;
_Static_assert(sizeof(g_bitblt_t) == (sizeof(gfx_color_t) == 4 ? 40 : 32),
               "guest gfx_bitblt_t");

// `systask_postmortem_t`
typedef struct {
  uint8_t reason;
  bool privileged;
  uint8_t padding[2];
  // The union of `systask_postmortem_t`, laid out alike on both sides
  uint8_t info[192];
} g_pminfo_t;
_Static_assert(sizeof(g_pminfo_t) == 196, "guest systask_postmortem_t");

#ifdef USE_APP_LOADING

// `app_image_info_t`
typedef struct {
  bool ready;
  bool running;
  char id[APP_HEADER_MAX_ID_LEN];
  char name[APP_HEADER_MAX_NAME_LEN];
  char vendor[APP_HEADER_MAX_VENDOR_LEN];
  uint32_t version;
  uint8_t ring;
  systask_id_t task_id;
  g_size_t code_size;
  g_size_t data_size;
  g_size_t chunk_size;
  sha256_digest_t fingerprint;
  char curves[APP_HEADER_CURVES_MAX_LEN];
  char paths[APP_HEADER_PATHS_MAX_LEN];
} g_app_image_info_t;
_Static_assert(sizeof(g_app_image_info_t) == 472, "guest app_image_info_t");

// `app_args_t`
typedef struct {
  g_ptr_t applet_main;
  g_ptr_t heap_ptr;
  g_size_t heap_size;
  g_size_t ipc_buffer_size;
  bool high_trust;
} g_app_args_t;
_Static_assert(sizeof(g_app_args_t) == 20, "guest app_args_t");

#endif  // USE_APP_LOADING
