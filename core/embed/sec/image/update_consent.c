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
 * Firmware-update consent: the digest an interaction-less upgrade is bound to.
 * Not secure-mode gated. Both sides (bootloader from a full header, firmware
 * from the parts) must compute bit-identical digests. Built verbatim by the
 * host tests.
 */

#include <sec/boot_header.h>
#include <sec/firmware_manifest.h>
#include <sec/image_hash_conf.h>
#include <sec/update_consent.h>

secbool update_consent_compute_digest(const boot_header_auth_t *auth,
                                      const boot_header_merkle_proof_t *proof,
                                      const firmware_manifest_t *manifest,
                                      update_consent_digest_t *out) {
  if (auth == NULL || proof == NULL || manifest == NULL || out == NULL) {
    return secfalse;
  }

  IMAGE_HASH_CTX ctx;
  IMAGE_HASH_INIT(&ctx);
  IMAGE_HASH_UPDATE(&ctx, (const uint8_t *)auth, auth->auth_size);
  IMAGE_HASH_UPDATE(&ctx, (const uint8_t *)proof,
                    boot_header_merkle_proof_size(proof));
  IMAGE_HASH_UPDATE(&ctx, (const uint8_t *)manifest,
                    firmware_manifest_size(manifest));
  IMAGE_HASH_FINAL(&ctx, out->bytes);

  return sectrue;
}
