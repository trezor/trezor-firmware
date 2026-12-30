#!/usr/bin/env python3
"""Skipped calls over a whole redundant signature, exhaustive (layer 1 of
the fault tests: README.md).

The other campaigns start from a snapshot of the second pass with the first
pass intact, and fault one step. A check that compares what two computations
left behind can also be defeated by not running them: three skipped calls,
one of them in the first pass, made every digest of a unit zero and the
faulty unit left (docs/core/misc/slh-countermeasures/recomputation.md,
Digests that cannot be skipped). No single-step campaign can see that. This one can:

  the fault     the unit of layer J is corrupted in the second pass (the
                attacker's data fault, as everywhere), and
  the skips     up to K calls do not happen: a `bl`/`blx` the step of that
                unit executes, in the first pass or in the second, at its
                first or its last execution in the step. Every subset of up
                to K of them, across both passes.
  the property  the corrupted unit's bytes are not in the caller's
                signature buffer when the second pass's step returns.

It runs the image's own code in Unicorn from the signature's begin on, with
the stubs of the other campaigns (build_stubs.py): the calls stay, what they
compute is cheap.
  the C signer     slh_sign_begin, slh_sign_step; unit, unit_digest,
                   hmac_sha256 and rng_fill_buffer stubbed. --real-digest
                   keeps the image's unit_digest, so the calls inside it
                   (the hash's init, updates and final) are skipped too.
  --rust           the Rust signer's glue (slh_rust_sign_begin, _step);
                   SignSession::unit, sha256_Transform and rng_fill_buffer
                   stubbed (build_stubs.py --rust): its digests and HMAC run
                   as in the image, over the stubbed compression.

--not-in REGEX leaves out the calls made from functions whose name matches
(the hash library's own, say: a three-skip run over every call of the Rust
signer's step takes hours).

--partial N corrupts only the unit's first N bytes (60: the first block the
hash compresses after the 4-byte index; with --real-digest, skipping that
block's compression in every digest is then among the subsets).

--max-seconds N ends the run after N seconds; it then says how many subsets
it tried of how many (the larger subsets come last).

usage: call_skips.py <secmon.elf|kernel.elf> <stubs_dir> [--rust] [--layer J]
                     [--k K] [--real-digest] [--not-in REGEX]
                     [--max-seconds N] [--json out.json] [--debug]
Exits 1 if a subset leaks, 3 if the time limit stopped it before every subset
was tried (no verdict), else 0.
"""

import hashlib
import itertools
import json
import math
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
REAL = bool(opt("--real-digest", False, flag=True))
RUST = bool(opt("--rust", False, flag=True))
DEBUG = bool(opt("--debug", False, flag=True))
NOT_IN = opt("--not-in")
MAX_SECONDS = float(opt("--max-seconds", 0))
PARTIAL = int(opt("--partial", 0))
JSON = opt("--json")
elf_path, stubs_dir = (pathlib.Path(a).resolve() for a in args[:2])

HARN, HARN_SIZE = 0x60000000, 0x40000
SIG = HARN  # the caller's signature buffer (7856 B for 128s)
SIG_LEN = 7856
KEY = HARN + 0x4000
MSG = HARN + 0x4100
MSG_LEN = 32
OPTR = HARN + 0x4200
CTL = HARN + 0x20000  # harness_ctl (stubs.c, rust_stubs.c)
SP0 = HARN + 0x30000 - 0x100
TRAP = HARN + 0x3F000
NONE = 0xFFFFFFFF
MAX = 50_000_000

elf = ELFFile(open(elf_path, "rb"))
symtab = elf.get_section_by_name(".symtab")
assert symtab is not None, "no symbol table"
syms, sizes, funcs = {}, {}, []
for s in symtab.iter_symbols():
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


def sym_like(pattern):
    """The one symbol whose (mangled) name matches pattern."""
    found = [n for n in syms if re.search(pattern, n)]
    if len(found) != 1:
        sys.exit(f"{pattern}: {len(found)} symbols ({found[:4]})")
    return found[0]


def c_layout(typedef):
    """A typedef'd struct's member offsets, from slh_signer.c's DWARF."""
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


# sha256_stub's SHA-256 in Python (the Rust signer's keystream here).
_IV = [0x6A09E667, 0xBB67AE85, 0x3C6EF372, 0xA54FF53A, 0x510E527F, 0x9B05688C, 0x1F83D9AB, 0x5BE0CD19]


def _compress_stub(st, block):  # sha256_Transform's stub (stubs.c)
    h = 0x811C9DC5
    for w in list(st) + list(struct.unpack(">16I", block)):
        for b in range(4):
            h = ((h ^ ((w >> (8 * b)) & 0xFF)) * 0x01000193) & 0xFFFFFFFF
    out = []
    for j in range(8):
        h = ((h ^ j) * 0x01000193) & 0xFFFFFFFF
        out.append(h)
    return out


def sha256_stubbed(data):
    st = list(_IV)
    m = data + b"\x80" + bytes((55 - len(data)) % 64) + struct.pack(">Q", 8 * len(data))
    for i in range(0, len(m), 64):
        st = _compress_stub(st, m[i:i + 64])
    return b"".join(struct.pack(">I", w) for w in st)


def rust_layouts():
    """Member offsets of the Rust structs the harness reads (prephase_rust.py)."""
    want = {
        "sess": (lambda n: n.startswith("SignSession<"), {"p", "d"}),
        "data": (
            lambda n: n == "SessionData",
            {"a", "step", "pass_steps", "fors_perm", "unit_buf", "off"},
        ),
        "pass": (lambda n: n == "Pass", {"unit", "fors_done"}),
        "state": (lambda n: n == "State", {"faults", "pending", "counted"}),
        "params": (
            lambda n: n == "Params",
            {"n", "d", "k", "a", "height", "wots", "wotsc_sum"},
        ),
        "wots": (lambda n: n == "WotsParams", {"len"}),
        "key": (lambda n: n == "Key", {"sk_seed", "pk_root", "set_digest"}),
    }
    out = {}
    for cu in elf.get_dwarf_info().iter_CUs():
        for die in cu.iter_DIEs():
            if die.tag != "DW_TAG_structure_type" or "DW_AT_name" not in die.attributes:
                continue
            name = die.attributes["DW_AT_name"].value.decode()
            for key, (test, members) in want.items():
                if key in out or not test(name):
                    continue
                off = {
                    m.attributes["DW_AT_name"].value.decode(): m.attributes[
                        "DW_AT_data_member_location"
                    ].value
                    for m in die.iter_children()
                    if m.tag == "DW_TAG_member"
                    and "DW_AT_data_member_location" in m.attributes
                }
                if members <= off.keys():
                    off["__size"] = die.attributes["DW_AT_byte_size"].value
                    out[key] = off
        if len(out) == len(want):
            return out
    sys.exit(f"DWARF: no {sorted(want.keys() - out.keys())}")


if RUST:
    UNIT = sym_like(r"11SignSession.*E4unit")  # SignSession::unit (v0 mangling)
    PATCHES = {
        UNIT: "unit_stub",
        "sha256_Transform": "sha256_stub",
        "rng_fill_buffer": "rng_fill_stub",
    }
else:
    UNIT = ""
    PATCHES = {
        "unit.constprop.0": "unit_stub",
        "rng_fill_buffer": "rng_fill_stub",
        "hmac_sha256": "hmac_stub",
    }
    if not REAL:
        PATCHES["unit_digest.constprop.0"] = "digest_stub"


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


# Rust names demangled, by the toolchain's nm (ARM_TOOLCHAIN as build_stubs.py).
_NM = (os.environ.get("ARM_TOOLCHAIN") or "") + "arm-none-eabi-nm"
DEMANGLED = {}
if shutil.which(_NM):
    for line in subprocess.run(
        [_NM, "-C", "--defined-only", str(elf_path)], capture_output=True, text=True
    ).stdout.splitlines():
        parts = line.split(" ", 2)
        if len(parts) == 3 and parts[1] in "tTwW":
            DEMANGLED.setdefault(int(parts[0], 16) & ~1, parts[2])


def short(name):
    """A symbol's name; a Rust one demangled, without its generic arguments
    and all but its last two path items."""
    if not name.startswith("_R"):
        return name
    full = DEMANGLED.get(syms.get(name, -1), name)
    while True:
        cut = re.sub(r"<[^<>]*>", "", full)
        if cut == full:
            break
        full = cut
    return "::".join(x for x in full.split("::") if x)[-60:] if full else name[:40]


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


def mmio_read(uc_, off, size, base):
    if base in (0x520C0000, 0x420C0000) and off == 0x424:
        return 0x3  # HASH_SR: DINIS | DCIS, never BUSY
    return mmio.get(base + off, 0)


def mmio_write(uc_, off, size, value, base):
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
# HASH, RCC, RAMCFG (S, NS), the NVIC (the memory window disables RAMCFG's
# vector)
for page in (0x520C0000, 0x420C0000, 0x56020000, 0x46020000, 0x50026000, 0x40026000,
             0xE000E000):
    uc.mmio_map(page, 0x1000, mmio_read, page, mmio_write, page)
uc.hook_add(UC_HOOK_MEM_UNMAPPED, lambda *_a: False)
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


def s32(v):
    return v - (1 << 32) if v & 0x80000000 else v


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


# --- the signature's begin: the session, the unit's steps -----------------------
uc.mem_write(KEY, bytes((i * 11 + 3) & 0xFF for i in range(64)))
uc.mem_write(MSG, b"SLH fault simulation message 32.")
if RUST:
    L = rust_layouts()
    SO = {m: L["sess"]["d"] + v for m, v in L["data"].items() if m != "__size"}
    STATE = syms[sym_like(r"slh_rust_single4PLAT$")]
    SET_OF, BEGIN, R_STEP = (
        syms[f"slh_rust_{f}"] for f in ("set_of", "sign_begin", "sign_step")
    )
    sess = [0]

    def at_unit(uc_, addr, size, _):  # the session's address: unit's self
        if sess[0] == 0:
            sess[0] = uc_.reg_read(UC_ARM_REG_R0)

    uc.hook_add(UC_HOOK_CODE, at_unit, begin=syms[UNIT], end=syms[UNIT])
    # harness_ctl (rust_stubs.c); k, units and len[] below.
    ctl = [
        NONE,
        0xA5,
        0,
        0,
        0x12345678,
        0,
        SO["a"] + L["pass"]["unit"],
        SO["a"] + L["pass"]["fors_done"],
        SO["fors_perm"],
        SO["step"],
        SO["pass_steps"],
        SO["unit_buf"],
        # the unit buffer's extent: up to the next member (others may
        # follow it, in the order Rust chose), or the struct's end
        min([v for m, v in L["data"].items() if v > L["data"]["unit_buf"] and m != "__size"]
            + [L["data"]["__size"]]) - L["data"]["unit_buf"],
        0,
        0,
    ]
    uc.mem_write(CTL, struct.pack(f"<{len(ctl)}I", *ctl))
    SET = call(SET_OF, 8, 0)  # SLH_SECURE_RUST_SHA2, 128s
    assert SET, "slh_rust_set_of: no SHA2-128s set (a software SHA-2 build)"
    # The key bound to its set, as keygen leaves it (hardening.md H24),
    # under the stubbed SHA-256 begin computes the digest with: the key holds
    # the stubbed digest, and the image's admissible entry for 128s (the
    # real digest's 32 bytes) is replaced by it in this emulation
    # (prephase_rust.py the same).
    SET_ENC = (b"SLH set v1" + bytes([16, 7]) + bytes([9] * 7) + bytes([9] * 7)
               + bytes([35, 16, 0, 0, 0]) + bytes([0, 0, 0, 14, 12, 0, 0]))
    REAL_DG = hashlib.sha256(SET_ENC).digest()
    STUB_DG = sha256_stubbed(SET_ENC)
    patched = 0
    for a_, n_, data_, _ in segs:
        at = data_.find(REAL_DG)
        while at >= 0:
            uc.mem_write(a_ + at, STUB_DG)
            patched += 1
            at = data_.find(REAL_DG, at + 1)
    assert patched, "the image holds no admissible entry for 128s"
    # The commitment to the set and the backend's family (SHA-2), under the
    # stub too (hardening.md H33).
    uc.mem_write(KEY + L["key"]["set_digest"],
                 sha256_stubbed(b"SLH key v1" + STUB_DG + struct.pack(">I", 0x53A2C001)))

    def begin():
        r = call(BEGIN, SET, KEY, MSG, MSG_LEN, 0, 0, SIG, SIG_LEN, 2)
        assert r is not None and s32(r) > 0, "slh_rust_sign_begin refused"

    def step():
        r = call(R_STEP, MSG, MSG_LEN, 0, 0, SIG, SIG_LEN)
        return None if r is None else s32(r) > 0

    # The session's address is known once unit() runs: a first step, refused
    # with the stub's table empty, then the platform's state back and a new
    # begin (prephase_rust.py).
    begin()
    state0 = bytes(uc.mem_read(STATE, L["state"]["__size"]))
    step()
    assert sess[0], "the first step did not reach unit()"
    uc.mem_write(STATE, state0)
    S = sess[0]
    P = u32(S + L["sess"]["p"])
    po = L["params"]
    n, d, k, a_ = (u8(P + po[f]) for f in ("n", "d", "k", "a"))
    wots_len = u8(P + po["wots"] + L["wots"]["len"])
    wotsc = u16(P + po["wotsc_sum"]) != 0
    lens = [(a_ + 1) * n] * k + [
        (wots_len + u8(P + po["height"] + j)) * n + (4 if wotsc else 0)
        for j in range(d)
    ]
    assert n + sum(lens) == SIG_LEN
    w32(CTL + 52, k)
    w32(CTL + 56, k + d)
    uc.mem_write(CTL + 60, struct.pack(f"<{len(lens)}I", *lens))
    w32(CTL + 60 + 4 * 32, PARTIAL)  # harness_ctl.fault_len
    w32(CTL + 20, 0)
    begin()
    OFF_STEP, OFF_PASS, OFF_OFF = SO["step"], SO["pass_steps"], SO["off"]
else:
    OFF = c_layout("slh_sign_session")
    PARAMS_OFF = c_layout("slh_params")
    # The dispatcher's session: its own, or with the Rust signer in the image
    # the room the two share.
    S = syms.get("slh_session_room", syms.get("g_session"))
    assert S, "no g_session or slh_session_room in the ELF"
    P = syms["slh_params_128s"]
    uc.mem_write(OPTR, bytes(range(16)))
    uc.mem_write(CTL, struct.pack("<7I", NONE, 0xA5, 0, 0, 0x12345678, 0, PARTIAL))
    # The key bound to its set, as keygen leaves it (hardening.md H24): the
    # signer's own slh_key_bind (SHA-256 is not stubbed in the C campaign).
    assert (call(syms["slh_key_bind"], P, syms["slh_hash_sha2_hw_reseed"], KEY) or 0) & 0xFF == 1, \
        "slh_key_bind refused"
    r0 = call(
        syms["slh_sign_begin"],
        S,
        P,
        syms["slh_hash_sha2_hw_reseed"],
        KEY,
        MSG,
        MSG_LEN,
        OPTR,
        0,
        SIG,
        2,
    )
    assert r0 is not None and r0 & 0xFF == 1, "slh_sign_begin refused"
    n, d, k, a_ = (u8(P + PARAMS_OFF[f]) for f in ("n", "d", "k", "a"))
    C_STEP = syms["slh_sign_step"]

    def step():
        r = call(C_STEP, S)
        return None if r is None else r == 1

    OFF_STEP, OFF_PASS, OFF_OFF = OFF["step"], OFF["pass_steps"], OFF["off"]

pass_steps = u16(S + OFF_PASS)
U = k + LAYER  # the unit, by its place in a pass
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
    return u16(S + OFF_STEP)


while step_no() < U:
    assert step()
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
    return short(func_of((a + 4 + imm) & ~1))


def name(pt):
    pc, nth = pt
    f = func_of(pc)
    return f"{short(f)}+0x{pc - syms.get(f, pc):x} -> {target(pc)}" + (
        f" #{nth}" if nth > 1 else ""
    )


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
    r = step()
    uc.hook_del(h)
    if DEBUG:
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
    r = step()
    for h in hooks:
        uc.hook_del(h)
    return r


def points(seen):
    """Each call at its first and at its last execution in the step."""
    out = []
    for pc, cnt in sorted(seen.items()):
        if isinstance(NOT_IN, str) and re.search(NOT_IN, short(func_of(pc))):
            continue
        out.append((pc, 1))
        if cnt > 1:
            out.append((pc, cnt))
    return out


# The calls of the first pass's step.
seen1, r = trace_calls()
assert r, "the first pass's step of the unit failed"
P1 = points(seen1)
# The second pass's step: clean (the release path) and with the unit
# corrupted (the refusal path).
while step_no() < pass_steps + U:
    assert step()
pass2 = state()
place = u32(S + OFF_OFF)  # a layer's unit goes where the signature ends
seen2, r = trace_calls()
assert r
unit_len = u32(S + OFF_OFF) - place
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
F = bytes(b ^ (0xA5 if PARTIAL == 0 or i < PARTIAL else 0) for i, b in enumerate(C))
# A masked release (the C's SLH_MASK_OUTPUT) writes the unit XORed with the
# session's keystream, SHA-256(K_m || block) by offset: compared masked.
MASK_OFF = SO.get("mask_key") if RUST else OFF.get("mask_key")
if MASK_OFF is not None:
    mkey = bytes(uc.mem_read(S + MASK_OFF, 32))
    # The Rust signer's SHA-256 runs on sha256_stub here (PATCHES): its model.
    ks_block = sha256_stubbed if RUST else (lambda d: hashlib.sha256(d).digest())
    ks = b"".join(ks_block(mkey + struct.pack(">I", blk))
                  for blk in range(place // 32, (place + unit_len + 31) // 32 + 1))
    ks = ks[place % 32:place % 32 + unit_len]
    C = bytes(x ^ k for x, k in zip(C, ks))
    F = bytes(x ^ k for x, k in zip(F, ks))
assert unit_len > 64 and sig_clean[place : place + unit_len] == C, (
    "the clean second pass did not release the unit"
)
assert sig_fault[place : place + 32] != F[:32], (
    "baseline: the corrupted unit left with no skip at all"
)
print(
    f"{elf_path.name}, the {'Rust' if RUST else 'C'} signer: 128s, layer {LAYER} "
    f"(unit {U}, {unit_len} B at {place}); steps {U} and {pass_steps + U}; "
    f"{len(P1)} call points in pass 1, {len(P2)} in pass 2; up to {K} skips"
    f"{' (unit_digest as in the image)' if REAL else ''}"
    f"{f'; no calls from {NOT_IN}' if isinstance(NOT_IN, str) else ''}"
    f"{f'; the first {PARTIAL} bytes corrupted' if PARTIAL else ''}"
)
print(f"baseline: clean released; corrupted refused (the step: {rf})")


def leaked():
    got = bytes(uc.mem_read(SIG + place, unit_len))
    if PARTIAL:
        # The corrupted bytes as they were corrupted.
        return int(got[:PARTIAL] == F[:PARTIAL]), 1
    return sum(
        got[i : i + 32] == F[i : i + 32] for i in range(0, unit_len - 31, 32)
    ), unit_len // 32


# --- every subset of up to K skips, across the two steps -----------------------
# The smaller subsets first: a run the time limit ends has tried all of them.
t0 = time.time()
runs = 0
leaks = []
planned = sum(
    math.comb(len(P1), na) * math.comb(len(P2), nb)
    for na in range(K + 1)
    for nb in range(K + 1 - na)
)
stopped = None


def after_pass1(A):
    """The state before the second pass's step, the calls A of the first
    pass's step skipped; None if the signature ended on the way (refused or
    lost: nothing leaves later)."""
    if not A:
        return pass2
    restore(pass1)
    if not run_step(A):
        return None
    while step_no() < pass_steps + U:
        if not step():
            return None
    return state() if step_no() == pass_steps + U else None


for total in range(K + 1):
    for na in range(total + 1):
        for A in itertools.combinations(P1, na):
            if stopped is not None:
                break
            base = after_pass1(A)
            if base is None:
                continue
            for B in itertools.combinations(P2, total - na):
                if MAX_SECONDS and time.time() - t0 > MAX_SECONDS:
                    stopped = total
                    break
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
                            skips=total,
                            blocks=blocks,
                            of=of,
                            step=r,
                        )
                    )
if stopped is not None:
    print(
        f"stopped at the time limit ({MAX_SECONDS:.0f} s) among the subsets of {stopped} "
        f"skips: every smaller subset was tried; {runs} runs of at most {planned}"
    )
print(f"{runs} runs in {time.time() - t0:.0f} s; {len(leaks)} subsets leak")
by = {}
for lk in leaks:
    by.setdefault(lk["skips"], []).append(lk)
for nsk in sorted(by):
    print(f"  with {nsk} skipped call(s): {len(by[nsk])}")
    for lk in by[nsk][:12]:
        print(
            f"    pass 1 {lk['pass1'] or '-'}; pass 2 {lk['pass2'] or '-'}: "
            f"{lk['blocks']}/{lk['of']} blocks, the step: {lk['step']}"
        )
if isinstance(JSON, str):
    pathlib.Path(JSON).write_text(
        json.dumps(
            dict(
                elf=str(elf_path),
                signer="rust" if RUST else "c",
                layer=LAYER,
                k=K,
                real=REAL,
                runs=runs,
                planned=planned,
                stopped_among=stopped,
                points=[len(P1), len(P2)],
                leaks=leaks,
            ),
            indent=1,
        )
    )
# 1: a leak; 3: stopped at the time limit with none found (no verdict).
sys.exit(1 if leaks else 3 if stopped is not None else 0)
