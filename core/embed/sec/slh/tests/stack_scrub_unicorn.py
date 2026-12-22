#!/usr/bin/env python3
"""The secure benchmark's stack scrub (slh_secure_bench.c, slh_bench_local)
against what the signers leave on the stack, in a T3W1 secmon, in Unicorn
with the engine model of hw_wots_unicorn.py (SHA-256 of the bytes written,
the flags always ready) and a stand-in RNG.

  stack_scrub_unicorn.py <secmon.elf> [<variant>:<params> ...]
                                          (make stack_scrub_unicorn ELF=...)

The call runs on secmon's own stack section, as an smcall does: the stack
is painted below the caller's frame, each operation goes through
slh_bench_local, and when it returns every byte below the caller's frame
must be the paint (not used) or zero (scrubbed). Any other byte is what the
signer left: a hash state, a PRF output, a chain value. Also reported: the
deepest stack each operation used (slh_bench_local's call included), with
the scrub left out, and how deep the scrub reached.

Operations, for C SHA-2 on the HASH peripheral (3) and the Rust signer's
(11) on 128s (0) unless given: keygen, a signature (top tree cached), a
redundant signature in steps, verification. Exits 1 on a residue.
"""

import hashlib
import struct
import sys
import time

from elftools.elf.elffile import ELFFile
from unicorn import (
    UC_ARCH_ARM,
    UC_HOOK_CODE,
    UC_HOOK_MEM_READ,
    UC_HOOK_MEM_UNMAPPED,
    UC_HOOK_MEM_WRITE,
    UC_MODE_MCLASS,
    UC_MODE_THUMB,
    Uc,
)
from unicorn.arm_const import (
    UC_ARM_REG_LR,
    UC_ARM_REG_PC,
    UC_ARM_REG_R0,
    UC_ARM_REG_R1,
    UC_ARM_REG_SP,
)

HASH = 0x520C0400  # HASH_BASE_S
RET = 0x7F000000
WORK = 0x70200000
WORK_SIZE = 0x20000
PAGE = 0x1000
PAINT = 0xA5
CALLER = 64  # the smcall dispatch's frame above slh_bench_local
SCRUB_FRAME = 32  # the scrub routine's saved registers, not the signers'
OPS = dict(
    WHERE=7,
    WORK_BYTES=0,
    KEYGEN=2,
    SIGN=3,
    VERIFY=5,
    SIGN_BEGIN=12,
    SIGN_STEP=13,
    SIGN_FINISH=14,
)
REDUNDANT = 0x10000


class Machine:
    def __init__(self, path):
        self.elf = ELFFile(open(path, "rb"))
        self.uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        self.mapped = set()
        for seg in self.elf.iter_segments():
            if seg["p_type"] == "PT_LOAD" and seg["p_memsz"]:
                self.map(seg["p_vaddr"], seg["p_memsz"])
                self.uc.mem_write(seg["p_vaddr"], seg.data())
        syms = list(self.elf.get_section_by_name(".symtab").iter_symbols())
        self.syms = {
            s.name: s["st_value"] & ~1
            for s in syms
            if s.name and s["st_info"]["type"] == "STT_FUNC"
        }
        objs = {s.name: s["st_value"] for s in syms if s.name}
        self.lo, self.hi = objs["_stack_section_start"], objs["_stack_section_end"]
        self.map(self.lo, self.hi - self.lo)
        self.ram = [
            (seg["p_vaddr"], seg["p_memsz"])
            for seg in self.elf.iter_segments()
            if seg["p_type"] == "PT_LOAD"
            and seg["p_memsz"]
            and seg["p_flags"] & 2
            and not seg["p_flags"] & 1
        ]
        self.ram += [(self.lo, self.hi - self.lo), (WORK, WORK_SIZE)]
        self.map(RET, PAGE)
        self.map(WORK, WORK_SIZE)
        self.map(HASH & ~(PAGE - 1), PAGE)
        self.buf, self.words, self.hr, self.saved, self.rng = (
            b"",
            0,
            [0] * 8,
            [],
            0x12345678,
        )
        self.skip_scrub, self.scrub_sp = False, None
        self.uc.hook_add(UC_HOOK_MEM_UNMAPPED, self.on_unmapped)
        self.uc.hook_add(UC_HOOK_MEM_WRITE, self.on_write, begin=HASH, end=HASH + 0x3FF)
        self.uc.hook_add(UC_HOOK_MEM_READ, self.on_read, begin=HASH, end=HASH + 0x3FF)
        for f in ("rng_fill_buffer", "rng_fill_buffer_strong"):
            if f in self.syms:
                self.uc.hook_add(
                    UC_HOOK_CODE, self.on_rng, begin=self.syms[f], end=self.syms[f]
                )
        if "stack_scrub" in self.syms:
            a = self.syms["stack_scrub"]
            self.uc.hook_add(UC_HOOK_CODE, self.on_scrub, begin=a, end=a)

    def map(self, addr, size):
        a = addr & ~(PAGE - 1)
        while a < addr + size:
            if a not in self.mapped:
                self.uc.mem_map(a, PAGE)
                self.mapped.add(a)
            a += PAGE

    def on_unmapped(self, uc, access, addr, size, value, _):
        self.map(addr, size)  # other peripherals: plain memory
        return True

    def on_write(self, uc, access, addr, size, value, _):
        off = addr - HASH
        if off == 0x00 and value & 4:  # CR: INIT
            self.buf, self.words = b"", 0
        elif off == 0x04:  # DIN
            self.buf += struct.pack("<I", value & 0xFFFFFFFF)
            self.words += 1
        elif off == 0x08 and value & 0x100:  # STR: DCAL
            nblw = value & 0x1F
            data = (
                self.buf if nblw == 0 else self.buf[: len(self.buf) - (4 - nblw // 8)]
            )
            self.hr = list(struct.unpack(">8I", hashlib.sha256(data).digest()))
        elif off == 0xF8 and value < len(self.saved):  # CSR0: a context back
            self.buf, self.words = self.saved[value]

    def on_read(self, uc, access, addr, size, value, _):
        off = addr - HASH
        v = 0
        if off == 0x24:  # SR: DINIS | DCIS, not busy
            v = 3
        elif 0x0C <= off < 0x2C:
            v = self.hr[(off - 0x0C) // 4]
        elif off == 0xF8:  # CSR0: a context saved, by its number
            self.saved.append((self.buf, self.words))
            v = len(self.saved) - 1
        uc.mem_write(addr, struct.pack("<I", v))

    def on_rng(self, uc, addr, size, _):
        buf, n = uc.reg_read(UC_ARM_REG_R0), uc.reg_read(UC_ARM_REG_R1)
        out, x = bytearray(), self.rng
        while len(out) < n:
            x ^= (x << 13) & 0xFFFFFFFF
            x ^= x >> 17
            x ^= (x << 5) & 0xFFFFFFFF
            out += struct.pack("<I", x)
        self.rng = x
        uc.mem_write(buf, bytes(out[:n]))
        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    def on_scrub(self, uc, addr, size, _):
        self.scrub_sp = uc.reg_read(UC_ARM_REG_SP)  # slh_bench_local's frame is above
        if self.skip_scrub:
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    def snapshot(self):
        mem = [(lo, bytes(self.uc.mem_read(lo, n))) for lo, n in self.ram]
        return mem, (self.buf, self.words, list(self.hr), list(self.saved), self.rng)

    def restore(self, snap):
        mem, (self.buf, self.words, hr, saved, self.rng) = snap
        self.hr, self.saved = list(hr), list(saved)
        for lo, data in mem:
            self.uc.mem_write(lo, data)

    def run_once(self, args, scrub):
        """slh_bench_local(args) from secmon's stack: r0 and the bytes below
        the caller's frame afterwards (painted before)."""
        self.skip_scrub = not scrub
        top = (self.hi - CALLER) & ~7
        sp = top - 8  # the fifth argument (work_len) on the stack
        self.uc.mem_write(self.lo, bytes([PAINT]) * (sp - self.lo))
        self.uc.mem_write(sp, struct.pack("<II", args[4] & 0xFFFFFFFF, 0))
        for i, a in enumerate(args[:4]):
            self.uc.reg_write(UC_ARM_REG_R0 + i, a & 0xFFFFFFFF)
        self.uc.reg_write(UC_ARM_REG_SP, sp)
        self.uc.reg_write(UC_ARM_REG_LR, RET | 1)
        self.uc.emu_start(self.syms["slh_bench_local"] | 1, RET, timeout=1800 * 1000000)
        assert self.uc.reg_read(UC_ARM_REG_PC) == RET, "slh_bench_local did not return"
        return self.uc.reg_read(UC_ARM_REG_R0), bytes(
            self.uc.mem_read(self.lo, sp - self.lo)
        )

    def call(self, *args):
        """The operation twice from the same state: without the scrub (what
        it leaves: the deepest byte it used) and with it (what remains of
        that). A residue: a nonzero byte the operation left below
        slh_bench_local's own frame that is still there after the scrub.
        (r0, deepest, residue count, the deepest residue's depth)."""
        snap = self.snapshot()
        _, left = self.run_once(args, scrub=False)
        self.restore(snap)
        self.scrub_sp = None
        r, after = self.run_once(args, scrub=True)
        assert self.scrub_sp is not None, "slh_bench_local did not scrub"
        n = len(left)
        used = next((i for i, b in enumerate(left) if b != PAINT), n)
        # below slh_bench_local's own frame and the scrub routine's saved
        # registers (where the scrub starts)
        cut = self.scrub_sp - SCRUB_FRAME - self.lo
        residue = [
            i for i in range(cut) if left[i] not in (PAINT, 0) and after[i] == left[i]
        ]
        return r, n - used, len(residue), (n - residue[0]) if residue else 0


def run(m, variant, params):
    wb = m.run_once((OPS["WORK_BYTES"], variant, params, 0, 0), scrub=True)[0]
    if not 0 < wb <= WORK_SIZE:
        return None
    res = {}

    def op(name, code):
        r, depth, res_n, res_at = m.call(code, variant, params, WORK, wb)
        d, n, at = res.get(name, (0, 0, 0))
        res[name] = (max(d, depth), n + res_n, max(at, res_at))
        return r

    ok = op("keygen", OPS["KEYGEN"]) == 1
    ok &= op("sign", OPS["SIGN"]) == 1
    total = op("redundant", OPS["SIGN_BEGIN"] | REDUNDANT)
    for _ in range(400):
        r = op("redundant", OPS["SIGN_STEP"])
        if r == 0 or r >= total:
            break
    ok &= op("redundant", OPS["SIGN_FINISH"]) == 1
    ok &= op("verify", OPS["VERIFY"]) == 1
    res["ok"] = ok
    return res


def main():
    m = Machine(sys.argv[1])
    pairs = [tuple(int(x) for x in a.split(":")) for a in sys.argv[2:]] or [
        (3, 0),
        (11, 0),
    ]
    _, left = m.run_once((OPS["WHERE"], 0, 0, 0, 0), scrub=True)
    reach = len(left) - next((i for i, b in enumerate(left) if b != PAINT), len(left))
    print(
        f"stack section {m.hi - m.lo:,} B; the scrub reaches {reach:,} B below the call"
    )
    failed = False
    for v, p in pairs:
        t = time.time()
        res = run(m, v, p)
        if res is None:
            print(f"variant {v} params {p}: not in this build")
            continue
        for name in ("keygen", "sign", "redundant", "verify"):
            d, n, at = res[name]
            verdict = (
                "ok"
                if n == 0
                else f"RESIDUE: {n:,} B left, the deepest {at:,} B below the call"
            )
            failed |= n != 0
            print(
                f"variant {v:2d} params {p} {name:9s}: deepest {d:6,d} B; after the scrub: {verdict}"
            )
        if not res["ok"]:
            print(f"variant {v} params {p}: an operation FAILED")
            failed = True
        print(f"  ({time.time() - t:.0f} s)", flush=True)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
