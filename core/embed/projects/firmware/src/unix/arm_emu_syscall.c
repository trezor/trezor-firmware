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

// Kernel side of the ARM emulator: serves the syscalls of ARM guests (the
// coreapp and extapps, see sys/armguest.h) with the emulator's drivers.
//
// It mirrors sys/syscall/stm32/syscall_dispatch.c and its verifiers. The guest
// is a 32-bit ARM build with short enums, so every struct with a pointer, a
// `size_t` or an enum is read and written through a `g_*` mirror of its guest
// layout (sys/armguest_layout.h, checked by the ARM firmware build), and
// every guest pointer is translated and bounds-checked with
// `armguest_g2h()`. Returning false terminates the guest, as an access
// violation does on hardware.

#include <trezor_rtl.h>

#include <io/display.h>
#include <io/display_utils.h>
#include <io/gfx_bitblt.h>
#include <io/notify.h>
#include <io/translations.h>
#include <io/usb.h>
#include <sec/boot_image.h>
#include <sec/fwutils.h>
#include <sec/rng_strong.h>
#include <sec/storage.h>
#include <sec/unit_properties.h>
#include <sys/armguest.h>
#include <sys/armguest_layout.h>
#include <sys/bootutils.h>
#include <sys/rng.h>
#include <sys/syscall_numbers.h>
#include <sys/sysevent.h>
#include <sys/systask.h>
#include <sys/systick.h>

#ifdef USE_DBG_CONSOLE
#include <sys/dbg_console.h>
#include <sys/logging.h>
#endif
#ifdef USE_IPC
#include <sys/ipc.h>
#endif
#ifdef USE_APP_LOADING
#include <io/app_arena.h>
#include <io/app_root.h>
#endif
#ifdef USE_SECRET
#include <sec/secret.h>
#endif
#ifdef USE_SECRET_KEYS
#include <sec/secret_keys.h>
#endif
#ifdef USE_MCU_ATTESTATION
#include <sec/mcu_attestation.h>
#endif
#ifdef USE_TELEMETRY
#include <sec/telemetry.h>
#endif
#ifdef USE_BLE
#include <io/ble.h>
#endif
#ifdef USE_NRF
#include <io/nrf.h>
#endif
#ifdef USE_NFC
#include <io/nfc.h>
#endif
#ifdef USE_BUTTON
#include <io/button.h>
#endif
#ifdef USE_HAPTIC
#include <io/haptic.h>
#endif
#ifdef USE_HW_JPEG_DECODER
#include <io/jpegdec.h>
#endif
#ifdef USE_OPTIGA
#include <sec/optiga.h>
#endif
#ifdef USE_POWER_MANAGER
#include <io/power_manager.h>
#endif
#ifdef USE_RGB_LED
#include <io/rgb_led.h>
#endif
#ifdef USE_SD_CARD
#include <io/sdcard.h>
#endif
#ifdef USE_TOUCH
#include <io/touch.h>
#endif
#ifdef USE_TROPIC
#include <sec/tropic.h>
#endif

// --------------------------------------------------------------------------
// Helpers
// --------------------------------------------------------------------------

// Guest memory the syscall reads or writes, or NULL if it is not accessible
#define IN(addr, size) armguest_g2h(g, (addr), (size), false)
#define OUT(addr, size) armguest_g2h(g, (addr), (size), true)

// Terminates the guest unless `cond` holds
#define CHECK(cond) \
  do {              \
    if (!(cond)) {  \
      return false; \
    }               \
  } while (0)

// Optional guest memory, checked as on the device: terminates the guest unless
// it is accessible or allowed to be NULL. A NULL guest pointer stays NULL.
// - IN_OPT/OUT_OPT: NULL only with a zero size (`probe_*_access_opt()`)
// - IN_OPT_CONST_SIZE/OUT_OPT_CONST_SIZE: NULL with any size
//   (`probe_*_access_opt_const_size()`)
#define GUEST_OPT(addr, size, write, null_any_size)           \
  ({                                                          \
    uint32_t opt_addr = (addr);                               \
    size_t opt_size = (size);                                 \
    void* opt_ptr = NULL;                                     \
    if (opt_addr != 0) {                                      \
      opt_ptr = armguest_g2h(g, opt_addr, opt_size, (write)); \
      CHECK(opt_ptr != NULL);                                 \
    } else {                                                  \
      CHECK((null_any_size) || opt_size == 0);                \
    }                                                         \
    opt_ptr;                                                  \
  })
#define IN_OPT(addr, size) GUEST_OPT(addr, size, false, false)
#define OUT_OPT(addr, size) GUEST_OPT(addr, size, true, false)
#define IN_OPT_CONST_SIZE(addr, size) GUEST_OPT(addr, size, false, true)
#define OUT_OPT_CONST_SIZE(addr, size) GUEST_OPT(addr, size, true, true)

// Translates a guest bitblt; `dst`/`src` say which buffers it accesses
static bool bitblt_from_guest(armguest_t* g, uint32_t addr, bool dst, bool src,
                              gfx_bitblt_t* bb) {
  const g_bitblt_t* gb = IN(addr, sizeof(*gb));
  CHECK(gb != NULL);
  *bb = (gfx_bitblt_t){
      .dst_stride = gb->dst_stride,
      .dst_x = gb->dst_x,
      .dst_y = gb->dst_y,
      .height = gb->height,
      .width = gb->width,
      .src_stride = gb->src_stride,
      .src_x = gb->src_x,
      .src_y = gb->src_y,
      .src_fg = gb->src_fg,
      .src_bg = gb->src_bg,
      .src_alpha = gb->src_alpha,
      .src_downscale = gb->src_downscale,
  };
  if (dst) {
    bb->dst_row = OUT(gb->dst_row, (size_t)gb->dst_stride * gb->height);
    CHECK(bb->dst_row != NULL);
  }
  if (src) {
    bb->src_row = (void*)IN(gb->src_row, (size_t)gb->src_stride * gb->height);
    CHECK(bb->src_row != NULL);
  }
  return true;
}

// Whether a display bitblt fits the screen. The device's display drivers skip
// one that does not; the emulator's do not check it.
static bool display_bitblt_fits(const gfx_bitblt_t* bb) {
  return bb->dst_x + bb->width <= DISPLAY_RESX &&
         bb->dst_y + bb->height <= DISPLAY_RESY;
}

// Whether a DMA2D bitblt passes the checks of the device's DMA2D driver. It
// returns false for one that does not, and the guest draws it in software.
// - `src_bits` is 0 for a fill
// - only RGBA8888_COPY_RGBA8888 reads `src_downscale`; the DMA2D refuses it
static bool dma2d_bitblt_fits(const gfx_bitblt_t* bb, size_t dst_bits,
                              size_t src_bits) {
  return gfx_bitblt_check_dst_x(bb, dst_bits) &&
         (src_bits == 0 || gfx_bitblt_check_src_x(bb, src_bits)) &&
         bb->src_downscale == 0;
}

// Writes a host `size_t` to a guest `size_t`
static bool put_size(armguest_t* g, uint32_t addr, size_t value) {
  g_size_t* out = OUT(addr, sizeof(*out));
  CHECK(out != NULL);
  *out = (g_size_t)value;
  return true;
}

#ifdef USE_APP_LOADING
static void pminfo_to_guest(const systask_postmortem_t* pminfo,
                            g_pminfo_t* out) {
  out->reason = (uint8_t)pminfo->reason;
  out->privileged = pminfo->privileged;
  _Static_assert(sizeof(out->info) ==
                     sizeof(*pminfo) - offsetof(systask_postmortem_t, exit),
                 "systask_postmortem_t union");
  memcpy(out->info, &pminfo->exit, sizeof(out->info));
}
#endif

// The coreapp's PIN progress callback (see `storage_setup()`)
static armguest_t* g_storage_guest;
static uint32_t g_storage_callback;

static secbool storage_callback(uint32_t wait, uint32_t progress,
                                enum storage_ui_message_t message) {
  // Called on the guest's stack below its interrupted syscall, as
  // `systask_invoke_callback()` does on hardware
  armguest_t* g = g_storage_guest;
  uint32_t sp = (armguest_sp(g) - 64) & ~7u;
  return armguest_call(g, g_storage_callback, sp, wait, progress, message);
}

// Syscalls of applets without the `unlimited_syscalls` privilege
// (`syscall_handler_limited()` in syscall_dispatch.c)
static bool syscall_is_allowed(const applet_t* applet, uint32_t number) {
  if (applet->privileges.unlimited_syscalls == sectrue) {
    return true;
  }
  switch (number) {
    case SYSCALL_SYSTEM_EXIT:
    case SYSCALL_SYSTEM_EXIT_ERROR:
    case SYSCALL_SYSTEM_EXIT_FATAL:
    case SYSCALL_SYSTICK_MS:
    case SYSCALL_SYSEVENTS_POLL:
#ifdef USE_DBG_CONSOLE
    case SYSCALL_SYSLOG_START_RECORD:
    case SYSCALL_SYSLOG_WRITE_CHUNK:
#endif
    case SYSCALL_IPC_REGISTER:
    case SYSCALL_IPC_UNREGISTER:
    case SYSCALL_IPC_TRY_RECEIVE:
    case SYSCALL_IPC_FREE_MESSAGE:
    case SYSCALL_IPC_SEND:
      return true;
  }
  return false;
}

// --------------------------------------------------------------------------
// Dispatcher
// --------------------------------------------------------------------------

bool arm_syscall_handler(armguest_t* g, uint32_t number, uint32_t* args) {
  applet_t* applet = armguest_applet(g);
  CHECK(syscall_is_allowed(applet, number));

  switch (number) {
    case SYSCALL_SYSTEM_EXIT:
      systask_exit(NULL, (int)args[0]);
      break;

    case SYSCALL_SYSTEM_EXIT_ERROR: {
      const char* title = IN_OPT(args[0], args[1]);
      const char* message = IN_OPT(args[2], args[3]);
      const char* footer = IN_OPT(args[4], args[5]);
      systask_exit_error(NULL, title, args[1], message, args[3], footer,
                         args[5]);
    } break;

    case SYSCALL_SYSTEM_EXIT_FATAL: {
      const char* message = IN_OPT(args[0], args[1]);
      const char* file = IN_OPT(args[2], args[3]);
      systask_exit_fatal(NULL, message, args[1], file, args[3], (int)args[4]);
    } break;

    // The emulator has no cycle counter: a cycle is a microsecond
    case SYSCALL_SYSTICK_CYCLES: {
      uint64_t cycles = systick_us();
      args[0] = cycles & 0xFFFFFFFF;
      args[1] = cycles >> 32;
    } break;

    case SYSCALL_SYSTICK_US: {
      uint64_t us = systick_us();
      args[0] = us & 0xFFFFFFFF;
      args[1] = us >> 32;
    } break;

    case SYSCALL_SYSTICK_MS:
      args[0] = systick_ms();
      break;

    case SYSCALL_SYSTICK_US_TO_CYCLES: {
      // Same value: a cycle is a microsecond (see above)
    } break;

    case SYSCALL_SYSEVENTS_POLL: {
      // `sysevents_t` is two 32-bit masks on both sides
      const sysevents_t* awaited = IN(args[0], sizeof(sysevents_t));
      sysevents_t* signalled = OUT(args[1], sizeof(sysevents_t));
      CHECK(awaited != NULL && signalled != NULL);
      if (armguest_in_callback(g)) {
        // As on hardware, a callback must not switch tasks
        break;
      }
      sysevents_t awaited_copy = *awaited;
      if (applet->privileges.unlimited_syscalls != sectrue) {
        awaited_copy.read_ready &= SYSHANDLE_MASK_IPC;
        awaited_copy.write_ready &= SYSHANDLE_MASK_IPC;
      }
      // May block and switch to other tasks
      sysevents_poll(&awaited_copy, signalled, args[2]);
      // The task has yielded to the kernel
      armguest_watchdog_kick(g);
    } break;

    case SYSCALL_SYSHANDLE_READ: {
      void* buffer = OUT(args[1], args[2]);
      CHECK(buffer != NULL);
      args[0] = (uint32_t)syshandle_read((syshandle_t)args[0], buffer, args[2]);
    } break;

    case SYSCALL_SYSHANDLE_WRITE: {
      const void* data = IN(args[1], args[2]);
      CHECK(data != NULL);
      args[0] = (uint32_t)syshandle_write((syshandle_t)args[0], data, args[2]);
    } break;

#ifdef USE_DBG_CONSOLE
    case SYSCALL_DBG_CONSOLE_READ: {
      void* buffer = OUT(args[0], args[1]);
      CHECK(buffer != NULL);
      args[0] = (uint32_t)dbg_console_read(buffer, args[1]);
    } break;

    case SYSCALL_DBG_CONSOLE_WRITE: {
      const void* data = IN(args[0], args[1]);
      CHECK(data != NULL);
      args[0] = (uint32_t)dbg_console_write(data, args[1]);
    } break;

    case SYSCALL_SYSLOG_START_RECORD: {
      const g_log_source_t* gsrc = IN(args[0], sizeof(*gsrc));
      CHECK(gsrc != NULL);
      const char* name = IN(gsrc->name, gsrc->name_len);
      CHECK(name != NULL);
      // The source outlives the syscall (the record is written in chunks)
      static log_source_t source;
      source = (log_source_t){.name = name, .name_len = gsrc->name_len};
      args[0] = syslog_start_record(&source, (log_level_t)args[1]);
    } break;

    case SYSCALL_SYSLOG_WRITE_CHUNK: {
      const char* text = IN_OPT(args[0], args[1]);
      args[0] = (uint32_t)syslog_write_chunk(text, args[1], args[2] != 0);
    } break;

    case SYSCALL_SYSLOG_SET_FILTER: {
      const char* filter = IN(args[0], args[1]);
      CHECK(filter != NULL);
      args[0] = syslog_set_filter(filter, args[1]);
    } break;
#else
    case SYSCALL_SYSLOG_START_RECORD:
      args[0] = false;
      break;

    case SYSCALL_SYSLOG_WRITE_CHUNK:
      break;
#endif  // USE_DBG_CONSOLE

#ifdef USE_IPC
    case SYSCALL_IPC_REGISTER: {
      void* buffer = OUT(args[1], args[2]);
      CHECK(buffer != NULL);
      args[0] = ipc_register((systask_id_t)args[0], buffer, args[2]);
    } break;

    case SYSCALL_IPC_UNREGISTER:
      ipc_unregister((systask_id_t)args[0]);
      break;

    case SYSCALL_IPC_TRY_RECEIVE: {
      g_ipc_message_t* gmsg = OUT(args[0], sizeof(*gmsg));
      CHECK(gmsg != NULL);
      ipc_message_t msg = {.remote = gmsg->remote};
      bool ok = ipc_try_receive(&msg);
      if (ok) {
        // The payload lies in the guest's inbox
        uint32_t data = armguest_h2g(g, msg.data, msg.size);
        CHECK(data != 0);
        *gmsg = (g_ipc_message_t){
            .remote = msg.remote,
            .service = msg.service,
            .message_id = msg.message_id,
            .data = data,
            .size = (g_size_t)msg.size,
        };
      }
      args[0] = ok;
    } break;

    case SYSCALL_IPC_FREE_MESSAGE: {
      const g_ipc_message_t* gmsg = IN(args[0], sizeof(*gmsg));
      CHECK(gmsg != NULL);
      // As on the device, the data pointer is a token `ipc_message_free()`
      // only compares: outside guest memory (NULL), it matches no message
      ipc_message_t msg = {
          .remote = gmsg->remote,
          .service = gmsg->service,
          .message_id = gmsg->message_id,
          .data = IN(gmsg->data, 0),
          .size = gmsg->size,
      };
      ipc_message_free(&msg);
    } break;

    case SYSCALL_IPC_SEND: {
      const void* data = IN_OPT(args[3], args[4]);
      args[0] = ipc_send((systask_id_t)args[0], (uint16_t)args[1],
                         (uint16_t)args[2], data, args[4]);
    } break;
#endif  // USE_IPC

    case SYSCALL_BOOT_IMAGE_CHECK:
    case SYSCALL_BOOT_IMAGE_REPLACE: {
      const g_boot_image_t* gimg = IN(args[0], sizeof(*gimg));
      CHECK(gimg != NULL);
      boot_image_t image = {
          .image_ptr = IN(gimg->image_ptr, gimg->image_size),
          .image_size = gimg->image_size,
      };
      CHECK(image.image_ptr != NULL);
#ifndef USE_BOOT_UCB
      memcpy(image.hash_00, gimg->hash_00, sizeof(image.hash_00));
      memcpy(image.hash_FF, gimg->hash_FF, sizeof(image.hash_FF));
#endif
      // The emulator has no bootloader, so it never needs replacing
      // (`boot_image_check()` returns true if it does)
      args[0] = false;
    } break;

    case SYSCALL_REBOOT_DEVICE:
      reboot_device();
      break;

    case SYSCALL_REBOOT_TO_BOOTLOADER:
      reboot_to_bootloader();
      break;

    case SYSCALL_REBOOT_AND_CONNECT:
      reboot_and_connect();
      break;

    case SYSCALL_REBOOT_AND_UPGRADE: {
      const uint8_t* hash = IN(args[0], 32);
      CHECK(hash != NULL);
      reboot_and_upgrade(hash);
    } break;

    case SYSCALL_NOTIFY_SEND:
      notify_send((notification_event_t)args[0]);
      break;

    case SYSCALL_DISPLAY_SET_BACKLIGHT:
      args[0] = display_set_backlight((uint8_t)args[0]);
      break;

    case SYSCALL_DISPLAY_GET_BACKLIGHT:
      args[0] = display_get_backlight();
      break;

    case SYSCALL_DISPLAY_SET_ORIENTATION:
      args[0] = display_set_orientation((int)args[0]);
      break;

    case SYSCALL_DISPLAY_GET_ORIENTATION:
      args[0] = display_get_orientation();
      break;

#if FRAMEBUFFER
    case SYSCALL_DISPLAY_GET_FB_INFO: {
      g_fb_info_t* gfb = OUT(args[0], sizeof(*gfb));
      CHECK(gfb != NULL);
      display_fb_info_t fb;
      bool ok = display_get_frame_buffer(&fb);
      memset(gfb, 0, sizeof(*gfb));
      if (ok) {
        // The guest draws directly into the emulator's framebuffer
        gfb->ptr = armguest_expose(g, fb.ptr, fb.size, true);
        CHECK(gfb->ptr != 0);
        gfb->size = fb.size;
        gfb->stride = fb.stride;
      }
      args[0] = ok;
    } break;
#else
    case SYSCALL_DISPLAY_WAIT_FOR_SYNC:
      display_wait_for_sync();
      break;
#endif

    case SYSCALL_DISPLAY_FILL: {
      gfx_bitblt_t bb;
      CHECK(bitblt_from_guest(g, args[0], false, false, &bb));
      if (display_bitblt_fits(&bb)) {
        display_fill(&bb);
      }
    } break;

#ifdef USE_RGB_COLORS
    case SYSCALL_DISPLAY_COPY_RGB565: {
      gfx_bitblt_t bb;
      CHECK(bitblt_from_guest(g, args[0], false, true, &bb));
      // Only `src_stride * height` bytes of the source were checked
      if (display_bitblt_fits(&bb) && gfx_bitblt_check_src_x(&bb, 16)) {
        display_copy_rgb565(&bb);
      }
    } break;
#endif

    case SYSCALL_DISPLAY_REFRESH:
      display_refresh();
      break;

    case SYSCALL_USB_START: {
      // `usb_start_params_t` is laid out alike on both sides
      const usb_start_params_t* params =
          IN_OPT_CONST_SIZE(args[0], sizeof(usb_start_params_t));
      args[0] = usb_start(params);
    } break;

    case SYSCALL_USB_STOP:
      usb_stop();
      break;

    case SYSCALL_USB_GET_EVENT:
      args[0] = usb_get_event();
      break;

    case SYSCALL_USB_GET_STATE: {
      usb_state_t* state = OUT(args[0], sizeof(usb_state_t));
      CHECK(state != NULL);
      usb_get_state(state);
    } break;

#ifdef USE_SD_CARD
    case SYSCALL_SDCARD_POWER_ON:
      args[0] = sdcard_power_on();
      break;

    case SYSCALL_SDCARD_POWER_OFF:
      sdcard_power_off();
      break;

    case SYSCALL_SDCARD_IS_PRESENT:
      args[0] = sdcard_is_present();
      break;

    case SYSCALL_SDCARD_GET_CAPACITY:
      args[0] = sdcard_get_capacity_in_bytes();
      break;

    case SYSCALL_SDCARD_READ_BLOCKS: {
      uint32_t* dest = OUT(args[0], (size_t)args[2] * SDCARD_BLOCK_SIZE);
      CHECK(dest != NULL);
      args[0] = sdcard_read_blocks(dest, args[1], args[2]);
    } break;

    case SYSCALL_SDCARD_WRITE_BLOCKS: {
      const uint32_t* src = IN(args[0], (size_t)args[2] * SDCARD_BLOCK_SIZE);
      CHECK(src != NULL);
      args[0] = sdcard_write_blocks(src, args[1], args[2]);
    } break;
#endif

    case SYSCALL_UNIT_PROPERTIES_GET: {
      // `unit_properties_t` is laid out alike on both sides
      unit_properties_t* props = OUT(args[0], sizeof(unit_properties_t));
      CHECK(props != NULL);
      unit_properties_get(props);
    } break;

    case SYSCALL_UNIT_PROPERTIES_GET_SN: {
      uint8_t* sn = OUT(args[0], args[1]);
      CHECK(sn != NULL);
      size_t sn_size = 0;
      args[0] = unit_properties_get_sn(sn, args[1], &sn_size);
      CHECK(put_size(g, args[2], sn_size));
    } break;

#if defined(USE_SECRET) && defined(LOCKABLE_BOOTLOADER)
    case SYSCALL_SECRET_BOOTLOADER_LOCKED:
      args[0] = secret_bootloader_locked();
      break;
#endif

#ifdef USE_BUTTON
    case SYSCALL_BUTTON_GET_EVENT: {
      uint8_t* gev = OUT(args[0], 2);
      CHECK(gev != NULL);
      button_event_t event = {0};
      args[0] = button_get_event(&event);
      gev[0] = (uint8_t)event.event_type;
      gev[1] = (uint8_t)event.button;
    } break;
#endif

#ifdef USE_TOUCH
    case SYSCALL_TOUCH_GET_EVENT:
      args[0] = touch_get_event();
      break;

#ifdef USE_TOUCH_WAKEUP
    case SYSCALL_TOUCH_WAKEUP_SET_ENABLED:
      touch_wakeup_set_enabled(args[0] != 0);
      break;

    case SYSCALL_TOUCH_WAKEUP_GET_ENABLED:
      args[0] = touch_wakeup_get_enabled();
      break;
#endif
#endif  // USE_TOUCH

#ifdef USE_RGB_LED
    case SYSCALL_RGB_LED_SET_ENABLED:
      rgb_led_set_enabled(args[0] != 0);
      break;

    case SYSCALL_RGB_LED_GET_ENABLED:
      args[0] = rgb_led_get_enabled();
      break;

    case SYSCALL_RGB_LED_SET_COLOR:
      rgb_led_set_color(args[0]);
      break;

    case SYSCALL_RGB_LED_EFFECT_START:
      rgb_led_effect_start((rgb_led_effect_type_t)args[0], args[1]);
      break;

    case SYSCALL_RGB_LED_EFFECT_STOP:
      rgb_led_effect_stop();
      break;

    case SYSCALL_RGB_LED_EFFECT_ONGOING:
      args[0] = rgb_led_effect_ongoing();
      break;

    case SYSCALL_RGB_LED_EFFECT_GET_TYPE:
      args[0] = rgb_led_effect_get_type();
      break;
#endif

#ifdef USE_HAPTIC
    case SYSCALL_HAPTIC_SET_ENABLED:
      args[0] = ts_code(haptic_set_enabled(args[0] != 0));
      break;

    case SYSCALL_HAPTIC_GET_ENABLED:
      args[0] = haptic_get_enabled();
      break;

    case SYSCALL_HAPTIC_PLAY:
      args[0] = ts_code(haptic_play((haptic_effect_t)args[0]));
      break;

    case SYSCALL_HAPTIC_PLAY_CUSTOM:
      args[0] = ts_code(haptic_play_custom((int8_t)args[0], (uint16_t)args[1]));
      break;
#endif

#ifdef USE_OPTIGA
    case SYSCALL_OPTIGA_SIGN: {
      const uint8_t* digest = IN(args[1], args[2]);
      uint8_t* signature = OUT(args[3], args[4]);
      CHECK(digest != NULL && signature != NULL);
      size_t sig_size = 0;
      args[0] = optiga_sign((uint8_t)args[0], digest, args[2], signature,
                            args[4], &sig_size);
      CHECK(put_size(g, args[5], sig_size));
    } break;

    case SYSCALL_OPTIGA_CERT_SIZE: {
      size_t cert_size = 0;
      args[0] = optiga_cert_size((uint8_t)args[0], &cert_size);
      CHECK(put_size(g, args[1], cert_size));
    } break;

    case SYSCALL_OPTIGA_READ_CERT: {
      uint8_t* cert = OUT(args[1], args[2]);
      CHECK(cert != NULL);
      size_t cert_size = 0;
      args[0] = optiga_read_cert((uint8_t)args[0], cert, args[2], &cert_size);
      CHECK(put_size(g, args[3], cert_size));
    } break;

    case SYSCALL_OPTIGA_READ_SEC: {
      uint8_t* sec = OUT(args[0], 1);
      CHECK(sec != NULL);
      args[0] = optiga_read_sec(sec);
    } break;

#if USE_OPTIGA_TESTING
    case SYSCALL_OPTIGA_SET_SEC_MAX:
      optiga_set_sec_max();
      break;
#endif
#endif  // USE_OPTIGA

#ifdef USE_SECRET_KEYS
    case SYSCALL_SECRET_KEYS_GET_DELEGATED_IDENTITY_KEY: {
      uint8_t* dest = OUT(args[1], ECDSA_PRIVATE_KEY_SIZE);
      CHECK(dest != NULL);
      args[0] = secret_key_delegated_identity((uint16_t)args[0], dest);
    } break;
#endif

#ifdef USE_MCU_ATTESTATION
    case SYSCALL_MCU_ATTESTATION_CERT_SIZE: {
      uint32_t out = args[0];
      size_t cert_size = 0;
      args[0] = mcu_attestation_cert_size(&cert_size);
      CHECK(put_size(g, out, cert_size));
    } break;

    case SYSCALL_MCU_ATTESTATION_CERT_READ: {
      uint8_t* cert = OUT(args[0], args[1]);
      CHECK(cert != NULL);
      size_t cert_size = 0;
      uint32_t out = args[2];
      args[0] = mcu_attestation_cert_read(cert, args[1], &cert_size);
      CHECK(put_size(g, out, cert_size));
    } break;

    case SYSCALL_MCU_ATTESTATION_SIGN: {
      const uint8_t* challenge = IN(args[0], args[1]);
      uint8_t* signature = OUT(args[2], MCU_ATTESTATION_SIG_SIZE);
      CHECK(challenge != NULL && signature != NULL);
      args[0] = mcu_attestation_sign(challenge, args[1], signature);
    } break;
#endif  // USE_MCU_ATTESTATION

#ifdef USE_TELEMETRY
    case SYSCALL_TELEMETRY_GET: {
      // `telemetry_data_t` is laid out alike on both sides; NULL only queries
      telemetry_data_t* out =
          OUT_OPT_CONST_SIZE(args[0], sizeof(telemetry_data_t));
      args[0] = telemetry_get(out);
    } break;
#endif

    case SYSCALL_STORAGE_SETUP:
      // As `probe_execute_access_opt()`: NULL or a function in the guest's
      // code
      CHECK(args[0] == 0 || armguest_is_code(g, args[0]));
      g_storage_guest = g;
      g_storage_callback = args[0];
      storage_setup(args[0] != 0 ? storage_callback : NULL);
      break;

    case SYSCALL_STORAGE_WIPE:
      storage_wipe();
      break;

    case SYSCALL_STORAGE_IS_UNLOCKED:
      args[0] = storage_is_unlocked();
      break;

    case SYSCALL_STORAGE_LOCK:
      storage_lock();
      break;

    case SYSCALL_STORAGE_UNLOCK: {
      // `storage_unlock()` accepts a NULL pin
      const uint8_t* pin = IN_OPT(args[0], args[1]);
      const uint8_t* ext_salt = IN_OPT_CONST_SIZE(args[2], EXTERNAL_SALT_SIZE);
      args[0] = storage_unlock(pin, args[1], ext_salt);
    } break;

    case SYSCALL_STORAGE_HAS_PIN:
      args[0] = storage_has_pin();
      break;

    case SYSCALL_STORAGE_PIN_FAILS_INCREASE:
      args[0] = storage_pin_fails_increase();
      break;

    case SYSCALL_STORAGE_GET_PIN_REM:
      args[0] = storage_get_pin_rem();
      break;

    case SYSCALL_STORAGE_CHANGE_PIN: {
      const uint8_t* pin = IN_OPT(args[0], args[1]);
      const uint8_t* ext_salt = IN_OPT_CONST_SIZE(args[2], EXTERNAL_SALT_SIZE);
      args[0] = storage_change_pin(pin, args[1], ext_salt);
    } break;

    case SYSCALL_STORAGE_ENSURE_NOT_WIPE_CODE: {
      const uint8_t* pin = IN(args[0], args[1]);
      CHECK(pin != NULL);
      storage_ensure_not_wipe_code(pin, args[1]);
    } break;

    case SYSCALL_STORAGE_HAS_WIPE_CODE:
      args[0] = storage_has_wipe_code();
      break;

    case SYSCALL_STORAGE_CHANGE_WIPE_CODE: {
      const uint8_t* pin = IN_OPT(args[0], args[1]);
      const uint8_t* ext_salt = IN_OPT_CONST_SIZE(args[2], EXTERNAL_SALT_SIZE);
      const uint8_t* wipe_code = IN_OPT(args[3], args[4]);
      args[0] =
          storage_change_wipe_code(pin, args[1], ext_salt, wipe_code, args[4]);
    } break;

    case SYSCALL_STORAGE_HAS:
      args[0] = storage_has((uint16_t)args[0]);
      break;

    case SYSCALL_STORAGE_GET: {
      // NULL val and max_len 0 only query the value length
      void* val = OUT_OPT(args[1], (uint16_t)args[2]);
      uint16_t* len = OUT(args[3], sizeof(uint16_t));
      CHECK(len != NULL);
      args[0] = storage_get((uint16_t)args[0], val, (uint16_t)args[2], len);
    } break;

    case SYSCALL_STORAGE_SET: {
      const void* val = IN_OPT(args[1], (uint16_t)args[2]);
      args[0] = storage_set((uint16_t)args[0], val, (uint16_t)args[2]);
    } break;

    case SYSCALL_STORAGE_DELETE:
      args[0] = storage_delete((uint16_t)args[0]);
      break;

    case SYSCALL_STORAGE_SET_COUNTER:
      args[0] = storage_set_counter((uint16_t)args[0], args[1]);
      break;

    case SYSCALL_STORAGE_NEXT_COUNTER: {
      uint32_t* count = OUT(args[1], sizeof(uint32_t));
      CHECK(count != NULL);
      args[0] = storage_next_counter((uint16_t)args[0], count);
    } break;

    case SYSCALL_TRANSLATIONS_WRITE: {
      const uint8_t* data = IN(args[0], args[2]);
      CHECK(data != NULL);
      args[0] = translations_write(data, args[1], args[2]);
    } break;

    case SYSCALL_TRANSLATIONS_READ: {
      uint32_t* len = OUT(args[0], sizeof(uint32_t));
      CHECK(len != NULL);
      const uint8_t* data = translations_read(len, args[1]);
      // The guest reads the translations blob directly from flash
      args[0] = data != NULL ? armguest_expose(g, data, *len, false) : 0;
      CHECK(data == NULL || args[0] != 0);
    } break;

    case SYSCALL_TRANSLATIONS_ERASE:
      translations_erase();
      break;

    case SYSCALL_TRANSLATIONS_AREA_BYTESIZE:
      args[0] = translations_area_bytesize();
      break;

    case SYSCALL_RNG_FILL_BUFFER: {
      void* buffer = OUT(args[0], args[1]);
      CHECK(buffer != NULL);
      rng_fill_buffer(buffer, args[1]);
    } break;

    case SYSCALL_RNG_FILL_BUFFER_STRONG: {
      void* buffer = OUT(args[0], args[1]);
      CHECK(buffer != NULL);
      rng_fill_buffer_strong(buffer, args[1]);
    } break;

    // The emulator's debugging facilities, for the coreapp (debuglink)
    case SYSCALL_RNG_RESEED:
      rng_reseed(args[0]);
#ifdef USE_OPTIGA
      optiga_random_reseed(args[0]);
#endif
#ifdef USE_TROPIC
      tropic_random_reseed(args[0]);
#endif
      break;

    case SYSCALL_DISPLAY_RECORD_START: {
      uint8_t* dir = (uint8_t*)IN(args[0], args[1]);
      CHECK(dir != NULL);
      display_record_start(dir, args[1], args[2]);
    } break;

    case SYSCALL_DISPLAY_RECORD_STOP:
      display_record_stop();
      break;

    case SYSCALL_DISPLAY_IS_RECORDING:
      args[0] = display_is_recording();
      break;

    case SYSCALL_DISPLAY_RECORD_SCREEN:
      // Saves the emulator's framebuffer, which the guest draws into
      display_record_screen();
      break;

#ifdef USE_POWER_MANAGER
    case SYSCALL_PM_SET_EMU_BATTERY_STATE: {
      // Six tri-state flags (-1 unchanged, 0, 1), two bits each
      int flags[6];
      for (size_t i = 0; i < ARRAY_LENGTH(flags); i++) {
        flags[i] = (int)((args[1] >> (2 * i)) & 3) - 1;
      }
      pm_set_emu_battery_state((int)args[0], flags[0], flags[1], flags[2],
                               flags[3], flags[4], flags[5]);
    } break;
#endif

    case SYSCALL_FIRMWARE_GET_VENDOR: {
      char* buff = OUT(args[0], args[1]);
      CHECK(buff != NULL);
      args[0] = ts_code(firmware_get_vendor(buff, args[1]));
    } break;

    case SYSCALL_FIRMWARE_HASH_START: {
      // The challenge is optional
      const uint8_t* challenge = IN_OPT(args[0], args[1]);
      args[0] = ts_code(firmware_hash_start(challenge, args[1]));
    } break;

    case SYSCALL_FIRMWARE_HASH_CONTINUE: {
      firmware_hash_t* hash = OUT(args[0], sizeof(firmware_hash_t));
      int32_t* progress = OUT(args[1], sizeof(int32_t));
      CHECK(hash != NULL && progress != NULL);
      args[0] = ts_code(firmware_hash_continue(hash, progress));
    } break;

#ifdef USE_BLE
    case SYSCALL_BLE_START:
      ble_start();
      break;

    case SYSCALL_BLE_SWITCH_ON:
      args[0] = ble_switch_on();
      break;

    case SYSCALL_BLE_SWITCH_OFF:
      args[0] = ble_switch_off();
      break;

    case SYSCALL_BLE_ENTER_PAIRING_MODE: {
      const uint8_t* name = IN_OPT(args[0], args[1]);
      args[0] = ble_enter_pairing_mode(name, args[1]);
    } break;

    case SYSCALL_BLE_DISCONNECT:
      args[0] = ble_disconnect();
      break;

    case SYSCALL_BLE_ERASE_BONDS:
      args[0] = ble_erase_bonds();
      break;

    case SYSCALL_BLE_ALLOW_PAIRING: {
      const uint8_t* code = IN(args[0], BLE_PAIRING_CODE_LEN);
      CHECK(code != NULL);
      args[0] = ble_allow_pairing(code);
    } break;

    case SYSCALL_BLE_REJECT_PAIRING:
      args[0] = ble_reject_pairing();
      break;

    case SYSCALL_BLE_GET_STATE: {
      // `ble_state_t` is laid out alike on both sides
      ble_state_t* state = OUT(args[0], sizeof(ble_state_t));
      CHECK(state != NULL);
      ble_get_state(state);
    } break;

    case SYSCALL_BLE_GET_EVENT: {
      // `ble_event_t` has the same field offsets on both sides, but its
      // 1-byte enum `type` must be written as such
      uint8_t* gev = OUT(args[0], sizeof(ble_event_t));
      CHECK(gev != NULL);
      ble_event_t event = {0};
      args[0] = ble_get_event(&event);
      memcpy(gev, &event, sizeof(event));
      memset(gev, 0, offsetof(ble_event_t, connection_id));
      gev[0] = (uint8_t)event.type;
    } break;

    case SYSCALL_BLE_CAN_WRITE:
      args[0] = ble_can_write();
      break;

    case SYSCALL_BLE_WRITE: {
      const uint8_t* data = IN(args[0], args[1]);
      CHECK(data != NULL);
      args[0] = ble_write(data, args[1]);
    } break;

    case SYSCALL_BLE_CAN_READ:
      args[0] = ble_can_read();
      break;

    case SYSCALL_BLE_READ: {
      uint8_t* data = OUT(args[0], args[1]);
      CHECK(data != NULL);
      args[0] = ble_read(data, args[1]);
    } break;

    case SYSCALL_BLE_SET_NAME: {
      const uint8_t* name = IN(args[0], args[1]);
      CHECK(name != NULL);
      ble_set_name(name, args[1]);
    } break;

    case SYSCALL_BLE_UNPAIR: {
      // NULL unpairs the connected device
      const bt_le_addr_t* addr =
          IN_OPT_CONST_SIZE(args[0], sizeof(bt_le_addr_t));
      args[0] = ble_unpair(addr);
    } break;

    case SYSCALL_BLE_GET_BOND_LIST: {
      bt_le_addr_t* list = OUT(args[0], sizeof(bt_le_addr_t) * args[1]);
      CHECK(list != NULL);
      args[0] = ble_get_bond_list(list, args[1]);
    } break;

    case SYSCALL_BLE_SET_HIGH_SPEED:
      ble_set_high_speed(args[0] != 0);
      break;

    case SYSCALL_BLE_SET_ENABLED:
      ble_set_enabled(args[0] != 0);
      break;

    case SYSCALL_BLE_GET_ENABLED:
      args[0] = ble_get_enabled();
      break;
#endif  // USE_BLE

#ifdef USE_NRF
    case SYSCALL_NRF_UPDATE_REQUIRED: {
      const uint8_t* data = IN(args[0], args[1]);
      CHECK(data != NULL);
      // The emulator's nRF needs no firmware
      args[0] = false;
    } break;

    case SYSCALL_NRF_UPDATE: {
      const uint8_t* data = IN(args[0], args[1]);
      CHECK(data != NULL);
      args[0] = true;
    } break;

    case SYSCALL_NRF_GET_VERSION:
      args[0] = nrf_get_version();
      break;

    case SYSCALL_NRF_AUTHENTICATE:
      args[0] = true;
      break;

    case SYSCALL_NRF_REBOOT:
      nrf_reboot();
      break;
#endif  // USE_NRF

#ifdef USE_NFC
    case SYSCALL_NFC_START_DISCOVERY:
      args[0] = ts_code(nfc_start_discovery());
      break;

    case SYSCALL_NFC_STOP_DISCOVERY:
      args[0] = ts_code(nfc_stop_discovery());
      break;

    case SYSCALL_NFC_GET_EVENT: {
      uint8_t* gev = OUT(args[0], 1);
      CHECK(gev != NULL);
      nfc_event_t event = 0;
      args[0] = nfc_get_event(&event);
      gev[0] = (uint8_t)event;
    } break;

    case SYSCALL_NFC_GET_DEVICE_INFO: {
      // { type, tag_type, interface: 1-byte enums; uid[]; uid_len }
      uint8_t* ginfo = OUT(args[0], 3 + NFC_MAX_UID_BUF_SIZE + 1);
      CHECK(ginfo != NULL);
      nfc_dev_info_t info = {0};
      args[0] = ts_code(nfc_get_device_info(&info));
      ginfo[0] = (uint8_t)info.type;
      ginfo[1] = (uint8_t)info.tag_type;
      ginfo[2] = (uint8_t)info.interface;
      memcpy(&ginfo[3], info.uid, NFC_MAX_UID_BUF_SIZE);
      ginfo[3 + NFC_MAX_UID_BUF_SIZE] = info.uid_len;
    } break;

    case SYSCALL_NFC_TRANSCEIVE: {
      // `nfc_apdu_message_t` is laid out alike on both sides
      const nfc_apdu_message_t* cmd = IN(args[0], sizeof(nfc_apdu_message_t));
      nfc_apdu_message_t* resp = OUT(args[1], sizeof(nfc_apdu_message_t));
      CHECK(cmd != NULL && resp != NULL);
      args[0] = ts_code(nfc_transceive(cmd, resp));
    } break;
#endif  // USE_NFC

#ifdef USE_POWER_MANAGER
    case SYSCALL_POWER_MANAGER_SUSPEND: {
      // `wakeup_flags_t` is laid out alike on both sides
      wakeup_flags_t* flags =
          OUT_OPT_CONST_SIZE(args[0], sizeof(wakeup_flags_t));
      args[0] = pm_suspend(flags);
    } break;

    case SYSCALL_POWER_MANAGER_HIBERNATE:
      args[0] = pm_hibernate();
      break;

    case SYSCALL_POWER_MANAGER_CHARGING_ENABLE:
      args[0] = pm_charging_enable();
      break;

    case SYSCALL_POWER_MANAGER_CHARGING_DISABLE:
      args[0] = pm_charging_disable();
      break;

    case SYSCALL_POWER_MANAGER_GET_STATE: {
      // Six bools, three 1-byte fields (two enums), two floats
      uint8_t* gstate = OUT(args[0], 20);
      CHECK(gstate != NULL);
      pm_state_t state = {0};
      args[0] = pm_get_state(&state);
      memset(gstate, 0, 20);
      gstate[0] = state.usb_connected;
      gstate[1] = state.wireless_connected;
      gstate[2] = state.ntc_connected;
      gstate[3] = state.charging_limited;
      gstate[4] = state.temp_control_active;
      gstate[5] = state.battery_connected;
      gstate[6] = (uint8_t)state.charging_status;
      gstate[7] = (uint8_t)state.power_status;
      gstate[8] = state.soc;
      memcpy(&gstate[12], &state.battery_ocv, sizeof(float));
      memcpy(&gstate[16], &state.battery_temp, sizeof(float));
    } break;

    case SYSCALL_POWER_MANAGER_GET_EVENTS: {
      pm_event_t* events = OUT(args[0], sizeof(pm_event_t));
      CHECK(events != NULL);
      args[0] = pm_get_events(events);
    } break;
#endif  // USE_POWER_MANAGER

#ifdef USE_HW_JPEG_DECODER
    case SYSCALL_JPEGDEC_OPEN:
      args[0] = jpegdec_open();
      break;

    case SYSCALL_JPEGDEC_CLOSE:
      jpegdec_close();
      break;

    case SYSCALL_JPEGDEC_PROCESS: {
      // { data, size, offset, last_chunk }; the decoder advances `offset`
      uint32_t* ginput = OUT(args[0], 16);
      CHECK(ginput != NULL);
      jpegdec_input_t input = {
          .data = IN(ginput[0], ginput[1]),
          .size = ginput[1],
          .offset = ginput[2],
          .last_chunk = ((uint8_t*)ginput)[12] != 0,
      };
      CHECK(input.data != NULL);
      args[0] = jpegdec_process(&input);
      ginput[2] = (uint32_t)input.offset;
    } break;

    case SYSCALL_JPEGDEC_GET_INFO: {
      // { format: 1-byte enum; int16 width; int16 height }
      uint8_t* gimage = OUT(args[0], 6);
      CHECK(gimage != NULL);
      jpegdec_image_t image = {0};
      args[0] = jpegdec_get_info(&image);
      gimage[0] = (uint8_t)image.format;
      memcpy(&gimage[2], &image.width, sizeof(int16_t));
      memcpy(&gimage[4], &image.height, sizeof(int16_t));
    } break;

    case SYSCALL_JPEGDEC_GET_SLICE_RGBA8888:
    case SYSCALL_JPEGDEC_GET_SLICE_MONO8: {
      void* buffer = OUT(args[0], JPEGDEC_RGBA8888_BUFFER_SIZE);
      // `jpegdec_slice_t` is laid out alike on both sides
      jpegdec_slice_t* slice = OUT(args[1], sizeof(jpegdec_slice_t));
      CHECK(buffer != NULL && slice != NULL);
      args[0] = number == SYSCALL_JPEGDEC_GET_SLICE_RGBA8888
                    ? jpegdec_get_slice_rgba8888(buffer, slice)
                    : jpegdec_get_slice_mono8(buffer, slice);
    } break;
#endif  // USE_HW_JPEG_DECODER

    // The emulator has no DMA2D: the ARM coreapp's DMA2D requests are drawn
    // with the software bitblt routines the native emulator uses
    case SYSCALL_DMA2D_WAIT:
      break;

#define DMA2D_CASE(name, fn, dst_bits, src_bits)                      \
  case SYSCALL_DMA2D_##name: {                                        \
    gfx_bitblt_t bb;                                                  \
    CHECK(bitblt_from_guest(g, args[0], true, (src_bits) != 0, &bb)); \
    args[0] = dma2d_bitblt_fits(&bb, (dst_bits), (src_bits));         \
    if (args[0]) {                                                    \
      fn(&bb);                                                        \
    }                                                                 \
  } break;
      DMA2D_CASE(RGB565_FILL, gfx_rgb565_fill, 16, 0)
      DMA2D_CASE(RGB565_COPY_MONO4, gfx_rgb565_copy_mono4, 16, 4)
      DMA2D_CASE(RGB565_COPY_RGB565, gfx_rgb565_copy_rgb565, 16, 16)
      DMA2D_CASE(RGB565_BLEND_MONO4, gfx_rgb565_blend_mono4, 16, 4)
      DMA2D_CASE(RGB565_BLEND_MONO8, gfx_rgb565_blend_mono8, 16, 8)
      DMA2D_CASE(RGBA8888_FILL, gfx_rgba8888_fill, 32, 0)
      DMA2D_CASE(RGBA8888_COPY_MONO4, gfx_rgba8888_copy_mono4, 32, 4)
      DMA2D_CASE(RGBA8888_COPY_RGB565, gfx_rgba8888_copy_rgb565, 32, 16)
      DMA2D_CASE(RGBA8888_COPY_RGBA8888, gfx_rgba8888_copy_rgba8888, 32, 32)
      DMA2D_CASE(RGBA8888_BLEND_MONO4, gfx_rgba8888_blend_mono4, 32, 4)
      DMA2D_CASE(RGBA8888_BLEND_MONO8, gfx_rgba8888_blend_mono8, 32, 8)

#ifdef USE_TROPIC
    case SYSCALL_TROPIC_PING: {
      const uint8_t* msg_out = IN(args[0], (uint16_t)args[2]);
      uint8_t* msg_in = OUT(args[1], (uint16_t)args[2]);
      CHECK(msg_out != NULL && msg_in != NULL);
      args[0] = tropic_ping(msg_out, msg_in, (uint16_t)args[2]);
    } break;

    case SYSCALL_TROPIC_ECC_KEY_GENERATE:
      args[0] = tropic_ecc_key_generate((uint16_t)args[0]);
      break;

    case SYSCALL_TROPIC_ECC_SIGN: {
      const uint8_t* dig = IN(args[1], (uint16_t)args[2]);
      uint8_t* sig = OUT(args[3], ECDSA_RAW_SIGNATURE_SIZE);
      CHECK(dig != NULL && sig != NULL);
      args[0] = tropic_ecc_sign((uint16_t)args[0], dig, (uint16_t)args[2], sig);
    } break;

    case SYSCALL_TROPIC_DATA_READ: {
      uint8_t* data = OUT(args[1], TROPIC_SLOT_MAX_SIZE_V1);
      uint16_t* size = OUT(args[2], sizeof(uint16_t));
      CHECK(data != NULL && size != NULL);
      args[0] = tropic_data_read((uint16_t)args[0], data, size);
    } break;

    case SYSCALL_TROPIC_ENSURE_FW_UPDATED:
      args[0] = tropic_ensure_fw_updated();
      break;

    case SYSCALL_TROPIC_GET_UPDATE_STATE:
      args[0] = tropic_get_update_state();
      break;
#endif  // USE_TROPIC

#ifdef USE_APP_LOADING
    case SYSCALL_APP_ROOT_UPDATE: {
      const void* packet = IN(args[0], args[1]);
      // `app_root_state_t` is laid out alike on both sides
      app_root_state_t* state = OUT(args[2], sizeof(app_root_state_t));
      CHECK(packet != NULL && state != NULL);
      args[0] = ts_code(app_root_update(packet, args[1], state));
    } break;

    case SYSCALL_APP_ROOT_IS_LOADED:
      args[0] = app_root_is_loaded((app_ring_t)args[0]);
      break;

    case SYSCALL_APP_ROOT_GET_TIMESTAMP: {
      int64_t* timestamp = OUT(args[1], sizeof(int64_t));
      CHECK(timestamp != NULL);
      args[0] = ts_code(app_root_get_timestamp((app_ring_t)args[0], timestamp));
    } break;

    case SYSCALL_APP_ARENA_GET_INFO: {
      g_size_t* ginfo = OUT(args[0], 3 * sizeof(g_size_t));
      CHECK(ginfo != NULL);
      app_arena_info_t info = {0};
      args[0] = ts_code(app_arena_get_info(&info));
      ginfo[0] = (g_size_t)info.total_size;
      ginfo[1] = (g_size_t)info.free_size;
      ginfo[2] = (g_size_t)info.image_count;
    } break;

    case SYSCALL_APP_ARENA_CLEAR_EVENT:
      args[0] = ts_code(app_arena_clear_event());
      break;

    case SYSCALL_APP_ARENA_CREATE_IMAGE: {
      const void* header = IN(args[0], args[1]);
      const sha256_digest_t* proof =
          IN(args[2], args[3] * sizeof(sha256_digest_t));
      app_image_handle_t* handle = OUT(args[4], sizeof(app_image_handle_t));
      CHECK(header != NULL && (proof || !args[3]) && handle != NULL);
      args[0] = ts_code(
          app_arena_create_image(header, args[1], proof, args[3], handle));
    } break;

    case SYSCALL_APP_ARENA_NEXT_IMAGE: {
      // `app_image_iter_t` is a `size_t`
      g_size_t* giter = OUT(args[0], sizeof(g_size_t));
      app_image_handle_t* handle = OUT(args[1], sizeof(app_image_handle_t));
      CHECK(giter != NULL && handle != NULL);
      app_image_iter_t iter = *giter;
      args[0] = ts_code(app_arena_next_image(&iter, handle));
      *giter = (g_size_t)iter;
    } break;

    case SYSCALL_APP_IMAGE_GET_INFO: {
      g_app_image_info_t* ginfo = OUT(args[1], sizeof(*ginfo));
      CHECK(ginfo != NULL);
      app_image_info_t info = {0};
      args[0] = ts_code(app_image_get_info(args[0], &info));
      ginfo->ready = info.ready;
      ginfo->running = info.running;
      memcpy(ginfo->id, info.id, sizeof(ginfo->id));
      memcpy(ginfo->name, info.name, sizeof(ginfo->name));
      memcpy(ginfo->vendor, info.vendor, sizeof(ginfo->vendor));
      ginfo->version = info.version;
      ginfo->ring = info.ring;
      ginfo->task_id = info.task_id;
      ginfo->code_size = (g_size_t)info.code_size;
      ginfo->data_size = (g_size_t)info.data_size;
      ginfo->chunk_size = (g_size_t)info.chunk_size;
      ginfo->fingerprint = info.fingerprint;
      memcpy(ginfo->curves, info.curves, sizeof(ginfo->curves));
      memcpy(ginfo->paths, info.paths, sizeof(ginfo->paths));
    } break;

    case SYSCALL_APP_IMAGE_WRITE_CHUNK: {
      const void* data = IN(args[1], args[2]);
      const sha256_digest_t* hash = IN(args[3], sizeof(sha256_digest_t));
      CHECK(data != NULL && hash != NULL);
      args[0] = ts_code(app_image_write_chunk(args[0], data, args[2], hash));
    } break;

    case SYSCALL_APP_IMAGE_DELETE:
      args[0] = ts_code(app_image_delete(args[0]));
      break;

    case SYSCALL_APP_IMAGE_RUN: {
      systask_id_t* task_id = OUT(args[1], sizeof(systask_id_t));
      CHECK(task_id != NULL);
      args[0] = ts_code(app_image_run(args[0], task_id));
    } break;

    case SYSCALL_APP_IMAGE_STOP:
      args[0] = ts_code(app_image_stop(args[0]));
      break;

    case SYSCALL_APP_IMAGE_GET_PMINFO: {
      g_pminfo_t* gpminfo = OUT(args[1], sizeof(*gpminfo));
      CHECK(gpminfo != NULL);
      systask_postmortem_t pminfo = {0};
      args[0] = ts_code(app_image_get_pminfo(args[0], &pminfo));
      pminfo_to_guest(&pminfo, gpminfo);
    } break;
#endif  // USE_APP_LOADING

    default:
      return false;
  }

  return true;
}
