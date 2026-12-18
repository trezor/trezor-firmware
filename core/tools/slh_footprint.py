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
    Also the frames of the n = 16 signing path (sign_impl, treehash_opt,
    wots_leaf_ctx), the one the HASH backends spend their time in.

Usage: slh_footprint.py [-m T3W1] [--json out.json]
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
WORLDS = ("kernel", "secmon")
SIGN_PATH = ("sign_impl", "treehash_opt", "wots_leaf_ctx")
BACKEND_FILES = (
    "slh_hash_sha2",
    "slh_hash_keccak",
    "slh_hash_blake2",
    "slh_hash_sha2_hw",
    "slh_wots",
)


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
        # The hash code of the crypto library the signer pulls in (not SLH's
        # own files, so not in flash/ram above), per file.
        r["crypto"] = {
            name: linked(art / f"{world}.map", name)
            for name in ("blake2s", "blake2b", "sha3", "sha2", "hmac")
        }
        # The benchmark code, apart from the framework it runs: the entry,
        # known-answer tables, probes, and the benchmark-only backends
        # (bench/slh_bench_*: software SHA-2, the HASH context restore).
        r["harness"] = linked(
            art / f"{world}.map", r"slh_(?:secure_bench|bench\w*|hw_context_probe)"
        )
        # The kernel's narrow copies (SLH_KERNEL_INSTANCES), each on its own:
        # i<n>_slh_*.o, the dispatcher slh_instances.o.
        copies = {}
        for n in range(1, 16):
            c = linked(art / f"{world}.map", rf"i{n}_slh_[\w]+")
            if c["flash"] or c["ram"]:
                copies[n] = c
        if copies:
            r["instances"] = copies
            r["dispatch"] = linked(art / f"{world}.map", "slh_instances")
        res[world] = r
    return res


@click.command()
@click.option("-m", "--model", default="T3W1", show_default=True)
@click.option("--json", "json_out", type=click.Path(), help="Write the result here.")
def cli(model: str, json_out: str | None) -> None:
    """SLH flash, RAM and stack in the last build (see the module doc)."""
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
