#!/usr/bin/env python3
"""Open the WARD development stack, one nix-shell terminal per component.

    tools/ward_stack.py [--model T3W1|T3T1] [--headless] [--once] [--full-log] [--no-step-logs]
                        [--relay-debug] [--run-dir DIR] [--no-nix-shell] [--dry-run]

To run it as a TEST, the way CI does, use `tools/ward_stack_test.py`: it pins the Suite checkout
and the toolchain, builds the emulator, and calls this script with `--headless --once`.

Components, each in its own terminal with its own log in the run directory:

    relay     the Evolu relay: the DATABASE wardd replicates through (`<run>/relay/`), with its
              development Quota Manager (`--qm-port`), as Suite Sync runs: the relay admits the
              wallet's owner only while it holds storage, and refuses writes beyond it
    wm        the WARD Manager (`packages/wardd/src/wmCli.ts`): orders each ward's transitions and
              attests its head; logs every enrolment, attestation and advance (`<run>/wm/wm.json`)
    wardd     the WARD daemon, verbose: every call, its outcome and the device messages it
              exchanged; its Evolu replica lives in `<run>/wardd/`, and it asks the WM over HTTP
    emulator  a debuglink emulator (`--model`: T3W1 over THP, or T3T1 over codec v1) seeded
              with the SLIP-14 test seed; its log keeps only the WARD lines (queueing, conflicts
              and how each was resolved) unless `--emulator-full-log`
    wardd2, emulator2
              A SECOND DEVICE of the same wallet with its own wardd, idle until the adapter starts
              it while the WM is down; its wardd fills its replica from the relay. That wardd runs
              with `--adversarial-tests`: the adapter has it serve the device an older state
    adapter   `tools/ward_stack_adapter.py`, Suite with Connect of BOTH HOSTS (each host is that
              and its wardd): one WARD session through wardd, step by step, then the two
              devices queue conflicting changes offline and the second resolves them, and
              finally the WM is restored from a backup and rolled forward by the first device

`--full-log` also merges every component into `<run>/full.log`, each line timestamped and tagged.
STEP LOGS (on unless `--no-step-logs`) need that timeline too: after every session, and when the
stack stops, `tools/ward_stack_steps.py` writes `<run>/steps/`, one Markdown file per adapter step
-- what it tests, every component's messages while it ran (rows by time, columns by component),
and what was caught and what passed -- with `<run>/steps/index.md` listing them.
Stop the stack with `q` in the adapter's terminal, Ctrl-C here, or `--stop RUN_DIR` from anywhere.

THE WM CAN BE TAKEN DOWN without stopping the stack: Enter in its terminal (or creating
`<run>/wm.down`) stops it, Enter again (or removing the file) starts it. While it is down wardd
reports it unavailable and the device reads what it last adopted, or what wardd catches it up to
(the newest head a kept WM attestation names), with the "Manager-signed date: <date>" warning;
the adapter does exactly that in its last steps.
"""

from __future__ import annotations

import argparse
import collections
import fcntl
import json
import os
import re
import secrets
import select
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

FIRMWARE = Path(__file__).resolve().parent.parent
SCRIPT = Path(__file__).resolve()
ROLES = {
    "relay": "Evolu relay (database)",
    "wm": "WARD Manager",
    "wardd": "wardd (host 1)",
    "emulator": "Trezor emulator",
    "wardd2": "wardd (host 2)",
    "emulator2": "Trezor emulator (second device)",
    "adapter": "WARD adapter (Suite/Connect of hosts 1 and 2)",
}

# What an emulator log keeps by default: the WARD app's own lines, WARD messages and screens by
# name, and the ready line. Everything else -- other apps, the event loop, paths -- is silenced.
_EMULATOR_KEEP = re.compile(r"apps\.ward|\bWard[A-Z]|\bward_|Emulator ready")


# How to build each model's emulator for the stack: debuglink, non-frozen, and `--ward`, which
# compiles in the WARD module (`trezorward`, the Rust trie) and the AES-GCM WARD seals leaves with.
_BUILD = {
    "T3W1": "xtask build firmware --emulator -m T3W1 -p test-live --ward",
    "T3T1": "xtask build firmware --emulator -m T3T1 -p test-live --ward",
}
# The MVP: WARD with no WARD Manager at all (`--mvp`), whose catch-up moves the stored head.
_BUILD_MVP = {model: f"{build} --ward-without-wm" for model, build in _BUILD.items()}


def find_python() -> Path:
    """The firmware venv's interpreter. A worktree has none of its own, so the main checkout's
    is used, with this tree's `python/src` first on PYTHONPATH."""
    if os.environ.get("WARD_STACK_PYTHON"):
        return Path(os.environ["WARD_STACK_PYTHON"])
    for root in (FIRMWARE, *FIRMWARE.parents):
        candidate = root / ".venv/bin/python"
        if candidate.is_file():
            return candidate
    return Path(sys.executable)


def find_suite() -> Path:
    if os.environ.get("WARDD_SUITE_DIR"):
        return Path(os.environ["WARDD_SUITE_DIR"])
    # a worktree sits in <firmware>/.worktrees/<name>; the Suite checkout is beside <firmware>
    workspace = (
        FIRMWARE.parents[2] if FIRMWARE.parent.name == ".worktrees" else FIRMWARE.parent
    )
    for path in (
        workspace / "trezor-suite/.worktrees/ward-draft",
        workspace / "trezor-suite",
    ):
        if (path / "packages/wardd/src/relayCli.ts").exists():
            return path
    return workspace / "trezor-suite"


def load_config(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text())


def stopped(config: dict[str, Any]) -> bool:
    return (Path(config["run_dir"]) / "stop").exists()


def stop(config: dict[str, Any]) -> None:
    (Path(config["run_dir"]) / "stop").touch()


def wait_for(
    config: dict[str, Any],
    ready: Any,
    process: subprocess.Popen | None = None,
    timeout: float | None = None,
) -> None:
    """Wait until `ready()`; `timeout=0` waits for as long as the stack runs."""
    timeout = config["timeout"] if timeout is None else timeout
    deadline = time.monotonic() + timeout if timeout else float("inf")
    while not stopped(config):
        if process is not None and process.poll() is not None:
            raise RuntimeError(f"Service exited with status {process.returncode}")
        try:
            if ready():
                return
        except (OSError, ValueError):
            pass
        if time.monotonic() >= deadline:
            raise TimeoutError(
                "Timed out waiting for the stack; see the component logs"
            )
        time.sleep(0.2)
    raise InterruptedError("Stack stopped")


def listening(port: int) -> bool:
    with socket.create_connection(("127.0.0.1", port), timeout=1):
        return True


def listening_on(path: str) -> bool:
    """wardd listens on a unix domain socket."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(1)
        sock.connect(path)
        return True


def command(
    config: dict[str, Any], role: str, config_path: Path
) -> tuple[list[str], Path]:
    python = config["python"]
    root = Path(config["run_dir"])
    wardd_dir = Path(config["suite"]) / "packages/wardd"
    if role == "relay":
        return [
            "node",
            "--import",
            "tsx",
            "src/relayCli.ts",
            "--port",
            str(config["relay_port"]),
            "--data-dir",
            str(root / "relay"),
            "--quota-manager-port",
            str(config["qm_port"]),
            *(["--verbose"] if config.get("relay_debug") else []),
        ], wardd_dir
    if role == "wm":
        return [
            "node",
            "--import",
            "tsx",
            "src/wmCli.ts",
            "--port",
            str(config["wm_port"]),
            "--data-dir",
            str(root / "wm"),
        ], wardd_dir
    if role in ("wardd", "wardd2"):
        return [
            "node",
            "--import",
            "tsx",
            "src/cli.ts",
            "--socket",
            str(config[f"{role}_socket"]),
            "--data-dir",
            str(root / role),
            "--token-file",
            str(root / "token"),
            "--relay",
            f"ws://127.0.0.1:{config['relay_port']}",
            *(
                ["--without-wm"]
                if config.get("mvp")
                else ["--wm", f"http://127.0.0.1:{config['wm_port']}"]
            ),
            # wardd starts replicating once the QM holds storage for the owner, and after a quota
            # refusal re-sends the waiting records once it holds more
            "--quota-manager",
            f"http://127.0.0.1:{config['qm_port']}",
            "--verbose",
            # the second device's wardd plays the HOSTILE HOST in the adapter's adversarial tests
            *(["--adversarial-tests"] if role == "wardd2" else []),
        ], wardd_dir
    if role in ("emulator", "emulator2"):
        # not `-q`: the firmware's WARD log lines are what this terminal is for
        return [
            python,
            str(FIRMWARE / "core/emu.py"),
            "--executable",
            str(config["emulator_executable"]),
            *([] if config.get("gui", False) else ["-h"]),
            "-s",
            # WARD messages are experimental
            "--experimental",
            "-p",
            str(root / role),
            "-P",
            str(config[f"{role}_port"]),
            "-c",
            python,
            str(SCRIPT),
            "--wait",
            str(config_path),
            "--wait-role",
            role,
        ], FIRMWARE
    return [python, str(FIRMWARE / "tools/ward_stack_adapter.py")], FIRMWARE


def combined_log(path: Path, source: str, line: str) -> None:
    with path.open("a", encoding="utf-8") as logfile:
        fcntl.flock(logfile, fcntl.LOCK_EX)
        timestamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        logfile.write(f"{timestamp} [{source}] {line.rstrip(chr(10))}\n")
        logfile.flush()
        fcntl.flock(logfile, fcntl.LOCK_UN)


def copy_log(
    process: subprocess.Popen,
    path: Path,
    prefix: str,
    combined: Path | None = None,
    source: str = "component",
    keep: "re.Pattern[str] | None" = None,
    tail: "collections.deque[str] | None" = None,
) -> None:
    """Copy a component's output to its log (and the timeline); `keep` filters what is kept,
    and `tail` holds its last lines unfiltered, for when it stops unexpectedly."""
    assert process.stdout is not None
    with path.open("a") as logfile:
        for line in process.stdout:
            if tail is not None:
                tail.append(line.rstrip("\n"))
            if keep is not None and not keep.search(line):
                continue
            logfile.write(line)
            logfile.flush()
            if combined is not None:
                combined_log(combined, source, line)
            try:
                print(f"{prefix}{line}", end="", flush=True)
            except (BrokenPipeError, OSError):
                pass


# What each component waits for before it starts.
_PREREQUISITES = {
    "relay": (),
    "wm": (),
    "wardd": ("relay", "wm"),
    "emulator": (),
    # `second.ready` is the adapter's: it starts the second device once the WM is down
    "wardd2": ("relay", "wm", "second"),
    "emulator2": ("second",),
    "adapter": ("relay", "wm", "wardd", "emulator"),
}


def wm_down_requested(root: Path) -> bool:
    """Whether the WM should be down: `<run>/wm.down` exists. Enter in an interactive WM
    terminal toggles that file, so the adapter and the user drive the same switch."""
    if sys.stdin.isatty() and select.select([sys.stdin], [], [], 0)[0]:
        line = sys.stdin.readline()
        if not line or line.strip().lower() == "q":
            (root / "stop").touch()  # as `stop()`: q here stops the whole stack too
        elif (root / "wm.down").exists():
            (root / "wm.down").unlink()
        else:
            (root / "wm.down").touch()
    return (root / "wm.down").exists()


def component(config_path: Path, role: str) -> int:
    config = load_config(config_path)
    root = Path(config["run_dir"])
    os.environ.update(config["environment"])
    for name in ("SIGINT", "SIGTERM", "SIGHUP"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda *_: stop(config))
    process = None
    output = None
    result = 0
    try:
        if stopped(config):
            return 0
        second = "second" in _PREREQUISITES[role]
        if second:
            print(
                "Idle until the adapter starts the second device (with the WM down).",
                flush=True,
            )
        # the MVP stack has no WM: nothing waits for one
        needed = [
            p for p in _PREREQUISITES[role] if not (config.get("mvp") and p == "wm")
        ]
        wait_for(
            config,
            lambda: all((root / f"{name}.ready").exists() for name in needed),
            timeout=0 if second else None,
        )
        args, directory = command(config, role, config_path)
        print(f"{role}: {shlex.join(args)}", flush=True)
        print(f"Nix shell: {os.environ.get('IN_NIX_SHELL', 'missing')}", flush=True)
        while not stopped(config):
            process = subprocess.Popen(
                args,
                cwd=directory,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                start_new_session=True,
            )
            tail: collections.deque[str] = collections.deque(maxlen=40)
            output = threading.Thread(
                target=copy_log,
                args=(
                    process,
                    root / f"{role}.log",
                    f"[{role}] " if config["headless"] else "",
                    root / "full.log" if timeline(config) else None,
                    role,
                    None
                    if role not in ("emulator", "emulator2")
                    or config.get("emulator_full_log")
                    else _EMULATOR_KEEP,
                    tail,
                ),
                daemon=True,
            )
            output.start()
            if role == "relay":
                wait_for(config, lambda: listening(config["relay_port"]), process)
                wait_for(config, lambda: listening(config["qm_port"]), process)
                (root / "relay.ready").touch()
            elif role == "wm":
                wait_for(config, lambda: listening(config["wm_port"]), process)
                (root / "wm.stopped").unlink(missing_ok=True)
                (root / "wm.ready").touch()
                if sys.stdin.isatty():
                    print(
                        "Enter stops the WARD Manager (and starts it again).",
                        flush=True,
                    )
            elif role in ("wardd", "wardd2"):
                wait_for(
                    config, lambda: listening_on(config[f"{role}_socket"]), process
                )
                (root / f"{role}.ready").touch()
            while process.poll() is None and not stopped(config):
                if role == "wm" and wm_down_requested(root):
                    break
                time.sleep(0.2)
            if stopped(config):
                break
            if role == "wm" and process.poll() is None:
                # TAKEN DOWN ON REQUEST: stop it, say so, and wait to be asked back
                process.send_signal(signal.SIGTERM)
                process.wait(timeout=15)
                output.join(timeout=2)
                (root / "wm.stopped").touch()
                print(
                    "WARD Manager stopped: wardd reports it unavailable, and reads show"
                    " 'Manager-signed date: <date>'. Enter (or removing wm.down)"
                    " starts it again.",
                    flush=True,
                )
                while not stopped(config) and wm_down_requested(root):
                    time.sleep(0.2)
                continue
            result = process.wait()
            output.join(timeout=2)
            if role != "adapter":
                # a filtered log drops the reason: say what it printed last, unfiltered
                last = "\n".join(tail)
                raise RuntimeError(
                    f"{role} stopped unexpectedly (status {result})"
                    + (f"; its last output:\n{last}" if last else "")
                )
            (root / "adapter.done").write_text(str(result))
            if config.get("step_logs"):
                write_step_logs(root)
            if result != 0:
                raise RuntimeError(
                    f"the adapter failed (status {result}); see adapter.log"
                )
            if config["once"]:
                break
            print(
                "Session passed. Enter reruns it; q stops the whole stack.", flush=True
            )
            while not stopped(config):
                if select.select([sys.stdin], [], [], 0.2)[0]:
                    response = sys.stdin.readline()
                    if not response or response.strip().lower() == "q":
                        stop(config)
                    break
    except InterruptedError:
        pass
    except Exception as error:
        result = 1
        message = f"{role}: {error}"
        print(message, file=sys.stderr, flush=True)
        (root / f"{role}.failed").write_text(message)
        stop(config)
    finally:
        if process is not None and process.poll() is None:
            if role in ("emulator", "emulator2"):
                # emu.py -c ends its waiting command and cleans up its own firmware process
                stop(config)
            else:
                process.send_signal(signal.SIGTERM)
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                if role in ("emulator", "emulator2"):
                    pidfile = root / role / "trezor.pid"
                    if pidfile.exists():
                        try:
                            os.kill(int(pidfile.read_text()), signal.SIGTERM)
                        except ProcessLookupError:
                            pass
                    process.wait(timeout=10)
                else:
                    process.kill()
                    process.wait(timeout=5)
        if output is not None:
            output.join(timeout=2)
    return result


def timeline(config: dict[str, Any]) -> bool:
    """Whether components are merged into `<run>/full.log`: asked for, or the step logs' source."""
    return bool(config.get("full_log") or config.get("step_logs"))


def write_step_logs(root: Path) -> Path | None:
    """(Re)write `<run>/steps/` from the timeline. A failure here never stops the stack."""
    try:
        try:
            from tools.ward_stack_steps import write_step_logs as write
        except (
            ImportError
        ):  # run as a script: this directory is on the path, `tools` is not
            from ward_stack_steps import write_step_logs as write
        return write(root)
    except Exception as error:
        print(f"Step logs not written: {error}", file=sys.stderr, flush=True)
        return None


def reserve_ports(
    relay: int,
    emulator: int,
    wm: int | None = None,
    emulator2: int | None = None,
    qm: int | None = None,
) -> None:
    """Refuse ports that are taken, out of range, or the default emulator block. (wardd listens
    on a unix socket, not a port.)"""
    tcp = [relay] + [p for p in (wm, qm) if p is not None]
    if not all(1 <= port <= 65535 for port in tcp):
        raise ValueError("TCP ports must be between 1 and 65535")
    if len(set(tcp)) != len(tcp):
        raise ValueError("the relay, its Quota Manager and the WM need distinct ports")
    emulators = [emulator] + ([] if emulator2 is None else [emulator2])
    if not all(30000 < port <= 65536 - 8 for port in emulators):
        raise ValueError("TREZOR_UDP_PORT must be between 30001 and 65528")
    if emulator2 is not None and abs(emulator2 - emulator) < 8:
        raise ValueError("the two emulators need port blocks at least 8 apart")
    sockets = []
    try:
        for kind, port in [
            *[(socket.SOCK_STREAM, port) for port in tcp],
            *[
                (socket.SOCK_DGRAM, e + offset)
                for e in emulators
                for offset in range(8)
            ],
        ]:
            sock = socket.socket(socket.AF_INET, kind)
            sockets.append(sock)
            if kind == socket.SOCK_STREAM:
                # as the servers themselves bind (Node sets it): a port the last run left in
                # TIME-WAIT is free to listen on, while one something listens on still fails
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("127.0.0.1", port))
    finally:
        for sock in sockets:
            sock.close()


def terminal_command(terminal: str, title: str, shell: list[str]) -> list[str]:
    if terminal == "gnome-terminal":
        return [terminal, "--wait", "--window", "--title", title, "--", *shell]
    if terminal == "konsole":
        return [terminal, "--separate", "-p", f"tabtitle={title}", "-e", *shell]
    return [terminal, "-T", title, "-e", *shell]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", type=Path, default=find_suite())
    parser.add_argument(
        "--relay-port", type=int, default=os.environ.get("WARD_RELAY_PORT", "21340")
    )
    parser.add_argument(
        "--wm-port", type=int, default=os.environ.get("WARD_WM_PORT", "21330")
    )
    parser.add_argument(
        "--qm-port",
        type=int,
        default=os.environ.get("WARD_QM_PORT", "21341"),
        help="The relay's development Quota Manager",
    )
    parser.add_argument(
        "--emulator-port", type=int, default=os.environ.get("TREZOR_UDP_PORT", "37744")
    )
    parser.add_argument(
        "--emulator2-port",
        type=int,
        default=os.environ.get("TREZOR_UDP_PORT2", "37752"),
    )
    parser.add_argument(
        "--emulator-full-log",
        action="store_true",
        help="Keep every emulator line, not only the WARD ones",
    )
    parser.add_argument("--terminal", choices=("gnome-terminal", "konsole", "xterm"))
    parser.add_argument(
        "--model",
        choices=tuple(_BUILD),
        default="T3W1",
        help="T3W1 talks THP (the adapter pairs and asks for a credential); T3T1 talks codec v1",
    )
    parser.add_argument("--emulator-executable", type=Path)
    parser.add_argument("--timeout", type=float, default=90)
    parser.add_argument(
        "--confirm-delay",
        type=float,
        default=0.0,
        metavar="SECONDS",
        help="Leave each confirmation screen up this long before the adapter confirms it",
    )
    parser.add_argument(
        "--full_log",
        "--full-log",
        action="store_true",
        help="Merge all component output into RUN_DIR/full.log",
    )
    parser.add_argument(
        "--step-logs",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Write RUN_DIR/steps/: one log per adapter step (needs and collects full.log)",
    )
    parser.add_argument(
        "--relay-debug",
        action="store_true",
        help="Log every relay sync exchange and SQL statement (very verbose)",
    )
    parser.add_argument(
        "--target",
        type=int,
        default=0,
        metavar="N",
        help="Test only step N, on this fresh stack, after a short setup: what its section stands on",
    )
    parser.add_argument(
        "--mvp",
        action="store_true",
        help="The MVP: no WARD Manager, the wardds `--without-wm`, an emulator built"
        " `--ward-without-wm`; the adapter runs its MVP session",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Stop all components after one passing session",
    )
    display = parser.add_mutually_exclusive_group()
    display.add_argument(
        "--gui", action="store_true", help="Show the emulator display (default)"
    )
    display.add_argument(
        "--headless",
        action="store_true",
        help="Hide the emulator display and run components without terminal windows",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="Print the commands only"
    )
    parser.add_argument(
        "--run-dir",
        type=Path,
        help="Where the logs and state go: a new or empty directory (default: a new temporary one)",
    )
    parser.add_argument(
        "--nix-shell",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Start each component in its own nix-shell (default); --no-nix-shell runs them in"
        " this environment, which must already provide the toolchain",
    )
    parser.add_argument(
        "--stop", type=Path, metavar="RUN_DIR", help="Stop an existing stack"
    )
    parser.add_argument("--component", help=argparse.SUPPRESS)
    parser.add_argument("--config", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--wait", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--wait-role", default="emulator", help=argparse.SUPPRESS)
    args = parser.parse_args()
    args.gui = not args.headless
    if args.confirm_delay < 0:
        parser.error("--confirm-delay must be a nonnegative number of seconds")
    if args.emulator_executable is None:
        args.emulator_executable = (
            FIRMWARE / f"core/build/artifacts/{args.model}/firmware-emu"
        )
    if args.stop:
        stop(load_config(args.stop / "config.json"))
        return 0
    if args.wait:
        config = load_config(args.wait)
        (Path(config["run_dir"]) / f"{args.wait_role}.ready").touch()
        while not stopped(config):
            time.sleep(0.2)
        return 0
    if args.component:
        if args.config is None or args.component not in ROLES:
            parser.error("Unknown component")
        return component(args.config, args.component)

    terminal = args.terminal or next(
        (name for name in ("gnome-terminal", "konsole", "xterm") if shutil.which(name)),
        None,
    )
    if not args.headless and terminal is None:
        parser.error("Install gnome-terminal, konsole or xterm, or use --headless")
    if (
        not args.headless
        and not args.dry_run
        and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    ):
        parser.error("No graphical display is available; use --headless")
    if args.nix_shell and not shutil.which("nix-shell"):
        parser.error("nix-shell is required")
    if (
        args.run_dir is not None
        and args.run_dir.exists()
        and any(args.run_dir.iterdir())
    ):
        parser.error(f"--run-dir must be new or empty: {args.run_dir}")
    if not (args.suite / "packages/wardd/src/relayCli.ts").is_file():
        parser.error(
            "--suite must point to a ward-draft Suite checkout (packages/wardd)"
        )
    try:
        reserve_ports(
            args.relay_port,
            args.emulator_port,
            args.wm_port,
            args.emulator2_port,
            qm=args.qm_port,
        )
    except (OSError, ValueError) as error:
        parser.error(f"Cannot use the requested ports: {error}")
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    python = find_python()
    if not args.dry_run and not args.emulator_executable.is_file():
        parser.error(f"Build the emulator first: {_BUILD[args.model]}")

    if args.run_dir is not None:
        args.run_dir.mkdir(parents=True, exist_ok=True)
        root = args.run_dir.resolve()
    else:
        root = Path(tempfile.mkdtemp(prefix="ward-stack-"))
    # wardd's unix sockets, in a directory only this user can enter; a unix socket path is short
    # (about 100 bytes), so a deep run directory gets its sockets elsewhere
    sockets = root / "sockets"
    if len(str(sockets / "wardd2.sock")) < 100:
        sockets.mkdir(mode=0o700, exist_ok=True)
        sockets.chmod(0o700)
    else:
        sockets = Path(tempfile.mkdtemp(prefix="ward-sock-"))
    environment = {
        "TREZOR_FIRMWARE": str(FIRMWARE),
        "PYTHONPATH": str(FIRMWARE / "python/src"),
        "WARD_CONFIRM_DELAY": str(args.confirm_delay),
        "WARD_STACK_TARGET": str(args.target or ""),
        "WARD_STACK_MVP": "1" if args.mvp else "",
        "WARD_RELAY_PORT": str(args.relay_port),
        "WARD_RELAY_URL": f"ws://127.0.0.1:{args.relay_port}",
        "WARD_QM_PORT": str(args.qm_port),
        "WARD_QM_URL": f"http://127.0.0.1:{args.qm_port}",
        "WARD_WM_PORT": str(args.wm_port),
        "WARD_WM_URL": f"http://127.0.0.1:{args.wm_port}",
        "WARD_STACK_RUN_DIR": str(root),
        "WARDD_SOCKET": str(sockets / "wardd.sock"),
        "WARD_TOKEN_FILE": str(root / "token"),
        "TREZOR_UDP_PORT": str(args.emulator_port),
        "TREZOR_PATH": f"udp:127.0.0.1:{args.emulator_port}",
        "WARDD2_SOCKET": str(sockets / "wardd2.sock"),
        "TREZOR_UDP_PORT2": str(args.emulator2_port),
        "WARDD_SUITE_DIR": str(args.suite.resolve()),
    }
    config = {
        **vars(args),
        "python": str(python),
        "suite": str(args.suite.resolve()),
        "emulator_executable": str(args.emulator_executable.resolve()),
        "run_dir": str(root),
        "wardd_socket": environment["WARDD_SOCKET"],
        "wardd2_socket": environment["WARDD2_SOCKET"],
        "environment": environment,
    }
    config_path = root / "config.json"
    config_path.write_text(json.dumps(config, default=str, indent=2))
    # the pairing token wardd checks and the adapter presents; readable by this user only
    token = root / "token"
    token.write_text(secrets.token_hex(32))
    token.chmod(0o600)
    if timeline(vars(args)):
        (root / "full.log").touch()
    exports = "".join(
        f"export {name}={shlex.quote(value)}\n" for name, value in environment.items()
    )
    (root / "env.sh").write_text(exports)

    print(
        f"Run directory: {root}\n"
        f"Ports: relay={args.relay_port}, quota manager={args.qm_port}, wm={args.wm_port},"
        f" device={args.emulator_port}, device2={args.emulator2_port}\n"
        f"wardd sockets: {sockets}\n"
        f"Logs: {', '.join(f'{role}.log' for role in ROLES)}"
        + (", full.log" if timeline(vars(args)) else "")
        + (", steps/index.md (one log per step)" if args.step_logs else ""),
        flush=True,
    )
    print(
        f"Stop from another terminal: {shlex.join([str(SCRIPT), '--stop', str(root)])}",
        flush=True,
    )
    for name in ("SIGINT", "SIGTERM", "SIGHUP"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda *_: stop(config))
    processes = []
    try:
        for role, title in ROLES.items():
            if args.mvp and role == "wm":
                continue  # the MVP has no WARD Manager
            runtime = shlex.join(
                [
                    str(python),
                    str(SCRIPT),
                    "--component",
                    role,
                    "--config",
                    str(config_path),
                ]
            )
            wrapper = root / f"{role}.sh"
            wrapper.write_text("set -eu\n" + exports + f"exec {runtime}\n")
            shell = (
                [
                    "nix-shell",
                    str(FIRMWARE / "shell.nix"),
                    "--run",
                    shlex.join(["bash", str(wrapper)]),
                ]
                if args.nix_shell
                else ["bash", str(wrapper)]
            )
            launch = (
                shell
                if args.headless
                else terminal_command(terminal or "gnome-terminal", title, shell)
            )
            if args.dry_run:
                print(shlex.join(launch))
            else:
                processes.append(subprocess.Popen(launch, cwd=FIRMWARE))
        if args.dry_run:
            return 0
        while not stopped(config):
            if args.once and (root / "adapter.done").exists():
                break
            finished = [process for process in processes if process.poll() is not None]
            if finished:
                if any(process.returncode != 0 for process in finished):
                    (root / "terminal.failed").write_text(
                        "A terminal or nix-shell exited with an error; see its output"
                    )
                stop(config)
                break
            time.sleep(0.2)
    finally:
        if not args.dry_run:
            stop(config)
        for process in processes:
            try:
                process.wait(timeout=25)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait(timeout=5)
    if args.step_logs and not args.dry_run:
        index = write_step_logs(root)
        if index is not None:
            print(f"Step logs: {index}", flush=True)
    failures = list(root.glob("*.failed"))
    for path in failures:
        print(path.read_text(), file=sys.stderr)
    print(f"Stack stopped. Logs and state remain in {root}", flush=True)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
