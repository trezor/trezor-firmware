#!/usr/bin/env bash
# Instruction-level fault simulation of the SLH signer's release path (see
# README.md) in the world that runs it: MODEL=T3W1 (default) its secmon
# (xtask build secmon -m T3W1 --benchmark --bootloader-devel -p test), MODEL=T3B1
# its kernel (xtask build firmware -m T3B1 --benchmark -p test). Needs
# arm-none-eabi-gcc, uv, and FAULT_SIM pointing at a fault_simulator binary
# (tigger1005/fault_simulator @ 54350a6). Exits 1 if one glitch, register bit
# flip or register flood on top of the corrupted unit leaks it (summarize.py).
# SIGNER=rust: the Rust signer in T3W1 secmon instead (built with
# SLH_HASH_SHA2_HW=0 SLH_RUST_EXTERN=1; prephase_rust.py, rust_stubs.c), with
# a third property, trap (the step ran into a udf), reported only.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/../../../../../.." && pwd)
MODEL=${MODEL:-T3W1}
case "$MODEL" in
  T3W1) WORLD=secmon ;;
  T3B1) WORLD=kernel ;;
  *) echo "MODEL: T3W1 (secmon) or T3B1 (kernel)" >&2; exit 2 ;;
esac
ELF=${ELF:-$ROOT/core/build/artifacts/$MODEL/$WORLD.elf}
CC_JSON=${CC_JSON:-$ROOT/core/build/artifacts/$MODEL/$WORLD.cc.json}
FS=${FAULT_SIM:?set FAULT_SIM to the fault_simulator binary}
SIGNER=${SIGNER:-c}
case "$SIGNER" in
  c) PRE=prephase.py; STUBS_OPT=(); PROPS=(leak silent); SUFFIX= ;;
  rust) [ "$MODEL" = T3W1 ] || { echo "SIGNER=rust: T3W1 secmon only" >&2; exit 2; }
        PRE=prephase_rust.py; STUBS_OPT=(--rust); PROPS=(leak silent trap); SUFFIX=-rust ;;
  *) echo "SIGNER: c or rust" >&2; exit 2 ;;
esac
OUT=${OUT:-$HERE/out/$MODEL$SUFFIX}
UV=${UV:-uv}
J=${J:-3}  # pass-2 FORS unit whose step is attacked
# The parameter set (C signer; prephase.py --set): 128s, shrincs, bonsai,
# leansphincs160 (the image must have it).
SET=${SET:-128s}
SET_ARGS=()
if [ "$SIGNER" = c ]; then SET_ARGS=(--set "$SET"); fi
PY=("$UV" run --no-project --with 'unicorn>=2.1,<2.2' --with pyelftools python -I)
# The job's summary says which kind of failure a red job is. When a step of
# this script fails before the campaigns report (the build's layout changed
# under the harness, a tool is missing), it is none of the signer's: say so,
# with the step and the end of its output.
mkdir -p "$OUT"
exec > >(tee "$OUT/run.log") 2>&1
STEP="start"
explain() {
  rc=$?
  if [ "$rc" != 0 ] && [ ! -f "$OUT/summary.md" ]; then
    {
      echo "## SLH fault simulation (${TITLE:-$MODEL $WORLD${SUFFIX:+, Rust}})"
      echo
      echo "**Result: NOT RUN, the harness failed (not a finding).** The step \"$STEP\""
      echo "ended with exit code $rc before any campaign reported: the simulation's own"
      echo "scripts could not prepare or run the image. Nothing was learned about the"
      echo "signer. The end of the output:"
      echo
      echo '```'
      tail -n 15 "$OUT/run.log"
      echo '```'
    } > "$OUT/summary.md"
  fi
}
trap explain EXIT

# A loaded machine can take longer than the simulator's default 120 s for one
# result (the double glitch's longest runs).
export FAULT_SIM_RESULT_TIMEOUT=${FAULT_SIM_RESULT_TIMEOUT:-900}
# One simulator campaign into its log. A campaign that stops (a result
# timeout on a slow runner) is noted in its log and does not end the
# script: its log then has no "Successful attacks" line, and summarize.py
# reports it (a gated one: FAIL, no verdict).
campaign() {
  local log=$1
  shift
  "$FS" "$@" > "$log" 2>&1 || echo "fault_simulator exited with $?" >> "$log"
}
# A report-only campaign with a time budget (seconds): the final step is
# long (the caller check and the masked release re-hash the signature), and
# its double glitch, quadratic in the injection points, would outrun the
# job; what it covered by then is reported, the budget's end said so.
campaign_budget() {
  local budget=$1 log=$2
  shift 2
  # Guarded: under set -e an unguarded non-zero exit (the budget's 124, or
  # the simulator's own result timeout) would end the campaigns here.
  local rc=0
  timeout "$budget" "$FS" "$@" > "$log" 2>&1 || rc=$?
  if [ "$rc" = 124 ]; then
    echo "time budget of ${budget} s reached (report only)" >> "$log"
  elif [ "$rc" != 0 ]; then
    echo "fault_simulator exited with $rc" >> "$log"
  fi
}

STEP="the stubs (build_stubs.py)"
python3 "$HERE/build_stubs.py" "$CC_JSON" "$OUT/stubs" "${STUBS_OPT[@]}"
STEP="the snapshot and its baselines ($PRE)"
"${PY[@]}" "$HERE/$PRE" "$ELF" "$OUT/stubs" "$OUT" "$J" "${SET_ARGS[@]}"
cd "$OUT"
STEP="the simulator's campaigns"
for prop in "${PROPS[@]}"; do
  for cls in glitch regbf regfld cmdbf; do
    campaign "${prop}_$cls.log" -c "$prop.json5" --class single "$cls" -r
  done
done
campaign leak_double_g1.log -c leak.json5 --faults glitch_1 glitch_1 -r
# The deterministic sweep (glitch_sweep.py): 1-8 skipped instructions at the
# first and last execution of every address of the step, and pairs of single
# skips, the second within the PAIRS instructions after the first.
PAIRS=${PAIRS:-32}
STEP="the deterministic sweep (glitch_sweep.py)"
"${PY[@]}" "$HERE/glitch_sweep.py" "$OUT" sweep_glitch.log --pairs "$PAIRS" sweep_pairs.log
# The same with low memory readable as zeros (a load through a stale register
# is no protection; reported only).
"${PY[@]}" "$HERE/glitch_sweep.py" "$OUT" sweep_glitch_zero.log --pairs "$PAIRS" \
  sweep_pairs_zero.log --zero-page

# Skipped calls over the whole signature (call_skips.py, layer 1 of the
# fault tests): up to CALL_SKIPS calls not made, in the first pass or the
# second, on top of the corrupted unit. What the single-step campaigns
# cannot see: a check passed by not running what it compares. The C signer
# with the stubs, then with the image's own unit_digest (the calls inside it
# too); the Rust signer with its digests as in the image, without the calls
# the hash library makes itself. Gated: a leak fails the job, and so does a
# run the time limit (CALL_SKIPS_SECONDS) stopped before every subset was
# tried. (--partial, the route still open, is not run here: README.md.)
STEP="the skipped calls (call_skips.py)"
CS=("${PY[@]}" "$HERE/call_skips.py" "$ELF" "$OUT/stubs" --k "${CALL_SKIPS:-3}"
    --max-seconds "${CALL_SKIPS_SECONDS:-3600}")
cs_status=0
# CALL_SKIPS=0: not run (the entries for the other schemes: the campaign
# signs 128s and runs the longest).
cs_run() {  # the worst exit code of the runs: 0 pass, 1 leak, 3 no verdict
  local rc=0
  "$@" || rc=$?
  if [ "$rc" = 1 ] || { [ "$rc" != 0 ] && [ "$cs_status" = 0 ]; }; then cs_status=$rc; fi
}
if [ "${CALL_SKIPS:-3}" = 0 ]; then
  :
elif [ "$SIGNER" = c ]; then
  cs_run "${CS[@]}" --json call_skips.json > call_skips.log 2>&1
  cs_run "${CS[@]}" --real-digest --json call_skips_digest.json > call_skips_digest.log 2>&1
else
  cs_run "${CS[@]}" --rust --not-in '^(sha256_|hmac_sha256_)' --json call_skips.json \
    > call_skips.log 2>&1
fi

# The final step (prephase.py --final; prephase_rust.py --final): the step that runs the
# final comparison and the verification of the finished signature, with the
# passes in agreement (the same fault in both, or none) and the verifier
# rejecting. Success for the attacker: the release token set anyway. The
# same classes as above, gated the same way (one glitch, register bit flip
# or flood, the sweep's glitches); its own summary below the first.
final_gate=0
FOUT="$OUT/final"
STEP="the final step's snapshot ($PRE --final)"
"${PY[@]}" "$HERE/$PRE" "$ELF" "$OUT/stubs" "$FOUT" --final "${SET_ARGS[@]}"
STEP="the final step's campaigns"
[ -f "$FOUT/none" ] || (
  cd "$FOUT"
  for prop in "${PROPS[@]}"; do
    for cls in glitch regbf regfld cmdbf; do
      campaign "${prop}_$cls.log" -c "$prop.json5" --class single "$cls" -r
    done
  done
  campaign_budget 1500 leak_double_g1.log -c leak.json5 --faults glitch_1 glitch_1 -r
  "${PY[@]}" "$HERE/glitch_sweep.py" "$FOUT" sweep_glitch.log --pairs "$PAIRS" sweep_pairs.log
  "${PY[@]}" "$HERE/glitch_sweep.py" "$FOUT" sweep_glitch_zero.log --pairs "$PAIRS" \
    sweep_pairs_zero.log --zero-page
)

STEP="the summary (summarize.py)"
# Gated: one glitch, register bit flip or register flood (the simulator), and
# the sweep's glitches. Reported only: the sweep's pairs, command
# bit flips, two glitches, and refusals
# that leave the fault count unchanged (a known gap of the lockout); for the
# Rust signer also the faults that end in a trap.
TRAPS=()
if [ "$SIGNER" = rust ]; then
  TRAPS=(--report trap_glitch.log --report trap_regbf.log --report trap_regfld.log
         --report trap_cmdbf.log)
fi
set +e
"${PY[@]}" "$HERE/summarize.py" "$ELF" meta.json \
  --gate leak_glitch.log --gate leak_regbf.log --gate leak_regfld.log \
  --gate sweep_glitch.log --report sweep_pairs.log \
  --report sweep_glitch_zero.log --report sweep_pairs_zero.log \
  --report leak_cmdbf.log --report leak_double_g1.log \
  --report silent_glitch.log --report silent_regbf.log \
  --report silent_regfld.log --report silent_cmdbf.log "${TRAPS[@]}" \
  --allow "$HERE/allowlist.txt" --markdown summary.md \
  --title "${TITLE:-$MODEL $WORLD${SUFFIX:+, Rust}}"
gate=$?
if [ -f "$FOUT/meta.json" ]; then
  (
    cd "$FOUT"
    "${PY[@]}" "$HERE/summarize.py" "$ELF" meta.json "${TRAPS[@]}" \
      --gate leak_glitch.log --gate leak_regbf.log --gate leak_regfld.log \
      --gate sweep_glitch.log --report sweep_pairs.log \
      --report sweep_glitch_zero.log --report sweep_pairs_zero.log \
      --report leak_cmdbf.log --report leak_double_g1.log \
      --report silent_glitch.log --report silent_regbf.log \
      --report silent_regfld.log --report silent_cmdbf.log \
      --allow "$HERE/allowlist.txt" --markdown summary_final.md \
      --title "${TITLE:-$MODEL $WORLD${SUFFIX:+, Rust}}: the final step"
  )
  final_gate=$?
  if [ "$final_gate" != 0 ]; then
    gate=1
    sed -i "0,/^\*\*Result: pass\.\*\*.*/s//**Result: FAIL.** The final step: a gated fault sets the release token on a signature that does not verify (below)./" summary.md
  fi
fi
set -e
case "$cs_status" in
  0) cs_result="pass: no subset leaks" ;;
  1) cs_result="FAIL, a finding: a subset leaks (below)"; gate=1 ;;
  *) cs_result="FAIL, no verdict: stopped at the time limit or did not run (rerun)"; gate=1 ;;
esac
if [ "$cs_status" != 0 ]; then
  # The summary's first line says it too: the job's result is this one.
  sed -i "0,/^\*\*Result: pass\.\*\*.*/s//**Result: FAIL.** The skipped-calls campaign: $cs_result./" summary.md
fi
if [ -f call_skips.log ]; then
  {
    echo
    echo "### Skipped calls over the whole signature (gated): $cs_result"
    echo
    echo "Up to ${CALL_SKIPS:-3} calls not made anywhere in the two passes, on top of the"
    echo "corrupted unit: every subset. A subset that leaks is a route by which the"
    echo "corrupted unit reaches the caller."
    echo
    echo '```'
    cat call_skips.log
    if [ -f call_skips_digest.log ]; then cat call_skips_digest.log; fi
    echo '```'
  } >> summary.md
fi
if [ -f "$OUT/final/summary_final.md" ]; then
  {
    echo
    sed 's/^## /### /' "$OUT/final/summary_final.md"
  } >> summary.md
fi
exit "$gate"
