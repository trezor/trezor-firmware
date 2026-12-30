#!/usr/bin/env bash
# Fetch the reference vectors the host tests check against, pinned to a
# commit and verified by SHA-256 (nothing is used if a digest differs):
#   - NIST ACVP SLH-DSA keyGen/sigGen/sigVer (usnistgov/ACVP-Server,
#     gen-val/json-files/SLH-DSA-*-FIPS205/internalProjection.json), saved
#     as <dir>/keyGen.json, sigGen.json, sigVer.json (ACVP_DIR of `make acvp`)
#   - ZIP 274 (Bonsai) reference vectors (valargroup/bonsai vectors/kat.json),
#     saved as <dir>/bonsai_kat.json (BONSAI_KAT of `make bonsai`)
#   - leanSPHINCS-160 (EIP-8141) vectors (ethereum/lean-sphincs at the commit
#     EIP-8141 pins: formal/Tests/Spec.lean, evm/test/LeanSphincs.t.sol),
#     saved under <dir>/leansphincs160 (LEANSPHINCS160_DIR of `make leansphincs160`)
#
# Usage: fetch_vectors.sh <dir>
#   make acvp ACVP_DIR=<dir>; make bonsai BONSAI_KAT=<dir>/bonsai_kat.json
#   make leansphincs160 LEANSPHINCS160_DIR=<dir>/leansphincs160
set -euo pipefail

DIR=${1:?usage: fetch_vectors.sh <dir>}
# raw.githubusercontent.com answers CI runners with 503 at times (rate
# limits): retry for minutes, not seconds.
CURL=(curl -sSfL --retry 8 --retry-delay 20 --retry-all-errors --connect-timeout 30)
ACVP_COMMIT=c719d09ba78c58c8a2083f0967c23fafb2e088bc
BONSAI_COMMIT=d3d4d433e81c008ceb383270b7be3a92a6582aac
LEAN_COMMIT=27c690a43fef4df2077002ab50bbbd0fd5c79f49

ACVP_URL=https://raw.githubusercontent.com/usnistgov/ACVP-Server/$ACVP_COMMIT/gen-val/json-files
BONSAI_URL=https://raw.githubusercontent.com/valargroup/bonsai/$BONSAI_COMMIT/vectors
LEAN_URL=https://raw.githubusercontent.com/ethereum/lean-sphincs/$LEAN_COMMIT

mkdir -p "$DIR"
cd "$DIR"
for k in keyGen sigGen sigVer; do
  "${CURL[@]}" -o "$k.json" "$ACVP_URL/SLH-DSA-$k-FIPS205/internalProjection.json"
done
"${CURL[@]}" -o bonsai_kat.json "$BONSAI_URL/kat.json"

sha256sum -c - <<'EOF'
37e3005b8c9592ea602157e46eb7d9cd17d95455b9c5fc0c1a1a4726609c8592  keyGen.json
88ebee9d9aa95a38cd4ecf6c0bb63668782c3af9a931acbcd6364f86e6693347  sigGen.json
fc63f0985992bad1e68d24a74b3eec2b82199b4a94b06ba7195b61c44ec092d0  sigVer.json
fa06fb28292d49c3011a534a690dcce866311c1bcc60281a1870cebc550a0dbb  bonsai_kat.json
EOF

mkdir -p leansphincs160
cd leansphincs160
"${CURL[@]}" -o Spec.lean "$LEAN_URL/formal/Tests/Spec.lean"
"${CURL[@]}" -o LeanSphincs.t.sol "$LEAN_URL/evm/test/LeanSphincs.t.sol"
sha256sum -c - <<'EOF'
3d3938965e5c052a1d9aa66d55d1e87500d3311381b67447d70e0ded9b8b9c2c  Spec.lean
b2164bb9356582df576a12c7a04f98b29e17da8577120bf967eeec28b377abc5  LeanSphincs.t.sol
EOF
