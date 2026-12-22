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

// SLH-DSA-SHA2-128f (FIPS 205) against the vendored sphincsplus
// (sphincs-sha2-128f), byte for byte, on every SHA-2 backend: key
// generation, deterministic and randomized signatures, and verification
// each way (the reference accepts the framework's signatures, the
// framework the reference's, both reject a changed one).

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <sec/slh_sign.h>

#include "slh_hw_mock.h"

void ref_slh_sign(unsigned char *pk, unsigned char *sig,
                  const unsigned char *seed, const unsigned char *optrand,
                  const unsigned char *m, size_t mlen);
int ref_slh_accepts(const unsigned char *pk, const unsigned char *sig,
                    size_t siglen, const unsigned char *m, size_t mlen);

#define SIG_BYTES 17088

int main(void) {
  const slh_params *p = &slh_params_128f;
  const slh_hash_vt *vts[] = {&slh_hash_sha2, &slh_hash_sha2_opt,
                              &slh_hash_sha2_small, &slh_hash_sha2_hw_reseed};
  static const size_t msg_lens[] = {0, 33, 1000};
  static uint8_t sig[SIG_BYTES], ref_sig[SIG_BYTES], msg[1000];
  int failed = 0;
  bool sizes = slh_params_valid(p) && slh_sig_bytes(p) == SIG_BYTES &&
               slh_top_cache_bytes(p) == 8 * 16;
  printf("128f: signature %zu B, top cache %zu B: %s\n", slh_sig_bytes(p),
         slh_top_cache_bytes(p), sizes ? "ok" : "FAIL");
  failed += !sizes;
  for (size_t b = 0; b < sizeof(vts) / sizeof(vts[0]); b++) {
    bool keys = true, sigs = true, verifies = true, rejects = true;
    unsigned count = 0;
    for (unsigned s = 0; s < 3; s++) {
      uint8_t seed[48], opt[16], ref_pk[32], pk[32], cache[8 * 16];
      for (int i = 0; i < 48; i++) seed[i] = (uint8_t)(i * 13 + 5 + 41 * s);
      for (int i = 0; i < 16; i++) opt[i] = (uint8_t)(i * 7 + 3 + s);
      slh_key key;
      keys &= slh_keygen(p, vts[b], &key, seed, cache);
      memcpy(pk, key.pk_seed, 16);
      memcpy(pk + 16, key.pk_root, 16);
      for (size_t m = 0; m < sizeof(msg_lens) / sizeof(msg_lens[0]); m++) {
        size_t mlen = msg_lens[m];
        for (size_t i = 0; i < mlen; i++) msg[i] = (uint8_t)(i * 31 + m + s);
        for (int rnd = 0; rnd < 2; rnd++, count++) {
          // Deterministic: opt_rand = PK.seed (the reference's seed + 32).
          const uint8_t *o = rnd ? opt : key.pk_seed;
          ref_slh_sign(ref_pk, ref_sig, seed, o, msg, mlen);
          keys &= memcmp(ref_pk, pk, 32) == 0;
          // With the top tree cached, and every tree rebuilt.
          size_t len =
              slh_sign(p, vts[b], &key, msg, mlen, o, rnd ? cache : NULL, sig);
          sigs &= len == SIG_BYTES && memcmp(sig, ref_sig, len) == 0;
          verifies &= ref_slh_accepts(pk, sig, len, msg, mlen) &&
                      slh_verify(p, vts[b], key.pk_seed, key.pk_root, msg, mlen,
                                 ref_sig, SIG_BYTES);
          // One bit changed in each part: R, a FORS tree, the bottom, a
          // middle and the top layer.
          static const size_t at[] = {3, 16 + 32 * 112 + 5, 16 + 33 * 112 + 9,
                                      16 + 33 * 112 + 11 * 608 + 600,
                                      SIG_BYTES - 1};
          for (size_t t = 0; t < sizeof(at) / sizeof(at[0]); t++) {
            sig[at[t]] ^= 0x20;
            rejects &= !ref_slh_accepts(pk, sig, len, msg, mlen) &&
                       !slh_verify(p, vts[b], key.pk_seed, key.pk_root, msg,
                                   mlen, sig, len);
            sig[at[t]] ^= 0x20;
          }
          // Another message, and a signature cut short.
          msg[0] ^= 1;
          rejects &= mlen == 0 || !slh_verify(p, vts[b], key.pk_seed,
                                              key.pk_root, msg, mlen, sig, len);
          msg[0] ^= 1;
          rejects &= !slh_verify(p, vts[b], key.pk_seed, key.pk_root, msg, mlen,
                                 sig, len - 16);
        }
      }
    }
    bool ok = keys && sigs && verifies && rejects;
    printf(
        "%-14s 128f vs sphincsplus, %u signatures: keys %s, signatures %s, "
        "verification each way %s, changed ones %s\n",
        vts[b]->name, count, keys ? "identical" : "DIFFERENT",
        sigs ? "identical" : "DIFFERENT", verifies ? "ok" : "FAIL",
        rejects ? "rejected" : "ACCEPTED");
    failed += !ok;
  }
  printf("%s\n", failed ? "FAILED" : "all ok");
  return failed != 0;
}
