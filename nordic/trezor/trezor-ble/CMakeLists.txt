#
# Copyright (c) 2018 Nordic Semiconductor
#
# SPDX-License-Identifier: LicenseRef-Nordic-5-Clause
#
cmake_minimum_required(VERSION 3.20.0)

find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})
project(NONE)

add_compile_definitions(__BSD_VISIBLE=1)

# NORDIC SDK APP START
target_sources(app PRIVATE
        src/main.c
        src/ble/connection.c
        src/ble/advertising.c
        src/ble/ble_management.c
        src/ble/service.c
        src/ble/bonds.c
        src/ble/pairing.c
        src/ble/ble.c
        src/management/management.c
        src/prodtest/prodtest.c
        src/trz_comm/uart.c
        src/trz_comm/spi.c
        src/trz_comm/trz_comm.c
        src/signals/signals.c
        src/test_mode/test_mode.c
        src/test_mode/test_shell.c
        src/test_mode/rf_steps.c
        ../radio_test/src/radio_test.c
        ../radio_test/src/radio_cmd.c
        src/trezor-crypto/hmac.c
        src/trezor-crypto/sha2.c
        src/trezor-crypto/memzero.c
)

if(CONFIG_TRZ_CONSOLE OR CONFIG_TRZ_DEBUG_LINK)
  target_sources(app PRIVATE src/ble/aux_chan.c)
endif()
target_sources_ifdef(CONFIG_TRZ_CONSOLE app PRIVATE src/ble/console.c)
target_sources_ifdef(CONFIG_TRZ_DEBUG_LINK app PRIVATE src/ble/debug.c)

include_directories(src/signals/inc)
include_directories(src/trz_comm/inc)
include_directories(src/ble/inc)
include_directories(src/management/inc)
include_directories(src/prodtest/inc)
include_directories(src/test_mode/inc)
include_directories(../radio_test/src)
include_directories(src/trezor-crypto)

# NORDIC SDK APP END

zephyr_library_include_directories(.)
