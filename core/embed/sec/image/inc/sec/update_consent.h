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
#include <sec/merkle.h>

// Firmware-update consent: the digest an interaction-less upgrade is bound
// to. Not secure-mode gated: the firmware computes it from the parts the host
// sends, the bootloader from the full header it received, and both must get
// bit-identical results.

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
secbool update_consent_digest(const uint8_t* auth, size_t auth_len,
                              const uint8_t* proof, size_t proof_len,
                              const uint8_t* manifest, size_t manifest_len,
                              merkle_proof_node_t* out);

/**
 * @brief update_consent_digest over a full boot header, as the
 *        bootloader holds it: cuts the auth part and the proof from it.
 *
 * @param hdr Boot header (auth part, proof, then the unauth part)
 * @param manifest Firmware manifest bytes
 * @param manifest_len Manifest length (`firmware_manifest_size`)
 * @param out Receives the digest
 * @return sectrue on success
 */
secbool update_consent_digest_from_header(const boot_header_auth_t* hdr,
                                          const uint8_t* manifest,
                                          size_t manifest_len,
                                          merkle_proof_node_t* out);
