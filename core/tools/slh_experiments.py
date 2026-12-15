#!/usr/bin/env python3
# This file is part of the Trezor project.
#
# Copyright (C) SatoshiLabs and contributors
#
# This library is free software: you can redistribute it and/or modify
# it under the terms of the GNU Lesser General Public License version 3
# as published by the Free Software Foundation.
#
# This library is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Lesser General Public License for more details.
#
# You should have received a copy of the License along with this library.
# If not, see <https://www.gnu.org/licenses/lgpl-3.0.html>.

"""Build, flash and measure SLH framework variants on a connected device.

A variant is a firmware build with environment variables that sec/slh
reads (sec/slh/build.rs, slh_config.h):

  SLH_PROFILE_SECURE / SLH_PROFILE_NONSECURE   128s_shrincs, all_but_128f, full
  SLH_DEFINES / _SECURE / _NONSECURE           e.g. "SLH_MAX_N=20 SLH_HW_TOPS16=1"

With none set, the build is the default: the best variant measured so far
("baseline"). For each variant of a set, in order: build (xtask, the
benchmark test build), footprint (slh_footprint.py), flash (reboot to the
bootloader over debuglink, trezorctl firmware update), the benchmarks
(tests/device_tests/test_benchmark_slh.py, results saved as they arrive),
then report.md with every table (slh_tables.py). The device needs a
firmware with debuglink (-p test) to start.

    core/tools/slh_experiments.py list
    core/tools/slh_experiments.py run placement -o results/placement
    core/tools/slh_experiments.py run secmon-n20 --no-flash   # build, footprint
    core/tools/slh_experiments.py report results/placement
    core/tools/slh_experiments.py build baseline              # flash it yourself
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import typing as t
from dataclasses import dataclass, field
from pathlib import Path

import click

sys.path.insert(0, str(Path(__file__).resolve().parent))
import slh_footprint  # noqa: E402
import slh_tables  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
CORE = ROOT / "core"
TEST = "tests/device_tests/test_benchmark_slh.py"

DRAFTS_N20 = "SLH_MAX_N=20 SLH_MAX_K=18 SLH_MAX_TREE_H=18 SLH_MAX_WOTS_LEN=53"


@dataclass
class Variant:
    what: str
    env: dict[str, str] = field(default_factory=dict)


VARIANTS: dict[str, Variant] = {
    "baseline": Variant(
        "the default build, the best measured: secmon 128s_shrincs (n = 16 only, "
        "HASH digests in C at -O2 with the context restore and the seed block as "
        "inline assembly), kernel all_but_128f (software backends, n <= 20)"
    ),
    "asm": Variant(
        "the default build before the C digests: secmon HASH digests in assembly "
        "(slh_hw_chain_thumb2.S), the driver at -Os",
        {"SLH_DEFINES_SECURE": "SLH_HW_C=0", "SLH_HW_CFLAGS": ""},
    ),
    "kernel-n16": Variant(
        "kernel as specialised as secmon (128s_shrincs): the same code in SRAM5 "
        "and SRAM2",
        {"SLH_PROFILE_NONSECURE": "128s_shrincs"},
    ),
    "128f": Variant(
        "SLH-DSA-128f in both worlds (d <= 22, k <= 33)",
        {
            "SLH_DEFINES_SECURE": "SLH_MAX_D=22 SLH_MAX_K=33 SLH_HAVE_128F=1",
            "SLH_DEFINES_NONSECURE": "SLH_MAX_D=22 SLH_MAX_K=33 SLH_HAVE_128F=1",
        },
    ),
    "eshrincs-kernel": Variant(
        "E-SHRINCS limits in the kernel: EIP-8504 root key (k <= 24), w = 256",
        {"SLH_DEFINES_NONSECURE": "SLH_MAX_K=24 SLH_HAVE_EIP8504=1 SLH_WOTS_W256=1"},
    ),
    "secmon-n20": Variant(
        "secmon n <= 20: Bonsai, leanSPHINCS, SHRIMPS on the HASH peripheral "
        "(generic assembly)",
        {"SLH_DEFINES_SECURE": f"{DRAFTS_N20} SLH_HAVE_DRAFTS=1"},
    ),
    "secmon-n20-no-tops16": Variant(
        "secmon-n20 with the n = 16 buffers sized by the profile "
        "(SLH_HW_TOPS16 = 0; on by default where n > 16)",
        {"SLH_DEFINES_SECURE": f"{DRAFTS_N20} SLH_HAVE_DRAFTS=1 SLH_HW_TOPS16=0"},
    ),
    "secmon-n20-tops16": Variant(
        "secmon-n20 with the n = 16 buffers sized for n = 16",
        {"SLH_DEFINES_SECURE": f"{DRAFTS_N20} SLH_HAVE_DRAFTS=1 SLH_HW_TOPS16=1"},
    ),
    "secmon-kh": Variant(
        "secmon n = 16, other limits raised (k, heights, chains)",
        {"SLH_DEFINES_SECURE": "SLH_MAX_K=18 SLH_MAX_TREE_H=18 SLH_MAX_WOTS_LEN=53"},
    ),
    "secmon-n20-sizes": Variant(
        "secmon n <= 20 sizes, no n != 16 dispatch (no drafts)",
        {"SLH_DEFINES_SECURE": f"{DRAFTS_N20} SLH_HW_ANY_N=0"},
    ),
    "secmon-dispatch": Variant(
        "secmon n = 16 with the n != 16 dispatch compiled",
        {"SLH_DEFINES_SECURE": "SLH_HW_ANY_N=1"},
    ),
    "secmon-generic-n16": Variant(
        "secmon n = 16 through the generic assembly (one routine for all n)",
        {"SLH_DEFINES_SECURE": "SLH_HW_GENERIC_N16=1"},
    ),
    "secmon-start-old": Variant(
        "secmon HASH digests started as before: two CR writes, the whole seed "
        "block loaded",
        {"SLH_DEFINES_SECURE": "SLH_HW_CR_ONCE=0 SLH_HW_SEED_ZEROS=0"},
    ),
    "secmon-cr-twice": Variant(
        "secmon HASH digests started with two CR writes instead of one",
        {"SLH_DEFINES_SECURE": "SLH_HW_CR_ONCE=0"},
    ),
    "secmon-seed-loaded": Variant(
        "secmon n = 16 seed block with its twelve zero words loaded from memory",
        {"SLH_DEFINES_SECURE": "SLH_HW_SEED_ZEROS=0"},
    ),
    "secmon-no-ctx-exact": Variant(
        "secmon without sha2-hw-ctx-exact (what building it costs the others)",
        {"SLH_DEFINES_SECURE": "SLH_HW_CTX_EXACT=0"},
    ),
    "secmon-ctx-wide-check": Variant(
        "secmon saved contexts with the wider per-key check",
        {"SLH_DEFINES_SECURE": "SLH_HW_CTX_SELFCHECK_WIDE=1"},
    ),
    "secmon-layout256": Variant(
        "the assembly digests (SLH_HW_C=0, -Os) moved by 256 B (code layout)",
        {
            "SLH_DEFINES_SECURE": "SLH_HW_C=0 SLH_HW_LAYOUT_PAD=256",
            "SLH_HW_CFLAGS": "",
        },
    ),
    "secmon-c-os": Variant(
        "secmon HASH digests in plain C (no inline assembly), -Os as the rest of "
        "the firmware",
        {
            "SLH_DEFINES_SECURE": "SLH_HW_C_ASM_RESTORE=0 SLH_HW_C_ASM_SEED=0",
            "SLH_HW_CFLAGS": "",
        },
    ),
    "secmon-c-o2": Variant(
        "secmon HASH digests in plain C (no inline assembly), the driver at -O2",
        {
            "SLH_DEFINES_SECURE": "SLH_HW_C_ASM_RESTORE=0 SLH_HW_C_ASM_SEED=0",
            "SLH_HW_CFLAGS": "-O2",
        },
    ),
    "secmon-c-o3": Variant(
        "secmon HASH digests in plain C (no inline assembly), the driver at -O3",
        {
            "SLH_DEFINES_SECURE": "SLH_HW_C_ASM_RESTORE=0 SLH_HW_C_ASM_SEED=0",
            "SLH_HW_CFLAGS": "-O3",
        },
    ),
    "secmon-c-o2-asm-restore": Variant(
        "secmon HASH digests in C at -O2, the context restore as inline assembly",
        {"SLH_DEFINES_SECURE": "SLH_HW_C_ASM_SEED=0", "SLH_HW_CFLAGS": "-O2"},
    ),
    "asm-o2": Variant(
        "the HASH digests in assembly, the driver's C around them at -O2",
        {"SLH_DEFINES_SECURE": "SLH_HW_C=0", "SLH_HW_CFLAGS": "-O2"},
    ),
    "asm-o3": Variant(
        "the HASH digests in assembly, the driver's C around them at -O3",
        {"SLH_DEFINES_SECURE": "SLH_HW_C=0", "SLH_HW_CFLAGS": "-O3"},
    ),
    "secmon-c-final-o2": Variant(
        "secmon HASH digests in C at -O2, fixed loops unrolled, the context "
        "restore as inline assembly (not the seed block)",
        {"SLH_DEFINES_SECURE": "SLH_HW_C_ASM_SEED=0", "SLH_HW_CFLAGS": "-O2"},
    ),
    "secmon-c-final2-o2": Variant(
        "secmon HASH digests in C at -O2, the context restore and the seed block "
        "as inline assembly (the default build, its settings spelled out)",
        {
            "SLH_DEFINES_SECURE": "SLH_HW_C=1 SLH_HW_C_ASM_RESTORE=1 "
            "SLH_HW_C_ASM_SEED=1",
            "SLH_HW_CFLAGS": "-O2",
        },
    ),
    "secmon-c-final-o3": Variant(
        "secmon-c-final-o2 at -O3",
        {"SLH_DEFINES_SECURE": "SLH_HW_C_ASM_SEED=0", "SLH_HW_CFLAGS": "-O3"},
    ),
    **{
        f"secmon-stack{p}": Variant(
            f"secmon signer's stack moved by {p} B (data placement)",
            {"SLH_DEFINES_SECURE": f"SLH_BENCH_STACK_PAD={p}"},
        )
        for p in (8, 16, 32)
    },
}

# Benchmark selections (globs over "<params>/<backend>/<op>").
HW16 = (
    "128s/sha2-hw-*/keygen,128s/sha2-hw-*/sign-usb-masked,"
    "128s/sha2-hw-*/sign-cached-usb-masked,shrincs/sha2-hw-*/sign-cached-usb-masked"
)
HW_DRAFTS = "bonsai/sha2-hw-*/*,lean/sha2-hw-*/*,shrimps/sha2-hw-*/*"
SW = (
    "128s/sha2-opt/sign-cached-usb-masked,128s/sha2-opt@secmon/sign-cached-usb-masked,"
    "bonsai/sha2-opt/sign-cached-usb-masked,lean/sha2-opt/sign-cached-usb-masked"
)
ALL = "*/*/*"


@dataclass
class ExperimentSet:
    what: str
    variants: tuple[str, ...]
    names: str
    repeat: int = 1
    build_args: str = ""  # added to every build of the set


SETS: dict[str, ExperimentSet] = {
    "baseline": ExperimentSet(
        "every scheme, backend and operation on the default build (the tables)",
        ("baseline",),
        f"{ALL},kat/*",
    ),
    "placement": ExperimentSet(
        "SRAM5 vs SRAM2: sha2-opt in the kernel and in secmon, both built as "
        "128s_shrincs",
        ("kernel-n16",),
        "128s/sha2-opt*/*,shrincs/sha2-opt*/*",
    ),
    "support": ExperimentSet(
        "what supporting more costs: 128f, E-SHRINCS limits, secmon n <= 20",
        ("baseline", "128f", "eshrincs-kernel", "secmon-n20-tops16"),
        f"{HW16},{SW},{HW_DRAFTS},128f/*/*",
    ),
    "secmon-n20": ExperimentSet(
        "secmon n <= 20 with and without the n = 16 buffer sizing",
        ("baseline", "secmon-n20", "secmon-n20-tops16", "secmon-generic-n16"),
        f"{HW16},{HW_DRAFTS}",
        repeat=2,
    ),
    "start": ExperimentSet(
        "how a HASH digest starts: the seed block re-sent "
        "(sha2-hw-seed-replay-236c, the default), a saved context "
        "(sha2-hw-ctx) and one per first ADRS word (sha2-hw-ctx-exact) in "
        "the default build; then two CR writes, the "
        "seed block loaded whole, without sha2-hw-ctx-exact, the wider "
        "per-key check; the baseline before and after",
        (
            "baseline",
            "secmon-start-old",
            "secmon-cr-twice",
            "secmon-seed-loaded",
            "secmon-no-ctx-exact",
            "secmon-ctx-wide-check",
            "baseline",
        ),
        HW16,
        repeat=2,
    ),
    "c-vs-asm": ExperimentSet(
        "the n = 16 HASH digests in C (at -Os, -O2, -O3, with an inline-assembly "
        "context restore) against the assembly; the baseline before and after",
        (
            "asm",
            "secmon-c-os",
            "secmon-c-o2",
            "secmon-c-o3",
            "secmon-c-o2-asm-restore",
            "asm",
        ),
        HW16,
        repeat=2,
    ),
    "c-vs-asm-2": ExperimentSet(
        "C against the assembly with the driver's C at the same level: the "
        "assembly at -O2 and -O3, C at -O3, the final C at -O2 and -O3",
        (
            "asm",
            "asm-o2",
            "asm-o3",
            "secmon-c-o3",
            "secmon-c-final-o2",
            "secmon-c-final-o3",
            "asm",
        ),
        HW16,
        repeat=2,
    ),
    "stepped": ExperimentSet(
        "signing in steps against one call, with and without redrawing the "
        "progress screen after every step (HASH backends, USB interrupt masked)",
        ("baseline",),
        "128s/sha2-hw-*/sign-cached-usb-masked,"
        "128s/sha2-hw-*/sign-cached-stepped-usb-masked,"
        "128s/sha2-hw-*/sign-cached-stepped-progress-usb-masked,"
        "shrincs/sha2-hw-*/sign-cached-usb-masked,"
        "shrincs/sha2-hw-*/sign-cached-stepped-usb-masked,"
        "shrincs/sha2-hw-*/sign-cached-stepped-progress-usb-masked,"
        "128s/sha2-hw-*/sign-cached-stepped-border-usb-masked,"
        "shrincs/sha2-hw-*/sign-cached-stepped-border-usb-masked,"
        "128s/sha2-hw-*/sign-cached-stepped-border-skip-usb-masked,"
        "shrincs/sha2-hw-*/sign-cached-stepped-border-skip-usb-masked,"
        "ui/progress-paint*,"
        "*/sha2-hw-ctx/*painttime*",
        repeat=2,
        # The progress screen moves only with animations on (-p test turns
        # them off; ProgressScreen then ignores progress events).
        build_args="--disable-animation false",
    ),
    "default-check": ExperimentSet(
        "the default build (C digests) against the previous one (assembly, -Os)",
        ("asm", "baseline", "asm"),
        HW16,
        repeat=2,
    ),
    "c-final": ExperimentSet(
        "the C candidates against the assembly at the same level: the "
        "assembly at -O2, C at -O2 with the inline-assembly context restore, "
        "and with the seed block in inline assembly too",
        (
            "asm",
            "asm-o2",
            "secmon-c-final-o2",
            "baseline",
            "asm",
        ),
        HW16,
        repeat=2,
    ),
    "layout": ExperimentSet(
        "the n = 16 cost of a more general secmon (the n != 16 dispatch, n <= 20 "
        "sizes) against moving the assembly (code layout); the baseline before "
        "and after. (-falign-* does nothing at -Os, so alignment is not a "
        "variant.)",
        (
            "baseline",
            "secmon-dispatch",
            "secmon-n20-sizes",
            "secmon-layout256",
            "baseline",
        ),
        HW16,
        repeat=2,
    ),
    "tops16-check": ExperimentSet(
        "secmon n <= 20 without SLH_HW_TOPS16 (the default there) against the "
        "baseline, before and after",
        ("baseline", "secmon-n20-no-tops16", "baseline"),
        f"{HW16},{HW_DRAFTS}",
        repeat=2,
    ),
    "isolation": ExperimentSet(
        "what slows n = 16 in a more general secmon: limits, dispatch, layout, "
        "stack placement; the baseline before and after",
        (
            "baseline",
            "secmon-kh",
            "secmon-n20-sizes",
            "secmon-dispatch",
            "secmon-layout256",
            "secmon-stack8",
            "secmon-stack16",
            "secmon-stack32",
            "baseline",
        ),
        HW16,
        repeat=2,
    ),
}


def sh(args: t.Sequence[str], cwd: Path, env: dict[str, str] | None = None, log=None):
    e = dict(os.environ)
    for k in list(e):
        if k.startswith(("SLH_PROFILE_", "SLH_DEFINES", "SLH_HW_CFLAGS")):
            del e[k]  # only the variant's own
    e.update(env or {})
    r = subprocess.run(args, cwd=cwd, env=e, stdout=log, stderr=subprocess.STDOUT)
    if r.returncode:
        raise click.ClickException(f"{' '.join(args)} failed ({r.returncode})")


def build(name: str, model: str, build_args: str, out: Path) -> Path:
    v = VARIANTS[name]
    click.echo(f"[{name}] build: {v.env or 'default'}")
    with open(out / f"{name}.build.log", "w") as log:
        sh(
            ["cargo", "xtask", "build", "firmware", "-m", model, *build_args.split()],
            CORE / "embed",
            v.env,
            log,
        )
    art = CORE / "build" / "artifacts" / model.upper()
    fw = out / f"{name}.bin"
    fw.write_bytes((art / "firmware.bin").read_bytes())
    # The maps, to trace a footprint difference to its sections.
    for world in slh_footprint.WORLDS:
        if (art / f"{world}.map").exists():
            (out / f"{name}.{world}.map").write_bytes(
                (art / f"{world}.map").read_bytes()
            )
    return fw


def devices() -> str:
    r = subprocess.run(["trezorctl", "list"], capture_output=True, text=True)
    return r.stdout


def wait(pred: t.Callable[[str], bool], what: str, timeout: float = 180) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred(devices()):
            return
        time.sleep(2)
    raise click.ClickException(f"timed out waiting for {what}")


def flash(fw: Path, out: Path) -> None:
    with open(out / "flash.log", "a") as log:
        # The device leaves the bus while the test tears down, so pytest
        # often fails after the reboot worked: the bootloader appearing is
        # what counts.
        try:
            sh(
                [
                    "pytest",
                    TEST,
                    "-k",
                    "test_slh_reboot_to_bootloader",
                    "-o",
                    "addopts=",
                    "-q",
                    "-p",
                    "no:cacheprovider",
                ],
                ROOT,
                {"SLH_BENCH_REBOOT": "1"},
                log,
            )
        except click.ClickException:
            pass
        wait(lambda d: "bootloader" in d, "the bootloader")
        for attempt in range(3):
            try:
                sh(["trezorctl", "firmware", "update", "-f", str(fw)], ROOT, None, log)
                break
            except click.ClickException:
                if attempt == 2:
                    raise
                time.sleep(10)
    wait(lambda d: bool(d.strip()) and "bootloader" not in d, "the firmware")
    time.sleep(5)


def bench(label: str, names: str, repeat: int, out: Path) -> dict:
    """The benchmarks into <label>.json. A failed attempt (the device not
    found right after flashing, a lost link) is retried; results already
    saved are kept (test_slh_names resumes)."""
    path = out / f"{label}.json"
    for attempt in range(3):
        try:
            wait(lambda d: bool(d.strip()) and "bootloader" not in d, "the device")
            with open(out / f"{label}.bench.log", "a") as log:
                sh(
                    [
                        "pytest",
                        TEST,
                        "-k",
                        "test_slh_names",
                        "-o",
                        "addopts=",
                        "-q",
                        "-p",
                        "no:cacheprovider",
                    ],
                    ROOT,
                    {
                        "SLH_BENCH_NAMES": names,
                        "SLH_BENCH_REPEAT": str(repeat),
                        "SLH_BENCH_JSON": str(path),
                        "PYTEST_TIMEOUT": "14400",
                    },
                    log,
                )
            break
        except click.ClickException:
            if attempt == 2:
                raise
            click.echo(f"[{label}] benchmarks failed, retrying")
            time.sleep(15)
    return json.loads(path.read_text())


def report(out: Path) -> str:
    meta = json.loads((out / "experiments.json").read_text())
    exps = []
    for label, name in meta["runs"]:
        p = out / f"{label}.json"
        if not p.exists():
            continue
        r = json.loads(p.read_text())
        fp = out / f"{name}.footprint.json"
        if fp.exists():
            r["footprint"] = json.loads(fp.read_text())
        exps.append((label, VARIANTS[name].what, r))
    text = [f"# {meta['set']}: {SETS[meta['set']].what}\n", f"{meta['model']}\n"]
    text.append(slh_tables.experiments_report(exps))
    for label, _, r in exps:
        text.append(f"## {label}\n")
        text.append(slh_tables.scheme_report(r, meta["model"]))
    md = "\n".join(text)
    (out / "report.md").write_text(md)
    return md


@click.group()
def cli() -> None:
    """SLH framework variants: build, measure, report (see the module doc)."""


@cli.command("list")
def list_cmd() -> None:
    """The variants and the experiment sets."""
    click.echo("Variants:")
    for n, v in VARIANTS.items():
        click.echo(f"  {n:20s} {v.what}\n  {'':20s} {v.env or '(no variables)'}")
    click.echo("\nSets:")
    for n, s in SETS.items():
        click.echo(f"  {n:12s} {s.what}\n  {'':12s} {', '.join(s.variants)}")


@cli.command("build")
@click.argument("variant")
@click.option("-m", "--model", default="T3W1", show_default=True)
@click.option(
    "--build-args", default="--benchmark --bootloader-devel -p test", show_default=True
)
@click.option("-o", "--out", type=click.Path(file_okay=False), default="slh-build")
def build_cmd(variant: str, model: str, build_args: str, out: str) -> None:
    """Build one variant (e.g. baseline) and print its footprint."""
    o = Path(out)
    o.mkdir(parents=True, exist_ok=True)
    fw = build(variant, model, build_args, o)
    fp = slh_footprint.footprint(model)
    (o / f"{variant}.footprint.json").write_text(json.dumps(fp, indent=2))
    click.echo(
        f"{fw}\n{json.dumps({w: {k: v[k] for k in ('flash', 'ram', 'stack')} for w, v in fp.items()})}"
    )


@cli.command("run")
@click.argument("set_name")
@click.option("-m", "--model", default="T3W1", show_default=True)
@click.option(
    "--build-args", default="--benchmark --bootloader-devel -p test", show_default=True
)
@click.option("-o", "--out", type=click.Path(file_okay=False), default=None)
@click.option("--repeat", type=int, default=None, help="Default: the set's.")
@click.option("--no-flash", is_flag=True, help="Build and footprint only.")
@click.option(
    "--restore/--no-restore",
    default=True,
    show_default=True,
    help="Flash the baseline at the end.",
)
@click.option("--from", "start", help="Resume at this run label (earlier ones kept).")
def run_cmd(set_name, model, build_args, out, repeat, no_flash, restore, start) -> None:
    """Run an experiment set (see `list`)."""
    s = SETS[set_name]
    o = Path(out or f"slh-experiments/{set_name}")
    o.mkdir(parents=True, exist_ok=True)
    runs: list[tuple[str, str]] = []
    built: dict[str, Path] = {}
    for i, name in enumerate(s.variants):
        label = name if name not in [n for _, n in runs] else f"{name}-{i}"
        runs.append((label, name))
        meta = {"set": set_name, "model": model, "runs": runs}
        (o / "experiments.json").write_text(json.dumps(meta, indent=2))
        if start is not None:
            if label != start:
                continue  # an earlier run, kept
            start = None
        if name not in built:
            built[name] = build(name, model, f"{build_args} {s.build_args}", o)
            fp = slh_footprint.footprint(model)
            (o / f"{name}.footprint.json").write_text(json.dumps(fp, indent=2))
        if no_flash:
            continue
        click.echo(f"[{label}] flash")
        flash(built[name], o)
        click.echo(f"[{label}] benchmarks: {s.names} x{repeat or s.repeat}")
        bench(label, s.names, repeat or s.repeat, o)
        report(o)
    if restore and not no_flash and s.variants[-1] != "baseline":
        fw = built.get("baseline") or build(
            "baseline", model, f"{build_args} {s.build_args}", o
        )
        flash(fw, o)
    click.echo(report(o) if not no_flash else f"built in {o}")


@cli.command("report")
@click.argument("out", type=click.Path(exists=True, file_okay=False))
def report_cmd(out: str) -> None:
    """Rewrite and print report.md of a run."""
    click.echo(report(Path(out)))


if __name__ == "__main__":
    cli()
