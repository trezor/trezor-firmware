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

// leanSPHINCS-128 (EIP-8504) on the shared SLH core; see slh_leansphincs128.h.

#include <string.h>

#include <sec/slh_leansphincs128.h>

#include "memzero.h"

#if SLH_HAVE_LEANSPHINCS128 && SLH_HASH_KECCAK

bool leansphincs128_keygen(const uint8_t *seed, size_t seed_len, slh_key *key,
                           uint8_t *top_cache) {
  memset(key, 0, sizeof(*key));
  if (seed_len != LEANSPHINCS128_SEED_BYTES) return false;
  // KeyGen.lean: SK.seed || SK.prf || PK.seed, as slh_keygen takes them.
  static const char tag[] = "leanSPHINCS";
  uint8_t buf[sizeof(tag) - 1 + LEANSPHINCS128_SEED_BYTES + 1], h[32];
  uint8_t material[2 * 32 + 16];
  memcpy(buf, tag, sizeof(tag) - 1);
  memcpy(buf + sizeof(tag) - 1, seed, LEANSPHINCS128_SEED_BYTES);
  memcpy(material, seed, 32);
  const uint8_t *part = buf;
  const size_t len = sizeof(buf);
  buf[sizeof(buf) - 1] = 0x01;
  slh_keccak256(&part, &len, 1, material + 32);
  buf[sizeof(buf) - 1] = 0x00;
  slh_keccak256(&part, &len, 1, h);
  memcpy(material + 64, h, 16);
  bool ok = slh_keygen(&slh_params_leansphincs128, &slh_hash_keccak, key,
                       material, top_cache);
  memzero(buf, sizeof(buf));
  memzero(h, sizeof(h));
  memzero(material, sizeof(material));
  return ok;
}

void leansphincs128_pubkey(const slh_key *key,
                           uint8_t pk[LEANSPHINCS128_PK_BYTES]) {
  memcpy(pk, key->pk_seed, 16);
  memcpy(pk + 16, key->pk_root, 16);
}

size_t leansphincs128_sign(const slh_key *key, const uint8_t *msg,
                           size_t msg_len, const uint8_t *top_cache,
                           slh_sign_mode mode, uint8_t *sig) {
  if (msg_len != LEANSPHINCS128_MSG_BYTES) return 0;
  // R comes from SK.prf, PK.seed and M' (Digest.lean): no opt_rand.
  return slh_sign_checked(&slh_params_leansphincs128, &slh_hash_keccak, mode,
                          key, msg, msg_len, key->pk_seed, top_cache, sig);
}

#if SLH_HAVE_VERIFY
bool leansphincs128_verify(const uint8_t *pk, size_t pk_len, const uint8_t *msg,
                           size_t msg_len, const uint8_t *sig, size_t sig_len) {
  if (pk_len != LEANSPHINCS128_PK_BYTES ||
      msg_len != LEANSPHINCS128_MSG_BYTES ||
      sig_len != LEANSPHINCS128_SIG_BYTES) {
    return false;
  }
  return slh_verify(&slh_params_leansphincs128, &slh_hash_keccak, pk, pk + 16,
                    msg, msg_len, sig, sig_len);
}
#endif

#endif  // SLH_HAVE_LEANSPHINCS128 && SLH_HASH_KECCAK
