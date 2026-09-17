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

#ifndef TREZORHAL_BOOTARGS_H
#define TREZORHAL_BOOTARGS_H

#include <sys/bootutils.h>
#include <sys/systask.h>
#include <trezor_types.h>

// Defines boot command processed in bootloader on next reboot
//
// The type is 64 bits wide: firmware and bootloader exchange the command
// through the .boot_command RAM slot and come from different builds, so
// the width is part of their contract.
typedef enum : uint64_t {
  // Default boot sequence
  BOOT_COMMAND_NONE = 0x00000000,
  // Stop and wait for further instructions
  BOOT_COMMAND_STOP_AND_WAIT = 0x0FC35A96,
  // Stop in the bootloader and bring up the host link immediately
  BOOT_COMMAND_STOP_AND_CONNECT = 0x3B7E1C64,
  // Do not ask anything, install an upgrade the user confirmed in firmware
  BOOT_COMMAND_INSTALL_UPGRADE = 0xFA4A5C8D,
  // Continue a two-phase install staged by the bootloader itself (set by the
  // bootloader only; the firmware body may be invalid at this point)
  BOOT_COMMAND_CONTINUE_UPGRADE = 0x6D2F84B1,
  // Show RSOD and wait for user input
  BOOT_COMMAND_SHOW_RSOD = 0x7CD945A0,
  // Wipe the device
  BOOT_COMMAND_WIPE = 0xD965CE36,
  // Factory reset without asking (as the bootloader menu's): erase the
  // firmware and all user data, leaving an empty device; no arguments
  BOOT_COMMAND_FACTORY_RESET = 0xFA541ADC,
  // Reboot the device as if it was powered on
  BOOT_COMMAND_REBOOT = 0xA5C3D4E2,
  // Power off the device
  //
  // The value is wider than 32 bits by mistake. It is kept for simplicity:
  // bootloaders released with it compare all 64 bits, so a 32-bit value
  // written by newer firmware would not match and the device would boot
  // instead of powering off. Changing it needs a compatibility path.
  BOOT_COMMAND_POWER_OFF = 0x24EEE8828,
} boot_command_t;

// Maximum size boot_args array
#define BOOT_ARGS_MAX_SIZE ((size_t)(256 - 8))

typedef union {
  uint8_t raw[BOOT_ARGS_MAX_SIZE];
  // firmware header hash, BOOT_COMMAND_INSTALL_UPGRADE
  uint8_t hash[32];
  // error information, BOOT_COMMAND_SHOW_RSOD
  systask_postmortem_t pminfo;
  // wipe information, BOOT_COMMAND_WIPE
  bootutils_wipe_info_t wipeinfo;
} boot_args_t;

_Static_assert(sizeof(boot_args_t) == BOOT_ARGS_MAX_SIZE,
               "boot_args_t structure is too long");

// Initialize bootargs module after bootloader startup
//
// r11_register is the value of the r11 register at bootloader entry.
// This value is used only on STM32F4 platform. On STM32U5, it is ignored.
void bootargs_init(uint32_t r11_register);

// Configures the boot command and associated arguments for the next reboot.
// The arguments must adhere to the boot_args_t structure layout.
// Args are optional, so NULL with size 0 is allowed.
#ifdef SECURE_MODE
void bootargs_set(boot_command_t command, const void* args, size_t args_size);
#endif

// Returns the last boot command saved during bootloader startup
boot_command_t bootargs_get_command();

// Copies the boot arguments to the destination buffer
void bootargs_get_args(boot_args_t* dest);

#endif  // TREZORHAL_BOOTARGS_H
