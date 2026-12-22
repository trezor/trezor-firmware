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
DEFAULTS="sha2,shake,verify,redundant,unit-check,harden-infect,harden-counts,harden-copy,harden-poison,harden-lockout,shuffle-fors,shuffle-wots,shuffle-leaves,shuffle-chains,shrincs"
BASE="$DEFAULTS,bonsai,eip8141,eip8504,p128-24,stm32-hash"
NOUNIT="${BASE/unit-check,/}"
CONFIGS=(
  "defaults|$DEFAULTS"
  "defaults-small|$DEFAULTS,small"
  "all-schemes|$BASE"
  "defaults-xxl|$DEFAULTS,xxl"
  "xxl|$BASE,xxl"
  "xxl-per-step|$BASE,xxl,redundant-per-step"
  "xxl-whole|$NOUNIT,xxl"
  "small|$BASE,small"
  "per-step|$BASE,redundant-per-step"
  "whole|$NOUNIT"
  "pass1-hash|$NOUNIT,whole-pass1-hash"
  "random-delays|$BASE,random-delays"
  "random-delays-per-step|$BASE,random-delays,redundant-per-step"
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
  "no-poison|${BASE/harden-poison,/}"
  "no-lockout|${BASE/harden-lockout,/}"
  "no-redundant|sha2,shake,verify,shuffle-wots,shuffle-leaves,shuffle-chains,shrincs,bonsai,eip8141,eip8504,stm32-hash"
  "extern|$BASE,count-refusals,extern-host"
  "extern-small|$BASE,count-refusals,extern-host,small"
  "extern-xxl|$BASE,count-refusals,extern-host,xxl"
  "hot|$BASE,count-refusals,hot"
  "hot-extern|$BASE,count-refusals,hot,extern-host"
  "hw-unroll|$BASE,count-refusals,hw-unroll"
  "hw-unroll-small-extern-hot|$BASE,count-refusals,hw-unroll,small,extern-host,hot"
  "no-verify|${BASE/verify,/}"
  "no-shuffle-fors|${BASE/shuffle-fors,/}"
  "no-shuffle-wots|${BASE/shuffle-wots,/}"
  "no-shuffles|${BASE/shuffle-fors,shuffle-wots,shuffle-leaves,shuffle-chains,/}"
  "no-hardening|${BASE/harden-infect,harden-counts,harden-copy,harden-poison,harden-lockout,/}"
  "require-redundant|$BASE,require-redundant"
  "all-off|sha2,shake,verify,shrincs,bonsai,eip8141,eip8504,stm32-hash"
  "all-off-small|sha2,shake,verify,shrincs,stm32-hash,small"
  "all-on|$BASE,count-refusals,fault-store,random-delays"
  "all-on-small|$BASE,count-refusals,fault-store,random-delays,small"
  "all-on-xxl|$BASE,count-refusals,fault-store,random-delays,xxl"
  "ci|$BASE,count-refusals"
  "ci-small|$BASE,count-refusals,small"
  "ci-xxl|$BASE,count-refusals,xxl"
  "require-redundant|$BASE,require-redundant"
  "per-step-small|$BASE,redundant-per-step,small"
)
for c in "${CONFIGS[@]}"; do
  name=${c%%|*}
  feats=${c#*|}
  if [ -n "${ONLY:-}" ] && [ "$ONLY" != "$name" ]; then continue; fi
  if [ -n "${FROM:-}" ]; then
    [ "$FROM" = "$name" ] || continue
    FROM=
  fi
  echo "== $name"
  cargo "$what" --no-default-features --features "$feats" "$@"
done
