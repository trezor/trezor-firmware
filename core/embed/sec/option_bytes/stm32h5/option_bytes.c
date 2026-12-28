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

#include <trezor_bsp.h>
#include <trezor_model.h>
#include <trezor_rtl.h>

#ifdef SECURE_MODE

#include <sec/option_bytes.h>

#pragma GCC optimize( \
    "no-stack-protector")  // applies to all functions in this file

#if PRODUCTION
// TODO: product state (Closed or Locked), DA provisioning and WRP
#error "STM32H5 production option bytes are not defined yet"
#endif

#ifdef VDD_3V3
// BOR level 3, around 2.7 V
#define WANT_BOR (FLASH_OPTSR_BORH_EN | OB_BOR_LEVEL_3)
#elif VDD_1V8
// BOR off, level 1 (2.1 V) is above the supply
#define WANT_BOR (OB_BOR_LEVEL_1)
#else
#error "VDD_3V3 or VDD_1V8 must be defined"
#endif

#define BOOT_LOCK_ON 0xB4
#define BOOT_LOCK_OFF 0xC3

// Product state Open, OEM boot from user flash, no bank swap
#define OPTSR_MASK                                                            \
  (FLASH_OPTSR_PRODUCT_STATE | FLASH_OPTSR_BOOT_UBE | FLASH_OPTSR_SWAP_BANK | \
   FLASH_OPTSR_BORH_EN | FLASH_OPTSR_BOR_LEV)
#define OPTSR_VALUE (OB_PROD_STATE_OPEN | OB_UBE_OEM_IROT | WANT_BOR)

#define OPTSR2_MASK FLASH_OPTSR2_TZEN
#define OPTSR2_VALUE OB_TZEN_ENABLE

#define SECBOOTR_ADDR (BOARDLOADER_START & FLASH_BOOTR_BOOTADD)

#define SECTOR_RANGE(start, end)              \
  (((start) << FLASH_SECWMR_SECWM_STRT_Pos) | \
   ((end) << FLASH_SECWMR_SECWM_END_Pos))
#define SECTOR_RANGE_MASK (FLASH_SECWMR_SECWM_STRT | FLASH_SECWMR_SECWM_END)

_Static_assert(SECRET_SECTOR_START == 0, "secret sector start must be 0");

// Bank 1: secret, BHK and boardloader secure, secret hidden (HDP)
#define SECWM1R_VALUE SECTOR_RANGE(SECRET_SECTOR_START, BOARDLOADER_SECTOR_END)
#define HDP1R_VALUE SECTOR_RANGE(SECRET_SECTOR_START, SECRET_SECTOR_END)
// Bank 2: empty areas (start > end)
#define SECWM2R_VALUE SECTOR_RANGE(0xFF, 0x00)
#define HDP2R_VALUE SECTOR_RANGE(0x01, 0x00)

// No write protection
#define WRPR_VALUE FLASH_WRPR_WRPSG

#define FLASH_SR_ALL_ERRORS                                                 \
  (FLASH_SR_WRPERR | FLASH_SR_PGSERR | FLASH_SR_STRBERR | FLASH_SR_INCERR | \
   FLASH_SR_OPTCHANGEERR)

#define FLASH_CCR_ALL                                                \
  (FLASH_CCR_CLR_EOP | FLASH_CCR_CLR_WRPERR | FLASH_CCR_CLR_PGSERR | \
   FLASH_CCR_CLR_STRBERR | FLASH_CCR_CLR_INCERR | FLASH_CCR_CLR_OPTCHANGEERR)

#define FLASH_SR_BUSY (FLASH_SR_BSY | FLASH_SR_WBNE | FLASH_SR_DBNE)

static inline bool field_ok(uint32_t reg, uint32_t mask, uint32_t value) {
  return (reg & mask) == value;
}

static secbool flash_check_option_bytes(void) {
  if (!field_ok(FLASH->OPTSR_CUR, OPTSR_MASK, OPTSR_VALUE)) {
    return secfalse;
  }
  if (!field_ok(FLASH->OPTSR2_CUR, OPTSR2_MASK, OPTSR2_VALUE)) {
    return secfalse;
  }
  if (FLASH->SECBOOTR_CUR != (SECBOOTR_ADDR | BOOT_LOCK_ON)) {
    return secfalse;
  }
  if (!field_ok(FLASH->SECWM1R_CUR, SECTOR_RANGE_MASK, SECWM1R_VALUE) ||
      !field_ok(FLASH->SECWM2R_CUR, SECTOR_RANGE_MASK, SECWM2R_VALUE)) {
    return secfalse;
  }
  if (!field_ok(FLASH->HDP1R_CUR, SECTOR_RANGE_MASK, HDP1R_VALUE) ||
      !field_ok(FLASH->HDP2R_CUR, SECTOR_RANGE_MASK, HDP2R_VALUE)) {
    return secfalse;
  }
  if (!field_ok(FLASH->WRP11R_CUR, FLASH_WRPR_WRPSG, WRPR_VALUE) ||
      !field_ok(FLASH->WRP12R_CUR, FLASH_WRPR_WRPSG, WRPR_VALUE) ||
      !field_ok(FLASH->WRP21R_CUR, FLASH_WRPR_WRPSG, WRPR_VALUE) ||
      !field_ok(FLASH->WRP22R_CUR, FLASH_WRPR_WRPSG, WRPR_VALUE)) {
    return secfalse;
  }
  return sectrue;
}

static void flash_wait_idle(void) {
  while ((FLASH->NSSR & FLASH_SR_BUSY) != 0);
  while ((FLASH->SECSR & FLASH_SR_BUSY) != 0);
}

static void flash_clear_errors(void) {
  FLASH->NSCCR = FLASH_CCR_ALL;
  FLASH->SECCCR = FLASH_CCR_ALL;
}

static inline void prg_write(volatile uint32_t *reg, uint32_t mask,
                             uint32_t value) {
  *reg = (*reg & ~mask) | value;
}

// Starts the option byte change and returns the error flags
static uint32_t flash_commit_option_bytes(void) {
  flash_wait_idle();
  FLASH->OPTCR |= FLASH_OPTCR_OPTSTART;
  flash_wait_idle();
  uint32_t errors = (FLASH->NSSR | FLASH->SECSR) & FLASH_SR_ALL_ERRORS;
  flash_clear_errors();
  return errors;
}

static uint32_t flash_set_option_bytes(void) {
  flash_wait_idle();
  flash_clear_errors();

  if ((FLASH->OPTCR & FLASH_OPTCR_OPTLOCK) != 0) {
    FLASH->OPTKEYR = FLASH_OPT_KEY1;
    FLASH->OPTKEYR = FLASH_OPT_KEY2;
  }
  if ((FLASH->OPTCR & FLASH_OPTCR_OPTLOCK) != 0) {
    // a failed unlock blocks OPTCR until the next reset
    return FLASH_SR_OPTCHANGEERR;
  }

  prg_write(&FLASH->OPTSR_PRG, OPTSR_MASK, OPTSR_VALUE);
  prg_write(&FLASH->OPTSR2_PRG, OPTSR2_MASK, OPTSR2_VALUE);
  prg_write(&FLASH->SECWM1R_PRG, SECTOR_RANGE_MASK, SECWM1R_VALUE);
  prg_write(&FLASH->SECWM2R_PRG, SECTOR_RANGE_MASK, SECWM2R_VALUE);
  prg_write(&FLASH->HDP1R_PRG, SECTOR_RANGE_MASK, HDP1R_VALUE);
  prg_write(&FLASH->HDP2R_PRG, SECTOR_RANGE_MASK, HDP2R_VALUE);
  prg_write(&FLASH->WRP11R_PRG, FLASH_WRPR_WRPSG, WRPR_VALUE);
  prg_write(&FLASH->WRP12R_PRG, FLASH_WRPR_WRPSG, WRPR_VALUE);
  prg_write(&FLASH->WRP21R_PRG, FLASH_WRPR_WRPSG, WRPR_VALUE);
  prg_write(&FLASH->WRP22R_PRG, FLASH_WRPR_WRPSG, WRPR_VALUE);
  // SECBOOTADD can change only while unlocked, so set the lock separately
  FLASH->SECBOOTR_PRG = SECBOOTR_ADDR | BOOT_LOCK_OFF;

  uint32_t errors = flash_commit_option_bytes();

  if (errors == 0) {
    FLASH->SECBOOTR_PRG = SECBOOTR_ADDR | BOOT_LOCK_ON;
    errors = flash_commit_option_bytes();
  }

  FLASH->OPTCR |= FLASH_OPTCR_OPTLOCK;

  return errors;
}

void option_bytes_check_oem_keys(void) {
  // STM32H5 has no OEM keys; regression credentials live in OBK
}

secbool option_bytes_configure(void) {
  if (sectrue == flash_check_option_bytes()) {
    return sectrue;  // we DID NOT have to change the option bytes
  }

  // Unless the product state is Open, nothing above can be changed
  ensure(sectrue * ((FLASH->OPTSR_CUR & FLASH_OPTSR_PRODUCT_STATE) ==
                    OB_PROD_STATE_OPEN),
         "product state");

  for (int attempt = 0; attempt < 3; attempt++) {
    flash_set_option_bytes();
    if (sectrue == flash_check_option_bytes()) {
      // a reset is needed to apply the boot address and TZEN
      return secfalse;  // notify that we DID have to change the option bytes
    }
  }

  ensure(secfalse, "option bytes");
  return secfalse;
}

#endif  // SECURE_MODE
