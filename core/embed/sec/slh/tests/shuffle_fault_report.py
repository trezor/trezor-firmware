#!/usr/bin/env python3
# The tables of the shuffle fault experiment (test_slh_shuffle_fault.c,
# `make shuffle_fault`): outcome rates per build and fault model with 95%
# Wilson intervals, the leaks by the place the fault landed, and the
# measured chance that both passes ran the same work at the faulted offset
# against the shuffles' analytic one.
#   shuffle_fault_report.py <dir>   (logs <build>.<model>.log, strat/*.log)

import collections
import math
import sys
from pathlib import Path

PLACES = ["digest", "fors", "fors_T", "wots_sig", "leaf", "T_len", "node", "jitter"]
LEAKS = ("leak_valid", "leak_invalid", "leak_partial")
# 128s: k FORS trees, len WOTS chains, layer trees of 2^9 leaves cut 2^5 at
# a time (the two-level order: a node slot of level l holds one of the
# nodes in 32 parts x pairs, 9 levels -> 9 / 511 on average).
K, LEN, LEAVES, H = 14, 35, 512, 9


def wilson(x, n, z=1.96):
    if n == 0:
        return (float("nan"),) * 3
    p = x / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return p, max(0.0, c - h), min(1.0, c + h)


def pct(x, n):
    p, lo, hi = wilson(x, n)
    if n == 0:
        return "-"
    return f"{100 * p:.1f}% [{100 * lo:.1f}, {100 * hi:.1f}]"


def parse(path):
    run = {"trials": [], "calls": {}, "flags": {}}
    for line in path.read_text().splitlines():
        if line.startswith("# build"):
            ws = line.split()
            run["mode"] = ws[2]
            for key in ("verify", "fors", "wots", "leaves", "chains", "delays"):
                run["flags"][key] = int(ws[ws.index(key) + 1])
            # Later builds: the FORS subtree order, the levels hashed again.
            for key in ("subtrees", "recheck"):
                run["flags"][key] = int(ws[ws.index(key) + 1]) if key in ws else 0
        elif line.startswith("# pass 1 calls by place:"):
            w = line.split(":", 1)[1].split()
            run["calls"] = {a: int(b) for a, b in zip(w[0::2], w[1::2])}
        elif line.startswith("#") or not line.strip():
            continue
        else:
            w = line.split()
            run["trials"].append(
                {
                    "cat1": w[4],
                    "cat2": w[5],
                    "same": int(w[6]),
                    "fired2": int(w[9]),
                    "outcome": w[10],
                    "below": int(w[13]),
                    "fors": int(w[15]),
                }
            )
    return run


def analytic_same(place, run):
    """The chance the shuffles put the same work at an offset of `place`."""
    f, mode = run["flags"], run["mode"]
    if f["delays"]:
        return None
    step = mode == "per-step"
    if place == "fors":
        # The trees' order, and with the subtree order one of 32 subtrees
        # (the 31 H calls above them: hashed twice, not counted here).
        trees = 1 / K if f["fors"] and not step else 1.0
        return trees / 32 if f["subtrees"] else trees
    if place == "wots_sig":
        return 1 / LEN if f["wots"] and not step else 1.0
    if place == "leaf":
        return (1 / LEAVES if f["leaves"] else 1.0) * (1 / LEN if f["chains"] else 1.0)
    if place == "T_len":
        return 1 / LEAVES if f["leaves"] else 1.0
    if place == "node":
        # Hashed again: the same wrong node in both passes is refused.
        if f["recheck"] and f["leaves"]:
            return 0.0
        return H / (LEAVES - 1) if f["leaves"] else 1.0
    return 1.0  # digest, fors_T: never moved


def is_leak(t):
    return t["outcome"] in LEAKS


def exposes(t):
    return is_leak(t) and (t["below"] > 0 or t["fors"] > 0)


def main():
    d = Path(sys.argv[1] if len(sys.argv) > 1 else "shuffle_fault_out")
    runs = {}
    for p in sorted(d.glob("*.log")):
        if p.name == "make.log":
            continue
        b, m = p.name[: -len(".log")].rsplit(".", 1)
        runs[(b, m)] = parse(p)
    strat = collections.defaultdict(list)  # (build, model, place) -> trials
    for p in sorted((d / "strat").glob("*.log")):
        b, m, c = p.name[: -len(".log")].split(".")
        strat[(b, m, c)] = parse(p)["trials"]
    out = []
    pr = out.append

    pr("## Outcomes (uniform offsets over a pass)\n")
    pr(
        "| build | mode | verify | shuffles F/W/L/C/S, recheck | delays | model | n | refused | "
        "clean | leak [95% CI] | valid | invalid | partial | one-time key exposed |"
    )
    pr("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for (b, m), r in runs.items():
        t = r["trials"]
        n = len(t)
        c = collections.Counter(x["outcome"] for x in t)
        leak = sum(c[o] for o in LEAKS)
        f = r["flags"]
        pr(
            f"| {b} | {r['mode']} | {f['verify']} | {f['fors']}{f['wots']}"
            f"{f['leaves']}{f['chains']}{f['subtrees']}, {f['recheck']} | "
            f"{f['delays']} | {m} | {n} | "
            f"{c['refused']} | {c['clean']} | {pct(leak, n)} | "
            f"{c['leak_valid']} | {c['leak_invalid']} | {c['leak_partial']} | "
            f"{sum(exposes(x) for x in t)} |"
        )

    pr("\n## Leaks by place (uniform draws; flip and skip pooled)\n")
    pr(
        "The chain model is left out: it moves a draw to the next chain step, "
        "so the draws in FORS all land on the first chain step of layer 0's "
        "WOTS signature (wots_sig).\n"
    )
    builds = sorted(
        {b for b, _ in runs},
        key=lambda b: list(runs).index(next(k for k in runs if k[0] == b)),
    )
    pr("| build | " + " | ".join(PLACES) + " |")
    pr("|---|" + "---|" * len(PLACES))
    for b in builds:
        t = [
            x
            for (bb, m), r in runs.items()
            if bb == b and m != "chain"
            for x in r["trials"]
        ]
        cells = []
        for c in PLACES:
            tc = [x for x in t if x["cat1"] == c]
            cells.append(f"{sum(map(is_leak, tc))}/{len(tc)}" if tc else "-")
        pr(f"| {b} | " + " | ".join(cells) + " |")

    if strat:
        pr(
            "\n## Stratified: leak rate given the place (offsets drawn in that place only)\n"
        )
        pr("Same work: as below, among the draws pass 2 reached.\n")
        pr(
            "| build | model | place | n | same work | analytic same | leak [95% CI] | "
            "valid leaks | one-time key exposed |"
        )
        pr("|---|---|---|---|---|---|---|---|---|")
        for (b, m, c), t in strat.items():
            r = runs.get((b, m)) or runs.get((b, "flip"))
            a = analytic_same(c, r) if r else None
            n = len(t)
            reached = [x for x in t if x["cat2"] != "-"]
            same = sum(x["same"] for x in reached) / max(1, len(reached))
            pr(
                f"| {b} | {m} | {c} | {n} | {same:.4f} | "
                f"{'-' if a is None else f'{a:.4f}'} | {pct(sum(map(is_leak, t)), n)} | "
                f"{sum(x['outcome'] == 'leak_valid' for x in t)} | "
                f"{sum(map(exposes, t))} |"
            )

    pr(
        "\n## Same work at the offset: measured vs analytic, and the predicted leak rate\n"
    )
    pr(
        "Predicted leak = sum over places of (share of pass-1 calls) x (analytic "
        "same-work chance) x (leak rate given the place in the build without "
        "shuffles, same mode, verify and model; stratified where measured).\n"
    )
    pr(
        "Same work measured: the share of draws whose pass-2 call at the offset "
        "had the pass-1 call's address (draws refused in pass 1, a top-layer "
        "fault against PK.root, left out).\n"
    )
    pr(
        "| build | model | n | same work measured | same work analytic | "
        "leak measured | leak predicted |"
    )
    pr("|---|---|---|---|---|---|---|")
    for (b, m), r in runs.items():
        if r["flags"]["delays"] or m == "chain":
            continue
        base = (
            b.replace("_nofors", "")
            .replace("_nowots", "")
            .replace("_noleaves", "")
            .replace("_nochains", "")
        )
        base = base if base.endswith("_noshuf") else base + "_noshuf"
        ref = runs.get((base, m))
        t = r["trials"]
        n = len(t)
        calls = r["calls"]
        total = sum(calls.values())
        a_same = sum(calls[c] / total * analytic_same(c, r) for c in calls if calls[c])
        pred = None
        if ref is not None:
            pred = 0.0
            for c in calls:
                if not calls[c]:
                    continue
                tc = strat.get((base, m, c)) or [
                    x for x in ref["trials"] if x["cat1"] == c
                ]
                if not tc:
                    continue
                lr = sum(map(is_leak, tc)) / len(tc)
                pred += calls[c] / total * analytic_same(c, r) * lr
        reached = [x for x in t if x["cat2"] != "-"]
        same = sum(x["same"] for x in reached)
        pr(
            f"| {b} | {m} | {n} | {pct(same, len(reached))} | {100 * a_same:.2f}% | "
            f"{pct(sum(map(is_leak, t)), n)} | "
            f"{'-' if pred is None else f'{100 * pred:.2f}%'} |"
        )
    pr("\n## Chain-step skips, weighted by chain steps\n")
    pr(
        "The chain model's leak rate per place, and over all chain steps of a "
        "pass (128s: 1,881,600 in layer-tree leaves, sum of digits = calls "
        "minus PRFs in WOTS signatures).\n"
    )
    pr(
        "| build | n leaf | leak leaf | n wots_sig | leak wots_sig | "
        "leak per chain step |"
    )
    pr("|---|---|---|---|---|---|")
    for (b, m), r in runs.items():
        if m != "chain":
            continue
        t = r["trials"]
        wl = 7 * 512 * 35 * 15
        ws = r["calls"].get("wots_sig", 0) - 7 * 35
        cells, rate = [], 0.0
        for c, w in (("leaf", wl), ("wots_sig", ws)):
            tc = [x for x in t if x["cat1"] == c]
            lk = sum(map(is_leak, tc))
            cells += [str(len(tc)), pct(lk, len(tc))]
            if tc:
                rate += w / (wl + ws) * lk / len(tc)
        pr(f"| {b} | " + " | ".join(cells) + f" | {100 * rate:.3f}% |")
    text = "\n".join(out) + "\n"
    (d / "report.md").write_text(text)
    print(text)


if __name__ == "__main__":
    main()
