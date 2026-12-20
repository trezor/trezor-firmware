#!/usr/bin/env bash
# Instruction-level fault simulation of the SLH signer's release path (see
# README.md) in the world that runs it: MODEL=T3W1 (default) its secmon
# (xtask build secmon -m T3W1 --benchmark --bootloader-devel -p test), MODEL=T3B1
# its kernel (xtask build firmware -m T3B1 --benchmark -p test). Needs
# arm-none-eabi-gcc, uv, and FAULT_SIM pointing at a fault_simulator binary
# (tigger1005/fault_simulator @ 54350a6). Exits 1 if one glitch, register bit
# flip or register flood on top of the corrupted unit leaks it (summarize.py).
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
OUT=${OUT:-$HERE/out/$MODEL}
UV=${UV:-uv}
J=${J:-3}  # pass-2 FORS unit whose step is attacked
PY=("$UV" run --no-project --with 'unicorn>=2.1,<2.2' --with pyelftools python -I)

python3 "$HERE/build_stubs.py" "$CC_JSON" "$OUT/stubs"
"${PY[@]}" "$HERE/prephase.py" "$ELF" "$OUT/stubs" "$OUT" "$J"
cd "$OUT"
for prop in leak silent; do
  for cls in glitch regbf regfld cmdbf; do
    "$FS" -c "$prop.json5" --class single "$cls" -r > "${prop}_$cls.log" 2>&1
  done
done
"$FS" -c leak.json5 --faults glitch_1 glitch_1 -r > leak_double_g1.log 2>&1

# Gated: one glitch, register bit flip or register flood. Reported only: command
# bit flips (their results vary from run to run), two glitches, and refusals
# that leave the fault count unchanged (a known gap of the lockout).
"${PY[@]}" "$HERE/summarize.py" "$ELF" meta.json \
  --gate leak_glitch.log --gate leak_regbf.log --gate leak_regfld.log \
  --report leak_cmdbf.log --report leak_double_g1.log \
  --report silent_glitch.log --report silent_regbf.log \
  --report silent_regfld.log --report silent_cmdbf.log \
  --allow "$HERE/allowlist.txt" --markdown summary.md --title "$MODEL $WORLD"
