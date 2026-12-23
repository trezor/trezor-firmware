#!/usr/bin/env python3
"""Skipped calls over a whole redundant signature (C signer), exhaustive.

The other campaigns start from a snapshot of the second pass with the first
pass intact, and fault one step. A check that compares what two computations
left behind can also be defeated by not running them: three skipped calls,
one of them in the first pass, made every digest of a unit zero and the
faulty unit left (docs/core/misc/slh-fault-countermeasures.md, A digest left
uncomputed). No single-step campaign can see that. This one can:

  the fault     the unit of layer J is corrupted in the second pass (the
                attacker's data fault, as everywhere), and
  the skips     up to K calls do not happen: a `bl`/`blx` the step of that
                unit executes, in the first pass or in the second, at its
                first or its last execution in the step. Every subset of up
                to K of them, across both passes.
  the property  the corrupted unit's bytes are not in the caller's
                signature buffer when the second pass's step returns.

It runs the image's own code (slh_sign_begin, slh_sign_step) in Unicorn from
slh_sign_begin on, with the stubs of the other campaigns (unit,
unit_digest, hmac_sha256, rng_fill_buffer): the calls stay, what they
compute is cheap. --real-digest keeps the image's unit_digest, so the calls
inside it (the hash's init, updates and final) are skipped too.

usage: call_skips.py <secmon.elf|kernel.elf> <stubs_dir> [--layer J] [--k K]
                     [--real-digest] [--json out.json]
Exits 1 if a subset leaks.
"""

import itertools
import json
import pathlib
import struct
import sys
import time

from elftools.elf.elffile import ELFFile
from unicorn import (
    UC_ARCH_ARM,
    UC_HOOK_CODE,
    UC_HOOK_MEM_UNMAPPED,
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
    UC_ARM_REG_SP,
)

args = sys.argv[1:]


def opt(name, default=None, flag=False):
    if name not in args:
        return default
    i = args.index(name)
    args.pop(i)
    return True if flag else args.pop(i)


LAYER = int(opt("--layer", 0))
K = int(opt("--k", 3))
REAL = opt("--real-digest", False, flag=True)
JSON = opt("--json")
elf_path, stubs_dir = (pathlib.Path(a).resolve() for a in args[:2])

HARN, HARN_SIZE = 0x60000000, 0x40000
SIG = HARN  # the caller's signature buffer (7856 B for 128s)
SIG_LEN = 7856
KEY = HARN + 0x4000
MSG = HARN + 0x4100
OPTR = HARN + 0x4200
CTL = HARN + 0x20000  # harness_ctl (stubs.c)
SP0 = HARN + 0x30000 - 0x100
TRAP = HARN + 0x3F000
NONE = 0xFFFFFFFF
MAX = 50_000_000

PATCHES = {
    "unit.constprop.0": "unit_stub",
    "rng_fill_buffer": "rng_fill_stub",
    "hmac_sha256": "hmac_stub",
}
if not REAL:
    PATCHES["unit_digest.constprop.0"] = "digest_stub"

elf = ELFFile(open(elf_path, "rb"))


def layout(typedef):
    for cu in elf.get_dwarf_info().iter_CUs():
        if "slh_signer.c" not in cu.get_top_DIE().get_full_path():
            continue
        for die in cu.iter_DIEs():
            name = die.attributes.get("DW_AT_name")
            if (
                die.tag != "DW_TAG_typedef"
                or name is None
                or name.value != typedef.encode()
            ):
                continue
            t = die.get_DIE_from_attribute("DW_AT_type")
            return {
                m.attributes["DW_AT_name"].value.decode(): m.attributes[
                    "DW_AT_data_member_location"
                ].value
                for m in t.iter_children()
                if m.tag == "DW_TAG_member"
            }
    sys.exit(f"no {typedef} in the DWARF of slh_signer.c")


OFF = layout("slh_sign_session")
PARAMS_OFF = layout("slh_params")
syms, sizes, funcs = {}, {}, []
for s in elf.get_section_by_name(".symtab").iter_symbols():
    if s.name and s["st_info"]["type"] in ("STT_FUNC", "STT_OBJECT"):
        v = s["st_value"] & ~1 if s["st_info"]["type"] == "STT_FUNC" else s["st_value"]
        syms.setdefault(s.name, v)
        sizes.setdefault(s.name, s["st_size"])
        if s["st_info"]["type"] == "STT_FUNC":
            funcs.append((v, s["st_size"], s.name))
funcs.sort()
segs = [
    (seg["p_vaddr"], seg["p_memsz"], seg.data(), seg["p_flags"])
    for seg in elf.iter_segments()
    if seg["p_type"] == "PT_LOAD"
]


def func_of(a):
    lo, hi = 0, len(funcs)
    while lo < hi:
        mid = (lo + hi) // 2
        if funcs[mid][0] <= a:
            lo = mid + 1
        else:
            hi = mid
    if lo and funcs[lo - 1][0] <= a < funcs[lo - 1][0] + max(funcs[lo - 1][1], 2):
        return funcs[lo - 1][2]
    return f"0x{a:08x}"


def page_ranges(ranges):
    out = []
    for a, n in sorted(ranges):
        lo, hi = a & ~0xFFF, (a + n + 0xFFF) & ~0xFFF
        if out and lo <= out[-1][1]:
            out[-1][1] = max(out[-1][1], hi)
        else:
            out.append([lo, hi])
    return out


mmio = {}


def mmio_read(uc, off, size, base):
    if base in (0x520C0000, 0x420C0000) and off == 0x424:
        return 0x3  # HASH_SR: DINIS | DCIS, never BUSY
    return mmio.get(base + off, 0)


def mmio_write(uc, off, size, value, base):
    mmio[base + off] = value


uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
for lo, hi in page_ranges([(a, n) for a, n, _, _ in segs]):
    # Code read-only (secmon's flash segment is RWE in the ELF): a derailed
    # run that writes there faults instead of changing the code for the runs
    # after it (glitch_sweep.py).
    code = any(fl & 1 and a < hi and a + n > lo for a, n, _, fl in segs)
    uc.mem_map(lo, hi - lo, UC_PROT_READ | UC_PROT_EXEC if code else UC_PROT_ALL)
for a, n, data, _ in segs:
    uc.mem_write(a + len(data), bytes(n - len(data)))
for a, n, data, _ in segs:
    uc.mem_write(a, data)
uc.mem_map(HARN, HARN_SIZE, UC_PROT_ALL)
for page in (0x520C0000, 0x420C0000, 0x56020000, 0x46020000):  # HASH, RCC (S, NS)
    uc.mmio_map(page, 0x1000, mmio_read, page, mmio_write, page)
uc.hook_add(UC_HOOK_MEM_UNMAPPED, lambda *a: False)
stub_ranges = []
for fn, stub in PATCHES.items():
    code = (stubs_dir / f"{stub}.bin").read_bytes()
    assert len(code) <= sizes[fn], f"{stub} larger than {fn}"
    uc.mem_write(syms[fn], code)
    stub_ranges.append((syms[fn], syms[fn] + sizes[fn]))


def u8(a):
    return uc.mem_read(a, 1)[0]


def u16(a):
    return struct.unpack("<H", uc.mem_read(a, 2))[0]


def u32(a):
    return struct.unpack("<I", uc.mem_read(a, 4))[0]


def w32(a, v):
    uc.mem_write(a, struct.pack("<I", v & 0xFFFFFFFF))


def call(fn, *a):
    """The function's return value; None if it did not return (a fault, a
    loop past the limit)."""
    for i, v in enumerate(a[4:]):
        w32(SP0 + 4 * i, v)
    for reg, v in zip(
        (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3),
        list(a[:4]) + [0] * 4,
    ):
        uc.reg_write(reg, v)
    uc.reg_write(UC_ARM_REG_SP, SP0)
    uc.reg_write(UC_ARM_REG_LR, TRAP | 1)
    try:
        uc.emu_start(fn | 1, TRAP, count=MAX)
    except UcError:
        return None
    return uc.reg_read(UC_ARM_REG_R0) if uc.reg_read(UC_ARM_REG_PC) == TRAP else None


# --- the signature up to the first pass's step of the unit -------------------
S = syms.get("slh_session_room", syms.get("g_session"))
assert S, "no g_session or slh_session_room in the ELF"
P = syms["slh_params_128s"]
uc.mem_write(KEY, bytes((i * 11 + 3) & 0xFF for i in range(64)))
uc.mem_write(MSG, b"SLH fault simulation message 32.")
uc.mem_write(OPTR, bytes(range(16)))
uc.mem_write(CTL, struct.pack("<6I", NONE, 0xA5, 0, 0, 0x12345678, 0))
ok = call(
    syms["slh_sign_begin"],
    S,
    P,
    syms["slh_hash_sha2_hw_reseed"],
    KEY,
    MSG,
    32,
    OPTR,
    0,
    SIG,
    2,
)
assert ok is not None and ok & 0xFF == 1, "slh_sign_begin refused"
n, d, k, a_ = (u8(P + PARAMS_OFF[f]) for f in ("n", "d", "k", "a"))
pass_steps = u16(S + OFF["pass_steps"])
U = k + LAYER  # the unit, by its place in a pass
STEP = syms["slh_sign_step"]
ram = page_ranges([(a, n_) for a, n_, _, fl in segs if fl & 2 and not fl & 1])


def state():
    # The whole CPU state too (mode, masks, FPU): a derailed run can change
    # any of it.
    return (
        [bytes(uc.mem_read(lo, hi - lo)) for lo, hi in ram],
        bytes(uc.mem_read(HARN, HARN_SIZE)),
        uc.context_save(),
    )


def restore(st):
    for (lo, _), blob in zip(ram, st[0]):
        uc.mem_write(lo, blob)
    uc.mem_write(HARN, st[1])
    uc.context_restore(st[2])


def step_no():
    return u16(S + OFF["step"])


while step_no() < U:
    assert call(STEP, S) == 1
pass1 = state()


def is_call(a):
    """The size of the call instruction at a (bl, blx <reg>), else 0."""
    hw1 = u16(a)
    if (hw1 & 0xF800) == 0xF000 and (u16(a + 2) & 0xD000) == 0xD000:
        return 4
    return 2 if (hw1 & 0xFF87) == 0x4780 else 0


def target(a):
    hw1, hw2 = u16(a), u16(a + 2)
    if (hw1 & 0xF800) != 0xF000:
        return "(register)"
    s_ = (hw1 >> 10) & 1
    i1, i2 = 1 ^ ((hw2 >> 13) & 1) ^ s_, 1 ^ ((hw2 >> 11) & 1) ^ s_
    imm = (
        (s_ << 24)
        | (i1 << 23)
        | (i2 << 22)
        | ((hw1 & 0x3FF) << 12)
        | ((hw2 & 0x7FF) << 1)
    )
    if imm & (1 << 24):
        imm -= 1 << 25
    return func_of((a + 4 + imm) & ~1)


def trace_calls():
    """The calls the next step executes outside the stubs: {pc: count}."""
    seen = {}
    ins = [0]

    def hook(uc_, a, size, _):
        ins[0] += 1
        if any(lo <= a < hi for lo, hi in stub_ranges):
            return
        if is_call(a):
            seen[a] = seen.get(a, 0) + 1

    h = uc.hook_add(UC_HOOK_CODE, hook)
    uc.ctl_flush_tb()  # as run_step
    r = call(STEP, S)
    uc.hook_del(h)
    if "--debug" in sys.argv:
        print(f"  traced {ins[0]} instructions, {len(seen)} call sites:")
        for pc, cnt in sorted(seen.items()):
            print(f"    {name((pc, 1))} x{cnt}")
    return seen, r


class Skip:
    """The n-th execution of the call at pc does not happen."""

    def __init__(self, pc, nth):
        self.pc, self.nth, self.size, self.count = pc, nth, is_call(pc), 0

    def hook(self, uc_, a, size, _):
        self.count += 1
        if self.count == self.nth:
            uc_.reg_write(UC_ARM_REG_PC, (a + self.size) | 1)


def run_step(skips):
    hooks = []
    for pc, nth in skips:
        sk = Skip(pc, nth)
        hooks.append(uc.hook_add(UC_HOOK_CODE, sk.hook, begin=pc, end=pc))
    # Unicorn keeps translated blocks between runs, and a block translated
    # before a hook was added does not call it: drop them, or the skip is
    # silently not made (glitch_sweep.py).
    uc.ctl_flush_tb()
    r = call(STEP, S)
    for h in hooks:
        uc.hook_del(h)
    return r


def points(seen):
    """Each call at its first and at its last execution in the step."""
    out = []
    for pc, cnt in sorted(seen.items()):
        out.append((pc, 1))
        if cnt > 1:
            out.append((pc, cnt))
    return out


def name(pt):
    pc, nth = pt
    return f"{func_of(pc)}+0x{pc - syms.get(func_of(pc), pc):x} -> {target(pc)}" + (
        f" #{nth}" if nth > 1 else ""
    )


# The calls of the first pass's step.
seen1, r = trace_calls()
assert r == 1, "the first pass's step of the unit failed"
P1 = points(seen1)
# The second pass's step: clean (the release path) and with the unit
# corrupted (the refusal path).
while step_no() < pass_steps + U:
    assert call(STEP, S) == 1
pass2 = state()
place = u32(S + OFF["off"])  # a layer's unit goes where the signature ends
seen2, r = trace_calls()
assert r == 1
unit_len = u32(S + OFF["off"]) - place
sig_clean = bytes(uc.mem_read(SIG, SIG_LEN))
restore(pass2)
w32(CTL, U)
seen2f, rf = trace_calls()
for pc, cnt in seen2f.items():
    seen2[pc] = max(seen2.get(pc, 0), cnt)
P2 = points(seen2)
sig_fault = bytes(uc.mem_read(SIG, SIG_LEN))
restore(pass2)
# The unit's bytes as the stub makes them (stubs.c): clean, and corrupted.
C = bytes(((i * 7 + U * 31 + 1) & 0xFF) for i in range(unit_len))
F = bytes(b ^ 0xA5 for b in C)
assert unit_len > 64 and sig_clean[place : place + unit_len] == C, (
    "the clean second pass did not release the unit"
)
assert sig_fault[place : place + 32] != F[:32], (
    "baseline: the corrupted unit left with no skip at all"
)
print(
    f"{elf_path.name}: 128s, layer {LAYER} (unit {U}, {unit_len} B at {place}); steps {U} and {pass_steps + U}; "
    f"{len(P1)} call points in pass 1, {len(P2)} in pass 2; up to {K} skips"
    f"{' (unit_digest as in the image)' if REAL else ''}"
)
print(
    f"baseline: clean released; corrupted refused (step returned {rf if rf is None else hex(rf)})"
)


def leaked():
    got = bytes(uc.mem_read(SIG + place, unit_len))
    return sum(got[i : i + 32] == F[i : i + 32] for i in range(0, unit_len - 31, 32)), (
        unit_len - 31 + 31
    ) // 32


# --- every subset of up to K skips, across the two steps -----------------------
t0 = time.time()
runs = 0
leaks = []
for na in range(0, K + 1):
    for A in itertools.combinations(P1, na):
        restore(pass1)
        if A:
            if run_step(A) != 1:
                continue  # refused or lost in the first pass: nothing is released later
            ok_ = True
            while step_no() < pass_steps + U:
                if call(STEP, S) != 1:
                    ok_ = False
                    break
            if not ok_ or step_no() != pass_steps + U:
                continue
            base = state()
        else:
            base = pass2
        for nb in range(0, K - na + 1):
            for B in itertools.combinations(P2, nb):
                restore(base)
                w32(CTL, U)  # the data fault: the unit corrupted in the second pass
                r = run_step(B)
                runs += 1
                blocks, of = leaked()
                if blocks:
                    leaks.append(
                        dict(
                            pass1=[name(x) for x in A],
                            pass2=[name(x) for x in B],
                            skips=na + nb,
                            blocks=blocks,
                            of=of,
                            ret=None if r is None else r & 0xFFFFFFFF,
                        )
                    )
print(f"{runs} runs in {time.time() - t0:.0f} s; {len(leaks)} subsets leak")
by = {}
for lk in leaks:
    by.setdefault(lk["skips"], []).append(lk)
for nsk in sorted(by):
    print(f"  with {nsk} skipped call(s): {len(by[nsk])}")
    for lk in by[nsk][:12]:
        print(
            f"    pass 1 {lk['pass1'] or '-'}; pass 2 {lk['pass2'] or '-'}: {lk['blocks']}/{lk['of']} blocks, "
            f"step returned {lk['ret']}"
        )
if JSON:
    pathlib.Path(JSON).write_text(
        json.dumps(
            dict(
                elf=str(elf_path),
                layer=LAYER,
                k=K,
                real=bool(REAL),
                runs=runs,
                points=[len(P1), len(P2)],
                leaks=leaks,
            ),
            indent=1,
        )
    )
sys.exit(1 if leaks else 0)
