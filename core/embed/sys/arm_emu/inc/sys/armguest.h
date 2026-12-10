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

// ARM emulator guest: an unprivileged task (the coreapp or an extapp) that
// runs as ARMv8-M code in a Unicorn Cortex-M33.
//
// The guest has its own 32-bit address space, backed by host memory. It
// leaves the CPU only through `svc` syscalls, which are passed to the
// emulator's kernel (`arm_syscall_handler()`); every guest pointer a syscall
// takes is translated and checked with `armguest_g2h()`.

#include <trezor_types.h>

#include <sys/applet.h>

typedef struct armguest armguest_t;

// Creates a guest for `applet`, without any memory mapped yet.
armguest_t* armguest_create(applet_t* applet);

// Releases the guest and the memory it allocated.
void armguest_destroy(armguest_t* g);

// Applet the guest runs as.
applet_t* armguest_applet(armguest_t* g);

// Maps `size` bytes of new, zeroed memory at `guest` (both page aligned):
// writable and execute-never (RAM), or read-only and executable (code).
// Returns the host memory backing it, or NULL on failure.
void* armguest_map(armguest_t* g, uint32_t guest, uint32_t size, bool writable);

// Whether the 4 bytes at `guest` lie in the guest's code, as
// `probe_execute_access()` checks a function pointer on hardware.
bool armguest_is_code(armguest_t* g, uint32_t guest);

// Translates the guest range [guest, guest + size) to host memory.
// Returns NULL if the range does not lie within one mapped region, or is not
// writable and `write` is set.
void* armguest_g2h(armguest_t* g, uint32_t guest, size_t size, bool write);

// Guest address of the host memory [host, host + size) if it already lies in
// guest memory (e.g. a message in the guest's IPC inbox), or 0.
uint32_t armguest_h2g(armguest_t* g, const void* host, size_t size);

// Makes the host memory [host, host + size) accessible to the guest, writable
// only with `writable`, never executable, and returns its guest address (0 on
// failure). Used for kernel memory the guest gets pointers to (the
// framebuffer, the translations blob). Maps whole host pages: the guest also
// gets the rest of their memory.
uint32_t armguest_expose(armguest_t* g, const void* host, size_t size,
                         bool writable);

// Coreapp image information (its `coreapp_header_t`)
typedef struct {
  uint32_t startup;
  uint32_t stack_start;
  uint32_t stack_size;
  uint32_t tls_start;
  uint32_t tls_size;
  uint32_t app_entry;
  // With `full`: the firmware image as flashed (its loadable segments at
  // their load addresses), at `image_addr`; to be freed by the caller
  uint8_t* image;
  uint32_t image_addr;
  size_t image_size;
} armguest_coreapp_t;

// Maps the ARM coreapp image (an ELF of an ARM firmware build: by default
// `arm-emu-coreapp.elf` next to the emulator executable, or
// `TREZOR_ARM_COREAPP`) into the guest at its link addresses, and fills `info`
// from its header.
//
// With `full`, maps the whole coreapp (its code and RAM). Otherwise maps only
// what an extapp task may access on hardware: the coreapp code and its TLS.
ts_t armguest_load_coreapp(armguest_t* g, bool full, armguest_coreapp_t* info);

// Calls the Thumb function at `entry` with `r0`-`r2` on the stack `sp`
// (aligned down to 8 bytes) and runs the guest until the function returns
// (or, for a callback, returns with `SYSCALL_RETURN_FROM_CALLBACK`).
// Re-entrant: a syscall handler may call back into the guest. Returns the
// function's result.
//
// If the guest faults or makes a syscall it may not make, the task is
// terminated with a fatal error, as on hardware; the call does not return.
uint32_t armguest_call(armguest_t* g, uint32_t entry, uint32_t sp, uint32_t r0,
                       uint32_t r1, uint32_t r2);

// Enables the watchdog before the guest runs: the guest is terminated (with
// a fatal error) if it runs `timeout_ms` without yielding to the kernel (see
// `armguest_watchdog_kick()`), as `systask_enable_watchdog()` does on
// hardware; never within a syscall or a callback from it. Returns false on
// failure.
bool armguest_enable_watchdog(armguest_t* g, uint32_t timeout_ms);

// Restarts the watchdog; called when the guest has yielded to the kernel.
void armguest_watchdog_kick(armguest_t* g);

// Current guest stack pointer (for calling back into the guest).
uint32_t armguest_sp(armguest_t* g);

// True while a syscall handler is calling back into the guest.
bool armguest_in_callback(armguest_t* g);

// Handles a guest syscall; implemented by the emulator's kernel.
//
// `args` holds r0-r5; results are returned in `args[0]` and `args[1]`.
// Returns false if the syscall is not allowed or an argument is invalid.
bool arm_syscall_handler(armguest_t* g, uint32_t number, uint32_t* args);
