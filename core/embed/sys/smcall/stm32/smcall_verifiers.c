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

// Turning off the stack protector for this file improves
// the performance of syscall dispatching.
#pragma GCC optimize("no-stack-protector")

#include <trezor_bsp.h>
#include <trezor_rtl.h>

#include <sys/systask.h>

#include "memzero.h"
#include "smcall_probe.h"
#include "smcall_verifiers.h"

#ifdef SECMON

// ---------------------------------------------------------------------

void bootargs_get_args__verified(boot_args_t *args) {
  if (!probe_write_access(args, sizeof(*args))) {
    goto access_violation;
  }

  bootargs_get_args(args);
  return;

access_violation:
  apptask_access_violation();
}

// ---------------------------------------------------------------------

#ifndef PQ_SECURE_BOOT

bool boot_image_check__verified(const boot_image_t *image) {
  if (!probe_read_access(image, sizeof(*image))) {
    goto access_violation;
  }

  // Work on a copy so that the verified fields cannot differ from
  // the ones the implementation uses.
  boot_image_t image_copy = *image;

  if (!probe_read_access(image_copy.image_ptr, image_copy.image_size)) {
    goto access_violation;
  }

  return boot_image_check(&image_copy);

access_violation:
  apptask_access_violation();
  return false;
}

void boot_image_replace__verified(const boot_image_t *image) {
  if (!probe_read_access(image, sizeof(*image))) {
    goto access_violation;
  }

  // Work on a copy so that the verified fields cannot differ from
  // the ones the implementation uses.
  boot_image_t image_copy = *image;

  if (!probe_read_access(image_copy.image_ptr, image_copy.image_size)) {
    goto access_violation;
  }

  boot_image_replace(&image_copy);
  return;

access_violation:
  apptask_access_violation();
}

#endif  // PQ_SECURE_BOOT

// ---------------------------------------------------------------------

void get_boardloader_version__verified(boardloader_version_t *version) {
  if (!probe_write_access(version, sizeof(*version))) {
    goto access_violation;
  }

  get_boardloader_version(version);
  return;

access_violation:
  apptask_access_violation();
}

// ---------------------------------------------------------------------

void reboot_and_upgrade__verified(const uint8_t hash[32]) {
  if (!probe_read_access(hash, 32)) {
    goto access_violation;
  }

  reboot_and_upgrade(hash);

access_violation:
  apptask_access_violation();
}

void reboot_with_rsod__verified(const systask_postmortem_t *pminfo) {
  if (!probe_read_access(pminfo, sizeof(*pminfo))) {
    goto access_violation;
  }

  reboot_with_rsod(pminfo);

access_violation:
  apptask_access_violation();
}

// ---------------------------------------------------------------------

void unit_properties_get__verified(unit_properties_t *props) {
  if (!probe_write_access(props, sizeof(*props))) {
    goto access_violation;
  }

  unit_properties_get(props);

  return;

access_violation:
  apptask_access_violation();
}

bool unit_properties_get_sn__verified(uint8_t *device_sn,
                                      size_t max_device_sn_size,
                                      size_t *device_sn_size) {
  if (!probe_write_access(device_sn, max_device_sn_size)) {
    goto access_violation;
  }

  if (!probe_write_access(device_sn_size, sizeof(*device_sn_size))) {
    goto access_violation;
  }

  return unit_properties_get_sn(device_sn, max_device_sn_size, device_sn_size);

access_violation:
  apptask_access_violation();
  return false;
}

// ---------------------------------------------------------------------

#ifdef USE_OPTIGA

optiga_sign_result __wur optiga_sign__verified(
    uint8_t index, const uint8_t *digest, size_t digest_size,
    uint8_t *signature, size_t max_sig_size, size_t *sig_size) {
  if (!probe_read_access(digest, digest_size)) {
    goto access_violation;
  }

  if (!probe_write_access(signature, max_sig_size)) {
    goto access_violation;
  }

  if (!probe_write_access(sig_size, sizeof(*sig_size))) {
    goto access_violation;
  }

  // Work on a copy so that the value cannot change while the
  // implementation uses it.
  size_t sig_size_copy = 0;

  optiga_sign_result result = optiga_sign(index, digest, digest_size, signature,
                                          max_sig_size, &sig_size_copy);

  *sig_size = sig_size_copy;

  return result;

access_violation:
  apptask_access_violation();
  return (optiga_sign_result){0};
}

bool __wur optiga_cert_size__verified(uint8_t index, size_t *cert_size) {
  if (!probe_write_access(cert_size, sizeof(*cert_size))) {
    goto access_violation;
  }

  return optiga_cert_size(index, cert_size);

access_violation:
  apptask_access_violation();
  return false;
}

bool __wur optiga_read_cert__verified(uint8_t index, uint8_t *cert,
                                      size_t max_cert_size, size_t *cert_size) {
  if (!probe_write_access(cert, max_cert_size)) {
    goto access_violation;
  }

  if (!probe_write_access(cert_size, sizeof(*cert_size))) {
    goto access_violation;
  }

  return optiga_read_cert(index, cert, max_cert_size, cert_size);

access_violation:
  apptask_access_violation();
  return false;
}

bool __wur optiga_read_sec__verified(uint8_t *sec) {
  if (!probe_write_access(sec, sizeof(*sec))) {
    goto access_violation;
  }

  return optiga_read_sec(sec);

access_violation:
  apptask_access_violation();
  return false;
}

#endif  // USE_OPTIGA

// ---------------------------------------------------------------------

#ifdef USE_SECRET_KEYS

#include <sec/secret_keys.h>

secbool secret_key_delegated_identity__verified(
    uint16_t rotation_index, uint8_t dest[ECDSA_PRIVATE_KEY_SIZE]) {
  if (!probe_write_access(dest, ECDSA_PRIVATE_KEY_SIZE)) {
    goto access_violation;
  }

  return secret_key_delegated_identity(rotation_index, dest);

access_violation:
  apptask_access_violation();
  return secfalse;
}
#endif

#ifdef USE_MCU_ATTESTATION
#include <sec/mcu_attestation.h>

secbool mcu_attestation_cert_size__verified(size_t *cert_size) {
  if (!probe_write_access(cert_size, sizeof(*cert_size))) {
    goto access_violation;
  }

  return mcu_attestation_cert_size(cert_size);

access_violation:
  apptask_access_violation();
  return secfalse;
}

secbool mcu_attestation_cert_read__verified(uint8_t *cert, size_t max_cert_size,
                                            size_t *cert_size) {
  if (!probe_write_access(cert, max_cert_size)) {
    goto access_violation;
  }

  if (!probe_write_access(cert_size, sizeof(*cert_size))) {
    goto access_violation;
  }

  return mcu_attestation_cert_read(cert, max_cert_size, cert_size);

access_violation:
  apptask_access_violation();
  return secfalse;
}

secbool mcu_attestation_sign__verified(const uint8_t *challenge,
                                       size_t challenge_size,
                                       uint8_t *signature) {
  if (!probe_read_access(challenge, challenge_size)) {
    goto access_violation;
  }

  if (!probe_write_access(signature, MCU_ATTESTATION_SIG_SIZE)) {
    goto access_violation;
  }

  // Sign into a local buffer and copy out only the final signature.
  uint8_t local_sig[MCU_ATTESTATION_SIG_SIZE];
  secbool ret = mcu_attestation_sign(challenge, challenge_size, local_sig);
  if (ret == sectrue) {
    memcpy(signature, local_sig, sizeof(local_sig));
  }
  memzero(local_sig, sizeof(local_sig));
  return ret;

access_violation:
  apptask_access_violation();
  return secfalse;
}
#endif  // USE_MCU_ATTESTATION

// ---------------------------------------------------------------------

typedef __attribute__((
    cmse_nonsecure_call)) PIN_UI_WAIT_CALLBACK ns_storage_callback_t;

static ns_storage_callback_t storage_callback = NULL;

static secbool storage_callback_wrapper(uint32_t wait, uint32_t progress,
                                        enum storage_ui_message_t message) {
  if (storage_callback != NULL) {
    return storage_callback(wait, progress, message);
  } else {
    return secfalse;
  }
}

void storage_setup__verified(PIN_UI_WAIT_CALLBACK callback) {
  // NULL callback is allowed and disables the UI progress callback
  if (!probe_execute_access_opt(callback)) {
    goto access_violation;
  }

  storage_callback = (ns_storage_callback_t)cmse_nsfptr_create(callback);
  storage_setup(storage_callback_wrapper);

  return;

access_violation:
  apptask_access_violation();
}

storage_unlock_result_t storage_unlock__verified(const uint8_t *pin,
                                                 size_t pin_len,
                                                 const uint8_t *ext_salt) {
  // `storage_unlock()` accepts a NULL pin and returns an error code
  if (!probe_read_access_opt(pin, pin_len)) {
    goto access_violation;
  }

  // NULL ext_salt is allowed and means no external salt is used
  if (!probe_read_access_opt_const_size(ext_salt, EXTERNAL_SALT_SIZE)) {
    goto access_violation;
  }

  // `storage_unlock()` reads the PIN more than once and calls the progress
  // callback in between, so it must work on a copy.
  uint8_t pin_copy[STORAGE_MAX_PIN_LEN];
  if (pin != NULL) {
    if (pin_len > sizeof(pin_copy)) {
      return UNLOCK_INCORRECT_PIN;
    }
    memcpy(pin_copy, pin, pin_len);
    pin = pin_copy;
  }

  storage_unlock_result_t result = storage_unlock(pin, pin_len, ext_salt);
  memzero(pin_copy, sizeof(pin_copy));
  return result;

access_violation:
  apptask_access_violation();
  return UNLOCK_ACCESS_VIOLATION;
}

storage_pin_change_result_t storage_change_pin__verified(
    const uint8_t *newpin, size_t newpin_len, const uint8_t *new_ext_salt) {
  // `storage_change_pin()` accepts a NULL newpin and returns an error code
  if (!probe_read_access_opt(newpin, newpin_len)) {
    goto access_violation;
  }

  // NULL new_ext_salt is allowed and means no external salt is used
  if (!probe_read_access_opt_const_size(new_ext_salt, EXTERNAL_SALT_SIZE)) {
    goto access_violation;
  }

  // `storage_change_pin()` reads the new PIN more than once and calls the
  // progress callback in between, so it must work on a copy.
  uint8_t newpin_copy[STORAGE_MAX_PIN_LEN];
  if (newpin != NULL) {
    if (newpin_len > sizeof(newpin_copy)) {
      return PIN_CHANGE_WRONG_ARGUMENT;
    }
    memcpy(newpin_copy, newpin, newpin_len);
    newpin = newpin_copy;
  }

  storage_pin_change_result_t result =
      storage_change_pin(newpin, newpin_len, new_ext_salt);
  memzero(newpin_copy, sizeof(newpin_copy));
  return result;

access_violation:
  apptask_access_violation();
  return PIN_CHANGE_ACCESS_VIOLATION;
}

void storage_ensure_not_wipe_code__verified(const uint8_t *pin,
                                            size_t pin_len) {
  if (!probe_read_access(pin, pin_len)) {
    goto access_violation;
  }

  storage_ensure_not_wipe_code(pin, pin_len);
  return;

access_violation:
  apptask_access_violation();
}

secbool storage_change_wipe_code__verified(const uint8_t *pin, size_t pin_len,
                                           const uint8_t *ext_salt,
                                           const uint8_t *wipe_code,
                                           size_t wipe_code_len) {
  // `storage_change_wipe_code()` accepts a NULL pin and returns secfalse
  if (!probe_read_access_opt(pin, pin_len)) {
    goto access_violation;
  }

  // NULL ext_salt is allowed and means no external salt is used
  if (!probe_read_access_opt_const_size(ext_salt, EXTERNAL_SALT_SIZE)) {
    goto access_violation;
  }

  // `storage_change_wipe_code()` accepts a NULL wipe_code and returns secfalse
  if (!probe_read_access_opt(wipe_code, wipe_code_len)) {
    goto access_violation;
  }

  // `storage_change_wipe_code()` reads the PIN and the wipe code more than
  // once and calls the progress callback in between, so it must work on
  // copies.
  uint8_t pin_copy[STORAGE_MAX_PIN_LEN];
  uint8_t wipe_code_copy[STORAGE_MAX_PIN_LEN];
  if (pin != NULL) {
    if (pin_len > sizeof(pin_copy)) {
      return secfalse;
    }
    memcpy(pin_copy, pin, pin_len);
    pin = pin_copy;
  }
  if (wipe_code != NULL) {
    if (wipe_code_len > sizeof(wipe_code_copy)) {
      memzero(pin_copy, sizeof(pin_copy));
      return secfalse;
    }
    memcpy(wipe_code_copy, wipe_code, wipe_code_len);
    wipe_code = wipe_code_copy;
  }

  secbool result = storage_change_wipe_code(pin, pin_len, ext_salt, wipe_code,
                                            wipe_code_len);
  memzero(pin_copy, sizeof(pin_copy));
  memzero(wipe_code_copy, sizeof(wipe_code_copy));
  return result;

access_violation:
  apptask_access_violation();
  return secfalse;
}

secbool storage_get__verified(const uint16_t key, void *val,
                              const uint16_t max_len, uint16_t *len) {
  // NULL val and max_len 0 is allowed and queries the value length only
  if (!probe_write_access_opt(val, max_len)) {
    goto access_violation;
  }

  if (!probe_write_access(len, sizeof(*len))) {
    goto access_violation;
  }

  // Work on a copy so that the value cannot change while the
  // implementation uses it.
  uint16_t len_copy = 0;

  secbool result = storage_get(key, val, max_len, &len_copy);

  *len = len_copy;

  return result;

access_violation:
  apptask_access_violation();
  return secfalse;
}

secbool storage_set__verified(const uint16_t key, const void *val,
                              const uint16_t len) {
  // NULL is allowed for a zero-length value.
  if (!probe_read_access_opt(val, len)) {
    goto access_violation;
  }

  return storage_set(key, val, len);

access_violation:
  apptask_access_violation();
  return secfalse;
}

secbool storage_next_counter__verified(const uint16_t key, uint32_t *count) {
  if (!probe_write_access(count, sizeof(*count))) {
    goto access_violation;
  }

  // Work on a copy so that the value cannot change while the
  // implementation uses it.
  uint32_t count_copy = 0;

  secbool result = storage_next_counter(key, &count_copy);

  *count = count_copy;

  return result;

access_violation:
  apptask_access_violation();
  return secfalse;
}

// ---------------------------------------------------------------------

#include <sec/rng_strong.h>

void rng_fill_buffer__verified(void *buffer, size_t buffer_size) {
  if (!probe_write_access(buffer, buffer_size)) {
    goto access_violation;
  }

  rng_fill_buffer(buffer, buffer_size);
  return;

access_violation:
  apptask_access_violation();
}

void rng_fill_buffer_strong__verified(void *buffer, size_t buffer_size) {
  if (!probe_write_access(buffer, buffer_size)) {
    goto access_violation;
  }

  rng_fill_buffer_strong(buffer, buffer_size);
  return;

access_violation:
  apptask_access_violation();
}

// ---------------------------------------------------------------------

ts_t firmware_hash_start__verified(const uint8_t *challenge,
                                   size_t challenge_len) {
  // challenge is optional, so we allow NULL with size 0
  if (!probe_read_access_opt(challenge, challenge_len)) {
    goto access_violation;
  }

  return firmware_hash_start(challenge, challenge_len);

access_violation:
  apptask_access_violation();
  return TS_EACCES;
}

ts_t firmware_hash_continue__verified(firmware_hash_t *hash,
                                      int32_t *progress) {
  if (!probe_write_access(hash, sizeof(firmware_hash_t))) {
    goto access_violation;
  }

  if (!probe_write_access(progress, sizeof(*progress))) {
    goto access_violation;
  }

  return firmware_hash_continue(hash, progress);

access_violation:
  apptask_access_violation();
  return TS_EACCES;
}

ts_t firmware_get_vendor__verified(char *buff, size_t buff_size) {
  if (!probe_write_access(buff, buff_size)) {
    goto access_violation;
  }

  return firmware_get_vendor(buff, buff_size);

access_violation:
  apptask_access_violation();
  return TS_EACCES;
}

// ---------------------------------------------------------------------

#ifdef USE_TROPIC
#include <libtropic_common.h>
#include <sec/tropic.h>
#include "ecdsa.h"

bool tropic_ping__verified(const uint8_t *msg_out, uint8_t *msg_in,
                           uint16_t msg_len) {
  if (!probe_read_access(msg_out, msg_len)) {
    goto access_violation;
  }

  if (!probe_write_access(msg_in, msg_len)) {
    goto access_violation;
  }

  return tropic_ping(msg_out, msg_in, msg_len);
access_violation:
  apptask_access_violation();
  return false;
}

bool tropic_ecc_key_generate__verified(uint16_t slot_index) {
  return tropic_ecc_key_generate(slot_index);
}

bool tropic_ecc_sign__verified(uint16_t key_slot_index, const uint8_t *dig,
                               uint16_t dig_len, uint8_t *sig) {
  if (!probe_read_access(dig, dig_len)) {
    goto access_violation;
  }

  if (!probe_write_access(sig, ECDSA_RAW_SIGNATURE_SIZE)) {
    goto access_violation;
  }

  return tropic_ecc_sign(key_slot_index, dig, dig_len, sig);
access_violation:
  apptask_access_violation();
  return false;
}

bool tropic_data_read__verified(uint16_t udata_slot, uint8_t *data,
                                uint16_t *size) {
  if (!probe_write_access(data, TROPIC_SLOT_MAX_SIZE_V1)) {
    goto access_violation;
  }

  if (!probe_write_access(size, sizeof(*size))) {
    goto access_violation;
  }

  // Work on a copy so that the value cannot change while the
  // implementation uses it.
  uint16_t size_copy = 0;

  bool result = tropic_data_read(udata_slot, data, &size_copy);

  *size = size_copy;

  return result;

access_violation:
  apptask_access_violation();
  return false;
}

secbool tropic_ensure_fw_updated__verified(void) {
  return tropic_ensure_fw_updated();
}

tropic_fw_update_state_t tropic_get_update_state__verified(void) {
  return tropic_get_update_state();
}
#endif

#ifdef USE_BACKUP_RAM

bool backup_ram_read__verified(uint16_t key, void *buffer, size_t buffer_size,
                               size_t *data_size) {
  // When buffer is NULL, buffer_size must be 0, and we only query the size
  // of the data
  if (!probe_write_access_opt(buffer, buffer_size)) {
    goto access_violation;
  }

  // NULL data_size is allowed and skips reporting it
  if (!probe_write_access_opt_const_size(data_size, sizeof(*data_size))) {
    goto access_violation;
  }

  if (!backup_ram_kernel_accessible(key)) {
    goto access_violation;
  }

  return backup_ram_read(key, buffer, buffer_size, data_size);
access_violation:
  apptask_access_violation();
  return false;
}

bool backup_ram_write__verified(uint16_t key, backup_ram_item_type_t type,
                                const void *data, size_t data_size) {
  if (!probe_read_access(data, data_size)) {
    goto access_violation;
  }

  if (!backup_ram_kernel_accessible(key)) {
    goto access_violation;
  }

  return backup_ram_write(key, type, data, data_size);
access_violation:
  apptask_access_violation();
  return false;
}

#endif  // USE_BACKUP_RAM

#ifdef USE_NRF_AUTH
secbool secret_validate_nrf_pairing__verified(const uint8_t *message,
                                              size_t msg_len,
                                              const uint8_t *mac,
                                              size_t mac_len) {
  if (!probe_read_access(message, msg_len)) {
    goto access_violation;
  }
  if (!probe_read_access(mac, mac_len)) {
    goto access_violation;
  }

  return secret_validate_nrf_pairing(message, msg_len, mac, mac_len);

access_violation:
  apptask_access_violation();
  return false;
}

#endif

#ifdef USE_TELEMETRY
#include <sec/telemetry.h>

bool telemetry_get__verified(telemetry_data_t *out) {
  // NULL out is allowed and only queries whether telemetry is available
  if (!probe_write_access_opt_const_size(out, sizeof(*out))) {
    goto access_violation;
  }

  return telemetry_get(out);

access_violation:
  apptask_access_violation();
  return false;
}
#endif  // USE_TELEMETRY

#ifdef USE_MLDSA44

ts_t mldsa44_verify__verified(const mldsa44_signature_t *sig, const void *m,
                              size_t mlen, const mldsa44_public_key_t *pk,
                              secbool *valid) {
  if (!probe_read_access(sig, sizeof(*sig))) {
    goto access_violation;
  }
  if (!probe_read_access(m, mlen)) {
    goto access_violation;
  }
  if (!probe_read_access(pk, sizeof(*pk))) {
    goto access_violation;
  }
  if (!probe_write_access(valid, sizeof(*valid))) {
    goto access_violation;
  }

  return mldsa44_verify(sig, m, mlen, pk, valid);

access_violation:
  apptask_access_violation();
  return TS_EACCES;
}

#endif  // USE_MLDSA44

#endif  // SECMON
