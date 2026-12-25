#!/usr/bin/env python3
"""Report fault_simulator campaigns by function+offset; gate on some of them.

usage: summarize.py <secmon.elf> <meta.json> [--gate LOG]... [--report LOG]...
                    [--allow FILE] [--markdown FILE]

Each fault of an attack is reported at its injection point (a glitch_N lists
the N instructions it skips; the first is where it hits). Attacks with a fault
inside a stub (a patched function) are harness artefacts and not counted.
Exits 1 if a --gate log has an attack the allowlist does not name, or did not
finish (no "Successful attacks" line: the simulator failed). Allowlist lines
name an attack as its faults joined by " + ", each "<function>+0x<offset>
<kind>" (kind: glitch, regbf, regflood, cmdbf); "#" starts a comment.
"""
import argparse
import bisect
import json
import re
import sys
from collections import defaultdict

from elftools.elf.elffile import ELFFile

ap = argparse.ArgumentParser()
ap.add_argument("elf")
ap.add_argument("meta")
ap.add_argument("--gate", action="append", default=[])
ap.add_argument("--report", action="append", default=[])
ap.add_argument("--allow")
ap.add_argument("--markdown")
ap.add_argument("--title", default="T3W1 secmon")
args = ap.parse_args()

meta = json.load(open(args.meta))
# Rust functions by their demangled names without generic arguments
# (prephase_rust.py; a repeated name gets 'N)
names = {int(a, 16): v for a, v in meta.get("names", {}).items()}
funcs = []
for s in ELFFile(open(args.elf, "rb")).get_section_by_name(".symtab").iter_symbols():
    if s["st_info"]["type"] == "STT_FUNC" and s["st_size"]:
        a = s["st_value"] & ~1
        funcs.append((a, s["st_size"], names.get(a, s.name)))
funcs.sort()
starts = [f[0] for f in funcs]
stub_ranges = [(a, a + n) for a, n in meta["stubs"].values()]
allowed = set()
if args.allow:
    for ln in open(args.allow):
        ln = ln.split("#")[0].strip()
        if ln:
            allowed.add(" ".join(ln.split()))


def where(addr):
    i = bisect.bisect_right(starts, addr) - 1
    if i >= 0 and addr < funcs[i][0] + funcs[i][1]:
        return f"{funcs[i][2]}+0x{addr - funcs[i][0]:x}"
    return f"0x{addr:x}"


LINE = re.compile(r"^0x([0-9A-F]+):\s+(.*?)\s+->\s+(.+?)\s+\((\S+)\)")


def read(log):
    attacks, cur, done, tests = [], None, False, 0
    for ln in open(log):
        if ln.startswith("Attack number"):
            cur = []
            attacks.append(cur)
        elif ln.startswith("Successful attacks"):
            done = True
        elif ln.startswith("Overall tests executed"):
            tests = int(ln.split()[-1])
        elif cur is not None and (m := LINE.match(ln.strip())):
            cur.append((int(m.group(1), 16), m.group(2), m.group(4)))
    groups, artefacts = defaultdict(int), 0
    for att in attacks:
        if not att:
            continue
        if any(lo <= a < hi for a, _, _ in att for lo, hi in stub_ranges):
            artefacts += 1
            continue
        faults, i = [], 0
        while i < len(att):
            a, ins, spec = att[i]
            faults.append((where(a), ins, spec.split("_")[0], spec))
            # a glitch_N's further lines are the instructions it skips
            i += int(spec.split("_")[1]) if spec.startswith("glitch_") else 1
        groups[tuple(faults)] += 1
    return done, tests, groups, artefacts


failed = False
unfinished, findings = [], 0
md = ["| campaign | tests | attacks | gate |", "|---|--:|--:|---|"]
details = []
for log in args.gate + args.report:
    gated = log in args.gate
    done, tests, groups, artefacts = read(log)
    name = lambda g: " + ".join(f"{w} {k}" for w, _, k, _ in g)  # noqa: E731
    bad = [g for g in groups if name(g) not in allowed] if gated else []
    if not gated:
        status = "report"
    elif not done:
        status = "FAIL (did not finish)"
    else:
        status = "FAIL" if bad else "pass"
    failed |= status.startswith("FAIL")
    if gated and not done:
        unfinished.append(log)
    findings += sum(groups[g] for g in bad)
    n = sum(groups.values())
    print(f"== {log}: {n} attacks ({artefacts} inside stubs), {tests} tests: {status}")
    md.append(f"| {log} | {tests} | {n} | {status} |")
    for g, c in sorted(groups.items()):
        key = " + ".join(f"{w} `{ins}` {spec}" for w, ins, _, spec in g)
        mark = "  NEW" if g in bad else ""
        print(f"  {c:4d}  {key}{mark}")
        if gated or len(details) < 200:
            details.append(f"- {log}: {c}x {key}{mark}")

if args.markdown:
    # What is released: the corrupted unit (the pass-2 step), or on the
    # final step (prephase.py --final) a signature that does not verify.
    final = meta.get("final", False)
    what = ("a signature that does not verify (the release token set)" if final
            else "the corrupted unit")
    with open(args.markdown, "w") as f:
        f.write(f"## SLH fault simulation ({args.title})\n\n")
        # What the job's colour means, first: a finding, a campaign that did
        # not finish, or a pass.
        if findings:
            f.write(f"**Result: FAIL, a finding.** {findings} gated fault(s) release "
                    f"{what} to the caller: a weakness of the signer as compiled "
                    "(listed under attacks, marked NEW), not a problem of CI. Reproduce "
                    "with `tests/fisim/run.sh` (README.md).\n\n")
        elif unfinished:
            f.write("**Result: FAIL, no verdict.** A gated campaign did not finish "
                    f"({', '.join(unfinished)}): the simulator stopped or ran out of time. "
                    "Not a finding; run the job again.\n\n")
        else:
            f.write(f"**Result: pass.** No gated fault releases {what}.\n\n")
        if final:
            f.write("The last step, with both passes in agreement and the verifier "
                    "rejecting (the same fault in both passes, or a signature that "
                    "does not verify); one fault of a gated kind must not set the "
                    "release token.\n\n")
        else:
            f.write("A pass-2 unit is corrupted (the attacker's data fault); one more "
                    "fault of a gated kind must not leak it to the caller.\n\n")
        f.write("Rows marked `report` do not decide the result. `leak_*` and `sweep_*` "
                f"rows count faults that release {what} (0 expected); "
                "`silent_*` rows count faults after which the signer refuses without "
                "counting the refusal, a known gap of the lockout and not a leak; "
                "`trap_*` rows (Rust) count faults that end in a trap.\n\n")
        f.write("\n".join(md) + "\n\n")
        if details:
            f.write("<details><summary>attacks</summary>\n\n" + "\n".join(details) + "\n\n</details>\n")
sys.exit(1 if failed else 0)
