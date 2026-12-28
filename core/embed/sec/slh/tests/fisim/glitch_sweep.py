#!/usr/bin/env python3
"""Deterministic, exhaustive instruction-skip sweep of the attacked step.

The fault simulator's results vary from run to run (README.md); this sweep
gives the gated glitch result without it. From the prephase's snapshot and
stubs (<out_dir>/sweep.json, written by prephase.py or prephase_rust.py) it
runs the attacked step once to record its trace, then once per fault:

  glitch_N  N = 1..8 consecutive instructions skipped (as the simulator's
            glitch: PC moved past them), at the first and at the last
            execution of every address the step executes outside the stubs
  pair      (--pairs D) two single-instruction skips: the first execution of
            an address, then the next execution of an address among the D
            instructions that run after that skip (traced again with it, so
            a path the first skip opens is covered)

and checks the leak property at the step's return: a corrupted word in the
caller's signature buffer. A run that faults (unmapped access, a write to
flash, udf), loops past the instruction limit or returns otherwise is no
leak. Writes its findings in the simulator's log format (summarize.py reads
it) and exits 0; summarize.py gates.

--zero-page: the low addresses below ZERO_PAGE, unmapped in the image, read
as zeros. A load through a register that holds a small number instead of a
pointer (a stale register on a path a skipped branch opened) then returns
instead of faulting, so such a fault does not count as protection: the
device may map, or alias, low memory (README.md). Reported, not gated.

usage: glitch_sweep.py <out_dir> <glitch.log> [--pairs D <pairs.log>] [--positive]
                       [--zero-page]
       glitch_sweep.py <out_dir> - --replay ADDR:N[:K] [...]
--replay: no sweep; the step once without a fault and once per ADDR:N[:K]
(N instructions skipped at the K-th execution of ADDR, default the first),
printing what each leaves in the caller's buffer at the attacked unit, next
to the unit as pass 1 computed it and as corrupted (prephase.py's
meta.json): the demonstration of a finding.
"""

import json
import os
import pathlib
import re
import shutil
import struct
import subprocess
import sys
import time

from elftools.elf.elffile import ELFFile
from unicorn import (
    UC_ARCH_ARM,
    UC_HOOK_CODE,
    UC_MODE_MCLASS,
    UC_MODE_THUMB,
    UC_PROT_ALL,
    UC_PROT_EXEC,
    UC_PROT_READ,
    Uc,
    UcError,
)
from unicorn.arm_const import (
    UC_ARM_REG_LR,
    UC_ARM_REG_PC,
    UC_ARM_REG_R0,
    UC_ARM_REG_R1,
    UC_ARM_REG_R2,
    UC_ARM_REG_R3,
    UC_ARM_REG_R4,
    UC_ARM_REG_R5,
    UC_ARM_REG_R6,
    UC_ARM_REG_R7,
    UC_ARM_REG_R8,
    UC_ARM_REG_R9,
    UC_ARM_REG_R10,
    UC_ARM_REG_R11,
    UC_ARM_REG_R12,
    UC_ARM_REG_SP,
    UC_ARM_REG_XPSR,
)

out_dir = pathlib.Path(sys.argv[1]).resolve()
glitch_log = pathlib.Path(sys.argv[2])
args = sys.argv[3:]
pairs_d, pairs_log = (
    (
        int(args[args.index("--pairs") + 1]),
        pathlib.Path(args[args.index("--pairs") + 2]),
    )
    if "--pairs" in args
    else (0, None)
)
positive = "--positive" in args
zero_page = "--zero-page" in args
replays = [
    tuple(int(x, 0) for x in args[i + 1].split(":"))
    for i, x in enumerate(args)
    if x == "--replay"
]
ZERO_PAGE = 0x100000  # 1 MiB: offsets, lengths, indices, small constants
spec = json.loads((out_dir / "sweep.json").read_text())
TOOLCHAIN = (
    os.environ.get("ARM_TOOLCHAIN")
    or str(pathlib.Path(shutil.which("arm-none-eabi-gcc") or "").parent) + "/"
)

elf = ELFFile(open(spec["elf"], "rb"))
segs = [
    (s["p_vaddr"], s["p_memsz"], s.data(), s["p_flags"])
    for s in elf.iter_segments()
    if s["p_type"] == "PT_LOAD"
]


def page_ranges():
    out = []
    for a, n, _, fl in sorted(segs):
        lo, hi = a & ~0xFFF, (a + n + 0xFFF) & ~0xFFF
        if out and lo <= out[-1][1]:
            out[-1][1] = max(out[-1][1], hi)
            out[-1][2] |= fl
        else:
            out.append([lo, hi, fl])
    return out


uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
for lo, hi, fl in page_ranges():
    # Code read-only (secmon's flash segment is RWE in the ELF): a derailed
    # run that writes there faults instead of changing the code for the runs
    # after it (README.md, the simulator's nondeterminism).
    uc.mem_map(lo, hi - lo, UC_PROT_READ | UC_PROT_EXEC if fl & 1 else UC_PROT_ALL)
if zero_page:
    assert all(lo >= ZERO_PAGE for lo, _, _ in page_ranges()), (
        "the image maps low memory"
    )
    uc.mem_map(0, ZERO_PAGE, UC_PROT_READ)  # zeros; a write there still faults
for a, n, data, _ in segs:
    uc.mem_write(a + len(data), bytes(n - len(data)))
for a, n, data, _ in segs:
    uc.mem_write(a, data)
for addr, path in spec["patches"]:
    uc.mem_write(addr, pathlib.Path(path).read_bytes())
blobs = []
for addr, size, path, _force in spec["regions"]:
    if positive and addr == spec["positive_region"][0]:
        path = spec["positive_region"][1]
    data = (out_dir / path).read_bytes()
    assert len(data) == size, path
    try:
        uc.mem_map(addr, size, UC_PROT_ALL)
    except UcError:
        pass  # inside a mapped segment
    blobs.append((addr, data))
REGS = {
    "r0": UC_ARM_REG_R0,
    "r1": UC_ARM_REG_R1,
    "r2": UC_ARM_REG_R2,
    "r3": UC_ARM_REG_R3,
    "sp": UC_ARM_REG_SP,
    "lr": UC_ARM_REG_LR,
}
ZERO = [
    UC_ARM_REG_R4,
    UC_ARM_REG_R5,
    UC_ARM_REG_R6,
    UC_ARM_REG_R7,
    UC_ARM_REG_R8,
    UC_ARM_REG_R9,
    UC_ARM_REG_R10,
    UC_ARM_REG_R11,
    UC_ARM_REG_R12,
]
PC0, TRAP, MAX = spec["regs"]["pc"], spec["trap"], spec["max_instructions"]
stubs = spec["stubs"]


def in_stub(a):
    return any(lo <= a < hi for lo, hi in stubs)


for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, *ZERO):
    uc.reg_write(r, 0)
for name, v in spec["regs"].items():
    if name != "pc":
        uc.reg_write(REGS[name], v)
uc.reg_write(UC_ARM_REG_XPSR, 0x01000000)
# The whole CPU state (mode, stack selection, masks, FPU), not only the core
# registers: a derailed run can change any of it.
CTX = uc.context_save()


def reset():
    for addr, data in blobs:
        uc.mem_write(addr, data)
    uc.context_restore(CTX)


def run():
    """True if the step returned with a corrupted word in sig."""
    try:
        uc.emu_start(PC0 | 1, TRAP, count=MAX)
    except UcError:
        return False
    if uc.reg_read(UC_ARM_REG_PC) != TRAP:
        return False
    return any(struct.unpack("<I", uc.mem_read(a, 4))[0] == v for a, v in spec["leak"])


def size_at(a):
    hw = struct.unpack("<H", uc.mem_read(a, 2))[0]
    return 4 if hw >> 11 in (0x1D, 0x1E, 0x1F) else 2


# --- the clean trace ---------------------------------------------------------
trace = []
h = uc.hook_add(UC_HOOK_CODE, lambda uc_, a, s, _: trace.append(a))
reset()
base_leak = run()
uc.hook_del(h)
assert uc.reg_read(UC_ARM_REG_PC) == TRAP, "the clean step did not return"
assert base_leak == positive, (
    f"baseline: leak {base_leak} (positive control {positive})"
)
first, last, occ, seen = {}, {}, [], {}
for i, a in enumerate(trace):
    seen[a] = seen.get(a, 0) + 1
    occ.append(seen[a])  # this execution is the occ-th of its address
    first.setdefault(a, i)
    last[a] = i
points = sorted(
    {(a, 1) for a in first if not in_stub(a)}
    | {(a, seen[a]) for a in last if not in_stub(a)}
)
print(
    f"trace {len(trace)} instructions, {len(first)} addresses, {len(points)} injection points"
)

# --- instruction text for the log ----------------------------------------------
dis = subprocess.run(
    [TOOLCHAIN + "arm-none-eabi-objdump", "-d", "--no-show-raw-insn", spec["elf"]],
    capture_output=True,
    text=True,
    check=True,
).stdout
text = {
    int(m.group(1), 16): m.group(2).split("@")[0].split(";")[0].strip()
    for m in re.finditer(r"^\s*([0-9a-f]+):\s+(\S.*)$", dis, re.M)
}


class Skip:
    """Skips n instructions at the k-th execution of addr (then, optionally,
    one more at the next execution of addr2)."""

    def __init__(self):
        self.addr = self.k = self.n = 0
        self.hits = 0
        self.then = None
        self.done = []

    def hook(self, uc_, a, size, _):
        if a != self.addr:
            return
        self.hits += 1
        if self.hits != self.k:
            return
        off = 0
        for _i in range(self.n):
            off += size_at(a + off)
        self.done.append((a, self.n))
        uc_.reg_write(UC_ARM_REG_PC, (a + off) | 1)
        if self.then is not None:  # the pair's second skip: its next execution
            self.addr, self.k, self.n, self.hits, self.then = self.then, 1, 1, 0, None


def attack(points_n, pair=None):
    sk = Skip()
    hooks = []
    a, k, n = points_n
    sk.addr, sk.k, sk.n = a, k, n
    sk.then = pair
    addrs = {a} | ({pair} if pair is not None else set())
    for x in addrs:
        hooks.append(uc.hook_add(UC_HOOK_CODE, sk.hook, begin=x, end=x))
    # Unicorn keeps translated blocks between runs, and a block translated
    # before a hook was added does not call it: drop them, or the fault is
    # silently not injected (README.md, the simulator's nondeterminism).
    uc.ctl_flush_tb()
    reset()
    leak = run()
    for hh in hooks:
        uc.hook_del(hh)
    return leak, sk.done


def entry(no, done):
    lines = [f"Attack number {no}"]
    for a, n in done:
        off = 0
        for _i in range(n):
            lines.append(
                f"0x{a + off:X}:  {text.get(a + off, '?')} -> Glitch (glitch_{n})"
            )
            off += size_at(a + off)
    return "\n".join(lines) + "\n------------------------\n"


if replays:
    meta = json.loads((out_dir / "meta.json").read_text())
    sig, place, ln = meta["sig"], meta["place"], meta["unit_len"]
    C, F = bytes.fromhex(meta["unit_clean"]), bytes.fromhex(meta["unit_corrupted"])
    Cw = bytes.fromhex(meta["unit_clean_written"])
    Fw = bytes.fromhex(meta["unit_corrupted_written"])
    masked = Cw != C

    def show(label, got):
        what = (
            "the corrupted unit, as written"
            if got == Fw
            else "the honest unit, as written"
            if got == Cw
            else "zeros: nothing released"
            if not any(got)
            else "other bytes"
        )
        print(f"  {label:34s} {got[:16].hex(' ')} ...  {what}")

    print(
        f"unit {meta['unit_id']}, {ln} B at sig+{place}; the release "
        f"{'masked' if masked else 'plain'}"
    )
    print(f"  {'pass 1 computed (honest)':34s} {C[:16].hex(' ')} ...")
    print(f"  {'pass 2 computed (corrupted)':34s} {F[:16].hex(' ')} ...")
    if masked:
        print(f"  {'  honest, as written (masked)':34s} {Cw[:16].hex(' ')} ...")
        print(f"  {'  corrupted, as written (masked)':34s} {Fw[:16].hex(' ')} ...")
    reset()
    run()
    show(
        f"no glitch (r0 {uc.reg_read(UC_ARM_REG_R0):#x})",
        bytes(uc.mem_read(sig + place, ln)),
    )
    for rp in replays:
        a, n = rp[0], rp[1]
        k = rp[2] if len(rp) > 2 else 1
        leak, done = attack((a, k, n))
        got = bytes(uc.mem_read(sig + place, ln))
        show(f"glitch_{n} at 0x{a:X} (r0 {uc.reg_read(UC_ARM_REG_R0):#x})", got)
        if masked and got == Fw:
            print("  (unmasked with the session's key: the corrupted unit)")
    sys.exit(0)

t0 = time.time()
found, tests = [], 0
for a, k in points:
    for n in range(1, 9):
        tests += 1
        leak, done = attack((a, k, n))
        if leak:
            found.append(done)
with open(glitch_log, "w") as f:
    for no, done in enumerate(found, 1):
        f.write(entry(no, done))
    f.write(f"Successful attacks {len(found)}\nOverall tests executed {tests}\n")
print(f"glitch_1..8: {tests} runs, {len(found)} leak, {time.time() - t0:.0f} s")

if pairs_d:
    # The second skip's candidates come from the trace after the first one
    # (as the simulator's re-trace): a first skip that opens another path
    # pairs with that path's instructions.
    t0 = time.time()
    found, tests = [], 0
    for a in [a for a in first if not in_stub(a)]:
        after = []
        sk = Skip()
        sk.addr, sk.k, sk.n = a, 1, 1

        def rec(uc_, x, size, _):
            if sk.done:
                after.append(x)

        hooks = [
            uc.hook_add(UC_HOOK_CODE, sk.hook, begin=a, end=a),
            uc.hook_add(UC_HOOK_CODE, rec),
        ]
        uc.ctl_flush_tb()
        reset()
        try:
            uc.emu_start(PC0 | 1, TRAP, count=first[a] + 2 + pairs_d)
        except UcError:
            pass
        for hh in hooks:
            uc.hook_del(hh)
        nxt = []
        for b in after[:pairs_d]:
            if not in_stub(b) and b not in nxt:
                nxt.append(b)
        for b in nxt:
            tests += 1
            leak, done = attack((a, 1, 1), pair=b)
            if leak and len(done) == 2:
                found.append(done)
    with open(pairs_log, "w") as f:
        for no, done in enumerate(found, 1):
            f.write(entry(no, done))
        f.write(f"Successful attacks {len(found)}\nOverall tests executed {tests}\n")
    print(
        f"pairs (window {pairs_d}): {tests} runs, {len(found)} leak, {time.time() - t0:.0f} s"
    )
