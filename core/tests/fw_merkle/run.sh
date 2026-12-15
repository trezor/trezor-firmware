#!/usr/bin/env bash
# Build + run the firmware Merkle-tree cross-validation harness: the real
# sec/image Merkle sources against the FWM3 vector produced by the Python signer.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
core="$(cd "$here/../.." && pwd)"
crypto="$core/../crypto"
out="${TMPDIR:-/tmp}/crossvalidate"
vec="${TMPDIR:-/tmp}/multivariant.vec"

# The device sources under test (sec/image), compiled verbatim.
sec=("$core/embed/sec/image/merkle.c" "$core/embed/sec/image/firmware_manifest.c"
     "$core/embed/sec/image/fw_variant.c" "$core/embed/sec/image/boot_header.c"
     "$core/embed/sec/image/update_consent.c")
echo "== compiling crossvalidate =="
# The device sources compile against the real headers; stub/ supplies only
# <trezor_model.h>.
gcc -O2 -Wall -Wextra \
    -DIMAGE_HASH_SHA256 -DUSE_BOOT_UCB \
    -I "$here" -I "$here/stub" -I "$core/embed/rtl/inc" \
    -I "$core/embed/sec/image" -I "$core/embed/sec/image/inc" -I "$crypto" \
    "$here/crossvalidate.c" "${sec[@]}" \
    "$crypto/sha2.c" "$crypto/memzero.c" -o "$out"

echo "== generating multi-variant vector =="
python "$here/gen_multivariant.py" "$vec"

echo "== FWM3 (manifest) cross-validation =="
"$out" "$vec"

# Optional: replay an additional FWM3 vector produced by the signer.
if [[ "${1:-}" != "" ]]; then
  echo "== FWM3 cross-validation ($1) =="
  "$out" "$1"
fi
