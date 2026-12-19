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

"""Flash, RAM and stack of the SLH signer (core/embed/sec/slh) in the last
firmware build, per world.

flash, ram: what the linker kept from the slh_*.o objects (<world>.map):
    .text/.rodata (flash), .data (flash and RAM), .bss (RAM).
stack: the worst static stack from slh_bench_local, the entry of every
    operation. The build's own compile commands (<world>.cc.json) are
    replayed with -fstack-usage -fcallgraph-info=su; a call through a hash
    backend slot (an indirect call) adds the deepest backend function.
    Also the frames of the signing path (sign_steps, slh_tree_build,
    slh_wots_leaf), the one the backends spend their time in.

parts: flash per part (object file): the signer, the schemes, the hash
    backends, then trezor-crypto's hash code (shared with the rest of the
    image) and the benchmark harness.

Usage: slh_footprint.py [-m T3W1] [--json out.json]
       slh_footprint.py --summary fast.json small.json  (a Markdown table)
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import click

CORE = Path(__file__).resolve().parent.parent
WORLDS = ("kernel", "secmon", "firmware")
SIGN_PATH = ("sign_steps", "slh_tree_build", "slh_wots_leaf")
BACKEND_FILES = (
    "slh_bench_sha2",
    "slh_bench_sha2_small",
    "slh_hash_keccak",
    "slh_hash_blake2",
    "slh_hash_sha2_hw",
    "slh_wots",
)


# (label, object names): the framework, then what it shares or runs in.
PARTS = (
    ("signer: steps, trees, parameters, messages", r"slh_signer"),
    ("WOTS", r"slh_wots"),
    ("hash interface", r"slh_hash"),
    ("SHRINCS (BIP)", r"slh_shrincs"),
    ("Bonsai (ZIP 274)", r"slh_bonsai"),
    ("leanSPHINCS (EIP-8504)", r"slh_eip8504"),
    ("leanSPHINCS (EIP-8141)", r"slh_eip8141"),
    ("HASH peripheral driver", r"slh_hash_sha2_hw"),
    ("software SHA-2 (sha2-opt, sha2-small)", r"slh_bench_sha2(?:_small)?"),
    ("Keccak backend", r"slh_hash_keccak"),
    ("BLAKE2 backend", r"slh_hash_blake2"),
)
CRYPTO = ("blake2s", "blake2b", "sha3", "sha2", "hmac")
HARNESS = r"slh_(?:secure_bench|bench)"


def linked(map_path: Path, objects: str = r"slh_[\w]+") -> dict[str, int]:
    """Bytes of the slh_*.o input sections the linker kept (objects: the
    object names, a regular expression)."""
    text = map_path.read_text()
    text = text[text.index("Linker script and memory map") :]
    out = {"flash": 0, "ram": 0}
    # " .text.name 0xaddr 0xsize file", the name possibly on its own line.
    pat = re.compile(
        r"^ (\.[\w.$]+)\s*\n?\s+0x([0-9a-f]+)\s+0x([0-9a-f]+)\s+(\S+)$", re.M
    )
    for m in pat.finditer(text):
        name, addr, size, obj = m.groups()
        if not re.search(rf"\({objects}\.o\)$", obj) or int(addr, 16) == 0:
            continue
        size = int(size, 16)
        if name.startswith((".text", ".rodata")):
            out["flash"] += size
        elif name.startswith(".data"):
            out["flash"] += size
            out["ram"] += size
        elif name.startswith(".bss"):
            out["ram"] += size
    return out


def replay(cc_path: Path, work: Path) -> list[Path]:
    """Recompiles the SLH sources with stack usage; returns the .ci files."""
    cis = []
    for e in json.loads(cc_path.read_text()):
        src = e["file"]
        if "/sec/slh/" not in src or src.endswith(".S"):
            continue
        args = list(e.get("arguments") or e["command"].split())
        out = work / (src.split("/sec/slh/")[1].replace("/", "_") + ".o")
        i = args.index("-o")
        args[i + 1] = str(out)
        args += ["-fstack-usage", "-fcallgraph-info=su"]
        r = subprocess.run(args, cwd=e["directory"], capture_output=True, text=True)
        if r.returncode:
            raise click.ClickException(f"{src}:\n{r.stderr[-2000:]}")
        cis.append(out.with_suffix(".ci"))
    return cis


def stack(cis: list[Path]) -> dict:
    frame: dict[str, int] = {}
    where: dict[str, str] = {}
    edges: dict[str, set[str]] = {}
    indirect: set[str] = set()
    for ci in cis:
        t = ci.read_text()
        for m in re.finditer(r'node: \{ title: "([^"]+)" label: "([^"]*)"', t):
            title, label = m.groups()
            b = re.search(r"(\d+) bytes \(static\)", label)
            frame[title] = int(b.group(1)) if b else 0
            where[title] = ci.name
        for m in re.finditer(
            r'edge: \{ sourcename: "([^"]+)" targetname: "([^"]+)"', t
        ):
            s, d = m.groups()
            if d == "__indirect_call":
                indirect.add(s)
            else:
                edges.setdefault(s, set()).add(d)
    by_name: dict[str, list[str]] = {}
    for k in frame:
        by_name.setdefault(k.split(":")[-1], []).append(k)

    def resolve(t: str) -> list[str]:
        return [t] if t in frame else by_name.get(t.split(":")[-1], [])

    def worst(f: str, slot: int, memo: dict[str, int]) -> int:
        if f in memo:
            return memo[f]
        memo[f] = frame.get(f, 0)  # recursion guard
        deepest = 0
        for t in edges.get(f, ()):
            for r in resolve(t):
                deepest = max(deepest, worst(r, slot, memo))
        if f in indirect:
            deepest = max(deepest, slot)
        memo[f] = frame.get(f, 0) + deepest
        return memo[f]

    backend = [k for k in frame if where[k].startswith(BACKEND_FILES)]
    slot = max((worst(k, 0, {}) for k in backend), default=0)
    entry = [
        k for k in frame if k.endswith(":slh_bench_local") or k == "slh_bench_local"
    ]
    memo: dict[str, int] = {}
    total = max((worst(k, slot, memo) for k in entry), default=0)
    named: dict[str, int] = {}
    for k, v in frame.items():
        n = k.split(":")[-1].split(".")[0]
        named[n] = max(named.get(n, 0), v)
    return {
        "stack": total,
        "backend_slot": slot,
        "sign_path": {n: named.get(n, 0) for n in SIGN_PATH},
        "largest": sorted(((v, k) for k, v in named.items()), reverse=True)[:6],
    }


def footprint(model: str) -> dict:
    art = CORE / "build" / "artifacts" / model.upper()
    res = {}
    for world in WORLDS:
        if not (art / f"{world}.map").exists():
            continue
        r = linked(art / f"{world}.map")
        with tempfile.TemporaryDirectory() as tmp:
            cis = replay(art / f"{world}.cc.json", Path(tmp))
            if cis:
                r.update(stack(cis))
        # The whole world's image (text + data, bss), to see what a build
        # switch costs including the shared crypto library code.
        elf = art / f"{world}.elf"
        if elf.exists():
            out = subprocess.run(
                ["arm-none-eabi-size", str(elf)], capture_output=True, text=True
            ).stdout.splitlines()
            if len(out) > 1:
                text, data, bss = (int(x) for x in out[1].split()[:3])
                r["image"] = {"flash": text + data, "ram": data + bss}
        r["parts"] = {
            label: linked(art / f"{world}.map", objs)["flash"] for label, objs in PARTS
        }
        # The hash code of the crypto library the signer pulls in (not SLH's
        # own files, so not in flash/ram above), per file.
        r["crypto"] = {name: linked(art / f"{world}.map", name) for name in CRYPTO}
        # The benchmark code, apart from the framework it runs: the entry and
        # the known-answer tables.
        r["harness"] = linked(art / f"{world}.map", HARNESS)
        res[world] = r
    return res


def parts_table(fast: dict, small: dict) -> str:
    """Flash per part of the signer's world, fast against small."""
    world = max(fast, key=lambda w: sum(fast[w].get("parts", {}).values()))
    f, s = fast[world], small.get(world, {})
    rows = ["| part | fast | small | small - fast |", "|---|--:|--:|--:|"]

    def row(label: str, a: int, b: int, bold: bool = False) -> None:
        if a or b:
            cells = [label, f"{a:,} B", f"{b:,} B", f"{b - a:+,} B"]
            if bold:
                cells = [f"**{c}**" for c in cells]
            rows.append("| " + " | ".join(cells) + " |")

    fp, sp = f.get("parts", {}), s.get("parts", {})
    for label, _ in PARTS:
        row(label, fp.get(label, 0), sp.get(label, 0))
    framework = (sum(fp.values()), sum(sp.values()))
    row(f"framework ({world})", *framework, bold=True)
    for name in CRYPTO:
        a = f.get("crypto", {}).get(name, {}).get("flash", 0)
        b = s.get("crypto", {}).get(name, {}).get("flash", 0)
        row(f"trezor-crypto {name}", a, b)
    h = f.get("harness", {}).get("flash", 0), s.get("harness", {}).get("flash", 0)
    row("benchmark harness (not shipped)", *h)

    def ram(r: dict) -> int:
        return r.get("ram", 0) - r.get("harness", {}).get("ram", 0)

    rows.append("")
    rows.append(
        f"Framework RAM {ram(f):,} / {ram(s):,} B, worst stack "
        f"{f.get('stack', 0):,} / {s.get('stack', 0):,} B (fast / small). "
        "trezor-crypto rows: the hash code the signer links, some of it shared "
        "with the rest of the image (SHA-2, BLAKE2s). Software SHA-2 signs in "
        "the coreapp; where the HASH peripheral signs it is benchmark code."
    )
    return "\n".join(rows)


@click.command()
@click.option("-m", "--model", default="T3W1", show_default=True)
@click.option("--json", "json_out", type=click.Path(), help="Write the result here.")
@click.option(
    "--summary",
    nargs=2,
    type=click.Path(exists=True),
    help="Two --json results (fast, small): print the parts as a table.",
)
def cli(model: str, json_out: str | None, summary: tuple[str, str] | None) -> None:
    """SLH flash, RAM and stack in the last build (see the module doc)."""
    if summary:
        fast, small = (json.loads(Path(p).read_text()) for p in summary)
        click.echo(parts_table(fast, small))
        return
    res = footprint(model)
    if not res:
        raise click.ClickException(f"no build of {model} with slh found")
    for world, r in res.items():
        path = ", ".join(f"{k} {v}" for k, v in r.get("sign_path", {}).items())
        click.echo(
            f"{world:7s} flash {r['flash']:,} B  ram {r['ram']:,} B  "
            f"stack {r.get('stack', 0):,} B  (n = 16 signing frames: {path})"
        )
    if json_out:
        Path(json_out).write_text(json.dumps(res, indent=2))


if __name__ == "__main__":
    os.environ.setdefault("PYTHONUNBUFFERED", "1")
    sys.exit(cli())
