#pragma once
#include <stddef.h>
#include <stdint.h>
#define HYBRID_NAME "ssh-mldsa87-p384"
#define HYBRID_PUBLIC 2717
#define HYBRID_SIGNATURE_MAX 4757
typedef struct {
  uint32_t v[7][256], w[8][256], a[256], b[256], c[256];
  uint8_t t0[8][416];
} hybrid_workspace;

// All buffers must be distinct. Return zero on success. Use a separate
// workspace per concurrent operation. The caller owns and wipes key inputs.
// Secret input is ML-DSA seed || big-endian P-384 scalar, NOT an SSH blob.
// sig == NULL requests public export. A non-NULL sig signs even empty data.
int hybrid_create(hybrid_workspace *ws, const uint8_t secret[80],
                  const uint8_t *msg, size_t n, uint8_t pub[HYBRID_PUBLIC],
                  uint8_t *sig, size_t *siglen);
int hybrid_verify(hybrid_workspace *ws, const uint8_t *pub, size_t plen,
                  const uint8_t *msg, size_t n, const uint8_t *sig,
                  size_t slen);
// Local identity derivation. As in p384_ssh_sign, n == 0 means export only.
// Supply HYBRID_SIGNATURE_MAX writable bytes for sig when signing.
int mldsa87_p384_ssh_sign(hybrid_workspace *ws, const uint8_t *seed,
                          size_t seed_len, const uint8_t identity_hash[32],
                          const uint8_t *msg, size_t n,
                          uint8_t pub[HYBRID_PUBLIC], uint8_t *sig,
                          size_t *siglen);
