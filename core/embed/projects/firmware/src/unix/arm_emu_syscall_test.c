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

// Unit tests of the ARM emulator's syscall handler (arm_emu_syscall.c), run
// from the io crate's src/arm_emu_tests.rs. They call the handler directly
// with arguments in guest memory, as a guest's `svc` would.

#include <trezor_rtl.h>

#include <io/display.h>
#include <io/gfx_bitblt.h>
#include <sys/applet.h>
#include <sys/armguest.h>
#include <sys/armguest_layout.h>
#include <sys/bootutils.h>
#include <sys/syscall_numbers.h>
#include <sys/systask.h>

#ifdef USE_IPC
#include <sys/ipc.h>
#endif

#include <stdlib.h>

// Shown by `reboot_and_wipe()`, which the tests never call. The firmware has
// it with FANCY_FATAL_ERROR, whose Rust UI the io tests do not link.
void show_wipe_info(const bootutils_wipe_info_t* info) { UNUSED(info); }

#define PAGE_SIZE 0x1000u
// A writable data page and a read-only code page
#define GUEST_RW 0x30000000u
#define GUEST_RO 0x10000000u

static applet_t g_applet;

typedef struct {
  armguest_t* g;
  // Host memory of GUEST_RW
  uint8_t* rw;
} guest_t;

// A guest of the coreapp (`unlimited`) or of an extapp
static bool guest_create(guest_t* t, bool unlimited) {
  systask_scheduler_init(NULL);
#ifdef USE_IPC
  ipc_init();
#endif
  applet_privileges_t privileges = {
      .unlimited_syscalls = unlimited ? sectrue : secfalse,
  };
  applet_init(&g_applet, &privileges, NULL);

  t->g = armguest_create(&g_applet);
  if (t->g == NULL) {
    return false;
  }
  t->rw = armguest_map(t->g, GUEST_RW, PAGE_SIZE, true);
  if (t->rw == NULL || armguest_map(t->g, GUEST_RO, PAGE_SIZE, false) == NULL) {
    armguest_destroy(t->g);
    return false;
  }
  return true;
}

// Whether the handler served the syscall (false: it terminates the guest)
static bool served(guest_t* t, uint32_t number, uint32_t a0, uint32_t a1,
                   uint32_t a2, uint32_t a3, uint32_t a4, uint32_t* r0) {
  uint32_t args[6] = {a0, a1, a2, a3, a4, 0};
  bool ok = arm_syscall_handler(t->g, number, args);
  if (r0 != NULL) {
    *r0 = args[0];
  }
  return ok;
}

// --------------------------------------------------------------------------
// Syscalls an extapp may make
// --------------------------------------------------------------------------

bool arm_emu_syscall_test_extapp_limited(void) {
  guest_t t;
  if (!guest_create(&t, false)) {
    return false;
  }
  // As `syscall_handler_limited()` on the device
  bool ok = served(&t, SYSCALL_SYSTICK_MS, 0, 0, 0, 0, 0, NULL) &&
            !served(&t, SYSCALL_STORAGE_HAS, 0, 0, 0, 0, 0, NULL);
  armguest_destroy(t.g);
  return ok;
}

bool arm_emu_syscall_test_exit_error_null(void) {
  guest_t t;
  if (!guest_create(&t, false)) {
    return false;
  }
  // A NULL title with a length; a valid call would end the task
  bool ok = !served(&t, SYSCALL_SYSTEM_EXIT_ERROR, 0, 5, 0, 0, 0, NULL);
  armguest_destroy(t.g);
  return ok;
}

bool arm_emu_syscall_test_sysevents_poll_read_only(void) {
  guest_t t;
  if (!guest_create(&t, false)) {
    return false;
  }
  // `signalled` must be writable
  bool ok =
      !served(&t, SYSCALL_SYSEVENTS_POLL, GUEST_RW, GUEST_RO, 0, 0, 0, NULL);
  armguest_destroy(t.g);
  return ok;
}

#ifdef USE_DBG_CONSOLE
bool arm_emu_syscall_test_syslog_chunk(void) {
  guest_t t;
  if (!guest_create(&t, false)) {
    return false;
  }
  memcpy(t.rw, "hello", 5);
  bool ok =
      served(&t, SYSCALL_SYSLOG_WRITE_CHUNK, GUEST_RW, 5, 0, 0, 0, NULL) &&
      // NULL text with a length
      !served(&t, SYSCALL_SYSLOG_WRITE_CHUNK, 0, 5, 0, 0, 0, NULL) &&
      // Text past the end of guest memory
      !served(&t, SYSCALL_SYSLOG_WRITE_CHUNK, GUEST_RW + PAGE_SIZE - 2, 5, 0, 0,
              0, NULL);
  armguest_destroy(t.g);
  return ok;
}
#endif

#ifdef USE_IPC
bool arm_emu_syscall_test_ipc_send_null(void) {
  guest_t t;
  if (!guest_create(&t, false)) {
    return false;
  }
  // NULL data: only with a zero size, as on the device
  bool ok = served(&t, SYSCALL_IPC_SEND, 0, 1, 2, 0, 0, NULL) &&
            !served(&t, SYSCALL_IPC_SEND, 0, 1, 2, 0, 4, NULL);
  armguest_destroy(t.g);
  return ok;
}

bool arm_emu_syscall_test_ipc_register_out_of_guest(void) {
  guest_t t;
  if (!guest_create(&t, false)) {
    return false;
  }
  bool ok =
      // Past the end of guest memory, or read-only
      !served(&t, SYSCALL_IPC_REGISTER, 0, GUEST_RW + PAGE_SIZE - 64, 128, 0, 0,
              NULL) &&
      !served(&t, SYSCALL_IPC_REGISTER, 0, GUEST_RO, 128, 0, 0, NULL);
  armguest_destroy(t.g);
  return ok;
}

bool arm_emu_syscall_test_ipc_try_receive_read_only(void) {
  guest_t t;
  if (!guest_create(&t, false)) {
    return false;
  }
  uint32_t r0 = 1;
  // The message is written back: it must be writable
  bool ok = served(&t, SYSCALL_IPC_TRY_RECEIVE, GUEST_RW, 0, 0, 0, 0, &r0) &&
            r0 == 0 &&
            !served(&t, SYSCALL_IPC_TRY_RECEIVE, GUEST_RO, 0, 0, 0, 0, NULL);
  armguest_destroy(t.g);
  return ok;
}

bool arm_emu_syscall_test_ipc_free_message_token(void) {
  guest_t t;
  if (!guest_create(&t, false)) {
    return false;
  }
  g_ipc_message_t* msg = (g_ipc_message_t*)t.rw;
  *msg = (g_ipc_message_t){.data = 0x50000000, .size = 16};
  // As on the device, the data pointer is only a token: one outside guest
  // memory frees nothing, but the message itself must be readable
  bool ok = served(&t, SYSCALL_IPC_FREE_MESSAGE, GUEST_RW, 0, 0, 0, 0, NULL) &&
            !served(&t, SYSCALL_IPC_FREE_MESSAGE, GUEST_RW + PAGE_SIZE - 4, 0,
                    0, 0, 0, NULL);
  armguest_destroy(t.g);
  return ok;
}
#endif

// --------------------------------------------------------------------------
// DMA2D (the coreapp)
// --------------------------------------------------------------------------

#define BB_ADDR GUEST_RW
#define DST_ADDR (GUEST_RW + 0x100)
#define SRC_ADDR (GUEST_RW + 0x200)

// Fills `width` pixels at `dst_x` of a one-row RGBA8888 bitmap 4 bytes wide
static bool dma2d_fill(guest_t* t, uint16_t dst_x, uint16_t width,
                       uint32_t* r0) {
  g_bitblt_t* bb = (g_bitblt_t*)t->rw;
  *bb = (g_bitblt_t){
      .dst_row = DST_ADDR,
      .dst_stride = 4,
      .dst_x = dst_x,
      .height = 1,
      .width = width,
      .src_fg = 0xFFFFFFFF,
      .src_alpha = 255,
  };
  return served(t, SYSCALL_DMA2D_RGBA8888_FILL, BB_ADDR, 0, 0, 0, 0, r0);
}

bool arm_emu_syscall_test_dma2d_dst_span(void) {
  guest_t t;
  if (!guest_create(&t, true)) {
    return false;
  }
  uint32_t* dst = (uint32_t*)(t.rw + (DST_ADDR - GUEST_RW));
  uint32_t fits = 0, past = 1;
  // Only 4 bytes are checked by stride * height: the pixel at x = 1 lies
  // past them, as on the device it is refused
  bool ok = dma2d_fill(&t, 0, 1, &fits) && fits && dst[0] == 0xFFFFFFFF &&
            dma2d_fill(&t, 1, 1, &past) && !past && dst[1] == 0;
  armguest_destroy(t.g);
  return ok;
}

// Copies one RGBA8888 pixel from `src_x` of a source 4 bytes wide
static bool dma2d_copy(guest_t* t, uint16_t src_x, uint8_t downscale,
                       uint32_t* r0) {
  g_bitblt_t* bb = (g_bitblt_t*)t->rw;
  *bb = (g_bitblt_t){
      .dst_row = DST_ADDR,
      .dst_stride = 4,
      .height = 1,
      .width = 1,
      .src_row = SRC_ADDR,
      .src_stride = 4,
      .src_x = src_x,
      .src_downscale = downscale,
  };
  return served(t, SYSCALL_DMA2D_RGBA8888_COPY_RGBA8888, BB_ADDR, 0, 0, 0, 0,
                r0);
}

bool arm_emu_syscall_test_dma2d_src_span(void) {
  guest_t t;
  if (!guest_create(&t, true)) {
    return false;
  }
  uint32_t fits = 0, past = 1, downscaled = 1;
  bool ok = dma2d_copy(&t, 0, 0, &fits) && fits &&
            dma2d_copy(&t, 1, 0, &past) && !past &&
            // The device's DMA2D refuses downscaling
            dma2d_copy(&t, 0, 1, &downscaled) && !downscaled;
  armguest_destroy(t.g);
  return ok;
}

// --------------------------------------------------------------------------
// Other syscalls of the coreapp
// --------------------------------------------------------------------------

bool arm_emu_syscall_test_storage_set_null(void) {
  guest_t t;
  if (!guest_create(&t, true)) {
    return false;
  }
  // NULL value: only with a zero length, as on the device. Storage is not
  // initialized, so `storage_set()` itself does nothing.
  bool ok = served(&t, SYSCALL_STORAGE_SET, 0x0101, 0, 0, 0, 0, NULL) &&
            !served(&t, SYSCALL_STORAGE_SET, 0x0101, 0, 4, 0, 0, NULL);
  armguest_destroy(t.g);
  return ok;
}

bool arm_emu_syscall_test_firmware_hash_start_null(void) {
  guest_t t;
  if (!guest_create(&t, true)) {
    return false;
  }
  // NULL challenge: only with a zero length, as on the device
  bool ok = served(&t, SYSCALL_FIRMWARE_HASH_START, 0, 0, 0, 0, 0, NULL) &&
            !served(&t, SYSCALL_FIRMWARE_HASH_START, 0, 16, 0, 0, 0, NULL);
  armguest_destroy(t.g);
  return ok;
}

bool arm_emu_syscall_test_storage_setup_callback(void) {
  guest_t t;
  if (!guest_create(&t, true)) {
    return false;
  }
  // As on the device, the PIN progress callback must be code: a valid one
  // would set storage up, which these tests do not
  bool ok = !served(&t, SYSCALL_STORAGE_SETUP, GUEST_RW | 1, 0, 0, 0, 0, NULL);
  armguest_destroy(t.g);
  return ok;
}

bool arm_emu_syscall_test_boot_image_check(void) {
  guest_t t;
  if (!guest_create(&t, true)) {
    return false;
  }
  g_boot_image_t* img = (g_boot_image_t*)t.rw;
  *img = (g_boot_image_t){
      .image_ptr = GUEST_RW + 0x100,
      .image_size = 16,
  };
  uint32_t r0 = 1;
  // The emulator has no bootloader that would need an update
  bool ok =
      served(&t, SYSCALL_BOOT_IMAGE_CHECK, GUEST_RW, 0, 0, 0, 0, &r0) && !r0;
  armguest_destroy(t.g);
  return ok;
}

// --------------------------------------------------------------------------
// Display (the coreapp)
// --------------------------------------------------------------------------

// Pixel `x` of row `y` in the emulator's framebuffer
static uint32_t* pixel(int x, int y) {
  display_fb_info_t fb;
  if (!display_get_frame_buffer(&fb)) {
    return NULL;
  }
  return (uint32_t*)((uint8_t*)fb.ptr + fb.stride * y) + x;
}

// A coreapp guest and the display, without a window (as `emu.py -h`)
static bool display_guest_create(guest_t* t) {
  setenv("SDL_VIDEODRIVER", "dummy", 1);
  return display_init(DISPLAY_RESET_CONTENT) && guest_create(t, true);
}

// Fills `height` rows from `y`, one pixel wide
static bool display_fill_rows(guest_t* t, uint16_t y, uint16_t height) {
  g_bitblt_t* bb = (g_bitblt_t*)t->rw;
  *bb = (g_bitblt_t){
      .dst_y = y,
      .height = height,
      .width = 1,
      .src_fg = 0xFFFFFFFF,
      .src_alpha = 255,
  };
  return served(t, SYSCALL_DISPLAY_FILL, BB_ADDR, 0, 0, 0, 0, NULL);
}

bool arm_emu_syscall_test_display_fill_off_screen(void) {
  guest_t t;
  if (!display_guest_create(&t)) {
    return false;
  }
  uint32_t* last = pixel(0, DISPLAY_RESY - 1);
  bool ok = last != NULL;
  if (ok) {
    *last = 0;
    // As on the device, a fill reaching past the screen is skipped
    ok = display_fill_rows(&t, DISPLAY_RESY - 1, 2) && *last == 0 &&
         display_fill_rows(&t, DISPLAY_RESY - 1, 1) && *last != 0;
  }
  armguest_destroy(t.g);
  return ok;
}

// Copies one RGB565 pixel from `src_x` of a source 2 bytes wide
static bool display_copy(guest_t* t, uint16_t src_x) {
  g_bitblt_t* bb = (g_bitblt_t*)t->rw;
  *bb = (g_bitblt_t){
      .dst_y = DISPLAY_RESY - 2,
      .height = 1,
      .width = 1,
      .src_row = SRC_ADDR,
      .src_stride = 2,
      .src_x = src_x,
  };
  return served(t, SYSCALL_DISPLAY_COPY_RGB565, BB_ADDR, 0, 0, 0, 0, NULL);
}

bool arm_emu_syscall_test_display_copy_src_span(void) {
  guest_t t;
  if (!display_guest_create(&t)) {
    return false;
  }
  memset(t.rw + (SRC_ADDR - GUEST_RW), 0xFF, 4);
  uint32_t* dst = pixel(0, DISPLAY_RESY - 2);
  bool ok = dst != NULL;
  if (ok) {
    *dst = 0;
    // Only `src_stride * height` bytes of the source are checked: the pixel
    // at x = 1 lies past them, and the copy is skipped as on the device
    ok = display_copy(&t, 1) && *dst == 0 && display_copy(&t, 0) && *dst != 0;
  }
  armguest_destroy(t.g);
  return ok;
}

#if FRAMEBUFFER
bool arm_emu_syscall_test_display_fb_pages(void) {
  guest_t t;
  if (!display_guest_create(&t)) {
    return false;
  }
  g_fb_info_t* gfb = (g_fb_info_t*)t.rw;
  uint32_t r0 = 0;
  // The guest gets the framebuffer's pages, and with them no host memory
  // before it: the device's MPU gives the coreapp only its framebuffer
  bool ok =
      served(&t, SYSCALL_DISPLAY_GET_FB_INFO, GUEST_RW, 0, 0, 0, 0, &r0) &&
      r0 && gfb->ptr != 0 && gfb->ptr % PAGE_SIZE == 0 &&
      armguest_g2h(t.g, gfb->ptr, gfb->size, true) != NULL &&
      armguest_g2h(t.g, gfb->ptr - 1, 1, false) == NULL;
  armguest_destroy(t.g);
  return ok;
}
#endif
