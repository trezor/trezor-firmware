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
#include <sec/image_hash_conf.h>
#include <sec/merkle.h>

// Firmware-update consent: the digest an interaction-less upgrade is bound
// to, and the check the firmware runs on an offered release before asking the
// user. Not secure-mode gated: the firmware computes the digest from the
// parts the host sends, the bootloader from the full header it received, and
// both must get bit-identical results.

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
 * @param auth Boot header authenticated part
 * @param auth_len Its length (`auth_size`)
 * @param proof Boot header Merkle proof
 * @param proof_len Its length (`boot_header_merkle_proof_size`)
 * @param manifest Firmware manifest bytes as received
 * @param manifest_len Manifest length (`firmware_manifest_size`)
 * @param out Receives the digest
 * @return sectrue on success
 */
secbool update_consent_compute_digest(const uint8_t* auth, size_t auth_len,
                                      const uint8_t* proof, size_t proof_len,
                                      const uint8_t* manifest,
                                      size_t manifest_len,
                                      update_consent_digest_t* out);

/**
 * @brief update_consent_compute_digest over a full boot header, as the
 *        bootloader holds it: cuts the auth part and the proof from it.
 *
 * @param hdr Boot header (auth part, proof, then the unauth part)
 * @param manifest Firmware manifest bytes
 * @param manifest_len Manifest length (`firmware_manifest_size`)
 * @param out Receives the digest
 * @return sectrue on success
 */
secbool update_consent_compute_digest_from_header(const boot_header_auth_t* hdr,
                                                  const uint8_t* manifest,
                                                  size_t manifest_len,
                                                  update_consent_digest_t* out);

/** What the firmware shows and returns for an offered Merkle-tree release. */
typedef struct {
  // vendor string, derived from the authenticated firmware variant
  uint8_t vstr[64];
  size_t vstr_len;
  // release version, from the boot header (major, minor, patch, build): one
  // per release, signed; what upgrade decisions compare
  uint8_t release_version[4];
  // firmware version, from the offered variant's manifest: the number shown
  // (as in the bootloader's confirm); equals `release_version` for universal /
  // bitcoin-only, differs for CUSTOM and PRODTEST
  uint8_t firmware_version[4];
  // firmware_root, as the bootloader's confirm screen shows it
  merkle_proof_node_t firmware_root;
  // consent digest for reboot_and_upgrade
  update_consent_digest_t consent_digest;
} update_consent_info_t;

/**
 * @brief Prepares the consent for a Merkle-tree release offered by the host:
 *        checks it and returns what the firmware shows and the digest it
 *        hands to reboot_and_upgrade.
 *
 * The release comes as the parts the consent digest covers: the boot
 * header's auth part and Merkle proof (no signatures), and the firmware
 * manifest and its Merkle proof. Each must be exactly its own structure's
 * size. Runs unprivileged over host bytes; the signature is NOT checked (that
 * needs the bootloader code), so this is self-consistency, not authenticity
 * -- the bootloader recomputes the digest before installing.
 *
 * @param auth Boot header authenticated part (boot_header_auth_t)
 * @param auth_len Its length, must equal its auth_size
 * @param proof Boot header Merkle proof (boot_header_merkle_proof_t)
 * @param proof_len Its length
 * @param manifest_bytes Firmware manifest (firmware_manifest_t)
 * @param manifest_len Its length, must equal firmware_manifest_size
 * @param manifest_proof Firmware Merkle proof (firmware_manifest_proof_t)
 * @param manifest_proof_len Its length
 * @param info Filled on success
 * @return sectrue if all parts are well-formed, target this model and the
 *         manifest folds to the boot header's firmware_root
 */
secbool __wur update_consent_prepare(const uint8_t* auth, size_t auth_len,
                                     const uint8_t* proof, size_t proof_len,
                                     const uint8_t* manifest_bytes,
                                     size_t manifest_len,
                                     const uint8_t* manifest_proof,
                                     size_t manifest_proof_len,
                                     update_consent_info_t* info);
