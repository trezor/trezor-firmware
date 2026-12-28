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
#include <trezor_rtl.h>

#include <sys/bootargs.h>
#include <sys/linker_utils.h>
#include <sys/rng.h>
#include <sys/stack_utils.h>
#include <sys/system.h>

#ifdef KERNEL_MODE

const uint8_t AHBPrescTable[16] = {0U, 0U, 0U, 0U, 0U, 0U, 0U, 0U,
                                   1U, 2U, 3U, 4U, 6U, 7U, 8U, 9U};
const uint8_t APBPrescTable[8] = {0U, 0U, 0U, 0U, 1U, 2U, 3U, 4U};

// SYSCLK = ((HSE / PLL1M) * PLL1N) / PLL1P
#if HSE_VALUE == 48000000
#define PLL1M_COEF 12U                     // 4 MHz PLL input
#define PLL1N_COEF 125U                    // 500 MHz VCO
#define PLL1P_COEF 2U                      // 250 MHz
#define PLL1_VCIRANGE RCC_PLL1_VCIRANGE_2  // 4..8 MHz
#else
#error Unsupported HSE frequency
#endif

#define DEFAULT_FREQ 250U

// Non-secure stages do not run SystemInit()
uint32_t SystemCoreClock = DEFAULT_FREQ * 1000000U;

#pragma GCC optimize( \
    "no-stack-protector")  // applies to all functions in this file

#ifndef SECURE_MODE

// The following functions replace ST HAL routines from
// stm32h5xx_hal_rcc.c and stm32h5xx_hal_rcc_ex.c that are not safe to call in
// non-secure mode (e.g. the kernel running in non-secure mode),
// because the RCC peripheral is not fully accessible.

// Clocks are fully configured by secure monitor and the kernel can
// rely on SystemCoreClock variable being set correctly.

uint32_t HAL_RCC_GetHCLKFreq(void) { return SystemCoreClock; }

uint32_t HAL_RCC_GetSysClockFreq(void) { return SystemCoreClock; }

uint32_t HAL_RCCEx_GetPeriphCLKFreq(uint64_t PeriphClk) {
  ensure(sectrue * (PeriphClk == RCC_PERIPHCLK_USART3),
         "Only USART3 supported");
  return SystemCoreClock;
}

#endif  // SECURE_MODE

void SystemInit(void) {
  // SystemInit() runs in every secure stage, PLL1 may already be the system
  // clock. Switch to HSI and stop PLL1 before reconfiguring it.
  RCC->CR |= RCC_CR_HSION;
  while ((RCC->CR & RCC_CR_HSIRDY) == 0U);
  MODIFY_REG(RCC->CFGR1, RCC_CFGR1_SW, RCC_SYSCLKSOURCE_HSI);
  while ((RCC->CFGR1 & RCC_CFGR1_SWS) != RCC_SYSCLKSOURCE_STATUS_HSI);
  RCC->CR &= ~RCC_CR_PLL1ON;
  while ((RCC->CR & RCC_CR_PLL1RDY) != 0U);

  // Disable all interrupts
  RCC->CIER = 0U;

  // VOS0 is required for 250 MHz
  MODIFY_REG(PWR->VOSCR, PWR_VOSCR_VOS, PWR_REGULATOR_VOLTAGE_SCALE0);
  while ((PWR->VOSSR & PWR_VOSSR_VOSRDY) == 0U);

  // Flash wait states and programming delay for 250 MHz at VOS0
  FLASH->ACR = (FLASH->ACR & ~(FLASH_ACR_LATENCY | FLASH_ACR_WRHIGHFREQ)) |
               FLASH_LATENCY_5 | FLASH_PROGRAMMING_DELAY_2;
  while ((FLASH->ACR & FLASH_ACR_LATENCY) != FLASH_LATENCY_5);

  __HAL_RCC_HSE_CONFIG(RCC_HSE_ON);
  while ((RCC->CR & RCC_CR_HSERDY) == 0U);

  __HAL_RCC_PLL1_CONFIG(RCC_PLL1_SOURCE_HSE, PLL1M_COEF, PLL1N_COEF, PLL1P_COEF,
                        2U, 2U);
  __HAL_RCC_PLL1_FRACN_DISABLE();
  __HAL_RCC_PLL1_VCIRANGE(PLL1_VCIRANGE);
  __HAL_RCC_PLL1_VCORANGE(RCC_PLL1_VCORANGE_WIDE);
  __HAL_RCC_PLL1_CLKOUT_ENABLE(RCC_PLL1_DIVP);
  __HAL_RCC_PLL1_ENABLE();
  while ((RCC->CR & RCC_CR_PLL1RDY) == 0U);

  // HSI48 is the RNG kernel clock
  __HAL_RCC_HSI48_ENABLE();
  while ((RCC->CR & RCC_CR_HSI48RDY) == 0U);
  __HAL_RCC_RNG_CONFIG(RCC_RNGCLKSOURCE_HSI48);

  // HCLK = PCLK1 = PCLK2 = PCLK3 = SYSCLK
  RCC->CFGR2 &=
      ~(RCC_CFGR2_HPRE | RCC_CFGR2_PPRE1 | RCC_CFGR2_PPRE2 | RCC_CFGR2_PPRE3);

  MODIFY_REG(RCC->CFGR1, RCC_CFGR1_SW, RCC_SYSCLKSOURCE_PLLCLK);
  while ((RCC->CFGR1 & RCC_CFGR1_SWS) != RCC_SYSCLKSOURCE_STATUS_PLLCLK);

  // this will be overriden by static initialization
  SystemCoreClock = DEFAULT_FREQ * 1000000U;

  // enable clock security system
  RCC->CR |= RCC_CR_HSECSSON;

  // set CP10 and CP11 to enable full access to the fpu coprocessor;
  SCB->CPACR |=
      ((3UL << 20U) | (3UL << 22U)); /* set CP10 and CP11 Full Access */

#if defined(__ARM_FEATURE_CMSE) && (__ARM_FEATURE_CMSE == 3U)
  SCB_NS->CPACR |=
      ((3UL << 20U) | (3UL << 22U)); /* set CP10 and CP11 Full Access */
#endif

  // enable instruction cache in default 2-way mode
  ICACHE->CR = ICACHE_CR_EN;

  // Set Interrupt Group Priority
  HAL_NVIC_SetPriorityGrouping(NVIC_PRIORITYGROUP_4);

  // Enable GPIO clocks
  __HAL_RCC_GPIOA_CLK_ENABLE();
  __HAL_RCC_GPIOB_CLK_ENABLE();
  __HAL_RCC_GPIOC_CLK_ENABLE();
  __HAL_RCC_GPIOD_CLK_ENABLE();

  // TAMP writes (incl. BKERASE) need backup domain access and the APB clock
  SET_BIT(PWR->DBPCR, PWR_DBPCR_DBP);
  while (HAL_IS_BIT_CLR(PWR->DBPCR, PWR_DBPCR_DBP));
  __HAL_RCC_RTCAPB_CLK_ENABLE();
}

#ifdef BOARDLOADER
__attribute((no_stack_protector)) void reset_handler(void) {
#else
__attribute((no_stack_protector)) void reset_handler(startup_args_t* args) {
#endif

  // Set stack pointer limit for checking stack overflow
  __set_MSPLIM((uintptr_t)&_stack_section_start + 128);

  // Now .bss, .data are not initialized yet - we need to be
  // careful with global variables. They are not initialized,
  // contain random values and will be rewritten in the succesive
  // code

#ifdef SECURE_MODE
  // Initialize system clocks
  SystemInit();
#endif

  // Clear unused part of stack
  clear_unused_stack();

#ifdef SECURE_MODE
  // Initialize random number generator
  rng_init();

  // Clear all memory except stack.
  // Keep also bootargs in bootloader and boardloader.
  memregion_t region = MEMREGION_ALL_STARTUP_RAM;

  MEMREGION_DEL_SECTION(&region, _stack_section);
#if defined BOARDLOADER || defined BOOTLOADER
  MEMREGION_DEL_SECTION(&region, _bootargs_ram);
#endif

#ifdef BOARDLOADER
  memregion_fill(&region, rng_get());
#endif
  memregion_fill(&region, 0);
#endif  // SECURE_MODE

  // Initialize .bss, .data, ...
  init_linker_sections();

  // Initialize stack protector guard value
  extern uint32_t __stack_chk_guard;
  __stack_chk_guard = rng_get();

  // Now everything is perfectly initialized and we can do anything
  // in C code

#ifdef BOOTLOADER
  bootargs_init(0);
#endif

#ifndef BOARDLOADER
  startup_args_import(args);
#endif

  // Enable interrupts and fault handlers
  __enable_fault_irq();

  // Run application
  extern int main(void);
  int main_result = main();

  system_exit(main_result);
}

#endif  // #ifdef KERNEL_MODE
