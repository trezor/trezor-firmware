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

// Coreapp of the ARM emulator: instead of the native MicroPython coreapp, the
// coreapp of an ARM firmware build (path in `TREZOR_ARM_COREAPP`) runs as an
// `armguest`, started like the kernel starts it on hardware
// (sys/task/stm32/coreapp.c).

#include <trezor_rtl.h>

#include <rtl/sizedefs.h>
#include <sys/applet.h>
#include <sys/armguest.h>
#include <sys/coreapp.h>
#include <sys/flash.h>
#include <sys/rng.h>
#include <sys/systask.h>

#include <stdlib.h>

typedef struct {
  armguest_t* guest;
  armguest_coreapp_t image;
} armcore_t;

// Body of the coreapp task (pushed as the task's first call)
static uintptr_t armcore_run(uintptr_t arg1, uintptr_t arg2, uintptr_t arg3) {
  UNUSED(arg2);
  UNUSED(arg3);
  armcore_t* core = (armcore_t*)arg1;

  // `reset_handler(cmd, arg, random_value)` on the coreapp's own stack
  uint32_t sp = core->image.stack_start + core->image.stack_size;
  return armguest_call(core->guest, core->image.startup, sp, 0, 0, rng_get());
}

// Puts the firmware image into the emulator's flash, as on the device, so
// that the kernel reads the vendor header and hashes the firmware from it
static bool install_firmware(const armguest_coreapp_t* image) {
  uint32_t size = ALIGN_UP(image->image_size, FLASH_BLOCK_SIZE);
  // The image starts at the firmware area (its non-secure alias on models
  // with TrustZone)
  if (size > flash_area_get_size(&FIRMWARE_AREA)) {
    return false;
  }
  const void* current = flash_area_get_address(&FIRMWARE_AREA, 0, size);
  if (current != NULL && size == image->image_size &&
      memcmp(current, image->image, size) == 0) {
    return true;
  }
  ensure(flash_area_erase(&FIRMWARE_AREA, NULL), "firmware erase");
  ensure(flash_unlock_write(), "firmware unlock");
  ensure(flash_area_write_data_padded(&FIRMWARE_AREA, 0, image->image,
                                      image->image_size, 0xFF, size),
         "firmware write");
  ensure(flash_lock_write(), "firmware lock");
  return true;
}

static void armcore_unload(applet_t* applet) {
  armcore_t* core = applet->handle;
  if (core != NULL) {
    armguest_destroy(core->guest);
    free(core);
  }
  applet->handle = NULL;
}

bool coreapp_init(applet_t* applet, int argc, char** argv) {
  UNUSED(argc);
  UNUSED(argv);

  const applet_privileges_t coreapp_privileges = {
      .framebuffer_access = sectrue,
      .unlimited_syscalls = sectrue,
  };

  applet_init(applet, &coreapp_privileges, armcore_unload);

  armcore_t* core = calloc(1, sizeof(armcore_t));
  if (core == NULL) {
    return false;
  }
  applet->handle = core;

  core->guest = armguest_create(applet);
  if (core->guest == NULL ||
      ts_error(armguest_load_coreapp(core->guest, true, &core->image))) {
    return false;
  }

  bool installed = install_firmware(&core->image);
  free(core->image.image);
  core->image.image = NULL;
  if (!installed) {
    return false;
  }

  if (!systask_init(&applet->task, 0, 0, 0, applet)) {
    return false;
  }

  return systask_push_call(&applet->task, armcore_run, (uintptr_t)core, 0, 0);
}
