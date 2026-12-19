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

// SLH-DSA-SHA2-128-24 (NIST SP 800-230 initial public draft) against the
// vendored sphincsplus with the draft's parameters (ref_params), byte for
// byte: key generation, a deterministic signature, verification. NIST has
// published no vectors yet. Long: each side builds the 2^22-leaf tree.

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <sec/slh_sign.h>

void ref_slh_sign(unsigned char *pk, unsigned char *sig,
                  const unsigned char *seed, const unsigned char *optrand,
                  const unsigned char *m, size_t mlen);

int main(void) {
  const slh_params *p = &slh_params_128_24;
  const slh_hash_vt *vt = &slh_hash_sha2_opt;
  uint8_t seed[48];
  for (int i = 0; i < 48; i++) seed[i] = (uint8_t)(i * 13 + 5);
  const uint8_t msg[] = "SLH-DSA-SHA2-128-24 message";
  static uint8_t sig[3856], ref_sig[3856];
  uint8_t ref_pk[32];
  uint8_t *cache = malloc(slh_top_cache_bytes(p));
  if (cache == NULL) return 1;
  printf("signature %zu B, cache %zu B\n", slh_sig_bytes(p),
         slh_top_cache_bytes(p));
  slh_key key;
  bool ok = slh_keygen(p, vt, &key, seed, cache);
  ref_slh_sign(ref_pk, ref_sig, seed, seed + 32, msg, sizeof(msg));
  ok = ok && memcmp(ref_pk, key.pk_seed, 16) == 0 &&
       memcmp(ref_pk + 16, key.pk_root, 16) == 0;
  printf("keygen vs sphincsplus: %s\n", ok ? "identical" : "DIFFERENT");
  size_t len = slh_sign(p, vt, &key, msg, sizeof(msg), seed + 32, cache, sig);
  bool same = len == sizeof(sig) && memcmp(sig, ref_sig, len) == 0;
  printf("signature vs sphincsplus: %s\n", same ? "identical" : "DIFFERENT");
  bool verified =
      slh_verify(p, vt, key.pk_seed, key.pk_root, msg, sizeof(msg), sig, len);
  sig[len / 2] ^= 1;
  bool forged =
      slh_verify(p, vt, key.pk_seed, key.pk_root, msg, sizeof(msg), sig, len);
  printf("verify: %s, tampered: %s\n", verified ? "ok" : "FAIL",
         forged ? "ACCEPTED" : "rejected");
  free(cache);
  ok = ok && same && verified && !forged;
  printf("%s\n", ok ? "all ok" : "FAILED");
  return !ok;
}
