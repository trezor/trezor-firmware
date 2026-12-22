// The vendored sphincsplus signer (SLH-DSA-SHA2-128s, or the set PARAMS
// names) with a chosen optrand, as the byte-for-byte reference for
// slh_sign, and its verifier.

#include <string.h>

#include "api.h"
#include "params.h"

static unsigned char next_optrand[SPX_N];

void randombytes(unsigned char *x, unsigned long long xlen) {
  memcpy(x, next_optrand, xlen);
}

void ref_slh_sign(unsigned char *pk, unsigned char *sig,
                  const unsigned char *seed, const unsigned char *optrand,
                  const unsigned char *m, size_t mlen) {
  unsigned char sk[CRYPTO_SECRETKEYBYTES];
  size_t siglen;
  crypto_sign_seed_keypair(pk, sk, seed);
  memcpy(next_optrand, optrand, SPX_N);
  crypto_sign_signature(sig, &siglen, m, mlen, sk);
}

// Whether the reference accepts sig on m under pk (PK.seed || PK.root).
int ref_slh_accepts(const unsigned char *pk, const unsigned char *sig,
                    size_t siglen, const unsigned char *m, size_t mlen) {
  return crypto_sign_verify(sig, siglen, m, mlen, pk) == 0;
}
