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

With --flash, the footprint of the image the run timed
(slh_rust_footprint.py --map): every row also gives the signer's flash.

With --baseline, a second run (an earlier run, or another variant of the
signer) is compared operation by operation; --any-backend matches the
operations by set and operation alone (rust-sha2 against rust-sha2-hw);
--max-slowdown fails the command when an operation got slower by more than
that many percent.

    core/tools/slh_bench_summary.py slh-bench.json --flash slh-footprint.json
    core/tools/slh_bench_summary.py slh-bench-smallft.json \
        --baseline slh-bench-ext.json --any-backend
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


@click.command()
@click.argument("results", type=click.Path(exists=True, path_type=Path))
@click.option("--baseline", type=click.Path(exists=True, path_type=Path))
@click.option("--any-backend", is_flag=True, help="Match by set and operation.")
@click.option("--max-slowdown", type=float, help="Fail above this many percent.")
@click.option(
    "--flash",
    type=click.Path(exists=True, path_type=Path),
    help="slh_rust_footprint.py --map of the image: the signer's flash per row.",
)
def cli(
    results: Path,
    baseline: Path | None,
    any_backend: bool,
    max_slowdown: float | None,
    flash: Path | None,
) -> None:
    res = load(results)
    signer_flash = f"{load(flash)['signer_flash']:,} B" if flash else None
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
    if signer_flash:
        head += " signer flash |"
        rule += " ---: |"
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
        if signer_flash:
            row += f" {signer_flash} |"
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
