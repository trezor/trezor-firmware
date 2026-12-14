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

#include <rtl/crypto_helpers.h>

#define APP_HEADER_MAGIC 0x415A5254  // "TRZA" in ASCII

#define APP_TARGET_ARCH_ARMV8M 0
#define APP_TARGET_ARCH_X86_64 1

#define APP_HEADER_MAX_ID_LEN 32U
#define APP_HEADER_MAX_NAME_LEN 32U
#define APP_HEADER_MAX_VENDOR_LEN 32U
#define APP_HEADER_CURVES_MAX_LEN 64U
#define APP_HEADER_PATHS_MAX_LEN 256U

#define APP_HEADER_MAX_SIZE 512U

/** Header of an app file */
typedef struct {
  /** Magic number to identify the file format */
  uint32_t magic;
  /** Header size in bytes */
  uint32_t header_size;
  /** Unique identifier of the app (utf-8 encoded, zero-padded) */
  char id[APP_HEADER_MAX_ID_LEN];
  /** App name (utf-8 encoded, zero-padded) */
  char app_name[APP_HEADER_MAX_NAME_LEN];
  /** Vendor name (utf-8 encoded, zero-padded) */
  char vendor_name[APP_HEADER_MAX_VENDOR_LEN];
  /** Target model identifier (or zeros for universal apps) */
  uint8_t model[4];
  /** App version as major.minor.patch.build bytes */
  uint32_t version;
  /** SDK version used to build the app. */
  uint32_t sdk_version;
  /** ABI version used to build the app. */
  uint8_t abi_version;
  /** Target architecture of the binary payload (e.g., ARMV8M, X86_64) */
  uint8_t target_arch;
  /** Application privilege ring */
  uint8_t app_ring;
  /** Application language */
  uint8_t language;
  /** Size of the binary payload in bytes. */
  uint32_t code_size;
  /** Size of RAM required by the app (includes stack, heap, and static data) */
  uint32_t data_size;
  /** Head hash of the application chunk chain */
  sha256_digest_t chunk_hash;
  /** Size of each chunk of the payload in bytes */
  uint16_t chunk_size;
  /** Reserved for future use */
  uint16_t reserved2;
  /** Allowed curves (e.g., secp256k1, ed25519)
   * (array of null-terminated strings, zero-padded) */
  char curves[APP_HEADER_CURVES_MAX_LEN];
  /** Allowed BIP32 path prefixes
   * (array of null-terminated strings, zero-padded) */
  char paths[APP_HEADER_PATHS_MAX_LEN];
  /** Size of the app's IPC inbox in bytes (allocated from its heap) */
  uint32_t ipc_buffer_size;

} app_header_t;

/** Descriptor of a built-in app */
typedef struct {
  /** Unique identifier of the app (utf-8 encoded, zero-padded) */
  char id[APP_HEADER_MAX_ID_LEN];
  /** App name (utf-8 encoded, zero-padded) */
  char app_name[APP_HEADER_MAX_NAME_LEN];
  /** Vendor name (utf-8 encoded, zero-padded) */
  char vendor_name[APP_HEADER_MAX_VENDOR_LEN];
  /** App version as major.minor.patch.build bytes */
  uint32_t version;

  /** Entry point of the applet */
  void* applet_main;
  /** Stack size required by the applet */
  uint32_t stack_size;
  /** Heap size required by the applet */
  uint32_t heap_size;
  /** Size of the app's IPC inbox in bytes (allocated from its heap) */
  uint32_t ipc_buffer_size;

  /** Application privilege ring */
  uint8_t app_ring;
  /** Reserved for future use */
  uint8_t rfu;
  /** Allowed curves (e.g., secp256k1, ed25519)
   * (array of null-terminated strings, zero-padded) */
  char curves[APP_HEADER_CURVES_MAX_LEN];
  /** Allowed BIP32 path prefixes
   * (array of null-terminated strings, zero-padded) */
  char paths[APP_HEADER_PATHS_MAX_LEN];

} app_descriptor_t;

_Static_assert(
    sizeof(app_header_t) == 488,
    "app_header_t layout changed; the image format is not compatible");

_Static_assert(sizeof(app_header_t) <= APP_HEADER_MAX_SIZE,
               "app_header_t exceeds APP_HEADER_MAX_SIZE");

// The descriptor is copied into the same buffer as the header. Rust mirrors
// it as `trezor_app_sdk::structs::AppDescriptor` and asserts the same sizes.
_Static_assert(sizeof(app_descriptor_t) <= APP_HEADER_MAX_SIZE,
               "app_descriptor_t must fit in APP_HEADER_MAX_SIZE");
_Static_assert(
    sizeof(app_descriptor_t) == (sizeof(void*) == 4 ? 440 : 448),
    "app_descriptor_t layout changed; update AppDescriptor in the SDK");

/**
 * @brief Verifies the header of an application image for integrity and
 * correctness.
 *
 * Verifies the header of the image if it is a valid (e.g. correct
 * magic, supported ABI version, etc.)
 *
 * @param header_ptr Pointer to the application header to verify
 * @param header_size Size of the application header in bytes
 *
 * @return const app_header_t* Pointer to the verified header, or NULL if the
 * header is invalid.
 */
const app_header_t* app_header_verify(const void* header_ptr,
                                      size_t header_size);

/**
 * @brief Calculates the Merkle root of an application image header and its
 * Merkle proof.
 *
 * @param header Pointer to the application header
 * @param proof Pointer to the Merkle proof nodes (array of sha256_digest_t)
 * @param proof_size Size of the Merkle proof in bytes (must be a multiple of
 * sizeof(sha256_digest_t))
 * @param root Pointer to the output buffer for the calculated Merkle root
 * @return ts_t Status code indicating success or failure
 */
ts_t app_header_calc_merkle_root(const app_header_t* header,
                                 const sha256_digest_t* proof,
                                 size_t proof_size, sha256_digest_t* root);

/**
 * @brief Verifies the signature of an application image header.
 *
 * @param header Pointer to the application header
 * @param proof Pointer to the Merkle proof nodes (array of sha256_digest_t)
 * @param proof_size Size of the Merkle proof in bytes (must be a multiple of
 * sizeof(sha256_digest_t))
 * @param valid Pointer to a secbool variable that will be set to sectrue if the
 * signature is valid, or secfalse otherwise.
 *
 * @return ts_t Status code indicating whether the signature verification
 *  completed or not (e.g., due to an error). The actual validity of the
 * signature is indicated by the value of the `valid` parameter.
 */
ts_t app_header_verify_signature(const app_header_t* header,
                                 const sha256_digest_t* proof,
                                 size_t proof_size, secbool* valid);

/**
 * @brief Retrieves the application privilege ring from the app header.
 *
 * @param header_ptr Pointer to the application header.
 * @param header_size Size of the application header in bytes.
 * @param app_ring Pointer to the output variable for the application privilege
 * ring.
 *
 * @return ts_t Status code indicating success or failure.
 */
ts_t app_header_get_app_ring(const void* header_ptr, size_t header_size,
                             uint8_t* app_ring);
