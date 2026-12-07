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

#ifdef USE_OPTIGA

#include <trezor_model.h>
#include <trezor_rtl.h>

#include <rtl/cli.h>
#include <sec/optiga_commands.h>
#include <sec/optiga_transport.h>
#include <sec/secret_keys.h>

#include "aes/aes.h"
#include "common.h"
#include "der.h"
#include "ecdsa.h"
#include "memzero.h"
#include "nist256p1.h"
#include "rand.h"
#include "sha2.h"

#include "prodtest_optiga.h"

#ifdef USE_STORAGE_HWKEY
#include <sec/secure_aes.h>
#endif

#define OID_CERT_INF (OPTIGA_OID_CERT + 0)
#define OID_CERT_DEV (OPTIGA_OID_CERT + 1)
#define OID_CERT_FIDO (OPTIGA_OID_CERT + 2)
#define OID_KEY_DEV (OPTIGA_OID_ECC_KEY + 0)
#define OID_KEY_FIDO (OPTIGA_OID_ECC_KEY + 2)
#define OID_KEY_PAIRING OPTIGA_OID_PTFBIND_SECRET
#define OID_TRUST_ANCHOR (OPTIGA_OID_CA_CERT + 0)
#define UNRECOGNIZED_STR "UNRECOGNIZED"

// Data object access conditions.
static const optiga_metadata_item ACCESS_PAIRED =
    OPTIGA_ACCESS_CONDITION(OPTIGA_ACCESS_COND_CONF, OID_KEY_PAIRING);
static const optiga_metadata_item KEY_USE_SIGN =
    OPTIGA_META_VALUE(OPTIGA_KEY_USAGE_SIGN);
static const optiga_metadata_item TYPE_PTFBIND =
    OPTIGA_META_VALUE(OPTIGA_DATA_TYPE_PTFBIND);

static bool set_metadata(cli_t* cli, uint16_t oid,
                         const optiga_metadata* metadata, bool report_error) {
  uint8_t serialized[OPTIGA_MAX_METADATA_SIZE] = {0};
  size_t size = 0;
  optiga_result ret = optiga_serialize_metadata(metadata, serialized,
                                                sizeof(serialized), &size);
  if (OPTIGA_SUCCESS != ret) {
    if (report_error) {
      cli_error(cli, PRODTEST_ERR_OPTIGA_SET_META_SERIALIZE,
                "optiga_serialize_metadata error %d for OID 0x%04x.", ret, oid);
    }
    return false;
  }

  optiga_set_data_object(oid, true, serialized, size);

  ret =
      optiga_get_data_object(oid, true, serialized, sizeof(serialized), &size);
  if (OPTIGA_SUCCESS != ret) {
    if (report_error) {
      cli_error(cli, PRODTEST_ERR_OPTIGA_SET_META_GET,
                "optiga_get_metadata error %d for OID 0x%04x.", ret, oid);
    }
    return false;
  }

  optiga_metadata metadata_stored = {0};
  ret = optiga_parse_metadata(serialized, size, &metadata_stored);
  if (OPTIGA_SUCCESS != ret) {
    if (report_error) {
      cli_error(cli, PRODTEST_ERR_OPTIGA_SET_META_PARSE,
                "optiga_parse_metadata error %d.", ret);
    }
    return false;
  }

  if (!optiga_compare_metadata(metadata, &metadata_stored)) {
    if (report_error) {
      cli_error(cli, PRODTEST_ERR_OPTIGA_SET_META_COMPARE,
                "optiga_compare_metadata failed.");
    }
    return false;
  }

  return true;
}

void prodtest_optiga_pair(cli_t* cli) {
  if (cli_arg_count(cli) > 0) {
    cli_error_arg_count(cli);
    return;
  }

  uint8_t pairing_secret[OPTIGA_PAIRING_SECRET_SIZE] = {0};

  // Load the pairing secret from the flash memory.
  if (sectrue != secret_key_optiga_pairing(pairing_secret)) {
    cli_error(cli, PRODTEST_ERR_OPTIGA_PAIR_SECRET,
              "`secret_key_optiga_pairing` failed. You have to call "
              "`secrets_write` first.");
    goto cleanup;
  }

  // Execute the handshake to verify whether the secret is stored in Optiga.
  if (OPTIGA_SUCCESS !=
      optiga_sec_chan_handshake(pairing_secret, sizeof(pairing_secret))) {
    optiga_soft_reset();
    optiga_open_application();

    // Enable writing the pairing secret to OPTIGA.
    optiga_metadata metadata = {0};
    metadata.change = OPTIGA_META_ACCESS_ALWAYS;
    metadata.execute = OPTIGA_META_ACCESS_ALWAYS;
    metadata.data_type = TYPE_PTFBIND;
    (void)set_metadata(cli, OID_KEY_PAIRING, &metadata,
                       false);  // Ignore result.

    // Store the pairing secret in OPTIGA.
    if (OPTIGA_SUCCESS != optiga_set_data_object(OID_KEY_PAIRING, false,
                                                 pairing_secret,
                                                 sizeof(pairing_secret))) {
      cli_error(cli, PRODTEST_ERR_OPTIGA_PAIR_SET_DATA,
                "`optiga_set_data_object` failed.");
      goto cleanup;
    }

    // Execute the handshake to verify that the secret is stored in Optiga.
    if (OPTIGA_SUCCESS !=
        optiga_sec_chan_handshake(pairing_secret, sizeof(pairing_secret))) {
      cli_error(cli, PRODTEST_ERR_OPTIGA_PAIR_HANDSHAKE,
                "`optiga_sec_chan_handshake` failed.");
      goto cleanup;
    }
  }

  cli_ok(cli, "");

cleanup:
  memzero(pairing_secret, sizeof(pairing_secret));
  return;
}

#if PRODUCTION
#define METADATA_SET_LOCKED(metadata)            \
  {                                              \
    metadata.lcso = OPTIGA_META_LCS_OPERATIONAL; \
  }
#else
#define METADATA_SET_LOCKED(metadata)
#endif

static void prodtest_optiga_lock(cli_t* cli) {
  if (cli_arg_count(cli) > 0) {
    cli_error_arg_count(cli);
    return;
  }

  // TODO: For every slot that is going to be locked, we might want to verify
  // that the slot has already been written to. This check can be performed here
  // or within a separate command, depending on who we want to be responsible
  // for not locking a partially provisioned optiga.

  // Delete trust anchor.
  optiga_result ret =
      optiga_set_data_object(OID_TRUST_ANCHOR, false, (const uint8_t*)"\0", 1);
  if (OPTIGA_SUCCESS != ret) {
    cli_error(cli, PRODTEST_ERR_OPTIGA_LOCK_TRUST_ANCHOR,
              "optiga_set_data error %d for 0x%04x.", ret, OID_TRUST_ANCHOR);
    return;
  }

  // Set data object metadata.
  optiga_metadata metadata = {0};

  // Set metadata for device certificate.
  memzero(&metadata, sizeof(metadata));
  METADATA_SET_LOCKED(metadata);
  metadata.change = OPTIGA_META_ACCESS_NEVER;
  metadata.read = OPTIGA_META_ACCESS_ALWAYS;
  metadata.execute = OPTIGA_META_ACCESS_ALWAYS;
  metadata.meta_update = OPTIGA_META_ACCESS_NEVER;
  if (!set_metadata(cli, OID_CERT_DEV, &metadata, true)) {
    return;
  }

  // Set metadata for FIDO attestation certificate.
  memzero(&metadata, sizeof(metadata));
  METADATA_SET_LOCKED(metadata);
  metadata.change = OPTIGA_META_ACCESS_NEVER;
  metadata.read = OPTIGA_META_ACCESS_ALWAYS;
  metadata.execute = OPTIGA_META_ACCESS_ALWAYS;
  metadata.meta_update = OPTIGA_META_ACCESS_NEVER;
  if (!set_metadata(cli, OID_CERT_FIDO, &metadata, true)) {
    return;
  }

  // Set metadata for device private key.
  memzero(&metadata, sizeof(metadata));
  METADATA_SET_LOCKED(metadata);
  metadata.change = OPTIGA_META_ACCESS_NEVER;
  metadata.read = OPTIGA_META_ACCESS_NEVER;
  metadata.execute = ACCESS_PAIRED;
  metadata.meta_update = OPTIGA_META_ACCESS_NEVER;
  metadata.key_usage = KEY_USE_SIGN;
  if (!set_metadata(cli, OID_KEY_DEV, &metadata, true)) {
    return;
  }

  // Set metadata for FIDO attestation private key.
  memzero(&metadata, sizeof(metadata));
  METADATA_SET_LOCKED(metadata);
  metadata.change = OPTIGA_META_ACCESS_NEVER;
  metadata.read = OPTIGA_META_ACCESS_NEVER;
  metadata.execute = ACCESS_PAIRED;
  metadata.meta_update = OPTIGA_META_ACCESS_NEVER;
  metadata.key_usage = KEY_USE_SIGN;
  if (!set_metadata(cli, OID_KEY_FIDO, &metadata, true)) {
    return;
  }

  // Set metadata for pairing key.
  memzero(&metadata, sizeof(metadata));
  METADATA_SET_LOCKED(metadata);
  metadata.change = OPTIGA_META_ACCESS_NEVER;
  metadata.read = OPTIGA_META_ACCESS_NEVER;
  metadata.execute = OPTIGA_META_ACCESS_ALWAYS;
  metadata.meta_update = OPTIGA_META_ACCESS_NEVER;
  metadata.data_type = TYPE_PTFBIND;
  if (!set_metadata(cli, OID_KEY_PAIRING, &metadata, true)) {
    return;
  }

  cli_ok(cli, "");
}

optiga_locked_status get_optiga_locked_status(cli_t* cli) {
  const uint16_t oids[] = {OID_CERT_DEV, OID_CERT_FIDO, OID_KEY_DEV,
                           OID_KEY_FIDO, OID_KEY_PAIRING};

  optiga_metadata locked_metadata = {0};
  locked_metadata.lcso = OPTIGA_META_LCS_OPERATIONAL;
  for (size_t i = 0; i < sizeof(oids) / sizeof(oids[0]); ++i) {
    uint8_t metadata_buffer[OPTIGA_MAX_METADATA_SIZE] = {0};
    size_t metadata_size = 0;
    optiga_result ret =
        optiga_get_data_object(oids[i], true, metadata_buffer,
                               sizeof(metadata_buffer), &metadata_size);
    if (OPTIGA_SUCCESS != ret) {
      cli_error(cli, PRODTEST_ERR_OPTIGA_STATUS_SERIALIZE,
                "optiga_get_metadata error %d for OID 0x%04x.", ret, oids[i]);
      return OPTIGA_LOCKED_ERROR;
    }

    optiga_metadata stored_metadata = {0};
    ret =
        optiga_parse_metadata(metadata_buffer, metadata_size, &stored_metadata);
    if (OPTIGA_SUCCESS != ret) {
      cli_error(cli, PRODTEST_ERR_OPTIGA_STATUS_PARSE,
                "optiga_parse_metadata error %d.", ret);
      return OPTIGA_LOCKED_ERROR;
    }

    if (!optiga_compare_metadata(&locked_metadata, &stored_metadata)) {
      return OPTIGA_LOCKED_FALSE;
    }
  }

  return OPTIGA_LOCKED_TRUE;
}

static void prodtest_optiga_lock_check(cli_t* cli) {
  if (cli_arg_count(cli) > 0) {
    cli_error_arg_count(cli);
    return;
  }

  switch (get_optiga_locked_status(cli)) {
    case OPTIGA_LOCKED_TRUE:
      cli_ok(cli, "YES");
      break;
    case OPTIGA_LOCKED_FALSE:
      cli_ok(cli, "NO");
      break;
    default:
      // Error reported by get_optiga_locked_status().
      break;
  }
}

static void prodtest_optiga_id_read(cli_t* cli) {
  if (cli_arg_count(cli) > 0) {
    cli_error_arg_count(cli);
    return;
  }

  uint8_t optiga_id[27] = {0};
  size_t optiga_id_size = 0;

  optiga_result ret =
      optiga_get_data_object(OPTIGA_OID_COPROC_UID, false, optiga_id,
                             sizeof(optiga_id), &optiga_id_size);
  if (OPTIGA_SUCCESS != ret) {
    cli_error(cli, PRODTEST_ERR_OPTIGA_ID_READ,
              "optiga_get_data_object error %d for 0x%04x.", ret,
              OPTIGA_OID_COPROC_UID);
    return;
  }

  cli_ok_hexdata(cli, optiga_id, optiga_id_size);
}

static void cert_read(cli_t* cli, uint16_t oid) {
  if (cli_arg_count(cli) > 0) {
    cli_error_arg_count(cli);
    return;
  }

  static uint8_t cert[OPTIGA_MAX_CERT_SIZE] = {0};
  size_t cert_size = 0;
  optiga_result ret =
      optiga_get_data_object(oid, false, cert, sizeof(cert), &cert_size);
  if (OPTIGA_SUCCESS != ret) {
    cli_error(cli, PRODTEST_ERR_OPTIGA_CERT_READ_GET,
              "optiga_get_data_object error %d for 0x%04x.", ret, oid);
    return;
  }

  size_t offset = 0;
  if (cert[0] == 0xC0) {
    // TLS identity certificate chain. We assume there is only one certificate.
    offset = 9;
  }

  cli_ok_hexdata(cli, cert + offset, cert_size - offset);
}

static bool check_device_cert_chain(cli_t* cli, const uint8_t* chain,
                                    size_t chain_size) {
  // Enable signing with the device private key.
  optiga_metadata metadata = {0};
  metadata.key_usage = KEY_USE_SIGN;
  metadata.execute = OPTIGA_META_ACCESS_ALWAYS;
  if (!set_metadata(cli, OID_KEY_DEV, &metadata, true)) {
    return false;
  }

  // Generate a P-256 signature using the device private key.
  uint8_t challenge[CHALLENGE_SIZE] = {
      0};  // The challenge is intentionally constant zero.
  uint8_t digest[SHA256_DIGEST_LENGTH] = {0};
  sha256_Raw(challenge, sizeof(challenge), digest);

  uint8_t der_sig[72] = {DER_SEQUENCE};
  size_t der_sig_size = 0;
  if (optiga_calc_sign(OID_KEY_DEV, digest, sizeof(digest), &der_sig[2],
                       sizeof(der_sig) - 2, &der_sig_size) != OPTIGA_SUCCESS) {
    cli_error(cli, PRODTEST_ERR_OPTIGA_CERT_READ_SIGN,
              "check_device_cert_chain, optiga_calc_sign.");
    return false;
  }
  der_sig[1] = der_sig_size;

  if (!check_cert_chain(cli, chain, chain_size, der_sig, der_sig_size + 2,
                        challenge)) {
    return false;
  }

  return true;
}

static void cert_write(cli_t* cli, uint16_t oid) {
  // Enable writing to the certificate slot.
  optiga_metadata metadata = {0};
  metadata.change = OPTIGA_META_ACCESS_ALWAYS;
  set_metadata(cli, oid, &metadata, false);  // Ignore result.

  size_t len = 0;
  uint8_t data_bytes[OPTIGA_MAX_CERT_SIZE];

  if (!cli_arg_hex(cli, "hex-data", data_bytes, sizeof(data_bytes), &len)) {
    if (len == sizeof(data_bytes)) {
      cli_error(cli, PRODTEST_ERR_OPTIGA_CERT_WRITE_TOO_LONG,
                "Certificate too long.");
    } else {
      cli_error(cli, PRODTEST_ERR_OPTIGA_CERT_WRITE_HEX_DECODE,
                "Hexadecimal decoding error.");
    }
    return;
  }

  if (cli_arg_count(cli) > 1) {
    cli_error_arg_count(cli);
    return;
  }

  if (oid == OID_CERT_DEV && !check_device_cert_chain(cli, data_bytes, len)) {
    // Error returned by check_device_cert_chain().
    return;
  }

  optiga_result ret = optiga_set_data_object(oid, false, data_bytes, len);
  if (OPTIGA_SUCCESS != ret) {
    cli_error(cli, PRODTEST_ERR_OPTIGA_CERT_WRITE_SET,
              "optiga_set_data error %d for 0x%04x.", ret, oid);
    return;
  }

  // Verify that the certificate was written correctly.
  static uint8_t cert[OPTIGA_MAX_CERT_SIZE] = {0};
  size_t cert_size = 0;
  ret = optiga_get_data_object(oid, false, cert, sizeof(cert), &cert_size);
  if (OPTIGA_SUCCESS != ret || cert_size != len ||
      memcmp(data_bytes, cert, len) != 0) {
    cli_error(cli, PRODTEST_ERR_OPTIGA_CERT_WRITE_VERIFY,
              "optiga_get_data_object error %d for 0x%04x.", ret, oid);
    return;
  }

  cli_ok(cli, "");
}

static void pubkey_read(cli_t* cli, uint16_t oid,
                        const uint8_t masking_key[ECDSA_PRIVATE_KEY_SIZE]) {
  if (cli_arg_count(cli) > 0) {
    cli_error_arg_count(cli);
    return;
  }

  // Enable key agreement usage.

  optiga_metadata metadata = {0};
  metadata.key_usage = OPTIGA_META_KEY_USE_KEYAGREE;
  metadata.execute = OPTIGA_META_ACCESS_ALWAYS;

  if (!set_metadata(cli, oid, &metadata, true)) {
    return;
  }

  // Execute ECDH with base point to get the x-coordinate of the public key.
  static const uint8_t BASE_POINT[] = {
      0x03, 0x42, 0x00, 0x04, 0x6b, 0x17, 0xd1, 0xf2, 0xe1, 0x2c, 0x42, 0x47,
      0xf8, 0xbc, 0xe6, 0xe5, 0x63, 0xa4, 0x40, 0xf2, 0x77, 0x03, 0x7d, 0x81,
      0x2d, 0xeb, 0x33, 0xa0, 0xf4, 0xa1, 0x39, 0x45, 0xd8, 0x98, 0xc2, 0x96,
      0x4f, 0xe3, 0x42, 0xe2, 0xfe, 0x1a, 0x7f, 0x9b, 0x8e, 0xe7, 0xeb, 0x4a,
      0x7c, 0x0f, 0x9e, 0x16, 0x2b, 0xce, 0x33, 0x57, 0x6b, 0x31, 0x5e, 0xce,
      0xcb, 0xb6, 0x40, 0x68, 0x37, 0xbf, 0x51, 0xf5};
  uint8_t public_key_x[ECDSA_COORDINATE_SIZE] = {0};
  size_t public_key_x_size = 0;
  optiga_result ret =
      optiga_calc_ssec(OPTIGA_CURVE_P256, oid, BASE_POINT, sizeof(BASE_POINT),
                       public_key_x, sizeof(public_key_x), &public_key_x_size);
  if (OPTIGA_SUCCESS != ret) {
    cli_error(cli, PRODTEST_ERR_OPTIGA_PUBKEY_CALC_SSEC,
              "optiga_calc_ssec error %d.", ret);
    return;
  }

#ifdef SECRET_KEY_MASKING
  if (masking_key != NULL) {
    // Since ecdsa_unmask_public_key() needs to work with an ECC point and we
    // only have the point's x-coordinate, we arbitrarily pick one of the two
    // possible y-coordinates by assigning 0x02 to the first byte. After
    // multiplying the point by the inverse of the masking key we only return
    // the x-coordinate, which does not depend on the arbitrary choice we made
    // for the y-coordinate here.
    uint8_t masked_public_key[ECDSA_PUBLIC_KEY_COMPRESSED_SIZE] = {0x02};
    if (public_key_x_size != sizeof(public_key_x)) {
      cli_error(cli, PRODTEST_ERR_OPTIGA_PUBKEY_SIZE,
                "unexpected public key size");
      return;
    }
    memcpy(&masked_public_key[1], public_key_x, sizeof(public_key_x));

    uint8_t unmasked_pub_key[ECDSA_PUBLIC_KEY_SIZE] = {0};
    if (ecdsa_unmask_public_key(&nist256p1, masking_key, masked_public_key,
                                unmasked_pub_key) != 0) {
      cli_error(cli, PRODTEST_ERR_OPTIGA_PUBKEY_MASK, "key masking error");
      return;
    }
    memcpy(public_key_x, &unmasked_pub_key[1], sizeof(public_key_x));
  }
#endif  // SECRET_KEY_MASKING
  cli_ok_hexdata(cli, public_key_x, public_key_x_size);
}

static void prodtest_optiga_keyfido_write(cli_t* cli) {
  const size_t EPH_PUB_KEY_SIZE = 33;
  const size_t PAYLOAD_SIZE = 32;
  const size_t CIPHERTEXT_OFFSET = EPH_PUB_KEY_SIZE;
  const size_t EXPECTED_SIZE = EPH_PUB_KEY_SIZE + PAYLOAD_SIZE;

  // Enable key agreement usage for device key.

  optiga_metadata metadata = {0};
  metadata.key_usage = OPTIGA_META_KEY_USE_KEYAGREE;
  metadata.execute = OPTIGA_META_ACCESS_ALWAYS;

  if (!set_metadata(cli, OID_KEY_DEV, &metadata, true)) {
    return;
  }

  // Read encrypted FIDO attestation private key.

  uint8_t data_bytes[EXPECTED_SIZE];
  size_t len = 0;

  if (!cli_arg_hex(cli, "hex-data", data_bytes, sizeof(data_bytes), &len)) {
    if (len == sizeof(data_bytes)) {
      cli_error(cli, PRODTEST_ERR_OPTIGA_KEYFIDO_WRITE_KEY_LONG,
                "Key too long.");
    } else {
      cli_error(cli, PRODTEST_ERR_OPTIGA_KEYFIDO_WRITE_HEX,
                "Hexadecimal decoding error.");
    }
    return;
  }

  if (cli_arg_count(cli) > 1) {
    cli_error_arg_count(cli);
    return;
  }

  if (len != EXPECTED_SIZE) {
    cli_error(cli, PRODTEST_ERR_OPTIGA_KEYFIDO_WRITE_LEN,
              "Unexpected input length.");
    return;
  }

  // Expand sender's ephemeral public key.
  uint8_t public_key[3 + 65] = {0x03, 0x42, 0x00};
  if (ecdsa_uncompress_pubkey(&nist256p1, data_bytes, &public_key[3]) != 1) {
    cli_error(cli, PRODTEST_ERR_OPTIGA_KEYFIDO_WRITE_DECODE,
              "Failed to decode public key.");
    return;
  }

  // Execute ECDH with device private key.
  uint8_t secret[32] = {0};
  size_t secret_size = 0;
  optiga_result ret = optiga_calc_ssec(OPTIGA_CURVE_P256, OID_KEY_DEV,
                                       public_key, sizeof(public_key), secret,
                                       sizeof(secret), &secret_size);
  if (OPTIGA_SUCCESS != ret) {
    memzero(secret, sizeof(secret));
    cli_error(cli, PRODTEST_ERR_OPTIGA_KEYFIDO_WRITE_SSEC,
              "optiga_calc_ssec error %d.", ret);
    return;
  }

  // Hash the shared secret. Use the result as the decryption key.
  sha256_Raw(secret, secret_size, secret);
  aes_decrypt_ctx ctx = {0};
  AES_RETURN aes_ret = aes_decrypt_key256(secret, &ctx);
  if (EXIT_SUCCESS != aes_ret) {
    cli_error(cli, PRODTEST_ERR_OPTIGA_KEYFIDO_WRITE_AES_KEY,
              "aes_decrypt_key256 error.");
    memzero(&ctx, sizeof(ctx));
    memzero(secret, sizeof(secret));
    return;
  }

  // Decrypt the FIDO attestation key.
  uint8_t fido_key[PAYLOAD_SIZE];

  // The IV is intentionally all-zero, which is not a problem, because the
  // encryption key is unique for each ciphertext.
  uint8_t iv[AES_BLOCK_SIZE] = {0};
  aes_ret = aes_cbc_decrypt(&data_bytes[CIPHERTEXT_OFFSET], fido_key,
                            sizeof(fido_key), iv, &ctx);
  memzero(&ctx, sizeof(ctx));
  memzero(secret, sizeof(secret));
  if (EXIT_SUCCESS != aes_ret) {
    memzero(fido_key, sizeof(fido_key));
    cli_error(cli, PRODTEST_ERR_OPTIGA_KEYFIDO_WRITE_AES_DEC,
              "aes_cbc_decrypt error.");
    return;
  }

  // Set the data type of OID 0xE0E8 to trust anchor, so that we can use it to
  // write the FIDO key.
  memzero(&metadata, sizeof(metadata));
  metadata.data_type = OPTIGA_META_VALUE(OPTIGA_DATA_TYPE_TA);
  if (!set_metadata(cli, OID_TRUST_ANCHOR, &metadata, true)) {
    return;
  }

  // Write trust anchor certificate to OID 0xE0E8
  ret = optiga_set_trust_anchor();
  if (OPTIGA_SUCCESS != ret) {
    memzero(fido_key, sizeof(fido_key));
    cli_error(cli, PRODTEST_ERR_OPTIGA_KEYFIDO_WRITE_ANCHOR,
              "optiga_set_trust_anchor error %d.", ret);
    return;
  }

  // Set change access condition for the FIDO key to Int(0xE0E8), so that we
  // can write the FIDO key using the trust anchor in OID 0xE0E8.
  memzero(&metadata, sizeof(metadata));
  metadata.change =
      OPTIGA_ACCESS_CONDITION(OPTIGA_ACCESS_COND_INT, OID_TRUST_ANCHOR);
  metadata.version = OPTIGA_META_VERSION_DEFAULT;
  if (!set_metadata(cli, OID_KEY_FIDO, &metadata, true)) {
    return;
  }

#ifdef SECRET_KEY_MASKING
  uint8_t masking_key[ECDSA_PRIVATE_KEY_SIZE] = {0};
  if (secret_key_optiga_masking(masking_key) != sectrue ||
      ecdsa_mask_scalar(&nist256p1, masking_key, fido_key, fido_key) != 0) {
    memzero(fido_key, sizeof(fido_key));
    cli_error(cli, PRODTEST_ERR_OPTIGA_KEYFIDO_WRITE_MASK,
              "key masking error.");
    return;
  }
#endif  // SECRET_KEY_MASKING

  // Store the FIDO attestation key.
  ret = optiga_set_priv_key(OID_KEY_FIDO, fido_key);
  memzero(fido_key, sizeof(fido_key));
  if (OPTIGA_SUCCESS != ret) {
    cli_error(cli, PRODTEST_ERR_OPTIGA_KEYFIDO_WRITE_PRIV,
              "optiga_set_priv_key error %d.", ret);
    return;
  }

  cli_ok(cli, "");
}

static void prodtest_optiga_counter_read(cli_t* cli) {
  if (cli_arg_count(cli) > 0) {
    cli_error_arg_count(cli);
    return;
  }

  uint8_t sec = 0;
  size_t size = 0;

  optiga_result ret =
      optiga_get_data_object(OPTIGA_OID_SEC, false, &sec, sizeof(sec), &size);
  if (OPTIGA_SUCCESS != ret || sizeof(sec) != size) {
    cli_error(cli, PRODTEST_ERR_OPTIGA_COUNTER_READ,
              "optiga_get_data_object error %d for 0x%04x.", ret,
              OPTIGA_OID_SEC);
    return;
  }

  cli_ok_hexdata(cli, &sec, sizeof(sec));
}

static void prodtest_optiga_certinf_read(cli_t* cli) {
  cert_read(cli, OID_CERT_INF);
}

static void prodtest_optiga_certdev_read(cli_t* cli) {
  cert_read(cli, OID_CERT_DEV);
}

static void prodtest_optiga_certdev_write(cli_t* cli) {
  cert_write(cli, OID_CERT_DEV);
}

static void prodtest_optiga_certfido_read(cli_t* cli) {
  cert_read(cli, OID_CERT_FIDO);
}

static void prodtest_optiga_certfido_write(cli_t* cli) {
  cert_write(cli, OID_CERT_FIDO);
}

static void prodtest_optiga_keyfido_read(cli_t* cli) {
#ifdef SECRET_KEY_MASKING
  uint8_t masking_key[ECDSA_PRIVATE_KEY_SIZE] = {0};
  if (secret_key_optiga_masking(masking_key) != sectrue) {
    cli_error(cli, PRODTEST_ERR_OPTIGA_KEYFIDO_READ_MASK,
              "masking key not available");
    return;
  }
  pubkey_read(cli, OID_KEY_FIDO, masking_key);
  memzero(masking_key, sizeof(masking_key));
#else
  pubkey_read(cli, OID_KEY_FIDO, NULL);
#endif  // SECRET_KEY_MASKING
}

static const char* optiga_lifecycle_state_str(uint8_t lcs) {
  switch (lcs) {
    case OPTIGA_LCS_CR:
      return "Creation";
    case OPTIGA_LCS_IN:
      return "Initialization";
    case OPTIGA_LCS_OP:
      return "Operational";
    case OPTIGA_LCS_TE:
      return "Termination";
    default:
      return NULL;
  }
}

static const char* optiga_algorithm_str(uint8_t alg) {
  switch (alg) {
    case OPTIGA_CURVE_P256:
      return "NIST P256 ECC";
    case OPTIGA_CURVE_P384:
      return "NIST P384 ECC";
    case OPTIGA_CURVE_P521:
      return "NIST P521 ECC";
    case OPTIGA_AES_128:
      return "AES-128";
    case OPTIGA_AES_192:
      return "AES-192";
    case OPTIGA_AES_256:
      return "AES-256";
    default:
      return NULL;
  }
}

#define FLAGS_STR_MAX_SIZE 24
static void optiga_key_usage_str(uint8_t usage,
                                 char usage_str[FLAGS_STR_MAX_SIZE]) {
  memzero(usage_str, FLAGS_STR_MAX_SIZE);
  if ((usage & OPTIGA_KEY_USAGE_AUTH) != 0) {
    usage &= ~OPTIGA_KEY_USAGE_AUTH;
    strcat(usage_str, "Auth ");
  }

  if ((usage & OPTIGA_KEY_USAGE_ENC) != 0) {
    usage &= ~OPTIGA_KEY_USAGE_ENC;
    strcat(usage_str, "Enc ");
  }

  if ((usage & OPTIGA_KEY_USAGE_SIGN) != 0) {
    usage &= ~OPTIGA_KEY_USAGE_SIGN;
    strcat(usage_str, "Sign ");
  }

  if ((usage & OPTIGA_KEY_USAGE_KEYAGREE) != 0) {
    usage &= ~OPTIGA_KEY_USAGE_KEYAGREE;
    strcat(usage_str, "KeyAgree ");
  }

  // Ensure that there are no unrecognized flags.
  if (usage != 0) {
    strcpy(usage_str, UNRECOGNIZED_STR);
  }
}

static const char* optiga_data_type_str(uint8_t type) {
  switch (type) {
    case OPTIGA_DATA_TYPE_BSTR:
      return "BSTR";
    case OPTIGA_DATA_TYPE_UPCTR:
      return "UPCTR";
    case OPTIGA_DATA_TYPE_TA:
      return "TA";
    case OPTIGA_DATA_TYPE_DEVCERT:
      return "DEVCERT";
    case OPTIGA_DATA_TYPE_PRESSEC:
      return "PRESSEC";
    case OPTIGA_DATA_TYPE_PTFBIND:
      return "PTFBIND";
    case OPTIGA_DATA_TYPE_UPDATSEC:
      return "UPDATSEC";
    case OPTIGA_DATA_TYPE_AUTOREF:
      return "AUTOREF";
    default:
      return NULL;
  }
}

// Single-byte access conditions.
static const char* optiga_access_cond_simple_str(uint8_t cond) {
  switch (cond) {
    case OPTIGA_ACCESS_COND_ALW:
      return "Always";
    case OPTIGA_ACCESS_COND_NEV:
      return "Never";
    default:
      return NULL;
  }
}

// Access condition references.
static const char* optiga_access_cond_ref_str(uint8_t ref) {
  switch (ref) {
    case OPTIGA_ACCESS_COND_CONF:
      return "Conf";
    case OPTIGA_ACCESS_COND_INT:
      return "Int";
    case OPTIGA_ACCESS_COND_AUTO:
      return "Auto";
    case OPTIGA_ACCESS_COND_LUC:
      return "Luc";
    default:
      return NULL;
  }
}

// Access condition lifecycle states.
static const char* optiga_access_cond_lcs_str(uint8_t lcs) {
  switch (lcs) {
    case OPTIGA_ACCESS_COND_LCSG:
      return "LcsG";
    case OPTIGA_ACCESS_COND_LCSA:
      return "LcsA";
    case OPTIGA_ACCESS_COND_LCSO:
      return "LcsO";
    default:
      return NULL;
  }
}

// Access condition qualifiers.
static const char* optiga_access_cond_qual_str(uint8_t qual) {
  switch (qual) {
    case OPTIGA_ACCESS_COND_EQUAL:
      return "==";
    case OPTIGA_ACCESS_COND_GREATER:
      return ">";
    case OPTIGA_ACCESS_COND_LESS:
      return "<";
    default:
      return NULL;
  }
}

static void trace_flags_metadata(cli_t* cli, const char* description,
                                 void (*str_func)(uint8_t, char*),
                                 const optiga_metadata_item* item) {
  if (item->ptr == NULL) {
    return;
  }

  char value[FLAGS_STR_MAX_SIZE] = UNRECOGNIZED_STR;
  if (item->len == 1) {
    str_func(item->ptr[0], value);
  }

  cli_trace(cli, "%s: %s", description, value);
}

static void trace_simple_metadata(cli_t* cli, const char* description,
                                  const char* (*str_func)(uint8_t),
                                  const optiga_metadata_item* item) {
  if (item->ptr == NULL) {
    return;
  }

  const char* value = NULL;
  if (item->len == 1) {
    value = str_func(item->ptr[0]);
  }

  if (value == NULL) {
    value = UNRECOGNIZED_STR;
  }
  cli_trace(cli, "%s: %s", description, value);
}

static void trace_size_metadata(cli_t* cli, const char* description,
                                const optiga_metadata_item* item) {
  if (item->ptr == NULL) {
    return;
  }

  if (item->len == 1) {
    cli_trace(cli, "%s: %d", description, item->ptr[0]);
  } else if (item->len == 2) {
    cli_trace(cli, "%s: %d", description, (item->ptr[0] << 8) + item->ptr[1]);
  } else {
    cli_trace(cli, "%s: %s", description, UNRECOGNIZED_STR);
  }
}

static void trace_hexadecimal_metadata(cli_t* cli, const char* description,
                                       const optiga_metadata_item* item) {
  if (item->ptr == NULL) {
    return;
  }

  if (item->len == 1) {
    cli_trace(cli, "%s: 0x%02x", description, item->ptr[0]);
  } else if (item->len == 2) {
    cli_trace(cli, "%s: 0x%02x%02x", description, item->ptr[0], item->ptr[1]);
  } else {
    cli_trace(cli, "%s: %s", description, UNRECOGNIZED_STR);
  }
}

static void trace_access_cond_metadata(cli_t* cli, const char* description,
                                       const optiga_metadata_item* item) {
  if (item->ptr == NULL) {
    return;
  }

  if (item->len == 1) {
    const char* cond = optiga_access_cond_simple_str(item->ptr[0]);
    if (cond != NULL) {
      cli_trace(cli, "%s: %s", description, cond);
      return;
    }
  } else if (item->len == 3) {
    const char* ref = optiga_access_cond_ref_str(item->ptr[0]);
    if (ref != NULL) {
      uint16_t linked_oid = (item->ptr[1] << 8) + item->ptr[2];
      cli_trace(cli, "%s: %s(%04X)", description, ref, linked_oid);
      return;
    }

    const char* lcs = optiga_access_cond_lcs_str(item->ptr[0]);
    const char* qual = optiga_access_cond_qual_str(item->ptr[1]);
    const char* state = optiga_lifecycle_state_str(item->ptr[2]);
    if (lcs != NULL && qual != NULL && state != NULL) {
      cli_trace(cli, "%s: %s %s %s", description, lcs, qual, state);
      return;
    }
  }

  cli_trace(cli, "%s: %s", description, UNRECOGNIZED_STR);
}

static void prodtest_optiga_metadata_read(cli_t* cli) {
  uint8_t oid_bytes[2] = {0};
  size_t oid_len = 0;

  if (!cli_arg_hex(cli, "oid", oid_bytes, sizeof(oid_bytes), &oid_len)) {
    if (oid_len == sizeof(oid_bytes)) {
      cli_error(cli, PRODTEST_ERR_OPTIGA_META_READ_OID_LONG,
                "OID too long. Four hexadecimal digits expected.");
    } else {
      cli_error(cli, PRODTEST_ERR_OPTIGA_META_READ_HEX,
                "Hexadecimal decoding error.");
    }
    return;
  }

  if (cli_arg_count(cli) > 1) {
    cli_error_arg_count(cli);
    return;
  }

  if (oid_len != sizeof(oid_bytes)) {
    cli_error(cli, PRODTEST_ERR_OPTIGA_META_READ_OID_SHORT,
              "OID too short. Four hexadecimal digits expected.");
    return;
  }

  uint16_t oid = (oid_bytes[0] << 8) + oid_bytes[1];
  uint8_t serialized[OPTIGA_MAX_METADATA_SIZE] = {0};

  size_t size = 0;
  optiga_result ret =
      optiga_get_data_object(oid, true, serialized, sizeof(serialized), &size);
  if (OPTIGA_SUCCESS != ret) {
    cli_error(cli, PRODTEST_ERR_OPTIGA_META_READ_GET,
              "optiga_get_metadata error %d for OID 0x%04x.", ret, oid);
    return;
  }

  optiga_metadata metadata = {0};
  ret = optiga_parse_metadata(serialized, size, &metadata);
  if (OPTIGA_SUCCESS != ret) {
    cli_error(cli, PRODTEST_ERR_OPTIGA_META_READ_PARSE,
              "optiga_parse_metadata error %d.", ret);
    return;
  }

  trace_simple_metadata(cli, "Life cycle state", optiga_lifecycle_state_str,
                        &metadata.lcso);
  trace_hexadecimal_metadata(cli, "Version", &metadata.version);
  trace_size_metadata(cli, "Maximum size", &metadata.max_size);
  trace_size_metadata(cli, "Used size", &metadata.used_size);
  trace_access_cond_metadata(cli, "Read", &metadata.read);
  trace_access_cond_metadata(cli, "Write", &metadata.change);
  trace_access_cond_metadata(cli, "Execute", &metadata.execute);
  trace_access_cond_metadata(cli, "Metadata update", &metadata.meta_update);
  trace_simple_metadata(cli, "Algorithm", optiga_algorithm_str,
                        &metadata.algorithm);
  trace_flags_metadata(cli, "Key usage", optiga_key_usage_str,
                       &metadata.key_usage);
  trace_simple_metadata(cli, "Data type", optiga_data_type_str,
                        &metadata.data_type);
  trace_hexadecimal_metadata(cli, "Reset type", &metadata.reset_type);

  cli_ok_hexdata(cli, serialized, size);
}

// clang-format off

PRODTEST_CLI_CMD(
  .name = "optiga-id-read",
  .func = prodtest_optiga_id_read,
  .info = "Retrieve the unique ID of the Optiga chip",
  .args = ""
);

PRODTEST_CLI_CMD(
  .name = "optiga-pair",
  .func = prodtest_optiga_pair,
  .info = "Write the pairing secret to Optiga",
  .args = ""
);

PRODTEST_CLI_CMD(
  .name = "optiga-certinf-read",
  .func = prodtest_optiga_certinf_read,
  .info = "Read the X.509 certificate issued by Infineon",
  .args = ""
);

PRODTEST_CLI_CMD(
  .name = "optiga-certdev-read",
  .func = prodtest_optiga_certdev_read,
  .info = "Read the device's X.509 certificate from Optiga",
  .args = ""
);

PRODTEST_CLI_CMD(
  .name = "optiga-certdev-write",
  .func = prodtest_optiga_certdev_write,
  .info = "Write the device's X.509 certificate to Optiga",
  .args = "<hex-data>"
);

PRODTEST_CLI_CMD(
  .name = "optiga-certfido-read",
  .func = prodtest_optiga_certfido_read,
  .info = "Read the X.509 certificate for the FIDO key from Optiga",
  .args = ""
);

PRODTEST_CLI_CMD(
  .name = "optiga-certfido-write",
  .func = prodtest_optiga_certfido_write,
  .info = "Write the X.509 certificate for the FIDO key to Optiga",
  .args = "<hex-data>"
);

PRODTEST_CLI_CMD(
  .name = "optiga-keyfido-read",
  .func = prodtest_optiga_keyfido_read,
  .info = "Read the x-coordinate of the FIDO public key.",
  .args = ""
);

PRODTEST_CLI_CMD(
  .name = "optiga-keyfido-write",
  .func = prodtest_optiga_keyfido_write,
  .info = "Write the FIDO private key",
  .args = "<hex-data>"
);

PRODTEST_CLI_CMD(
  .name = "optiga-lock",
  .func = prodtest_optiga_lock,
  .info = "Lock Optiga's data objects containing provisioning data",
  .args = ""
);

PRODTEST_CLI_CMD(
  .name = "optiga-lock-check",
  .func = prodtest_optiga_lock_check,
  .info = "Check whether Optiga's data objects are locked",
  .args = ""
);

PRODTEST_CLI_CMD(
  .name = "optiga-counter-read",
  .func = prodtest_optiga_counter_read,
  .info = "Read the Optiga security event counter",
  .args = ""
);

PRODTEST_CLI_CMD(
  .name = "optiga-metadata-read",
  .func = prodtest_optiga_metadata_read,
  .info = "Read the metadata of the specified data object in Optiga",
  .args = "<oid>"
);

#endif  // USE_OPTIGA
