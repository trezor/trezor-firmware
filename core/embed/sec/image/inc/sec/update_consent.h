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

#include <sec/boot_header.h>
#include <sec/firmware_manifest.h>
#include <sec/image_hash_conf.h>
#include <sec/merkle.h>

// Firmware-update consent: the digest an interaction-less upgrade is bound
// to. Not secure-mode gated: the firmware computes it from the parts the host
// sends, the bootloader from the full header it received, and both must get
// bit-identical results.

/** Consent digest: H(boot header auth || boot header proof || manifest). */
typedef struct {
  uint8_t bytes[IMAGE_HASH_DIGEST_LENGTH];
} update_consent_digest_t;

/**
 * @brief Consent digest of an interaction-less upgrade:
 *        H(boot header auth || boot header proof || firmware manifest), the
 *        manifest without its own proof. Firmware and bootloader must both
 *        use this. The unauth part is excluded on purpose (signatures, and
 *        firmware_type, which the bootloader rewrites). The bootloader code
 *        is pinned through the proof: it folds to the signed root only from
 *        the leaf over that exact code.
 *
 * Each part is hashed at the size its own structure declares, so the caller
 * must pass parts it has already checked: the auth part at `auth_size`, the
 * proof at `boot_header_merkle_proof_size`, the manifest at
 * `firmware_manifest_size`.
 *
 * @param auth Boot header authenticated part
 * @param proof Boot header Merkle proof
 * @param manifest Firmware manifest
 * @param out Receives the digest
 * @return sectrue on success
 */
secbool update_consent_compute_digest(const boot_header_auth_t* auth,
                                      const boot_header_merkle_proof_t* proof,
                                      const firmware_manifest_t* manifest,
                                      update_consent_digest_t* out);
