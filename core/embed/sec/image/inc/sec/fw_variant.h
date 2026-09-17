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

#include <trezor_types.h>

/**
 * Firmware variant, narrow form: the legacy `vendor_header.fw_type` byte and
 * the storage-salt input (secret_key_storage_salt). With pq_secure_boot it is
 * only ever the OUTPUT of fw_variant_to_fw_type; everything stored or compared
 * there uses the hardened fw_variant_sec_t codewords below.
 *
 * !!! Do not modify existing values. Only add new ones if needed.
 */
typedef enum {
  // No firmware; the reserved value in legacy vendor headers
  FW_VARIANT_NONE = 0,
  // Custom (unsafe) firmware; with pq_secure_boot the unofficial app slot
  FW_VARIANT_CUSTOM = 1,
  // Trezor Universal firmware
  FW_VARIANT_UNIVERSAL = 2,
  // Trezor Bitcoin-only firmware
  FW_VARIANT_BITCOIN_ONLY = 3,
  // Factory tester firmware
  FW_VARIANT_PRODTEST = 4,
  // Trezor CA firmware; legacy vendor headers only, no hardened codeword
  FW_VARIANT_CA = 5,
} fw_variant_t;

/**
 * Hardened firmware variant, stored as-is in both the authenticated manifest
 * and boot_header_unauth_t.firmware_type. fw_variant_t values are one bit flip
 * apart (CUSTOM(1) -> BITCOIN_ONLY(3), NONE(0) -> PRODTEST(4)); these RM(1,5)
 * codewords are >= 16 flips apart and from 0x00000000 / 0xFFFFFFFF, so
 * zeroed, erased or torn memory decodes to INVALID. FIH: never compare a
 * codeword against a narrow FW_VARIANT_* value (compiles, always false).
 */
typedef uint32_t fw_variant_sec_t;
#define FW_VARIANT_SEC_INVALID 0x00000000U /**< not a variant */
#define FW_VARIANT_SEC_NONE 0xCCCCCCCCU    /**< empty: no firmware installed */
#define FW_VARIANT_SEC_CUSTOM 0x33333333U
#define FW_VARIANT_SEC_UNIVERSAL 0x5A5A5A5AU
#define FW_VARIANT_SEC_BITCOIN_ONLY 0xA5A5A5A5U
#define FW_VARIANT_SEC_PRODTEST 0x66666666U

/** Display name for a hardened variant ("Trezor", "Trezor Bitcoin-only", or
 *  an UNSAFE marker). Must agree with the bootloader's tree_vendor_str. Never
 *  returns NULL. */
const char* firmware_vendor_str(fw_variant_sec_t variant);

/** The ONLY narrowing to fw_variant_t, for the storage KDF
 *  (secret_key_storage_salt). Returns FW_VARIANT_NONE for INVALID. */
fw_variant_t fw_variant_to_fw_type(fw_variant_sec_t variant);

/** Positive allow-list: sectrue only for a recognized official variant. */
secbool fw_variant_is_official(fw_variant_sec_t variant);

/** sectrue only for FW_VARIANT_SEC_CUSTOM. To grant privileges use
 *  fw_variant_is_official(), never !is_custom. */
secbool fw_variant_is_custom(fw_variant_sec_t variant);

/** sectrue only for one of the four real image variants; NONE and INVALID
 *  both return secfalse. */
secbool fw_variant_is_set(fw_variant_sec_t variant);
