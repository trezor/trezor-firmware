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

"""Flash of the Rust SLH signer (rust/trezor-slh) next to the C one in a
T3W1 secmon benchmark build, per variant of its build switches.

A variant is SLH_DEFINES_SECURE switches plus the Rust opt-level
(SLH_RUST_OPT). Each is built (`cargo xtask build secmon --benchmark`) and
measured from secmon.map:
- rust_total: the image minus the same build with SLH_RUST=0 (the
  dispatcher's Rust branches, the glue and the shim included), the number
  to compare;
- rust parts by section name: signer (trezor_slh modules), primitives
  (hash::sha256, blake2, keccak), glue (sec's slh_rust_*), shim (the C
  primitives shim), anonymous rodata and builtins;
- c: the C framework parts (slh_footprint.PARTS) of the same image.

Matrices (--matrix):
- switches: every switch against the best fast and the best small
  baseline (one changed at a time), every build × opt-level;
- schemes: minimal (128s, SHRINCS), default (minimal with leanSPHINCS-160
  and Bonsai), each scheme added to minimal (Starknet L1's BLAKE2s
  instantiation as +blake2s-128s, and with the 128f set +blake2s-128f),
  every scheme, and extra
  (default with SLH-DSA-SHAKE-128s, SLH-DSA-SHA2-128f and SLH-BLAKE2s-128f),
  at both baselines and opt-levels 3 and z. A row whose sets are not all in
  the tree (REQUIRES) is not built: the summary says what it needs;
- countermeasures: each countermeasure left out of minimal (and the
  off-by-default ones on), at both baselines, with the C's numbers from the
  same builds.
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
import sys
from pathlib import Path

import click

sys.path.insert(0, str(Path(__file__).parent))
from slh_footprint import CORE, PARTS, linked  # noqa: E402

# The image's base (the benchmark's schemes and limits for Bonsai and
# leanSPHINCS-160; the default-scheme matrices replace them).
BASE = (
    "SLH_MAX_N=20 SLH_MAX_D=7 SLH_MAX_K=18 SLH_MAX_TREE_H=20 "
    "SLH_MAX_WOTS_LEN=53 SLH_HAVE_LEANSPHINCS160=1 SLH_HAVE_BONSAI=1 "
    "SLH_HASH_KECCAK=1 SLH_COUNT_REFUSALS=1"
)
DEFAULT_SCHEMES = "SLH_COUNT_REFUSALS=1"
# The two baselines every switch is measured against.
FAST = ("SLH_SMALL=0 SLH_RUST_EXTERN=1 SLH_RUST_HW_UNROLL=1", "3")
SMALL = (
    "SLH_SMALL=1 SLH_RUST_EXTERN=1 SLH_RUST_HW_UNROLL=1 SLH_RUST_HW_FORS_TREE=1 "
    "SLH_RUST_TRIM=1 SLH_RUST_GLUE=min",
    "z",
)
SWITCHES = {
    "extern-off": "SLH_RUST_EXTERN=0",
    "extern-blake2": "SLH_RUST_EXTERN_BLAKE2=1",
    "extern-hmac-off": "SLH_RUST_EXTERN_HMAC=0",
    "hw-unroll": "SLH_RUST_HW_UNROLL=1",
    "hw-unroll-off": "SLH_RUST_HW_UNROLL=0",
    "hw-fors-tree": "SLH_RUST_HW_FORS_TREE=1",
    "trim": "SLH_RUST_TRIM=1",
    "glue-min": "SLH_RUST_GLUE=min",
}
# minimal: the sets every build has (128s, SHRINCS). default: the sets a
# wallet build is expected to carry: those two with leanSPHINCS-160 (the set
# EIP-8141's frame transactions pin) and Bonsai.
SCHEMES = {
    "minimal": "",
    "default": "SLH_HAVE_LEANSPHINCS160=1 SLH_HAVE_BONSAI=1 SLH_HASH_KECCAK=1 "
    "SLH_MAX_N=20 SLH_MAX_K=18 SLH_MAX_TREE_H=20 SLH_MAX_WOTS_LEN=53",
    # default with one more set: the two a flash-constrained model is
    # evaluated with (SLH-DSA-SHA2-128f; FIPS 205's SLH-DSA-SHAKE-128s, which
    # the C has with SLH_HASH_KECCAK=1 and the Rust firmware signer with
    # SLH_RUST_SHAKE=1).
    "default+128f": "SLH_HAVE_LEANSPHINCS160=1 SLH_HAVE_BONSAI=1 SLH_HASH_KECCAK=1 "
    "SLH_HAVE_128F=1 SLH_MAX_N=20 SLH_MAX_D=22 SLH_MAX_K=33 SLH_MAX_TREE_H=20 "
    "SLH_MAX_WOTS_LEN=53",
    "default+shake-128s": "SLH_HAVE_LEANSPHINCS160=1 SLH_HAVE_BONSAI=1 "
    "SLH_HASH_KECCAK=1 SLH_RUST_SHAKE=1 SLH_MAX_N=20 SLH_MAX_K=18 SLH_MAX_TREE_H=20 "
    "SLH_MAX_WOTS_LEN=53",
    "+leansphincs160": "SLH_HAVE_LEANSPHINCS160=1 SLH_HASH_KECCAK=1 SLH_MAX_N=20 SLH_MAX_K=17 "
    "SLH_MAX_TREE_H=20 SLH_MAX_WOTS_LEN=40",
    "+bonsai": "SLH_HAVE_BONSAI=1 SLH_MAX_N=20 SLH_MAX_K=18 SLH_MAX_TREE_H=20 "
    "SLH_MAX_WOTS_LEN=53",
    "+leansphincs128": "SLH_HAVE_LEANSPHINCS128=1 SLH_HASH_KECCAK=1 SLH_MAX_K=24 "
    "SLH_MAX_WOTS_LEN=64",
    "+128-24": "SLH_HAVE_128_24=1 SLH_MAX_TREE_H=24 SLH_MAX_WOTS_LEN=68",
    "+128f": "SLH_HAVE_128F=1 SLH_MAX_D=22 SLH_MAX_K=33",
    # Starknet L1's BLAKE2s instantiation (not FIPS 205): the backend alone
    # gives SLH-BLAKE2s-128s; with the 128f set (which also gives
    # SLH-DSA-SHA2-128f: compare with +128f) SLH-BLAKE2s-128f too.
    "+blake2s-128s": "SLH_HASH_BLAKE2S=1",
    "+blake2s-128f": "SLH_HASH_BLAKE2S=1 SLH_HAVE_128F=1 SLH_MAX_D=22 SLH_MAX_K=33",
    "all": "SLH_HAVE_LEANSPHINCS160=1 SLH_HAVE_BONSAI=1 SLH_HAVE_LEANSPHINCS128=1 "
    "SLH_HAVE_128_24=1 SLH_HAVE_128F=1 SLH_HASH_BLAKE2S=1 SLH_HASH_KECCAK=1 "
    "SLH_MAX_N=20 SLH_MAX_D=22 SLH_MAX_K=33 SLH_MAX_TREE_H=24 SLH_MAX_WOTS_LEN=68",
    # extra: default with FIPS 205's SLH-DSA-SHAKE-128s (SHAKE256 for every
    # function: the C has it with SLH_HASH_KECCAK=1, the Rust firmware signer
    # with SLH_RUST_SHAKE=1; not the SHAKE128 comparison backend),
    # SLH-DSA-SHA2-128f and SLH-BLAKE2s-128f (128f on the BLAKE2s backend).
    "extra": "SLH_HAVE_LEANSPHINCS160=1 SLH_HAVE_BONSAI=1 SLH_HASH_KECCAK=1 "
    "SLH_RUST_SHAKE=1 SLH_HAVE_128F=1 SLH_HASH_BLAKE2S=1 SLH_MAX_N=20 "
    "SLH_MAX_D=22 SLH_MAX_K=33 SLH_MAX_TREE_H=20 SLH_MAX_WOTS_LEN=53",
}
# What a row's sets need in the tree: (the files one of which names it, the
# switch). A row with a switch the tree does not have yet would build
# without that set: it is not built, and the summary says what it needs.
_CONFIG = (
    "core/embed/sec/slh/inc/sec/slh_config.h",
    "core/embed/sec/slh/inc/sec/slh_hash.h",
)
_RUST_BUILD = ("rust/trezor-slh/build.rs",)
_BLAKE2S = ((_CONFIG, "SLH_HASH_BLAKE2S"), (_RUST_BUILD, "SLH_HASH_BLAKE2S"))
REQUIRES = {
    "+128f": ((_CONFIG, "SLH_HAVE_128F"), (_RUST_BUILD, "SLH_HAVE_128F")),
    "default+128f": ((_CONFIG, "SLH_HAVE_128F"), (_RUST_BUILD, "SLH_HAVE_128F")),
    "+blake2s-128s": _BLAKE2S,
    "+blake2s-128f": ((_CONFIG, "SLH_HAVE_128F"), (_RUST_BUILD, "SLH_HAVE_128F"))
    + _BLAKE2S,
    "all": ((_CONFIG, "SLH_HAVE_128F"), (_RUST_BUILD, "SLH_HAVE_128F")) + _BLAKE2S,
    "extra": (
        (_CONFIG, "SLH_HAVE_128F"),
        (_RUST_BUILD, "SLH_HAVE_128F"),
        # SLH-DSA-SHAKE-128s in the Rust firmware signer.
        (("core/embed/xtask/src/features.rs",), "SLH_RUST_SHAKE"),
        # SLH-BLAKE2s-128f: the BLAKE2s backend (Rust: the feature blake2s).
        (_CONFIG, "SLH_HASH_BLAKE2S"),
        (_RUST_BUILD, "SLH_HASH_BLAKE2S"),
    ),
}


def missing(scheme: str) -> list[str]:
    """The switches of a scheme row that the tree does not have, as
    "<switch> (<file>)"; empty: the row can be built."""
    root = CORE.parent
    out = []
    for files, token in REQUIRES.get(scheme, ()):
        if not any(token in (root / f).read_text() for f in files):
            out.append(f"{token} ({', '.join(Path(f).name for f in files)})")
    return out


COUNTERMEASURES = {
    "minimal": "",
    "verify-off": "SLH_HAVE_VERIFY=0",
    "redundant-off": "SLH_HAVE_REDUNDANT=0",
    "signature-recomputation": "SLH_REDUNDANCY=SLH_REDUNDANCY_SIGNATURE",
    "signature-hashed": "SLH_REDUNDANCY=SLH_REDUNDANCY_SIGNATURE_HASHED",
    "interleaved": "SLH_REDUNDANCY=SLH_REDUNDANCY_INTERLEAVED",
    "final-verify-off": "SLH_FINAL_VERIFY=0",
    "mask-off": "SLH_MASK_OUTPUT=0",
    "r-twice-on": "SLH_R_TWICE=1",
    "r-twice-only-on": "SLH_R_TWICE=1 SLH_R_THRICE=0",
    "decode-twice-off": "SLH_DECODE_TWICE=0",
    "wotsc-first-off": "SLH_WOTSC_FIRST=0",
    "memory-check-off": "SLH_MEMORY_CHECK=0",
    "hardening-off": "SLH_FAULT_HARDENING=0",
    "infect-off": "SLH_HARDEN_INFECT=0",
    "counts-off": "SLH_HARDEN_COUNTS=0",
    "copy-off": "SLH_HARDEN_COPY=0",
    "whole-poison-off": "SLH_REDUNDANCY=SLH_REDUNDANCY_SIGNATURE SLH_HARDEN_POISON=0",
    "lockout-off": "SLH_HARDEN_LOCKOUT=0",
    "count-refusals-off": "SLH_COUNT_REFUSALS=0",
    "shuffles-off": "SLH_SHUFFLE_FORS=0 SLH_SHUFFLE_WOTS=0 "
    "SLH_SHUFFLE_LEAVES=0 SLH_SHUFFLE_CHAINS=0 SLH_SHUFFLE_SUBTREES=0",
    "shuffle-fors-off": "SLH_SHUFFLE_FORS=0",
    "shuffle-wots-off": "SLH_SHUFFLE_WOTS=0",
    "shuffle-leaves-off": "SLH_SHUFFLE_LEAVES=0",
    "shuffle-chains-off": "SLH_SHUFFLE_CHAINS=0",
    "shuffle-subtrees-off": "SLH_SHUFFLE_SUBTREES=0",
    "tree-recheck-off": "SLH_TREE_RECHECK=0",
    "progress-by-work-off": "SLH_PROGRESS_BY_WORK=0",
    "fault-store-on": "SLH_FAULT_STORE=1",
    "random-delays-on": "SLH_RANDOM_DELAYS=1",
    "require-redundant-on": "SLH_REQUIRE_REDUNDANT=1",
    "all-off": "SLH_HAVE_VERIFY=0 SLH_HAVE_REDUNDANT=0 SLH_FAULT_HARDENING=0 "
    "SLH_COUNT_REFUSALS=0 SLH_SHUFFLE_FORS=0 SLH_SHUFFLE_WOTS=0 "
    "SLH_SHUFFLE_LEAVES=0 SLH_SHUFFLE_CHAINS=0 SLH_SHUFFLE_SUBTREES=0 "
    "SLH_PROGRESS_BY_WORK=0 SLH_DECODE_TWICE=0 SLH_WOTSC_FIRST=0 "
    "SLH_MEMORY_CHECK=0",
}


def matrix(kinds: list[str], which: list[str]) -> dict[str, tuple[str, str]]:
    """name -> (SLH_DEFINES_SECURE, opt-level), for the baselines in which."""
    out: dict[str, tuple[str, str]] = {}
    bases = {b: d for b, d in (("fast", FAST), ("small", SMALL)) if b in which}
    if "switches" in kinds:
        for b, (d, opt) in bases.items():
            out[f"{b}"] = (f"{BASE} {d}", opt)
            for s, sd in SWITCHES.items():
                out[f"{b}/{s}"] = (f"{BASE} {d} {sd}", opt)
            for o in ("3", "2", "s", "z"):
                out[f"{b}/opt-{o}"] = (f"{BASE} {d}", o)
        for build, d in (
            ("build-fast", "SLH_SMALL=0"),
            ("build-small", "SLH_SMALL=1"),
        ):
            if build.split("-")[1] not in which:
                continue
            for o in ("3", "2", "s", "z"):
                out[f"{build}/opt-{o}"] = (f"{BASE} {d}", o)
    if "schemes" in kinds:
        for b, (d, _) in bases.items():
            for o in ("3", "z"):
                for s, sd in SCHEMES.items():
                    out[f"schemes/{b}/opt-{o}/{s}"] = (f"{DEFAULT_SCHEMES} {d} {sd}", o)
    if "countermeasures" in kinds:
        for b, (d, opt) in bases.items():
            for c, cd in COUNTERMEASURES.items():
                out[f"cm/{b}/{c}"] = (f"{DEFAULT_SCHEMES} {d} {cd}", opt)
    return out


SECTION = re.compile(
    r"^ (\.[\w.$]+)\s*\n?\s+0x([0-9a-f]+)\s+0x([0-9a-f]+)\s+(\S+)$", re.M
)
PRIMITIVES = ("4hash6sha256", "4hash6blake2", "4hash6keccak")


def measure(map_path: Path) -> dict:
    text = map_path.read_text()
    text = text[text.index("Linker script and memory map") :]
    flash = 0
    parts: dict[str, int] = {}
    modules: dict[str, int] = {}

    def add(k: str, v: int) -> None:
        parts[k] = parts.get(k, 0) + v

    for m in SECTION.finditer(text):
        name, addr, size, obj = m.groups()
        if int(addr, 16) == 0 or not name.startswith((".text", ".rodata", ".data")):
            continue
        size = int(size, 16)
        flash += size
        if "slh_rust_prims" in obj:
            add("shim", size)
        elif "rcgu.o" in obj:
            i = name.find("10trezor_slh")
            if i >= 0:
                rest = name[i + 12 :]
                add("primitives" if rest.startswith(PRIMITIVES) else "signer", size)
                mod = re.match(r"(\d+)([a-z_0-9]+)", rest)
                if mod:
                    key = mod.group(2)[: int(mod.group(1))]
                    modules[key] = modules.get(key, 0) + size
            elif "slh_rust" in name:
                add("glue", size)
            elif name.startswith(".rodata..L") or "OUTLINED" in name:
                add("anon", size)
            elif "compiler_builtins" in name:
                add("builtins", size)
    c = {label: linked(map_path, objs)["flash"] for label, objs in PARTS}
    return {
        "flash": flash,
        "rust_parts": parts,
        "rust_modules": modules,
        "c_parts": c,
        "c_framework": sum(c.values()),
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
    help="Measure this secmon.map only (no build); JSON to --out.",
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
        # rust_total (that needs the build without the Rust signer).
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
        # A scheme row with a set the tree does not have: not built.
        needs = missing(name.rsplit("/", 1)[1]) if name.startswith("schemes/") else []
        if needs:
            results[name] = {"not_built": "needs " + ", ".join(needs), "opt": opt}
            click.echo(f"{name}: not built: {results[name]['not_built']}", err=True)
            continue
        if js.exists():
            results[name] = json.loads(js.read_text())
            continue
        # The same image without the Rust signer, once per C configuration.
        c_defs = " ".join(w for w in defines.split() if not w.startswith("SLH_RUST_"))
        key = (c_defs, opt)
        if key not in without:
            m = build(f"{c_defs} SLH_RUST=0", opt, out / f"{safe}.base.log")
            without[key] = measure(m)["flash"]
        m = build(defines, opt, out / f"{safe}.log")
        r = measure(m)
        r.update(
            name=name,
            defines=defines,
            opt=opt,
            rust_total=r["flash"] - without[key],
            log=f"{safe}.log",
        )
        (out / f"{safe}.map").write_text(m.read_text())
        js.write_text(json.dumps(r, indent=1))
        results[name] = r
        click.echo(
            f"{name}: rust {r['rust_total']:,} B, C {r['c_framework']:,} B", err=True
        )
    if summary:
        Path(summary).write_text(tables(results))


def tables(res: dict) -> str:
    rows = []
    for name, r in res.items():
        if name.startswith(("cm/", "schemes/")) or "not_built" in r:
            continue
        if not rows:  # the variants table only when a variant was built
            rows = [
                "### Rust SLH signer flash, T3W1 secmon",
                "",
                "| variant | opt | Rust total | signer | primitives | glue | shim "
                "| C framework |",
                "|---|---|--:|--:|--:|--:|--:|--:|",
            ]
        p = r["rust_parts"]
        rows.append(
            f"| {name} | {r['opt']} | {r['rust_total']:,} | {p.get('signer', 0):,} | "
            f"{p.get('primitives', 0):,} | {p.get('glue', 0):,} | {p.get('shim', 0):,} | "
            f"{r['c_framework']:,} |"
        )
    for prefix, title in (
        ("schemes/", "Per scheme"),
        ("cm/", "Per countermeasure (Rust and C)"),
    ):
        sub = {k: v for k, v in res.items() if k.startswith(prefix)}
        if not sub:
            continue
        rows += [
            "",
            f"### {title} (difference from the minimal row of the same build)",
            "",
            "| variant | Rust | Rust Δ | C | C Δ |",
            "|---|--:|--:|--:|--:|",
        ]
        for name, r in sub.items():
            if "not_built" in r:
                rows.append(f"| {name} | not built: {r['not_built']} | | | |")
                continue
            base = res.get(name.rsplit("/", 1)[0] + "/minimal")
            dr = r["rust_total"] - base["rust_total"] if base else 0
            dc = r["c_framework"] - base["c_framework"] if base else 0
            rows.append(
                f"| {name} | {r['rust_total']:,} | {dr:+,} | {r['c_framework']:,} | {dc:+,} |"
            )
    return "\n".join(rows) + "\n"


if __name__ == "__main__":
    cli()
