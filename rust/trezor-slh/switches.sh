#!/usr/bin/env bash
# The C's `make switches` / `profiles` combinations that apply to the port,
# as feature sets: `./switches.sh build|clippy|test [cargo args]` (ONLY=<name>
# runs one, FROM=<name> starts there).
set -euo pipefail
cd "$(dirname "$0")"
what=${1:-test}
shift || true
BASE="sha2,shake,verify,redundant,unit-check,harden-infect,harden-counts,harden-copy,harden-poison,harden-lockout,shuffle-fors,shuffle-wots,shuffle-leaves,shuffle-chains"
NOUNIT="${BASE/unit-check,/}"
CONFIGS=(
  "default|$BASE"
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
  "no-redundant|sha2,shake,verify,shuffle-wots,shuffle-leaves,shuffle-chains"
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
