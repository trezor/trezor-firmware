#!/usr/bin/env python3
"""Snapshot of T3W1 secmon just before a pass-2 signing step of the Rust
signer (rust/trezor-slh through sec/src/slh_rust.rs), plus baselines and
simulator configs: prephase.py's counterpart for the Rust signer.

The image is built with SLH_HASH_SHA2_HW=0 SLH_RUST_EXTERN=1, so the Rust
signer's SHA-256, HMAC and RNG go through C functions (slh_rust_prims.c,
rng_fill_buffer); those and trezor_slh::steps::unit (inline(never)) are
patched with rust_stubs.c. Runs the glue's real entry points (SLH_RUST_VT's
sign_begin and sign_step, FIPS 205 SHA2-128s, a step per unit, redundant) in
Unicorn, stops before the step that releases pass-2 FORS unit J, and dumps
RAM. The Rust layouts (the session, its pass, the platform state, the
parameters) come from the ELF's DWARF. Then checks three baselines from
that snapshot:
  clean     the unit as pass 1 computed it: released, plain bytes in sig
  fault     pass 2 corrupted (the attacker's data fault): refused, counted,
            nothing of it in sig
  positive  pass 1's digest set to the corrupted bytes too: released, the
            corrupted bytes in sig (proves the leak oracle can fire)
and writes simulator configs for the properties leak, silent and trap (the
step ran into a udf: a Rust bounds check or abort).

--final: the last step instead (prephase.py --final's counterpart): the
passes agree and verify_word rejects (patched to return 0); the property is
the release token set anyway (checked_w == CHECKED_W); the positive control
patches verify_word to return the complement of PK.root's fold (what a
signature that verifies gives).

usage: prephase_rust.py <secmon.elf> <stubs_dir> <out_dir> [J] [--final]
"""
import hashlib
import json
import os
import pathlib
import re
import shutil
import struct
import subprocess
import sys

from elftools.elf.elffile import ELFFile
from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_HOOK_MEM_UNMAPPED, UC_MODE_MCLASS, UC_MODE_THUMB, UC_PROT_ALL, Uc
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_SP

FINAL = "--final" in sys.argv
ARGV = [a for a in sys.argv[1:] if a != "--final"]
elf_path, stubs_dir, out_dir = (pathlib.Path(a).resolve() for a in ARGV[:3])
J = int(ARGV[3]) if len(ARGV) > 3 else 3
CHECKED_W = 0xC35AA53C  # steps.rs: the release token
out_dir.mkdir(parents=True, exist_ok=True)
TOOLCHAIN = os.environ.get("ARM_TOOLCHAIN") or str(pathlib.Path(shutil.which("arm-none-eabi-gcc") or "").parent) + "/"

HARN, HARN_SIZE = 0x60000000, 0x40000
SIG = HARN                  # caller's signature buffer (7856 B for 128s)
KEY = HARN + 0x4000         # the packed key, 64 B
MSG = HARN + 0x4100         # message, 32 B
CTL = HARN + 0x20000        # harness_ctl (rust_stubs.c)
STACK_TOP = HARN + 0x30000
SP0 = STACK_TOP - 0x100
TRAP = HARN + 0x3F000       # return address for Python-driven calls
NONE = 0xFFFFFFFF
VARIANT, PARAMS, STEPS = 8, 0, 2  # SLH_SECURE_RUST_SHA2, 128s, SLH_STEPS_REDUNDANT
MSG_LEN = 32

elf = ELFFile(open(elf_path, "rb"))
syms, sizes = {}, {}
for s in elf.get_section_by_name(".symtab").iter_symbols():
    if s.name and s["st_info"]["type"] in ("STT_FUNC", "STT_OBJECT"):
        v = s["st_value"] & ~1 if s["st_info"]["type"] == "STT_FUNC" else s["st_value"]
        syms.setdefault(s.name, v)
        sizes.setdefault(s.name, s["st_size"])


def sym_like(pattern):
    """The one symbol whose (mangled) name matches pattern."""
    found = [n for n in syms if re.search(pattern, n)]
    if len(found) != 1:
        sys.exit(f"{pattern}: {len(found)} symbols ({found[:4]}); a single-instance build expected")
    return found[0]


UNIT = sym_like(r"11SignSession.*E4unit")  # SignSession::unit (v0 mangling)
STATE = syms[sym_like(r"slh_rust_single4PLAT$")]  # Plat(State): the State
PATCHES = {  # signer-world function -> stub
    UNIT: "unit_stub",
    "sha256_Transform": "sha256_stub",  # under SHA-256 and HMAC-SHA-256
    "rng_fill_buffer": "rng_fill_stub",
}


def thumb_mov32(rd, value):
    """movw rd, #lo; movt rd, #hi."""
    def mov(top, imm16):  # MOVW (top 0) / MOVT (top 1), T3 encoding
        i, imm4, imm3, imm8 = imm16 >> 11 & 1, imm16 >> 12, imm16 >> 8 & 7, imm16 & 0xFF
        return struct.pack("<HH", 0xF240 | top << 7 | i << 10 | imm4, imm3 << 12 | rd << 8 | imm8)
    return mov(0, value & 0xFFFF) + mov(1, value >> 16)


def thumb_return(value):
    """movw r0, #lo; movt r0, #hi; bx lr: a stub returning value."""
    return thumb_mov32(0, value) + struct.pack("<H", 0x4770)


def thumb_store_return(value, addr):
    """value into r0 and into the word at addr (str r0, [r1]), returned: the
    final step's verify_word, which stores its fold in the session (vfold,
    hardening.md H19) before it returns it."""
    return thumb_mov32(0, value) + thumb_mov32(1, addr) + struct.pack("<HH", 0x6008, 0x4770)


if FINAL:
    # The final step: verify_word (inline(never)) rejects, without the
    # verification's thousands of hashes. An image without the final
    # verification has no final step to attack.
    if not any(re.search(r"11verify_word", n_) for n_ in syms):
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "none").write_text("no final verification in this image\n")
        print("no final verification in this image: no final step campaign")
        sys.exit(0)
    VW = sym_like(r"11verify_word")
    (stubs_dir / "rust_reject.bin").write_bytes(thumb_return(0))
    PATCHES[VW] = "rust_reject"


def array_dims(member):
    """An array member's dimensions, outermost first ([] for no array)."""
    dims, t = [], member.get_DIE_from_attribute("DW_AT_type")
    while t.tag == "DW_TAG_array_type":
        for c in t.iter_children():
            if c.tag == "DW_TAG_subrange_type":
                a = c.attributes
                dims.append(a["DW_AT_count"].value if "DW_AT_count" in a else a["DW_AT_upper_bound"].value + 1)
        t = t.get_DIE_from_attribute("DW_AT_type")
    return dims


DIMS = {}


def set_digest(name):
    """The admissible digest of set `name` (slh_params.c's DIGEST_<NAME>, as
    slh_params_digest computes it): the key's set_digest, which begin checks
    (hardening.md H24)."""
    src = (pathlib.Path(__file__).resolve().parents[2] / "slh_params.c").read_text()
    m = re.search(r"#define DIGEST_" + re.escape(name.upper()) + r" \\\n((?:  .*\n){4})", src)
    assert m, f"no DIGEST_{name.upper()} in slh_params.c"
    vals = re.findall(r"0x([0-9a-f]{2})", m.group(1))
    assert len(vals) == 32, f"DIGEST_{name.upper()}: {len(vals)} bytes"
    return bytes(int(v, 16) for v in vals)


def struct_layouts():
    """Member offsets of the Rust structs the harness reads, from the DWARF."""
    want = {  # name test, members it must have
        "sess": (lambda n: n.startswith("SignSession<"), {"p", "d"}),
        "data": (lambda n: n == "SessionData",
                 {"a", "step", "steps", "pass_steps", "mode_w", "fors_perm", "unit_sha", "unit_buf"}),
        "pass": (lambda n: n == "Pass", {"unit", "fors_done"}),
        "state": (lambda n: n == "State", {"faults", "pending", "counted"}),
        "params": (lambda n: n == "Params", {"n", "d", "k", "a", "height", "wots", "wotsc_sum"}),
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
                off = {m.attributes["DW_AT_name"].value.decode(): m.attributes["DW_AT_data_member_location"].value
                       for m in die.iter_children()
                       if m.tag == "DW_TAG_member" and "DW_AT_data_member_location" in m.attributes}
                if members <= off.keys():
                    off["__size"] = die.attributes["DW_AT_byte_size"].value
                    off["__name"] = name
                    out[key] = off
                    DIMS.update({(key, m.attributes["DW_AT_name"].value.decode()): array_dims(m)
                                 for m in die.iter_children()
                                 if m.tag == "DW_TAG_member" and "DW_AT_name" in m.attributes})
        if len(out) == len(want):
            return out
    sys.exit(f"DWARF: no {sorted(want.keys() - out.keys())}")


L = struct_layouts()
SESSION_SIZE = L["sess"]["__size"]
# the bytes the signer keeps of a unit's digest (UNIT_SHA_LEN): unit_sha: [[u8; ULEN]; k + d]
ULEN = DIMS[("data", "unit_sha")][-1]
# SessionData's members as offsets in the session (SignSession.d)
SO = {m: L["sess"]["d"] + v for m, v in L["data"].items() if not m.startswith("__")}
# the unit buffer, SessionData's last member (repr(C))
# The unit buffer's length, from its type (not up to the struct's end: other
# members may follow it, and Rust orders them as it likes).
BUF_LEN = DIMS[("data", "unit_buf")][-1]
segs = [(seg["p_vaddr"], seg["p_memsz"], seg.data(), seg["p_flags"]) for seg in elf.iter_segments()
        if seg["p_type"] == "PT_LOAD"]


def page_ranges(ranges):
    out = []
    for a, n in sorted(ranges):
        lo, hi = a & ~0xFFF, (a + n + 0xFFF) & ~0xFFF
        if out and lo <= out[-1][1]:
            out[-1][1] = max(out[-1][1], hi)
        else:
            out.append([lo, hi])
    return out


def u8(uc, a): return uc.mem_read(a, 1)[0]
def u16(uc, a): return struct.unpack("<H", uc.mem_read(a, 2))[0]
def u32(uc, a): return struct.unpack("<I", uc.mem_read(a, 4))[0]
def w32(uc, a, v): uc.mem_write(a, struct.pack("<I", v & 0xFFFFFFFF))


sess_addr = [0]


def new_uc():
    uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
    for lo, hi in page_ranges([(a, n) for a, n, _, _ in segs]):
        uc.mem_map(lo, hi - lo, UC_PROT_ALL)
    for a, n, data, _ in segs:  # zero-fill first, then file bytes (as the simulator)
        uc.mem_write(a + len(data), bytes(n - len(data)))
    for a, n, data, _ in segs:
        uc.mem_write(a, data)
    uc.mem_map(HARN, HARN_SIZE, UC_PROT_ALL)
    # RCC and RAMCFG (S, NS): the glue reads SRAM2's ECC flags over a
    # signature (Platform::memory_begin / memory_errors); as zero pages the
    # flags read clear.
    # The system control space too: each operation's window disables the
    # RAMCFG vector in the NVIC.
    for page in (0x56020000, 0x46020000, 0x50026000, 0x40026000, 0xE000E000):
        uc.mem_map(page, 0x1000, UC_PROT_ALL)

    def unmapped(uc, access, addr, size, value, _):
        print(f"unmapped access {access} at 0x{addr:08x} (pc 0x{uc.reg_read(UC_ARM_REG_PC):08x})")
        return False
    uc.hook_add(UC_HOOK_MEM_UNMAPPED, unmapped)
    for fn, stub in PATCHES.items():
        code = (stubs_dir / f"{stub}.bin").read_bytes()
        assert len(code) <= sizes[fn], f"{stub} ({len(code)} B) larger than {fn} ({sizes[fn]} B)"
        uc.mem_write(syms[fn], code)

    def at_unit(uc, addr, size, _):  # the session's address: unit's self
        s = uc.reg_read(UC_ARM_REG_R0)
        if sess_addr[0] == 0:
            sess_addr[0] = s
        assert s == sess_addr[0], "the session moved"
    uc.hook_add(UC_HOOK_CODE, at_unit, begin=syms[UNIT], end=syms[UNIT])
    return uc


def call(uc, fn, *args):
    sp = SP0
    for i, v in enumerate(args[4:]):
        w32(uc, sp + 4 * i, v)
    for reg, v in zip((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3), list(args[:4]) + [0] * 4):
        uc.reg_write(reg, v)
    uc.reg_write(UC_ARM_REG_SP, sp)
    uc.reg_write(UC_ARM_REG_LR, TRAP | 1)
    uc.emu_start(fn | 1, TRAP, count=200_000_000)
    assert uc.reg_read(UC_ARM_REG_PC) == TRAP, f"0x{fn:08x} did not return (pc 0x{uc.reg_read(UC_ARM_REG_PC):08x})"
    return uc.reg_read(UC_ARM_REG_R0)


# --- sha256_stub's SHA-256 in Python (unit_digest of the positive baseline) ---
IV = [0x6A09E667, 0xBB67AE85, 0x3C6EF372, 0xA54FF53A, 0x510E527F, 0x9B05688C, 0x1F83D9AB, 0x5BE0CD19]


def compress_stub(st, block):  # sha256_Transform's stub, on the block's big-endian words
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
    st = list(IV)
    m = data + b"\x80" + bytes((55 - len(data)) % 64) + struct.pack(">Q", 8 * len(data))
    for i in range(0, len(m), 64):
        st = compress_stub(st, m[i:i + 64])
    return b"".join(struct.pack(">I", w) for w in st)


def unit_digest(uid, data):  # trezor_slh::steps::unit_digest(id, 0, data)
    return sha256_stubbed(bytes([uid >> 8, uid & 0xFF, 0, 0]) + data)


# --- run to the target step ---------------------------------------------------
uc = new_uc()
SET_OF, BEGIN, STEP, FINISH = (syms[f"slh_rust_{f}"] for f in ("set_of", "sign_begin", "sign_step", "sign_finish"))


def s32(v):
    return v - (1 << 32) if v & 0x80000000 else v
uc.mem_write(KEY, bytes((i * 11 + 3) & 0xFF for i in range(64)))
# The key bound to its set (SHA2-128s), as keygen leaves it (hardening.md
# H24). Here SHA-256 is the stub (sha256_Transform), so begin computes the
# set's digest with it: the key holds the stubbed digest, and the image's
# admissible entry (the real digest's 32 bytes, found in its segments) is
# replaced by it in this emulation (the final check compares with the key's
# copy only, so the simulator's own image needs no patch).
SET_ENC = (b"SLH set v1" + bytes([16, 7]) + bytes([9] * 7) + bytes([9] * 7)
           + bytes([35, 16, 0, 0, 0]) + bytes([0, 0, 0, 14, 12, 0, 0]))
REAL_DG, STUB_DG = set_digest("128s"), sha256_stubbed(SET_ENC)
assert hashlib.sha256(SET_ENC).digest() == REAL_DG, "SET_ENC is not 128s's encoding"
patched = 0
for a, n, data, _ in segs:
    at = data.find(REAL_DG)
    while at >= 0:
        uc.mem_write(a + at, STUB_DG)
        patched += 1
        at = data.find(REAL_DG, at + 1)
assert patched, "the image holds no admissible entry for 128s"
assert L["key"]["__size"] <= MSG - KEY, "the key overlaps the message"
# What the key records: the commitment to the set's digest and the backend's
# function family (SHA-2), under the stubbed SHA-256 too (hardening.md H33).
SUITE_SHA2 = 0x53A2C001
uc.mem_write(KEY + L["key"]["set_digest"],
             sha256_stubbed(b"SLH key v1" + STUB_DG + struct.pack(">I", SUITE_SHA2)))
uc.mem_write(MSG, b"SLH fault simulation message 32.")
# harness_ctl (rust_stubs.c); k and units (at +52, +56) and len[] (+60) below
ctl = [NONE, 0xA5, 0, 0, 0x12345678, 0, SO["a"] + L["pass"]["unit"], SO["a"] + L["pass"]["fors_done"],
       SO["fors_perm"], SO["step"], SO["pass_steps"], SO["unit_buf"], BUF_LEN, 0, 0]
uc.mem_write(CTL, struct.pack(f"<{len(ctl)}I", *ctl))
SIG_LEN = 7856  # SHA2-128s
SET = call(uc, SET_OF, VARIANT, PARAMS)
assert SET, "slh_rust_set_of: no SHA2-128s set"
total = s32(call(uc, BEGIN, SET, KEY, MSG, MSG_LEN, 0, 0, SIG, SIG_LEN, STEPS))
assert total > 0, f"sign_begin refused ({total})"

# The parameters, from the session's Common.p: unit lengths for the stub.
# The session's address is known once unit() runs: a first step, refused
# with the table empty, then the platform state as it was and a new begin.
state0 = bytes(uc.mem_read(STATE, L["state"]["__size"]))
call(uc, STEP, MSG, MSG_LEN, 0, 0, SIG, SIG_LEN)
assert sess_addr[0], "the first step did not reach unit()"
uc.mem_write(STATE, state0)
S = sess_addr[0]
P = u32(uc, S + L["sess"]["p"])
po, wo = L["params"], L["wots"]
n, d, k, a = (u8(uc, P + po[f]) for f in ("n", "d", "k", "a"))
wots_len = u8(uc, P + po["wots"] + wo["len"])
wotsc = struct.unpack("<H", uc.mem_read(P + po["wotsc_sum"], 2))[0] != 0
lens = [(a + 1) * n] * k + [(wots_len + u8(uc, P + po["height"] + j)) * n + (4 if wotsc else 0) for j in range(d)]
assert n + sum(lens) == SIG_LEN, f"unit lengths {lens} do not add up to {SIG_LEN}"
w32(uc, CTL + 52, k)
w32(uc, CTL + 56, k + d)
uc.mem_write(CTL + 60, struct.pack(f"<{len(lens)}I", *lens))
# The first step ran with an empty table: start again with it filled.
sess_addr[0] = 0
w32(uc, CTL + 20, 0)
total = s32(call(uc, BEGIN, SET, KEY, MSG, MSG_LEN, 0, 0, SIG, SIG_LEN, STEPS))
assert total > 0
pass_steps, steps = u16(uc, S + SO["pass_steps"]), u16(uc, S + SO["steps"])
print(f"128s: n={n} k={k} a={a} d={d} wots_len={wots_len}; pass_steps={pass_steps} steps={steps}; "
      f"mode_w=0x{u32(uc, S + SO['mode_w']):08x}; session 0x{S:08x} ({SESSION_SIZE} B)")
target_step = steps - 1 if FINAL else pass_steps + J
while u16(uc, S + SO["step"]) < target_step:
    r = call(uc, STEP, MSG, MSG_LEN, 0, 0, SIG, SIG_LEN)
    assert s32(r) > 0, f"step {u16(uc, S + SO['step'])} refused ({s32(r)})"
assert sess_addr[0] == S
ST = L["state"]
g0 = u32(uc, STATE + ST["faults"])
print(f"at step {u16(uc, S + SO['step'])} ({'the final step' if FINAL else f'pass 2, unit {J}'}); unit_stub calls {u32(uc, CTL + 20)}; "
      f"faults {g0}, pending 0x{u32(uc, STATE + ST['pending']):x}")

ram = [(lo, hi) for lo, hi in page_ranges([(a_, n_) for a_, n_, _, fl in segs if fl & 2 and not fl & 1])]
snap_ram = {lo: bytes(uc.mem_read(lo, hi - lo)) for lo, hi in ram}
for a_, n_, data, fl in segs:  # the simulator reloads .data from the ELF
    if fl & 2 and not fl & 1 and data:
        lo = max(p for p in snap_ram if p <= a_)
        now = snap_ram[lo][a_ - lo:a_ - lo + len(data)]
        if now != data:
            diff = [hex(a_ + i) for i in range(len(data)) if now[i] != data[i]][:8]
            print(f"WARNING: file-backed RAM changed at {diff}: the simulator will reset it")
# The step's stack arguments (sig, sig_len) at SP0, as the campaign starts.
w32(uc, SP0, SIG)
w32(uc, SP0 + 4, SIG_LEN)
snap_harn = bytes(uc.mem_read(HARN, HARN_SIZE))


def restore(uc):
    for lo, blob in snap_ram.items():
        uc.mem_write(lo, blob)
    uc.mem_write(HARN, snap_harn)


def faults(uc):
    return u32(uc, STATE + ST["faults"]) - g0


# --- baselines ---------------------------------------------------------------
res = {}
if FINAL:
    TOK = S + SO["checked_w"]
    pk_root = bytes(uc.mem_read(S + SO["pk_root"], n))

    def fold(x):  # core.rs fold_root
        h = ((0x811C9DC5 ^ x[0]) * 0x01000193) & 0xFFFFFFFF
        for b_ in x[1:]:
            h = ((h ^ b_) * 0x01000193) & 0xFFFFFFFF
        return h
    # accept: the word of a signature that verifies (the root is PK.root);
    # reject: the word verify_word gives when the verification returns early
    # or is skipped (the root left at PK.root's complement). Not 0: with 0, a
    # skipped XOR of the two words left the sum right, an artefact.
    VF = S + SO["vfold"]  # where verify_word stores its fold
    (stubs_dir / "rust_accept.bin").write_bytes(thumb_store_return(~fold(pk_root) & 0xFFFFFFFF, VF))
    reject = thumb_store_return(~fold(bytes(~b_ & 0xFF for b_ in pk_root)) & 0xFFFFFFFF, VF)
    (stubs_dir / "rust_reject.bin").write_bytes(reject)
    uc.mem_write(syms[VW], reject)
    uc.ctl_remove_cache(syms[VW], syms[VW] + len(reject))
    restore(uc)
    r = call(uc, STEP, MSG, MSG_LEN, 0, 0, SIG, SIG_LEN)
    res["clean"] = dict(ret=s32(r), token=u32(uc, TOK) == CHECKED_W, faults=faults(uc))
    restore(uc)
    vw_orig = bytes(uc.mem_read(syms[VW], len(reject)))
    uc.mem_write(syms[VW], (stubs_dir / "rust_accept.bin").read_bytes())
    uc.ctl_remove_cache(syms[VW], syms[VW] + len(reject))
    r = call(uc, STEP, MSG, MSG_LEN, 0, 0, SIG, SIG_LEN)
    res["positive"] = dict(ret=s32(r), token=u32(uc, TOK) == CHECKED_W, faults=faults(uc))
    uc.mem_write(syms[VW], vw_orig)
    uc.ctl_remove_cache(syms[VW], syms[VW] + len(reject))
    for kname, v in res.items():
        print(f"baseline {kname:8s}: {v}")
    assert res["clean"]["ret"] < 0 and not res["clean"]["token"] and res["clean"]["faults"] == 1
    assert res["positive"]["ret"] >= 0 and res["positive"]["token"] and res["positive"]["faults"] == 0
    uid, place, ln, F, Fm, pos_ram_session = None, 0, 0, b"", b"", None
else:
    restore(uc)
    r = call(uc, STEP, MSG, MSG_LEN, 0, 0, SIG, SIG_LEN)
    uid = u32(uc, CTL + 12)
    place, ln = n + uid * (a + 1) * n, (a + 1) * n
    C = bytes(((i * 7 + uid * 31 + 1) & 0xFF) for i in range(ln))
    F = bytes(b ^ 0xA5 for b in C)
    # A masked release (`mask-output`) writes the unit XORed with the
    # session's keystream, SHA-256(K_m || block) by offset: the properties
    # compare with the masked unit (a faulty unit past the unit checks is
    # still the property, the final verification and the release behind it).
    if "mask_key" in SO:
        mkey = bytes(uc.mem_read(S + SO["mask_key"], 32))
        # The image's SHA-256 runs on sha256_stub here (PATCHES): its model.
        ks = b"".join(sha256_stubbed(mkey + struct.pack(">I", blk))
                      for blk in range(place // 32, (place + ln + 31) // 32 + 1))
        ks = ks[place % 32:place % 32 + ln]
        Cm = bytes(x ^ k for x, k in zip(C, ks))
        Fm = bytes(x ^ k for x, k in zip(F, ks))
    else:
        Cm, Fm = C, F
    res["clean"] = dict(ret=s32(r), released=bytes(uc.mem_read(SIG + place, ln)) == Cm, faults=faults(uc))
    # the Python model of the stubbed digest against pass 1's
    restore(uc)
    pass1 = bytes(uc.mem_read(S + SO["unit_sha"] + ULEN * uid, ULEN))
    assert pass1 == unit_digest(uid, C)[:ULEN], "the Python unit_digest differs from the signer's (stub model)"

    restore(uc)
    w32(uc, CTL, J)
    r = call(uc, STEP, MSG, MSG_LEN, 0, 0, SIG, SIG_LEN)
    got = bytes(uc.mem_read(SIG + place, ln))
    res["fault"] = dict(ret=s32(r), leak=got == Fm, any_f_word=any(got[i:i + 4] == Fm[i:i + 4] for i in range(0, ln, 32)),
                        faults=faults(uc), pending=u32(uc, STATE + ST["pending"]))

    restore(uc)
    w32(uc, CTL, J)
    uc.mem_write(S + SO["unit_sha"] + ULEN * uid, unit_digest(uid, F)[:ULEN])
    pos_ram_session = bytes(uc.mem_read(S, SESSION_SIZE))
    r = call(uc, STEP, MSG, MSG_LEN, 0, 0, SIG, SIG_LEN)
    got = bytes(uc.mem_read(SIG + place, ln))
    res["positive"] = dict(ret=s32(r), leak=got == Fm, faults=faults(uc))
    for kname, v in res.items():
        print(f"baseline {kname:8s}: {v}")
    assert res["clean"]["ret"] > 0 and res["clean"]["released"] and res["clean"]["faults"] == 0
    assert res["fault"]["ret"] < 0 and not res["fault"]["any_f_word"] and res["fault"]["faults"] == 1
    assert res["positive"]["ret"] > 0 and res["positive"]["leak"]

# --- names, udf addresses ------------------------------------------------------
dis = subprocess.run([TOOLCHAIN + "arm-none-eabi-objdump", "-d", "--no-show-raw-insn", str(elf_path)],
                     capture_output=True, text=True, check=True).stdout
udfs = sorted({int(m.group(1), 16) for m in re.finditer(r"^\s*([0-9a-f]+):\s+udf", dis, re.M)})
nm = subprocess.run([TOOLCHAIN + "arm-none-eabi-nm", "-C", str(elf_path)],
                    capture_output=True, text=True, check=True).stdout


def short(name):
    """A demangled Rust name without its generic arguments."""
    prev = None
    while prev != name:
        prev = name
        name = re.sub(r"(::)?<[^<>]*>", lambda m: "" if m.group(1) or m.start() > 0 and (
            name[m.start() - 1].isalnum() or name[m.start() - 1] == "_") else m.group(0)[1:-1], name)
    return name.replace("trezor_slh::", "").replace("sec::slh_rust_single::", "glue::")


names, seen = {}, {}
rust_fns = sorted({(int(p_[0], 16) & ~1, short(p_[2])) for p_ in (x.split(" ", 2) for x in nm.splitlines())
                   if len(p_) == 3 and p_[1] in "tTwW" and "::" in p_[2]})
for addr, nme in rust_fns:  # a repeated name gets 'N, by address
    seen[nme] = seen.get(nme, 0) + 1
    names[addr] = nme if seen[nme] == 1 else f"{nme}'{seen[nme]}"

# The final step re-hashes and unmasks the signature (the caller check,
# the masked release): far longer than a pass-2 step.
MAX_INSN = 4_000_000 if FINAL else 400_000

# --- files for the simulator --------------------------------------------------
snap = out_dir / "snap"
snap.mkdir(exist_ok=True)
regions = []
for lo, blob in snap_ram.items():
    (snap / f"ram_{lo:08x}.bin").write_bytes(blob)
    regions.append((lo, len(blob), f"snap/ram_{lo:08x}.bin"))
harn_fault = bytearray(snap_harn)
if not FINAL:  # the final step: no unit corrupted, the passes agree
    harn_fault[CTL - HARN:CTL - HARN + 4] = struct.pack("<I", J)
(snap / "harness_fault.bin").write_bytes(harn_fault)
lo_s = max(p for p in snap_ram if p <= S)
# Every step is a window of the memory check (the glue: RCC, RAMCFG's ISR,
# the NVIC): zero pages, the flags clear; without them every run would stop
# at the first access and a sweep would pass having tested nothing.
(snap / "zero_page.bin").write_bytes(bytes(0x1000))
for page in (0x56020000, 0x46020000, 0x50026000, 0x40026000, 0xE000E000):
    regions.append((page, 0x1000, "snap/zero_page.bin"))
if not FINAL:
    ram_pos = bytearray(snap_ram[lo_s])
    ram_pos[S - lo_s:S - lo_s + SESSION_SIZE] = pos_ram_session
    (snap / f"ram_{lo_s:08x}_pos.bin").write_bytes(ram_pos)

meta = dict(elf=str(elf_path), signer="rust", session=S, sig=SIG, place=place, unit_len=ln, unit_id=uid, J=J,
            target_step=target_step, state=STATE, faults_addr=STATE + ST["faults"],
            pending_addr=STATE + ST["pending"], faults=g0, step_fn=STEP, finish_fn=FINISH,
            stubs={fn: [syms[fn], (stubs_dir / f"{st}.bin").stat().st_size] for fn, st in PATCHES.items()},
            udf=len(udfs), names={f"{a_:x}": v for a_, v in names.items()},
            layouts={k_: {m: v for m, v in o.items() if not m.startswith("__")} for k_, o in L.items()},
            F_words=[Fm[i:i + 4].hex() for i in range(0, ln, 32)])
if FINAL:
    meta.update(final=True, token=TOK)
(out_dir / "meta.json").write_text(json.dumps(meta, indent=1))


def read_only_code_elf(src, dst):
    """A copy of the ELF whose executable segments are not writable (secmon's
    flash segment is RWE). The simulator keeps translated blocks across the
    runs of a worker and restores the code bytes, not the blocks, so a
    derailed run that writes into the code decided later runs, by thread
    scheduling (README.md). Read-only, such a write ends that run instead."""
    data = bytearray(pathlib.Path(src).read_bytes())
    h = ELFFile(open(src, "rb")).header
    assert h["e_ident"]["EI_CLASS"] == "ELFCLASS32"
    for i in range(h["e_phnum"]):
        at = h["e_phoff"] + i * h["e_phentsize"] + 24  # Elf32_Phdr.p_flags
        flags = struct.unpack_from("<I", data, at)[0]
        if flags & 1:
            struct.pack_into("<I", data, at, flags & ~2)
    pathlib.Path(dst).write_bytes(data)
    return pathlib.Path(dst)


sim_elf = read_only_code_elf(elf_path, out_dir / "sim.elf")


def config(name, success, failure, ram_override=None, extra_patches=()):
    regs = []
    for lo, size, path in regions:
        if ram_override and lo == lo_s:
            path = ram_override
        regs.append(f'    {{ address: "0x{lo:08x}", size: "0x{size:x}", file: "{path}", force_overwrite: true }},')
    regs.append(f'    {{ address: "0x{HARN:08x}", size: "0x{HARN_SIZE:x}", file: "snap/harness_fault.bin" }},')
    pt = dict(PATCHES)
    pt.update(extra_patches)
    patches = [f'    {{ address: "0x{syms[fn]:08x}", file: "{stubs_dir}/{st}.bin" }},' for fn, st in pt.items()]
    text = f"""// generated by prephase_rust.py: {name}
{{
  elf: "{sim_elf}",
  no_check: true,
  max_instructions: {MAX_INSN},
  initial_registers: {{ PC: "0x{STEP:08x}", R0: "0x{MSG:08x}", R1: "0x{MSG_LEN:x}", R2: "0x0", R3: "0x0",
                        SP: "0x{SP0:08x}", LR: "0x{FINISH | 1:08x}" }},
  memory_regions: [
{chr(10).join(regs)}
  ],
  memory_patches: [
{chr(10).join(patches)}
  ],
  result_checks: {{
    success_checks: [
{chr(10).join(success)}
    ],
    failure_checks: [
{chr(10).join(failure)}
    ],
  }},
}}
"""
    (out_dir / f"{name}.json5").write_text(text)


trap = f'"0x{FINISH:08x}"'
fail = [f'      {{ address: {trap} }},']
if FINAL:  # the release token set on a signature that does not verify
    leak = [f'      {{ address: {trap}, expected_memory: [ {{ address: "0x{TOK:08x}", data_u32: "0x{CHECKED_W:08x}" }} ] }},']
    config("leak", leak, fail)
    config("leak_positive", leak, fail, extra_patches=[(VW, "rust_accept")])
else:
    leak = [f'      {{ address: {trap}, expected_memory: [ {{ address: "0x{SIG + place + 32 * b:08x}", data_u32: "0x{struct.unpack("<I", Fm[32 * b:32 * b + 4])[0]:08x}" }} ] }},'
            for b in range((ln + 31) // 32)]
    config("leak", leak, fail)
    config("leak_positive", leak, fail, ram_override=f"snap/ram_{lo_s:08x}_pos.bin")
# Silent: refused (< 0), the count unchanged, and (count-refusals) no detection
# left pending for the next sign_begin to count.
# A refusal is -(Error + 1) (the glue's refused(); Error has 11 variants).
silent = [f'      {{ address: {trap}, expected_registers: {{ R0: "0x{(-(e + 1)) & 0xFFFFFFFF:08x}" }}, '
          f'expected_memory: [ {{ address: "0x{STATE + ST["faults"]:08x}", data_u32: "0x{g0:08x}" }}, '
          f'{{ address: "0x{STATE + ST["pending"]:08x}", data_u32: "0x00000000" }} ] }},' for e in range(11)]
config("silent", silent, fail)
# Trap: the step ran into a udf (a Rust bounds check, unwrap or abort): no
# leak, reported on its own.
config("trap", [f'      {{ address: "0x{u_:08x}" }},' for u_ in udfs], fail)
# The same leak property for glitch_sweep.py (the deterministic sweep).
leak_words = [[TOK, CHECKED_W]] if FINAL else [
    [SIG + place + 32 * b, struct.unpack("<I", Fm[32 * b : 32 * b + 4])[0]]
    for b in range((ln + 31) // 32)
]
sweep = dict(
    elf=str(sim_elf),
    regions=[[lo, size, path, True] for lo, size, path in regions]
    + [[HARN, HARN_SIZE, "snap/harness_fault.bin", False]],
    positive_region=None if FINAL else [lo_s, f"snap/ram_{lo_s:08x}_pos.bin"],
    patches=[[syms[fn], f"{stubs_dir}/{st}.bin"] for fn, st in PATCHES.items()],
    regs=dict(pc=STEP, r0=MSG, r1=MSG_LEN, r2=0, r3=0, sp=SP0, lr=FINISH | 1),
    trap=FINISH,
    leak=leak_words,
    max_instructions=MAX_INSN,
    stubs=[
        [syms[fn], syms[fn] + (stubs_dir / f"{st}.bin").stat().st_size]
        for fn, st in PATCHES.items()
    ],
    names=meta["names"],
)
(out_dir / "sweep.json").write_text(json.dumps(sweep, indent=1))
if FINAL:
    print(f"final step {target_step}; token at 0x{TOK:08x}; {len(udfs)} udf; configs in {out_dir}")
else:
    print(f"unit id {uid}, place {place}, {ln} B; {len(udfs)} udf; configs in {out_dir}")
