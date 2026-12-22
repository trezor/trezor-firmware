#!/usr/bin/env python3
"""The Rust signer's WOTS-key routine on the HASH peripheral as secmon has it
(rust/trezor-slh, hash::stm32_hash: Stm32Hash::wots_chains), run in Unicorn
with a model of the engine: SHA-256 of the bytes written, NBLW, the flags
always ready.

  hw_wots_unicorn.py <secmon.elf>        (make hw_wots_unicorn ELF=...)

For every instance of the routine in the image (a glue instance each):

- its chain ends against the scheme, for a full key in index order and in
  shuffled orders, a key of PRF outputs only (0 steps) and a short one;
- no word of SK.seed or of a chain value below its end on the stack the
  routine used when it returns (the value is in registers; a spill is the
  compiler's choice, and the routine's frame is wiped after it), nor in a
  register;
- reported: instructions per digest, split at the engine's two waits (what
  runs while the engine is idle is what the device waits for).

And where the glue has the hash-level known answers (not SLH_RUST_GLUE=min):
the WOTS key through the glue, and no secret word on the stack below the
backend's WOTS leaf slot when it returns (the slot must not leave SK.seed in
its registers for the functions it calls to save).

The routine is called by its Rust ABI as the compiler made it: ctx, order
(pointer, length), tops (pointer; its length on the stack). Exits 1 on a
wrong chain end or a secret word left.
"""

import hashlib
import random
import re
import struct
import sys
from pathlib import Path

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
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_SP

HASH = 0x520C0400  # HASH_BASE_S
STACK_TOP = 0x7000F000
RET = 0x7F000000
RAM = 0x70200000
PAGE = 0x1000
HERE = Path(__file__).resolve().parent


class Machine:
    """The image's segments, a stack, and the engine at HASH."""

    def __init__(self, path):
        self.elf = ELFFile(open(path, "rb"))
        self.uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        self.mapped = set()
        for seg in self.elf.iter_segments():
            if seg["p_type"] == "PT_LOAD" and seg["p_memsz"]:
                self.map(seg["p_vaddr"], seg["p_memsz"])
                self.uc.mem_write(seg["p_vaddr"], seg.data())
        self.map(STACK_TOP - 0x20000, 0x21000)
        self.map(RET, PAGE)
        self.map(RAM, 4 * PAGE)
        self.map(HASH, 0x400)
        self.syms = {
            s.name: s["st_value"] & ~1
            for s in self.elf.get_section_by_name(".symtab").iter_symbols()
            if s.name and s["st_info"]["type"] == "STT_FUNC"
        }
        self.objs = {
            s.name: s["st_value"]
            for s in self.elf.get_section_by_name(".symtab").iter_symbols()
            if s.name and s["st_info"]["type"] == "STT_OBJECT"
        }
        self.buf, self.words, self.hr, self.saved = b"", 0, [0] * 8, []
        self.events = []  # (kind, instructions so far)
        self.insns = 0
        self.min_sp = self.entry_sp = STACK_TOP
        self.watch = None
        self.uc.hook_add(UC_HOOK_MEM_UNMAPPED, self.on_unmapped)
        self.uc.hook_add(UC_HOOK_MEM_WRITE, self.on_write, begin=HASH, end=HASH + 0x3FF)
        self.uc.hook_add(UC_HOOK_MEM_READ, self.on_read, begin=HASH, end=HASH + 0x3FF)
        self.uc.hook_add(UC_HOOK_CODE, self.on_code)

    def map(self, addr, size):
        a = addr & ~(PAGE - 1)
        while a < addr + size:
            if a not in self.mapped:
                self.uc.mem_map(a, PAGE)
                self.mapped.add(a)
            a += PAGE

    def on_unmapped(self, uc, access, addr, size, value, _):
        self.map(addr, size)  # other peripherals (the clock): plain memory
        return True

    def on_write(self, uc, access, addr, size, value, _):
        off = addr - HASH
        if off == 0x00 and value & 4:  # CR: INIT
            self.buf, self.words = b"", 0
            self.events.append(("init", self.insns))
        elif off == 0x04:  # DIN
            self.buf += struct.pack("<I", value & 0xFFFFFFFF)
            self.words += 1
            if self.words == 17:
                self.events.append(("w0", self.insns))
        elif off == 0x08 and value & 0x100:  # STR: DCAL
            nblw = value & 0x1F
            data = (
                self.buf if nblw == 0 else self.buf[: len(self.buf) - (4 - nblw // 8)]
            )
            self.hr = list(struct.unpack(">8I", hashlib.sha256(data).digest()))
            self.events.append(("dcal", self.insns))
        elif off == 0xF8 and value < len(self.saved):  # CSR0: a context back
            self.buf, self.words = self.saved[value]

    def on_read(self, uc, access, addr, size, value, _):
        off = addr - HASH
        v = 0
        if off == 0x24:  # SR: DINIS | DCIS, not busy
            self.events.append(("sr", self.insns))
            v = 3
        elif 0x0C <= off < 0x2C:
            v = self.hr[(off - 0x0C) // 4]
        elif off == 0xF8:  # CSR0: a context saved, by its number
            self.saved.append((self.buf, self.words))
            v = len(self.saved) - 1
        uc.mem_write(addr, struct.pack("<I", v))

    def on_code(self, uc, addr, size, _):
        self.insns += 1
        sp = uc.reg_read(UC_ARM_REG_SP)
        self.min_sp = min(self.min_sp, sp)
        w = self.watch
        if w is not None:
            if w["state"] == 0 and addr == w["addr"]:
                w.update(state=1, ret=uc.reg_read(UC_ARM_REG_LR) & ~1, sp=sp)
                self.min_sp = sp
            elif w["state"] == 1 and addr == w["ret"] and sp == w["sp"]:
                w.update(state=2, hits=self.secrets_in(self.min_sp, sp, w["secrets"]))

    def secrets_in(self, lo, hi, secrets):
        """Offsets (from hi) of the stack words in lo..hi that are secret,
        and the registers that are."""
        mem = bytes(self.uc.mem_read(lo, hi - lo))
        words = struct.unpack(f"<{len(mem) // 4}I", mem)
        stack = [lo + 4 * k - hi for k, x in enumerate(words) if x in secrets]
        regs = [
            f"r{k}" for k in range(13) if self.uc.reg_read(UC_ARM_REG_R0 + k) in secrets
        ]
        if self.uc.reg_read(UC_ARM_REG_LR) in secrets:
            regs.append("lr")
        return stack, regs

    def call(self, addr, args, stack_args=()):
        sp = (STACK_TOP - 4 * len(stack_args)) & ~7
        for i, a in enumerate(stack_args):
            self.uc.mem_write(sp + 4 * i, struct.pack("<I", a & 0xFFFFFFFF))
        for i, a in enumerate(args):
            self.uc.reg_write(UC_ARM_REG_R0 + i, a & 0xFFFFFFFF)
        self.uc.reg_write(UC_ARM_REG_SP, sp)
        self.uc.reg_write(UC_ARM_REG_LR, RET | 1)
        self.entry_sp = self.min_sp = sp
        self.uc.emu_start(addr | 1, RET)
        return self.uc.reg_read(UC_ARM_REG_R0)


def chains_spec(seed, sk, prf_aw, chain_aw, order, steps):
    """The routine's specification: the chain ends by index, and the secret
    words it handles on the way (SK.seed and every chain value below its
    end: as little-endian words, as the engine returns them, and as the
    data words they are split into)."""
    block = struct.pack("<4I", *seed) + bytes(48)

    def digest(aw, i, h, v):
        adrs = bytearray(struct.pack("<6I", *aw))[:22]
        adrs[14:18] = struct.pack(">I", i)
        adrs[18:22] = struct.pack(">I", h)
        return hashlib.sha256(block + bytes(adrs) + v).digest()[:16]

    secrets = set()

    def note(v):
        le, be = struct.unpack("<4I", v), struct.unpack(">4I", v)
        secrets.update(le)
        secrets.update(be)
        secrets.update(
            ((le[k] >> 16) | (le[k + 1] << 16)) & 0xFFFFFFFF for k in range(3)
        )
        secrets.update(((le[k] >> 16) | (le[k] << 16)) & 0xFFFFFFFF for k in range(4))

    value = struct.pack("<4I", *sk)
    note(value)
    tops = {}
    for i in order:
        v = digest(prf_aw, i, 0, value)
        for h in range(steps):
            note(v)
            v = digest(chain_aw, i, h, v)
        tops[i] = v
    secrets.discard(0)
    return tops, secrets


def windows(events):
    """Per digest, the instructions of: A, the previous digest's last poll to
    the write that starts the engine (the 17th word); H1, from there to the
    poll for room; B, from that poll to DCAL; H2, from DCAL to the poll for
    the digest. The engine is idle in A and B."""
    digests, cur = [], None
    for kind, t in events:
        if kind == "init":
            cur = {"init": t, "sr": []}
            digests.append(cur)
        elif cur is not None:
            if kind == "sr":
                cur["sr"].append(t)
            else:
                cur.setdefault(kind, t)
    rows, done = [], None
    for d in digests:
        sr1, sr2 = d["sr"][0], d["sr"][-1]
        rows.append(
            {
                "A": d["w0"] - (done if done is not None else d["init"]),
                "H1": sr1 - d["w0"],
                "B": d["dcal"] - sr1,
                "H2": sr2 - d["dcal"],
            }
        )
        done = sr2
    return rows


def routine(m, name, addr):
    """The trials of one instance of the routine."""
    rng = random.Random(1)
    ok = True
    print(f"{name} at {addr:#x}")
    for trial, (chains, steps) in enumerate(
        ((35, 15), (35, 15), (35, 15), (5, 0), (7, 3))
    ):
        seed, sk, prf_aw, chain_aw = (
            [rng.getrandbits(32) for _ in range(n)] for n in (4, 4, 6, 6)
        )
        order = list(range(chains))
        if trial:
            rng.shuffle(order)
        tops_at = RAM + 0x200
        m.uc.mem_write(
            RAM, struct.pack("<22I", *seed, *sk, *prf_aw, *chain_aw, chains, steps)
        )
        m.uc.mem_write(RAM + 0x100, bytes(order))
        m.uc.mem_write(tops_at, bytes(16 * 40))
        m.events.clear()
        start = m.insns
        m.call(addr, (RAM, RAM + 0x100, chains, tops_at), (4 * chains,))
        want, secrets = chains_spec(seed, sk, prf_aw, chain_aw, order, steps)
        got = bytes(m.uc.mem_read(tops_at, 16 * chains))
        right = all(got[16 * i : 16 * i + 16] == want[i] for i in range(chains))
        digests = sum(1 for kind, _ in m.events if kind == "dcal")
        stack, regs = m.secrets_in(m.min_sp, m.entry_sp, secrets)
        good = right and digests == chains * (steps + 1) and not stack and not regs
        ok &= good
        print(
            f"  {chains} chains of {steps} steps, {'shuffled' if trial else 'index'} order:"
            f" {'ok' if right else 'WRONG CHAIN ENDS'}; {digests} digests,"
            f" {(m.insns - start) / max(1, digests):.1f} instructions each;"
            f" stack {m.entry_sp - m.min_sp} B, secret words left: {len(stack)}"
            f"{' at ' + ', '.join(map(hex, stack[:8])) if stack else ''};"
            f" in registers: {', '.join(regs) if regs else 'none'}"
        )
        if trial == 1 and right:
            rows = windows(m.events)
            per = steps + 1
            step = [r for k, r in enumerate(rows) if k % per >= 2]
            avg = {
                p: sum(r[p] for r in step) / len(step) for p in ("A", "H1", "B", "H2")
            }
            total = (m.insns - start) / chains
            print(
                f"    a step in a chain: {sum(avg.values()):.0f} instructions,"
                f" {avg['A'] + avg['B']:.0f} with the engine idle ({avg['A']:.0f} before the"
                f" seed block's hash, {avg['B']:.0f} before the last block's) and"
                f" {avg['H1'] + avg['H2']:.0f} while it hashes; a chain {total:.0f},"
                f" {total - per * sum(avg.values()):.0f} beyond its {per} steps"
            )
    return ok


def glue_entries(m):
    """(name, set_of, kat, module) of each glue instance with the known
    answers: the one instance by its entry points' names, several by their
    tables (the entries' order from slh_rust.h); module: the instance's
    module in sec, where its functions' names tell."""
    out = []
    if "slh_rust_kat" in m.syms and "slh_rust_set_of" in m.syms:
        out.append(
            ("the instance", m.syms["slh_rust_set_of"], m.syms["slh_rust_kat"], None)
        )
    header = (HERE / "../inc/sec/slh_rust.h").read_text()
    entries = []
    for macro in ("SLH_RUST_ENTRIES_MIN", "SLH_RUST_ENTRIES_FULL"):
        body = header[header.index(f"#define {macro}(F)") :]
        entries += re.findall(r"F\([^,]+,\s*(\w+),", body[: body.index("\n\n")])
    by_addr = {a: n for n, a in m.syms.items()}
    tables = [n for n in m.objs if re.fullmatch(r"SLH_RUST_VT_\d+", n)]
    for table in sorted(tables, key=lambda n: int(n.rsplit("_", 1)[1])):
        # slh_rust_info (8 bytes), then the entries.
        at = m.objs[table] + 8
        set_of, kat = (
            struct.unpack("<I", m.uc.mem_read(at + 4 * entries.index(e), 4))[0] & ~1
            for e in ("set_of", "kat")
        )
        module = re.search(
            r"\d+(slh_rust_[a-z_]+?)12slh_rust_kat", by_addr.get(kat, "")
        )
        out.append((table, set_of, kat, module.group(1) if module else None))
    return out


def leaf_slot(m, module):
    """The backend's WOTS leaf slot of a glue instance (the timed wrapper's
    where the instance counts cycles)."""
    names = [
        n
        for n in m.syms
        if "10stm32_hash" in n and "9wots_leaf" in n and "generic" not in n
    ]
    if module is not None:
        names = [n for n in names if f"{len(module)}{module}" in n]
    names.sort(key=lambda n: "Timed" not in n)
    return m.syms[names[0]] if names else None


def known_answers(m, name, set_of, kat, leaf):
    """The glue's hash-level known answers (the last is a WOTS key of 35
    chains), and the stack below the backend's WOTS leaf slot."""

    def adrsc(typ):  # layer 4, tree 0x0a0b0c0d0e, key pair 77
        return (
            bytes([4])
            + struct.pack(">Q", 0x0A0B0C0D0E)
            + bytes([typ])
            + struct.pack(">III", 77, 0, 0)
        )

    def words(b, n):
        return struct.unpack(f"<{n}I", b)

    pk, sk = bytes(range(16)), bytes(0x80 + i for i in range(16))
    prf_aw, chain_aw = (words(adrsc(t) + bytes(2), 6) for t in (5, 0))
    tops, secrets = chains_spec(
        words(pk, 4), words(sk, 4), prf_aw, chain_aw, range(35), 15
    )
    want = hashlib.sha256(
        pk + bytes(48) + adrsc(1) + b"".join(tops[i] for i in range(35))
    ).digest()[:16]
    out = RAM + 0x1000
    m.uc.mem_write(out, bytes(6 * 20))
    s = m.call(set_of, (11, 0))  # rust-sha2-hw, 128s
    if s == 0:
        print(f"{name}: no SHA-2 on the HASH peripheral")
        return True
    m.watch = {"state": 0, "addr": leaf, "secrets": secrets} if leaf else None
    n = m.call(kat, (s, out))
    got = bytes(m.uc.mem_read(out + 5 * 20, 16))
    right = n == 16 and got == want
    line = f"{name}: the known answers' WOTS key {'ok' if right else 'WRONG'}"
    ok = right
    if m.watch is not None:
        if m.watch["state"] != 2:
            line += "; the WOTS leaf slot did not return"
            ok = False
        else:
            stack, regs = m.watch["hits"]
            line += (
                f"; when its WOTS leaf slot returns, secret words on the stack below it:"
                f" {len(stack)}{' at ' + ', '.join(map(hex, stack[:8])) if stack else ''},"
                f" in registers: {', '.join(regs) if regs else 'none'}"
            )
            ok &= not stack and not regs
    m.watch = None
    print(line)
    return ok


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    m = Machine(sys.argv[1])
    # The routine's instances (Rust v0 names: the method of
    # hash::stm32_hash's Stm32Hash<the glue instance's registers>).
    routines = sorted(
        (a, n)
        for n, a in m.syms.items()
        if "10stm32_hash" in n and "11wots_chains" in n and "wipe_frame" not in n
    )
    if not routines:
        sys.exit(
            "no Stm32Hash::wots_chains in the image (a build without the Rust signer on the HASH peripheral)"
        )
    ok = True
    for addr, name in routines:
        instance = re.search(r"\d+(slh_rust\w*?)2hw4Mmio", name)
        ok &= routine(
            m, f"wots_chains of {instance.group(1) if instance else name}", addr
        )
    entries = glue_entries(m)
    if not entries:
        print(
            "no hash-level known answers in the glue (SLH_RUST_GLUE=min): the leaf slot's stack not checked"
        )
    for name, set_of, kat, module in entries:
        ok &= known_answers(
            m,
            name + (f" ({module})" if module else ""),
            set_of,
            kat,
            leaf_slot(m, module),
        )
    print("all ok" if ok else "FAILED")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
