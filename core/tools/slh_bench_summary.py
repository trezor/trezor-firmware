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
# You should have received the License along with this library.
# If not, see <https://www.gnu.org/licenses/lgpl-3.0.html>.

"""Speed per operation from an SLH benchmark run (SLH_BENCH_JSON of
tests/device_tests/test_benchmark_slh.py), as a Markdown table: mean, fastest,
slowest and spread of the runs, and the known-answer check of each set.

With --compare A,B, two parameter sets of the same run instead (say
leanSPHINCS-160 standard against its SHA-256 variant): per operation both
have, the fastest C backend and the fastest Rust backend of each, and the
speed-up (A's time over B's).

With --baseline, a second run (an earlier run, or the other implementation)
is compared operation by operation; --any-backend matches the operations by
set and operation alone (sha2-small against sha2-opt); --max-slowdown fails
the command when an operation got slower by more than that many percent.

    core/tools/slh_bench_summary.py slh-bench.json
    core/tools/slh_bench_summary.py slh-bench-small.json \
        --baseline slh-bench-fast.json --any-backend
"""

from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

import click


def load(path: Path) -> dict:
    return json.loads(path.read_text())


def op_key(name: str) -> str:
    """slh/<set>/<backend>/<op> without the backend."""
    parts = name.split("/")
    return "/".join(parts[:2] + parts[3:]) if len(parts) == 4 else name


def fmt_ms(ms: float, scale: float | None = None) -> str:
    """ms as ms, or seconds from 10 s (scale: the value that picks the
    unit). Seconds keep ms precision, so a change is checkable from them."""
    return f"{ms / 1000:,.3f} s" if (scale or ms) >= 10_000 else f"{ms:,.1f} ms"


def compare_sets(
    ms: dict, a: str, b: str, la: str | None = None, lb: str | None = None
) -> None:
    """Set b against set a: the fastest C and Rust backend of each, per
    operation both have (la, lb: their column names; default the sets)."""
    la, lb = la or a, lb or b
    best: dict = {}  # (set, op, signer) -> (ms, backend)
    for name, v in ms.items():
        parts = name.split("/")
        if len(parts) != 4 or parts[1] not in (a, b):
            continue
        _, params, backend, op = parts
        signer = "Rust" if backend.startswith("rust-") else "C"
        k = (params, op, signer)
        if k not in best or v < best[k][0]:
            best[k] = (v, backend)
    print(f"| operation | signer | {la} | {lb} | speed-up |")
    print("| --- | --- | ---: | ---: | ---: |")
    rows = 0
    for op in sorted({k[1] for k in best}):
        for signer in ("C", "Rust"):
            x, y = best.get((a, op, signer)), best.get((b, op, signer))
            if not (x and y):
                continue
            u = max(x[0], y[0])
            print(
                f"| {op} | {signer} | {fmt_ms(x[0], u)} ({x[1]}) | "
                f"{fmt_ms(y[0], u)} ({y[1]}) | {x[0] / y[0]:.1f}× |"
            )
            rows += 1
    if not rows:
        print(f"| (no operation timed in both {a} and {b}) | | | | |")


@click.command()
@click.argument("results", type=click.Path(exists=True, path_type=Path))
@click.option("--baseline", type=click.Path(exists=True, path_type=Path))
@click.option("--any-backend", is_flag=True, help="Match by set and operation.")
@click.option("--max-slowdown", type=float, help="Fail above this many percent.")
@click.option("--compare", help="Two sets of this run, A,B: B against A.")
@click.option("--labels", help="With --compare: the two columns' names, A;B.")
def cli(
    results: Path,
    baseline: Path | None,
    any_backend: bool,
    max_slowdown: float | None,
    compare: str | None,
    labels: str | None,
) -> None:
    res = load(results)
    if compare:
        a, b = compare.split(",")
        la, lb = labels.split(";") if labels else (None, None)
        compare_sets(res.get("ms", {}), a, b, la, lb)
        return
    key = op_key if any_backend else (lambda name: name)
    base = {key(k): (k, v) for k, v in load(baseline)["ms"].items()} if baseline else {}
    samples = res.get("samples", {})
    rows = []
    worst = 0.0
    # One run of each (CI's default): its time alone, no spread columns.
    single = all(len(samples.get(k) or [0]) == 1 for k in res.get("ms", {}))
    head = (
        "| operation | time |"
        if single
        else "| operation | mean | fastest | slowest | spread | runs |"
    )
    rule = "| --- | ---: |" if single else "| --- | ---: | ---: | ---: | ---: | ---: |"
    if base:
        head += " baseline | change |"
        rule += " ---: | ---: |"
    for name in sorted(res.get("ms", {})):
        ms = res["ms"][name]
        s = samples.get(name) or [ms]
        spread = statistics.pstdev(s) / ms * 100 if len(s) > 1 and ms else 0.0
        bname, b = base.get(key(name), (None, None))
        # One unit per row, the baseline's included.
        u = max(ms, b or 0)
        row = (
            f"| `{name.removeprefix('slh/')}` | {fmt_ms(ms, u)} |"
            if single
            else f"| `{name.removeprefix('slh/')}` | {fmt_ms(ms, u)} | "
            f"{fmt_ms(min(s), u)} | {fmt_ms(max(s), u)} | {spread:.2f}% | {len(s)} |"
        )
        if base:
            if b:
                change = (ms - b) / b * 100
                worst = max(worst, change)
                # The baseline's backend where it is another (--any-backend).
                other = (
                    bname.split("/")[2]
                    if bname != name and bname.count("/") == 3
                    else ""
                )
                row += f" {fmt_ms(b, u)}{f' ({other})' if other else ''} | {change:+.2f}% |"
            else:
                row += " — | — |"
        rows.append(row)
    print("### Speed per operation\n")
    print(head)
    print(rule)
    print("\n".join(rows) if rows else "| (no results) |")
    vectors = res.get("vectors", {})
    if vectors:
        print("\n### Known answers\n")
        print("| set / backend | result |")
        print("| --- | --- |")
        for k in sorted(vectors):
            print(f"| `{k}` | {vectors[k]} |")
    if base and max_slowdown is not None and worst > max_slowdown:
        print(f"\nSlower than the baseline by {worst:.2f}% (limit {max_slowdown}%).")
        sys.exit(1)


if __name__ == "__main__":
    cli()
