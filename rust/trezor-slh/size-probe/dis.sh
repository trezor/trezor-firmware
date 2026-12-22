#!/usr/bin/env bash
# dis.sh <config> <symbol regex>: the disassembly of the matching functions, branch targets shortened.
cd "$(dirname "$0")"
arm-none-eabi-objdump -d -C target/probes/$1.elf --no-show-raw-insn | awk -v pat="$2" '/^[0-9a-f]+ <.*>:$/{p=($0 ~ pat)} p' | sed -E 's/<[^>]*::(\{closure#[0-9]+\}|[A-Za-z0-9_]+)(::<[^+]*>)?(\+0x[0-9a-f]+)?>/<\1\3>/g; s/<trezor_slh::[^+>]*(\+0x[0-9a-f]+)>/<\1>/' | cut -c1-140
