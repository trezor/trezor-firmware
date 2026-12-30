#!/usr/bin/env bash
# The feature combinations the crate is checked in:
# `./switches.sh build|clippy|test [cargo args]` (ONLY=<name> runs one,
# FROM=<name> starts there).
set -euo pipefail
cd "$(dirname "$0")"
what=${1:-test}
shift || true
# The crate's defaults (128s and SHRINCS), then every scheme on top for the
# switch combinations.
DEFAULTS="sha2,shake,verify,redundant,r-twice,r-thrice,decode-twice,memory-check,shrincs"
BASE="$DEFAULTS,bonsai,leansphincs160,stm32-hash"
FW_LIMITS="SLH_MAX_N=16 SLH_MAX_K=14 SLH_MAX_TREE_H=13 SLH_MAX_WOTS_LEN=35"
CONFIGS=(
  "defaults|$DEFAULTS"
  "all-schemes|$BASE"
  "small|$BASE,small"
  # Each countermeasure off on its own, and all of them.
  "no-redundant|${BASE/redundant,/}"
  "no-r-twice|${BASE/r-twice,/}"
  "no-r-thrice|${BASE/r-thrice,/}"
  "no-decode-twice|${BASE/decode-twice,/}"
  "no-memory-check|${BASE/memory-check,/}"
  "all-off|sha2,shake,verify,shrincs,bonsai,leansphincs160,stm32-hash"
  "no-verify|${BASE/verify,/}"
  "progress-by-steps|$BASE,progress-by-steps"
  # The image's primitives (built from trezor-crypto) on the host.
  "extern|$BASE,extern-host"
  # The firmware's variants (variants.txt) with every scheme, on the host.
  # smallft, the default: small, the image's primitives, the HASH backend
  # unrolled with its FORS-tree walk. ext: the fast core.
  "default-variant|$BASE,small,extern-host,hw-unroll,hw-fors-tree,blake2s-unroll,blake2b-unroll"
  "ext-variant|$BASE,extern-host,hw-unroll,blake2s-unroll,blake2b-unroll"
  # A production build (sec's `production`): require-redundant on by itself.
  "production|$BASE,production"
  # The redundant computation's digest length (SLH_UNIT_SHA_LEN, default
  # 8 bytes of each unit's SHA-256): every byte, and the shortest the range
  # takes (lib.rs: possible, not recommended).
  "unit-sha32|$BASE|SLH_UNIT_SHA_LEN=32"
  "unit-sha4|$BASE,small|SLH_UNIT_SHA_LEN=4"
  # The firmware's 128s and SHRINCS profile: its limits (third field: the
  # defines), so n is a constant and the HASH backend's slots have no
  # generic WOTS behind them; the tests check the sets within the limits.
  "fw-limits|$DEFAULTS,stm32-hash|$FW_LIMITS"
  # The same in the firmware's default variant.
  "fw-limits-smallft|$DEFAULTS,stm32-hash,small,hw-unroll,hw-fors-tree,extern-host|$FW_LIMITS"
)
for c in "${CONFIGS[@]}"; do
  IFS='|' read -r name feats defs <<<"$c"
  if [ -n "${ONLY:-}" ] && [ "$ONLY" != "$name" ]; then continue; fi
  if [ -n "${FROM:-}" ]; then
    [ "$FROM" = "$name" ] || continue
    FROM=
  fi
  echo "== $name"
  SLH_DEFINES_SECURE="$defs" cargo "$what" --no-default-features --features "$feats" "$@"
done
