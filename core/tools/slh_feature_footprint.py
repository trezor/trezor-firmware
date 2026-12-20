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

"""Flash of the SLH signer per feature.

Builds secmon (T3W1 by default) fast (SLH_SMALL=0) and small (SLH_SMALL=1):
the default (SLH-DSA-128s, SHRINCS, every countermeasure, progress), then
- each scheme switch on its own, and all of them: what each scheme adds,
  with the trezor-crypto hash code it pulls in;
- the default without each built-in feature (progress by hash work, the
  countermeasures): what each costs; random delays (off) turned on.
Prints both as Markdown tables, as differences from the default build.

Usage: slh_feature_footprint.py [-m T3W1] [--json out.json]
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import click
from slh_footprint import CRYPTO, PARTS, linked

CORE = Path(__file__).resolve().parent.parent

# (label, standard, the switches with the limits the set needs).
FEATURES = (
    (
        "EIP-8141",
        "leanSPHINCS (Ethereum EIP-8141)",
        "SLH_HAVE_EIP8141=1 SLH_HASH_KECCAK=1 SLH_MAX_N=20 SLH_MAX_K=17 "
        "SLH_MAX_TREE_H=20 SLH_MAX_WOTS_LEN=40",
    ),
    (
        "ZIP 274",
        "Bonsai (Zcash ZIP 274)",
        "SLH_HAVE_BONSAI=1 SLH_MAX_N=20 SLH_MAX_K=18 SLH_MAX_TREE_H=16 "
        "SLH_MAX_WOTS_LEN=53",
    ),
    (
        "EIP-8504",
        "leanSPHINCS (Ethereum EIP-8504)",
        "SLH_HAVE_EIP8504=1 SLH_HASH_KECCAK=1 SLH_MAX_K=24 SLH_MAX_WOTS_LEN=64",
    ),
    (
        "SP 800-230",
        "SLH-DSA-SHA2-128-24 (NIST SP 800-230 draft)",
        "SLH_HAVE_128_24=1 SLH_MAX_TREE_H=24 SLH_MAX_WOTS_LEN=68",
    ),
)
# (label, what it is, the switches that leave it out).
BUILT_IN = (
    (
        "progress",
        "progress by hash work (fast; small counts steps)",
        "SLH_PROGRESS_BY_WORK=0",
    ),
    (
        "hardening",
        "comparison hardening: verdict word, infective release, copy check, "
        "token, lockout",
        "SLH_FAULT_HARDENING=0",
    ),
    (
        "shuffles",
        "FORS-tree and WOTS-chain shuffles per pass",
        "SLH_SHUFFLE_FORS=0 SLH_SHUFFLE_WOTS=0",
    ),
    (
        "verify",
        "verification (slh_verify, and before release)",
        "SLH_HAVE_VERIFY=0",
    ),
    (
        "redundant",
        "redundant computation: the second pass and its per-unit comparison",
        "SLH_HAVE_REDUNDANT=0",
    ),
)
# Off by default: what turning it on adds.
OPTIONAL = (("delays", "random delays (dummy hash calls)", "SLH_RANDOM_DELAYS=1"),)

ALL = (
    "SLH_HAVE_EIP8141=1 SLH_HAVE_BONSAI=1 SLH_HAVE_EIP8504=1 SLH_HAVE_128_24=1 "
    "SLH_HASH_KECCAK=1 SLH_MAX_N=20 SLH_MAX_K=24 SLH_MAX_TREE_H=24 "
    "SLH_MAX_WOTS_LEN=68"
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
    crypto = sum(linked(m, name)["flash"] for name in CRYPTO)
    return {"framework": framework, "crypto": crypto}


def table(res: dict) -> str:
    rows = [
        "| feature | switch | fast | small | trezor-crypto added |",
        "|---|---|--:|--:|--:|",
    ]
    base = {impl: res[f"default/{impl}"] for impl in ("fast", "small")}
    rows.append(
        f"| **default**: SLH-DSA-SHA2-128s (FIPS 205), SHRINCS (BIP) | - | "
        f"**{base['fast']['framework']:,} B** | "
        f"**{base['small']['framework']:,} B** | - |"
    )
    for label, standard, defines in FEATURES:
        f, s = res[f"{label}/fast"], res[f"{label}/small"]
        df = f["framework"] - base["fast"]["framework"]
        ds = s["framework"] - base["small"]["framework"]
        dc = f["crypto"] - base["fast"]["crypto"]
        switch = defines.split()[0].split("=")[0]
        rows.append(f"| {standard} | `{switch}` | {df:+,} B | {ds:+,} B | {dc:+,} B |")
    f, s = res["all/fast"], res["all/small"]
    rows.append(
        f"| every feature | all | {f['framework']:,} B | {s['framework']:,} B | "
        f"{f['crypto'] - base['fast']['crypto']:+,} B |"
    )
    rows.append("")
    rows.append("| built-in feature (in the default) | left out with | fast | small |")
    rows.append("|---|---|--:|--:|")
    for label, what, defines in BUILT_IN:
        f, s = res[f"{label}/fast"], res[f"{label}/small"]
        cf = base["fast"]["framework"] - f["framework"]
        cs = base["small"]["framework"] - s["framework"]
        rows.append(f"| {what} | `{defines}` | {cf:,} B | {cs:,} B |")
    for label, what, defines in OPTIONAL:
        f, s = res[f"{label}/fast"], res[f"{label}/small"]
        cf = f["framework"] - base["fast"]["framework"]
        cs = s["framework"] - base["small"]["framework"]
        rows.append(
            f"| {what}, off by default | on with `{defines}` | +{cf:,} B | +{cs:,} B |"
        )
    rows.append("")
    rows.append(
        "Framework flash of secmon (harness and trezor-crypto excluded); a "
        "feature's row is the difference from the default build. "
        "trezor-crypto added: the hash code the feature links that the "
        "default does not (ZIP 274: BLAKE2b). A built-in feature's cost is "
        "the default build's flash minus the build without it. The rows "
        "overlap: leaving out the redundant computation also drops the parts "
        "of the hardening and shuffles that act on it."
    )
    return "\n".join(rows)


@click.command()
@click.option("-m", "--model", default="T3W1", show_default=True)
@click.option("--json", "json_out", type=click.Path(), help="Write the result here.")
def cli(model: str, json_out: str | None) -> None:
    """Flash of each scheme switch (see the module doc)."""
    configs = (
        [("default", "")]
        + [(f[0], f[2]) for f in FEATURES]
        + [("all", ALL)]
        + [(f[0], f[2]) for f in BUILT_IN + OPTIONAL]
    )
    res = {}
    for name, defines in configs:
        for impl, small in (("fast", "0"), ("small", "1")):
            res[f"{name}/{impl}"] = build(model, f"{defines} SLH_SMALL={small}")
            click.echo(f"{name}/{impl}: {res[f'{name}/{impl}']}", err=True)
    if json_out:
        Path(json_out).write_text(json.dumps(res, indent=2))
    click.echo(table(res))


if __name__ == "__main__":
    os.environ.setdefault("PYTHONUNBUFFERED", "1")
    sys.exit(cli())
