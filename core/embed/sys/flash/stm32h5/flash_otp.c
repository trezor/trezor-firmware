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
#include <trezor_rtl.h>

#include <sys/flash.h>
#include <sys/flash_otp.h>
#include <sys/mpu.h>

// Virgin OTP half-words read as 0xFFFF with a double ECC error (ECCD)
#define OTP_VIRGIN 0xFFFF

void flash_otp_init() {
  // intentionally left empty
}

// Reads one OTP block with 16-bit accesses (8-bit accesses fault).
// The ECCD NMI is masked; virgin half-words are reported as 0xFFFF.
static secbool flash_otp_read_block(uint8_t block,
                                    uint16_t data[FLASH_OTP_BLOCK_SIZE / 2]) {
  const volatile uint16_t *addr =
      (const volatile uint16_t *)(FLASH_OTP_BASE +
                                  block * FLASH_OTP_BLOCK_SIZE);
  secbool ret = sectrue;

  __HAL_RCC_SBS_CLK_ENABLE();
  uint32_t eccnmir = SBS->ECCNMIR;
  SBS->ECCNMIR = SBS_ECCNMIR_ECCNMI_MASK_EN;

  mpu_mode_t mpu_mode = mpu_reconfig(MPU_MODE_OTP);

  FLASH->ECCDETR = FLASH_ECCR_ECCD;
  FLASH->ECCCORR |= FLASH_ECCR_ECCC;

  for (size_t i = 0; i < FLASH_OTP_BLOCK_SIZE / 2; i++) {
    data[i] = addr[i];
    if ((FLASH->ECCDETR & FLASH_ECCR_ECCD) != 0) {
      if ((FLASH->ECCDR & 0xFFFF) != OTP_VIRGIN) {
        ret = secfalse;
      }
      data[i] = OTP_VIRGIN;
      FLASH->ECCDETR = FLASH_ECCR_ECCD;
    }
    if ((FLASH->ECCCORR & FLASH_ECCR_ECCC) != 0) {
      FLASH->ECCCORR |= FLASH_ECCR_ECCC;
    }
  }

  mpu_restore(mpu_mode);

  SBS->ECCNMIR = eccnmir;

  return ret;
}

secbool flash_otp_read(uint8_t block, uint8_t offset, uint8_t *data,
                       uint8_t datalen) {
  if (block >= FLASH_OTP_NUM_BLOCKS ||
      offset + datalen > FLASH_OTP_BLOCK_SIZE) {
    return secfalse;
  }

  uint16_t buf[FLASH_OTP_BLOCK_SIZE / 2];
  if (sectrue != flash_otp_read_block(block, buf)) {
    return secfalse;
  }

  memcpy(data, (uint8_t *)buf + offset, datalen);

  return sectrue;
}

secbool flash_otp_write(uint8_t block, uint8_t offset, const uint8_t *data,
                        uint8_t datalen) {
  // OTP is programmed in half-words
  if (datalen % 2 != 0 || offset % 2 != 0) {
    return secfalse;
  }
  if (block >= FLASH_OTP_NUM_BLOCKS ||
      offset + datalen > FLASH_OTP_BLOCK_SIZE) {
    return secfalse;
  }

  // a programmed half-word must not be written again
  uint16_t buf[FLASH_OTP_BLOCK_SIZE / 2];
  if (sectrue != flash_otp_read_block(block, buf)) {
    return secfalse;
  }
  for (uint8_t i = 0; i < datalen; i += 2) {
    if (buf[(offset + i) / 2] != OTP_VIRGIN) {
      return secfalse;
    }
  }

  mpu_mode_t mpu_mode = mpu_reconfig(MPU_MODE_OTP);

  ensure(flash_unlock_write(), NULL);
  for (uint8_t i = 0; i < datalen; i += 2) {
    uint32_t address =
        FLASH_OTP_BASE + block * FLASH_OTP_BLOCK_SIZE + offset + i;
    uint16_t halfword = data[i] | (data[i + 1] << 8);
    ensure(
        sectrue * (HAL_OK == HAL_FLASH_Program(FLASH_TYPEPROGRAM_HALFWORD_OTP,
                                               address, (uint32_t)&halfword)),
        NULL);
  }
  ensure(flash_lock_write(), NULL);

  mpu_restore(mpu_mode);

  return sectrue;
}

secbool flash_otp_lock(uint8_t block) {
  if (block >= FLASH_OTP_NUM_BLOCKS) {
    return secfalse;
  }

  uint16_t buf[FLASH_OTP_BLOCK_SIZE / 2];
  if (sectrue != flash_otp_read_block(block, buf)) {
    return secfalse;
  }

  // check that all quadwords in the block have been written to
  for (size_t qw = 0; qw < FLASH_OTP_BLOCK_SIZE / 16; qw++) {
    secbool qw_written = secfalse;
    for (size_t i = 0; i < 8; i++) {
      if (buf[qw * 8 + i] != OTP_VIRGIN) {
        qw_written = sectrue;
      }
    }
    if (qw_written != sectrue) {
      return secfalse;
    }
  }

  return sectrue;
}

secbool flash_otp_is_locked(uint8_t block) {
  if (block >= FLASH_OTP_NUM_BLOCKS) {
    return secfalse;
  }

  uint16_t buf[FLASH_OTP_BLOCK_SIZE / 2];
  if (sectrue != flash_otp_read_block(block, buf)) {
    // unreadable block is treated as locked
    return sectrue;
  }

  // considering block locked if any half-word in the block is written
  for (size_t i = 0; i < FLASH_OTP_BLOCK_SIZE / 2; i++) {
    if (buf[i] != OTP_VIRGIN) {
      return sectrue;
    }
  }

  return secfalse;
}

#endif  // SECURE_MODE
