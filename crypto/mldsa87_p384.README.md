# ML-DSA-87 + P-384 composite (ssh-mldsa87-p384)

Experimental, legacy (Trezor One) only. Implements
`draft-ietf-sshm-composite-sigs-01` (ML-DSA-87 + ECDSA P-384/SHA-512)
on top of FIPS 204 ML-DSA-87 and `crypto/p384.c`.

Because mdlsa-native sucks on ram usage

- Signing is hedged: `rho' = H(K || rnd || mu)` with `rnd` drawn
  from `random_buffer()`. Rejection attempts advance the kappa
  counter, not a random seed.
- Key derivation: `HMAC-SHA512(seed, "ssh-mldsa87-p384/identity/v1"
  || identity_hash)` splits into a 32-byte ML-DSA seed and 32 bytes
  fed to `p384_derive_private_key()`.
- P-384 private-key comb multiplication and arithmetic use constant-time
  schedules and masked selection. Key-derivation and rare ECDSA retries remain
  variable-time. ML-DSA rejection sampling, challenge generation and hint
  handling also leak timing.
- `hybrid_verify()` is not used by the firmware. It exists for
  host tests only.
