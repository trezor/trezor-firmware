#!/usr/bin/env bash
# Fetch the reference vectors the host tests check against, pinned to a
# commit and verified by SHA-256 (nothing is used if a digest differs):
#   - NIST ACVP SLH-DSA keyGen/sigGen/sigVer (usnistgov/ACVP-Server,
#     gen-val/json-files/SLH-DSA-*-FIPS205/internalProjection.json), saved
#     as <dir>/keyGen.json, sigGen.json, sigVer.json (ACVP_DIR of `make acvp`)
#   - ZIP 274 (Bonsai) reference vectors (valargroup/bonsai vectors/kat.json),
#     saved as <dir>/bonsai_kat.json (BONSAI_KAT of `make bonsai`)
#
# Usage: fetch_vectors.sh <dir>
#   make acvp ACVP_DIR=<dir>; make bonsai BONSAI_KAT=<dir>/bonsai_kat.json
set -euo pipefail

DIR=${1:?usage: fetch_vectors.sh <dir>}
ACVP_COMMIT=c719d09ba78c58c8a2083f0967c23fafb2e088bc
BONSAI_COMMIT=d3d4d433e81c008ceb383270b7be3a92a6582aac

ACVP_URL=https://raw.githubusercontent.com/usnistgov/ACVP-Server/$ACVP_COMMIT/gen-val/json-files
BONSAI_URL=https://raw.githubusercontent.com/valargroup/bonsai/$BONSAI_COMMIT/vectors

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
