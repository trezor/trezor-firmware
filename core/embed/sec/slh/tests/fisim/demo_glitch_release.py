#!/usr/bin/env python3
"""The single-glitch attack on the per-unit check, replayed on the compiled
image (an optional test, by hand): one pass-2 unit corrupted as it is
computed (the attacker's data fault, as prephase.py sets it up), then one
glitch that skips the second pass's digest of the unit (the `bl unit_digest`
of run_unit's comparison, found by its source line). What reaches the
caller's buffer, in three T3W1 secmon images:

  control        every countermeasure on: nothing released (refused,
                 counted)
  copy-off       without the copy check (SLH_HARDEN_COPY=0): the corrupted
                 unit written, masked (noise to the caller until the final
                 verification, which refuses it)
  copy-mask-off  without the copy check and the masked release
                 (SLH_MASK_OUTPUT=0): the corrupted unit in plain bytes,
                 readable before the final verification refuses it

  demo_glitch_release.py [--build] [--out DIR] [--set 128s]
                         [--elf NAME=<secmon.elf> ...] [--sweep]
                                    (make demo_glitch_release [DEMO_ARGS=...])

--build builds the three images (xtask, about 5 minutes each) into
DIR/<name>/target; --elf NAME=PATH uses an image built otherwise (its
secmon.cc.json next to it), NAME one of the three. --sweep also runs the
deterministic single-glitch sweep (glitch_sweep.py) on each image and
replays every glitch that releases the unit. Needs Unicorn and pyelftools
(the make target runs it with them) and the ARM toolchain (nix-shell).
Exits 1 if the demonstration does not reproduce: the control releases the
unit, or an image without the countermeasures does not.
"""

import os
import pathlib
import re
import shutil
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[5]
CONFIGS = {
    "control": "SLH_COUNT_REFUSALS=1",
    "copy-off": "SLH_COUNT_REFUSALS=1 SLH_HARDEN_COPY=0",
    "copy-mask-off": "SLH_COUNT_REFUSALS=1 SLH_HARDEN_COPY=0 SLH_MASK_OUTPUT=0",
}
# What the replayed glitch must leave in the buffer, by image.
EXPECT = {
    "control": "zeros: nothing released",
    "copy-off": "the corrupted unit, as written",
    "copy-mask-off": "the corrupted unit, as written",
}
# The second pass's digest of the unit, in run_unit (slh_steps.c).
PASS2_DIGEST = "unit_digest(id, 0, s->unit_buf, l, h, &miss);"
PASS2_MARK = "memset(h, UNSET_PASS2, sizeof(h));"


def options(argv: list[str], name: str) -> list[str]:
    """Every value given with name, taken out of argv."""
    vals = []
    while name in argv:
        i = argv.index(name)
        argv.pop(i)
        vals.append(argv.pop(i))
    return vals


def option(argv: list[str], name: str, default: str) -> str:
    vals = options(argv, name)
    return vals[-1] if vals else default


def tool(name):
    path = shutil.which(name)
    if path is None:
        sys.exit(f"{name} not found: run in nix-shell (the ARM toolchain)")
    return path


def build(name, out):
    target = out / name / "target"
    env = dict(
        os.environ, SLH_DEFINES_SECURE=CONFIGS[name], CARGO_TARGET_DIR=str(target)
    )
    log = out / name / "build.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    print(f"{name}: building the T3W1 secmon ({CONFIGS[name]}), log {log}", flush=True)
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
        sys.exit(f"{name}: the build failed (see {log})")
    return target / "artifacts" / "T3W1" / "secmon.elf"


def pass2_digest_call(elf):
    """The address of run_unit's `bl unit_digest` on the source line of the
    second pass's digest."""
    src = (ROOT / "core/embed/sec/slh/slh_steps.c").read_text().splitlines()
    marks = [i for i, ln in enumerate(src) if PASS2_MARK in ln]
    lines = [
        j + 1
        for i in marks
        for j in range(i, min(i + 4, len(src)))
        if PASS2_DIGEST in src[j]
    ]
    assert len(lines) == 1, "the second pass's digest not found in slh_steps.c"
    dis = subprocess.run(
        [
            tool("arm-none-eabi-objdump"),
            "-d",
            "--no-show-raw-insn",
            "--disassemble=run_unit",
            str(elf),
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    calls = [
        int(m.group(1), 16)
        for m in re.finditer(
            r"^\s*([0-9a-f]+):\s+bl\s+[0-9a-f]+ <unit_digest", dis, re.M
        )
    ]
    for a in calls:
        where = subprocess.run(
            [tool("arm-none-eabi-addr2line"), "-e", str(elf), hex(a)],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        if where.strip().endswith(f"slh_steps.c:{lines[0]}"):
            return a
    sys.exit(f"{elf}: no `bl unit_digest` at slh_steps.c:{lines[0]} in run_unit")


def run(cmd, log):
    with open(log, "w") as f:
        r = subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT)
    if r.returncode != 0:
        sys.exit(f"{' '.join(map(str, cmd[:3]))} failed: see {log}")


def demo(name, elf, out, set_, sweep):
    work = out / name / "fisim"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    cc = elf.with_name("secmon.cc.json")
    run(
        [sys.executable, HERE / "build_stubs.py", cc, work / "stubs"],
        work / "stubs.log",
    )
    run(
        [
            sys.executable,
            "-I",
            HERE / "prephase.py",
            elf,
            work / "stubs",
            work,
            "3",
            "--set",
            set_,
        ],
        work / "prephase.log",
    )
    replays = [f"{pass2_digest_call(elf):#x}:2"]
    if sweep:
        run(
            [sys.executable, "-I", HERE / "glitch_sweep.py", work, work / "sweep.log"],
            work / "sweep.out",
        )
        for m in re.finditer(
            r"^0x([0-9A-F]+):.*-> Glitch \(glitch_(\d)\)",
            (work / "sweep.log").read_text(),
            re.M,
        ):
            r = f"0x{m.group(1).lower()}:{m.group(2)}"
            if r not in replays:
                replays.append(r)
    cmd = [sys.executable, "-I", HERE / "glitch_sweep.py", work, "-"]
    for r in replays:
        cmd += ["--replay", r]
    res = subprocess.run(cmd, capture_output=True, text=True)
    out_lines = [ln for ln in res.stdout.splitlines() if not ln.startswith("trace ")]
    print(f"\n=== {name} ({CONFIGS[name]})")
    print("\n".join(out_lines))
    if res.returncode != 0:
        print(res.stderr)
        return False
    first = next((ln for ln in out_lines if ln.strip().startswith("glitch_")), "")
    ok = EXPECT[name] in first
    print(f"  -> {'as expected' if ok else 'NOT AS EXPECTED: ' + EXPECT[name]}")
    return ok


def main():
    argv = sys.argv[1:]
    out = pathlib.Path(option(argv, "--out", str(HERE / "out" / "demo"))).resolve()
    set_ = option(argv, "--set", "128s")
    elfs = dict(e.split("=", 1) for e in options(argv, "--elf"))
    do_build = "--build" in argv
    sweep = "--sweep" in argv
    unknown = [a for a in argv if a not in ("--build", "--sweep")]
    if unknown or not (do_build or elfs) or set(elfs) - set(CONFIGS):
        sys.exit(__doc__)
    ok = True
    for name in CONFIGS:
        if name in elfs:
            elf = pathlib.Path(elfs[name]).resolve()
        elif do_build:
            elf = build(name, out)
        else:
            continue
        ok &= demo(name, elf, out, set_, sweep)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
