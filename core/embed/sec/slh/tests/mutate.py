#!/usr/bin/env python3
"""The countermeasures, one removed at a time: do the host tests notice?
(Layer 3 of the fault tests: fisim/README.md.)

A fix that a later change quietly undoes, or a check no test exercises, is
not seen by a test suite that still passes. This copies the signer's sources
to a scratch tree, and in the functions of the redundant computation's
release path makes one small change at a time (a mutant):

  call removed       a statement that is one call (a digest, a wipe, the
                     infection) does not happen
  update removed     an assignment to a variable that exists (the verdict
                     word, a flag) does not happen
  condition forced   an `if` taken always, or never
  compare flipped    == and != swapped where a verdict word is compared
  conjunct removed   (Rust) one `&& ...` line of a condition dropped
  constant changed   a pattern or mark set to zero

then builds and runs the fault tests of that signer on SLH-DSA-SHA2-128f
(the fast set). A mutant the tests fail on is killed; one they pass on
survived: nothing in the host tests depends on that line. A survivor is not
a bug by itself: the line may answer a fault only the instruction-level
simulation makes (fisim/), or be redundant with another. It is the list of
what the host tests do not hold in place.

  the C signer     slh_steps.c; make test_slh_sign_128f
                   test_slh_sign_128f_count, each run with `fault`
  the Rust signer  rust/trezor-slh/src/steps.rs; switches.sh's ci-128f,
                   `--test faults`

usage: mutate.py [--signer c|rust] [--jobs N] [--max-minutes M] [--list]
                 [--only SUBSTRING] [--since GIT-REF] [--sets 128f,128s,...]
                 [--gate] [--out DIR]
Writes <out>/mutants-<signer>.{md,json} (default: ./mutants). Exits 0 unless
the unchanged sources fail their own tests (2).
"""

import concurrent.futures
import hashlib
import json
import os
import pathlib
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[4]
C_FILE = "core/embed/sec/slh/slh_steps.c"
RUST_FILE = "rust/trezor-slh/src/steps.rs"
C_FUNCS = (
    "agree_word",
    "infect",
    "unit_digest",
    "session_intact",
    "single_confirmed",
    "run_unit_checked",
    "final_check",
    "verify_word",
    "fold_root",
    "pass_pos",
)
RUST_FUNCS = (
    "agree_word",
    "unit_digest",
    "infect",
    "run_unit_single",
    "run_unit_checked",
    "final_check",
    "verify_word",
    "pass_pos",
)
# The verdict words and marks: what a comparison or a constant mutant looks at.
WORDS = r"OK_WORD|ok_word|CHECKED_W|REDUNDANT_W|SINGLE_W|UNSET_\w+|POISON"

argv = sys.argv[1:]


def opt(name, default=None, flag=False):
    if name not in argv:
        return default
    i = argv.index(name)
    argv.pop(i)
    return True if flag else argv.pop(i)


SIGNER = opt("--signer", "c")
JOBS = int(opt("--jobs", min(4, os.cpu_count() or 1)))
MAX_MINUTES = float(opt("--max-minutes", 0))
LIST = bool(opt("--list", False, flag=True))
ONLY = opt("--only")
OUT = pathlib.Path(str(opt("--out", "mutants"))).resolve()
REL = C_FILE if SIGNER == "c" else RUST_FILE
# The parameter sets whose fault tests judge a change: a hole in the tests
# of one set shows only when the other's do not cover it.
SETS = str(opt("--sets", "128f,128s")).split(",")
# Only the lines changed since a git ref (a quick run on a change; the full
# run in CI covers the rest).
SINCE = opt("--since")
# Exit 1 unless every change is killed, allowed, of no effect or did not
# build: a survivor or a change the tests never reach that the allowlist does
# not explain, or one the time limit left unjudged, fails.
GATE = bool(opt("--gate", False, flag=True))


def changed_lines(ref):
    """The line numbers of REL that differ from `ref` (added or changed)."""
    out = subprocess.run(
        ["git", "diff", "-U0", ref, "--", REL],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    lines = set()
    for m in re.finditer(r"^@@ -\S+ \+(\d+)(?:,(\d+))? @@", out, re.M):
        start, count = int(m.group(1)), int(m.group(2) or 1)
        lines.update(range(start, start + count))
    return lines


def function_lines(lines, name):
    """The body's line range (first, last) of the function `name`."""
    if SIGNER == "c":
        head = re.compile(rf"^(?:static\s+)?[\w\s\*]*\b{name}\(")
    else:
        head = re.compile(rf"^\s*(?:pub(?:\(crate\))?\s+)?fn {name}\b")
    for i, line in enumerate(lines):
        if not head.match(line) or line.rstrip().endswith(";"):
            continue
        indent = len(line) - len(line.lstrip())
        j = i
        while not lines[j].rstrip().endswith("{"):
            j += 1
        for e in range(j + 1, len(lines)):
            if lines[e].rstrip() == " " * indent + "}":
                return j + 1, e
    return None


CONTROL = r"(?:return|if|else|for|while|switch|match|let|case|break|continue)\b"


def mutants_of(text):
    """[(line number, kind, new text of the file)], one change each."""
    lines = text.split("\n")
    out = []

    def add(i, kind, new_lines, fallback=None):
        out.append(
            (i + 1, kind, "\n".join(new_lines), fallback and "\n".join(fallback))
        )

    def without(a, b):
        # Blank, not gone: the lines after keep their numbers, so a change
        # in code the build does not compile leaves the binary as it was.
        return lines[:a] + [""] * (b - a + 1) + lines[b + 1 :]

    for name in C_FUNCS if SIGNER == "c" else RUST_FUNCS:
        rng = function_lines(lines, name)
        if rng is None:
            continue
        first, last = rng
        i = first
        while i < last:
            line = lines[i]
            code = line.split("//")[0].rstrip()
            stripped = code.strip()
            # A statement on up to four lines: from here to its `;`.
            end = i
            if (
                stripped
                and not stripped.startswith(("#", "//", "}", "{"))
                and not re.match(CONTROL, stripped)
                and not stripped.endswith((";", "{", "}"))
            ):
                while end < min(i + 3, last - 1) and not lines[end].split("//")[
                    0
                ].rstrip().endswith((";", "{")):
                    end += 1
                if not lines[end].split("//")[0].rstrip().endswith(";"):
                    end = i
            stmt = " ".join(x.split("//")[0].strip() for x in lines[i : end + 1])
            is_stmt = stmt.endswith(";") and not re.match(CONTROL, stmt)
            if is_stmt and re.match(r"^[A-Za-z_][\w:.\->\[\]]*\(.*\);$", stmt):
                add(i, "call removed", without(i, end))
            elif is_stmt and re.match(
                r"^[\*A-Za-z_][\w.\->\[\]]*\s*(?:[-+|^&]?=)(?!=)\s*.*;$", stmt
            ):
                # Rust: where removing it leaves a variable uninitialized,
                # its value is the type's default instead.
                fb = None
                ma = re.match(r"^(\s*[A-Za-z_]\w*\s*=)(?!=)", line)
                if SIGNER == "rust" and ma:
                    fb = (
                        lines[:i]
                        + [f"{ma.group(1)} Default::default();"]
                        + [""] * (end - i)
                        + lines[end + 1 :]
                    )
                add(i, "update removed", without(i, end), fb)
            # An `if` on one line: always, never.
            if SIGNER == "c":
                m = re.match(r"^(\s*(?:\}\s*else\s+)?if\s*)\((.*)\)(\s*\{?\s*)$", code)
                if m and m.group(2).count("(") == m.group(2).count(")"):
                    for forced in ("1", "0"):
                        add(
                            i,
                            f"condition forced {forced}",
                            lines[:i]
                            + [f"{m.group(1)}({forced}){m.group(3)}"]
                            + lines[i + 1 :],
                        )
            else:
                m = re.match(r"^(\s*(?:\}\s*else\s+)?if\s+)(.*\S)(\s*\{\s*)$", code)
                if m and "let " not in m.group(2):
                    for forced in ("true", "false"):
                        add(
                            i,
                            f"condition forced {forced}",
                            lines[:i]
                            + [f"{m.group(1)}{forced}{m.group(3)}"]
                            + lines[i + 1 :],
                        )
                if re.match(r"^\s*&& (?!let )", code):
                    # The whole conjunct: to where its parentheses close.
                    depth, e = 0, i
                    while e < last:
                        c_ = lines[e].split("//")[0]
                        depth += c_.count("(") - c_.count(")")
                        if depth <= 0:
                            break
                        e += 1
                    add(i, "conjunct removed", without(i, e))
            # A verdict word compared: == and != swapped.
            for m in re.finditer(r"[!=]=", code):
                around = code[max(0, m.start() - 40) : m.end() + 40]
                if re.search(WORDS, around):
                    flipped = "!=" if m.group(0) == "==" else "=="
                    add(
                        i,
                        f"compare flipped to {flipped}",
                        lines[:i]
                        + [line[: m.start()] + flipped + line[m.end() :]]
                        + lines[i + 1 :],
                    )
            i = end + 1
    # The marks' and patterns' values (defined outside the functions): each
    # alone, and the digests' patterns all together (one alone is covered
    # by the other comparisons, by design).
    group = list(lines)
    grouped = 0
    for i, line in enumerate(lines):
        m = re.match(
            r"^(\s*(?:#define\s+|(?:pub\s+)?(?:const|static)\s+)"
            r"(UNSET_\w+|POISON)\b[^=\n]*?(?:=\s*|\s+))(0x[0-9A-Fa-f_]+)(.*)$",
            line,
        )
        if m:
            add(
                i,
                f"constant {m.group(2)} zeroed",
                lines[:i] + [f"{m.group(1)}0x00{m.group(4)}"] + lines[i + 1 :],
            )
            if m.group(2).startswith("UNSET_"):
                group[i] = f"{m.group(1)}0x00{m.group(4)}"
                grouped = grouped or i
    if grouped:
        add(grouped, "constants UNSET_* all zeroed", group)
    return out


IGNORE = shutil.ignore_patterns(
    "target",
    "*.o",
    "out",
    "shuffle_fault_out",
    "wycheproof",
    "fuzzer",
    ".git",
    "__pycache__",
)


def scratch_tree(parent, n):
    """A copy of the signer's sources (the repository's layout kept)."""
    top = pathlib.Path(parent) / f"tree{n}"
    # (vendor/sphincsplus: the reference the C tests are compared with.)
    for rel in (
        "core/embed/sec/slh",
        "crypto",
        "rust/trezor-slh",
        "vendor/sphincsplus",
    ):
        shutil.copytree(ROOT / rel, top / rel, ignore=IGNORE, symlinks=True)
    # The host tests' binaries are rebuilt in the copy.
    tests = top / "core/embed/sec/slh/tests"
    for f in tests.iterdir():
        if f.is_file() and os.access(f, os.X_OK) and f.suffix == "":
            f.unlink()
    return top


def run(cmd, cwd, timeout, env=None):
    """(exit code, output); (None, "timeout") when it ran too long: a mutant
    can make a loop endless, so the whole process group goes."""
    p = subprocess.Popen(
        cmd,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env={**os.environ, **(env or {})},
        start_new_session=True,
    )
    try:
        out, _ = p.communicate(timeout=timeout)
        return p.returncode, out
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        p.communicate()
        return None, "timeout"


def digest(*files):
    h = hashlib.sha256()
    for f in files:
        h.update(pathlib.Path(f).read_bytes())
    return h.hexdigest()


def stripped_digest(*files):
    """The binaries' digest without their debug information: a change that
    moves no code but a line table is no effect."""
    h = hashlib.sha256()
    for f in files:
        with tempfile.NamedTemporaryFile() as t:
            subprocess.run(
                ["strip", "--strip-debug", "-o", t.name, str(f)],
                check=True,
                capture_output=True,
            )
            h.update(pathlib.Path(t.name).read_bytes())
    return h.hexdigest()


C_TESTS = {
    "128f": ["test_slh_sign_128f", "test_slh_sign_128f_count"],
    # The other modes, for the code the default one does not run.
    "whole": ["test_slh_sign_128f_whole"],
    "per-step": ["test_slh_sign_128f_per_step"],
    # (128s's run is ten times 128f's: one build of it.)
    "128s": ["test_slh_sign"],
}
RUST_CONFIGS = {
    "128f": "ci-128f",
    # (Without count-refusals: the counting of the other build.)
    "128s": "all-schemes",
    "whole": "whole",
    "per-step": "per-step",
}


def invalid(out):
    return (
        "invalid",
        "does not build: " + " | ".join(out.splitlines()[-4:])[:300],
        None,
    )


def judge(top, unchanged=None):
    """("killed" | "survived" | "no effect" | "invalid", what decided, the
    test binaries' digest). unchanged: the digest of the unchanged sources'
    binaries in this tree; the same digest again is a change the build does
    not see (code not compiled in it, or the same code out of the compiler):
    no effect, not a survivor."""
    if SIGNER == "c":
        tests = top / "core/embed/sec/slh/tests"
        names = [t for s_ in SETS for t in C_TESTS[s_]]
        # The test binaries anew: the Makefile knows slh_signer.c, which
        # includes slh_steps.c, not slh_steps.c itself. Warnings are not
        # errors here: a change that leaves a variable unused still builds.
        for t in names:
            (tests / t).unlink(missing_ok=True)
        rc, out = run(["make", "MUTATE_CFLAGS=-Wno-error", *names], tests, 900)
        if rc != 0:
            return invalid(out)
        built = stripped_digest(*(tests / t for t in names))
        if built == unchanged:
            return "no effect", "the same binary", built
        for t in names:
            rc, out = run([f"./{t}", "fault"], tests, 900)
            if rc is None:
                return "killed", f"{t}: timeout", built
            if rc != 0 or "FAIL" in out:
                why = next((x for x in out.splitlines() if "FAIL" in x), f"exit {rc}")
                return "killed", f"{t}: {why.strip()[:110]}", built
        return "survived", "", built
    crate = top / "rust/trezor-slh"
    exes = []
    for s_ in SETS:
        env = {"ONLY": RUST_CONFIGS[s_]}
        rc, out = run(
            ["./switches.sh", "test", "--test", "faults", "--no-run"], crate, 900, env
        )
        if rc != 0:
            return invalid(out)
        exe = re.search(r"Executable tests/faults\.rs \((\S+)\)", out)
        if exe:
            exes.append(crate / exe.group(1))
    built = stripped_digest(*exes) if len(exes) == len(SETS) else None
    if built is not None and built == unchanged:
        return "no effect", "the same binary", built
    for s_ in SETS:
        env = {"ONLY": RUST_CONFIGS[s_]}
        rc, out = run(["./switches.sh", "test", "--test", "faults"], crate, 600, env)
        if rc is None:
            return "killed", f"faults ({s_}): timeout", built
        if rc != 0:
            why = next(
                (x for x in out.splitlines() if "panicked" in x or "FAILED" in x),
                f"exit {rc}",
            )
            return "killed", f"faults ({s_}): {why.strip()[:110]}", built
    return "survived", "", built


def main():
    original = (ROOT / REL).read_text()
    mutants = mutants_of(original)
    if isinstance(ONLY, str):
        mutants = [
            m for m in mutants if ONLY in m[1] or ONLY in original.split("\n")[m[0] - 1]
        ]
    if isinstance(SINCE, str):
        changed = changed_lines(SINCE)
        mutants = [m for m in mutants if m[0] in changed]
        print(f"{len(mutants)} mutants on lines changed since {SINCE}", flush=True)
        if not mutants:
            return 0
    src = original.split("\n")
    if LIST:
        for line, kind, _, _ in mutants:
            print(f"{REL}:{line}: {kind}: {src[line - 1].strip()[:90]}")
        print(f"{len(mutants)} mutants")
        return 0
    OUT.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    with tempfile.TemporaryDirectory(prefix="slh-mutate-") as parent:
        trees = [
            scratch_tree(parent, n) for n in range(max(1, min(JOBS, len(mutants))))
        ]
        # Every copy built and tested unchanged first: its binaries' digest,
        # and a mutant's build is incremental.
        with concurrent.futures.ThreadPoolExecutor(len(trees)) as pool:
            firsts = list(pool.map(judge, trees))
        base, why, _ = firsts[0]
        if any(f[0] != "survived" for f in firsts):
            print(f"the unchanged sources do not pass their tests ({base}: {why})")
            return 2
        unchanged = {top: f[2] for top, f in zip(trees, firsts)}
        print(
            f"{REL}: {len(mutants)} mutants, {len(trees)} at a time; the unchanged "
            f"sources pass ({time.time() - t0:.0f} s)",
            flush=True,
        )
        results: list = [None] * len(mutants)
        kind_note: dict = {}
        todo = list(enumerate(mutants))

        def worker(top):
            while todo:
                if MAX_MINUTES and time.time() - t0 > MAX_MINUTES * 60:
                    return
                n, (line, kind, text, fallback) = todo.pop(0)
                (top / REL).write_text(text)
                verdict, why, _ = judge(top, unchanged[top])
                if verdict == "invalid" and fallback:
                    (top / REL).write_text(fallback)
                    verdict, why, _ = judge(top, unchanged[top])
                    kind_note[n] = " (the value defaulted)"
                results[n] = (verdict, why)
                print(
                    f"  {verdict:8s} {REL}:{line}: {kind}: {src[line - 1].strip()[:70]}",
                    flush=True,
                )
            (top / REL).write_text(original)

        with concurrent.futures.ThreadPoolExecutor(len(trees)) as pool:
            list(pool.map(worker, trees))

        # A survivor's line, reached by the tests at all? A trap put in
        # front of it: tests that still pass never execute it (another
        # mode's path, an error path), which is another thing than a line
        # they execute and do not hold in place.
        trap = "__builtin_trap(); " if SIGNER == "c" else 'panic!("mutation probe"); '
        probes = []
        for n, ((line, kind, _, _), res) in enumerate(zip(mutants, results)):
            text = src[line - 1]
            head = text.strip()
            if (
                res is None
                or res[0] != "survived"
                or kind.startswith(("constant", "conjunct"))
                or head.startswith(("}", "&&", "||", "#"))
            ):
                continue
            indent = text[: len(text) - len(text.lstrip())]
            probed = src[: line - 1] + [indent + trap + head] + src[line:]
            probes.append((n, "\n".join(probed)))

        def prober(top):
            while probes:
                if MAX_MINUTES and time.time() - t0 > MAX_MINUTES * 60:
                    break
                n, text = probes.pop(0)
                (top / REL).write_text(text)
                verdict, _, _ = judge(top, unchanged[top])
                if verdict in ("survived", "no effect"):
                    results[n] = ("not reached", "the tests never execute the line")
            (top / REL).write_text(original)

        if probes:
            print(f"{len(probes)} survivors probed: reached by the tests?", flush=True)
            with concurrent.futures.ThreadPoolExecutor(len(trees)) as pool:
                list(pool.map(prober, trees))
    # Survivors the allowlist explains (mutants_allow.txt).
    allow = []
    for ln in (HERE / "mutants_allow.txt").read_text().splitlines():
        if ln.strip() and not ln.startswith("#"):
            sg, text, kind_, reason = ln.split(" | ", 3)
            if sg == SIGNER:
                allow.append((text, kind_, reason))
    rows = []
    for n, ((line, kind, _, _), res) in enumerate(zip(mutants, results)):
        kind += kind_note.get(n, "")
        verdict, why = res if res else ("not run", "time limit")
        if verdict in ("survived", "not reached"):
            for text, kind_, reason in allow:
                if text in src[line - 1] and kind.startswith(kind_):
                    verdict, why = "allowed", reason
                    break
        rows.append(
            dict(
                line=line,
                kind=kind,
                source=src[line - 1].strip(),
                verdict=verdict,
                why=why,
            )
        )
    count = {
        v: sum(r["verdict"] == v for r in rows)
        for v in (
            "killed",
            "survived",
            "allowed",
            "not reached",
            "no effect",
            "invalid",
            "not run",
        )
    }
    judged = count["killed"] + count["survived"] + count["allowed"]
    title = "C" if SIGNER == "c" else "Rust"
    open_ = count["survived"] + count["not reached"]
    failed = GATE and (open_ > 0 or count["not run"] > 0)
    if open_:
        verdict_line = (
            f"**Result: {'FAIL' if GATE else 'report'}.** {open_} change(s) no host test "
            "notices and the allowlist does not explain (listed below): protect the line "
            "with a test, or explain it in `mutants_allow.txt`."
        )
    elif count["not run"]:
        verdict_line = (
            f"**Result: {'FAIL, no verdict' if GATE else 'report'}.** {count['not run']} "
            "change(s) not judged before the time limit: rerun."
        )
    else:
        verdict_line = (
            "**Result: pass.** Every change is noticed by a test or explained."
        )
    md = [
        f"### Countermeasures removed one at a time: the {title} signer (`{REL}`)",
        "",
        verdict_line,
        "",
        f"{len(rows)} mutants in the release path's functions: **{count['killed']} killed** "
        f"(the host fault tests fail), **{count['survived']} survived** (the tests execute "
        f"the line and pass without it), {count['allowed']} allowed (deliberate: "
        f"`mutants_allow.txt` says why), {count['not reached']} are in code the tests never "
        f"execute (another mode's path, an error path), "
        f"{count['no effect']} changed nothing in this build (code it does not compile, or "
        f"the same code from the compiler), {count['invalid']} did not build"
        + (f", {count['not run']} not run (time limit)" if count["not run"] else "")
        + (
            f"; {100 * count['killed'] // judged}% of the changes the tests reach are noticed."
            if judged
            else "."
        ),
        "",
        "A survivor is a line the host tests do not hold in place: it may answer a fault only "
        "the instruction-level simulation makes, or be redundant with another check. Reported, "
        "not gated.",
        "",
        "| line | change | source | |",
        "|--:|---|---|---|",
    ]
    for r in rows:
        if r["verdict"] in ("survived", "not reached"):
            md.append(
                f"| {r['line']} | {r['kind']} | `{r['source'][:80]}` | {r['verdict']} |"
            )
    md += ["", "<details><summary>allowed</summary>", ""]
    for r in rows:
        if r["verdict"] == "allowed":
            md.append(f"- {r['line']} {r['kind']}: `{r['source'][:70]}`: {r['why']}")
    md += ["", "</details>", ""]
    (OUT / f"mutants-{SIGNER}.md").write_text("\n".join(md))
    (OUT / f"mutants-{SIGNER}.json").write_text(
        json.dumps(
            dict(file=REL, counts=count, seconds=round(time.time() - t0), mutants=rows),
            indent=1,
        )
    )
    print(
        f"{title}: {count['killed']} killed, {count['survived']} survived, "
        f"{count['allowed']} allowed, {count['not reached']} not reached, "
        f"{count['no effect']} no effect, {count['invalid']} did not build, "
        f"{count['not run']} not run; {time.time() - t0:.0f} s"
    )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
