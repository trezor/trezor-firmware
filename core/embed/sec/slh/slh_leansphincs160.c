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

// leanSPHINCS-160 (EIP-8141) on the shared SLH core; see slh_leansphincs160.h.

#include <string.h>

#include <sec/slh_leansphincs160.h>

#include "memzero.h"

#if SLH_HAVE_LEANSPHINCS160 && SLH_HASH_KECCAK

#define ADRS_KEYS 9  // leanSPHINCS's address type of the key derivation

bool leansphincs160_keygen(const uint8_t *seed, size_t seed_len, slh_key *key,
                           uint8_t *top_cache) {
  memset(key, 0, sizeof(*key));
  if (seed_len != LEANSPHINCS160_SEED_BYTES) return false;
  const slh_params *p = &slh_params_leansphincs160;
  // keygen (Spec.lean): the profile b in PK.seed's place, so each profile
  // has its own key.
  static const char tag[] = "leanSPHINCS";
  uint8_t pre[20] = {0};
  memcpy(pre, tag, sizeof(tag) - 1);
  pre[sizeof(pre) - 1] = p->live[p->d - 1];
  slh_adrs a;
  slh_adrs_init(&a, SLH_ADRS_COMPRESSED);
  slh_adrs_set_type(&a, ADRS_KEYS);
  const uint8_t *parts[] = {pre, a.b, seed};
  const size_t lens[] = {sizeof(pre), a.len, seed_len};
  uint8_t o[20 + 32];
  slh_shake256(parts, lens, 3, o, sizeof(o));
  // slh_keygen takes SK.seed || SK.prf || PK.seed.
  uint8_t material[32 + 32 + 20];
  memcpy(material, seed, 32);
  memcpy(material + 32, o + 20, 32);
  memcpy(material + 64, o, 20);
  bool ok = slh_keygen(p, &slh_hash_keccak_c, key, material, top_cache);
  memzero(o, sizeof(o));
  memzero(material, sizeof(material));
  return ok;
}

void leansphincs160_pubkey(const slh_key *key,
                           uint8_t pk[LEANSPHINCS160_PK_BYTES]) {
  memcpy(pk, key->pk_seed, 20);
  memcpy(pk + 20, key->pk_root, 20);
}

size_t leansphincs160_sign(const slh_key *key, const uint8_t *msg,
                           size_t msg_len, const uint8_t *top_cache,
                           slh_sign_mode mode, uint8_t *sig) {
  if (msg_len != LEANSPHINCS160_MSG_BYTES) return 0;
  // R0 comes from SK.prf, PK.seed and the framed M: no opt_rand.
  return slh_sign_checked(&slh_params_leansphincs160, &slh_hash_keccak_c, mode,
                          key, msg, msg_len, key->pk_seed, top_cache, sig);
}

#if SLH_HAVE_VERIFY
bool leansphincs160_verify(const uint8_t *pk, size_t pk_len, const uint8_t *msg,
                           size_t msg_len, const uint8_t *sig, size_t sig_len) {
  if (pk_len != LEANSPHINCS160_PK_BYTES ||
      msg_len != LEANSPHINCS160_MSG_BYTES ||
      sig_len != LEANSPHINCS160_SIG_BYTES) {
    return false;
  }
  return slh_verify(&slh_params_leansphincs160, &slh_hash_keccak_c, pk, pk + 20,
                    msg, msg_len, sig, sig_len);
}
#endif

#endif  // SLH_HAVE_LEANSPHINCS160 && SLH_HASH_KECCAK
