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

/*
 * Firmware-update consent: the digest an interaction-less upgrade is bound to,
 * and the firmware's check of an offered release before it asks the user. Not
 * secure-mode gated. Both sides (bootloader from a full header, firmware from
 * the parts) must compute bit-identical digests. Built verbatim by the host
 * tests.
 */

// In a host test build these come from its shim header.
#ifndef SEC_IMAGE_SHIMMED
#include <trezor_model.h>
#include <trezor_rtl.h>

#include <sec/boot_header.h>
#include <sec/firmware_manifest.h>
#include <sec/fw_variant.h>
#include <sec/image_hash_conf.h>
#include <sec/update_consent.h>

#ifndef USE_BOOT_UCB
#error "pq_secure_boot needs boot_ucb (boot header is staged via the UCB)"
#endif
#endif

secbool update_consent_digest(const uint8_t *auth, size_t auth_len,
                              const uint8_t *proof, size_t proof_len,
                              const uint8_t *manifest, size_t manifest_len,
                              merkle_proof_node_t *out) {
  if (auth == NULL || auth_len == 0 || proof == NULL || proof_len == 0 ||
      manifest == NULL || manifest_len == 0 || out == NULL) {
    return secfalse;
  }

  IMAGE_HASH_CTX ctx;
  IMAGE_HASH_INIT(&ctx);
  IMAGE_HASH_UPDATE(&ctx, auth, auth_len);
  IMAGE_HASH_UPDATE(&ctx, proof, proof_len);
  IMAGE_HASH_UPDATE(&ctx, manifest, manifest_len);
  IMAGE_HASH_FINAL(&ctx, out->bytes);

  return sectrue;
}

secbool update_consent_digest_from_header(const boot_header_auth_t *hdr,
                                          const uint8_t *manifest,
                                          size_t manifest_len,
                                          merkle_proof_node_t *out) {
  if (hdr == NULL) {
    return secfalse;
  }
  const uint8_t *data = (const uint8_t *)hdr;
  size_t auth_len = 0;
  size_t proof_len = 0;
  if (sectrue !=
          boot_header_auth_check_size(data, hdr->header_size, &auth_len) ||
      sectrue != boot_header_proof_check_size(data + auth_len,
                                              hdr->header_size - auth_len,
                                              &proof_len)) {
    return secfalse;
  }
  return update_consent_digest(data, auth_len, data + auth_len, proof_len,
                               manifest, manifest_len, out);
}

secbool update_consent_prepare(const uint8_t *auth, size_t auth_len,
                               const uint8_t *proof, size_t proof_len,
                               const uint8_t *manifest_bytes,
                               size_t manifest_len,
                               const uint8_t *manifest_proof,
                               size_t manifest_proof_len,
                               update_consent_info_t *info) {
  if (info == NULL) {
    return secfalse;
  }
  memset(info, 0, sizeof(*info));

  // The consent digest hashes auth || proof || manifest, so the host must not
  // choose where one part ends: a shifted split would hash the same bytes
  // while the firmware parses a manifest the bootloader never sees. Each part
  // must be exactly the size its own structure declares, as the bootloader
  // cuts them from the header and the image.
  size_t size = 0;
  if (sectrue != boot_header_auth_check_size(auth, auth_len, &size) ||
      size != auth_len) {
    return secfalse;
  }
  if (sectrue != boot_header_proof_check_size(proof, proof_len, &size) ||
      size != proof_len) {
    return secfalse;
  }
  if (sectrue != firmware_manifest_check_size(manifest_bytes, manifest_len)) {
    return secfalse;
  }
  const merkle_proof_node_t *fw_proof = NULL;
  size_t fw_proof_count = 0;
  if (sectrue != firmware_manifest_proof_parse(manifest_proof,
                                               manifest_proof_len, &fw_proof,
                                               &fw_proof_count)) {
    return secfalse;
  }

  const boot_header_auth_t *hdr = (const boot_header_auth_t *)auth;
  if (hdr->hw_model != HW_MODEL || hdr->hw_revision != HW_REVISION) {
    return secfalse;
  }

  // Fold the variant leaf through its co-path to the boot header's own
  // firmware_root; reads no module code.
  const firmware_manifest_t *manifest =
      (const firmware_manifest_t *)manifest_bytes;
  merkle_proof_node_t root;
  memcpy(root.bytes, hdr->firmware_root.bytes, sizeof(root.bytes));
  if (sectrue != firmware_manifest_authentic(manifest, manifest_len, fw_proof,
                                             fw_proof_count, &root)) {
    return secfalse;
  }

  // Only the manifest is hashed, not its proof -- same as the bootloader.
  if (sectrue != update_consent_digest(auth, auth_len, proof, proof_len,
                                       manifest_bytes, manifest_len,
                                       &info->consent_digest)) {
    return secfalse;
  }

  // The release version decides upgrade / downgrade, as in the bootloader.
  // Official variants carry it as their firmware_version too; refuse a
  // mismatch here, before the user confirms, rather than in the bootloader
  // after. CUSTOM and PRODTEST keep their own numbering.
  if (sectrue != firmware_manifest_release_version_ok(
                     manifest, (const uint8_t *)&hdr->version)) {
    return secfalse;
  }
  const fw_variant_sec_t variant = manifest->firmware_variant;

  // The variant is authenticated (inside the folded manifest).
  const char *vendor = firmware_vendor_str(variant);
  info->vstr_len = MIN(sizeof(info->vstr), strlen(vendor));
  memcpy(info->vstr, vendor, info->vstr_len);

  memcpy(info->release_version, &hdr->version, sizeof(info->release_version));
  memcpy(info->firmware_version, manifest->firmware_version,
         sizeof(info->firmware_version));
  info->firmware_root = root;

  return sectrue;
}
