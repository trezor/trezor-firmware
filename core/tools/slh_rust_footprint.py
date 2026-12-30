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
# GNU General Public License for more details.
#
# You should have received a copy of the License along with this library.
# If not, see <https://www.gnu.org/licenses/lgpl-3.0.html>.

"""Flash and RAM of the SLH signer (rust/trezor-slh) in a T3W1 secmon
benchmark build, per variant of its build switches.

A variant is SLH_DEFINES_SECURE switches plus the crate's opt-level
(SLH_RUST_OPT). Each is built (`cargo xtask build secmon --benchmark`) and
measured from secmon.map:
- total: the image minus the same build with SLH_RUST=0 (the dispatcher's
  branches, the glue and the C the signer links included), the number to
  compare;
- parts by section name: signer (trezor_slh modules), primitives
  (hash::sha256, blake2, keccak), glue (sec's slh_rust_*), anonymous rodata
  and builtins; and by object: shim (slh_rust_prims.c), keccak
  (slh_keccak*), ecc (slh_memory_ecc.c), harness (slh_secure_bench.c);
- ram: .data and .bss of the signer's parts (the sessions).

Matrices (--matrix):
- switches: every switch against the fast and the small baseline (one
  changed at a time), every build x opt-level;
- schemes: minimal (128s, SHRINCS), default (minimal with leanSPHINCS-160
  and Bonsai), each scheme added to minimal, and default with
  SLH-DSA-SHAKE-128s, at both baselines and opt-levels 3 and z;
- countermeasures: each countermeasure left out of the build with every
  scheme, at both baselines.
The small baseline is the default variant with the production-shaped glue;
--bases limits the matrices to one baseline (the workflow's push job: small).
One JSON per variant in --out, and a Markdown summary (--summary).

Usage: slh_rust_footprint.py --matrix switches,schemes,countermeasures
         --out DIR [--summary FILE] [--bases fast,small] [--only NAME,...]
         [--list]
       slh_rust_footprint.py --map secmon.map --out parts.json  (one image)
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

import click

CORE = Path(__file__).resolve().parent.parent

# Every scheme, with the limits they need.
ALL_SCHEMES = (
    "SLH_MAX_N=20 SLH_MAX_D=7 SLH_MAX_K=18 SLH_MAX_TREE_H=20 "
    "SLH_MAX_WOTS_LEN=53 SLH_HAVE_LEANSPHINCS160=1 SLH_HAVE_BONSAI=1"
)
# The two baselines every switch is measured against: the variants of
# rust/trezor-slh/variants.txt, the small one (the default variant) with the
# production-shaped glue. A switch given overrides its variant's.
FAST = ("SLH_RUST_VARIANT=ext", "3")
SMALL = ("SLH_RUST_VARIANT=smallft SLH_RUST_GLUE=min", "z")
SWITCHES = {
    "extern-off": "SLH_RUST_EXTERN=0",
    "extern-blake2": "SLH_RUST_EXTERN_BLAKE2=1",
    "extern-hmac-off": "SLH_RUST_EXTERN_HMAC=0",
    "hw-unroll-off": "SLH_RUST_HW_UNROLL=0",
    "hw-fors-tree-off": "SLH_RUST_HW_FORS_TREE=0",
    "trim-off": "SLH_RUST_TRIM=0",
    "blake2-rolled": "SLH_RUST_BLAKE2S_UNROLL=0 SLH_RUST_BLAKE2B_UNROLL=0",
}
# minimal: the sets every build has (128s, SHRINCS). default: those two with
# leanSPHINCS-160 and Bonsai.
SCHEMES = {
    "minimal": "",
    "default": ALL_SCHEMES,
    "default+shake-128s": f"{ALL_SCHEMES} SLH_RUST_SHAKE=1",
    "+leansphincs160": "SLH_HAVE_LEANSPHINCS160=1 SLH_MAX_N=20 SLH_MAX_K=17 "
    "SLH_MAX_TREE_H=20 SLH_MAX_WOTS_LEN=40",
    "+bonsai": "SLH_HAVE_BONSAI=1 SLH_MAX_N=20 SLH_MAX_K=18 SLH_MAX_TREE_H=20 "
    "SLH_MAX_WOTS_LEN=53",
}
# Each against "baseline", the build with every scheme (R derived again only
# where Bonsai or leanSPHINCS-160 is built).
COUNTERMEASURES = {
    "baseline": "",
    "redundant-off": "SLH_HAVE_REDUNDANT=0",
    "r-twice-off": "SLH_R_TWICE=0",
    "r-thrice-off": "SLH_R_THRICE=0",
    "decode-twice-off": "SLH_DECODE_TWICE=0",
    "memory-check-off": "SLH_MEMORY_CHECK=0",
    "all-off": "SLH_HAVE_REDUNDANT=0 SLH_DECODE_TWICE=0 SLH_MEMORY_CHECK=0",
    "verify-off": "SLH_HAVE_VERIFY=0",
    "progress-by-work-off": "SLH_PROGRESS_BY_WORK=0",
    "require-redundant-on": "SLH_REQUIRE_REDUNDANT=1",
}
# The row each matrix's differences are taken from.
BASE_ROW = {"schemes/": "minimal", "cm/": "baseline"}


def matrix(kinds: list[str], which: list[str]) -> dict[str, tuple[str, str]]:
    """name -> (SLH_DEFINES_SECURE, opt-level), for the baselines in which."""
    out: dict[str, tuple[str, str]] = {}
    bases = {b: d for b, d in (("fast", FAST), ("small", SMALL)) if b in which}
    if "switches" in kinds:
        for b, (d, opt) in bases.items():
            out[f"{b}"] = (f"{ALL_SCHEMES} {d}", opt)
            for s, sd in SWITCHES.items():
                out[f"{b}/{s}"] = (f"{ALL_SCHEMES} {d} {sd}", opt)
            for o in ("3", "2", "s", "z"):
                out[f"{b}/opt-{o}"] = (f"{ALL_SCHEMES} {d}", o)
    if "schemes" in kinds:
        for b, (d, _) in bases.items():
            for o in ("3", "z"):
                for s, sd in SCHEMES.items():
                    out[f"schemes/{b}/opt-{o}/{s}"] = (f"{d} {sd}".strip(), o)
    if "countermeasures" in kinds:
        for b, (d, opt) in bases.items():
            for c, cd in COUNTERMEASURES.items():
                out[f"cm/{b}/{c}"] = (f"{ALL_SCHEMES} {d} {cd}".strip(), opt)
    return out


SECTION = re.compile(
    r"^ (\.[\w.$]+)\s*\n?\s+0x([0-9a-f]+)\s+0x([0-9a-f]+)\s+(\S+)$", re.M
)
PRIMITIVES = ("4hash6sha256", "4hash6blake2", "4hash6keccak")
# The C the signer links, by object name.
C_PARTS = (
    ("shim", "slh_rust_prims"),
    ("keccak", "slh_keccak"),
    ("ecc", "slh_memory_ecc"),
    ("harness", "slh_secure_bench"),
)


def part_of(name: str, obj: str) -> str | None:
    """The signer's part a section belongs to, None for the rest of the
    image."""
    for part, token in C_PARTS:
        if token in obj:
            return part
    if "rcgu.o" not in obj:
        return None
    i = name.find("10trezor_slh")
    if i >= 0:
        return "primitives" if name[i + 12 :].startswith(PRIMITIVES) else "signer"
    if "slh_rust" in name:
        return "glue"
    if name.startswith(".rodata..L") or "OUTLINED" in name:
        return "anon"
    if "compiler_builtins" in name:
        return "builtins"
    return None


def measure(map_path: Path) -> dict:
    text = map_path.read_text()
    text = text[text.index("Linker script and memory map") :]
    flash = 0
    parts: dict[str, int] = {}
    ram: dict[str, int] = {}
    modules: dict[str, int] = {}
    for m in SECTION.finditer(text):
        name, addr, size, obj = m.groups()
        if int(addr, 16) == 0:
            continue
        size = int(size, 16)
        in_flash = name.startswith((".text", ".rodata", ".data"))
        in_ram = name.startswith((".data", ".bss"))
        if in_flash:
            flash += size
        part = part_of(name, obj)
        if part is None:
            continue
        if in_flash:
            parts[part] = parts.get(part, 0) + size
        if in_ram:
            ram[part] = ram.get(part, 0) + size
        i = name.find("10trezor_slh")
        mod = re.match(r"(\d+)([a-z_0-9]+)", name[i + 12 :]) if i >= 0 else None
        if mod and in_flash:
            key = mod.group(2)[: int(mod.group(1))]
            modules[key] = modules.get(key, 0) + size
    return {
        "flash": flash,
        "parts": parts,
        "modules": modules,
        "ram": ram,
        # The signer in this image, the benchmark's harness left out; the
        # anonymous data is the image's, not told apart.
        "signer_flash": sum(
            v for k, v in parts.items() if k not in ("harness", "anon", "builtins")
        ),
        "signer_ram": sum(v for k, v in ram.items() if k != "harness"),
    }


def build(defines: str, opt: str, log: Path) -> Path:
    env = dict(os.environ, SLH_DEFINES_SECURE=defines, SLH_RUST_OPT=opt)
    args = [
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
    ]
    with log.open("w") as f:
        r = subprocess.run(args, cwd=CORE / "embed", env=env, stdout=f, stderr=f)
    if r.returncode:
        raise click.ClickException(f"build failed: {defines} (see {log})")
    return CORE / "build" / "artifacts" / "T3W1" / "secmon.map"


@click.command()
@click.option("--matrix", "kinds", default="switches,schemes,countermeasures")
@click.option("--out", "out_dir", type=click.Path(), required=True)
@click.option("--summary", type=click.Path())
@click.option(
    "--bases",
    default="fast,small",
    help="The baselines to measure against: fast, small or both.",
)
@click.option("--only", default="", help="Comma-separated variant names.")
@click.option("--list", "list_only", is_flag=True)
@click.option(
    "--map",
    "map_path",
    type=click.Path(exists=True),
    help="Measure this map only (no build); JSON to --out.",
)
def cli(
    kinds: str,
    out_dir: str,
    summary: str | None,
    bases: str,
    only: str,
    list_only: bool,
    map_path: str | None,
) -> None:
    if map_path:
        # One image's parts (the benchmark's per-configuration images); no
        # total (that needs the build without the signer).
        Path(out_dir).write_text(json.dumps(measure(Path(map_path)), indent=1))
        return
    variants = matrix(
        [k.strip() for k in kinds.split(",") if k.strip()],
        [b.strip() for b in bases.split(",") if b.strip()],
    )
    if only:
        wanted = {o.strip() for o in only.split(",")}
        variants = {k: v for k, v in variants.items() if k in wanted}
    if list_only:
        for k, (d, o) in variants.items():
            click.echo(f"{k}\topt={o}\t{d}")
        return
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    without: dict[tuple[str, str], int] = {}
    results = {}
    for name, (defines, opt) in variants.items():
        safe = name.replace("/", "__")
        js = out / f"{safe}.json"
        if js.exists():
            results[name] = json.loads(js.read_text())
            continue
        # The same image without the signer, once per opt-level (nothing of
        # the signer's switches is left in it).
        if opt not in without:
            m = build("SLH_RUST=0", opt, out / f"{safe}.base.log")
            without[opt] = measure(m)["flash"]
        m = build(defines, opt, out / f"{safe}.log")
        r = measure(m)
        r.update(
            name=name,
            defines=defines,
            opt=opt,
            total=r["flash"] - without[opt],
            log=f"{safe}.log",
        )
        (out / f"{safe}.map").write_text(m.read_text())
        js.write_text(json.dumps(r, indent=1))
        results[name] = r
        click.echo(
            f"{name}: {r['total']:,} B flash, {r['signer_ram']:,} B RAM", err=True
        )
    if summary:
        Path(summary).write_text(tables(results))


def tables(res: dict) -> str:
    rows = []
    for name, r in res.items():
        if name.startswith(tuple(BASE_ROW)):
            continue
        if not rows:  # the variants table only when a variant was built
            rows = [
                "### SLH signer flash, T3W1 secmon",
                "",
                "| variant | opt | total | signer | primitives | glue | shim "
                "| keccak | RAM |",
                "|---|---|--:|--:|--:|--:|--:|--:|--:|",
            ]
        p = r["parts"]
        rows.append(
            f"| {name} | {r['opt']} | {r['total']:,} | {p.get('signer', 0):,} | "
            f"{p.get('primitives', 0):,} | {p.get('glue', 0):,} | {p.get('shim', 0):,} | "
            f"{p.get('keccak', 0):,} | {r['signer_ram']:,} |"
        )
    for prefix, title in (("schemes/", "Per scheme"), ("cm/", "Per countermeasure")):
        sub = {k: v for k, v in res.items() if k.startswith(prefix)}
        if not sub:
            continue
        rows += [
            "",
            f"### {title} (difference from the {BASE_ROW[prefix]} row of the same build)",
            "",
            "| variant | flash | flash Δ | RAM | RAM Δ |",
            "|---|--:|--:|--:|--:|",
        ]
        for name, r in sub.items():
            base = res.get(name.rsplit("/", 1)[0] + "/" + BASE_ROW[prefix])
            df = r["total"] - base["total"] if base else 0
            dr = r["signer_ram"] - base["signer_ram"] if base else 0
            rows.append(
                f"| {name} | {r['total']:,} | {df:+,} | {r['signer_ram']:,} | {dr:+,} |"
            )
    return "\n".join(rows) + "\n"


if __name__ == "__main__":
    cli()
