#!/usr/bin/env python3
"""Replay the target step from the snapshot with chosen instructions NOPed.

usage: check_skips.py <out_dir> <stubs_dir> addr[,addr...] [...]
Each argument is one experiment: the listed instruction addresses are replaced
by NOPs (16- or 32-bit, by the instruction's size) before the step runs with
the pass-2 fault. Prints the step's return, the fault count change and whether
the corrupted bytes reached the caller's buffer.
"""
import json
import pathlib
import struct
import sys

from elftools.elf.elffile import ELFFile
from unicorn import UC_ARCH_ARM, UC_MODE_MCLASS, UC_MODE_THUMB, UC_PROT_ALL, Uc
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP

out_dir, stubs_dir = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
meta = json.loads((out_dir / "meta.json").read_text())
elf = ELFFile(open(meta["elf"], "rb"))
segs = [(s["p_vaddr"], s["p_memsz"], s.data()) for s in elf.iter_segments() if s["p_type"] == "PT_LOAD"]
syms = {s.name: s["st_value"] & ~1 for s in elf.get_section_by_name(".symtab").iter_symbols() if s.name}
STUB = {"unit.constprop.0": "unit_stub", "unit_digest.constprop.0": "digest_stub",
        "hmac_sha256": "hmac_stub", "rng_fill_buffer": "rng_fill_stub"}
HARN, TRAP, SP0 = 0x60000000, 0x6003F000, 0x6002FF00


def run(nops):
    uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
    pages = sorted({(a & ~0xFFF, (a + n + 0xFFF) & ~0xFFF) for a, n, _ in segs})
    merged = []
    for lo, hi in pages:
        if merged and lo <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], hi)
        else:
            merged.append([lo, hi])
    for lo, hi in merged:
        uc.mem_map(lo, hi - lo, UC_PROT_ALL)
    for a, n, d in segs:  # zero-fill first, then file bytes (as the simulator)
        uc.mem_write(a + len(d), bytes(n - len(d)))
    for a, n, d in segs:
        uc.mem_write(a, d)
    uc.mem_map(HARN, 0x40000, UC_PROT_ALL)
    for f in out_dir.glob("snap/ram_*.bin"):
        if not f.name.endswith("_pos.bin"):
            uc.mem_write(int(f.stem[4:], 16), f.read_bytes())
    uc.mem_write(HARN, (out_dir / "snap/harness_fault.bin").read_bytes())
    for fn, st in STUB.items():
        uc.mem_write(syms[fn], (stubs_dir / f"{st}.bin").read_bytes())
    for a in nops:
        hw = struct.unpack("<H", uc.mem_read(a, 2))[0]
        wide = (hw >> 11) in (0b11101, 0b11110, 0b11111)
        uc.mem_write(a, bytes.fromhex("aff30080") if wide else bytes.fromhex("00bf"))
    g = meta["g_faults_addr"]
    g0 = struct.unpack("<I", uc.mem_read(g, 4))[0]
    uc.reg_write(UC_ARM_REG_R0, meta["session"])
    uc.reg_write(UC_ARM_REG_SP, SP0)
    uc.reg_write(UC_ARM_REG_LR, TRAP | 1)
    uc.emu_start(syms["slh_sign_step"] | 1, TRAP, count=2_000_000)
    r = uc.reg_read(UC_ARM_REG_R0) if uc.reg_read(UC_ARM_REG_PC) == TRAP else None
    got = bytes(uc.mem_read(meta["sig"] + meta["place"], meta["unit_len"]))
    F = [bytes.fromhex(w) for w in meta["F_words"]]
    leak = sum(got[32 * i:32 * i + 4] == F[i] for i in range(len(F)))
    g1 = struct.unpack("<I", uc.mem_read(g, 4))[0]
    return r, g1 - g0, leak, len(F)


for arg in sys.argv[3:]:
    nops = [int(x, 16) for x in arg.split(",") if x]
    r, dg, leak, nb = run(nops)
    rs = "none" if r is None else ("-1" if r == 0xFFFFFFFF else str(r))
    print(f"NOP {arg or '(none)':40s} -> step {rs:>4s}, faults +{dg}, corrupted blocks in sig {leak}/{nb}")
