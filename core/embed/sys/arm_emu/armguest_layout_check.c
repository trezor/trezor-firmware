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

// Compiled into the ARM firmware whose coreapp the ARM emulator runs: fails
// its build when a kernel struct no longer matches the emulator's mirror of
// it (sys/armguest_layout.h).

#include <trezor_rtl.h>

#include <io/gfx_bitblt.h>
#include <sec/boot_image.h>
#include <sys/armguest_layout.h>
#include <sys/logging.h>
#include <sys/systask.h>

#ifdef FRAMEBUFFER
#include <io/display.h>
#endif
#ifdef USE_IPC
#include <sys/ipc.h>
#endif

#define SAME_SIZE(g, t) \
  _Static_assert(sizeof(g) == sizeof(t), #g " does not match " #t)

// Same offset and size of field `f`
#define SAME_FIELD(g, t, f)                                    \
  _Static_assert(offsetof(g, f) == offsetof(t, f) &&           \
                     sizeof(((g*)0)->f) == sizeof(((t*)0)->f), \
                 #g "." #f " does not match " #t)

SAME_SIZE(g_log_source_t, log_source_t);
SAME_FIELD(g_log_source_t, log_source_t, name);
SAME_FIELD(g_log_source_t, log_source_t, name_len);

#ifdef USE_IPC
SAME_SIZE(g_ipc_message_t, ipc_message_t);
SAME_FIELD(g_ipc_message_t, ipc_message_t, remote);
SAME_FIELD(g_ipc_message_t, ipc_message_t, service);
SAME_FIELD(g_ipc_message_t, ipc_message_t, message_id);
SAME_FIELD(g_ipc_message_t, ipc_message_t, data);
SAME_FIELD(g_ipc_message_t, ipc_message_t, size);
#endif

SAME_SIZE(g_boot_image_t, boot_image_t);
SAME_FIELD(g_boot_image_t, boot_image_t, image_ptr);
SAME_FIELD(g_boot_image_t, boot_image_t, image_size);
#ifndef USE_BOOT_UCB
SAME_FIELD(g_boot_image_t, boot_image_t, hash_00);
SAME_FIELD(g_boot_image_t, boot_image_t, hash_FF);
#endif

#ifdef FRAMEBUFFER
SAME_SIZE(g_fb_info_t, display_fb_info_t);
SAME_FIELD(g_fb_info_t, display_fb_info_t, ptr);
SAME_FIELD(g_fb_info_t, display_fb_info_t, size);
SAME_FIELD(g_fb_info_t, display_fb_info_t, stride);
#endif

SAME_SIZE(g_bitblt_t, gfx_bitblt_t);
SAME_FIELD(g_bitblt_t, gfx_bitblt_t, dst_row);
SAME_FIELD(g_bitblt_t, gfx_bitblt_t, dst_stride);
SAME_FIELD(g_bitblt_t, gfx_bitblt_t, dst_x);
SAME_FIELD(g_bitblt_t, gfx_bitblt_t, dst_y);
SAME_FIELD(g_bitblt_t, gfx_bitblt_t, height);
SAME_FIELD(g_bitblt_t, gfx_bitblt_t, width);
SAME_FIELD(g_bitblt_t, gfx_bitblt_t, src_row);
SAME_FIELD(g_bitblt_t, gfx_bitblt_t, src_stride);
SAME_FIELD(g_bitblt_t, gfx_bitblt_t, src_x);
SAME_FIELD(g_bitblt_t, gfx_bitblt_t, src_y);
SAME_FIELD(g_bitblt_t, gfx_bitblt_t, src_fg);
SAME_FIELD(g_bitblt_t, gfx_bitblt_t, src_bg);
SAME_FIELD(g_bitblt_t, gfx_bitblt_t, src_alpha);
SAME_FIELD(g_bitblt_t, gfx_bitblt_t, src_downscale);

SAME_SIZE(g_pminfo_t, systask_postmortem_t);
SAME_FIELD(g_pminfo_t, systask_postmortem_t, reason);
SAME_FIELD(g_pminfo_t, systask_postmortem_t, privileged);
// `info` is the union
_Static_assert(offsetof(g_pminfo_t, info) ==
                   offsetof(systask_postmortem_t, exit),
               "g_pminfo_t.info does not match systask_postmortem_t");

#ifdef USE_APP_LOADING
SAME_SIZE(g_app_image_info_t, app_image_info_t);
SAME_FIELD(g_app_image_info_t, app_image_info_t, ready);
SAME_FIELD(g_app_image_info_t, app_image_info_t, running);
SAME_FIELD(g_app_image_info_t, app_image_info_t, id);
SAME_FIELD(g_app_image_info_t, app_image_info_t, name);
SAME_FIELD(g_app_image_info_t, app_image_info_t, vendor);
SAME_FIELD(g_app_image_info_t, app_image_info_t, version);
SAME_FIELD(g_app_image_info_t, app_image_info_t, ring);
SAME_FIELD(g_app_image_info_t, app_image_info_t, task_id);
SAME_FIELD(g_app_image_info_t, app_image_info_t, code_size);
SAME_FIELD(g_app_image_info_t, app_image_info_t, data_size);
SAME_FIELD(g_app_image_info_t, app_image_info_t, chunk_size);
SAME_FIELD(g_app_image_info_t, app_image_info_t, fingerprint);
SAME_FIELD(g_app_image_info_t, app_image_info_t, curves);
SAME_FIELD(g_app_image_info_t, app_image_info_t, paths);

SAME_SIZE(g_app_args_t, app_args_t);
SAME_FIELD(g_app_args_t, app_args_t, applet_main);
SAME_FIELD(g_app_args_t, app_args_t, heap_ptr);
SAME_FIELD(g_app_args_t, app_args_t, heap_size);
SAME_FIELD(g_app_args_t, app_args_t, ipc_buffer_size);
SAME_FIELD(g_app_args_t, app_args_t, high_trust);
#endif
