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

// Key generation by the framework for the SLIP 27 / SLIP 28 test vectors
// (slip28_vectors.py). Reads lines
//
//   <scheme label> <input value hex> ...
//
// with the input values in the order slip28_vectors.py lists them, and
// prints, per line, the scheme's public key in hex, or "unsupported":
//
//   SLH-DSA-{SHA2,SHAKE}-128s  SK.seed SK.prf PK.seed  FIPS 205 Algorithm 18
//   SLH-DSA-{SHA2,SHAKE}-128f  the same (a build with SLH_HAVE_128F)
//   SLH-BLAKE2s-{128s,128f}    the same on Starknet L1's BLAKE2s (a build
//                              with SLH_HASH_BLAKE2S)
//   SHRINCS-{UXMSS,BXMSS}-<d>  sk_seed sk_prf pk_seed  BIP 363 (stateful tree
//                                                      structure in the label)
//   ZPQ-B2SB-160-{REGULAR,HIGH-VOLUME}  K S            ZIP 274 (slips#2145)
//   leanSPHINCS:160-v1          seed                   EIP-8141
//   leanSPHINCS-128        seed                   leanSPHINCS-128
//
// The last three groups are not in the SLIP 27 registry: their labels are
// provisional.

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <sec/slh_bonsai.h>
#include <sec/slh_hash.h>
#include <sec/slh_leansphincs128.h>
#include <sec/slh_leansphincs160.h>
#include <sec/slh_shrincs.h>
#include <sec/slh_sign.h>

#define MAX_INPUTS 3
#define MAX_INPUT 64

static void put_hex(const uint8_t *b, size_t n) {
  for (size_t i = 0; i < n; i++) printf("%02x", b[i]);
  printf("\n");
}

static size_t from_hex(const char *s, uint8_t *out, size_t max) {
  size_t n = strlen(s);
  if (n % 2 != 0 || n / 2 > max) return SIZE_MAX;
  for (size_t i = 0; i < n / 2; i++) {
    unsigned b;
    if (sscanf(s + 2 * i, "%2x", &b) != 1) return SIZE_MAX;
    out[i] = (uint8_t)b;
  }
  return n / 2;
}

// One scheme: its public key from the input values, false if refused.
static bool keygen(const char *label, uint8_t in[][MAX_INPUT],
                   const size_t *len, size_t count) {
  slh_key key;
  bool fast = strcmp(label, "SLH-DSA-SHA2-128f") == 0 ||
              strcmp(label, "SLH-DSA-SHAKE-128f") == 0 ||
              strcmp(label, "SLH-BLAKE2s-128f") == 0;
  bool blake2s = strncmp(label, "SLH-BLAKE2s-", 12) == 0;
#if !SLH_HASH_BLAKE2S
  if (blake2s) return false;
#endif
  if (strcmp(label, "SLH-DSA-SHA2-128s") == 0 ||
      strcmp(label, "SLH-DSA-SHAKE-128s") == 0 ||
      strcmp(label, "SLH-BLAKE2s-128s") == 0 || fast) {
#if SLH_HAVE_128F
    const slh_params *p = fast ? &slh_params_128f : &slh_params_128s;
#else
    const slh_params *p = &slh_params_128s;
    if (fast) return false;
#endif
    const slh_hash_vt *vt =
        strstr(label, "SHAKE") ? &slh_hash_shake : &slh_hash_sha2;
#if SLH_HASH_BLAKE2S
    if (blake2s) vt = &slh_hash_blake2s;
#endif
    uint8_t seed[3 * 16];
    if (count != 3 || len[0] != 16 || len[1] != 16 || len[2] != 16) {
      return false;
    }
    for (int i = 0; i < 3; i++) memcpy(seed + 16 * i, in[i], 16);
    if (!slh_keygen(p, vt, &key, seed, NULL)) return false;
    uint8_t pk[32];
    memcpy(pk, key.pk_seed, 16);
    memcpy(pk + 16, key.pk_root, 16);
    put_hex(pk, sizeof(pk));
    return true;
  }
  if (strncmp(label, "SHRINCS-", 8) == 0) {
    uint8_t shape;
    if (strncmp(label + 8, "UXMSS-", 6) == 0) {
      shape = SHRINCS_SHAPE_UNBALANCED;
    } else if (strncmp(label + 8, "BXMSS-", 6) == 0) {
      shape = SHRINCS_SHAPE_BALANCED;
    } else {
      return false;
    }
    int depth = atoi(label + 14);
    uint8_t seed[48];
    if (count != 3 || len[0] != 16 || len[1] != 16 || len[2] != 16 ||
        depth < 1 || depth > 255) {
      return false;
    }
    for (int i = 0; i < 3; i++) memcpy(seed + 16 * i, in[i], 16);
    shrincs_key k;
    if (!shrincs_keygen(&slh_hash_sha2, seed, shape, (uint8_t)depth, &k,
                        NULL)) {
      return false;
    }
    uint8_t pk[SHRINCS_PUBKEY_BYTES];
    shrincs_pubkey(&k, pk);
    put_hex(pk, sizeof(pk));
    return true;
  }
#if SLH_HAVE_BONSAI && SLH_HASH_BLAKE2
  if (strcmp(label, "ZPQ-B2SB-160-REGULAR") == 0 ||
      strcmp(label, "ZPQ-B2SB-160-HIGH-VOLUME") == 0) {
    bonsai_mode mode =
        strstr(label, "HIGH-VOLUME") ? BONSAI_CUSTODY : BONSAI_REGULAR;
    if (count != 2 || len[0] != BONSAI_SECRET_BYTES || len[1] != BONSAI_N) {
      return false;
    }
    if (!bonsai_keygen(in[0], in[1], mode, &key, NULL)) return false;
    uint8_t pk[BONSAI_PK_BYTES];
    bonsai_pubkey(&key, pk);
    put_hex(pk, sizeof(pk));
    return true;
  }
#endif
#if SLH_HAVE_LEANSPHINCS160 && SLH_HASH_KECCAK
  if (strcmp(label, "leanSPHINCS:160-v1") == 0) {
    if (count != 1 || !leansphincs160_keygen(in[0], len[0], &key, NULL)) {
      return false;
    }
    uint8_t pk[LEANSPHINCS160_PK_BYTES];
    leansphincs160_pubkey(&key, pk);
    put_hex(pk, sizeof(pk));
    return true;
  }
#endif
#if SLH_HAVE_LEANSPHINCS128 && SLH_HASH_KECCAK
  if (strcmp(label, "leanSPHINCS-128") == 0) {
    if (count != 1 || !leansphincs128_keygen(in[0], len[0], &key, NULL)) {
      return false;
    }
    uint8_t pk[LEANSPHINCS128_PK_BYTES];
    leansphincs128_pubkey(&key, pk);
    put_hex(pk, sizeof(pk));
    return true;
  }
#endif
  return false;
}

int main(void) {
  char line[1024];
  while (fgets(line, sizeof(line), stdin) != NULL) {
    char *label = strtok(line, " \n");
    if (label == NULL) continue;
    uint8_t in[MAX_INPUTS][MAX_INPUT];
    size_t len[MAX_INPUTS], count = 0;
    bool ok = true;
    for (char *t = strtok(NULL, " \n"); t != NULL; t = strtok(NULL, " \n")) {
      if (count == MAX_INPUTS) {
        ok = false;
        break;
      }
      len[count] = from_hex(t, in[count], MAX_INPUT);
      ok &= len[count] != SIZE_MAX;
      count++;
    }
    if (!ok || !keygen(label, in, len, count)) printf("unsupported\n");
    fflush(stdout);
  }
  return 0;
}
