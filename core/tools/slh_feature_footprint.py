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

"""Flash of the SLH signer per feature and SHA-2 variant.

Builds secmon (T3W1 by default) in each SHA-2 variant a model signs with:
sha2-hw fast and small (SLH_SMALL=0, 1; the HASH peripheral), sha2-sw-opt
(SLH_SMALL=0 SLH_HASH_SHA2_HW=0) and sha2-sw-small (SLH_SMALL=1
SLH_HASH_SHA2_HW=0), software SHA-2. In each: the default (SLH-DSA-128s,
SHRINCS, every countermeasure, progress), then
- each scheme switch on its own, and all of them: what each scheme adds,
  with the trezor-crypto hash code it pulls in;
- the default without each built-in feature (progress by hash work, the
  countermeasures): what each costs; random delays (off) turned on.
Prints which variant each model's signer uses (from its model.toml), then
the features as Markdown tables, as differences from the default build.

Usage: slh_feature_footprint.py [-m T3W1] [--json out.json]
         [--configs default,ZIP 274,...] [--variants fast,small,...]
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import click
import tomllib
from slh_footprint import (
    BUILT_IN,
    CRYPTO,
    FEATURES,
    IN_MODE,
    OPTIONAL,
    PARTS,
    linked,
)

CORE = Path(__file__).resolve().parent.parent

ALL = (
    "SLH_HAVE_LEANSPHINCS160=1 SLH_HAVE_BONSAI=1 SLH_HAVE_LEANSPHINCS128=1 SLH_HAVE_128_24=1 "
    "SLH_HAVE_128F=1 SLH_HASH_BLAKE2S=1 SLH_HASH_KECCAK=1 SLH_MAX_N=20 SLH_MAX_D=22 "
    "SLH_MAX_K=33 SLH_MAX_TREE_H=24 SLH_MAX_WOTS_LEN=68"
)

# (key in the JSON, column title, defines). "fast" and "small" keep their
# keys: slh_footprint.py --features reads them.
VARIANTS = (
    ("fast", "sha2-hw, fast", "SLH_SMALL=0"),
    ("small", "sha2-hw, small", "SLH_SMALL=1"),
    ("fast-sw", "sha2-sw-opt", "SLH_SMALL=0 SLH_HASH_SHA2_HW=0"),
    ("small-sw", "sha2-sw-small", "SLH_SMALL=1 SLH_HASH_SHA2_HW=0"),
)


def build(model: str, defines: str) -> dict:
    """secmon with these switches; its SLH flash per part and crypto."""
    env = dict(os.environ, SLH_DEFINES_SECURE=defines)
    # cargo xtask of this tree (the venv's xtask may be another checkout's).
    args = [
        "cargo",
        "xtask",
        "build",
        "secmon",
        "-m",
        model,
        "--benchmark",
        "--bootloader-devel",
        "-p",
        "test",
    ]
    r = subprocess.run(
        args, cwd=CORE / "embed", env=env, capture_output=True, text=True
    )
    if r.returncode:
        raise click.ClickException(f"{defines}:\n{r.stderr[-2000:]}")
    m = CORE / "build" / "artifacts" / model.upper() / "secmon.map"
    framework = sum(linked(m, objs)["flash"] for _, objs in PARTS)
    crypto = sum(linked(m, obj, secs)["flash"] for _, obj, secs in CRYPTO)
    signer = linked(m, "slh_signer")["flash"]
    return {"framework": framework, "crypto": crypto, "signer": signer}


def model_variants() -> list[tuple[str, str, str, str]]:
    """(model, MCU, the world its signer runs in, its SHA-2 variants), from
    each model.toml, the rule of core/embed/sec/slh/build.rs: secmon where
    the model has it, else the kernel of a model with slh_kernel_signer,
    both on the HASH peripheral; else the coreapp, in software."""
    rows = []
    for toml in sorted((CORE / "embed" / "models").glob("*/model.toml")):
        cfg = tomllib.loads(toml.read_text())
        features = set(cfg.get("features", []))
        hw = "hash_processor" in features
        if hw and "secmon_layout" in features:
            world, variants = "secmon", "sha2-hw (fast, small), sha2-sw-small"
        elif hw and "slh_kernel_signer" in features:
            world, variants = "kernel", "sha2-hw (fast, small), sha2-sw-small"
        else:
            world, variants = "coreapp", "sha2-sw-opt (fast), sha2-sw-small (small)"
        rows.append((toml.parent.name, cfg.get("mcu", "?"), world, variants))
    return rows


def models_table() -> str:
    rows = [
        "| model | MCU | signer runs in | SHA-2 variants |",
        "|---|---|---|---|",
    ]
    rows += [f"| {m} | {mcu} | {w} | {v} |" for m, mcu, w, v in model_variants()]
    rows.append("")
    rows.append(
        "sha2-sw-small beside sha2-hw: the small build with "
        "`SLH_HASH_SHA2_HW=0`, the smallest one (the CI benchmarks run it "
        "as small-sw)."
    )
    return "\n".join(rows)


def table(res: dict, variants: list[tuple[str, str, str]]) -> str:
    keys = [k for k, _, _ in variants if f"default/{k}" in res]
    titles = [t for k, t, _ in variants if k in keys]
    right = "--:|" * len(keys)
    base = {k: res[f"default/{k}"] for k in keys}

    def diff(label: str, sign: int) -> list[str]:
        cells = []
        for k in keys:
            d = sign * (res[f"{label}/{k}"]["framework"] - base[k]["framework"])
            cells.append(f"{d:+,} B")
        return cells

    rows = [
        "| feature | switch | " + " | ".join(titles) + " | trezor-crypto added |",
        "|---|---|" + right + "--:|",
        "| **default**: SLH-DSA-SHA2-128s (FIPS 205), SHRINCS (BIP 363) | - | "
        + " | ".join(f"**{base[k]['framework']:,} B**" for k in keys)
        + " | - |",
    ]
    k0 = keys[0]
    for label, standard, defines in FEATURES:
        if f"{label}/{k0}" not in res:
            continue
        dc = res[f"{label}/{k0}"]["crypto"] - base[k0]["crypto"]
        switch = defines.split()[0].split("=")[0]
        rows.append(
            f"| {standard} | `{switch}` | "
            + " | ".join(diff(label, 1))
            + f" | {dc:+,} B |"
        )
    if f"all/{k0}" in res:
        dc = res[f"all/{k0}"]["crypto"] - base[k0]["crypto"]
        cells = [f"{res[f'all/{k}']['framework']:,} B" for k in keys]
        rows.append("| every feature | all | " + " | ".join(cells) + f" | {dc:+,} B |")
    rows.append("")
    rows.append(
        "| built-in feature (in the default) | left out with | "
        + " | ".join(titles)
        + " |"
    )
    rows.append("|---|---|" + right)

    def in_mode_rows() -> list[str]:
        # Measured in the mode that compiles them: that build minus the same
        # without the feature.
        out = []
        for label, what, mode, off in IN_MODE:
            if f"{label}/{k0}" not in res or f"{label}_off/{k0}" not in res:
                continue
            cells = []
            for k in keys:
                d = (
                    res[f"{label}/{k}"]["framework"]
                    - res[f"{label}_off/{k}"]["framework"]
                )
                cells.append(f"{d:,} B")
            out.append(
                f"| {'&nbsp;' * 4}{what.strip()} | `{off}` in `{mode}` | "
                + " | ".join(cells)
                + " |"
            )
        return out

    in_mode_done = False
    for label, what, defines in BUILT_IN:
        if f"{label}/{k0}" not in res:
            continue
        label_txt = f"{'&nbsp;' * 4}{what.strip()}" if what.startswith("  ") else what
        cells = [c.lstrip("+") for c in diff(label, -1)]
        rows.append(f"| {label_txt} | `{defines}` | " + " | ".join(cells) + " |")
        if label == "copy":  # poison sits with the other hardening parts
            rows += in_mode_rows()
            in_mode_done = True
    if not in_mode_done:
        rows += in_mode_rows()
    for label, what, defines in OPTIONAL:
        if f"{label}/{k0}" not in res:
            continue
        rows.append(
            f"| {what}, off by default | on with `{defines}` | "
            + " | ".join(diff(label, 1))
            + " |"
        )
    rows.append("")
    rows.append(
        "Framework flash of secmon (harness and trezor-crypto excluded; the "
        "SHA-2 backend in it: the HASH driver or the software one); a "
        "feature's row is the difference from the default build of the same "
        "variant. trezor-crypto added (sha2-hw, fast): the hash code the "
        "feature links that the default does not (ZIP 274: BLAKE2b). A "
        "built-in feature's cost is the default build's flash minus the "
        "build without it. The rows overlap: leaving out the redundant "
        "computation also drops the parts of the hardening and shuffles that "
        "act on it. Poison is only in the signature-recomputation and "
        "per-step modes (the default per-unit check keeps no first-pass bytes "
        "to poison): its rows are that mode's build minus the same build "
        "without it. Measured in T3W1 secmon (Cortex-M33); a kernel signer "
        "builds the same code, the Cortex-M4 coreapps (T2T1, T2B1) differ "
        "by their compiler target."
    )
    return "\n".join(rows)


@click.command()
@click.option("-m", "--model", default="T3W1", show_default=True)
@click.option("--json", "json_out", type=click.Path(), help="Write the result here.")
@click.option(
    "--configs",
    default="",
    help="Comma-separated configurations to build (default, a feature's or "
    "built-in's label, all; an in-mode label builds it on and off); empty: "
    "every one.",
)
@click.option(
    "--variants",
    "variant_keys",
    default="",
    help="Comma-separated variants (fast, small, fast-sw, small-sw); empty: all.",
)
def cli(model: str, json_out: str | None, configs: str, variant_keys: str) -> None:
    """Flash of each scheme switch per SHA-2 variant (see the module doc)."""
    every = (
        [("default", "")]
        + [(f[0], f[2]) for f in FEATURES]
        + [("all", ALL)]
        + [(f[0], f[2]) for f in BUILT_IN + OPTIONAL]
        + [(f[0], f[2]) for f in IN_MODE]
        + [(f"{f[0]}_off", f"{f[2]} {f[3]}") for f in IN_MODE]
    )
    wanted = {c.strip() for c in configs.split(",") if c.strip()}
    if wanted:
        wanted.add("default")  # every row is a difference from it
    chosen = [c for c in every if not wanted or c[0].removesuffix("_off") in wanted]
    keys = {v.strip() for v in variant_keys.split(",") if v.strip()}
    variants = [v for v in VARIANTS if not keys or v[0] in keys]
    res = {}
    for name, defines in chosen:
        for key, _, vdefines in variants:
            res[f"{name}/{key}"] = build(model, f"{defines} {vdefines}")
            click.echo(f"{name}/{key}: {res[f'{name}/{key}']}", err=True)
    if json_out:
        Path(json_out).write_text(json.dumps(res, indent=2))
    click.echo(models_table())
    click.echo()
    click.echo(table(res, variants))


if __name__ == "__main__":
    os.environ.setdefault("PYTHONUNBUFFERED", "1")
    sys.exit(cli())
