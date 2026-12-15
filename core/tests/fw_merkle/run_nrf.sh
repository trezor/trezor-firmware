#!/usr/bin/env bash
# Build + run the nRF founder-tree cross-validation: the STM's nrf_image.c, the
# nRF's mcuboot image_pq.c (PQ_HOST_TEST, same host SHA-256) and the host
# signer's vectors (gen_nrf_vector.py -> nrf_tree.py) must agree byte-for-byte.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
core="$(cd "$here/../.." && pwd)"
crypto="$core/../crypto"
mcuboot="$core/../nordic/bootloader/mcuboot"
out="${TMPDIR:-/tmp}/nrf_crossvalidate"
vec="${TMPDIR:-/tmp}/nrf_vector.h"

if [[ ! -d "$mcuboot" ]]; then
  echo "SKIP: $mcuboot is absent (west-managed; run 'west update' in nordic/)" >&2
  exit 1
fi
if [[ ! -f "$mcuboot/boot/bootutil/src/image_pq.c" ]]; then
  echo "SKIP: $mcuboot has no boot/bootutil/src/image_pq.c -- the checkout is not" >&2
  echo "      on the PQ branch. west leaves it at the upstream revision; this test" >&2
  echo "      needs origin/tychovrahe/trezor-ncs3.3.0/pq2 checked out there." >&2
  exit 1
fi

# sphincsplus' params.h needs PARAMS; must match boot/zephyr/CMakeLists.txt.
params=sphincs-sha2-128s

echo "== generating nRF vector =="
PYTHONPATH="$core/tools" python "$here/gen_nrf_vector.py" "$vec"

# The device sources under test (sec/image), compiled verbatim.
sec=("$core/embed/sec/image/merkle.c" "$core/embed/sec/image/firmware_manifest.c"
     "$core/embed/sec/image/fw_variant.c")

# nrf_image.c serves two model kinds, so it is built and run as both: a model
# with a classic nRF (key pool set; founder images refused) and one with a
# PQ-native nRF (no key pool; classic images refused). See shims_nrf.h.
# The device sources compile against the real headers; stub/ supplies only
# <trezor_model.h>. -ffunction-sections + --gc-sections: image_pq.c pulls in
# SLH-DSA that this harness never calls.
build() {
  gcc -O2 -Wall -Wextra "$@" \
      -DSECURE_MODE -DIMAGE_HASH_SHA256 \
      -DPQ_HOST_TEST -DPARAMS="$params" -DMODEL_IDENTIFIER=0x31573354 \
      -ffunction-sections -fdata-sections \
      -I "$here" -I "$here/stub" -I "$core/embed/rtl/inc" \
      -I "$core/embed/sec/image" -I "$core/embed/sec/image/inc" \
      -I "$core/embed/io/nrf" -I "$core/embed/io/nrf/inc" \
      -I "$crypto" -I "$(dirname "$vec")" \
      -I "$mcuboot/boot/bootutil/include" -I "$here/fih_host" \
      -I "$mcuboot/ext/sphincsplus" \
      -include "$here/shims_nrf.h" \
      "$here/nrf_crossvalidate.c" "${sec[@]}" "$core/embed/io/nrf/nrf_image.c" \
      "$mcuboot/boot/bootutil/src/image_pq.c" \
      "$here/fih_host.c" "$crypto/sha2.c" "$crypto/memzero.c" \
      "$crypto/consteq.c" "$crypto"/ed25519-donna/*.c \
      -Wl,--gc-sections
}

echo "== compiling nrf_crossvalidate (classic-nRF and PQ-native-nRF models) =="
build -DNRF_HOST_CLASSIC_MODEL -o "$out-classic"
build -o "$out-pqnative"

echo "== nRF founder-tree cross-validation: classic-nRF model =="
"$out-classic"
echo "== nRF founder-tree cross-validation: PQ-native-nRF model =="
"$out-pqnative"
