#!/usr/bin/env python3
"""Run the WARD stack as a test. This is the one command both CI and developers run.

    tools/ward_stack_test.py [--model T3W1|T3T1] [--run-dir DIR] [--no-build]
                             [--suite DIR | --suite-ref REF] [--jobs N] [--steps LIST]
                             [--single-session] [-- WARD_STACK_ARGS...]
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

ONE TEST PER STEP. Every step of the adapter's session is a test of its own: a FRESH STACK -- new
emulators, new wardd stores, a new WM, relay and Quota Manager -- runs a short setup
(`ward_stack.py --target N`) and checks that one step. The setup is only what the step's section
stands on: the session's first steps, a few preparations that rebuild what the earlier sections
leave behind, and the section's steps before it (`ward_stack_adapter.py`, `wm_session`). The
step keeps its number in the session. The tests run `--jobs` at a time,
each on its own stack and ports, in `tests/<NN>/` (kept to their logs); `--steps 1-5,38` runs
only some. `--single-session` runs every step in one session on one stack instead: quicker, but
each step starts from where the one before it left off.

The run directory (`--run-dir`, default `build/ward-stack/<MODEL>-<UTC time>`) keeps `steps/` (one
Markdown file per step) and `report/` (the same as HTML pages) over all the tests, each test's
logs, and `summary.md`: what ran (firmware and Suite commits, model, Node.js and yarn versions)
and the result. CI uploads the directory as an artifact and shows `summary.md` on the job page.

`--suite DIR` uses a local Suite checkout as it is, to try Suite changes before pinning them;
`--suite-ref REF` fetches another commit or branch. `summary.md` records either as differing from
the pin. Arguments after `--` go to `tools/ward_stack.py` (e.g. other ports, `--emulator-full-log`).

Exit status: 0 when every test passed, 1 when one failed or did not finish.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import socket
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
from ward_stack import _BUILD, _BUILD_MVP  # noqa: E402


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


def emulator_path(model: str, mvp: bool = False) -> Path:
    """Where the stack's emulator is: xtask's own output, and the MVP build kept beside it."""
    built = FIRMWARE / f"core/build/artifacts/{model}/firmware-emu"
    return built.with_name("firmware-emu-mvp") if mvp else built


def build_emulator(model: str, mvp: bool = False) -> Path:
    """Build the emulator; the MVP one (`--ward-without-wm`) is kept as `firmware-emu-mvp`, as
    both builds land in the same place."""
    executable = emulator_path(model)
    # xtask leaves the previous binary in place when cargo has nothing to do; a missing one
    # proves this build made it
    executable.unlink(missing_ok=True)
    run(shlex.split((_BUILD_MVP if mvp else _BUILD)[model]))
    if not executable.is_file():
        sys.exit(f"The build did not produce {executable}")
    if not mvp:
        return executable
    kept = emulator_path(model, mvp=True)
    shutil.copy2(executable, kept)
    # never left where the WM build is looked for: a run that skips the build fails instead
    executable.unlink()
    return kept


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
            f"Every step, with its setup, its scenario and each component's messages: "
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


def parse_steps(text: str) -> set[int]:
    """`1-5,38` -> {1, 2, 3, 4, 5, 38}."""
    wanted: set[int] = set()
    for part in text.split(","):
        first, _, last = part.strip().partition("-")
        wanted.update(range(int(first), int(last or first) + 1))
    return wanted


# Each test's stack takes a block of ports: the relay, its Quota Manager, the WM and two wardds,
# then two emulators, each with the UDP ports it opens above its own.
# Above the kernel's ephemeral range (32768-60999 on Linux): a client connection never takes
# one, even between a test's start and a component it starts later binding it.
_PORTS = 61000


def _block_free(block: int) -> bool:
    """Whether every port of a block can be bound: the last test's processes may still be
    letting go of theirs."""
    base = _PORTS + 100 * block
    for port, kind in [
        *((base + i, socket.SOCK_STREAM) for i in range(5)),
        *(
            (port, socket.SOCK_DGRAM)
            for b in (10, 30)
            for port in range(base + b, base + b + 8)
        ),
    ]:
        with socket.socket(socket.AF_INET, kind) as probe:
            if kind == socket.SOCK_STREAM:
                # as `ward_stack.py` checks, and the servers bind: TIME-WAIT is not taken
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                return False
    return True


def _wait_block(block: int, timeout: float = 120) -> bool:
    deadline = time.monotonic() + timeout
    while not _block_free(block):
        if time.monotonic() > deadline:
            return False
        time.sleep(1)
    return True


def _ports(block: int) -> list[str]:
    base = _PORTS + 100 * block
    return [
        *(
            "--relay-port",
            str(base),
            "--qm-port",
            str(base + 1),
            "--wm-port",
            str(base + 2),
        ),
        *("--wardd-port", str(base + 3), "--wardd2-port", str(base + 4)),
        *("--emulator-port", str(base + 10), "--emulator2-port", str(base + 30)),
    ]


# What a finished test keeps: its logs and what they were cut into. The emulators' flash, the
# relay's database and the replicas go, so that a run of every step stays small.
_KEEP = {"steps", "wm"}


def _prune(run_dir: Path) -> None:
    for path in run_dir.iterdir():
        if path.is_dir() and path.name not in _KEEP:
            shutil.rmtree(path, ignore_errors=True)
        elif path.name == "token":
            path.unlink()


def run_test(
    stack: list[str],
    forwarded: list[str],
    root: Path,
    number: int,
    block: int,
    time_limit: float,
    prefix: str = "",
) -> tuple[str, Path, str]:
    """Step `number` as a test of its own, on a fresh stack in `root/tests/<prefix><number>`.
    Returns ("passed" | "failed" | "beyond", its run directory, what went wrong)."""
    run_dir = root / "tests" / f"{prefix}{number:02}"
    log = root / "tests" / f"{prefix}{number:02}.log"
    # the stack checks its ports and refuses taken ones: wait for the last test's to be let go
    if not _wait_block(block):
        return "blocked", run_dir, f"the ports of block {block} stayed taken"
    command = [
        *stack,
        "--run-dir",
        str(run_dir),
        "--target",
        str(number),
        *_ports(block),
        *forwarded,
    ]
    with log.open("w") as out:
        process = subprocess.Popen(
            command,
            cwd=FIRMWARE,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.STDOUT,
            env={**os.environ, "WARD_STACK_PYTHON": sys.executable},
        )
        try:
            status = process.wait(timeout=time_limit)
            timed_out = False
        except subprocess.TimeoutExpired:
            stop_stack(process, run_dir)
            status, timed_out = 1, True
    if "Cannot use the requested ports" in log.read_text(errors="replace"):
        # taken again between the check and the start: not the test's doing
        shutil.rmtree(run_dir, ignore_errors=True)
        return "blocked", run_dir, f"the ports of block {block} were taken"
    # a stack that failed before the adapter started has no adapter log
    adapter_log = run_dir / "adapter.log"
    adapter = adapter_log.read_text(errors="replace") if adapter_log.is_file() else ""
    if f"no step {number}:" in adapter:
        shutil.rmtree(run_dir, ignore_errors=True)
        log.unlink(missing_ok=True)
        return "beyond", run_dir, ""
    if not timed_out and status != 0 and not adapter_log.is_file():
        # the stack died before its adapter ran -- an emulator that did not start, say: the
        # machine's doing, not the test's; it is run again on a fresh stack
        reasons = [p.read_text().strip() for p in run_dir.glob("*.failed")]
        shutil.rmtree(run_dir, ignore_errors=True)
        return "blocked", run_dir, "; ".join(reasons) or "the stack did not start"
    died = [
        p.read_text().strip()
        for p in run_dir.glob("emulator*.failed")
        if "stopped unexpectedly" in p.read_text()
    ]
    if not timed_out and status != 0 and died:
        # an emulator died under the test: run it again on a fresh stack, keeping why -- a
        # firmware crash comes back every time and still fails the test
        shutil.rmtree(run_dir, ignore_errors=True)
        return "blocked", run_dir, "; ".join(died)
    if run_dir.is_dir():
        _prune(run_dir)
    if timed_out:
        return "failed", run_dir, f"did not finish within {time_limit:.0f} s"
    setup = re.search(r"(?:setup|prep) FAIL (.*)", adapter)
    if setup:
        return "failed", run_dir, f"its setup failed: {setup.group(1)}"
    if status != 0:
        reasons = [p.read_text().strip() for p in run_dir.glob("*.failed")]
        return "failed", run_dir, "; ".join(reasons) or f"the stack exited {status}"
    return "passed", run_dir, ""


def run_tests(
    stack: list[str],
    forwarded: list[str],
    root: Path,
    jobs: int,
    time_limit: float,
    wanted: set[int] | None,
    prefix: str = "",
) -> list[tuple[int, Path, str]]:
    """Every step as a test of its own -- or the `wanted` ones -- `jobs` at a time, each on its
    own stack and block of ports. The number of steps is found as the tests run: a target past
    the last step says so, and no later one is started."""
    import threading
    from concurrent.futures import ThreadPoolExecutor

    (root / "tests").mkdir(exist_ok=True)
    lock = threading.Lock()
    queue = sorted(wanted) if wanted else None
    state = {"next": 0, "end": 10**6}
    results: dict[int, tuple[Path, str]] = {}

    def take() -> int | None:
        with lock:
            if queue is not None:
                if state["next"] >= len(queue):
                    return None
                number = queue[state["next"]]
            else:
                number = state["next"] + 1
            if number > state["end"]:
                return None
            state["next"] += 1
            return number

    def worker(block: int) -> None:
        while (number := take()) is not None:
            began = time.monotonic()
            attempts = 0
            for attempts in range(1, 4):
                outcome, run_dir, problem = run_test(
                    stack, forwarded, root, number, block, time_limit, prefix
                )
                if outcome != "blocked":
                    break
                # kept: why this attempt did not count
                (
                    root / "tests" / f"{prefix}{number:02}.attempt-{attempts}.txt"
                ).write_text(problem + "\n")
            if outcome == "blocked" and "ports of block" not in problem:
                outcome = "failed"  # it failed every time: the test's own failure
            if outcome == "blocked":
                # a block that cannot be had is the machine's problem, not a test's: stop
                # handing out tests rather than fail every later one in a second
                with lock:
                    state["end"] = min(state["end"], number - 1)
                    results[number] = (run_dir, problem)
                print(
                    f"test {prefix}{number:02}: not run -- {problem}; stopping",
                    flush=True,
                )
                return
            took = (
                f" ({time.monotonic() - began:.0f} s"
                + (f", attempt {attempts}" if attempts > 1 else "")
                + ")"
            )
            with lock:
                if outcome == "beyond":
                    state["end"] = min(state["end"], number - 1)
                else:
                    results[number] = (run_dir, problem)
            print(
                f"test {prefix}{number:02}: {outcome}{took}"
                f"{f' -- {problem}' if problem else ''}",
                flush=True,
            )

    with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        for future in [pool.submit(worker, block) for block in range(max(1, jobs))]:
            future.result()  # a worker's own error, not a test's, ends the run
    return [
        (n, run_dir, problem)
        for n, (run_dir, problem) in sorted(results.items())
        if n <= state["end"] or "ports of block" in problem
    ]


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
        help="Stop a stack and fail after this long: the session, or each test",
    )
    parser.add_argument(
        "--single-session",
        action="store_true",
        help="Run every step in one session on one stack (quick), not one test per step",
    )
    parser.add_argument(
        "--session",
        choices=("wm", "mvp", "both"),
        default="both",
        help="The WM session, the MVP's (no WARD Manager: an emulator built --ward-without-wm,"
        " the wardds --without-wm), or both (default; --single-session runs one: the WM's,"
        " unless mvp)",
    )
    parser.add_argument(
        "--jobs",
        type=int,
        default=int(os.environ.get("WARD_STACK_JOBS") or 3),
        help="Tests run at once, each on its own stack and ports",
    )
    parser.add_argument(
        "--steps",
        default="",
        metavar="LIST",
        help="Test only these steps, e.g. 1-5,38 (default: every step)",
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

    sessions = (
        [args.session == "mvp"]
        if args.single_session and args.session != "both"
        else [False]
        if args.single_session
        else {"wm": [False], "mvp": [True], "both": [False, True]}[args.session]
    )
    # the MVP build first: both land in the same place, and the WM one is the one left there
    executables = {}
    for mvp in sorted(sessions, reverse=True):
        executables[mvp] = (
            emulator_path(args.model, mvp)
            if args.no_build
            else build_emulator(args.model, mvp)
        )
        if not executables[mvp].is_file():
            parser.error(
                f"No emulator at {executables[mvp]}; build it or drop --no-build"
            )

    facts = {
        "Model": args.model,
        "Firmware": f"`{describe(FIRMWARE)}`",
        "Emulator": ", ".join(
            f"`{(_BUILD_MVP if mvp else _BUILD)[args.model]}`"
            for mvp in sorted(executables)
        )
        + (" (not rebuilt)" if args.no_build else ""),
        "Suite": f"`{suite_commit}` from {source}",
        "Node.js": output(["node", "--version"]),
        "yarn": yarn(suite, "--version", capture=True),
    }
    print("\n".join(f"{name}: {value}" for name, value in facts.items()), flush=True)

    def stack_of(mvp: bool) -> list[str]:
        return [
            sys.executable,
            str(STACK),
            "--model",
            args.model,
            "--suite",
            str(suite),
            "--emulator-executable",
            str(executables[mvp]),
            "--headless",
            "--once",
            "--no-nix-shell",
            *(["--mvp"] if mvp else []),
        ]

    stack = stack_of(sessions[0])
    if not args.single_session:
        wanted = parse_steps(args.steps) if args.steps else None
        facts["Tests"] = (
            f"one per step, each on a fresh stack, {args.jobs} at a time"
            + (f"; steps {args.steps} only" if wanted else "")
        )
        run_dir.mkdir(parents=True, exist_ok=True)
        tests = []
        for mvp in sessions:
            # session 1 is the WM's, session 2 the MVP's: as their headers number them
            tests += [
                (2 if mvp else 1, n, test_dir, problem)
                for n, test_dir, problem in run_tests(
                    stack_of(mvp),
                    forwarded,
                    run_dir,
                    args.jobs,
                    args.time_limit,
                    wanted,
                    "mvp-" if mvp else "",
                )
            ]
        try:
            from tools.ward_stack_report import write_tests_report
            from tools.ward_stack_steps import write_tests_index
        except ImportError:  # run as a script from tools/
            from ward_stack_report import write_tests_report  # type: ignore[no-redef]
            from ward_stack_steps import write_tests_index  # type: ignore[no-redef]
        write_tests_index(run_dir, tests)
        write_tests_report(run_dir, tests)
        problems = [
            f"{'MVP ' if session == 2 else ''}step {n}: {problem}"
            for session, n, _, problem in tests
            if problem
        ]
        passed = bool(tests) and not problems
        if not tests:
            problems.append("No test ran.")
        facts["Duration"] = f"{time.monotonic() - started:.0f} s"
        summary = write_summary(run_dir, facts, passed, problems, args.report_url)
        print(
            f"\nWARD stack, {args.model}: {len(tests)} tests, "
            f"{'PASSED' if passed else 'FAILED'}",
            flush=True,
        )
        print(f"Summary: {summary}\nRun directory: {run_dir}", flush=True)
        return 0 if passed else 1

    command = [*stack, "--run-dir", str(run_dir), *forwarded]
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
