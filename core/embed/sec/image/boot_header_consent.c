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
 * Interaction-less upgrade consent over the boot header's auth part and
 * proof. Unlike the rest of the boot header (boot_header.c), not secure-mode
 * gated: the firmware computes the digest too, from the parts the host sends
 * it. Built verbatim by the host tests. Both sides (bootloader from a full
 * header, firmware from the parts) must compute bit-identical results.
 */

// In a host test build these come from its shim header.
#ifndef SEC_IMAGE_SHIMMED
#include <sec/boot_header.h>
#include <sec/image_hash_conf.h>
#endif

secbool boot_header_auth_check_size(const uint8_t* data, size_t len,
                                    size_t* out_size) {
  if (data == NULL || out_size == NULL) {
    return secfalse;
  }
  if (len < sizeof(boot_header_auth_t)) {
    return secfalse;
  }

  const boot_header_auth_t* hdr = (const boot_header_auth_t*)data;
  if (hdr->magic != BOOT_HEADER_MAGIC_TRZQ) {
    return secfalse;
  }
  // Same floor boot_header_auth_get enforces.
  if (hdr->auth_size < sizeof(boot_header_auth_t) || hdr->auth_size > len) {
    return secfalse;
  }

  *out_size = hdr->auth_size;
  return sectrue;
}

secbool boot_header_proof_check_size(const uint8_t* data, size_t len,
                                     size_t* out_size) {
  if (data == NULL || out_size == NULL) {
    return secfalse;
  }
  if (len < sizeof(boot_header_merkle_proof_t)) {
    return secfalse;
  }

  const boot_header_merkle_proof_t* proof =
      (const boot_header_merkle_proof_t*)data;
  if (proof->node_count > BOOT_HEADER_MERKLE_PROOF_MAXLEN) {
    return secfalse;
  }
  const size_t proof_size = boot_header_merkle_proof_size(proof);
  if (proof_size > len) {
    return secfalse;
  }

  *out_size = proof_size;
  return sectrue;
}

secbool boot_header_consent_digest(const uint8_t* auth, size_t auth_len,
                                   const uint8_t* proof, size_t proof_len,
                                   const uint8_t* manifest, size_t manifest_len,
                                   merkle_proof_node_t* out) {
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

secbool boot_header_consent_digest_header(const boot_header_auth_t* hdr,
                                          const uint8_t* manifest,
                                          size_t manifest_len,
                                          merkle_proof_node_t* out) {
  if (hdr == NULL) {
    return secfalse;
  }
  const uint8_t* data = (const uint8_t*)hdr;
  size_t auth_len = 0;
  size_t proof_len = 0;
  if (sectrue !=
          boot_header_auth_check_size(data, hdr->header_size, &auth_len) ||
      sectrue != boot_header_proof_check_size(data + auth_len,
                                              hdr->header_size - auth_len,
                                              &proof_len)) {
    return secfalse;
  }
  return boot_header_consent_digest(data, auth_len, data + auth_len, proof_len,
                                    manifest, manifest_len, out);
}
