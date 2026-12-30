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
    operation, the scrub after it left out. The build's own compile commands
    (<world>.cc.json) are replayed with -fstack-usage -fcallgraph-info=su; a
    call through a hash backend slot (an indirect call) adds the deepest
    backend function. A lower bound: a recursion counts once, and neither
    trezor-crypto nor the Rust signer is in it; the measured worst stack is
    sec/slh/tests/stack_scrub_unicorn.py's.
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
    ("SHRINCS (BIP 363)", r"slh_shrincs"),
    ("Bonsai (ZIP 274)", r"slh_bonsai"),
    ("leanSPHINCS-128", r"slh_leansphincs128"),
    ("leanSPHINCS-160 standard", r"slh_leansphincs160"),
    ("HASH peripheral driver", r"slh_hash_sha2_hw"),
    ("software SHA-2 (sha2-opt, sha2-small)", r"slh_bench_sha2(?:_small)?"),
    ("Keccak backend", r"slh_hash_keccak"),
    ("BLAKE2 backend", r"slh_hash_blake2"),
)
# trezor-crypto hash code the signer links: (label, object, the functions
# and tables it calls, None: the whole object). sha2.o is two objects in one
# archive (trezor-crypto's and the boot-header SPHINCS+ verifier's), and
# holds SHA-512 too: the signer calls SHA-256 only.
CRYPTO = (
    (
        "SHA-256",
        "sha2",
        r"sha256_(?:Init|Update|Final|Raw|Transform)(?:\.part\.\d+)?"
        r"|K256|sha256_initial_hash_value",
    ),
    ("HMAC-SHA-256", "hmac", None),
    ("BLAKE2s", "blake2s", None),
    ("BLAKE2b", "blake2b", None),
    ("SHA-3", "sha3", None),
    # Not trezor-crypto: ML-DSA's Keccak-f[1600] (mldsa-native), which the
    # Keccak backend calls where ML-DSA is linked (SLH_KECCAK_MLDSA).
    (
        "Keccak-f[1600], ML-DSA's",
        "keccakf1600",
        r"mldsa_keccakf1600_permute|mld_keccakf1600_permute_c|mld_KeccakF_RoundConstants",
    ),
)

# (label, standard, the switches with the limits the set needs).
FEATURES = (
    (
        "leanSPHINCS-160",
        "leanSPHINCS-160, standard profile (Ethereum EIP-8141)",
        "SLH_HAVE_LEANSPHINCS160=1 SLH_HASH_KECCAK=1 SLH_MAX_N=20 SLH_MAX_K=17 "
        "SLH_MAX_TREE_H=20 SLH_MAX_WOTS_LEN=40",
    ),
    (
        "ZIP 274",
        "Bonsai (Zcash ZIP 274)",
        "SLH_HAVE_BONSAI=1 SLH_MAX_N=20 SLH_MAX_K=18 SLH_MAX_TREE_H=16 "
        "SLH_MAX_WOTS_LEN=53",
    ),
    (
        "leanSPHINCS-128",
        "leanSPHINCS-128 (Ethereum EIP-8504 draft)",
        "SLH_HAVE_LEANSPHINCS128=1 SLH_HASH_KECCAK=1 SLH_MAX_K=24 SLH_MAX_WOTS_LEN=64",
    ),
    (
        "SP 800-230",
        "SLH-DSA-SHA2-128-24 (NIST SP 800-230 draft)",
        "SLH_HAVE_128_24=1 SLH_MAX_TREE_H=24 SLH_MAX_WOTS_LEN=68",
    ),
    (
        "SLH-DSA-128f",
        "SLH-DSA-SHA2-128f (FIPS 205; 22 layers, 33 FORS trees)",
        "SLH_HAVE_128F=1 SLH_MAX_D=22 SLH_MAX_K=33",
    ),
    (
        "SLH-BLAKE2s",
        "SLH-BLAKE2s-128s (Starknet L1's BLAKE2s instantiation, not FIPS 205; "
        "with SLH-DSA-128f also SLH-BLAKE2s-128f)",
        "SLH_HASH_BLAKE2S=1",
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
        "comparison hardening, all its parts",
        "SLH_FAULT_HARDENING=0",
    ),
    (
        "infect",
        "  infective release (keyed with a per-signature nonce)",
        "SLH_HARDEN_INFECT=0",
    ),
    (
        "counts",
        "  unit counts and lengths in the verdict word",
        "SLH_HARDEN_COUNTS=0",
    ),
    ("copy", "  copy check (the released bytes hashed again)", "SLH_HARDEN_COPY=0"),
    (
        "lockout",
        "  lockout after SLH_FAULT_LIMIT detections",
        "SLH_HARDEN_LOCKOUT=0",
    ),
    (
        "count_refusals",
        "  every refusal counted (SLH_COUNT_REFUSALS; on in CI, off by default)",
        "SLH_COUNT_REFUSALS=0",
    ),
    (
        "shuffles",
        "shuffles per pass, all of them",
        "SLH_SHUFFLE_FORS=0 SLH_SHUFFLE_WOTS=0 SLH_SHUFFLE_LEAVES=0 "
        "SLH_SHUFFLE_CHAINS=0 SLH_SHUFFLE_SUBTREES=0",
    ),
    (
        "shuffle_fors_wots",
        "  FORS-tree order, WOTS-signature chain order",
        "SLH_SHUFFLE_FORS=0 SLH_SHUFFLE_WOTS=0",
    ),
    (
        "shuffle_leaves",
        "  layer-tree leaf order (two-level)",
        "SLH_SHUFFLE_LEAVES=0",
    ),
    (
        "shuffle_chains",
        "  chain order in each layer-tree leaf",
        "SLH_SHUFFLE_CHAINS=0",
    ),
    (
        "shuffle_subtrees",
        "  subtree order in each FORS tree",
        "SLH_SHUFFLE_SUBTREES=0",
    ),
    (
        "tree_recheck",
        "every level of a shuffled tree hashed a second time",
        "SLH_TREE_RECHECK=0",
    ),
    (
        "final_verify",
        "final verification before release (with the masked release, which needs it)",
        "SLH_FINAL_VERIFY=0",
    ),
    (
        "mask",
        "  masked release (units unmasked by the verified root)",
        "SLH_MASK_OUTPUT=0",
    ),
    (
        "decode_twice",
        "WOTS digits and leaf positions decoded a second way",
        "SLH_DECODE_TWICE=0",
    ),
    (
        "wotsc_first",
        "WOTS+C counter checked to be the first acceptable one",
        "SLH_WOTSC_FIRST=0",
    ),
    (
        "memory_check",
        "memory-error (SRAM ECC) check over each signature",
        "SLH_MEMORY_CHECK=0",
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
OPTIONAL = (
    ("delays", "random delays (dummy hash calls)", "SLH_RANDOM_DELAYS=1"),
    (
        "r_twice",
        "R derived again in pass 2 and in the final check (on where Bonsai "
        "or leanSPHINCS is built)",
        "SLH_R_TWICE=1",
    ),
    (
        "r_twice_only",
        "  without the final check's derivation (SLH_R_THRICE=0)",
        "SLH_R_TWICE=1 SLH_R_THRICE=0",
    ),
    (
        "fault_store",
        "detections kept in the Optiga, refused at 10 until a wipe",
        "SLH_FAULT_STORE=1",
    ),
)
# Built-in features only other redundancy modes compile, none in the default
# per-unit check: (label, what, the mode's switches, left out with). Their
# cost: the mode's build minus the same build without the feature.
IN_MODE = (
    (
        "poison_whole",
        "  poison before the second computation, signature recomputation",
        "SLH_REDUNDANCY=SLH_REDUNDANCY_SIGNATURE",
        "SLH_HARDEN_POISON=0",
    ),
    (
        "poison_step",
        "  poison before the second computation, per-step recomputation",
        "SLH_REDUNDANCY=SLH_REDUNDANCY_INTERLEAVED",
        "SLH_HARDEN_POISON=0",
    ),
)

HARNESS = r"slh_(?:secure_bench|bench)"


def linked(
    map_path: Path, objects: str = r"slh_[\w]+", sections: str | None = None
) -> dict[str, int]:
    """Bytes of the slh_*.o input sections the linker kept (objects: the
    object names, a regular expression; sections: the function or table
    names to count, a regular expression, None: all)."""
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
        if sections is not None and not re.fullmatch(
            rf"\.(?:text|rodata|data|bss)\.(?:{sections})", name
        ):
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


def linked_sections(
    map_path: Path, objects: str, sections: str | None = None
) -> dict[str, int]:
    """The flash sections of the objects the linker kept, by name (as
    linked(), per section): to tell which code a stock build has too."""
    text = map_path.read_text()
    text = text[text.index("Linker script and memory map") :]
    out: dict[str, int] = {}
    pat = re.compile(
        r"^ (\.[\w.$]+)\s*\n?\s+0x([0-9a-f]+)\s+0x([0-9a-f]+)\s+(\S+)$", re.M
    )
    for m in pat.finditer(text):
        name, addr, size, obj = m.groups()
        if not re.search(rf"\({objects}\.o\)$", obj) or int(addr, 16) == 0:
            continue
        if sections is not None and not re.fullmatch(
            rf"\.(?:text|rodata|data|bss)\.(?:{sections})", name
        ):
            continue
        if name.startswith((".text", ".rodata", ".data")):
            out[name] = out.get(name, 0) + int(size, 16)
    return out


def stock_crypto(model: str) -> dict:
    """Per world of the last build of model (a stock one, without SLH): the
    trezor-crypto sections the signer's rows would count, by name."""
    art = CORE / "build" / "artifacts" / model.upper()
    return {
        world: {
            label: linked_sections(art / f"{world}.map", obj, secs)
            for label, obj, secs in CRYPTO
        }
        for world in WORLDS
        if (art / f"{world}.map").exists()
    }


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
            # The scrub after an operation is not the signer's stack.
            if t.split(":")[-1].startswith("stack_scrub"):
                continue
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


def shared_room(map_path: Path) -> int:
    """Bytes of the session room the C signer shares with the Rust one
    (SLH_SHARED_SESSIONS): the Rust glue's object defines it, so it is not
    in the slh_*.o objects' .bss; 0 where the C signer has its own."""
    m = re.search(
        r"^ \.bss\.slh_session_room\s*\n?\s+0x[0-9a-f]+\s+0x([0-9a-f]+)\s",
        map_path.read_text(),
        re.M,
    )
    return int(m.group(1), 16) if m else 0


def footprint(model: str) -> dict:
    art = CORE / "build" / "artifacts" / model.upper()
    res = {}
    for world in WORLDS:
        if not (art / f"{world}.map").exists():
            continue
        r = linked(art / f"{world}.map")
        room = shared_room(art / f"{world}.map")
        if room:
            # The C sessions live there: RAM of the signer as before.
            r["ram"] += room
            r["shared_room"] = room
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
        r["crypto"] = {
            label: linked(art / f"{world}.map", obj, secs)
            for label, obj, secs in CRYPTO
        }
        # The same per section, to tell what the stock image has too.
        r["crypto_sections"] = {
            label: linked_sections(art / f"{world}.map", obj, secs)
            for label, obj, secs in CRYPTO
        }
        # The benchmark code, apart from the framework it runs: the entry and
        # the known-answer tables.
        r["harness"] = linked(art / f"{world}.map", HARNESS)
        res[world] = r
    return res


def included(defines: str) -> tuple[list, list]:
    """The built-in features and schemes a build with these SLH defines has."""
    on = set(defines.split())
    built_in = [f for f in BUILT_IN if not set(f[2].split()) <= on]
    schemes = [f for f in FEATURES if f[2].split()[0] in on]
    return built_in, schemes


def signer_rows(
    features: dict, defines: str, keys: tuple[str, str] = ("fast", "small")
) -> list[tuple[str, int, int]]:
    """The signer's flash per included feature (slh_feature_footprint.py's
    leave-one-out builds): (label, fast, small). keys: the variants of the
    model's fast and small builds (fast-sw, small-sw where it signs in
    software); an older JSON without them falls back to fast, small."""
    if f"default/{keys[0]}" not in features:
        keys = ("fast", "small")
    base = {i: features[f"default/{i}"]["signer"] for i in keys}
    built_in, schemes = included(defines)
    out = []
    for label, what, _ in built_in:
        a, b = (base[i] - features[f"{label}/{i}"]["signer"] for i in keys)
        out.append((what, a, b))
    for label, what, _ in schemes:
        a, b = (features[f"{label}/{i}"]["signer"] - base[i] for i in keys)
        out.append((f"{label} code in the signer", a, b))
    return out


def parts_table(
    fast: dict,
    small: dict,
    features: dict | None = None,
    defines: str = "",
    small_sw: dict | None = None,
    feature_keys: tuple[str, str] = ("fast", "small"),
    stock: dict | None = None,
) -> str:
    """Flash per part of the signer's world, fast against small; with
    features (slh_feature_footprint.py --json), the signer's share of each
    feature the build includes as sub-rows; with small_sw, small without the
    HASH peripheral (SLH_HASH_SHA2_HW=0) as a second small column."""
    world = max(fast, key=lambda w: sum(fast[w].get("parts", {}).values()))
    f, s = fast[world], small.get(world, {})
    w = small_sw.get(world, {}) if small_sw else None
    if w is None:
        rows = ["| part | fast | small | small - fast |", "|---|--:|--:|--:|"]
    else:
        rows = [
            "| part | fast | small, sha2-hw | small - fast "
            "| small, sha2-sw | small - fast |",
            "|---|--:|--:|--:|--:|--:|",
        ]

    def row(
        label: str, a: int, b: int, c: int | None = None, bold: bool = False
    ) -> None:
        if a or b or c:
            cells = [label, f"{a:,} B", f"{b:,} B", f"{b - a:+,} B"]
            if w is not None:
                cells += [f"{c:,} B", f"{c - a:+,} B"] if c is not None else ["", ""]
            if bold:
                cells = [f"**{x}**" if x else x for x in cells]
            rows.append("| " + " | ".join(cells) + " |")

    fp, sp = f.get("parts", {}), s.get("parts", {})
    wp = w.get("parts", {}) if w is not None else {}
    for label, _ in PARTS:
        row(label, fp.get(label, 0), sp.get(label, 0), wp.get(label, 0))
        if label == PARTS[0][0] and features:
            sub = signer_rows(features, defines, feature_keys)
            for what, a, b in sub:
                if what.startswith("  "):  # a part of the row above
                    row(f"{'&nbsp;' * 6}{what.strip()}", a, b)
                else:
                    row(f"&nbsp;&nbsp;of which {what}", a, b)
            top = [(a, b) for what, a, b in sub if not what.startswith("  ")]
            core = (
                fp.get(label, 0) - sum(a for a, _ in top),
                sp.get(label, 0) - sum(b for _, b in top),
            )
            row("&nbsp;&nbsp;of which the rest: trees, FORS, WOTS, steps", *core)
    framework = (sum(fp.values()), sum(sp.values()), sum(wp.values()))
    row(f"framework ({world})", *framework, bold=True)
    # With stock (the model's stock build, --stock-json): how much of each
    # trezor-crypto row the image has without SLH.
    st = (stock or {}).get(world)

    def shared(r: dict, label: str) -> int:
        have = (st or {}).get(label, {})
        secs = r.get("crypto_sections", {}).get(label, {})
        return sum(v for k, v in secs.items() if k in have)

    # With stock, the library rows count only what SLH adds: the code the
    # stock image has too is shared, not SLH's (the table below lists it).
    stock_rows = []
    added = [0, 0, 0]
    for label, _, _ in CRYPTO:
        rs = (f, s, w if w is not None else {})
        a, b, c = (r.get("crypto", {}).get(label, {}).get("flash", 0) for r in rs)
        name = label if "ML-DSA" in label else f"trezor-crypto {label}"
        if st is not None and (a or b or c):
            base = sum(st.get(label, {}).values())
            sa, sb = shared(f, label), shared(s, label)
            stock_rows.append((label, base, a, b, a - sa, b - sb))
            a, b, c = (x - shared(r, label) for x, r in zip((a, b, c), rs))
            if base:
                name += f", beyond the stock {world}'s"
        added = [t + x for t, x in zip(added, (a, b, c))]
        row(name, a, b, c)
    if st is not None:
        row(
            "SLH in total: framework and the library code it adds",
            *(x + y for x, y in zip(framework, added)),
            bold=True,
        )
    h = (
        r.get("harness", {}).get("flash", 0) for r in (f, s, w if w is not None else {})
    )
    row("benchmark harness (not shipped)", *h)

    def ram(r: dict) -> int:
        return r.get("ram", 0) - r.get("harness", {}).get("ram", 0)

    rows.append("")
    if w is not None:
        rows.append(
            "small, sha2-sw: small without the HASH peripheral "
            "(SLH_HASH_SHA2_HW=0), the software backend (sha2-small) signing; "
            "the feature sub-rows are measured with sha2-hw. Framework RAM "
            f"{ram(w):,} B, worst stack {w.get('stack', 0):,} B."
        )
    rows.append(
        f"Framework RAM {ram(f):,} / {ram(s):,} B, worst stack "
        f"{f.get('stack', 0):,} / {s.get('stack', 0):,} B (fast / small). "
        "trezor-crypto rows: the hash functions the signer calls"
        + (
            f", without the code the stock {world} has too (shared, not "
            "counted: the table below)"
            if st is not None
            else ", some of them shared with the rest of the image (SHA-256, BLAKE2s)"
        )
        + "; SHA-512 "
        "and the boot-header SPHINCS+ verifier, in the same objects, are not "
        "counted. The signer hashes its small digests (unit checks, "
        "infection, H_msg) in software also where the HASH peripheral runs "
        "F, H and T. Software SHA-2 signs in the coreapp; where the HASH "
        "peripheral signs it is benchmark code."
    )
    if stock_rows:
        rows += [
            "",
            f"Library code the stock {world} has too (its build without SLH, "
            "same options), not counted above: what SLH adds is the rest.",
            "",
            f"| | stock {world} | fast | small | added by SLH, fast / small |",
            "|---|--:|--:|--:|--:|",
        ]
        for label, base, a, b, da, db in stock_rows:
            rows.append(
                f"| {label} | {base:,} B | {a:,} B | {b:,} B | {da:+,} / {db:+,} B |"
            )
        rows.append("")
    if features:
        rows.append(
            "The signer's sub-rows come from builds of T3W1 secmon that leave "
            "each feature out (or, for a scheme, add it alone): what that "
            "feature adds to the signer. They overlap (the redundant "
            "computation's includes part of the hardening and shuffles), so "
            "the rest is approximate."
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
@click.option(
    "--features",
    type=click.Path(exists=True),
    help="slh_feature_footprint.py --json: the signer's features as sub-rows.",
)
@click.option("--defines", default="", help="The build's SLH defines (--features).")
@click.option(
    "--features-variants",
    default="fast,small",
    show_default=True,
    help="The --features variants of the fast and small builds (fast-sw,small-sw "
    "where the model signs in software).",
)
@click.option(
    "--small-sw",
    type=click.Path(exists=True),
    help="A --json result of small without the HASH peripheral (--summary).",
)
@click.option(
    "--stock-json",
    type=click.Path(),
    help="Write the trezor-crypto sections of the last build (a stock one, "
    "without SLH) here.",
)
@click.option(
    "--stock",
    type=click.Path(exists=True),
    help="A --stock-json result (--summary): mark the code it has too.",
)
def cli(
    model: str,
    json_out: str | None,
    summary: tuple[str, str] | None,
    features: str | None,
    defines: str,
    features_variants: str,
    small_sw: str | None,
    stock_json: str | None,
    stock: str | None,
) -> None:
    """SLH flash, RAM and stack in the last build (see the module doc)."""
    if stock_json:
        Path(stock_json).write_text(json.dumps(stock_crypto(model), indent=2))
        return
    if summary:
        fast, small = (json.loads(Path(p).read_text()) for p in summary)
        feats = json.loads(Path(features).read_text()) if features else None
        sw = json.loads(Path(small_sw).read_text()) if small_sw else None
        base = json.loads(Path(stock).read_text()) if stock else None
        fk, sk = (features_variants.split(",") + ["small"])[:2]
        click.echo(parts_table(fast, small, feats, defines, sw, (fk, sk), base))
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
