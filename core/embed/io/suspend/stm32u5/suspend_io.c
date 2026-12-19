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

#include <trezor_bsp.h>
#include <trezor_rtl.h>

#include <io/suspend_io.h>
#include <sec/suspend_io.h>
#include <sys/irq.h>

#ifdef USE_BLE
#include <io/ble.h>
#endif

#ifdef USE_DISPLAY
#include <io/display.h>
#endif

#ifdef USE_HAPTIC
#include <io/haptic.h>
#endif

#ifdef USE_OPTIGA
#include <sec/optiga_init.h>
#endif

#ifdef USE_RGB_LED
#include <io/rgb_led.h>
#endif

#ifdef USE_TOUCH
#include <io/touch.h>
#endif

#ifdef USE_USB
#include <io/usb.h>
#endif

void suspend_drivers_phase1(power_save_wakeup_params_t *wakeup_params) {
  suspend_secure_drivers();

#ifdef USE_OPTIGA
  // Optiga has to be suspended from kernel, since the suspend routine needs
  // to access RTC scheduler which is not available in secure mode.
  optiga_suspend();
#endif

#ifdef USE_HAPTIC
  haptic_deinit();
#endif
#ifdef USE_RGB_LED
  // Just store the wakeup params and turn off the LED
  rgb_led_set_wakeup_params(&wakeup_params->rgb_led);
  rgb_led_set_color(RGBLED_OFF);
#endif
#ifdef USE_BLE
  ble_suspend(&wakeup_params->ble);
#endif
#ifdef USE_TOUCH
  touch_suspend();
#endif
#ifdef USE_DISPLAY
#ifdef USE_TOUCH_WAKEUP
  bool touch_wakeup_enabled = touch_wakeup_get_enabled();
#else
  bool touch_wakeup_enabled = false;
#endif
  if (touch_wakeup_enabled) {
    display_suspend(&wakeup_params->display);
  } else {
    wakeup_params->display.backlight_level = display_get_backlight();
    display_deinit(DISPLAY_RESET_CONTENT);
  }
#endif  // USE_DISPLAY
}

wakeup_flags_t suspend_drivers_pending(void) {
  wakeup_flags_t flags = 0;
#ifdef USE_USB
  if (usb_rx_pending()) {
    flags |= WAKEUP_FLAG_USB;
  }
#endif
#ifdef USE_BLE
  if (ble_can_read()) {
    flags |= WAKEUP_FLAG_BLE;
  }
#endif
  return flags;
}

void suspend_drivers_phase2(void) {
#ifdef USE_USB
  usb_stop();
#endif

#ifdef USE_RGB_LED
  rgb_led_suspend();
#endif
}

// Reinitialize all drivers that were stopped earlier
void resume_drivers(const power_save_wakeup_params_t *wakeup_params) {
#ifdef USE_DISPLAY
  display_resume(&wakeup_params->display);
#endif
#ifdef USE_TOUCH
  touch_resume();
#endif
#ifdef USE_HAPTIC
  ts_t status = haptic_init();
  ensure_ok(status, "haptic driver initialization failed");
#endif
#ifdef USE_RGB_LED
  rgb_led_resume(&wakeup_params->rgb_led);
#endif
#ifdef USE_USB
  usb_start(NULL);
#endif
#ifdef USE_BLE
  ble_resume(&wakeup_params->ble);
#endif

  resume_secure_drivers();

#ifdef USE_OPTIGA
  // Optiga kernel part of resume routine
  optiga_resume();
#endif
}

#endif  // KERNEL_MODE
