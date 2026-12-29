#!/usr/bin/env python3
"""Attacks on a whole signature, replayed on the compiled image (an optional
test, by hand): the secure benchmark's entry in the world's ELF, run in
Unicorn as stack_scrub_unicorn.py runs it (the real signer, the HASH
peripheral's engine model, the RNG stand-in). For each demonstration, one
image with the countermeasure and one without: a clean redundant signature
(128s, the C signer on the HASH peripheral, the top tree cached) and the
same signature with the fault injected, the bytes that differ, whether the
signer released it, and whether it verifies (the image's own verifier, the
fault no longer injected: an honest verifier).

  r-twice       the copy of R out of PRF_msg skipped at begin (one
                instruction, `bl memcpy`, slh_msg.c): R stays at its poison,
                a6 a6 ... a6, a value the attacker knows. Without SLH_R_TWICE both passes and the
                verifier take it: a signature that verifies, with an R the
                attacker can grind messages against (hardening.md H2). With it,
                pass 2 derives R again and refuses.
  decode-twice  the checksum's shift (`csum <<= shift`, slh_sign.c) skipped
                at every execution: in both passes and in the final
                verification, so they all agree. Without SLH_DECODE_TWICE
                the signature leaves with a checksum chain value below the
                signed one (attacks.md: the leak one signature suffices
                for), and an honest verifier rejects it. With it, the second
                decoding disagrees and the signer refuses.

  demo_attacks_unicorn.py <demo> [--build] [--out DIR]
                          [--on <secmon.elf>] [--off <secmon.elf>]
                                    (make demo_attacks DEMO=<demo> [DEMO_ARGS=...])

--build builds the two T3W1 secmon images (xtask, about 5 minutes each)
into DIR/<demo>-on and -off; --on/--off take images built otherwise.
Needs Unicorn, pyelftools and the ARM toolchain (nix-shell). Exits 1 if the
demonstration does not reproduce.
"""

import os
import pathlib
import re
import shutil
import subprocess
import sys

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_PC

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # python -I
from stack_scrub_unicorn import OPS, REDUNDANT, WORK, WORK_SIZE, Machine  # noqa: E402

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[4]
SLH = ROOT / "core/embed/sec/slh"
VARIANT, PARAMS = 3, 0  # the C signer on the HASH peripheral, 128s
N, K, A, D, LEN, LEN1, H = 16, 14, 12, 7, 35, 32, 9  # 128s
SIG_BYTES = N + K * (A + 1) * N + D * (LEN + H) * N

DEMOS = {
    "r-twice": dict(
        on="SLH_COUNT_REFUSALS=1 SLH_R_TWICE=1",
        off="SLH_COUNT_REFUSALS=1 SLH_R_TWICE=0",
        file="slh_msg.c",
        after="hmac_sha256_Final(&h, out);",  # PRF_msg's SHA-2 branch
        marker="memcpy(r, out, n);",
        insn=r"bl\s+[0-9a-f]+ <memcpy>",
        every=False,
    ),
    "decode-twice": dict(
        on="SLH_COUNT_REFUSALS=1",
        off="SLH_COUNT_REFUSALS=1 SLH_DECODE_TWICE=0",
        file="slh_sign.c",
        marker="csum <<= shift;",
        insn=r"lsls?(\.w)?\s",
        every=True,
    ),
}


def option(argv, name, default=None):
    if name not in argv:
        return default
    i = argv.index(name)
    argv.pop(i)
    return argv.pop(i)


def tool(name):
    path = shutil.which(name)
    if path is None:
        sys.exit(f"{name} not found: run in nix-shell (the ARM toolchain)")
    return path


def build(defines, target, log):
    env = dict(os.environ, SLH_DEFINES_SECURE=defines, CARGO_TARGET_DIR=str(target))
    log.parent.mkdir(parents=True, exist_ok=True)
    print(f"building the T3W1 secmon ({defines}), log {log}", flush=True)
    with open(log, "w") as f:
        r = subprocess.run(
            [
                "cargo",
                "xtask",
                "build",
                "secmon",
                "-m",
                "T3W1",
                "--benchmark",
                "--bootloader-devel",
                "-p",
                "test",
            ],
            cwd=ROOT / "core" / "embed",
            env=env,
            stdout=f,
            stderr=subprocess.STDOUT,
        )
    if r.returncode != 0:
        sys.exit(f"the build failed (see {log})")
    return target / "artifacts" / "T3W1" / "secmon.elf"


def fault_sites(elf, demo):
    """The instructions of the fault: those matching the demo's pattern on
    the marker's source line (objdump -l: the line of inlined code is its
    own)."""
    src = (SLH / demo["file"]).read_text().splitlines()
    start = 0
    if "after" in demo:
        start = next(i for i, ln in enumerate(src) if demo["after"] in ln)
    line = next(
        i + 1 for i, ln in enumerate(src) if i >= start and demo["marker"] in ln
    )
    want = f"{demo['file']}:{line}"
    dis = subprocess.run(
        [tool("arm-none-eabi-objdump"), "-d", "-l", "--no-show-raw-insn", str(elf)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    sites, here = [], False
    for ln in dis.splitlines():
        m = re.match(r"^/\S+:(\d+)", ln)
        if m:
            here = ln.split()[0].endswith("/" + want)
            continue
        m = re.match(r"^\s*([0-9a-f]+):\s+(\S.*)$", ln)
        if here and m and re.match(demo["insn"], m.group(2)):
            sites.append(int(m.group(1), 16))
    return sites, want


def part(off):
    """The signature part an offset is in."""
    if off < N:
        return "R"
    off -= N
    if off < K * (A + 1) * N:
        return f"FORS tree {off // ((A + 1) * N)}"
    off -= K * (A + 1) * N
    layer, o = divmod(off, (LEN + H) * N)
    if o < LEN * N:
        c = o // N
        kind = "checksum" if c >= LEN1 else "message"
        return f"layer {layer} WOTS chain {c} ({kind})"
    return f"layer {layer} auth node {(o - LEN * N) // N}"


class Run:
    def __init__(self, elf, demo):
        self.m = Machine(str(elf))
        self.sites, self.where = fault_sites(elf, demo)
        self.every = demo["every"]
        self.hits, self.seen = 0, {}
        m = self.m
        self.wb = m.run_once((OPS["WORK_BYTES"], VARIANT, PARAMS, 0, 0), scrub=True)[0]
        assert 0 < self.wb <= WORK_SIZE, (
            "128s on the C signer's HASH variant not in this build"
        )
        assert (
            m.run_once((OPS["KEYGEN"], VARIANT, PARAMS, WORK, self.wb), scrub=True)[0]
            == 1
        )
        self.snap = m.snapshot()

    def skip(self, uc, addr, size, _):
        self.hits += 1
        self.seen[addr] = self.seen.get(addr, 0) + 1
        if self.every or self.seen[addr] == 1:
            uc.reg_write(UC_ARM_REG_PC, (addr + size) | 1)

    def sign(self, fault):
        m, wb = self.m, self.wb
        m.restore(self.snap)
        hooks = []
        self.hits, self.seen = 0, {}
        if fault:
            hooks = [
                m.uc.hook_add(UC_HOOK_CODE, self.skip, begin=a, end=a)
                for a in self.sites
            ]
        m.uc.ctl_flush_tb()  # blocks translated before a hook do not call it
        total = m.run_once(
            (OPS["SIGN_BEGIN"] | REDUNDANT, VARIANT, PARAMS, WORK, wb), scrub=True
        )[0]
        for _ in range(400):
            r = m.run_once((OPS["SIGN_STEP"], VARIANT, PARAMS, WORK, wb), scrub=True)[0]
            if r == 0 or r >= total:
                break
        released = (
            m.run_once((OPS["SIGN_FINISH"], VARIANT, PARAMS, WORK, wb), scrub=True)[0]
            == 1
        )
        for h in hooks:
            m.uc.hook_del(h)
        m.uc.ctl_flush_tb()
        sig = bytes(m.uc.mem_read(WORK + wb - SIG_BYTES, SIG_BYTES))
        verifies = (
            m.run_once((OPS["VERIFY"], VARIANT, PARAMS, WORK, wb), scrub=True)[0] == 1
        )
        return released, sig, verifies


def show(name, elf, demo_name, demo):
    print(f"\n=== {demo_name}, {name} ({demo[name]})")
    run = Run(elf, demo)
    if not run.sites:
        print(f"  the fault's instruction at {run.where} not found in the image")
        return None
    print(
        f"  fault: {len(run.sites)} instruction(s) at {run.where} "
        f"({', '.join(hex(a) for a in run.sites)}), "
        f"{'every execution' if demo['every'] else 'the first execution'}"
    )
    c_rel, clean, c_ver = run.sign(fault=False)
    f_rel, faulty, f_ver = run.sign(fault=True)
    print(f"  clean signature : released {c_rel}, verifies {c_ver}")
    print(
        f"  faulted         : released {f_rel}, verifies {f_ver}, "
        f"the fault hit {run.hits} time(s)"
    )
    if f_rel:
        diff = [i for i in range(SIG_BYTES) if clean[i] != faulty[i]]
        parts = []
        for i in diff:
            p = part(i)
            if p not in parts:
                parts.append(p)
        print(f"  {len(diff)} of {SIG_BYTES} bytes differ, in {len(parts)} part(s):")
        for p in parts[:6]:
            off = next(i for i in diff if part(i) == p)
            off -= off % N if p != "R" else off
            print(f"    {p:34s} clean   {clean[off : off + N].hex(' ')}")
            print(f"    {'':34s} faulted {faulty[off : off + N].hex(' ')}")
        if len(parts) > 6:
            print(f"    ... and {len(parts) - 6} more")
    return c_rel and c_ver, f_rel, f_ver, faulty


def main():
    argv = sys.argv[1:]
    out = pathlib.Path(
        option(argv, "--out", str(HERE / "out" / "demo_attacks"))
    ).resolve()
    on, off = option(argv, "--on"), option(argv, "--off")
    do_build = "--build" in argv
    if do_build:
        argv.remove("--build")
    if len(argv) != 1 or argv[0] not in DEMOS or not (do_build or (on and off)):
        sys.exit(__doc__)
    name = argv[0]
    demo = DEMOS[name]
    elfs = {}
    for side, given in (("on", on), ("off", off)):
        elfs[side] = (
            pathlib.Path(given).resolve()
            if given
            else build(
                demo[side],
                out / f"{name}-{side}" / "target",
                out / f"{name}-{side}" / "build.log",
            )
        )
    res_on = show("on", elfs["on"], name, demo)
    res_off = show("off", elfs["off"], name, demo)
    if res_on is None or res_off is None:
        sys.exit(1)
    clean_ok = res_on[0] and res_off[0]
    if name == "r-twice":
        expected = (
            (not res_on[1])
            and res_off[1]
            and res_off[2]
            and res_off[3][:N] == b"\xa6" * N
        )
        verdict = (
            "with SLH_R_TWICE refused; without it released, verifying, R = a6 ... a6"
        )
    else:
        expected = (not res_on[1]) and res_off[1] and not res_off[2]
        verdict = (
            "with SLH_DECODE_TWICE refused; without it released, and an honest "
            "verifier rejects it (a checksum chain value below the signed one)"
        )
    ok = clean_ok and expected
    print(f"\n{'as expected' if ok else 'NOT AS EXPECTED'}: {verdict}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
