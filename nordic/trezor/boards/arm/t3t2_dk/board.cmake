# Copyright (c) 2025 Nordic Semiconductor ASA
# SPDX-License-Identifier: LicenseRef-Nordic-5-Clause

if(CONFIG_SOC_NRF54LS05B_CPUAPP)
  board_runner_args(jlink "--device=nRF54LS05B_M33" "--speed=4000")
  # pyOCD has no nRF54LS05B target: connect as nrf54l, program RRAM via the user script
  board_runner_args(pyocd "--target=nrf54l"
    "--tool-opt=--script=${CMAKE_CURRENT_LIST_DIR}/support/pyocd_nrf54ls05b.py"
    "--tool-opt=-Oauto_unlock=false")
endif()

include(${ZEPHYR_BASE}/boards/common/nrfutil.board.cmake)
include(${ZEPHYR_BASE}/boards/common/jlink.board.cmake)
include(${ZEPHYR_BASE}/boards/common/pyocd.board.cmake)
