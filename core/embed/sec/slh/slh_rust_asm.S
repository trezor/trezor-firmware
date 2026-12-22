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

// Assembly for the Rust SLH signer's HASH peripheral backend
// (rust/trezor-slh, hash::stm32_hash; SLH_RUST_ASM_WOTS=1), Cortex-M33.
//
// slh_asm_wots_chains16(const uint32_t ctx[22], const uint8_t *order,
//                       uint32_t *tops)
//   ctx: seed[4] (PK.seed words), sk[4] (SK.seed words), prf_aw[6] and
//   chain_aw[6] (ADRSc as little-endian words, word 2 patched here), len,
//   w1 (steps per chain). For c < len, chain i = order[c] (i < 256):
//   v = PRF(SK.seed) at prf_aw with word 2 = i, then w1 F steps at
//   chain_aw with word 2 = i and hash address 0 .. w1 - 1; tops[4i..4i+4]
//   = v. Each digest is the seed block, ADRSc, n = 16 bytes (the register
//   sequence of the C's slh_hash_sha2_hw.c and the Rust backend's digest).
//   ctx's ADRS words are modified (word 2 left at the last chain).
//
// Why in assembly: the WOTS keys are 99% of keygen and 85 to 88% of a
// signature's hashing, and the Rust loop over a key's chains is slower
// than the C driver's. SLH-DSA-SHA2-128s keygen (512 WOTS keys, 287,743
// digests) on a Safe 7 (T3W1 secmon, 160 MHz), measured 2026-12-22 in one
// image, small builds with the FORS-tree slot (smallft):
//
//   signer                        keygen   cycles per digest
//   C fast (slh_hash_sha2_hw.c)   468 ms   about 260
//   Rust smallft (Rust loop)      545 ms   about 303
//   Rust smallft-asm (this file)  467 ms   about 260
//
// A chain step of the Rust loop is the C's instruction for instruction;
// its extra cost is per chain (about 700 cycles per 16-digest chain) and
// not explained yet.

    .syntax unified
    .cpu cortex-m33
    .thumb

    .equ HASH_BASE, 0x520C0400
    .equ CR, 0x00
    .equ DIN, 0x04
    .equ STR, 0x08
    .equ HR0, 0x0C
    .equ SR, 0x24
    .equ CR_INIT_SHA256_BYTES, 0x00060024

// One digest: v (r2..r5) = H(seed || ADRSc(aw at r8, hash address r6) || v).
// Uses r9..r12, lr; r0 = ctx, r1 = HASH base, r7 = CR value.
.macro DIGEST
    str     r7, [r1, #CR]
    ldm     r0, {r9, r10, r11, r12}
    str     r9, [r1, #DIN]
    str     r10, [r1, #DIN]
    str     r11, [r1, #DIN]
    str     r12, [r1, #DIN]
    movs    r9, #0
    .rept 12
    str     r9, [r1, #DIN]
    .endr
    ldr     r10, [r8, #0]
    str     r10, [r1, #DIN]
1:  ldr     r10, [r1, #SR]
    lsls    r10, r10, #31
    beq     1b
    ldr     r10, [r8, #4]
    str     r10, [r1, #DIN]
    ldr     r10, [r8, #8]
    str     r10, [r1, #DIN]
    ldr     r10, [r8, #12]
    str     r10, [r1, #DIN]
    ldrh    r10, [r8, #16]
    rev     r11, r6
    orr     r10, r10, r11, lsl #16
    str     r10, [r1, #DIN]
    lsr     r11, r11, #16
    orr     r10, r11, r2, lsl #16
    str     r10, [r1, #DIN]
    lsr     r11, r2, #16
    orr     r10, r11, r3, lsl #16
    str     r10, [r1, #DIN]
    lsr     r11, r3, #16
    orr     r10, r11, r4, lsl #16
    str     r10, [r1, #DIN]
    lsr     r11, r4, #16
    orr     r10, r11, r5, lsl #16
    str     r10, [r1, #DIN]
    lsr     r11, r5, #16
    str     r11, [r1, #DIN]
    movs    r10, #16
    str     r10, [r1, #STR]
    mov     r10, #0x110
    str     r10, [r1, #STR]
2:  ldr     r10, [r1, #SR]
    lsls    r10, r10, #30
    bpl     2b
    ldr     r2, [r1, #HR0]
    ldr     r3, [r1, #HR0 + 4]
    ldr     r4, [r1, #HR0 + 8]
    ldr     r5, [r1, #HR0 + 12]
    rev     r2, r2
    rev     r3, r3
    rev     r4, r4
    rev     r5, r5
.endm

// Word 2 of the ADRSc at r8 := r9 (< 256): bytes 14..17, the top half of
// word 3 and the bottom half of word 4. Uses r10.
.macro SET_WORD2
    ldrh    r10, [r8, #12]
    str     r10, [r8, #12]
    ldr     r10, [r8, #16]
    bic     r10, r10, #0xff
    bic     r10, r10, #0xff00
    orr     r10, r10, r9, lsl #8
    str     r10, [r8, #16]
.endm

    .section .text.slh_asm_wots_chains16, "ax", %progbits
    .global slh_asm_wots_chains16
    .type slh_asm_wots_chains16, %function
    .p2align 2
slh_asm_wots_chains16:
    push    {r4-r11, lr}
    sub     sp, #16                 // [0] order, [4] tops, [8] c, [12] &tops[4i]
    str     r1, [sp, #0]
    str     r2, [sp, #4]
    movs    r3, #0
    str     r3, [sp, #8]
    ldr     r1, =HASH_BASE
    ldr     r7, =CR_INIT_SHA256_BYTES
.Lchain:
    ldr     r3, [sp, #8]
    ldr     r9, [r0, #80]           // len
    cmp     r3, r9
    bhs     .Ldone
    ldr     r9, [sp, #0]
    ldrb    r9, [r9, r3]            // i = order[c]
    add     r8, r0, #32             // prf_aw
    SET_WORD2
    add     r8, r0, #56             // chain_aw
    SET_WORD2
    ldr     r10, [sp, #4]
    add     r10, r10, r9, lsl #4    // &tops[4i]
    str     r10, [sp, #12]
    ldr     r2, [r0, #16]           // v = SK.seed
    ldr     r3, [r0, #20]
    ldr     r4, [r0, #24]
    ldr     r5, [r0, #28]
    add     r8, r0, #32
    movs    r6, #0
    DIGEST                          // PRF, hash address 0
    add     r8, r0, #56
    movs    r6, #0
.Lstep:
    ldr     r9, [r0, #84]           // w1
    cmp     r6, r9
    bhs     .Lstore
    DIGEST
    adds    r6, #1
    b       .Lstep
.Lstore:
    ldr     r9, [sp, #12]
    stm     r9, {r2, r3, r4, r5}
    movs    r2, #0                  // the last chain end leaves no copy
    movs    r3, #0
    movs    r4, #0
    movs    r5, #0
    ldr     r3, [sp, #8]
    adds    r3, #1
    str     r3, [sp, #8]
    b       .Lchain
.Ldone:
    add     sp, #16
    pop     {r4-r11, pc}
    .size slh_asm_wots_chains16, . - slh_asm_wots_chains16
    .ltorg
