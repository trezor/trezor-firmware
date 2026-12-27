#!/usr/bin/env python3
"""The signers in their world, as the image runs them: the secure benchmark's
entry (slh_secure_bench.c, slh_bench_local) in the world's own ELF, on the
world's own stack section, in Unicorn (layer 2 of the fault tests:
fisim/README.md). The HASH peripheral is the engine model of
hw_wots_unicorn.py (SHA-256 of the bytes written, the flags always ready),
the RNG a stand-in; a world without the peripheral computes its SHA-2 in
its own code.

  stack_scrub_unicorn.py <secmon.elf|kernel.elf|firmware.elf>
                         [<variant>:<params> ...] [--caller BYTES]
                         [--ops keygen,sign,redundant,verify]
                                          (make stack_scrub_unicorn ELF=...)

The world: secmon (T3W1, T3T2), the kernel of a model that signs there
(T3B1, T3T1) or the coreapp (T2T1, T2B1), told by the image itself
(SLH_SECURE_OP_WHERE). The call starts where that world's caller stands:
64 B below the stack's top for an smcall, 256 B for a syscall, 4 KB for the
coreapp, which calls from inside MicroPython (--caller sets it; the
coreapp's depth is an estimate: on T2B1 a scrub of 12 KB below the call ran
off the 16 KB stack, and signatures 10 KB deep did not).

What is checked, per operation:
  the stack    painted below the caller's frame; the deepest byte used,
               and what is left of the section under it. A write below the
               section is an overflow (the T2B1 crash, found on hardware).
  the scrub    when the call returns every byte below the caller's frame is
               the paint (not used) or zero (scrubbed). Any other byte is
               what the signer left: a hash state, a PRF output, a chain
               value.
  the result   keygen, a signature, a redundant signature in steps and its
               verification succeed.

Operations on 128s (0), for the C signer's SHA-2 variant and the Rust
signer's in this image unless given (variant:params): on the HASH
peripheral (3, 11) or in software (5 or 1, 8). Exits 1 on a residue, an
overflow or a failed operation.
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
# The caller's depth below the stack's top, by SLH_SECURE_OP_WHERE: the
# kernel's syscall (1), secmon's smcall (2), the coreapp inside MicroPython
# (4).
WORLDS = {1: ("kernel", 256), 2: ("secmon", 64), 4: ("coreapp", 4096)}
GUARD = 0x4000  # below the stack section: a write there is an overflow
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
        self.caller, self.overflow = 64, None
        self.uc.hook_add(
            UC_HOOK_MEM_WRITE, self.on_guard, begin=self.lo - GUARD, end=self.lo - 1
        )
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
        # The system timer as the world's init leaves it: slh_bench_local
        # sets the idle timeout on it, and without one it ends a session as
        # the operation leaves (fails closed), so no stepped signature.
        if "systimer_init" in self.syms:
            self.uc.reg_write(UC_ARM_REG_SP, (self.hi - self.caller) & ~7)
            self.uc.reg_write(UC_ARM_REG_LR, RET | 1)
            self.uc.emu_start(self.syms["systimer_init"] | 1, RET, count=100_000)

    def map(self, addr, size):
        a = addr & ~(PAGE - 1)
        while a < addr + size:
            if a not in self.mapped:
                self.uc.mem_map(a, PAGE)
                self.mapped.add(a)
            a += PAGE

    def on_unmapped(self, uc, access, addr, size, value, _):
        if self.lo - GUARD <= addr < self.lo and self.overflow is None:
            self.overflow = addr
        self.map(addr, size)  # other peripherals: plain memory
        return True

    def on_guard(self, uc, access, addr, size, value, _):
        # A write below the stack section, from a frame that ran off it (the
        # stack pointer is there too: not another world's data).
        if self.overflow is None and uc.reg_read(UC_ARM_REG_SP) < self.lo:
            self.overflow = addr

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
        top = (self.hi - self.caller) & ~7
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
        cut = max(0, self.scrub_sp - SCRUB_FRAME - self.lo)
        residue = [
            i for i in range(cut) if left[i] not in (PAINT, 0) and after[i] == left[i]
        ]
        return r, n - used, len(residue), (n - residue[0]) if residue else 0


def run(m, variant, params, ops):
    wb = m.run_once((OPS["WORK_BYTES"], variant, params, 0, 0), scrub=True)[0]
    if not 0 < wb <= WORK_SIZE:
        return None
    res = {}

    def op(name, code):
        r, depth, res_n, res_at = m.call(code, variant, params, WORK, wb)
        d, n, at = res.get(name, (0, 0, 0))
        res[name] = (max(d, depth), n + res_n, max(at, res_at))
        return r

    ok = op("keygen", OPS["KEYGEN"]) == 1  # the others need its key
    if "sign" in ops:
        ok &= op("sign", OPS["SIGN"]) == 1
    if "redundant" in ops:
        total = op("redundant", OPS["SIGN_BEGIN"] | REDUNDANT)
        for _ in range(400):
            r = op("redundant", OPS["SIGN_STEP"])
            if r == 0 or r >= total:
                break
        ok &= op("redundant", OPS["SIGN_FINISH"]) == 1
    if "verify" in ops and ("sign" in ops or "redundant" in ops):
        ok &= op("verify", OPS["VERIFY"]) == 1
    res["ok"] = ok
    return res


def option(argv, name, default):
    if name not in argv:
        return default
    i = argv.index(name)
    argv.pop(i)
    return argv.pop(i)


def main():
    argv = sys.argv[1:]
    caller = option(argv, "--caller", None)
    ops = option(argv, "--ops", "keygen,sign,redundant,verify").split(",")
    m = Machine(argv[0])
    pairs = [tuple(int(x) for x in a.split(":")) for a in argv[1:]]
    if not pairs:
        # This image's SHA-2 variant of the C signer and of the Rust one: on
        # the HASH peripheral, else in software.
        for candidates in ((3, 5, 1), (11, 8)):
            for v in candidates:
                wb, _ = m.run_once((OPS["WORK_BYTES"], v, 0, 0, 0), scrub=True)
                if 0 < wb <= WORK_SIZE:
                    pairs.append((v, 0))
                    break
    # The world, from a variant the image has (an unknown one answers 0).
    where = 0
    for v, p in pairs:
        where = where or m.run_once((OPS["WHERE"], v, p, 0, 0), scrub=True)[0]
    world, m.caller = WORLDS.get(where, (f"world {where}", 64))
    if caller is not None:
        m.caller = int(caller)
    _, left = m.run_once((OPS["WHERE"], 0, 0, 0, 0), scrub=True)
    reach = len(left) - next((i for i, b in enumerate(left) if b != PAINT), len(left))
    section = m.hi - m.lo
    print(
        f"{world}: stack section {section:,} B, the call {m.caller:,} B below its top; "
        f"the scrub reaches {reach:,} B below the call"
    )
    failed = m.overflow is not None
    for v, p in pairs:
        t = time.time()
        res = run(m, v, p, ops)
        if res is None:
            print(f"variant {v} params {p}: not in this build")
            continue
        for name in ("keygen", "sign", "redundant", "verify"):
            if name not in res:
                continue
            d, n, at = res[name]
            verdict = (
                "ok"
                if n == 0
                else f"RESIDUE: {n:,} B left, the deepest {at:,} B below the call"
            )
            failed |= n != 0
            print(
                f"variant {v:2d} params {p} {name:9s}: deepest {d:6,d} B, "
                f"{section - m.caller - d:6,d} B of the stack left; after the scrub: {verdict}"
            )
        if not res["ok"]:
            print(f"variant {v} params {p}: an operation FAILED")
            failed = True
        print(f"  ({time.time() - t:.0f} s)", flush=True)
    if m.overflow is not None:
        print(
            f"STACK OVERFLOW: a write at 0x{m.overflow:08x}, below the stack section "
            f"(0x{m.lo:08x})"
        )
        failed = True
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
