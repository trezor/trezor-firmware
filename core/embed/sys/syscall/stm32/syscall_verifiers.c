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

#include <trezor_rtl.h>

#include <sys/applet.h>
#include <sys/systask.h>

#include "memzero.h"
#include "syscall_probe.h"
#include "syscall_verifiers.h"

#ifdef KERNEL

// Checks if bitblt destination is accessible
#define CHECK_BB_DST(_bb)                                               \
  if (!probe_write_access((_bb)->dst_row, (size_t)(_bb)->dst_stride *   \
                                              (size_t)(_bb)->height)) { \
    goto access_violation;                                              \
  }

// Checks if bitblt source is accessible
#define CHECK_BB_SRC(_bb)                                                      \
  if (!probe_read_access((_bb)->src_row,                                       \
                         (size_t)(_bb)->src_stride * (size_t)(_bb)->height)) { \
    goto access_violation;                                                     \
  }

// The macros above multiply a stride by a height into a `size_t`. That cannot
// overflow while both dimensions stay 16-bit, since an unsigned product needs
// only as many bits as its operands have together. Widening any of the fields
// would need a checked multiply here instead.
_Static_assert(sizeof(((gfx_bitblt_t *)0)->dst_stride) +
                           sizeof(((gfx_bitblt_t *)0)->height) <=
                       sizeof(size_t) &&
                   sizeof(((gfx_bitblt_t *)0)->src_stride) +
                           sizeof(((gfx_bitblt_t *)0)->height) <=
                       sizeof(size_t),
               "bitblt dimensions may overflow the probe length");

// ---------------------------------------------------------------------

void sysevents_poll__verified(const sysevents_t *awaited,
                              sysevents_t *signalled, uint32_t deadline) {
  if (!probe_read_access(awaited, sizeof(*awaited))) {
    goto access_violation;
  }

  if (!probe_write_access(signalled, sizeof(*signalled))) {
    goto access_violation;
  }

  sysevents_t awaited_copy = *awaited;

  applet_t *applet = syscall_get_context();
  if (applet->privileges.unlimited_syscalls != sectrue) {
    syshandle_mask_t allowed_handles = SYSHANDLE_MASK_IPC;
    awaited_copy.read_ready &= allowed_handles;
    awaited_copy.write_ready &= allowed_handles;
  }

  sysevents_poll(&awaited_copy, signalled, deadline);
  return;

access_violation:
  apptask_access_violation();
}

ssize_t syshandle_read__verified(syshandle_t handle, void *buffer,
                                 size_t buffer_size) {
  if (!probe_write_access(buffer, buffer_size)) {
    goto access_violation;
  }

  return syshandle_read(handle, buffer, buffer_size);

access_violation:
  apptask_access_violation();
  return -1;
}

ssize_t syshandle_write__verified(syshandle_t handle, const void *data,
                                  size_t data_size) {
  if (!probe_read_access(data, data_size)) {
    goto access_violation;
  }

  return syshandle_write(handle, data, data_size);

access_violation:
  apptask_access_violation();
  return -1;
}

// ---------------------------------------------------------------------

#ifdef USE_DBG_CONSOLE

ssize_t dbg_console_read__verified(void *buffer, size_t buffer_size) {
  if (!probe_write_access(buffer, buffer_size)) {
    goto access_violation;
  }

  return dbg_console_read(buffer, buffer_size);

access_violation:
  apptask_access_violation();
  return -1;
}

ssize_t dbg_console_write__verified(const void *data, size_t data_size) {
  if (!probe_read_access(data, data_size)) {
    goto access_violation;
  }

  return dbg_console_write(data, data_size);

access_violation:
  apptask_access_violation();
  return -1;
}

#endif  // USE_DBG_CONSOLE

// ---------------------------------------------------------------------

#ifdef USE_DBG_CONSOLE

bool syslog_start_record__verified(const log_source_t *source,
                                   log_level_t level) {
  if (!probe_read_access(source, sizeof(*source))) {
    goto access_violation;
  }

  if (!probe_read_access(source->name, source->name_len)) {
    goto access_violation;
  }

  return syslog_start_record(source, level);
access_violation:
  apptask_access_violation();
  return false;
}

ssize_t syslog_write_chunk__verified(const char *text, size_t text_len,
                                     bool end_record) {
  // NULL text is allowed for a zero-length write, `syslog_write_chunk()`
  // still processes it and may end the record
  if (!probe_read_access_opt(text, text_len)) {
    goto access_violation;
  }

  return syslog_write_chunk(text, text_len, end_record);

access_violation:
  apptask_access_violation();
  return -1;
}

bool syslog_set_filter__verified(const char *filter, size_t filter_len) {
  if (!probe_read_access(filter, filter_len)) {
    goto access_violation;
  }

  return syslog_set_filter(filter, filter_len);

access_violation:
  apptask_access_violation();
  return false;
}

#endif  // USE_DBG_CONSOLE

// ---------------------------------------------------------------------

#ifdef USE_IPC

bool ipc_register__verified(systask_id_t origin, void *buffer, size_t size) {
  if (!probe_write_access(buffer, size)) {
    goto access_violation;
  }

  return ipc_register(origin, buffer, size);

access_violation:
  apptask_access_violation();
  return false;
}

bool ipc_try_receive__verified(ipc_message_t *msg) {
  if (!probe_write_access(msg, sizeof(*msg))) {
    goto access_violation;
  }

  return ipc_try_receive(msg);

access_violation:
  apptask_access_violation();
  return false;
}

void ipc_message_free__verified(ipc_message_t *msg) {
  if (!probe_read_access(msg, sizeof(*msg))) {
    goto access_violation;
  }

  // We don't not check the block pointed by `msg->data`,
  // because the msg->data is treated as a "token" and validated
  // in the ipc_message_free() itself.

  // Work on a copy so that the token cannot be changed after it has been
  // validated by the implementation.
  ipc_message_t msg_copy = *msg;

  ipc_message_free(&msg_copy);
  return;

access_violation:
  apptask_access_violation();
}

bool ipc_send__verified(systask_id_t remote, uint16_t service,
                        uint16_t message_id, const void *data,
                        size_t data_size) {
  // NULL data is allowed for a zero-length message, `ipc_send()` accepts it and
  // sends an empty message.
  if (!probe_read_access_opt(data, data_size)) {
    goto access_violation;
  }

  return ipc_send(remote, service, message_id, data, data_size);

access_violation:
  apptask_access_violation();
  return false;
}

#endif  // USE_IPC

// ---------------------------------------------------------------------

bool boot_image_check__verified(const boot_image_t *image) {
  if (!probe_read_access(image, sizeof(*image))) {
    goto access_violation;
  }

  // Work on a copy so that the verified fields cannot differ from
  // the ones the implementation uses.
  boot_image_t image_copy = *image;

  // Same rule as in boot_image_replace__verified(): the image must lie in
  // the caller's code areas.
  if (!probe_code_read_access(image_copy.image_ptr, image_copy.image_size)) {
    goto access_violation;
  }

  return boot_image_check(&image_copy);

access_violation:
  apptask_access_violation();
  return false;
};

void boot_image_replace__verified(const boot_image_t *image) {
  if (!probe_read_access(image, sizeof(*image))) {
    goto access_violation;
  }

  // Work on a copy so that the verified fields cannot differ from
  // the ones the implementation uses.
  boot_image_t image_copy = *image;

  // The implementation reads the image more than once, so it must lie in
  // memory the caller cannot change while the call runs.
  if (!probe_code_read_access(image_copy.image_ptr, image_copy.image_size)) {
    goto access_violation;
  }

  boot_image_replace(&image_copy);
  return;

access_violation:
  apptask_access_violation();
}

// ---------------------------------------------------------------------

void system_exit__verified(int exit_code) {
  systask_t *task = &syscall_get_context()->task;

  systask_exit(task, exit_code);
}

void system_exit_error__verified(const char *title, size_t title_len,
                                 const char *message, size_t message_len,
                                 const char *footer, size_t footer_len) {
  char title_copy[64] = {0};
  char message_copy[64] = {0};
  char footer_copy[64] = {0};

  if (!probe_read_access_opt(title, title_len)) {
    goto access_violation;
  }

  if (title != NULL) {
    title_len = MIN(title_len, sizeof(title_copy) - 1);
    title = strncpy(title_copy, title, title_len);
  }

  if (!probe_read_access_opt(message, message_len)) {
    goto access_violation;
  }

  if (message != NULL) {
    message_len = MIN(message_len, sizeof(message_copy) - 1);
    message = strncpy(message_copy, message, message_len);
  }

  if (!probe_read_access_opt(footer, footer_len)) {
    goto access_violation;
  }

  if (footer != NULL) {
    footer_len = MIN(footer_len, sizeof(footer_copy) - 1);
    footer = strncpy(footer_copy, footer, footer_len);
  }

  systask_t *task = &syscall_get_context()->task;

  systask_exit_error(task, title, title_len, message, message_len, footer,
                     footer_len);

  return;

access_violation:
  apptask_access_violation();
}

void system_exit_fatal__verified(const char *message, size_t message_len,
                                 const char *file, size_t file_len, int line) {
  char message_copy[64] = {0};
  char file_copy[64] = {0};

  if (!probe_read_access_opt(message, message_len)) {
    goto access_violation;
  }

  if (message != NULL) {
    message_len = MIN(message_len, sizeof(message_copy) - 1);
    message = strncpy(message_copy, message, message_len);
  }

  if (!probe_read_access_opt(file, file_len)) {
    goto access_violation;
  }

  if (file != NULL) {
    file_len = MIN(file_len, sizeof(file_copy) - 1);
    file = strncpy(file_copy, file, file_len);
  }

  systask_t *task = &syscall_get_context()->task;

  systask_exit_fatal(task, message, message_len, file, file_len, line);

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

// ---------------------------------------------------------------------

#ifdef FRAMEBUFFER

bool display_get_frame_buffer__verified(display_fb_info_t *fb) {
  if (!probe_write_access(fb, sizeof(*fb))) {
    goto access_violation;
  }

  display_fb_info_t fb_copy = {0};

  bool result = display_get_frame_buffer(&fb_copy);

  *fb = fb_copy;

  return result;

access_violation:
  apptask_access_violation();
  return false;
}

#endif  // FRAMEBUFFER

void display_fill__verified(const gfx_bitblt_t *bb) {
  if (!probe_read_access(bb, sizeof(*bb))) {
    goto access_violation;
  }

  gfx_bitblt_t bb_copy = *bb;

  display_fill(&bb_copy);

  return;

access_violation:
  apptask_access_violation();
}

void display_copy_rgb565__verified(const gfx_bitblt_t *bb) {
  if (!probe_read_access(bb, sizeof(*bb))) {
    goto access_violation;
  }

  gfx_bitblt_t bb_copy = *bb;

  CHECK_BB_SRC(&bb_copy);

  display_copy_rgb565(&bb_copy);
  return;

access_violation:
  apptask_access_violation();
}

// ---------------------------------------------------------------------

void usb_get_state__verified(usb_state_t *state) {
  if (!probe_write_access(state, sizeof(*state))) {
    goto access_violation;
  }

  usb_get_state(state);
  return;

access_violation:
  apptask_access_violation();
}

secbool usb_start__verified(const usb_start_params_t *params) {
  // NULL params is allowed and keeps the settings from usb_init()
  if (!probe_read_access_opt_const_size(params, sizeof(*params))) {
    goto access_violation;
  }

  return usb_start(params);

access_violation:
  apptask_access_violation();
  return secfalse;
}

// ---------------------------------------------------------------------

#ifdef USE_SD_CARD

secbool __wur sdcard_read_blocks__verified(uint32_t *dest, uint32_t block_num,
                                           uint32_t num_blocks) {
  if (num_blocks >= (UINT32_MAX / SDCARD_BLOCK_SIZE)) {
    goto access_violation;
  }

  if (!probe_write_access(dest, num_blocks * SDCARD_BLOCK_SIZE)) {
    goto access_violation;
  }

  return sdcard_read_blocks(dest, block_num, num_blocks);

access_violation:
  apptask_access_violation();
  return secfalse;
}

secbool __wur sdcard_write_blocks__verified(const uint32_t *src,
                                            uint32_t block_num,
                                            uint32_t num_blocks) {
  if (num_blocks >= (UINT32_MAX / SDCARD_BLOCK_SIZE)) {
    goto access_violation;
  }

  if (!probe_read_access(src, num_blocks * SDCARD_BLOCK_SIZE)) {
    goto access_violation;
  }

  return sdcard_write_blocks(src, block_num, num_blocks);

access_violation:
  apptask_access_violation();
  return secfalse;
}

#endif  // USE_SD_CARD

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

#ifdef USE_TELEMETRY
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
#endif

// ---------------------------------------------------------------------

static PIN_UI_WAIT_CALLBACK storage_callback = NULL;

static secbool storage_callback_wrapper(uint32_t wait, uint32_t progress,
                                        enum storage_ui_message_t message) {
  secbool result;

  applet_t *applet = syscall_get_context();
  result = systask_invoke_callback(&applet->task, wait, progress, message,
                                   storage_callback);
  return result;
}

void storage_setup__verified(PIN_UI_WAIT_CALLBACK callback) {
  // NULL callback is allowed and disables the UI progress callback
  if (!probe_execute_access_opt(callback)) {
    goto access_violation;
  }
  storage_callback = callback;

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

bool translations_write__verified(const uint8_t *data, uint32_t offset,
                                  uint32_t len) {
  if (!probe_read_access(data, len)) {
    goto access_violation;
  }

  return translations_write(data, offset, len);

access_violation:
  apptask_access_violation();
  return false;
}

const uint8_t *translations_read__verified(uint32_t *len, uint32_t offset) {
  if (!probe_write_access(len, sizeof(*len))) {
    goto access_violation;
  }

  return translations_read(len, offset);

access_violation:
  apptask_access_violation();
  return NULL;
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

#ifdef USE_BLE

bool ble_enter_pairing_mode__verified(const uint8_t *name, size_t name_len) {
  // NULL name with name_len 0 is allowed and keeps the advertising name
  // unchanged
  if (!probe_read_access_opt(name, name_len)) {
    goto access_violation;
  }

  return ble_enter_pairing_mode(name, name_len);

access_violation:
  apptask_access_violation();
  return false;
}

bool ble_allow_pairing__verified(const uint8_t *pairing_code) {
  if (!probe_read_access(pairing_code, BLE_PAIRING_CODE_LEN)) {
    goto access_violation;
  }

  return ble_allow_pairing(pairing_code);

access_violation:
  apptask_access_violation();
  return false;
}

void ble_get_state__verified(ble_state_t *state) {
  if (!probe_write_access(state, sizeof(*state))) {
    goto access_violation;
  }

  ble_state_t state_copy = {0};
  ble_get_state(&state_copy);
  *state = state_copy;
  return;

access_violation:
  apptask_access_violation();
}

bool ble_get_event__verified(ble_event_t *event) {
  if (!probe_write_access(event, sizeof(*event))) {
    goto access_violation;
  }

  return ble_get_event(event);

access_violation:
  apptask_access_violation();
  return false;
}

bool ble_write__verified(const uint8_t *data, size_t len) {
  if (!probe_read_access(data, len)) {
    goto access_violation;
  }

  return ble_write(data, len);

access_violation:
  apptask_access_violation();
  return false;
}

uint32_t ble_read__verified(uint8_t *data, size_t len) {
  if (!probe_write_access(data, len)) {
    goto access_violation;
  }

  return ble_read(data, len);

access_violation:
  apptask_access_violation();
  return 0;
}

void ble_set_name__verified(const uint8_t *name, size_t len) {
  if (!probe_read_access(name, len)) {
    goto access_violation;
  }

  ble_set_name(name, len);

  return;

access_violation:
  apptask_access_violation();
}

bool ble_unpair__verified(const bt_le_addr_t *addr) {
  // NULL addr is allowed and unpairs the currently connected device
  if (!probe_read_access_opt_const_size(addr, sizeof(*addr))) {
    goto access_violation;
  }

  return ble_unpair(addr);

access_violation:
  apptask_access_violation();

  return false;
}

uint8_t ble_get_bond_list__verified(bt_le_addr_t *bonds, size_t count) {
  // Reject counts for which the size below would overflow
  if (count > SIZE_MAX / sizeof(*bonds)) {
    goto access_violation;
  }

  if (!probe_write_access(bonds, sizeof(*bonds) * count)) {
    goto access_violation;
  }

  return ble_get_bond_list(bonds, count);

access_violation:
  apptask_access_violation();

  return 0;
}

#endif

// ---------------------------------------------------------------------

#ifdef USE_NRF

bool nrf_update_required__verified(const uint8_t *data, size_t len) {
  // The image is embedded in the caller's code areas; accept it only from
  // there, where the caller cannot change it while the call runs.
  if (!probe_code_read_access(data, len)) {
    goto access_violation;
  }

  return nrf_update_required(data, len);

access_violation:
  apptask_access_violation();
  return false;
}

bool nrf_update__verified(const uint8_t *data, size_t len) {
  // The image is embedded in the caller's code areas; accept it only from
  // there, where the caller cannot change it while the call runs.
  if (!probe_code_read_access(data, len)) {
    goto access_violation;
  }

  return nrf_update(data, len);

access_violation:
  apptask_access_violation();
  return false;
}

#endif

// ---------------------------------------------------------------------

#ifdef USE_NFC

bool nfc_get_event__verified(nfc_event_t *event) {
  if (!probe_write_access(event, sizeof(*event))) {
    goto access_violation;
  }

  return nfc_get_event(event);

access_violation:
  apptask_access_violation();
  return false;
}

ts_t nfc_get_device_info__verified(nfc_dev_info_t *dev_info) {
  if (!probe_write_access(dev_info, sizeof(*dev_info))) {
    goto access_violation;
  }

  return nfc_get_device_info(dev_info);

access_violation:
  apptask_access_violation();
  return TS_EACCES;
}

ts_t nfc_transceive__verified(const nfc_apdu_message_t *cmd,
                              nfc_apdu_message_t *resp) {
  if (!probe_read_access(cmd, sizeof(*cmd))) {
    goto access_violation;
  }

  if (!probe_write_access(resp, sizeof(*resp))) {
    goto access_violation;
  }

  return nfc_transceive(cmd, resp);

access_violation:
  apptask_access_violation();
  return TS_EACCES;
}

ts_t nfc_transceive_psk__verified(const uint8_t *pcd_psk, size_t pcd_psk_len,
                                  uint8_t *picc_psk, size_t picc_psk_max_len,
                                  uint16_t *picc_psk_len) {
  if (!probe_read_access(pcd_psk, pcd_psk_len)) {
    goto access_violation;
  }

  if (!probe_write_access(picc_psk, picc_psk_max_len)) {
    goto access_violation;
  }

  if (!probe_write_access(picc_psk_len, sizeof(*picc_psk_len))) {
    goto access_violation;
  }

  return nfc_transceive_psk(pcd_psk, pcd_psk_len, picc_psk, picc_psk_max_len,
                            picc_psk_len);

access_violation:
  apptask_access_violation();
  return TS_EACCES;
}

#endif

// ---------------------------------------------------------------------

#ifdef USE_POWER_MANAGER

pm_status_t pm_get_state__verified(pm_state_t *status) {
  if (!probe_write_access(status, sizeof(*status))) {
    goto access_violation;
  }

  pm_state_t status_copy = {0};
  pm_status_t retval = pm_get_state(&status_copy);
  *status = status_copy;

  return retval;

access_violation:
  apptask_access_violation();
  return PM_ERROR;
}

bool pm_get_events__verified(pm_event_t *event) {
  if (!probe_write_access(event, sizeof(*event))) {
    goto access_violation;
  }

  pm_event_t event_copy = {0};
  bool retval = pm_get_events(&event_copy);
  *event = event_copy;

  return retval;

access_violation:
  apptask_access_violation();
  return false;
}

pm_status_t pm_suspend__verified(wakeup_flags_t *wakeup_reason) {
  // NULL wakeup_reason is allowed and means the caller isn't interested
  if (!probe_write_access_opt_const_size(wakeup_reason,
                                         sizeof(*wakeup_reason))) {
    goto access_violation;
  }

  return pm_suspend(wakeup_reason);

access_violation:
  apptask_access_violation();
  return PM_ERROR;
}

#endif

// ---------------------------------------------------------------------

#ifdef USE_HW_JPEG_DECODER

jpegdec_state_t jpegdec_process__verified(jpegdec_input_t *input) {
  if (!probe_write_access(input, sizeof(*input))) {
    goto access_violation;
  }

  // Work on a copy so that the verified fields cannot differ from
  // the ones the implementation uses.
  jpegdec_input_t input_copy = *input;

  // `jpegdec_process()` consumes `data[offset]` up to `data[size]`
  if (!probe_read_access(input_copy.data, input_copy.size)) {
    goto access_violation;
  }

  jpegdec_state_t state = jpegdec_process(&input_copy);

  // `jpegdec_process()` advances `offset` by the number of consumed bytes
  *input = input_copy;

  return state;

access_violation:
  apptask_access_violation();
  return JPEGDEC_STATE_ERROR;
}

bool jpegdec_get_info__verified(jpegdec_image_t *image) {
  if (!probe_write_access(image, sizeof(*image))) {
    goto access_violation;
  }

  return jpegdec_get_info(image);

access_violation:
  apptask_access_violation();
  return false;
}

bool jpegdec_get_slice_rgba8888__verified(void *rgba8888,
                                          jpegdec_slice_t *slice) {
  if (!probe_write_access(rgba8888, JPEGDEC_RGBA8888_BUFFER_SIZE)) {
    goto access_violation;
  }

  if (!probe_write_access(slice, sizeof(*slice))) {
    goto access_violation;
  }

  return jpegdec_get_slice_rgba8888(rgba8888, slice);

access_violation:
  apptask_access_violation();
  return false;
}

bool jpegdec_get_slice_mono8__verified(void *mono8, jpegdec_slice_t *slice) {
  if (!probe_write_access(mono8, JPEGDEC_RGBA8888_BUFFER_SIZE)) {
    goto access_violation;
  }

  if (!probe_write_access(slice, sizeof(*slice))) {
    goto access_violation;
  }

  return jpegdec_get_slice_mono8(mono8, slice);

access_violation:
  apptask_access_violation();
  return false;
}

#endif  // USE_HW_JPEG_DECODER

// ---------------------------------------------------------------------

#ifdef USE_DMA2D

bool dma2d_rgb565_fill__verified(const gfx_bitblt_t *bb) {
  if (!probe_read_access(bb, sizeof(*bb))) {
    goto access_violation;
  }

  gfx_bitblt_t bb_copy = *bb;

  CHECK_BB_DST(&bb_copy);

  return dma2d_rgb565_fill(&bb_copy);

access_violation:
  apptask_access_violation();
  return false;
}

bool dma2d_rgb565_copy_mono4__verified(const gfx_bitblt_t *bb) {
  if (!probe_read_access(bb, sizeof(*bb))) {
    goto access_violation;
  }

  gfx_bitblt_t bb_copy = *bb;

  CHECK_BB_DST(&bb_copy);
  CHECK_BB_SRC(&bb_copy);

  return dma2d_rgb565_copy_mono4(&bb_copy);

access_violation:
  apptask_access_violation();
  return false;
}

bool dma2d_rgb565_copy_rgb565__verified(const gfx_bitblt_t *bb) {
  if (!probe_read_access(bb, sizeof(*bb))) {
    goto access_violation;
  }

  gfx_bitblt_t bb_copy = *bb;

  CHECK_BB_DST(&bb_copy);
  CHECK_BB_SRC(&bb_copy);

  return dma2d_rgb565_copy_rgb565(&bb_copy);

access_violation:
  apptask_access_violation();
  return false;
}

bool dma2d_rgb565_blend_mono4__verified(const gfx_bitblt_t *bb) {
  if (!probe_read_access(bb, sizeof(*bb))) {
    goto access_violation;
  }

  gfx_bitblt_t bb_copy = *bb;

  CHECK_BB_DST(&bb_copy);
  CHECK_BB_SRC(&bb_copy);

  return dma2d_rgb565_blend_mono4(&bb_copy);

access_violation:
  apptask_access_violation();
  return false;
}

bool dma2d_rgb565_blend_mono8__verified(const gfx_bitblt_t *bb) {
  if (!probe_read_access(bb, sizeof(*bb))) {
    goto access_violation;
  }

  gfx_bitblt_t bb_copy = *bb;

  CHECK_BB_DST(&bb_copy);
  CHECK_BB_SRC(&bb_copy);

  return dma2d_rgb565_blend_mono8(&bb_copy);

access_violation:
  apptask_access_violation();
  return false;
}

bool dma2d_rgba8888_fill__verified(const gfx_bitblt_t *bb) {
  if (!probe_read_access(bb, sizeof(*bb))) {
    goto access_violation;
  }

  gfx_bitblt_t bb_copy = *bb;

  CHECK_BB_DST(&bb_copy);

  return dma2d_rgba8888_fill(&bb_copy);

access_violation:
  apptask_access_violation();
  return false;
}

bool dma2d_rgba8888_copy_mono4__verified(const gfx_bitblt_t *bb) {
  if (!probe_read_access(bb, sizeof(*bb))) {
    goto access_violation;
  }

  gfx_bitblt_t bb_copy = *bb;

  CHECK_BB_DST(&bb_copy);
  CHECK_BB_SRC(&bb_copy);

  return dma2d_rgba8888_copy_mono4(&bb_copy);

access_violation:
  apptask_access_violation();
  return false;
}

bool dma2d_rgba8888_copy_rgb565__verified(const gfx_bitblt_t *bb) {
  if (!probe_read_access(bb, sizeof(*bb))) {
    goto access_violation;
  }

  gfx_bitblt_t bb_copy = *bb;

  CHECK_BB_DST(&bb_copy);
  CHECK_BB_SRC(&bb_copy);

  return dma2d_rgba8888_copy_rgb565(&bb_copy);

access_violation:
  apptask_access_violation();
  return false;
}

bool dma2d_rgba8888_copy_rgba8888__verified(const gfx_bitblt_t *bb) {
  if (!probe_read_access(bb, sizeof(*bb))) {
    goto access_violation;
  }

  gfx_bitblt_t bb_copy = *bb;

  CHECK_BB_DST(&bb_copy);
  CHECK_BB_SRC(&bb_copy);

  return dma2d_rgba8888_copy_rgba8888(&bb_copy);

access_violation:
  apptask_access_violation();
  return false;
}

bool dma2d_rgba8888_blend_mono4__verified(const gfx_bitblt_t *bb) {
  if (!probe_read_access(bb, sizeof(*bb))) {
    goto access_violation;
  }

  gfx_bitblt_t bb_copy = *bb;

  CHECK_BB_DST(&bb_copy);
  CHECK_BB_SRC(&bb_copy);

  return dma2d_rgba8888_blend_mono4(&bb_copy);

access_violation:
  apptask_access_violation();
  return false;
}

bool dma2d_rgba8888_blend_mono8__verified(const gfx_bitblt_t *bb) {
  if (!probe_read_access(bb, sizeof(*bb))) {
    goto access_violation;
  }

  gfx_bitblt_t bb_copy = *bb;

  CHECK_BB_DST(&bb_copy);
  CHECK_BB_SRC(&bb_copy);

  return dma2d_rgba8888_blend_mono8(&bb_copy);

access_violation:
  apptask_access_violation();
  return false;
}

#endif

// ---------------------------------------------------------------------

#ifdef USE_BUTTON

#include <io/button.h>

bool button_get_event__verified(button_event_t *event) {
  if (!probe_write_access(event, sizeof(*event))) {
    goto access_violation;
  }

  return button_get_event(event);

access_violation:
  apptask_access_violation();
  return false;
}

#endif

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

#ifdef USE_APP_LOADING

ts_t app_root_update__verified(const void *root_packet, size_t root_packet_size,
                               app_root_state_t *state) {
  if (!probe_read_access(root_packet, root_packet_size)) {
    goto access_violation;
  }

  if (!probe_write_access(state, sizeof(*state))) {
    goto access_violation;
  }

  return app_root_update(root_packet, root_packet_size, state);

access_violation:
  apptask_access_violation();
  return TS_EACCES;
}

ts_t app_root_get_timestamp__verified(app_ring_t ring, int64_t *timestamp) {
  if (!probe_write_access(timestamp, sizeof(*timestamp))) {
    goto access_violation;
  }

  return app_root_get_timestamp(ring, timestamp);

access_violation:
  apptask_access_violation();
  return TS_EACCES;
}

ts_t app_arena_get_info__verified(app_arena_info_t *info) {
  if (!probe_write_access(info, sizeof(*info))) {
    goto access_violation;
  }

  return app_arena_get_info(info);

access_violation:
  apptask_access_violation();
  return TS_EACCES;
}

ts_t app_arena_create_image__verified(const void *header, size_t header_size,
                                      const sha256_digest_t *proof,
                                      size_t proof_size,
                                      app_image_handle_t *handle) {
  if (!probe_read_access(header, header_size)) {
    goto access_violation;
  }

  if (!probe_read_access(proof, proof_size)) {
    goto access_violation;
  }

  if (!probe_write_access(handle, sizeof(*handle))) {
    goto access_violation;
  }

  return app_arena_create_image(header, header_size, proof, proof_size, handle);

access_violation:
  apptask_access_violation();
  return TS_EACCES;
}

ts_t app_arena_next_image__verified(app_image_iter_t *state,
                                    app_image_handle_t *handle) {
  if (!probe_write_access(state, sizeof(*state))) {
    goto access_violation;
  }

  if (!probe_write_access(handle, sizeof(*handle))) {
    goto access_violation;
  }

  return app_arena_next_image(state, handle);

access_violation:
  apptask_access_violation();
  return TS_EACCES;
}

ts_t app_image_get_info__verified(app_image_handle_t handle,
                                  app_image_info_t *info) {
  if (!probe_write_access(info, sizeof(*info))) {
    goto access_violation;
  }

  return app_image_get_info(handle, info);

access_violation:
  apptask_access_violation();
  return TS_EACCES;
}

ts_t app_image_write_chunk__verified(app_image_handle_t handle,
                                     const void *data, size_t size,
                                     const sha256_digest_t *hash) {
  if (!probe_read_access(data, size)) {
    goto access_violation;
  }

  if (!probe_read_access(hash, sizeof(*hash))) {
    goto access_violation;
  }

  return app_image_write_chunk(handle, data, size, hash);

access_violation:
  apptask_access_violation();
  return TS_EACCES;
}

ts_t app_image_run__verified(app_image_handle_t handle, systask_id_t *task_id) {
  if (!probe_write_access(task_id, sizeof(*task_id))) {
    goto access_violation;
  }

  return app_image_run(handle, task_id);

access_violation:

  apptask_access_violation();
  return TS_EACCES;
}

ts_t app_image_get_pminfo__verified(app_image_handle_t handle,
                                    systask_postmortem_t *pminfo) {
  if (!probe_write_access(pminfo, sizeof(*pminfo))) {
    goto access_violation;
  }

  return app_image_get_pminfo(handle, pminfo);

access_violation:
  apptask_access_violation();
  return TS_EACCES;
}

#endif  // USE_APP_LOADING

#endif  // KERNEL
