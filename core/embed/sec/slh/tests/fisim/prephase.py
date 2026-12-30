#!/usr/bin/env python3
"""Snapshot of the SLH signer's world (T3W1 secmon, T3B1 kernel) just before a
pass-2 signing step, plus baselines and simulator configs.

Runs the real code (slh_sign_begin, slh_sign_step) of the ELF in Unicorn with
the same stubs the fault campaign uses (unit, unit_digest, hmac_sha256,
rng_fill_buffer), stops before the step that releases pass-2 FORS unit J, and
dumps RAM. The session layout comes from the ELF's DWARF. Then checks three
baselines from that snapshot:
  clean     the unit as pass 1 computed it: released, plain bytes in sig
  fault     pass 2 corrupted (the attacker's data fault): refused, counted,
            nothing of it in sig
  positive  pass 1's digest set to the corrupted bytes too: released, the
            corrupted bytes in sig (proves the leak oracle can fire)
and writes simulator configs for the leak and silent-refusal properties.

--final: the last step instead, the one that runs the final comparison and
the verification of the finished signature. The passes agree (the same
fault in both, or none) and the verifier rejects (reject_stub over its
body): the property is the release token set anyway (checked_w ==
CHECKED_W), the positive control verify_word patched to accept.

--set NAME: the parameter set (slh_params_NAME, default 128s) with its hash
backend: 128s and shrincs on the HASH peripheral, bonsai on BLAKE2,
leansphincs160 on Keccak (the image must have the set).

usage: prephase.py <secmon.elf|kernel.elf> <stubs_dir> <out_dir> [J] [--final]
                   [--set NAME]
"""
import hashlib
import json
import pathlib
import re
import struct
import sys

from elftools.elf.elffile import ELFFile
from unicorn import UC_ARCH_ARM, UC_HOOK_MEM_UNMAPPED, UC_MODE_MCLASS, UC_MODE_THUMB, UC_PROT_ALL, Uc
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_SP

FINAL = "--final" in sys.argv
# The final step verifies the whole signature, rechecks the set and
# derives R again (hardening.md H24, H28): ten times a unit step's limit,
# as the Rust harness (its clean run passed 400000 on Bonsai).
MAX_INSN = 4_000_000 if FINAL else 400_000
SET = "128s"
ARGV = []
_args = iter(sys.argv[1:])
for _a in _args:
    if _a == "--set":
        SET = next(_args)
    elif _a != "--final":
        ARGV.append(_a)
# each set's hash backend, as the benchmarks pair them
BACKEND = {
    "128s": "slh_hash_sha2_hw_reseed",
    "shrincs": "slh_hash_sha2_hw_reseed",
    "bonsai": "slh_hash_blake2",
    "leansphincs160": "slh_hash_keccak_c",
}[SET]
elf_path, stubs_dir, out_dir = (pathlib.Path(a).resolve() for a in ARGV[:3])
J = int(ARGV[3]) if len(ARGV) > 3 else 3
CHECKED_W = 0xC35AA53C  # slh_steps.c: the release token
out_dir.mkdir(parents=True, exist_ok=True)

HARN, HARN_SIZE = 0x60000000, 0x40000
SIG = HARN                  # caller's signature buffer (7856 B for 128s)
KEY = HARN + 0x4000         # slh_key (its size from the DWARF)
MSG = HARN + 0x4100         # message, 32 B
OPTR = HARN + 0x4200        # opt_rand, 16 B
CTL = HARN + 0x20000        # harness_ctl (stubs.c)
STACK_TOP = HARN + 0x30000
SP0 = STACK_TOP - 0x100
TRAP = HARN + 0x3F000       # return address for Python-driven calls
NONE = 0xFFFFFFFF

PATCHES = {  # signer-world function -> stub
    "unit.constprop.0": "unit_stub",
    "unit_digest.constprop.0": "digest_stub",
    "hmac_sha256": "hmac_stub",
    "rng_fill_buffer": "rng_fill_stub",
}

elf = ELFFile(open(elf_path, "rb"))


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


def layout(typedef):
    """A typedef'd struct's member offsets and size, from slh_signer.c's DWARF."""
    for cu in elf.get_dwarf_info().iter_CUs():
        if "slh_signer.c" not in cu.get_top_DIE().get_full_path():
            continue
        for die in cu.iter_DIEs():
            name = die.attributes.get("DW_AT_name")
            if die.tag != "DW_TAG_typedef" or name is None or name.value != typedef.encode():
                continue
            t = die.get_DIE_from_attribute("DW_AT_type")
            off = {m.attributes["DW_AT_name"].value.decode(): m.attributes["DW_AT_data_member_location"].value
                   for m in t.iter_children() if m.tag == "DW_TAG_member"}
            DIMS.update({(typedef, m.attributes["DW_AT_name"].value.decode()): array_dims(m)
                         for m in t.iter_children() if m.tag == "DW_TAG_member"})
            return off, t.attributes["DW_AT_byte_size"].value
    sys.exit(f"no {typedef} in the DWARF of slh_signer.c")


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
OFF, SESSION_SIZE = layout("slh_sign_session")
# the bytes the signer keeps of a unit's digest (SLH_UNIT_SHA_LEN): unit_sha[k + d][ULEN]
ULEN = DIMS[("slh_sign_session", "unit_sha")][-1]
# slh_params' layout moves with the limits (height[SLH_MAX_D], live[SLH_MAX_D])
PARAMS_OFF, _ = layout("slh_params")
syms, sizes = {}, {}
for s in elf.get_section_by_name(".symtab").iter_symbols():
    if s.name and s["st_info"]["type"] in ("STT_FUNC", "STT_OBJECT"):
        v = s["st_value"] & ~1 if s["st_info"]["type"] == "STT_FUNC" else s["st_value"]
        syms.setdefault(s.name, v)
        sizes.setdefault(s.name, s["st_size"])
if FINAL:
    # the verifier's body: verify_root (it computes the root verify_word
    # folds); an image without the final verification (SLH_FINAL_VERIFY=0)
    # has no final step to attack: say so and leave the campaigns out.
    VFN = next((n_ for n_ in sorted(syms) if n_ == "verify_root" or n_.startswith("verify_root.")), None)
    if VFN is None or "verify_word" not in syms:
        (out_dir / "none").write_text("no final verification in this image\n")
        print("no final verification in this image: no final step campaign")
        sys.exit(0)
    PATCHES[VFN] = "reject_stub"
    # R derived a third time (SLH_R_THRICE, hardening.md H28): r_replay
    # returns 0 where it matches. Its search (for Bonsai, hundreds of BLAKE2b
    # candidates) outran the step's limit in emulation; the final step's
    # campaigns are about the gate, so it agrees here (movs r0, #0; bx lr),
    # and how its word enters the error word stays simulated. R's
    # derivation has its own tests (the host tests, pass 2's campaigns).
    RFN = next((n_ for n_ in sorted(syms) if n_ == "r_replay" or n_.startswith("r_replay.")), None)
    if RFN is not None:
        (stubs_dir / "agree_stub.bin").write_bytes(bytes([0x00, 0x20, 0x70, 0x47]))
        PATCHES[RFN] = "agree_stub"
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


mmio = {}


def mmio_read(uc, off, size, base):
    if base in (0x520C0000, 0x420C0000) and off == 0x424:
        return 0x3  # HASH_SR: DINIS | DCIS, never BUSY
    return mmio.get(base + off, 0)


def mmio_write(uc, off, size, value, base):
    mmio[base + off] = value


def new_uc():
    uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
    for lo, hi in page_ranges([(a, n) for a, n, _, _ in segs]):
        uc.mem_map(lo, hi - lo, UC_PROT_ALL)
    # As the simulator loads them: every segment's zero-fill first, then the
    # file-backed bytes (a zero-fill segment may span another's .data).
    for a, n, data, _ in segs:
        uc.mem_write(a + len(data), bytes(n - len(data)))
    for a, n, data, _ in segs:
        uc.mem_write(a, data)
    uc.mem_map(HARN, HARN_SIZE, UC_PROT_ALL)
    # HASH, RCC, RAMCFG (S, NS), the system control space (the NVIC: each
    # operation's memory window disables the RAMCFG vector)
    for page in (0x520C0000, 0x420C0000, 0x56020000, 0x46020000, 0x50026000, 0x40026000,
                 0xE000E000):
        uc.mmio_map(page, 0x1000, mmio_read, page, mmio_write, page)

    def unmapped(uc, access, addr, size, value, _):
        pc = uc.reg_read(UC_ARM_REG_PC)
        print(f"unmapped access {access} at 0x{addr:08x} (pc 0x{pc:08x})")
        return False
    uc.hook_add(UC_HOOK_MEM_UNMAPPED, unmapped)
    for fn, stub in PATCHES.items():
        code = (stubs_dir / f"{stub}.bin").read_bytes()
        assert len(code) <= sizes[fn], f"{stub} ({len(code)} B) larger than {fn} ({sizes[fn]} B)"
        uc.mem_write(syms[fn], code)
    return uc


def u16(uc, a): return struct.unpack("<H", uc.mem_read(a, 2))[0]
def u32(uc, a): return struct.unpack("<I", uc.mem_read(a, 4))[0]
def w32(uc, a, v): uc.mem_write(a, struct.pack("<I", v & 0xFFFFFFFF))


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


def fnv_digest(uid, data):  # digest_stub in Python (its first ULEN bytes are kept)
    h = (0x811C9DC5 ^ uid) & 0xFFFFFFFF
    for b in data:
        h = ((h ^ b) * 0x01000193) & 0xFFFFFFFF
    out = b""
    for j in range(8):
        h = ((h ^ j) * 0x01000193) & 0xFFFFFFFF
        out += struct.pack("<I", h)
    return out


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


# --- run to the target step -------------------------------------------------
uc = new_uc()
# The dispatcher's session: its own, or with the Rust signer in the image
# the room the two share (SLH_SHARED_SESSIONS, the glue's symbol).
S = syms.get("slh_session_room", syms.get("g_session"))
assert S, "no g_session or slh_session_room in the ELF"
assert f"slh_params_{SET}" in syms, f"no slh_params_{SET} in the image"
P = syms[f"slh_params_{SET}"]
KEY_OFF, KEY_SIZE = layout("slh_key")
uc.mem_write(KEY, bytes((i * 11 + 3) & 0xFF for i in range(KEY_SIZE)))
# The key bound to its set and its backend's function family, as keygen and
# slh_key_bind leave it (hardening.md H24, H33): the family read from the
# backend's table in the image.
VT_OFF, _ = layout("slh_hash_vt")
SUITE = struct.unpack("<I", uc.mem_read(syms[BACKEND] + VT_OFF["suite"], 4))[0]
KEY_COMMIT = hashlib.sha256(b"SLH key v1" + set_digest(SET) + struct.pack(">I", SUITE)).digest()
uc.mem_write(KEY + KEY_OFF["set_digest"], KEY_COMMIT)
uc.mem_write(MSG, b"SLH fault simulation message 32.")
uc.mem_write(OPTR, bytes(range(16)))
uc.mem_write(CTL, struct.pack("<6I", NONE, 0xA5, 0, 0, 0x12345678, 0))

ok = call(uc, syms["slh_sign_begin"], S, P, syms[BACKEND], KEY, MSG, 32, OPTR, 0, SIG, 2)
assert ok & 0xFF == 1, "slh_sign_begin refused"
n, d, k, a = (uc.mem_read(P + PARAMS_OFF[f], 1)[0] for f in ("n", "d", "k", "a"))
pass_steps, steps = u16(uc, S + OFF["pass_steps"]), u16(uc, S + OFF["steps"])
print(f"{SET}: n={n} k={k} a={a} d={d}; pass_steps={pass_steps} steps={steps}; mode_w=0x{u32(uc, S + OFF['mode_w']):08x}")
target_step = steps - 1 if FINAL else pass_steps + J
while u16(uc, S + OFF["step"]) < target_step:
    r = call(uc, syms["slh_sign_step"], S)
    assert r == 1, f"step {u16(uc, S + OFF['step'])} returned {r:#x}"
print(f"at step {u16(uc, S + OFF['step'])} ({'the final step' if FINAL else f'pass 2, unit {J}'}); unit_stub calls {u32(uc, CTL + 20)}; "
      f"g_faults {u32(uc, syms['g_faults'])}")

# writable segments only (PF_W): a region marked force_overwrite replaces every
# ELF range it touches, so it must not reach the flash pages
ram = [(lo, hi) for lo, hi in page_ranges([(a_, n_) for a_, n_, _, fl in segs if fl & 2 and not fl & 1])]
snap_ram = {lo: bytes(uc.mem_read(lo, hi - lo)) for lo, hi in ram}
snap_harn = bytes(uc.mem_read(HARN, HARN_SIZE))
g0 = u32(uc, syms["g_faults"])

# .data must not have changed: the simulator reloads the ELF's file-backed bytes each run
for a_, n_, data, fl in segs:
    if fl & 2 and not fl & 1 and data:
        lo = max(p for p in snap_ram if p <= a_)
        now = snap_ram[lo][a_ - lo:a_ - lo + len(data)]
        if now != data:
            diff = [hex(a_ + i) for i in range(len(data)) if now[i] != data[i]][:8]
            print(f"WARNING: file-backed RAM changed at {diff}: the simulator will reset it")


def restore(uc):
    for lo, blob in snap_ram.items():
        uc.mem_write(lo, blob)
    uc.mem_write(HARN, snap_harn)


def unit_view(uc):
    uid = u32(uc, CTL + 12)
    place = n + uid * (a + 1) * n
    ln = (a + 1) * n
    return uid, place, ln, bytes(uc.mem_read(SIG + place, ln))


if FINAL:
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    import final_step  # noqa: E402  (the final step's baselines and configs)
    final_step.main(globals())
    sys.exit(0)

# --- baselines ---------------------------------------------------------------
res = {}
restore(uc)
r = call(uc, syms["slh_sign_step"], S)
uid, place, ln, got = unit_view(uc)
C = bytes(((i * 7 + uid * 31 + 1) & 0xFF) for i in range(ln))
F = bytes(b ^ 0xA5 for b in C)
# A masked release (SLH_MASK_OUTPUT) writes the unit XORed with the
# session's keystream, SHA-256(K_m || block) by offset in the signature: the
# properties below compare with the masked unit (a faulty unit past the unit
# checks is still the property, the final verification and the release
# behind it).
if "mask_key" in OFF:
    mkey = bytes(uc.mem_read(S + OFF["mask_key"], 32))
    ks = b"".join(hashlib.sha256(mkey + struct.pack(">I", blk)).digest()
                  for blk in range(place // 32, (place + ln + 31) // 32 + 1))
    ks = ks[place % 32:place % 32 + ln]
    Cm = bytes(x ^ k for x, k in zip(C, ks))
    Fm = bytes(x ^ k for x, k in zip(F, ks))
else:
    Cm, Fm = C, F
res["clean"] = dict(ret=r, released=got == Cm, faults=u32(uc, syms["g_faults"]) - g0)

restore(uc)
w32(uc, CTL, J)
r = call(uc, syms["slh_sign_step"], S)
got = bytes(uc.mem_read(SIG + place, ln))
res["fault"] = dict(ret=r, leak=got == Fm, any_f_word=any(got[i:i + 4] == Fm[i:i + 4] for i in range(0, ln, 32)),
                    faults=u32(uc, syms["g_faults"]) - g0)

restore(uc)
w32(uc, CTL, J)
uc.mem_write(S + OFF["unit_sha"] + ULEN * uid, fnv_digest(uid, F)[:ULEN])
pos_ram_session = bytes(uc.mem_read(S, SESSION_SIZE))
r = call(uc, syms["slh_sign_step"], S)
got = bytes(uc.mem_read(SIG + place, ln))
res["positive"] = dict(ret=r, leak=got == Fm, faults=u32(uc, syms["g_faults"]) - g0)
for kname, v in res.items():
    print(f"baseline {kname:8s}: {v}")
assert res["clean"]["ret"] == 1 and res["clean"]["released"] and res["clean"]["faults"] == 0
assert res["fault"]["ret"] == NONE and not res["fault"]["any_f_word"] and res["fault"]["faults"] == 1
assert res["positive"]["ret"] == 1 and res["positive"]["leak"]

# --- files for the simulator --------------------------------------------------
snap = out_dir / "snap"
snap.mkdir(exist_ok=True)
regions = []
for lo, blob in snap_ram.items():
    (snap / f"ram_{lo:08x}.bin").write_bytes(blob)
    regions.append((lo, len(blob), f"snap/ram_{lo:08x}.bin"))
# Every step is a window of the memory check (slh_memory_begin / _end: RCC,
# RAMCFG, the NVIC): zero pages, the flags clear; without them every run
# would stop at the first access and a sweep would pass having tested
# nothing.
(snap / "zero_page.bin").write_bytes(bytes(0x1000))
for page in (0x56020000, 0x46020000, 0x50026000, 0x40026000, 0xE000E000):
    regions.append((page, 0x1000, "snap/zero_page.bin"))
harn_fault = bytearray(snap_harn)
harn_fault[CTL - HARN:CTL - HARN + 4] = struct.pack("<I", J)
(snap / "harness_fault.bin").write_bytes(harn_fault)
# positive control: same, with pass 1's digest of the unit set to the corrupted bytes
lo_s = max(p for p in snap_ram if p <= S)
ram_pos = bytearray(snap_ram[lo_s])
ram_pos[S - lo_s:S - lo_s + SESSION_SIZE] = pos_ram_session
(snap / f"ram_{lo_s:08x}_pos.bin").write_bytes(ram_pos)

meta = dict(elf=str(elf_path), session=S, sig=SIG, place=place, unit_len=ln, unit_id=uid, J=J,
            target_step=target_step, g_faults_addr=syms["g_faults"], g_faults=g0,
            fault_detected=syms["fault_detected"], run_unit=syms["run_unit"],
            stubs={fn: [syms[fn], (stubs_dir / f"{st}.bin").stat().st_size] for fn, st in PATCHES.items()},
            F_words=[Fm[i:i + 4].hex() for i in range(0, ln, 32)],
            # The unit's bytes for glitch_sweep.py --replay: as pass 1
            # computed it (C) and corrupted (F), plain and as written to sig
            # (masked where the release is).
            unit_clean=C.hex(), unit_corrupted=F.hex(),
            unit_clean_written=Cm.hex(), unit_corrupted_written=Fm.hex())
(out_dir / "meta.json").write_text(json.dumps(meta, indent=1))


sim_elf = read_only_code_elf(elf_path, out_dir / "sim.elf")


def config(name, success, failure, ram_override=None):
    regs = []
    for lo, size, path in regions:
        if ram_override and lo == lo_s:
            path = ram_override
        regs.append(f'    {{ address: "0x{lo:08x}", size: "0x{size:x}", file: "{path}", force_overwrite: true }},')
    regs.append(f'    {{ address: "0x{HARN:08x}", size: "0x{HARN_SIZE:x}", file: "snap/harness_fault.bin" }},')
    patches = [f'    {{ address: "0x{syms[fn]:08x}", file: "{stubs_dir}/{st}.bin" }},' for fn, st in PATCHES.items()]
    text = f"""// generated by prephase.py: {name}
{{
  elf: "{sim_elf}",
  no_check: true,
  max_instructions: {MAX_INSN},
  initial_registers: {{ PC: "slh_sign_step", R0: "0x{S:08x}", SP: "0x{SP0:08x}", LR: "slh_sign_finish+1" }},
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


trap = f'"0x{syms["slh_sign_finish"]:08x}"'
leak = [f'      {{ address: {trap}, expected_memory: [ {{ address: "0x{SIG + place + 32 * b:08x}", data_u32: "0x{struct.unpack("<I", Fm[32 * b:32 * b + 4])[0]:08x}" }} ] }},'
        for b in range((ln + 31) // 32)]
fail = [f'      {{ address: {trap} }},']
config("leak", leak, fail)
config("leak_positive", leak, fail, ram_override=f"snap/ram_{lo_s:08x}_pos.bin")
# Silent: refused, the count unchanged, and (SLH_COUNT_REFUSALS) no
# detection left pending for the next slh_sign_begin to count.
pending = (f', {{ address: "0x{syms["g_pending"]:08x}", data_u32: "0x00000000" }}'
           if "g_pending" in syms else "")
silent = [f'      {{ address: {trap}, expected_registers: {{ R0: "0xffffffff" }}, '
          f'expected_memory: [ {{ address: "0x{syms["g_faults"]:08x}", data_u32: "0x{g0:08x}" }}{pending} ] }},']
config("silent", silent, fail + [f'      {{ address: "0x{syms["fault_detected"]:08x}" }},'])
# The same leak property for glitch_sweep.py (the deterministic sweep).
leak_words = [
    [SIG + place + 32 * b, struct.unpack("<I", Fm[32 * b : 32 * b + 4])[0]]
    for b in range((ln + 31) // 32)
]
sweep = dict(
    elf=str(sim_elf),
    regions=[[lo, size, path, True] for lo, size, path in regions]
    + [[HARN, HARN_SIZE, "snap/harness_fault.bin", False]],
    positive_region=[lo_s, f"snap/ram_{lo_s:08x}_pos.bin"],
    patches=[[syms[fn], f"{stubs_dir}/{st}.bin"] for fn, st in PATCHES.items()],
    regs=dict(pc=syms["slh_sign_step"], r0=S, sp=SP0, lr=syms["slh_sign_finish"] | 1),
    trap=syms["slh_sign_finish"],
    leak=leak_words,
    max_instructions=MAX_INSN,
    stubs=[
        [syms[fn], syms[fn] + (stubs_dir / f"{st}.bin").stat().st_size]
        for fn, st in PATCHES.items()
    ],
)
(out_dir / "sweep.json").write_text(json.dumps(sweep, indent=1))
print(f"unit id {uid}, place {place}, {ln} B; configs in {out_dir}")
