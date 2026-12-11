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

#include <trezor_rtl.h>

#include <io/app_arena.h>
#include <io/app_root.h>
#include <sys/applet.h>
#include <sys/coreapp.h>
#include <sys/logging.h>
#include <sys/profile.h>
#include <sys/systask.h>

#include "../app_loader.h"

#include <dlfcn.h>
#include <stdlib.h>
#include <unistd.h>

LOG_DECLARE(app_loader)

ts_t app_loader_verify_payload(const app_header_t* header, const void* code,
                               size_t code_size) {
  TSH_DECLARE;

  TSH_CHECK_ARG(header != NULL);
  TSH_CHECK_ARG(code != NULL);

  TSH_CHECK(header->target_arch == APP_TARGET_ARCH_X86_64, TS_EBADMSG);
  TSH_CHECK(code_size == header->code_size, TS_EBADMSG);

cleanup:
  TSH_RETURN;
}

static ts_t write_to_file(const char* filename, const void* elf_ptr,
                          size_t elf_size) {
  TSH_DECLARE;

  FILE* f = fopen(filename, "wb");
  TSH_CHECK(f != NULL, TS_EIO);

  size_t rc = fwrite(elf_ptr, 1, elf_size, f);
  TSH_CHECK(rc == elf_size, TS_EIO);

cleanup:
  if (f != NULL) {
    fclose(f);
  }

  TSH_RETURN;
}

static void app_loader_applet_unload(applet_t* applet) {
  if (applet->handle != NULL) {
    // Unload dynamic library
    dlclose(applet->handle);
    applet->handle = NULL;
  }
}

ts_t app_loader_prepare_applet(const app_header_t* header, void* code,
                               void* data, size_t data_size, applet_t* applet) {
  TSH_DECLARE;
  ts_t status;
  char* directory = NULL;
  char* filename = NULL;
  int rc;

  applet_privileges_t privileges = {0};
  bool high_trust = app_ring_is_high_trust(header->app_ring);

  applet_init(applet, &privileges, app_loader_applet_unload);

  // Isolate the applet file from other users before loading it.
  rc = asprintf(&directory, "%s/trezor_ext_app.XXXXXX", profile_dir());
  TSH_CHECK(rc >= 0, TS_ENOMEM);
  TSH_CHECK(mkdtemp(directory) != NULL, TS_EIO);

  rc = asprintf(&filename, "%s/applet.so", directory);
  TSH_CHECK(rc >= 0, TS_ENOMEM);

  // Copy the embedded elf image to a file in a private temporary directory.
  status = write_to_file(filename, code, header->code_size);
  TSH_CHECK_OK(status);

  // Load the dynamic library from the temporary file
  applet->handle = dlopen(filename, RTLD_NOW);

  if (applet->handle == NULL) {
    LOG_ERR("dlopen failed: %s", dlerror());
  }
  TSH_CHECK(applet->handle != NULL, TS_EBADMSG);

  // Get the app's own entry point from the dynamic library
  void* applet_main = dlsym(applet->handle, "applet_main");
  TSH_CHECK(applet_main != NULL, TS_EBADMSG);

  bool ok = systask_init(&applet->task, 0, 0, 0, applet);
  TSH_CHECK(ok, TS_ENOMEM);

  // Copy the launch arguments onto the applet stack
  const app_args_t args = {
      .applet_main = applet_main,
      .heap_ptr = data,
      .heap_size = data_size,
      .ipc_buffer_size = header->ipc_buffer_size,
      .high_trust = high_trust,
  };
  void* args_copy = systask_push_data(&applet->task, &args, sizeof(args));
  TSH_CHECK(args_copy != NULL, TS_ENOMEM);

  // Start the task in Core's own app entry point, handing it the launch
  // arguments (including `applet_main`), rather than jumping into
  // `applet_main` directly. Core then sets up the app's global allocator and
  // calls `applet_main` itself.
  void* app_entry = coreapp_get_app_entry();
  TSH_CHECK(app_entry != NULL, TS_EBADMSG);

  ok = systask_push_call(&applet->task, app_entry, (uintptr_t)args_copy, 0, 0);
  TSH_CHECK(ok, TS_ENOMEM);

cleanup:
  if (ts_error(TSH_STATUS)) {
    applet_unload(applet);
  }

  if (filename != NULL) {
    unlink(filename);
    free(filename);
  }

  if (directory != NULL) {
    rmdir(directory);
    free(directory);
  }

  TSH_RETURN;
}

ts_t app_loader_prepare_builtin_applet(const app_descriptor_t* app, void* data,
                                       size_t data_size, applet_t* applet) {
  TSH_DECLARE;

  applet_privileges_t privileges = {0};

  applet_init(applet, &privileges, NULL);

  bool ok = systask_init(&applet->task, 0, 0, 0, applet);
  TSH_CHECK(ok, TS_ENOMEM);

  // Copy the launch arguments onto the applet stack
  const app_args_t args = {
      .applet_main = app->applet_main,
      .heap_ptr = data,
      .heap_size = data_size,
      .ipc_buffer_size = app->ipc_buffer_size,
      .high_trust = app_ring_is_high_trust(app->app_ring),
  };
  void* args_copy = systask_push_data(&applet->task, &args, sizeof(args));
  TSH_CHECK(args_copy != NULL, TS_ENOMEM);

  // Start the task in Core's own app entry point, handing it the launch
  // arguments (including `applet_main`), rather than jumping into
  // `applet_main` directly. Core then sets up the app's global allocator and
  // calls `applet_main` itself.
  void* app_entry = coreapp_get_app_entry();
  TSH_CHECK(app_entry != NULL, TS_EBADMSG);

  ok = systask_push_call(&applet->task, app_entry, (uintptr_t)args_copy, 0, 0);
  TSH_CHECK(ok, TS_ENOMEM);

cleanup:
  if (ts_error(TSH_STATUS)) {
    applet_unload(applet);
  }

  TSH_RETURN;
}
