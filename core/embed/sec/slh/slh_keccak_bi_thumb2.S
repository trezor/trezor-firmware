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

.syntax unified
.thumb

/* Each half-row of chi consumes five words. Store them in that order so
 * that one LDM loads all five on the next round. Within that layout the
 * word for A[x,y,p] holds ROR(A[x,y,p], bias): the rotation of chi's
 * third operand. This folds rho into the barrel shifters of BIC and EOR.
 * Offsets, plane choices and rotations below are assembler constants.
 * The external state remains 25 consecutive even/odd lane pairs.
 */
.equ D10, 200
.equ D20, 204
.equ D21, 208
.equ D30, 212
.equ RC, 216
.equ STOP, 220
.equ BACK, 224
.equ FRAME, 228

/* For B[dx,dy,p], select A[sx,dx,sq] and its left rotation. */
.altmacro
.macro source dx, dy, p, rho
    .set sx, (3 * (\dy - 3 * \dx) + 40) % 5
    .set sq, (\p + \rho) % 2
    .set rot, ((\rho + sq) / 2) % 32
.endm

/* Rho offsets in pi order. Every half-row traversal uses this table. */
.macro rows op
    \op 0,  0,44,43,21,14
    \op 1, 28,20, 3,45,61
    \op 2,  1, 6,25, 8,18
    \op 3, 27,36,10,15,56
    \op 4, 62,55,39,41, 2
.endm
.macro visit_row op, y, p, a, b, c, d, e
    \op 0, \y, \p, \a
    \op 1, \y, \p, \b
    \op 2, \y, \p, \c
    \op 3, \y, \p, \d
    \op 4, \y, \p, \e
.endm
.macro set_slot x, y, p, offset
    .set slot_\x\()_\y\()_\p, \offset
.endm
.macro set_bias x, y, p, k
    .set bias_\x\()_\y\()_\p, \k
.endm
.macro setup dx, dy, p, rho
    source \dx, \dy, \p, \rho
    /* Read five consecutive words. B[dx] is the third operand for chi
     * output x = dx-2. Store that output with B[dx]'s rotation deferred. */
    set_slot %sx, \dx, %sq, %(4 * (10 * \dy + 5 * \p + \dx))
    set_bias %((\dx + 3) % 5), \dy, \p, %rot
.endm
.macro setup_row y, a, b, c, d, e
    .irp p,0,1
        visit_row setup, \y, \p, \a, \b, \c, \d, \e
    .endr
.endm
rows setup_row

/* The general entry converts a row of ten words at a time. */
.macro rotate dst, src, count
    .if (\count) % 32
        ror     \dst, \src, #((\count) % 32)
    .else
        .ifnc \dst,\src
            mov \dst, \src
        .endif
    .endif
.endm
.macro convert direction, x, y, p, reg
    .set pos, slot_\x\()_\y\()_\p
    .set k, bias_\x\()_\y\()_\p
    .ifc \direction,enter
        rotate  r\reg, r\reg, k
        str     r\reg, [r1, #pos]
    .else
        ldr     r\reg, [r0, #pos]
        rotate  r\reg, r\reg, (32-k)
    .endif
.endm
.macro convert_state direction
    .irp y,0,1,2,3,4
        .ifc \direction,enter
            ldmia   r0!, {r2-r11}
        .endif
        .irp x,0,1,2,3,4
            .irp p,0,1
                convert \direction, \x, \y, \p, %(2+2*\x+\p)
            .endr
        .endr
        .ifc \direction,leave
            stmia   r1!, {r2-r11}
        .endif
    .endr
.endm

/* Populating the ten column parities. The first ten consecutive
 * words contain exactly one word of each column and plane. */
.macro add_parity dx, dy, p, rho
    source \dx, \dy, \p, \rho
    .set idx, 10 * \dy + 5 * \p + \dx
    .if idx % 2 == 0
        ldrd    r12, lr, [r0, #(idx*4)]
    .endif
    .set regnum, 2 + 2*sx + sq
    parity_part %sx, %\dx, %sq, %regnum, %((idx % 2)), %\dy
.endm
.macro parity_part x, y, p, reg, odd, dy
    .set k, (32 - bias_\x\()_\y\()_\p) % 32
    .if \odd
        parity_xor r\reg, lr, k, \dy
    .else
        parity_xor r\reg, r12, k, \dy
    .endif
.endm
.macro parity_xor dst, val, k, dy
    .if \dy == 0
        rotate \dst, \val, \k
    .elseif \k
        eor \dst, \dst, \val, ror #\k
    .else
        eor \dst, \dst, \val
    .endif
.endm
.macro parity_row y, a, b, c, d, e
    .irp p,0,1
        visit_row add_parity, \y, \p, \a, \b, \c, \d, \e
    .endr
.endm

/* D[0..4] in even, odd order after the parity cycle below.
 * Keep six corrections live while loading a complete half-row. */
.macro location x, p, reg, spill=-1
    dreg_\x\()_\p .req \reg
    .set spill_\x\()_\p, \spill
.endm
location 0, 0, r10
location 0, 1, r11
location 1, 0, lr, D10
location 1, 1, r12
location 2, 0, lr, D20
location 2, 1, lr, D21
location 3, 0, lr, D30
location 3, 1, r7
location 4, 0, r8
location 4, 1, r9

.macro correction dst, x, y, p, mode
    .if spill_\x\()_\p >= 0
        ldr     lr, [sp, #spill_\x\()_\p]
    .endif
    mix \dst, dreg_\x\()_\p, \x, \y, \p, \mode
.endm
.macro mix dst, d, x, y, p, mode
    .ifc \mode,first
        /* Only the first 11 lanes and the final padding bit are live. */
        .set lane, \x + 5*\y
        .if lane < 11
            ldr     \dst, [r0, #(8*lane + 4*\p)]
            eor     \dst, \dst, \d
        .elseif lane == 16 && \p == 1
            eor     \dst, \d, #0x80000000
        .else
            mov     \dst, \d
        .endif
    .else
        .set k, (32 - bias_\x\()_\y\()_\p) % 32
        .if k
            eor     \dst, \d, \dst, ror #k
        .else
            eor     \dst, \d, \dst
        .endif
    .endif
.endm
.macro theta dst, dx, dy, p, rho, mode
    source \dx, \dy, \p, \rho
    correction \dst, %sx, \dx, %sq, \mode
.endm

/* B[a], B[b], B[c] have deferred left rotations ka,kb,kc. Form the
 * result in c's coordinate system and leave it there until next round. */
.macro chi x, y, p, a, b, c, ka, kb, kc, mode
    .set rb, (32 + \kc - \kb) % 32
    .set ra, (32 + \kc - \ka) % 32
    .if rb
        bic     lr, \c, \b, ror #rb
    .else
        bic     lr, \c, \b
    .endif
    .if ra
        eor     lr, lr, \a, ror #ra
    .else
        eor     lr, lr, \a
    .endif
    .ifc \mode,last
        rotate  lr, lr, (32-\kc)
        str     lr, [r1, #(8*\x + 4*\p)]
    .else
        str     lr, [r1, #slot_\x\()_\y\()_\p]
    .endif
.endm
.macro halfrow y, p, a, b, c, d, e, mode
    .ifnc \mode,first
        ldmia   r0!, {r2-r6}
    .endif
    theta   r2, 0, \y, \p, \a, \mode
    .set ka, rot
    theta   r3, 1, \y, \p, \b, \mode
    .set kb, rot
    theta   r4, 2, \y, \p, \c, \mode
    .set kc, rot
    theta   r5, 3, \y, \p, \d, \mode
    .set kd, rot
    theta   r6, 4, \y, \p, \e, \mode
    .set ke, rot
    chi 0, \y, \p, r2, r3, r4, ka, kb, kc, \mode
    chi 1, \y, \p, r3, r4, r5, kb, kc, kd, \mode
    chi 2, \y, \p, r4, r5, r6, kc, kd, ke, \mode
    .ifnc \mode,last
        chi 3, \y, \p, r5, r6, r2, kd, ke, ka, \mode
        chi 4, \y, \p, r6, r2, r3, ke, ka, kb, \mode
    .endif
.endm

.macro first_row y, a, b, c, d, e
    .irp p,0,1
        halfrow \y, \p, \a, \b, \c, \d, \e, first
    .endr
.endm
.macro internal_row y, a, b, c, d, e
    .irp p,0,1
        halfrow \y, \p, \a, \b, \c, \d, \e, internal
    .endr
.endm

.macro deltas
    /* D[x] = C[x-1] XOR ROTL64(C[x+1], 1). Follow the cycle of
     * source parities, overwriting each after its last use. */
    mov     r12, r2
    eor     r2, r2, r7, ror #31     /* D[1], even */
    eor     r7, r7, r10             /* D[3], odd */
    eor     r10, r10, r5, ror #31   /* D[0], even */
    eor     r5, r5, r8              /* D[2], odd */
    eor     r8, r8, r3, ror #31     /* D[4], even */
    eor     r3, r3, r6              /* D[1], odd */
    eor     r6, r6, r11, ror #31    /* D[3], even */
    eor     r11, r11, r4            /* D[0], odd */
    eor     r4, r4, r9, ror #31     /* D[2], even */
    eor     r9, r9, r12             /* D[4], odd */
    mov     r12, r3
    str     r2, [sp, #D10]
    strd    r4, r5, [sp, #D20]
    str     r6, [sp, #D30]
.endm

.macro first_parity x, even, odd
    ldrd    r12, lr, [r0, #(40 + 8*\x)]
    eor     r\even, r\even, r12
    eor     r\odd, r\odd, lr
.endm

/* The general entry converts a complete state. The one-block entry
 * specializes the known zero lanes on input and extracts three lanes on
 * output (the caller uses 160 bits). Both perform all 24 rounds. */
.section .text.slh_keccak_bi_f1600,"ax",%progbits
.p2align 2
.global slh_keccak_bi_f1600
.type slh_keccak_bi_f1600, %function
.thumb_func
slh_keccak_bi_f1600:
    push    {r4-r11, lr}
    sub     sp, #FRAME
    mov     r1, sp
    convert_state enter
    sub     r1, r0, #200
    mov     r0, sp
    ldr     r2, =.Lrc
    ldr     r3, =.Lrc_end
    bl      bi_rounds
    convert_state leave
    add     sp, #FRAME
    pop     {r4-r11, pc}
.size slh_keccak_bi_f1600, .-slh_keccak_bi_f1600
.ltorg

.section .text.slh_keccak_bi_short_20,"ax",%progbits
.p2align 2
.global slh_keccak_bi_short_20
.type slh_keccak_bi_short_20, %function
.thumb_func
slh_keccak_bi_short_20:
    push    {r4-r11, lr}
    sub     sp, #FRAME
    mov     r1, sp
    /* C from lanes 0..10 plus the high bit of lane 16. */
    ldmia   r0, {r2-r11}
    .irp x,0,1,2,3,4
        first_parity %\x, %(2+2*\x), %(3+2*\x)
    .endr
    ldrd    r12, lr, [r0, #80]
    eor     r2, r2, r12
    eor     r3, r3, lr
    eor     r5, r5, #0x80000000
    deltas
    rows first_row
    ldr     r2, [r1, #slot_0_0_0]
    eor     r2, r2, #(1 << (32-bias_0_0_0))
    str     r2, [r1, #slot_0_0_0]
    mov     r1, r0
    mov     r0, sp
    ldr     r2, =.Lrc+8
    ldr     r3, =.Lrc_last
    bl      bi_rounds
    /* Round 24 of a short hash. Theta still consumes all 25 lanes. */
    rows parity_row
    deltas
    .irp p,0,1
        halfrow 0, \p, 0,44,43,21,14, last
    .endr
    ldr     r3, [r1, #4]
    ldr     r4, =.Lrc_last
    ldr     r4, [r4, #4]  /* its even word is zero */
    eor     r3, r3, r4
    str     r3, [r1, #4]
    add     sp, #FRAME
    pop     {r4-r11, pc}
.size slh_keccak_bi_short_20, .-slh_keccak_bi_short_20
.ltorg

/* Private leaf called with the two buffers, the first round-constant
 * pointer and its exclusive limit. Both wrappers reserve the same frame.
 * Returns the current state in r0 and the other buffer in r1. */
.section .text.slh_keccak_bi_rounds,"ax",%progbits
.p2align 2
.type bi_rounds, %function
.thumb_func
bi_rounds:
    str     lr, [sp, #BACK]
    str     r3, [sp, #STOP]
    str     r2, [sp, #RC]
.Lround:
    rows parity_row
    deltas
    rows internal_row
    ldr     r2, [sp, #RC]
    ldrd    r3, r4, [r2], #8
    ldr     r5, [r1, #slot_0_0_0]
    ldr     r6, [r1, #slot_0_0_1]
    eor     r5, r5, r3, ror #bias_0_0_0
    eor     r6, r6, r4, ror #bias_0_0_1
    str     r5, [r1, #slot_0_0_0]
    str     r6, [r1, #slot_0_0_1]
    str     r2, [sp, #RC]
    ldr     r3, [sp, #STOP]
    cmp     r2, r3
    sub     r3, r0, #200
    mov     r0, r1
    mov     r1, r3
    bne.w   .Lround
    ldr     pc, [sp, #BACK]
.size bi_rounds, .-bi_rounds

/* FIPS 202 Keccak-f[1600] round constants, even word then odd word. */
.p2align 2
.Lrc:
    .word 0x00000001, 0x00000000
    .word 0x00000000, 0x00000089
    .word 0x00000000, 0x8000008b
    .word 0x00000000, 0x80008080
    .word 0x00000001, 0x0000008b
    .word 0x00000001, 0x00008000
    .word 0x00000001, 0x80008088
    .word 0x00000001, 0x80000082
    .word 0x00000000, 0x0000000b
    .word 0x00000000, 0x0000000a
    .word 0x00000001, 0x00008082
    .word 0x00000000, 0x00008003
    .word 0x00000001, 0x0000808b
    .word 0x00000001, 0x8000000b
    .word 0x00000001, 0x8000008a
    .word 0x00000001, 0x80000081
    .word 0x00000000, 0x80000081
    .word 0x00000000, 0x80000008
    .word 0x00000000, 0x00000083
    .word 0x00000000, 0x80008003
    .word 0x00000001, 0x80008088
    .word 0x00000000, 0x80000088
    .word 0x00000001, 0x00008000
.Lrc_last:
    .word 0x00000000, 0x80008082
.Lrc_end:

.section .note.GNU-stack,"",%progbits
