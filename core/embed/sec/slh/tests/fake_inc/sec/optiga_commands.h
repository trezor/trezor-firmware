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

// Host tests of slh_fault_store_optiga.c (test_fault_store.c): the Optiga
// commands it uses, served by a model of the counter and the data object.

#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef enum { OPTIGA_SUCCESS = 0, OPTIGA_ERR = 1 } optiga_result;

typedef enum {
  OPTIGA_OID_COUNTER = 0xE120,
  OPTIGA_OID_BIG_DATA = 0xF1E0,
} optiga_oid;

optiga_result optiga_get_data_object(uint16_t oid, bool get_metadata,
                                     uint8_t *data, size_t max_data_size,
                                     size_t *data_size);
optiga_result optiga_set_data_object(uint16_t oid, bool set_metadata,
                                     const uint8_t *data, size_t data_size);
optiga_result optiga_count_data_object(uint16_t oid, uint8_t count);
optiga_result optiga_reset_counter(uint16_t oid, uint32_t limit);
