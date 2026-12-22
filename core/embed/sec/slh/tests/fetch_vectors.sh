#!/usr/bin/env bash
# Fetch the reference vectors the host tests check against, pinned to a
# commit and verified by SHA-256 (nothing is used if a digest differs):
#   - NIST ACVP SLH-DSA keyGen/sigGen/sigVer (usnistgov/ACVP-Server,
#     gen-val/json-files/SLH-DSA-*-FIPS205/internalProjection.json), saved
#     as <dir>/keyGen.json, sigGen.json, sigVer.json (ACVP_DIR of `make acvp`)
#   - ZIP 274 (Bonsai) reference vectors (valargroup/bonsai vectors/kat.json),
#     saved as <dir>/bonsai_kat.json (BONSAI_KAT of `make bonsai`)
#   - leanSPHINCS-128 (EIP-8504) vectors (ethereum/EthLib at the commit EIP-8504
#     names, tests/cryptography/sphincs), saved under <dir>/leansphincs128
#     (LEANSPHINCS128_DIR of `make leansphincs128`); EthLib's SHA256SUMS, pinned here,
#     checks each file
#   - leanSPHINCS-160 (EIP-8141) vectors (ethereum/lean-sphincs at the commit
#     EIP-8141 pins: formal/Tests/Spec.lean, evm/test/LeanSphincs.t.sol),
#     saved under <dir>/leansphincs160 (LEANSPHINCS160_DIR of `make leansphincs160`)
#   - the Starknet L1 wallet key derivation vectors (starkware-libs/
#     starknet-l1 docs/wallet_key_derivation_vectors.json: sixteen accounts
#     of its four schemes, from the mnemonic to the public key), saved as
#     <dir>/starknet_l1/wallet_key_derivation_vectors.json
#     (STARKNET_L1_VECTORS of `make slip28`; the Rust tests' SLH_VECTORS)
#
# Usage: fetch_vectors.sh <dir>
#   make acvp ACVP_DIR=<dir>; make bonsai BONSAI_KAT=<dir>/bonsai_kat.json
#   make leansphincs128 LEANSPHINCS128_DIR=<dir>/leansphincs128; make leansphincs160 LEANSPHINCS160_DIR=<dir>/leansphincs160
#   make slip28 STARKNET_L1_VECTORS=<dir>/starknet_l1/wallet_key_derivation_vectors.json
set -euo pipefail

DIR=${1:?usage: fetch_vectors.sh <dir>}
ACVP_COMMIT=c719d09ba78c58c8a2083f0967c23fafb2e088bc
BONSAI_COMMIT=d3d4d433e81c008ceb383270b7be3a92a6582aac
ETHLIB_COMMIT=c4474ed422d83b6b735ef802ee43960abe1b788f
LEAN_COMMIT=27c690a43fef4df2077002ab50bbbd0fd5c79f49
STARKNET_L1_COMMIT=2ce1e4db2db7880f32a9bf4b95373f51a0bcedd0

ACVP_URL=https://raw.githubusercontent.com/usnistgov/ACVP-Server/$ACVP_COMMIT/gen-val/json-files
BONSAI_URL=https://raw.githubusercontent.com/valargroup/bonsai/$BONSAI_COMMIT/vectors
ETHLIB_URL=https://raw.githubusercontent.com/ethereum/EthLib/$ETHLIB_COMMIT/tests/cryptography/sphincs
LEAN_URL=https://raw.githubusercontent.com/ethereum/lean-sphincs/$LEAN_COMMIT
STARKNET_L1_URL=https://raw.githubusercontent.com/starkware-libs/starknet-l1/$STARKNET_L1_COMMIT/docs

mkdir -p "$DIR"
cd "$DIR"
for k in keyGen sigGen sigVer; do
  curl -sSfL --retry 3 -o "$k.json" "$ACVP_URL/SLH-DSA-$k-FIPS205/internalProjection.json"
done
curl -sSfL --retry 3 -o bonsai_kat.json "$BONSAI_URL/kat.json"

sha256sum -c - <<'EOF'
37e3005b8c9592ea602157e46eb7d9cd17d95455b9c5fc0c1a1a4726609c8592  keyGen.json
88ebee9d9aa95a38cd4ecf6c0bb63668782c3af9a931acbcd6364f86e6693347  sigGen.json
fc63f0985992bad1e68d24a74b3eec2b82199b4a94b06ba7195b61c44ec092d0  sigVer.json
fa06fb28292d49c3011a534a690dcce866311c1bcc60281a1870cebc550a0dbb  bonsai_kat.json
EOF

mkdir -p leansphincs128
cd leansphincs128
curl -sSfL --retry 3 -o SHA256SUMS "$ETHLIB_URL/SHA256SUMS"
echo "3c19fed9db3c69960817550ad3efac63f67953d1264763258e388b37ad3c5a3e  SHA256SUMS" |
  sha256sum -c -
grep -v '^#' SHA256SUMS | while read -r _ f; do
  mkdir -p "$(dirname "$f")"
  curl -sSfL --retry 3 -o "$f" "$ETHLIB_URL/$f"
done
sha256sum -c --quiet SHA256SUMS

cd "$DIR"
mkdir -p leansphincs160
cd leansphincs160
curl -sSfL --retry 3 -o Spec.lean "$LEAN_URL/formal/Tests/Spec.lean"
curl -sSfL --retry 3 -o LeanSphincs.t.sol "$LEAN_URL/evm/test/LeanSphincs.t.sol"
sha256sum -c - <<'EOF'
3d3938965e5c052a1d9aa66d55d1e87500d3311381b67447d70e0ded9b8b9c2c  Spec.lean
b2164bb9356582df576a12c7a04f98b29e17da8577120bf967eeec28b377abc5  LeanSphincs.t.sol
EOF

cd "$DIR"
mkdir -p starknet_l1
cd starknet_l1
curl -sSfL --retry 3 -o wallet_key_derivation_vectors.json \
  "$STARKNET_L1_URL/wallet_key_derivation_vectors.json"
sha256sum -c - <<'EOF'
5632e9162af3e43cb5a681fc048e601e7ca160dab2db41370101cff1f8438fc2  wallet_key_derivation_vectors.json
EOF
