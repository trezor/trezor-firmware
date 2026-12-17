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

"""Markdown tables of SLH-DSA benchmark results.

Input: the JSON that tests/device_tests/test_benchmark_slh.py writes
(SLH_BENCH_JSON): {"ms": {name: ms}, "vectors": {...}, "samples": {...}},
names "slh/<params>/<backend>/<op>".

Every table shows each value with its change against the row above.

    core/tools/slh_tables.py results.json            # one table set per scheme
    core/tools/slh_tables.py --model T3W1 a.json b.json
"""

from __future__ import annotations

import json
import typing as t
from pathlib import Path

import click

PREFIX = "slh/"
TITLES = {
    "128s": "SLH-DSA-SHA2-128s",
    "128f": "SLH-DSA-SHA2-128f",
    "shrincs": "SHRINCS fallback",
    "bonsai": "Bonsai",
    "lean": "leanSPHINCS",
    "shrimps": "SHRIMPS",
}
PARAM_INFO = {
    "128s": "n 16, h 63, d 7, h′ 9, FORS k 14 a 12, WOTS w 16, signature 7,856 B",
    "128f": "n 16, h 66, d 22, h′ 3, FORS k 33 a 6, WOTS w 16, signature 17,088 B",
    "shrincs": "n 16, h 45, d 5, h′ 9, FORS k 10 a 13, WOTS w 16, signature 5,776 B",
    "bonsai": "n 20, layers 8/8/16 (kept 7/7/9), FORS k 18 a 10, WOTS+C w 8, "
    "signature 7,812 B",
    "lean": "n 18, layers 5/5/18 (kept 5/5/10), FORS k 16 a 10, WOTS+C w 16, "
    "signature 5,646 B",
    "shrimps": "n 16, one layer h 12, PORS+FP k 8 a 17, WOTS+C w 16, signature 2,564 B",
}
MODELS = {
    "T3W1": "Safe 7 (T3W1)",
    "T3T1": "Safe 5 (T3T1)",
    "T3B1": "Safe 3 (T3B1)",
    "T2B1": "Safe 3 (T2B1)",
    "T2T1": "Model T (T2T1)",
}
BACKEND_ORDER = (
    "sha2-opt",
    "sha2-opt@secmon",
    "shake",
    "blake2",
    "sha2-hw-seed-replay-236c",
    "sha2-hw-ctx",
    "sha2-hw-ctx-exact",
)
OPS = (
    ("keygen", "keygen"),
    ("sign", "sign"),
    ("sign-cached", "sign, top tree cached"),
    ("verify", "verify"),
)
USB = (
    ("", "USB on"),
    ("-usb-masked", "USB IRQ masked"),
    ("-usb-stopped", "USB stopped"),
)


def where(backend: str, model: str) -> str:
    """The world and RAM a backend runs from (core/embed/sec/slh)."""
    if model != "T3W1":
        return "kernel" if model else ""
    if backend.endswith("@secmon") or backend.startswith("sha2-hw"):
        return "secmon (SRAM2)"
    return "kernel (SRAM5)"


def label(backend: str, model: str) -> str:
    w = where(backend, model)
    name = backend.split("@")[0]
    return f"{name}, {w}" if w else name


def cell(x: float | None, above: float | None, unit: str = "ms") -> str:
    if x is None:
        return "–"
    s = f"{x:,.3f} {unit}" if unit == "ms" else f"{x:,.0f} {unit}"
    if above:
        s += f" ({(x / above - 1) * 100:+.1f}%)"
    return s


def table(
    rows: t.Sequence[tuple[str, dict[str, float | None]]],
    cols: t.Sequence[tuple[str, str]],
    unit: str = "ms",
) -> str:
    """rows: (label, {column key: value}); each cell against the row above."""
    cols = [c for c in cols if any(r[1].get(c[0]) is not None for r in rows)]
    out = ["| | " + " | ".join(h for _, h in cols) + " |"]
    out.append("|---|" + "---:|" * len(cols))
    prev: dict[str, float | None] = {}
    for name, vals in rows:
        cells = [cell(vals.get(k), prev.get(k), unit) for k, _ in cols]
        out.append(f"| {name} | " + " | ".join(cells) + " |")
        prev = vals
    return "\n".join(out)


def split(name: str) -> tuple[str, str, str] | None:
    if not name.startswith(PREFIX):
        name = PREFIX + name
    parts = name[len(PREFIX) :].split("/")
    return (parts[0], parts[1], parts[2]) if len(parts) == 3 else None


def scheme_report(res: dict, model: str = "T3W1") -> str:
    """Per scheme: the operations by backend, then USB during signing, then
    the test vectors."""
    ms: dict[str, float] = {}
    for k, v in res.get("ms", {}).items():
        ms[k if k.startswith(PREFIX) else PREFIX + k] = float(v)
    vec = res.get("vectors", {})
    by_set: dict[str, dict[str, dict[str, float]]] = {}
    for k, v in ms.items():
        s = split(k)
        if s:
            by_set.setdefault(s[0], {}).setdefault(s[1], {})[s[2]] = v
    out = []
    dev = MODELS.get(model, model)
    for params in sorted(
        by_set, key=lambda p: list(TITLES).index(p) if p in TITLES else 99
    ):
        backends = sorted(
            by_set[params],
            key=lambda b: BACKEND_ORDER.index(b) if b in BACKEND_ORDER else 99,
        )
        title = TITLES.get(params, params)
        out.append(f"### {title}, {dev}: {PARAM_INFO.get(params, '')}\n")
        rows = [
            (label(b, model), {op: by_set[params][b].get(op) for op, _ in OPS})
            for b in backends
        ]
        out.append(table(rows, OPS) + "\n")
        usb_rows = []
        for b in backends:
            for suffix, state in USB:
                usb_rows.append(
                    (
                        f"{label(b, model)}, {state}",
                        {
                            op: by_set[params][b].get(op + suffix)
                            for op in ("sign", "sign-cached")
                        },
                    )
                )
        if any(v is not None for _, r in usb_rows for v in r.values()):
            out.append(f"USB during signing, {title}:\n")
            out.append(
                table(
                    usb_rows,
                    (("sign", "sign"), ("sign-cached", "sign, top tree cached")),
                )
                + "\n"
            )
        tv = [f"{b} {vec[f'{params}/{b}']}" for b in backends if f"{params}/{b}" in vec]
        if tv:
            out.append("Test vectors: " + ", ".join(tv) + "\n")
    return "\n".join(out)


BACKEND_COLS = (
    ("keygen", "keygen"),
    ("sign", "sign"),
    ("sign-cached", "sign, top tree cached"),
    ("verify", "verify"),
    ("sign-usb-masked", "sign, USB IRQ masked"),
    ("sign-cached-usb-masked", "sign cached, USB IRQ masked"),
    ("sign-usb-stopped", "sign, USB stopped"),
    ("sign-cached-usb-stopped", "sign cached, USB stopped"),
)


def backend_table(
    runs: t.Sequence[tuple[str, str, dict]],
    params: str,
    reference: str,
    model: str = "T3W1",
    columns: t.Sequence[tuple[str, str]] = BACKEND_COLS,
) -> str:
    """Every backend of one parameter set over one or more builds (runs:
    (build, world where its software backends run or "", result)): the
    reference backend of the first build first, in absolute values, every
    other row as its change against it (its time in brackets), then the
    known-answer checks."""
    rows: list[tuple[str, str, dict[str, float]]] = []  # build, label, ms
    vectors: list[str] = []
    for build, world, res in runs:
        ms: dict[str, dict[str, float]] = {}
        for k, v in res.get("ms", {}).items():
            s = split(k)
            if s and s[0] == params:
                ms.setdefault(s[1], {})[s[2]] = float(v)
        order = sorted(
            ms,
            key=lambda b: (
                b != reference,
                BACKEND_ORDER.index(b) if b in BACKEND_ORDER else 99,
            ),
        )
        for b in order:
            w = where(b, model) if b.startswith("sha2-hw") or not world else world
            rows.append((build, f"{b.split('@')[0]}, {w}", ms[b]))
            vec = res.get("vectors", {}).get(f"{params}/{b}")
            if vec:
                vectors.append(f"{b}, {w}: {vec}")
    if not rows or not runs:
        return f"(no {params} results)"
    cols = [c for c in columns if any(c[0] in r[2] for r in rows)]
    dev = MODELS.get(model, model)
    out = [
        f"### {TITLES.get(params, params)}, {dev}: {PARAM_INFO.get(params, '')}\n",
        "Mean of the runs. First row: the reference, absolute values; every "
        "other row: its change against the first (its time in brackets).\n",
        "| backend | build | " + " | ".join(h for _, h in cols) + " |",
        "|---|---|" + "---:|" * len(cols),
    ]
    ref = rows[0][2]
    for i, (build, name, ms_b) in enumerate(rows):
        cells = [f"**reference, absolute: {name}**" if i == 0 else name, build]
        for k, _ in cols:
            v, r = ms_b.get(k), ref.get(k)
            if v is None:
                cells.append("–")
            elif i == 0 or not r:
                cells.append(f"{v:,.3f} ms")
            else:
                cells.append(f"{(v / r - 1) * 100:+.2f}% ({v:,.3f} ms)")
        out.append("| " + " | ".join(cells) + " |")
    if vectors:
        out.append("\nKnown answers: " + "; ".join(vectors))
    return "\n".join(out)


# The suite: keygen and signing with the progress bar at its cheapest
# (border only, skipped while the display is busy, FORS in one step);
# SHRIMPS (PORS+FP) signs in one call, without progress.
SUITE_COLS = (
    ("keygen-progress", "keygen"),
    ("sign-progress", "sign"),
    ("sign-cached-progress", "sign, top tree cached"),
    ("keygen-progress-usb-masked", "keygen, USB IRQ masked"),
    ("sign-progress-usb-masked", "sign, USB IRQ masked"),
    ("sign-cached-progress-usb-masked", "sign cached, USB IRQ masked"),
    ("sign-redundant-progress-usb-masked", "sign redundant, USB IRQ masked"),
    (
        "sign-cached-redundant-progress-usb-masked",
        "sign cached redundant, USB IRQ masked",
    ),
    ("sign-cached", "sign cached, no progress (PORS+FP)"),
    ("sign-cached-usb-masked", "sign cached, USB IRQ masked, no progress"),
)

STEPPED_COLS = (
    ("stepped-usb-masked", "in steps"),
    ("stepped-progress-usb-masked", "progress screen"),
    ("stepped-border-usb-masked", "border only"),
    ("stepped-border-skip-usb-masked", "border, skipped while busy"),
    ("stepped-progress-painttime-usb-masked", "time in the paints"),
    ("stepped-border-painttime-usb-masked", "time in border paints"),
)
# Steps: FORS trees k and layers d.
KD = {
    "128s": (14, 7),
    "128f": (33, 22),
    "shrincs": (10, 5),
    "bonsai": (18, 3),
    "lean": (16, 3),
}


def stepped_table(
    runs: t.Sequence[tuple[str, str, dict]], params: str, model: str = "T3W1"
) -> str:
    """Signing with the top tree cached, USB interrupt masked: per backend
    one call in absolute values, then a row per FORS mode (a step per tree,
    FORS in one step) with the stepped runs against that call (the paint
    times absolute)."""
    k, d = KD.get(params, (0, 0))
    modes = (
        ("cached-", f"a step per FORS tree ({k} + {d})"),
        ("cached-", f"FORS in one step (1 + {d})"),
    )
    rows = []
    for build, world, res in runs:
        ms: dict[str, dict[str, float]] = {}
        for key, v in res.get("ms", {}).items():
            sp = split(key)
            if sp and sp[0] == params:
                ms.setdefault(sp[1], {})[sp[2]] = float(v)
        for b in sorted(
            ms, key=lambda b: BACKEND_ORDER.index(b) if b in BACKEND_ORDER else 99
        ):
            if not any("stepped" in op for op in ms[b]):
                continue
            w = where(b, model) if b.startswith("sha2-hw") or not world else world
            one = ms[b].get("sign-cached-usb-masked")
            for i, (_, label_) in enumerate(modes):
                vals = {}
                for col, _ in STEPPED_COLS:
                    op = "sign-cached-" + (
                        col if i == 0 else col.replace("stepped-", "stepped-fors1-", 1)
                    )
                    if op == "sign-cached-stepped-fors1-border-skip-usb-masked":
                        op = "sign-cached-progress-usb-masked"  # the suite's
                    vals[col] = ms[b].get(op)
                if any(v is not None for v in vals.values()):
                    rows.append((f"{b.split('@')[0]}, {w}", build, label_, one, vals))
    if not rows:
        return ""
    cols = [c for c in STEPPED_COLS if any(r[4].get(c[0]) is not None for r in rows)]
    out = [
        f"Signing in steps, {TITLES.get(params, params)} (top tree cached, USB "
        "interrupt masked). Per row: one call in absolute values, the stepped "
        "runs as their change against it, the time inside the paints "
        "absolute.\n",
        "| backend | build | steps | one call | "
        + " | ".join(h for _, h in cols)
        + " |",
        "|---|---|---|---:|" + "---:|" * len(cols),
    ]
    for name, build, mode, one, vals in rows:
        cells = [name, build, mode, f"{one:,.3f} ms" if one else "–"]
        for col, _ in cols:
            v = vals.get(col)
            if v is None:
                cells.append("–")
            elif "painttime" in col or not one:
                cells.append(f"{v:,.3f} ms")
            else:
                cells.append(f"{(v / one - 1) * 100:+.2f}% ({v - one:+,.1f} ms)")
        out.append("| " + " | ".join(cells) + " |")
    return "\n".join(out) + "\n"


def footprint_table(builds: t.Sequence[tuple[str, str, dict]]) -> str:
    """builds: (name, description, footprint {world: {flash, ram, stack}}).
    Per world: the first build in absolute values, the others as their
    change against it."""
    worlds = [w for w in ("secmon", "kernel") if any(w in fp for _, _, fp in builds)]
    out = [
        "SLH footprint (core/tools/slh_footprint.py: flash and RAM as linked, "
        "worst static stack of the SLH entry). First row: the reference "
        "build, absolute values; every other row: its change against it.\n",
        "| build | "
        + " | ".join(f"{w} {k}" for w in worlds for k in ("flash", "RAM", "stack"))
        + " |",
        "|---|" + "---:|" * (3 * len(worlds)),
    ]
    base = builds[0][2]
    for i, (name, what, fp) in enumerate(builds):
        cells = [f"**reference, absolute: {name}** ({what})" if i == 0 else name]
        for w in worlds:
            for k in ("flash", "ram", "stack"):
                v = fp.get(w, {}).get(k)
                b = base.get(w, {}).get(k)
                if v is None:
                    cells.append("–")
                elif i == 0 or b is None:
                    cells.append(f"{v:,} B")
                else:
                    cells.append(f"{v - b:+,} B")
        out.append("| " + " | ".join(cells) + " |")
    return "\n".join(out)


def parts_table(builds: t.Sequence[tuple[str, str, dict]]) -> str:
    """Secmon builds of one configuration, each leaving a part out: the
    first (all parts) in absolute values, the others against it. The
    framework (the signer and its hash backends) apart from the benchmark
    harness (entry, known-answer tables, probes)."""

    def cols(fp: dict) -> list[int]:
        w = fp.get("secmon", {})
        h = w.get("harness", {})
        return [
            w.get("flash", 0) - h.get("flash", 0),
            w.get("ram", 0) - h.get("ram", 0),
            h.get("flash", 0),
            w.get("stack", 0),
        ]

    out = [
        "SLH in secmon by part (128s alone): framework = signer and hash "
        "backends, harness = benchmark entry, known-answer tables, probes; "
        "stack: worst static stack of the SLH entry. First row: every part, "
        "absolute values; every other row: its change against it.\n",
        "| build | framework flash | framework RAM | harness flash | stack |",
        "|---|---:|---:|---:|---:|",
    ]
    base = cols(builds[0][2])
    for i, (_, what, fp) in enumerate(builds):
        c = cols(fp)
        label = f"**reference, absolute: {what}**" if i == 0 else what
        cells = [f"{v:,} B" if i == 0 else f"{v - b:+,} B" for v, b in zip(c, base)]
        out.append(f"| {label} | " + " | ".join(cells) + " |")
    return "\n".join(out)


def short_name(name: str) -> str:
    """slh/128s/sha2-hw-ctx/sign-cached-usb-masked -> 128s ctx
    sign-cached masked"""
    n = name.replace(PREFIX, "").replace("sha2-hw-", "").replace("/", " ")
    return n.replace("-usb-masked", " masked").replace("-usb-stopped", " stopped")


def summary_table(exps: t.Sequence[tuple[str, str, dict]]) -> str:
    """One row per experiment, one column per benchmark and the secmon
    SLH flash: the first row (the baseline) in absolute values, every other
    row as its change against it."""
    names: list[str] = []
    for _, _, r in exps:
        for k in r.get("ms", {}):
            if k not in names:
                names.append(k)
    if not exps:
        return ""
    base = exps[0][2]
    worlds = [w for w in ("secmon", "kernel") if w in base.get("footprint", {})]
    head = ["experiment"] + [short_name(k) for k in names]
    head += [f"{w} flash" for w in worlds]
    out = ["| " + " | ".join(head) + " |", "|---|" + "---:|" * (len(head) - 1)]
    for i, (n, what, r) in enumerate(exps):
        # The reference row says what it is: the variant and that its
        # values are absolute.
        cells = [f"{n}: {what} (absolute)" if i == 0 else n]
        for k in names:
            v, b = r.get("ms", {}).get(k), base.get("ms", {}).get(k)
            if v is None:
                cells.append("–")
            elif i == 0 or not b:
                cells.append(f"{float(v):,.3f} ms")
            else:
                cells.append(f"{(float(v) / float(b) - 1) * 100:+.2f}%")
        for w in worlds:
            v = r.get("footprint", {}).get(w, {}).get("flash")
            b = base["footprint"][w].get("flash")
            if v is None:
                cells.append("–")
            elif i == 0:
                cells.append(f"{v:,} B")
            else:
                cells.append(f"{v - b:+,} B")
        out.append("| " + " | ".join(cells) + " |")
    return "\n".join(out)


def experiments_report(exps: t.Sequence[tuple[str, str, dict]]) -> str:
    """exps: (name, description, result) with result["ms"] and optionally
    result["footprint"] ({world: {flash, ram, stack}}). The first is the
    baseline. First a summary (the baseline in absolute values, every other
    experiment against it), then per world and per benchmark each row
    against the row above, with a column against the baseline."""
    out = ["| experiment | what changes |", "|---|---|"]
    out += [f"| {n} | {d} |" for n, d, _ in exps]
    out.append("")
    out.append(
        "Summary. First row: the reference build, absolute values (ms: mean of "
        "the runs, USB interrupt masked where the name says so; flash: SLH "
        "code as linked). Every other row: its change against the first.\n"
    )
    out.append(summary_table(exps) + "\n")
    worlds = sorted({w for _, _, r in exps for w in r.get("footprint", {})})
    for w in worlds:
        rows = [
            (
                n,
                {
                    k: r.get("footprint", {}).get(w, {}).get(k)
                    for k in ("flash", "ram", "stack")
                },
            )
            for n, _, r in exps
        ]
        out.append(f"SLH footprint, {w}:\n")
        out.append(
            table(
                rows, (("flash", "flash"), ("ram", "RAM"), ("stack", "stack")), unit="B"
            )
            + "\n"
        )
    names: list[str] = []
    for _, _, r in exps:
        for k in r.get("ms", {}):
            if k not in names:
                names.append(k)
    base = exps[0][2].get("ms", {}) if exps else {}
    for k in names:
        rows = [(n, {"v": r.get("ms", {}).get(k)}) for n, _, r in exps]
        b = base.get(k)
        out.append(f"{k.replace(PREFIX, '')}:\n")
        lines = table(rows, (("v", "time"),)).splitlines()
        lines[0] += " vs baseline |"
        lines[1] += "---:|"
        for i, (_, _, r) in enumerate(exps):
            v = r.get("ms", {}).get(k)
            rel = (
                f"{(float(v) / float(b) - 1) * 100:+.2f}%"
                if v is not None and b
                else "–"
            )
            lines[2 + i] += f" {rel} |"
        out.append("\n".join(lines) + "\n")
    return "\n".join(out)


@click.command()
@click.argument("results", nargs=-1, type=click.Path(exists=True, dir_okay=False))
@click.option("-m", "--model", default="T3W1", show_default=True)
def cli(results: tuple[str, ...], model: str) -> None:
    """The tables of each results JSON (see the module doc)."""
    for path in results:
        res = json.loads(Path(path).read_text())
        if "ms" not in res:
            res = {"ms": res}
        click.echo(scheme_report(res, res.get("model", model)))


if __name__ == "__main__":
    cli()
