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

/* Keccak-f[1600] on even/odd words of each lane. State index is x + 5*y.
 * Two 200-byte buffers alternate as input and output, so each output row
 * can fuse theta, rho, pi and chi without an intermediate state.
 * r0/r1 are input/output, r2-r6 are a row, r7-r12 hold six theta
 * corrections, and lr is scratch. The other four corrections spill.
 */

.equ D10, 200
.equ D20, 204
.equ D21, 208
.equ D30, 212
.equ RC, 216
.equ FRAME, 220

/* XOR both bit planes of one lane into its column parity. */
.macro parity offset, even, odd
    ldrd    r12, lr, [r0, #\offset]
    eor     \even, \even, r12
    eor     \odd, \odd, lr
.endm

/* B[dx,dy] comes from A[x,y], where y=dx and 2*x+3*y=dy (mod 5).
 * A rotate left by rho swaps the bit planes if rho is odd. The source
 * even plane rotates by floor(rho/2), the source odd by ceil(rho/2).
 */
.macro lane_coords dx, dy, plane, rho
    .set .Lx, (3 * (\dy - 3 * \dx) + 40) % 5
    .set .Lp, (\plane + \rho) % 2
.endm

.macro load_lane dst, dx, dy, plane, rho
    lane_coords \dx, \dy, \plane, \rho
    ldr     \dst, [r0, #(8 * (.Lx + 5 * \dx) + 4 * .Lp)]
.endm

.macro theta_rho dst, dx, dy, plane, rho
    lane_coords \dx, \dy, \plane, \rho
    .if .Lx == 0
        .if .Lp == 0
            eor \dst, \dst, r10
        .else
            eor \dst, \dst, r11
        .endif
    .elseif .Lx == 1 && .Lp == 1
        eor     \dst, \dst, r12
    .elseif .Lx == 3 && .Lp == 1
        eor     \dst, \dst, r7
    .elseif .Lx == 4 && .Lp == 0
        eor     \dst, \dst, r8
    .elseif .Lx == 4 && .Lp == 1
        eor     \dst, \dst, r9
    .else
        .if .Lx == 1
            ldr lr, [sp, #D10]
        .elseif .Lx == 3
            ldr lr, [sp, #D30]
        .elseif .Lp == 0
            ldr lr, [sp, #D20]
        .else
            ldr lr, [sp, #D21]
        .endif
        eor     \dst, \dst, lr
    .endif
    .set .Lrot, ((\rho + .Lp) / 2) % 32
    .if .Lrot
        ror     \dst, \dst, #(32 - .Lrot)
    .endif
.endm

.macro chi x, y, plane, a, b, c
    bic     lr, \c, \b
    eor     lr, lr, \a
    str     lr, [r1, #(8 * (\x + 5 * \y) + 4 * \plane)]
.endm

.macro halfrow y, plane, rho0, rho1, rho2, rho3, rho4
    load_lane r2, 0, \y, \plane, \rho0
    load_lane r3, 1, \y, \plane, \rho1
    load_lane r4, 2, \y, \plane, \rho2
    load_lane r5, 3, \y, \plane, \rho3
    load_lane r6, 4, \y, \plane, \rho4
    theta_rho r2, 0, \y, \plane, \rho0
    theta_rho r3, 1, \y, \plane, \rho1
    theta_rho r4, 2, \y, \plane, \rho2
    theta_rho r5, 3, \y, \plane, \rho3
    theta_rho r6, 4, \y, \plane, \rho4
    chi     0, \y, \plane, r2, r3, r4
    chi     1, \y, \plane, r3, r4, r5
    chi     2, \y, \plane, r4, r5, r6
    chi     3, \y, \plane, r5, r6, r2
    chi     4, \y, \plane, r6, r2, r3
.endm

.section .text.slh_keccak_bi_f1600,"ax",%progbits
.p2align 2
.global slh_keccak_bi_f1600
.type slh_keccak_bi_f1600, %function
.thumb_func
slh_keccak_bi_f1600:
    push    {r4-r11, lr}
    sub     sp, #FRAME
    mov     r1, sp
    adr     r2, .Lrc
    str     r2, [sp, #RC]
.Lround:
    ldmia   r0, {r2-r11}
    .irp y,1,2,3,4
        parity (40 * \y + 0),  r2, r3
        parity (40 * \y + 8),  r4, r5
        parity (40 * \y + 16), r6, r7
        parity (40 * \y + 24), r8, r9
        parity (40 * \y + 32), r10, r11
    .endr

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
    str     r4, [sp, #D20]
    str     r5, [sp, #D21]
    str     r6, [sp, #D30]

    /* Rho offsets listed in each output row's pi order. */
    .irp plane,0,1
        halfrow 0, \plane, 0, 44, 43, 21, 14
        halfrow 1, \plane, 28, 20, 3, 45, 61
        halfrow 2, \plane, 1, 6, 25, 8, 18
        halfrow 3, \plane, 27, 36, 10, 15, 56
        halfrow 4, \plane, 62, 55, 39, 41, 2
    .endr

    /* Iota and swap. After 24 rounds the caller's buffer holds the state. */
    ldr     r2, [sp, #RC]
    ldrd    r3, r4, [r2], #8
    ldrd    r5, r6, [r1]
    eors    r5, r3
    eors    r6, r4
    strd    r5, r6, [r1]
    str     r2, [sp, #RC]
    adr     r3, .Lrc_end
    cmp     r2, r3
    mov     r3, r0
    mov     r0, r1
    mov     r1, r3
    bne.w   .Lround
    add     sp, #FRAME
    pop     {r4-r11, pc}
.size slh_keccak_bi_f1600, .-slh_keccak_bi_f1600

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
    .word 0x00000000, 0x80008082
.Lrc_end:

.section .note.GNU-stack,"",%progbits
