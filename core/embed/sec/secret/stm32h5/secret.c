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

#ifdef SECURE_MODE

#include <trezor_bsp.h>
#include <trezor_model.h>
#include <trezor_rtl.h>

#include <sec/secret.h>
#include <sys/flash.h>
#include <sys/flash_utils.h>
#include <sys/mpu.h>
#include <sys/rng.h>
#include "memzero.h"

// Flash storage part of the secret module. BHK loading and key slots are
// not implemented yet.

#define HDPL_INCREMENT 0x6A
#define HDPL0 0xB4
#define HDPL1 0x51

#define SECRET_HEADER_MAGIC "TRZS"
#define SECRET_HEADER_MAGIC_LEN (sizeof(SECRET_HEADER_MAGIC) - 1)

static secbool secret_verify_header(void) {
  uint8_t *addr = (uint8_t *)flash_area_get_address(
      &SECRET_AREA, SECRET_HEADER_OFFSET, SECRET_HEADER_LEN);

  if (addr == NULL) {
    return secfalse;
  }

  mpu_mode_t mpu_mode = mpu_reconfig(MPU_MODE_SECRET);

  secbool header_present =
      memcmp(addr, SECRET_HEADER_MAGIC, SECRET_HEADER_MAGIC_LEN) == 0
          ? sectrue
          : secfalse;

  mpu_restore(mpu_mode);

  return header_present;
}

void secret_erase(void) {
  mpu_mode_t mpu_mode = mpu_reconfig(MPU_MODE_SECRET);
  ensure(flash_area_erase(&SECRET_AREA, NULL), "secret erase");
  mpu_restore(mpu_mode);
}

static void secret_write_header(void) {
  uint8_t header[SECRET_HEADER_LEN] = {0};
  memcpy(header, SECRET_HEADER_MAGIC, SECRET_HEADER_MAGIC_LEN);
  ensure(secret_write(header, SECRET_HEADER_OFFSET, SECRET_HEADER_LEN),
         "secret write header failed");
}

static secbool secret_ensure_initialized(void) {
  if (sectrue != secret_verify_header()) {
    secret_erase();
    secret_write_header();
    return secfalse;
  }
  return sectrue;
}

secbool secret_write(const uint8_t *data, uint32_t offset, uint32_t len) {
  mpu_mode_t mpu_mode = mpu_reconfig(MPU_MODE_SECRET);
  ensure(flash_unlock_write(), "secret write");
  secbool result = flash_area_write_data(&SECRET_AREA, offset, data, len);
  ensure(flash_lock_write(), "secret write");
  mpu_restore(mpu_mode);
  return result;
}

secbool secret_read(uint8_t *data, uint32_t offset, uint32_t len) {
  if (sectrue != secret_verify_header()) {
    return secfalse;
  }
  uint8_t *addr = (uint8_t *)flash_area_get_address(&SECRET_AREA, offset, len);

  if (addr == NULL) {
    return secfalse;
  }

  mpu_mode_t mpu_mode = mpu_reconfig(MPU_MODE_SECRET);
  memcpy(data, addr, len);
  mpu_restore(mpu_mode);

  return sectrue;
}

void secret_bhk_regenerate(void) {
  mpu_mode_t mpu_mode = mpu_reconfig(MPU_MODE_SECRET);

  ensure(flash_area_erase(&BHK_AREA, NULL), "Failed regenerating BHK");
  ensure(flash_unlock_write(), "Failed regenerating BHK");
  uint32_t val[8] = {0};
  for (size_t j = 0; j < ARRAY_LENGTH(val); j++) {
    val[j] = rng_get();
  }
  secbool res = flash_area_write_data(&BHK_AREA, 0, val, sizeof(val));
  memzero(val, sizeof(val));
  ensure(res, "Failed regenerating BHK");

  mpu_restore(mpu_mode);

  ensure(flash_lock_write(), "Failed regenerating BHK");
}

// HDPL >= 2 hides the HDP area (the secret sectors) until reset
static void secret_disable_access(void) {
  __HAL_RCC_SBS_CLK_ENABLE();
  if ((SBS->HDPLSR & SBS_HDPLSR_HDPL) == HDPL1) {
    SBS->HDPLCR = HDPL_INCREMENT;
  }
  uint32_t hdpl = SBS->HDPLSR & SBS_HDPLSR_HDPL;
  ensure((hdpl != HDPL0) * (hdpl != HDPL1) * sectrue, "HDPL not incremented");
}

void secret_prepare_fw(secbool allow_run_with_secret,
                       secbool allow_provisioning_access) {
  // TODO: BHK load/lock, key caching and provisioning access
  (void)allow_run_with_secret;
  (void)allow_provisioning_access;
  secret_disable_access();
}

void secret_init(void) { secret_ensure_initialized(); }

void secret_safety_erase(void) {
  secret_init();
  secret_bhk_regenerate();
}

#endif  // SECURE_MODE
