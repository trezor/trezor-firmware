/**
 * Copyright (c) 2026 SatoshiLabs
 *
 * Permission is hereby granted, free of charge, to any person obtaining
 * a copy of this software and associated documentation files (the
 * "Software"), to deal in the Software without restriction, including
 * without limitation the rights to use, copy, modify, merge, publish,
 * distribute, sublicense, or sell copies of the Software, and to permit
 * persons to whom the Software is furnished to do so, subject to the
 * following conditions:
 *
 * The above copyright notice and this permission notice shall be included
 * in all copies or substantial documentation files.
 *
 * THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS
 * OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
 * MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT.
 * IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY
 * CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT,
 * TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE
 * SOFTWARE OR THE USE OR OTHER DEALINGS WITH THE SOFTWARE.
 */

#ifndef __P384_H__
#define __P384_H__

#include <stddef.h>
#include <stdint.h>

// NIST P-384 (secp384r1) support for SSH (ecdsa-sha2-nistp384).
//
// Standalone module: keys are 48 bytes, so HDNode / BIP32
// does not apply. Keys are derived device-side from the master seed
// and the SLIP-0013 identity hash.
//
// Public keys are uncompressed (0x04 || x || y, 97 bytes).
// Signatures are raw r || s (96 bytes), with low-s enforced.
// Signing hashes the message with SHA-384. RFC 6979 nonce generation
// uses HMAC-SHA512 (no HMAC-SHA384 in hmac.h).
// Private-key comb multiplication and its field/point arithmetic use
// constant-time schedules and masked selection. Key-derivation and ECDSA
// retry loops retain variable-time control flow.

// Derive a 48-byte private key from the master seed and a 32-byte
// identity hash (cryptoIdentityFingerprint). Returns 0 on success.
int p384_derive_private_key(const uint8_t *seed, size_t seed_len,
                            const uint8_t *identity_hash, uint8_t priv[48]);

// Compute the uncompressed public key for a 48-byte private key.
// Returns 0 on success.
int p384_public_key(const uint8_t priv[48], uint8_t pub[97]);

// Sign a 48-byte SHA-384 digest. Returns 0 on success.
int p384_sign_digest(const uint8_t priv[48], const uint8_t digest[48],
                     uint8_t sig[96]);

// Sign a message (SHA-384 hashed). Returns 0 on success.
int p384_sign_message(const uint8_t priv[48], const uint8_t *msg,
                      size_t msg_len, uint8_t sig[96]);

// Verify a signature over a 48-byte SHA-384 digest.
// Returns 0 if valid, 1 otherwise.
int p384_verify_digest(const uint8_t pub[97], const uint8_t sig[96],
                       const uint8_t digest[48]);

// Derive, return the public key, and sign an SSH challenge.
// Empty message exports the public key only and sets *siglen to 0.
// Returns 0 on success.
int p384_ssh_sign(const uint8_t *seed, size_t seed_len,
                  const uint8_t *identity_hash, const uint8_t *msg,
                  size_t msg_len, uint8_t pub[97], uint8_t sig[96],
                  size_t *siglen);

#endif
