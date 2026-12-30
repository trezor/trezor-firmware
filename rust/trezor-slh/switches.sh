#!/usr/bin/env bash
# The C's `make switches` / `profiles` combinations that apply to the port,
# as feature sets: `./switches.sh build|clippy|test [cargo args]` (ONLY=<name>
# runs one, FROM=<name> starts there).
set -euo pipefail
cd "$(dirname "$0")"
what=${1:-test}
shift || true
# The crate's defaults (128s and SHRINCS), then every scheme on top for the
# switch combinations.
DEFAULTS="sha2,shake,verify,redundant,redundancy-per-root,final-verify,mask-output,r-twice,r-thrice,harden-infect,harden-counts,harden-copy,harden-poison,harden-lockout,shuffle-fors,shuffle-wots,shuffle-leaves,shuffle-chains,decode-twice,tree-recheck,shuffle-subtrees,wotsc-first,memory-check,shrincs"
BASE="$DEFAULTS,bonsai,leansphincs160,leansphincs128,p128-24,stm32-hash"
NOUNIT="${BASE/redundancy-per-root,/},redundancy-signature"
NOSHUFFLE="${BASE/shuffle-fors,shuffle-wots,shuffle-leaves,shuffle-chains,/}"
FW_LIMITS="SLH_MAX_N=16 SLH_MAX_K=14 SLH_MAX_TREE_H=13 SLH_MAX_WOTS_LEN=35"
# SLH-DSA-*-128f in a firmware build: the profile's limits with the set's
# 22 layers and 33 FORS trees (the later SLH_MAX_K replaces the profile's).
FW_LIMITS_128F="$FW_LIMITS SLH_MAX_D=22 SLH_MAX_K=33"
CONFIGS=(
  "defaults|$DEFAULTS"
  "defaults-small|$DEFAULTS,small"
  "all-schemes|$BASE"
  "small|$BASE,small"
  "per-step|$BASE,redundancy-interleaved"
  "whole|$NOUNIT"
  "pass1-hash|$NOUNIT,redundancy-signature-hashed"
  "random-delays|$BASE,random-delays"
  "random-delays-per-step|$BASE,random-delays,redundancy-interleaved"
  "count-refusals|$BASE,count-refusals"
  "fault-store|$BASE,fault-store"
  "count-refusals-store-small|$BASE,count-refusals,fault-store,small"
  "no-shuffle-leaves|${BASE/shuffle-leaves,/}"
  "no-shuffle-chains|${BASE/,shuffle-chains/}"
  "no-verify-whole|${NOUNIT/verify,/}"
  "progress-by-steps|$BASE,progress-by-steps"
  "no-infect|${BASE/harden-infect,/}"
  "no-counts|${BASE/harden-counts,/}"
  "no-copy|${BASE/harden-copy,/}"
  "no-decode-twice|${BASE/decode-twice,/}"
  "no-wotsc-first|${BASE/wotsc-first,/}"
  "no-memory-check|${BASE/memory-check,/}"
  "no-mask-output|${BASE/mask-output,/}"
  "no-r-twice|${BASE/r-twice,/}"
  "no-r-thrice|${BASE/r-thrice,/}"
  "no-tree-recheck|${BASE/tree-recheck,/}"
  "no-shuffle-subtrees|${BASE/shuffle-subtrees,/}"
  "no-poison|${BASE/harden-poison,/}"
  "no-lockout|${BASE/harden-lockout,/}"
  "no-redundant|sha2,shake,verify,shuffle-wots,shuffle-leaves,shuffle-chains,shrincs,bonsai,leansphincs160,leansphincs128,stm32-hash"
  "extern|$BASE,count-refusals,extern-host"
  "extern-small|$BASE,count-refusals,extern-host,small"
  # The other redundancy modes with the image's primitives (a mode's
  # session data must build with the image's SHA-256 too).
  "pass1-hash-extern-small|$NOUNIT,redundancy-signature-hashed,count-refusals,extern-host,small"
  "per-step-extern-small|$BASE,redundancy-interleaved,count-refusals,extern-host,small"
  "hw-unroll|$BASE,count-refusals,hw-unroll"
  "hw-unroll-small-extern|$BASE,count-refusals,hw-unroll,small,extern-host"
  "no-verify|${BASE/verify,/}"
  "no-shuffle-fors|${BASE/shuffle-fors,/}"
  "no-shuffle-wots|${BASE/shuffle-wots,/}"
  "no-shuffles|${NOSHUFFLE/shuffle-subtrees,/}"
  "no-hardening|${BASE/harden-infect,harden-counts,harden-copy,harden-poison,harden-lockout,/}"
  "require-redundant|$BASE,require-redundant"
  "all-off|sha2,shake,verify,shrincs,bonsai,leansphincs160,leansphincs128,stm32-hash"
  "all-off-small|sha2,shake,verify,shrincs,stm32-hash,small"
  "all-on|$BASE,count-refusals,fault-store,random-delays"
  "all-on-small|$BASE,count-refusals,fault-store,random-delays,small"
  "ci|$BASE,count-refusals"
  "ci-small|$BASE,count-refusals,small"
  # The firmware's default variant (smallft, variants.txt) with every
  # scheme, on the host: small, the image's primitives (built from
  # trezor-crypto), the HASH backend unrolled with its FORS-tree walk.
  "default-variant|$BASE,count-refusals,small,extern-host,hw-unroll,hw-fors-tree,blake2s-unroll"
  # The BLAKE2 compressions rolled or unrolled, each on its own, in the
  # default variant (Bonsai's known answers: `--test official`).
  "blake2-rolled|$BASE,count-refusals,small,extern-host,hw-unroll,hw-fors-tree"
  "blake2-s|$BASE,count-refusals,small,extern-host,hw-unroll,hw-fors-tree,blake2s-unroll"
  "blake2-b|$BASE,count-refusals,small,extern-host,hw-unroll,hw-fors-tree,blake2b-unroll"
  "blake2-both|$BASE,count-refusals,small,extern-host,hw-unroll,hw-fors-tree,blake2s-unroll,blake2b-unroll"
  "require-redundant|$BASE,require-redundant"
  "per-step-small|$BASE,redundancy-interleaved,small"
  # A production build (sec's `production`): require-redundant on by itself.
  "production|$BASE,count-refusals,production"
  # The per-root recomputation's digest length (SLH_UNIT_SHA_LEN, default
  # 8 bytes of each unit's SHA-256): every byte as before the switch, and
  # the shortest the range takes (lib.rs: possible, not recommended).
  "unit-sha32|$BASE,count-refusals|SLH_UNIT_SHA_LEN=32"
  "unit-sha4|$BASE,count-refusals,small|SLH_UNIT_SHA_LEN=4"
  # The firmware's 128s and SHRINCS profile: its limits (third field: the
  # defines), so n is a constant and the HASH backend's slots have no
  # generic WOTS behind them; the tests check the sets within the limits.
  "fw-limits|$DEFAULTS,stm32-hash,count-refusals|$FW_LIMITS"
  "fw-limits-small|$DEFAULTS,stm32-hash,count-refusals,small|$FW_LIMITS"
  "fw-limits-extern|$DEFAULTS,stm32-hash,count-refusals,small,extern-host|$FW_LIMITS"
  # The firmware's default variant (the smallft package): small with the
  # HASH backend's unrolled register writes and its FORS-tree walk.
  "fw-limits-smallft|$DEFAULTS,stm32-hash,count-refusals,small,hw-unroll,hw-fors-tree,extern-host|$FW_LIMITS"
  # SLH-DSA-*-128f (`p128f`: the crate's limits then cover its 22 layers and
  # 33 FORS trees, and the set of FORS trees done is 64 bits; the fault and
  # step tests sign that set): the crate's defaults, CI's set in fast and
  # small, each redundancy mode, the image's primitives, the firmware's
  # default variant, and the firmware's profile with the set's limits.
  "defaults-128f|$DEFAULTS,p128f"
  "ci-128f|$BASE,p128f,count-refusals"
  "ci-128f-small|$BASE,p128f,count-refusals,small"
  "per-step-128f|$BASE,p128f,redundancy-interleaved"
  "whole-128f|$NOUNIT,p128f"
  "pass1-hash-128f|$NOUNIT,p128f,redundancy-signature-hashed"
  "extern-128f|$BASE,p128f,count-refusals,extern-host"
  "extern-128f-small|$BASE,p128f,count-refusals,extern-host,small"
  "default-variant-128f|$BASE,p128f,count-refusals,small,extern-host,hw-unroll,hw-fors-tree,blake2s-unroll"
  "fw-limits-128f|$DEFAULTS,stm32-hash,count-refusals,p128f|$FW_LIMITS_128F"
  "fw-limits-128f-smallft|$DEFAULTS,stm32-hash,count-refusals,small,hw-unroll,hw-fors-tree,extern-host,p128f|$FW_LIMITS_128F"
  # Starknet L1's BLAKE2s instantiation (`blake2s`: SLH-BLAKE2s-128s, and
  # with `p128f` SLH-BLAKE2s-128f; the fault tests then sign on that
  # backend): alone (no Bonsai, so no BLAKE2b), with the 128f set, CI's set
  # (every scheme, the compression shared with Bonsai) fast and small, each
  # redundancy mode, the image's primitives, the compression unrolled, the
  # firmware's default variant, and the firmware's profile with the limits.
  "blake2s|$DEFAULTS,stm32-hash,blake2s"
  "blake2s-128f|$DEFAULTS,stm32-hash,blake2s,p128f"
  "ci-blake2s|$BASE,blake2s,p128f,count-refusals"
  "ci-blake2s-small|$BASE,blake2s,p128f,count-refusals,small"
  "per-step-blake2s|$BASE,blake2s,p128f,redundancy-interleaved"
  "whole-blake2s|$NOUNIT,blake2s,p128f"
  "pass1-hash-blake2s|$NOUNIT,blake2s,p128f,redundancy-signature-hashed"
  "extern-blake2s|$BASE,blake2s,p128f,count-refusals,extern-host"
  "blake2s-unroll|$DEFAULTS,stm32-hash,blake2s,p128f,blake2s-unroll"
  "default-variant-blake2s|$BASE,blake2s,p128f,count-refusals,small,extern-host,hw-unroll,hw-fors-tree,blake2s-unroll"
  "fw-limits-blake2s|$DEFAULTS,stm32-hash,count-refusals,blake2s,p128f|$FW_LIMITS_128F"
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
