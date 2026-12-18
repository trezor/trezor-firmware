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

// App loader of the ARM emulator.
//
// Instead of `dlopen`ing a native host library into the emulator process
// (see app_loader.c), this loader runs the ARMv8-M app image that ships to
// devices as an `armguest` (see sys/armguest.h).
//
// As on the device, the app calls Core's app API directly, executing coreapp
// code on the app's task. So the guest also gets the ARM coreapp code and TLS,
// and the app is started through the coreapp's `coreapp_app_entry`.

#include <trezor_rtl.h>

#include <io/app_arena.h>
#include <io/app_root.h>
#include <sys/applet.h>
#include <sys/armguest.h>
#include <sys/armguest_layout.h>
#include <sys/systask.h>

#include "../app_loader.h"

#include <stdlib.h>

// Guest addresses of the app's RO segment and of its RW, stack and heap
#define GUEST_APP_CODE 0x10000000u
#define GUEST_APP_DATA 0x30000000u

#define PAGE_SIZE 0x1000u
#define MPU_ALIGNMENT 32
#define STACK_ALIGNMENT 8

// As in stm32u5/app_loader.c
#define WATCHDOG_TIMEOUT 5000  // ms

static uint32_t align_up(uint32_t value, uint32_t align) {
  return (value + align - 1) & ~(align - 1);
}

// --------------------------------------------------------------------------
// App image format (see stm32u5/app_loader.c)
// --------------------------------------------------------------------------

typedef struct {
  uint32_t version;
  uint32_t ro_offset;
  uint32_t ro_va;
  uint32_t ro_size;
  uint32_t ro_rel_offset;
  uint32_t ro_rel_size;
  uint32_t rw_va;
  uint32_t rw_size;
  uint32_t rw_rel_offset;
  uint32_t rw_rel_size;
  uint32_t rw_init_offset;
  uint32_t rw_init_size;
  uint32_t stack_size;
  uint32_t heap_size;
  uint32_t entry_va;
  uint32_t runtime_flags;
  uint32_t reserved[16];
} app_code_header_t;

_Static_assert(sizeof(app_code_header_t) == 128,
               "app_code_header_t must be 128 bytes");

// Maximum size of one app memory area; mirrors the device's arena size
// (APP_ARENA_RAM_SIZE on T3W1) rather than the emulator's 64 MB arena.
#define APP_AREA_MAX (384 * 1024)

// --------------------------------------------------------------------------
// App image
// --------------------------------------------------------------------------

static const uint8_t* offset_to_ptr(const app_code_header_t* chdr,
                                    uint32_t offset) {
  return (const uint8_t*)chdr + sizeof(app_code_header_t) + offset;
}

ts_t app_loader_verify_payload(const app_header_t* header, const void* code,
                               size_t code_size) {
  TSH_DECLARE;

  TSH_CHECK_ARG(header != NULL);
  TSH_CHECK_ARG(code != NULL);
  TSH_CHECK_ARG(code_size >= sizeof(app_code_header_t));
  TSH_CHECK(code_size == header->code_size, TS_EBADMSG);

  // Only ARM images: the point of this loader is not to run native code
  TSH_CHECK(header->target_arch == APP_TARGET_ARCH_ARMV8M, TS_EBADMSG);

  const app_code_header_t* chdr = (const app_code_header_t*)code;
  uint64_t raw = code_size - sizeof(app_code_header_t);

  TSH_CHECK(chdr->version == 0, TS_EBADMSG);
  TSH_CHECK((uint64_t)chdr->ro_offset + chdr->ro_size <= raw, TS_EBADMSG);
  TSH_CHECK((uint64_t)chdr->ro_rel_offset + chdr->ro_rel_size <= raw,
            TS_EBADMSG);
  TSH_CHECK((uint64_t)chdr->rw_rel_offset + chdr->rw_rel_size <= raw,
            TS_EBADMSG);
  TSH_CHECK((uint64_t)chdr->rw_init_offset + chdr->rw_init_size <= raw,
            TS_EBADMSG);
  TSH_CHECK((uint64_t)chdr->ro_va + chdr->ro_size <= UINT32_MAX, TS_EBADMSG);
  TSH_CHECK(chdr->rw_va >= chdr->ro_va + chdr->ro_size, TS_EBADMSG);
  TSH_CHECK((uint64_t)chdr->rw_va + chdr->rw_size <= UINT32_MAX, TS_EBADMSG);
  TSH_CHECK(chdr->ro_size <= APP_AREA_MAX, TS_ENOMEM);
  TSH_CHECK(chdr->rw_size < APP_AREA_MAX, TS_ENOMEM);
  TSH_CHECK(chdr->stack_size < APP_AREA_MAX, TS_ENOMEM);
  TSH_CHECK(chdr->heap_size < APP_AREA_MAX, TS_ENOMEM);
  TSH_CHECK(chdr->entry_va >= chdr->ro_va, TS_EBADMSG);
  TSH_CHECK(chdr->entry_va < chdr->ro_va + chdr->ro_size, TS_EBADMSG);
  TSH_CHECK(chdr->runtime_flags == 0, TS_EBADMSG);

cleanup:
  TSH_RETURN;
}

typedef struct {
  uint32_t ro_v_addr, ro_p_addr, ro_size;
  uint32_t rw_v_addr, rw_p_addr, rw_size;
} va_map_t;

// Maps an app virtual address to a guest physical address (0 if outside)
static uint32_t map_va(const va_map_t* map, uint32_t va, uint32_t size) {
  if ((uint64_t)va + size > UINT32_MAX) {
    return 0;
  }
  if (va >= map->rw_v_addr && va + size <= map->rw_v_addr + map->rw_size) {
    return map->rw_p_addr + (va - map->rw_v_addr);
  }
  if (va >= map->ro_v_addr && va + size <= map->ro_v_addr + map->ro_size) {
    return map->ro_p_addr + (va - map->ro_v_addr);
  }
  return 0;
}

typedef enum {
  REL_TYPE_RESET = 0,
  REL_TYPE_SKIP = 1,
  REL_TYPE_SKIP_LONG = 2,
  REL_TYPE_ABS32 = 3,
  REL_TYPE_MOVW_ABS = 4,
  REL_TYPE_MOVT_ABS = 5,
  REL_TYPE_MOVW_MOVT_ABS = 6,
} reloc_type_t;

static uint16_t extract_movx_value(uint32_t instruction) {
  uint16_t imm1 = (instruction >> 10) & 0x1;
  uint16_t imm4 = (instruction >> 0) & 0xF;
  uint16_t imm3 = (instruction >> 28) & 0x7;
  uint16_t imm8 = (instruction >> 16) & 0xFF;
  return (imm4 << 12) | (imm1 << 11) | (imm3 << 8) | imm8;
}

static uint32_t insert_movx_value(uint32_t instruction, uint16_t value) {
  uint16_t imm4 = (value >> 12) & 0xF;
  uint16_t imm1 = (value >> 11) & 0x1;
  uint16_t imm3 = (value >> 8) & 0x7;
  uint16_t imm8 = value & 0xFF;
  instruction = (instruction & ~0x000F) | (imm4 << 0);
  instruction = (instruction & ~0x0400) | (imm1 << 10);
  instruction = (instruction & ~0x70000000) | (imm3 << 28);
  instruction = (instruction & ~0x00FF0000) | (imm8 << 16);
  return instruction;
}

// Same relocation stream as stm32u5/app_loader.c, but the targets are guest
// addresses and the patched words live in host memory backing the guest.
// Relocated places must lie within [lo, hi) (the RO or the RW segment).
static ts_t apply_relocations(armguest_t* g, const void* rel_table,
                              size_t rel_size, const va_map_t* map, uint32_t lo,
                              uint32_t hi) {
  TSH_DECLARE;

  TSH_CHECK(rel_size % sizeof(uint16_t) == 0, TS_EBADMSG);

  const uint16_t* rel_ptr = rel_table;
  const uint16_t* rel_end = rel_ptr + (rel_size / sizeof(uint16_t));
  uint32_t address = 0;

  while (rel_ptr < rel_end) {
    uint16_t entry = *rel_ptr++;
    reloc_type_t type = (entry >> 12) & 0xF;
    uint16_t offset = entry & 0xFFF;

    switch (type) {
      case REL_TYPE_RESET:
        address = 0;
        continue;
      case REL_TYPE_SKIP:
        address += offset;
        continue;
      case REL_TYPE_SKIP_LONG:
        TSH_CHECK(rel_ptr < rel_end, TS_EBADMSG);
        address += ((uint32_t)offset << 16) + *rel_ptr++;
        continue;
      default:
        break;
    }

    address += offset;
    TSH_CHECK(address >= lo && address < hi, TS_EBADMSG);

    uint32_t place = map_va(map, address, sizeof(uint32_t));
    uint32_t* ptr =
        place ? armguest_g2h(g, place, sizeof(uint32_t), false) : NULL;
    TSH_CHECK(ptr != NULL, TS_EBADMSG);

    switch (type) {
      case REL_TYPE_ABS32: {
        uint32_t pa = map_va(map, *ptr, 0);
        TSH_CHECK(pa != 0, TS_EBADMSG);
        *ptr = pa;
      } break;

      case REL_TYPE_MOVT_ABS: {
        TSH_CHECK(rel_ptr < rel_end, TS_EBADMSG);
        uint16_t low = *rel_ptr++;
        uint32_t va = ((uint32_t)extract_movx_value(*ptr) << 16) | low;
        uint32_t pa = map_va(map, va, 0);
        TSH_CHECK(pa != 0, TS_EBADMSG);
        *ptr = insert_movx_value(*ptr, (uint16_t)(pa >> 16));
      } break;

      case REL_TYPE_MOVW_ABS: {
        TSH_CHECK(rel_ptr < rel_end, TS_EBADMSG);
        uint16_t high = *rel_ptr++;
        uint32_t va = extract_movx_value(*ptr) | ((uint32_t)high << 16);
        uint32_t pa = map_va(map, va, 0);
        TSH_CHECK(pa != 0, TS_EBADMSG);
        *ptr = insert_movx_value(*ptr, (uint16_t)(pa & 0xFFFF));
      } break;

      case REL_TYPE_MOVW_MOVT_ABS: {
        uint32_t movt_place =
            map_va(map, address + sizeof(uint32_t), sizeof(uint32_t));
        uint32_t* movt =
            movt_place ? armguest_g2h(g, movt_place, sizeof(uint32_t), false)
                       : NULL;
        TSH_CHECK(movt != NULL, TS_EBADMSG);
        uint32_t va = extract_movx_value(*ptr) |
                      ((uint32_t)extract_movx_value(*movt) << 16);
        uint32_t pa = map_va(map, va, 0);
        TSH_CHECK(pa != 0, TS_EBADMSG);
        *ptr = insert_movx_value(*ptr, (uint16_t)(pa & 0xFFFF));
        *movt = insert_movx_value(*movt, (uint16_t)(pa >> 16));
      } break;

      default:
        TSH_CHECK(false, TS_EBADMSG);
    }
  }

cleanup:
  TSH_RETURN;
}

// Places the app's RO segment and its RW/stack/heap in guest memory,
// relocates it and puts its launch arguments on top of its stack. Returns
// their guest address in `args_addr`.
static ts_t load_app(armguest_t* g, const app_header_t* header,
                     const app_code_header_t* chdr, uint32_t* args_addr) {
  TSH_DECLARE;
  ts_t status;

  // RO segment: read-only for the guest after relocation
  uint8_t* ro = armguest_map(g, GUEST_APP_CODE,
                             align_up(chdr->ro_size, PAGE_SIZE), false);
  TSH_CHECK(ro != NULL, TS_ENOMEM);
  memcpy(ro, offset_to_ptr(chdr, chdr->ro_offset), chdr->ro_size);

  // RW, stack and heap: one region, laid out as in stm32u5/app_loader.c
  va_map_t map = {
      .ro_v_addr = chdr->ro_va,
      .ro_p_addr = GUEST_APP_CODE,
      .ro_size = chdr->ro_size,
      .rw_v_addr = chdr->rw_va,
      .rw_p_addr = GUEST_APP_DATA,
      .rw_size = align_up(chdr->rw_size, STACK_ALIGNMENT),
  };
  uint32_t stack_addr = map.rw_p_addr + map.rw_size;
  uint32_t stack_size = align_up(chdr->stack_size, STACK_ALIGNMENT);
  uint32_t heap_addr = stack_addr + stack_size;
  uint32_t heap_end = align_up(heap_addr + chdr->heap_size, MPU_ALIGNMENT);
  uint32_t data_size = heap_end - GUEST_APP_DATA;
  // On the device, this region follows the code payload in the same arena
  TSH_CHECK(header->code_size <= APP_AREA_MAX &&
                data_size <=
                    APP_AREA_MAX - align_up(header->code_size, MPU_ALIGNMENT),
            TS_ENOMEM);

  uint8_t* rw =
      armguest_map(g, GUEST_APP_DATA, align_up(data_size, PAGE_SIZE), true);
  TSH_CHECK(rw != NULL, TS_ENOMEM);

  status = apply_relocations(g, offset_to_ptr(chdr, chdr->ro_rel_offset),
                             chdr->ro_rel_size, &map, map.ro_v_addr,
                             map.ro_v_addr + map.ro_size);
  TSH_CHECK_OK(status);

  if (chdr->rw_init_size > 0) {
    TSH_CHECK(chdr->rw_init_size <= map.rw_size, TS_EBADMSG);
    memcpy(rw, offset_to_ptr(chdr, chdr->rw_init_offset), chdr->rw_init_size);
  }

  status = apply_relocations(g, offset_to_ptr(chdr, chdr->rw_rel_offset),
                             chdr->rw_rel_size, &map, map.rw_v_addr,
                             map.rw_v_addr + map.rw_size);
  TSH_CHECK_OK(status);

  uint32_t app_main = map_va(&map, chdr->entry_va, 0);
  TSH_CHECK(app_main != 0, TS_EBADMSG);

  // The inbox is allocated out of the app's heap (see app_loader.c)
  TSH_CHECK(header->ipc_buffer_size <= heap_end - heap_addr, TS_ENOMEM);

  // As stm32u5/app_loader.c, copy the launch arguments onto the app's stack
  TSH_CHECK(stack_size >= sizeof(g_app_args_t), TS_ENOMEM);
  *args_addr = stack_addr + stack_size - sizeof(g_app_args_t);
  g_app_args_t* args = armguest_g2h(g, *args_addr, sizeof(g_app_args_t), true);
  TSH_CHECK(args != NULL, TS_ENOMEM);
  *args = (g_app_args_t){
      .applet_main = app_main,
      .heap_ptr = heap_addr,
      .heap_size = heap_end - heap_addr,
      .ipc_buffer_size = header->ipc_buffer_size,
      .high_trust = app_ring_is_high_trust(header->app_ring),
  };

cleanup:
  TSH_RETURN;
}

// --------------------------------------------------------------------------
// Running the app task
// --------------------------------------------------------------------------

typedef struct {
  armguest_t* guest;
  // Coreapp's app entry point and the app's launch arguments
  uint32_t app_entry;
  uint32_t args;
} armapp_t;

// Body of the app task (pushed as the task's first call)
static uintptr_t armapp_run(uintptr_t arg1, uintptr_t arg2, uintptr_t arg3) {
  UNUSED(arg2);
  UNUSED(arg3);
  armapp_t* app = (armapp_t*)arg1;

  // `coreapp_app_entry(&args)` sets up the app and calls its `applet_main`;
  // the app's stack starts below the args. The task's trampoline terminates
  // the task with the returned exit code.
  return armguest_call(app->guest, app->app_entry, app->args, app->args, 0, 0);
}

static void armapp_unload(applet_t* applet) {
  armapp_t* app = applet->handle;
  if (app != NULL) {
    armguest_destroy(app->guest);
    free(app);
  }
  applet->handle = NULL;
}

ts_t app_loader_prepare_applet(const app_header_t* header, void* code,
                               void* data, size_t data_size, applet_t* applet) {
  TSH_DECLARE;
  ts_t status;

  // The guest gets its own memory; the arena's RW buffer is not used.
  UNUSED(data);
  UNUSED(data_size);

  applet_privileges_t privileges = {0};
  applet_init(applet, &privileges, armapp_unload);

  armapp_t* app = calloc(1, sizeof(armapp_t));
  TSH_CHECK(app != NULL, TS_ENOMEM);
  applet->handle = app;

  app->guest = armguest_create(applet);
  TSH_CHECK(app->guest != NULL, TS_ENOMEM);

  armguest_coreapp_t coreapp;
  status = armguest_load_coreapp(app->guest, false, &coreapp);
  TSH_CHECK_OK(status);
  app->app_entry = coreapp.app_entry;
  TSH_CHECK(app->app_entry != 0, TS_EBADMSG);

  status =
      load_app(app->guest, header, (const app_code_header_t*)code, &app->args);
  TSH_CHECK_OK(status);

  bool ok = armguest_enable_watchdog(app->guest, WATCHDOG_TIMEOUT);
  TSH_CHECK(ok, TS_ENOMEM);

  ok = systask_init(&applet->task, 0, 0, 0, applet);
  TSH_CHECK(ok, TS_ENOMEM);

  ok = systask_push_call(&applet->task, armapp_run, (uintptr_t)app, 0, 0);
  TSH_CHECK(ok, TS_ENOMEM);

cleanup:
  if (ts_error(TSH_STATUS)) {
    applet_unload(applet);
  }
  TSH_RETURN;
}
