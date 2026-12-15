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
 * SLH-DSA-SHA2 (n = 16, compressed ADRS) digests on the STM32U5 HASH
 * peripheral: SHA-256(seed block || ADRSc || data) truncated to 16 bytes,
 * where data is the 16-byte value of an F or PRF, or the 32-byte pair of
 * an H. Three routines share the same steps, each also in a _ctx form
 * that resumes from a saved context instead (below):
 *
 *   slh_hw_chain16     a WOTS chain: `steps` F calls, hash addresses h ..
 *   slh_hw_fors_leaf16 a FORS / PORS+FP leaf: PRF(SK.seed), then F of it
 *   slh_hw_h16         one Merkle node H(left || right)
 *
 * The C code in slh_hash_sha2_hw.c does the same, but what the compiler
 * makes of it moves with unrelated changes: one build kept the chain value
 * in registers, another spilled it to the stack inside the loop, and with
 * the stack in SRAM that alone made signing 10% slower. Here the values
 * stay in r4-r7 (r4-r11 for H); per digest only the 16 seed words and 5
 * ADRS words are read from memory.
 *
 * Common arguments:
 *   aw    ADRSc as six little-endian words; only aw[0..3] and the low half
 *         of aw[4] are read (the hash address is written here)
 *   seed  PK.seed padded to the 64-byte block, as written to DIN
 *   hash  base address of the HASH registers (secure or non-secure alias)
 * Values are little-endian loads of their bytes, as the digest registers
 * read through rev.
 */

  .syntax unified
  .thumb
  .text

#if defined(SLH_HW_LAYOUT_PAD) && SLH_HW_LAYOUT_PAD > 0
/* Layout experiments only: SLH_HW_LAYOUT_PAD bytes before the routines,
   which moves them in flash (and in the instruction cache). */
slh_hw_layout_pad:
  .rept (SLH_HW_LAYOUT_PAD / 4)
  nop.w
  .endr
#endif

  .equ HASH_CR,  0x00
  .equ HASH_DIN, 0x04
  .equ HASH_STR, 0x08
  .equ HASH_HR0, 0x0C
  .equ HASH_SR,  0x24
  .equ CR_SHA256_BYTES, 0x00060020  /* ALGO = SHA-256, DATATYPE = bytes */
  .equ CR_INIT,  0x4
  .equ SR_DINIS, 0x1
  .equ SR_DCIS,  0x2
  .equ STR_NBLW_16, 16             /* 38 or 54 bytes after the seed block */
  .equ STR_DCAL, 0x100

/* How a digest starts, the defaults being the measured best (Safe 7: an F
 * from the seed block in 243 cycles instead of 277):
 *   SLH_HW_CR_ONCE = 1     start the engine with one CR write
 *                          (configuration and INIT together, as ST's HAL
 *                          starts a hash); 0: two
 *   SLH_HW_SEED_ZEROS = 1  n = 16 only: words 4..15 of the seed block are
 *                          zero (PK.seed is 16 bytes), so they are written
 *                          from a register: the same 16 data writes, 6 loads
 *                          fewer per digest; 0: loaded with the rest */
#ifndef SLH_HW_CR_ONCE
#define SLH_HW_CR_ONCE 1
#endif
#ifndef SLH_HW_SEED_ZEROS
#define SLH_HW_SEED_ZEROS 1
#endif

/* Register conventions inside the routines:
 *   r0 HASH base, r1 seed, r2 r3 scratch, r12 rev(hash address),
 *   r4-r7 the value (r4-r11 for H) */

/* INIT with the algorithm and the data type. */
.macro HW_INIT
#if SLH_HW_CR_ONCE
  movw r2, #:lower16:(CR_SHA256_BYTES | CR_INIT)
  movt r2, #:upper16:(CR_SHA256_BYTES | CR_INIT)
  str r2, [r0, #HASH_CR]
#else
  movw r2, #:lower16:CR_SHA256_BYTES
  movt r2, #:upper16:CR_SHA256_BYTES
  str r2, [r0, #HASH_CR]
  orr r2, r2, #CR_INIT
  str r2, [r0, #HASH_CR]
#endif
.endm

.macro HW_SEED_PAIR off
  ldrd r2, r3, [r1, #\off]
  str r2, [r0, #HASH_DIN]
  str r3, [r0, #HASH_DIN]
.endm

/* Initialise the engine and write the seed block. The engine starts on it
   when the next word arrives. */
.macro HW_START_SEED
  HW_INIT
  .irp off, 0, 8, 16, 24, 32, 40, 48, 56
  HW_SEED_PAIR \off
  .endr
.endm

/* The same for n = 16, where only the first four words of the block are
   PK.seed. Never for other n: slh_hw_digest_n keeps HW_START_SEED. */
.macro HW_START_SEED16
#if SLH_HW_SEED_ZEROS
  HW_INIT
  HW_SEED_PAIR 0
  HW_SEED_PAIR 8
  mov r2, #0
  .rept 12
  str r2, [r0, #HASH_DIN]
  .endr
#else
  HW_START_SEED
#endif
.endm

/* ADRSc words 0..4 from \aw, the hash address from r12: word 0, wait until
   the FIFO takes the rest, words 1..3, then word 4 with the top half of
   the hash address (rev(h) low half). */
.macro HW_ADRS aw
  ldrd r2, r3, [\aw, #0]
  str r2, [r0, #HASH_DIN]
1:
  ldr r2, [r0, #HASH_SR]
  tst r2, #SR_DINIS
  beq 1b
  str r3, [r0, #HASH_DIN]
  ldrd r2, r3, [\aw, #8]
  str r2, [r0, #HASH_DIN]
  str r3, [r0, #HASH_DIN]
  ldrh r3, [\aw, #16]
  orr r2, r3, r12, lsl #16
  str r2, [r0, #HASH_DIN]
.endm

/* ADRSc word 5 (the bottom half of the hash address) and a 16-byte value
   in r4-r7, shifted by two bytes. */
.macro HW_DATA4
  lsr r3, r12, #16
  orr r3, r3, r4, lsl #16
  str r3, [r0, #HASH_DIN]
  lsr r2, r4, #16
  orr r2, r2, r5, lsl #16
  str r2, [r0, #HASH_DIN]
  lsr r2, r5, #16
  orr r2, r2, r6, lsl #16
  str r2, [r0, #HASH_DIN]
  lsr r2, r6, #16
  orr r2, r2, r7, lsl #16
  str r2, [r0, #HASH_DIN]
  lsr r2, r7, #16
  str r2, [r0, #HASH_DIN]
.endm

/* The same for a 32-byte pair in r4-r11. */
.macro HW_DATA8
  lsr r3, r12, #16
  orr r3, r3, r4, lsl #16
  str r3, [r0, #HASH_DIN]
  lsr r2, r4, #16
  orr r2, r2, r5, lsl #16
  str r2, [r0, #HASH_DIN]
  lsr r2, r5, #16
  orr r2, r2, r6, lsl #16
  str r2, [r0, #HASH_DIN]
  lsr r2, r6, #16
  orr r2, r2, r7, lsl #16
  str r2, [r0, #HASH_DIN]
  lsr r2, r7, #16
  orr r2, r2, r8, lsl #16
  str r2, [r0, #HASH_DIN]
  lsr r2, r8, #16
  orr r2, r2, r9, lsl #16
  str r2, [r0, #HASH_DIN]
  lsr r2, r9, #16
  orr r2, r2, r10, lsl #16
  str r2, [r0, #HASH_DIN]
  lsr r2, r10, #16
  orr r2, r2, r11, lsl #16
  str r2, [r0, #HASH_DIN]
  lsr r2, r11, #16
  str r2, [r0, #HASH_DIN]
.endm

/* Last word holds 2 valid bytes; start the digest, wait, read 16 bytes of
   it into r4-r7. */
.macro HW_FINISH
  movs r2, #STR_NBLW_16
  str r2, [r0, #HASH_STR]
  movw r2, #(STR_NBLW_16 | STR_DCAL)
  str r2, [r0, #HASH_STR]
2:
  ldr r2, [r0, #HASH_SR]
  tst r2, #SR_DCIS
  beq 2b
  ldr r4, [r0, #HASH_HR0]
  rev r4, r4
  ldr r5, [r0, #HASH_HR0 + 4]
  rev r5, r5
  ldr r6, [r0, #HASH_HR0 + 8]
  rev r6, r6
  ldr r7, [r0, #HASH_HR0 + 12]
  rev r7, r7
.endm

/*
 * void slh_hw_chain16(uint32_t d[4], const uint32_t aw[6],
 *                     const uint32_t seed[16], uint32_t h, uint32_t steps,
 *                     uintptr_t hash);
 * d in and out.
 */
  .global slh_hw_chain16
  .type slh_hw_chain16, %function
  .p2align 4
slh_hw_chain16:
  push {r4-r11, lr}
  ldr r10, [sp, #36]          /* steps */
  cmp r10, #0
  beq 9f
  mov lr, r0                  /* d */
  mov r8, r1                  /* aw */
  mov r1, r2                  /* seed */
  mov r9, r3                  /* h */
  ldr r0, [sp, #40]           /* HASH base */
  add r10, r10, r9            /* end */
  ldm lr, {r4-r7}
  .p2align 4
3:
  rev r12, r9
  HW_START_SEED16
  HW_ADRS r8
  HW_DATA4
  HW_FINISH
  add r9, r9, #1
  cmp r9, r10
  bne 3b
  stm lr, {r4-r7}
  movs r2, #0
  movs r3, #0
  mov r12, r2
9:
  pop {r4-r11, pc}
  .size slh_hw_chain16, .-slh_hw_chain16

/*
 * void slh_hw_fors_leaf16(uint32_t out[4], const uint32_t prf_aw[6],
 *                         const uint32_t leaf_aw[6], const uint32_t sk[4],
 *                         const uint32_t seed[16], uint32_t idx,
 *                         uintptr_t hash);
 * out = F(PRF(SK.seed)) at FORS index idx; the secret stays in r4-r7.
 */
  .global slh_hw_fors_leaf16
  .type slh_hw_fors_leaf16, %function
  .p2align 4
slh_hw_fors_leaf16:
  push {r4-r11, lr}
  mov lr, r0                  /* out */
  mov r8, r1                  /* prf_aw */
  mov r9, r2                  /* leaf_aw */
  ldm r3, {r4-r7}             /* SK.seed */
  ldr r1, [sp, #36]           /* seed */
  ldr r12, [sp, #40]          /* idx */
  rev r12, r12
  ldr r0, [sp, #44]           /* HASH base */
  HW_START_SEED16
  HW_ADRS r8
  HW_DATA4
  HW_FINISH
  HW_START_SEED16
  HW_ADRS r9
  HW_DATA4
  HW_FINISH
  stm lr, {r4-r7}
  movs r2, #0
  movs r3, #0
  mov r12, r2
  pop {r4-r11, pc}
  .size slh_hw_fors_leaf16, .-slh_hw_fors_leaf16

/*
 * void slh_hw_h16(uint32_t out[4], const uint32_t aw[6],
 *                 const uint32_t pair[8], const uint32_t seed[16],
 *                 uint32_t h, uintptr_t hash);
 * out = H(pair) with tree height in aw and tree index h.
 */
  .global slh_hw_h16
  .type slh_hw_h16, %function
  .p2align 4
slh_hw_h16:
  push {r0, r4-r11, lr}
  mov lr, r1                  /* aw */
  ldm r2, {r4-r11}            /* left || right */
  mov r1, r3                  /* seed */
  ldr r12, [sp, #40]          /* h */
  rev r12, r12
  ldr r0, [sp, #44]           /* HASH base */
  HW_START_SEED16
  HW_ADRS lr
  HW_DATA8
  HW_FINISH
  ldr r2, [sp, #0]            /* out */
  stm r2, {r4-r7}
  movs r2, #0
  movs r3, #0
  mov r12, r2
  pop {r0, r4-r11, pc}
  .size slh_hw_h16, .-slh_hw_h16

/*
 * FIPS 205 digests resumed from a saved HASH context instead of the seed
 * block (sha2-hw-ctx). The context is CSR0..21 after the seed block and one
 * data word: configuration, the pending word (CSR1), the length, and the
 * state twice (prodtest slh-hw-ctxmap). CSR1 is written with the digest's
 * ADRSc word 0, so one context serves every address of a key. The
 * registers go after INIT, in one consecutive burst: about 6.5 cycles each,
 * against 15 for scattered writes.
 *
 * Same arguments as the padded routines, with `ctx` (22 words) in place of
 * `seed`.
 */
  .equ HASH_CSR0, 0xF8

/* INIT, then CSR0..21 from the context at r1, CSR1 = ADRSc word 0. */
.macro HW_START_CTX aw
  HW_INIT
  ldr r2, [r1, #0]
  ldr r3, [\aw, #0]
  strd r2, r3, [r0, #HASH_CSR0]
  .irp off, 8, 16, 24, 32, 40, 48, 56, 64, 72, 80
  ldrd r2, r3, [r1, #\off]
  strd r2, r3, [r0, #(HASH_CSR0 + \off)]
  .endr
.endm

/* ADRSc word 0 is pending in the context: wait for the engine, then
   words 1..4 as HW_ADRS. */
.macro HW_ADRS_PENDING aw
1:
  ldr r2, [r0, #HASH_SR]
  tst r2, #SR_DINIS
  beq 1b
  ldr r3, [\aw, #4]
  str r3, [r0, #HASH_DIN]
  ldrd r2, r3, [\aw, #8]
  str r2, [r0, #HASH_DIN]
  str r3, [r0, #HASH_DIN]
  ldrh r3, [\aw, #16]
  orr r2, r3, r12, lsl #16
  str r2, [r0, #HASH_DIN]
.endm

/*
 * void slh_hw_restore_ctx(const uint32_t ctx[22], uint32_t w0,
 *                         uintptr_t hash);
 * INIT, then CSR0..21 from ctx with CSR1 (the pending first data word) =
 * w0: the start of any digest after the seed block, for the C paths
 * (other n, T streams). The caller waits for DINIS.
 */
  .global slh_hw_restore_ctx
  .type slh_hw_restore_ctx, %function
  .p2align 4
slh_hw_restore_ctx:
#if SLH_HW_CR_ONCE
  movw r3, #:lower16:(CR_SHA256_BYTES | CR_INIT)
  movt r3, #:upper16:(CR_SHA256_BYTES | CR_INIT)
  str r3, [r2, #HASH_CR]
#else
  movw r3, #:lower16:CR_SHA256_BYTES
  movt r3, #:upper16:CR_SHA256_BYTES
  str r3, [r2, #HASH_CR]
  orr r3, r3, #CR_INIT
  str r3, [r2, #HASH_CR]
#endif
  ldr r3, [r0, #0]
#if defined(SLH_HW_TIM6_PROBE) && SLH_HW_TIM6_PROBE && defined(SECMON) && \
    defined(TREZOR_MODEL_T3W1) && (!defined(SLH_HW_C) || !SLH_HW_C)
  .global slh_hw_ctx_store_begin
slh_hw_ctx_store_begin:
#endif
  strd r3, r1, [r2, #HASH_CSR0]
  .irp off, 8, 16, 24, 32, 40, 48, 56, 64, 72, 80
  ldrd r3, r12, [r0, #\off]
  strd r3, r12, [r2, #(HASH_CSR0 + \off)]
  .endr
#if defined(SLH_HW_TIM6_PROBE) && SLH_HW_TIM6_PROBE && defined(SECMON) && \
    defined(TREZOR_MODEL_T3W1) && (!defined(SLH_HW_C) || !SLH_HW_C)
  .global slh_hw_ctx_store_end
slh_hw_ctx_store_end:
#endif
  bx lr
  .size slh_hw_restore_ctx, .-slh_hw_restore_ctx

#if defined(SLH_HW_TIM6_PROBE) && SLH_HW_TIM6_PROBE && defined(SECMON) && \
    defined(TREZOR_MODEL_T3W1) && (!defined(SLH_HW_C) || !SLH_HW_C)
  .global TIM6_IRQHandler
  .type TIM6_IRQHandler, %function
  .thumb_func
TIM6_IRQHandler:
  tst lr, #4
  ite eq
  mrseq r0, msp
  mrsne r0, psp
  mov r1, lr
  b slh_hw_timer_irq
  .size TIM6_IRQHandler, .-TIM6_IRQHandler
#endif

/* slh_hw_chain16 from the context. */
  .global slh_hw_chain16_ctx
  .type slh_hw_chain16_ctx, %function
  .p2align 4
slh_hw_chain16_ctx:
  push {r4-r11, lr}
  ldr r10, [sp, #36]          /* steps */
  cmp r10, #0
  beq 9f
  mov lr, r0                  /* d */
  mov r8, r1                  /* aw */
  mov r1, r2                  /* ctx */
  mov r9, r3                  /* h */
  ldr r0, [sp, #40]           /* HASH base */
  add r10, r10, r9            /* end */
  ldm lr, {r4-r7}
  .p2align 4
3:
  rev r12, r9
  HW_START_CTX r8
  HW_ADRS_PENDING r8
  HW_DATA4
  HW_FINISH
  add r9, r9, #1
  cmp r9, r10
  bne 3b
  stm lr, {r4-r7}
  movs r2, #0
  movs r3, #0
  mov r12, r2
9:
  pop {r4-r11, pc}
  .size slh_hw_chain16_ctx, .-slh_hw_chain16_ctx

/* slh_hw_fors_leaf16 from the context. */
  .global slh_hw_fors_leaf16_ctx
  .type slh_hw_fors_leaf16_ctx, %function
  .p2align 4
slh_hw_fors_leaf16_ctx:
  push {r4-r11, lr}
  mov lr, r0                  /* out */
  mov r8, r1                  /* prf_aw */
  mov r9, r2                  /* leaf_aw */
  ldm r3, {r4-r7}             /* SK.seed */
  ldr r1, [sp, #36]           /* ctx */
  ldr r12, [sp, #40]          /* idx */
  rev r12, r12
  ldr r0, [sp, #44]           /* HASH base */
  HW_START_CTX r8
  HW_ADRS_PENDING r8
  HW_DATA4
  HW_FINISH
  HW_START_CTX r9
  HW_ADRS_PENDING r9
  HW_DATA4
  HW_FINISH
  stm lr, {r4-r7}
  movs r2, #0
  movs r3, #0
  mov r12, r2
  pop {r4-r11, pc}
  .size slh_hw_fors_leaf16_ctx, .-slh_hw_fors_leaf16_ctx

/* slh_hw_h16 from the context. */
  .global slh_hw_h16_ctx
  .type slh_hw_h16_ctx, %function
  .p2align 4
slh_hw_h16_ctx:
  push {r0, r4-r11, lr}
  mov lr, r1                  /* aw */
  ldm r2, {r4-r11}            /* left || right */
  mov r1, r3                  /* ctx */
  ldr r12, [sp, #40]          /* h */
  rev r12, r12
  ldr r0, [sp, #44]           /* HASH base */
  HW_START_CTX lr
  HW_ADRS_PENDING lr
  HW_DATA8
  HW_FINISH
  ldr r2, [sp, #0]            /* out */
  stm r2, {r4-r7}
  movs r2, #0
  movs r3, #0
  mov r12, r2
  pop {r0, r4-r11, pc}
  .size slh_hw_h16_ctx, .-slh_hw_h16_ctx

/*
 * Any even n from 16 to 32 (leanSPHINCS n = 18, Bonsai n = 20): the same
 * digests with the value in memory instead of registers, n given at run
 * time. The value follows the 22-byte ADRSc, so it is shifted by two bytes
 * as for n = 16; the last word is the carry alone (2 valid bytes) when
 * n % 4 = 0, or the carry and the value's last two bytes (a whole word)
 * when n % 4 = 2. The digest is read from HR0..7 (HASH_DIGEST), so any
 * n <= 32 works. Each routine is in its own section: unused, it is dropped.
 *
 * void slh_hw_digest_n(uint32_t *d, const uint32_t aw[6],
 *                      const uint32_t seed[16], uint32_t h, uint32_t steps,
 *                      uintptr_t hash, uint32_t n);
 * `steps` digests in place on d (ceil(n/4) words; for n % 4 = 2 the last
 * word's low half), hash addresses h ..: a chain, or with steps = 1 one
 * PRF or F with the tree index h. slh_hw_digest_n_ctx takes the context
 * (22 words) in place of seed.
 *
 * Registers: r0 HASH base, r1 seed or context, r2 r3 scratch,
 *   r4 d, r5 aw, r6 h, r7 end, r8 whole words of the value,
 *   r9 NBLW (16 or 0), r10 r11 scratch, r12 rev(h)
 */
  .equ HASH_HR_ALL, 0x310

.macro HW_DATA_N
  lsr r10, r12, #16
  mov r11, r4
  mov r3, r8
4:
  ldr r2, [r11], #4
  orr r10, r10, r2, lsl #16
  str r10, [r0, #HASH_DIN]
  lsr r10, r2, #16
  subs r3, r3, #1
  bne 4b
  cmp r9, #0
  bne 5f
  ldrh r2, [r11]
  orr r10, r10, r2, lsl #16
5:
  str r10, [r0, #HASH_DIN]
.endm

.macro HW_FINISH_N
  str r9, [r0, #HASH_STR]
  orr r2, r9, #STR_DCAL
  str r2, [r0, #HASH_STR]
6:
  ldr r2, [r0, #HASH_SR]
  tst r2, #SR_DCIS
  beq 6b
  addw r11, r0, #HASH_HR_ALL
  mov r10, r4
  mov r3, r8
7:
  ldr r2, [r11], #4
  rev r2, r2
  str r2, [r10], #4
  subs r3, r3, #1
  bne 7b
  cmp r9, #0
  bne 8f
  ldr r2, [r11]
  rev r2, r2
  strh r2, [r10]
8:
.endm

.macro HW_DIGEST_N_BODY ctx
  push {r4-r11, lr}
  ldr r7, [sp, #36]           /* steps */
  cmp r7, #0
  beq 9f
  mov r4, r0                  /* d */
  mov r5, r1                  /* aw */
  mov r1, r2                  /* seed or context */
  mov r6, r3                  /* h */
  ldr r0, [sp, #40]           /* HASH base */
  ldr r8, [sp, #44]           /* n */
  and r9, r8, #2              /* 2 if n % 4 = 2 */
  lsr r8, r8, #2              /* whole words */
  eor r9, r9, #2
  lsl r9, r9, #3              /* NBLW: 16 if n % 4 = 0, else 0 */
  add r7, r7, r6              /* end */
  .p2align 2
3:
  rev r12, r6
  .if \ctx
  HW_START_CTX r5
  HW_ADRS_PENDING r5
  .else
  HW_START_SEED
  HW_ADRS r5
  .endif
  HW_DATA_N
  HW_FINISH_N
  add r6, r6, #1
  cmp r6, r7
  bne 3b
  movs r2, #0
  movs r3, #0
  mov r10, r2
  mov r12, r2
9:
  pop {r4-r11, pc}
.endm

  .section .text.slh_hw_digest_n, "ax", %progbits
  .global slh_hw_digest_n
  .type slh_hw_digest_n, %function
  .p2align 4
slh_hw_digest_n:
  HW_DIGEST_N_BODY 0
  .size slh_hw_digest_n, .-slh_hw_digest_n

  .section .text.slh_hw_digest_n_ctx, "ax", %progbits
  .global slh_hw_digest_n_ctx
  .type slh_hw_digest_n_ctx, %function
  .p2align 4
slh_hw_digest_n_ctx:
  HW_DIGEST_N_BODY 1
  .size slh_hw_digest_n_ctx, .-slh_hw_digest_n_ctx
