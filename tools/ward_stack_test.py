#!/usr/bin/env python3
"""Run the WARD stack as a test. This is the one command both CI and developers run.

    tools/ward_stack_test.py [--model T3W1|T3T1] [--run-dir DIR] [--no-build]
                             [--suite DIR | --suite-ref REF] [-- WARD_STACK_ARGS...]
    make -C core test_ward_stack [TREZOR_MODEL=T3T1] [WARD_STACK_TEST_ARGS=...]

Everything that decides the outcome is pinned in this repository, so a local run executes the
same code as CI:

    toolchain  `nix develop .#ward-stack` (flake.lock): Rust, Python, Node.js and corepack. The
               script re-executes itself in that shell, under `uv run` (uv.lock).
    Suite      `tools/ward_stack_suite.json` names the trezor-suite commit. It is fetched into
               `$TREZOR_WARD_STACK_CACHE/suite` (default `~/.cache/trezor-ward-stack/suite`), and
               wardd's dependencies are installed with the yarn version that commit pins.
    firmware   the emulator is built from this checkout, as `tools/ward_stack.py` documents.
    stack      `tools/ward_stack.py --headless --once --no-nix-shell`: every component runs in
               this one shell.

The run directory (`--run-dir`, default `build/ward-stack/<MODEL>-<UTC time>`) keeps every
component's log, `full.log`, `steps/` (one Markdown file per adapter step) and `summary.md`: what
ran (firmware and Suite commits, model, Node.js and yarn versions) and the result. CI uploads the
directory as an artifact and shows `summary.md` on the job page.

`--suite DIR` uses a local Suite checkout as it is, to try Suite changes before pinning them;
`--suite-ref REF` fetches another commit or branch. `summary.md` records either as differing from
the pin. Arguments after `--` go to `tools/ward_stack.py` (e.g. other ports, `--emulator-full-log`).

Exit status: 0 when the session passed, 1 when it failed or did not finish.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

FIRMWARE = Path(__file__).resolve().parent.parent
SCRIPT = Path(__file__).resolve()
STACK = FIRMWARE / "tools/ward_stack.py"
PIN = FIRMWARE / "tools/ward_stack_suite.json"
SHELL = "ward-stack"

sys.path.insert(0, str(STACK.parent))
# the emulator build `ward_stack.py` documents
from ward_stack import _BUILD  # noqa: E402


def reexec_in_shell(argv: list[str]) -> None:
    """Re-run this script in the pinned shell unless it already runs there."""
    if os.environ.get("TREZOR_WARD_STACK_SHELL") == "1":
        return
    if shutil.which("nix") is None:
        sys.exit("nix is required: the test runs in `nix develop .#ward-stack`")
    command = [
        "nix",
        "--extra-experimental-features",
        "nix-command flakes",
        "develop",
        f"{FIRMWARE}#{SHELL}",
        "--command",
        "uv",
        "run",
        "--project",
        str(FIRMWARE),
        "python",
        str(SCRIPT),
        *argv,
    ]
    print(f"+ {shlex.join(command)}", flush=True)
    os.execvp(command[0], command)


def run(command: list[str], cwd: Path = FIRMWARE, **kwargs: Any) -> None:
    print(f"+ {shlex.join(command)}", flush=True)
    subprocess.run(command, cwd=cwd, check=True, **kwargs)


def output(command: list[str], cwd: Path = FIRMWARE, **kwargs: Any) -> str:
    return subprocess.run(
        command, cwd=cwd, check=True, capture_output=True, text=True, **kwargs
    ).stdout.strip()


def describe(repository: Path) -> str:
    """`<commit>`, with `(modified)` when the working tree differs from it."""
    commit = output(["git", "rev-parse", "HEAD"], cwd=repository)
    dirty = output(
        ["git", "status", "--porcelain", "--untracked-files=no"], cwd=repository
    )
    return commit + (" (modified)" if dirty else "")


def fetch_suite(repository: str, ref: str, cache: Path) -> Path:
    """The pinned Suite commit, checked out exactly in a cache directory this script owns."""
    suite = cache / "suite"
    if not (suite / ".git").is_dir():
        suite.mkdir(parents=True, exist_ok=True)
        run(["git", "init", "-q"], cwd=suite)
        run(["git", "remote", "add", "origin", repository], cwd=suite)
    run(["git", "remote", "set-url", "origin", repository], cwd=suite)
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=suite, capture_output=True, text=True
    ).stdout.strip()
    if head != ref:
        run(
            ["git", "fetch", "-q", "--depth", "1", "--no-tags", "origin", ref],
            cwd=suite,
        )
        run(["git", "checkout", "-q", "--force", "--detach", "FETCH_HEAD"], cwd=suite)
    # exactly the commit: no stray files from an earlier one (ignored ones, node_modules, stay)
    run(["git", "checkout", "-q", "--force", "HEAD"], cwd=suite)
    run(["git", "clean", "-q", "-f", "-d"], cwd=suite)
    return suite


def yarn(suite: Path, *args: str, capture: bool = False) -> str:
    command = ["corepack", "yarn", *args]
    if capture:
        return output(command, cwd=suite)
    run(command, cwd=suite)
    return ""


def build_emulator(model: str) -> Path:
    executable = FIRMWARE / f"core/build/artifacts/{model}/firmware-emu"
    # xtask leaves the previous binary in place when cargo has nothing to do; a missing one
    # proves this build made it
    executable.unlink(missing_ok=True)
    run(shlex.split(_BUILD[model]))
    if not executable.is_file():
        sys.exit(f"The build did not produce {executable}")
    return executable


def tail(path: Path, lines: int = 40) -> str:
    try:
        return "\n".join(path.read_text(errors="replace").splitlines()[-lines:])
    except OSError:
        return "(no log)"


def write_summary(
    run_dir: Path,
    facts: dict[str, str],
    passed: bool,
    problems: list[str],
    report_url: str = "",
) -> Path:
    """`RUN_DIR/summary.md`. Its steps link their pages in the HTML report: `report/` beside
    it, or `REPORT_URL/report/` where the run directory is published."""
    model = facts["Model"]
    report = f"{report_url.rstrip('/')}/report/" if report_url else "report/"
    lines = [
        f"# WARD stack, {model}: {'passed' if passed else 'FAILED'}",
        "",
        "| | |",
        "| --- | --- |",
        *(f"| {name} | {value} |" for name, value in facts.items()),
        "",
    ]
    if (run_dir / "report/index.html").is_file():
        lines += [
            f"Every step, with its protocol flow and each component's messages: "
            f"[the report]({report}index.html).",
            "",
        ]
    failures = sorted(run_dir.glob("*.failed"))
    if problems or failures:
        lines += ["## Failures", ""]
        lines += [f"- {problem}" for problem in problems]
        for failure in failures:
            role = failure.stem
            lines += [
                f"- `{failure.name}`: {failure.read_text().strip()}",
                "",
                f"  Last lines of `{role}.log`:",
                "",
                "  ```",
                *(f"  {line}" for line in tail(run_dir / f"{role}.log").splitlines()),
                "  ```",
            ]
        lines.append("")
    index = run_dir / "steps/index.md"
    if index.is_file():
        steps = index.read_text().splitlines()
        lines += [
            "## Steps",
            "",
            *(
                re.sub(r"\]\(([^)/]+)\.md\)", rf"]({report}\1.html)", line)
                for line in steps[1:]
            ),
        ]
    else:
        lines += ["No step logs were written.", ""]
    path = run_dir / "summary.md"
    path.write_text("\n".join(lines) + "\n")
    return path


def stop_stack(process: subprocess.Popen, run_dir: Path) -> None:
    (run_dir / "stop").touch()  # what `ward_stack.py --stop` does
    try:
        process.wait(timeout=90)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def main(argv: list[str]) -> int:
    reexec_in_shell(argv)
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--model", choices=tuple(_BUILD), default="T3W1")
    parser.add_argument("--run-dir", type=Path)
    parser.add_argument(
        "--no-build",
        action="store_true",
        help="Use the emulator already in core/build/artifacts/<MODEL> instead of building it",
    )
    suite_source = parser.add_mutually_exclusive_group()
    suite_source.add_argument(
        "--suite", type=Path, help="A local Suite checkout, used as it is"
    )
    suite_source.add_argument(
        "--suite-ref", help="Fetch this Suite commit or branch, not the pin"
    )
    parser.add_argument(
        "--report-url",
        default="",
        metavar="URL",
        help="Where the run directory is published: summary.md links the report's pages there",
    )
    parser.add_argument(
        "--time-limit",
        type=float,
        default=1500,
        metavar="SECONDS",
        help="Stop the stack and fail after this long",
    )
    split = argv.index("--") if "--" in argv else len(argv)
    args = parser.parse_args(argv[:split])
    forwarded = argv[split + 1 :]

    started = time.monotonic()
    pin = json.loads(PIN.read_text())
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_dir = (
        args.run_dir or FIRMWARE / f"build/ward-stack/{args.model}-{stamp}"
    ).resolve()
    if run_dir.exists() and any(run_dir.iterdir()):
        parser.error(f"--run-dir must be new or empty: {run_dir}")

    cache = Path(
        os.environ.get("TREZOR_WARD_STACK_CACHE")
        or Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
        / "trezor-ward-stack"
    )
    os.environ.setdefault("COREPACK_HOME", str(cache / "corepack"))
    if args.suite is not None:
        suite = args.suite.resolve()
        if (
            not (suite / "packages/wardd/node_modules").exists()
            and not (suite / "node_modules/tsx").exists()
        ):
            parser.error(
                f"{suite} has no installed dependencies; run `yarn` there first"
            )
        source = f"local checkout `{suite}`"
    else:
        suite = fetch_suite(pin["repository"], args.suite_ref or pin["commit"], cache)
        # only what wardd, its WM and its relay need; the cache directory is this script's own
        yarn(suite, "workspaces", "focus", "@trezor/wardd")
        source = f"`{args.suite_ref}` (not the pin)" if args.suite_ref else "the pin"
    suite_commit = describe(suite)
    if suite_commit.split()[0] != pin["commit"]:
        source += f"; pinned: `{pin['commit']}`"

    executable = (
        FIRMWARE / f"core/build/artifacts/{args.model}/firmware-emu"
        if args.no_build
        else build_emulator(args.model)
    )
    if not executable.is_file():
        parser.error(f"No emulator at {executable}; build it or drop --no-build")

    facts = {
        "Model": args.model,
        "Firmware": f"`{describe(FIRMWARE)}`",
        "Emulator": f"`{_BUILD[args.model]}`"
        + (" (not rebuilt)" if args.no_build else ""),
        "Suite": f"`{suite_commit}` from {source}",
        "Node.js": output(["node", "--version"]),
        "yarn": yarn(suite, "--version", capture=True),
    }
    print("\n".join(f"{name}: {value}" for name, value in facts.items()), flush=True)

    command = [
        sys.executable,
        str(STACK),
        "--model",
        args.model,
        "--suite",
        str(suite),
        "--emulator-executable",
        str(executable),
        "--run-dir",
        str(run_dir),
        "--headless",
        "--once",
        "--no-nix-shell",
        *forwarded,
    ]
    print(f"+ {shlex.join(command)}", flush=True)
    problems = []
    process = subprocess.Popen(
        command,
        cwd=FIRMWARE,
        stdin=subprocess.DEVNULL,
        env={**os.environ, "WARD_STACK_PYTHON": sys.executable},
    )
    try:
        status = process.wait(timeout=args.time_limit)
    except subprocess.TimeoutExpired:
        problems.append(
            f"The stack did not finish within {args.time_limit:.0f} s and was stopped."
        )
        stop_stack(process, run_dir)
        status = 1
    except KeyboardInterrupt:
        problems.append("Interrupted.")
        stop_stack(process, run_dir)
        status = 1
    if status == 0 and not (run_dir / "adapter.done").is_file():
        problems.append("The stack stopped before the adapter finished its session.")
    elif status == 0 and (run_dir / "adapter.done").read_text().strip() != "0":
        problems.append("The adapter reported a failure.")
    elif status != 0 and not problems:
        problems.append(f"`ward_stack.py` exited with status {status}.")
    passed = not problems and not any(run_dir.glob("*.failed"))

    facts["Duration"] = f"{time.monotonic() - started:.0f} s"
    (run_dir / "token").unlink(missing_ok=True)  # the run's wardd pairing secret
    summary = write_summary(run_dir, facts, passed, problems, args.report_url)
    print(f"\nWARD stack, {args.model}: {'PASSED' if passed else 'FAILED'}", flush=True)
    print(f"Summary: {summary}\nRun directory: {run_dir}", flush=True)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
