/**
 * Copyright (c) Trezor Company s.r.o.
 *
 * Permission is hereby granted, free of charge, to any person obtaining
 * a copy of this software and associated documentation files (the "Software"),
 * to deal in the Software without restriction, including without limitation
 * the rights to use, copy, modify, merge, publish, distribute, sublicense,
 * and/or sell copies of the Software, and to permit persons to whom the
 * Software is furnished to do so, subject to the following conditions:
 *
 * The above copyright notice and this permission notice shall be included
 * in all copies or substantial portions of the Software.
 *
 * THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS
 * OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
 * FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL
 * THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES
 * OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE,
 * ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR
 * OTHER DEALINGS IN THE SOFTWARE.
 */

/*
 * leanSPHINCS: the stateless hash-based signature scheme over Keccak-256 that
 * EIP-8141 (frame transactions) verifies for post-quantum Ethereum accounts.
 *
 * This follows the `lean_sphincs` crate of leanEthereum/leanVM at commit
 * f26be5b12a353776deca4bd44c5834c9bc773691, the commit EIP-8141 pins, byte for
 * byte. It is SLH-DSA (FIPS 205) in structure, with WOTS+C as the one-time
 * signature, a hypertree of three layers of heights 8, 8 and 10, FORS with 24
 * trees of height 10, n = 16, and Keccak-256 in place of SHAKE256.
 *
 * The secret key is a 32-byte seed; the public key is PK.seed || PK.root
 * (32 bytes); messages are 32 bytes; signatures are 7740 bytes. Signing is
 * deterministic and keeps no state. One key must not sign more than 2^30
 * messages.
 */

#ifndef __LEAN_SPHINCS_H__
#define __LEAN_SPHINCS_H__

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define LEAN_SPHINCS_SECRET_KEY_SIZE 32
#define LEAN_SPHINCS_PUBKEY_SIZE 32
#define LEAN_SPHINCS_MESSAGE_SIZE 32
#define LEAN_SPHINCS_SIG_SIZE 7740

/*
 * Called as work progresses, with done <= total. The units are approximate
 * shares of the hashing; they only serve to drive a progress indicator.
 */
typedef void (*lean_sphincs_progress_fn)(void *ctx, uint32_t done,
                                         uint32_t total);

/*
 * Derive the public key of a secret seed. Builds the top tree of 1024 one-time
 * keys. progress may be NULL.
 */
void lean_sphincs_public_key(
    const uint8_t secret_key[LEAN_SPHINCS_SECRET_KEY_SIZE],
    uint8_t public_key[LEAN_SPHINCS_PUBKEY_SIZE],
    lean_sphincs_progress_fn progress, void *progress_ctx);

/*
 * Sign a 32-byte message. The signature is verified before it is returned, so
 * that a fault during signing cannot release a signature that leaks a one-time
 * key; on any failure the output is zeroed and false is returned. progress may
 * be NULL.
 */
bool lean_sphincs_sign(const uint8_t secret_key[LEAN_SPHINCS_SECRET_KEY_SIZE],
                       const uint8_t message[LEAN_SPHINCS_MESSAGE_SIZE],
                       uint8_t signature[LEAN_SPHINCS_SIG_SIZE],
                       lean_sphincs_progress_fn progress, void *progress_ctx);

/*
 * Verify a signature. Returns false for any signature_len other than
 * LEAN_SPHINCS_SIG_SIZE.
 */
bool lean_sphincs_verify(const uint8_t public_key[LEAN_SPHINCS_PUBKEY_SIZE],
                         const uint8_t message[LEAN_SPHINCS_MESSAGE_SIZE],
                         const uint8_t *signature, size_t signature_len);

#endif
