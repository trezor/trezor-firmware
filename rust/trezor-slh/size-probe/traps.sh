#!/usr/bin/env bash
# traps.sh <config>: per function, the branches to a trap (panic paths: bounds checks, slice length mismatches).
cd "$(dirname "$0")"
arm-none-eabi-objdump -d -C target/probes/$1.elf --no-show-raw-insn | python3 -c '
import re, sys
funcs = {}; cur = None; lines = []
for line in sys.stdin:
    m = re.match(r"^([0-9a-f]+) <(.*)>:$", line)
    if m:
        cur = m.group(2); funcs[cur] = []
        continue
    if cur and "\t" in line: funcs[cur].append(line)
tot = 0
out = []
for f, ls in funcs.items():
    udf = set()
    for l in ls:
        m = re.match(r"^\s*([0-9a-f]+):\s+udf", l)
        if m: udf.add(m.group(1))
    n = 0
    for l in ls:
        m = re.match(r"^\s*[0-9a-f]+:\s+(b\w*|cbz|cbnz)(\.[nw])?\s+(?:r\d+, )?([0-9a-f]+) ", l)
        if m and m.group(3) in udf: n += 1
    if n or udf:
        out.append((n, f)); tot += n
for n, f in sorted(out, reverse=True): print("%3d %s" % (n, re.sub(r"<[^<>]*>", "", f)[:110]))
print("%3d total" % tot)
'
