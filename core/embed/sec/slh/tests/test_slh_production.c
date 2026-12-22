// A production build (PRODUCTION=1, the firmware's `production` feature)
// signs redundantly only: slh_config.h turns SLH_REQUIRE_REDUNDANT on, so
// every single-pass entry is refused and redundant signing still works.
// `make production` also checks that a production build which turns
// SLH_REQUIRE_REDUNDANT or SLH_HAVE_REDUNDANT off does not compile.

#include <stdio.h>
#include <string.h>

#include "sec/slh_hash.h"
#include "sec/slh_sign.h"

#if !SLH_REQUIRE_REDUNDANT
#error "built with PRODUCTION=1, SLH_REQUIRE_REDUNDANT must default to 1"
#endif

static uint8_t sig[SLH_MAX_SIG_BYTES];

int main(void) {
  const slh_params *p = &slh_params_128s;
  const slh_hash_vt *vt = &slh_hash_sha2;
  uint8_t seed[48], msg[] = "production build: redundant only";
  for (size_t i = 0; i < sizeof(seed); i++) seed[i] = (uint8_t)(3 * i + 1);
  slh_key key;
  bool ok = slh_keygen(p, vt, &key, seed, NULL);
  printf("keygen: %s\n", ok ? "ok" : "FAIL");

  // Single pass, unchecked and verified: refused.
  bool fast =
      slh_sign(p, vt, &key, msg, sizeof(msg), key.pk_seed, NULL, sig) == 0;
  bool verified = slh_sign_checked(p, vt, SLH_SIGN_VERIFIED, &key, msg,
                                   sizeof(msg), key.pk_seed, NULL, sig) == 0;
  slh_sign_session s;
  bool stepped = !slh_sign_begin(&s, p, vt, &key, msg, sizeof(msg), key.pk_seed,
                                 NULL, sig, SLH_STEPS_FORS_TREES) &&
                 !slh_sign_begin(&s, p, vt, &key, msg, sizeof(msg), key.pk_seed,
                                 NULL, sig, SLH_STEPS_FORS_ONCE);
  printf("single pass refused: sign %s, verified %s, stepped %s\n",
         fast ? "yes" : "NO", verified ? "yes" : "NO", stepped ? "yes" : "NO");
  ok &= fast && verified && stepped;

  // Redundant: signs, and the signature verifies.
  size_t len = slh_sign_checked(p, vt, SLH_SIGN_REDUNDANT, &key, msg,
                                sizeof(msg), key.pk_seed, NULL, sig);
  bool good =
      len == slh_sig_bytes(p) &&
      slh_verify(p, vt, key.pk_seed, key.pk_root, msg, sizeof(msg), sig, len);
  printf("redundant signing: %s\n", good ? "ok" : "FAIL");
  ok &= good;
  printf("%s\n", ok ? "all ok" : "FAILED");
  return ok ? 0 : 1;
}
