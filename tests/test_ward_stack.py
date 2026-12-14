"""Launcher configuration, logging and the stop protocol, without opening windows.

Ported from the service-channel branch's launcher tests to this branch's components: an Evolu
relay as the database, the WARD Manager, wardd, the emulator and the WARD adapter.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import pytest

from tools.ward_stack import (
    SCRIPT,
    combined_log,
    command,
    copy_log,
    reserve_ports,
    wm_down_requested,
)

ROLES = ("relay", "wm", "wardd", "emulator", "wardd2", "emulator2", "adapter")


@pytest.fixture
def launch_args(tmp_path: Path) -> tuple[list[str], dict[str, str]]:
    suite = tmp_path / "suite with spaces"
    relay = suite / "packages/wardd/src/relayCli.ts"
    relay.parent.mkdir(parents=True)
    relay.touch()
    (relay.parent / "cli.ts").touch()
    (relay.parent / "wmCli.ts").touch()
    for _ in range(100):
        relay_port = 30000 + secrets.randbelow(20000)
        wm_port = 30000 + secrets.randbelow(20000)
        qm_port = 30000 + secrets.randbelow(20000)
        emulator = 30008 + 16 * secrets.randbelow(1500)
        try:
            reserve_ports(relay_port, emulator, wm_port, emulator + 8, qm=qm_port)
        except (OSError, ValueError):
            continue
        break
    else:
        pytest.fail("No free ports for launcher test")
    env = {
        **os.environ,
        "WARD_RELAY_PORT": str(relay_port),
        "WARD_WM_PORT": str(wm_port),
        "WARD_QM_PORT": str(qm_port),
        "TREZOR_UDP_PORT": str(emulator),
        "TREZOR_UDP_PORT2": str(emulator + 8),
    }
    return [
        sys.executable,
        str(SCRIPT),
        "--suite",
        str(suite),
        "--headless",
        "--dry-run",
    ], env


def _launch(args: list[str], env: dict[str, str]) -> tuple[Path, str]:
    result = subprocess.run(args, env=env, capture_output=True, text=True, check=True)
    match = re.search(r"Run directory: (.+)", result.stdout)
    assert match is not None
    return Path(match.group(1)), result.stdout


def test_propagates_ports_to_every_nix_shell(launch_args) -> None:
    args, env = launch_args
    root, stdout = _launch(args, env)
    try:
        exported = json.loads((root / "config.json").read_text())["environment"]
        assert exported["WARD_RELAY_URL"] == f"ws://127.0.0.1:{env['WARD_RELAY_PORT']}"
        # wardd listens on a unix socket in a directory only this user can enter
        assert exported["WARDD_SOCKET"].endswith("/wardd.sock")
        assert os.stat(os.path.dirname(exported["WARDD_SOCKET"])).st_mode & 0o077 == 0
        assert exported["WARD_WM_URL"] == f"http://127.0.0.1:{env['WARD_WM_PORT']}"
        assert exported["WARD_STACK_RUN_DIR"] == str(root)
        assert exported["TREZOR_PATH"] == f"udp:127.0.0.1:{env['TREZOR_UDP_PORT']}"
        for role in ROLES:
            body = (root / f"{role}.sh").read_text()
            assert f"export WARDD_SOCKET={exported['WARDD_SOCKET']}" in body
            assert f"export TREZOR_UDP_PORT={env['TREZOR_UDP_PORT']}" in body
        assert stdout.count("nix-shell ") == len(ROLES)
        assert not (root / "stop").exists()
    finally:
        shutil.rmtree(root)


def test_command_line_port_overrides_environment(launch_args) -> None:
    args, env = launch_args
    port = env["WARD_RELAY_PORT"]
    env["WARD_RELAY_PORT"] = "not-a-port"
    root, _ = _launch(args + ["--relay-port", port], env)
    try:
        exported = json.loads((root / "config.json").read_text())["environment"]
        assert exported["WARD_RELAY_PORT"] == port
    finally:
        shutil.rmtree(root)


def test_wardd_replicates_through_the_relay_and_logs_verbosely(launch_args) -> None:
    args, env = launch_args
    root, _ = _launch(args, env)
    try:
        config = json.loads((root / "config.json").read_text())
        wardd, _ = command(config, "wardd", root / "config.json")
        assert (
            wardd[wardd.index("--relay") + 1]
            == f"ws://127.0.0.1:{env['WARD_RELAY_PORT']}"
        )
        assert "--verbose" in wardd and "--memory" not in wardd
        assert wardd[wardd.index("--token-file") + 1] == str(root / "token")
        relay, _ = command(config, "relay", root / "config.json")
        assert relay[relay.index("--data-dir") + 1] == str(root / "relay")
        # run as Suite Sync is: the relay's Quota Manager, which every wardd asks
        assert relay[relay.index("--quota-manager-port") + 1] == env["WARD_QM_PORT"]
        qm = f"http://127.0.0.1:{env['WARD_QM_PORT']}"
        assert wardd[wardd.index("--quota-manager") + 1] == qm
        wardd2, _ = command(config, "wardd2", root / "config.json")
        assert wardd2[wardd2.index("--quota-manager") + 1] == qm
        assert "--verbose" not in relay
        # the pairing token exists before anything starts, and only this user can read it
        assert (root / "token").stat().st_mode & 0o777 == 0o600
    finally:
        shutil.rmtree(root)


def test_wardd_asks_the_separate_wm_which_keeps_its_own_state(launch_args) -> None:
    args, env = launch_args
    root, stdout = _launch(args, env)
    try:
        config = json.loads((root / "config.json").read_text())
        wardd, _ = command(config, "wardd", root / "config.json")
        assert (
            wardd[wardd.index("--wm") + 1] == f"http://127.0.0.1:{env['WARD_WM_PORT']}"
        )
        wm, directory = command(config, "wm", root / "config.json")
        assert "src/wmCli.ts" in wm
        assert wm[wm.index("--port") + 1] == env["WARD_WM_PORT"]
        assert wm[wm.index("--data-dir") + 1] == str(root / "wm")
        assert directory.name == "wardd"
        assert f"wm={env['WARD_WM_PORT']}" in stdout
    finally:
        shutil.rmtree(root)


def test_the_second_device_has_its_own_wardd_and_emulator_and_waits_for_the_adapter(
    launch_args,
) -> None:
    args, env = launch_args
    root, _ = _launch(args, env)
    try:
        config = json.loads((root / "config.json").read_text())
        wardd2, _ = command(config, "wardd2", root / "config.json")
        assert (
            wardd2[wardd2.index("--socket") + 1]
            == config["environment"]["WARDD2_SOCKET"]
        )
        assert wardd2[wardd2.index("--data-dir") + 1] == str(root / "wardd2")
        assert (
            wardd2[wardd2.index("--relay") + 1]
            == f"ws://127.0.0.1:{env['WARD_RELAY_PORT']}"
        )
        # only the second device's wardd plays the hostile host
        assert "--adversarial-tests" in wardd2
        wardd, _ = command(config, "wardd", root / "config.json")
        assert "--adversarial-tests" not in wardd
        emulator2, _ = command(config, "emulator2", root / "config.json")
        assert emulator2[emulator2.index("-P") + 1] == env["TREZOR_UDP_PORT2"]
        assert emulator2[emulator2.index("-p") + 1] == str(root / "emulator2")
        assert emulator2[emulator2.index("--wait-role") + 1] == "emulator2"
        # the firmware's WARD lines are the point of the emulator terminals
        assert "-q" not in emulator2
        exported = config["environment"]
        assert exported["WARDD2_SOCKET"] != exported["WARDD_SOCKET"]
    finally:
        shutil.rmtree(root)


def test_emulator_log_keeps_only_ward_lines(tmp_path: Path) -> None:
    from tools.ward_stack import _EMULATOR_KEEP

    process = subprocess.Popen(
        [
            sys.executable,
            "-u",
            "-c",
            "print('1 trezor.loop DEBUG spawn'); print('2 apps.ward.flush_queue INFO flush: CONFLICT');"
            "print('Emulator ready after 0.5 seconds'); print('3 trezor.ui DEBUG paint')",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    copy_log(process, tmp_path / "emulator.log", "", None, "emulator", _EMULATOR_KEEP)
    process.wait(timeout=5)
    assert (tmp_path / "emulator.log").read_text().splitlines() == [
        "2 apps.ward.flush_queue INFO flush: CONFLICT",
        "Emulator ready after 0.5 seconds",
    ]


def test_wm_down_is_requested_by_a_file_in_the_run_directory(tmp_path: Path) -> None:
    # the adapter and the WM terminal drive the same switch; without a tty only the file counts
    assert not wm_down_requested(tmp_path)
    (tmp_path / "wm.down").touch()
    assert wm_down_requested(tmp_path)
    (tmp_path / "wm.down").unlink()
    assert not wm_down_requested(tmp_path)


def test_rejects_one_port_for_the_wm_and_the_quota_manager(launch_args) -> None:
    args, env = launch_args
    env["WARD_WM_PORT"] = env["WARD_QM_PORT"]
    result = subprocess.run(args, env=env, capture_output=True, text=True)
    assert result.returncode == 2
    assert "distinct" in result.stderr


def test_relay_debug_reaches_only_the_relay(launch_args) -> None:
    args, env = launch_args
    root, _ = _launch(args + ["--relay-debug"], env)
    try:
        config = json.loads((root / "config.json").read_text())
        relay, _ = command(config, "relay", root / "config.json")
        assert "--verbose" in relay
    finally:
        shutil.rmtree(root)


@pytest.mark.parametrize("flag", ["--full_log", "--full-log"])
def test_full_log_is_enabled_and_announced(launch_args, flag: str) -> None:
    args, env = launch_args
    root, stdout = _launch(args + [flag], env)
    try:
        assert json.loads((root / "config.json").read_text())["full_log"] is True
        assert (root / "full.log").is_file()
        assert "full.log" in stdout
    finally:
        shutil.rmtree(root)


def test_combined_log_preserves_concurrent_records(tmp_path: Path) -> None:
    path = tmp_path / "full.log"
    records = [
        (role, f"record {i} " + "x" * 10000) for role in ROLES for i in range(10)
    ]
    with ThreadPoolExecutor(max_workers=4) as executor:
        list(executor.map(lambda record: combined_log(path, *record), records))
    actual = []
    timestamps = []
    for line in path.read_text().splitlines():
        timestamp, source, message = line.split(" ", 2)
        timestamps.append(datetime.fromisoformat(timestamp))
        actual.append((source.strip("[]"), message))
    assert sorted(actual) == sorted(records)
    assert timestamps == sorted(timestamps)


def test_copy_log_merges_stdout_stderr_and_final_partial_line(tmp_path: Path) -> None:
    process = subprocess.Popen(
        [
            sys.executable,
            "-u",
            "-c",
            "import sys; print('out'); print('err', file=sys.stderr); sys.stdout.write('last')",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        copy_log(process, tmp_path / "wardd.log", "", tmp_path / "full.log", "wardd")
        assert process.wait(timeout=5) == 0
        assert (tmp_path / "wardd.log").read_text() == "out\nerr\nlast"
        assert [
            line.split(" [wardd] ", 1)[1]
            for line in (tmp_path / "full.log").read_text().splitlines()
        ] == ["out", "err", "last"]
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)


def test_rejects_occupied_ports_before_launching(launch_args) -> None:
    args, env = launch_args
    with socket.socket() as occupied:
        occupied.bind(("127.0.0.1", int(env["WARD_RELAY_PORT"])))
        result = subprocess.run(args, env=env, capture_output=True, text=True)
    assert result.returncode == 2
    assert "Cannot use the requested ports" in result.stderr
    assert "Run directory:" not in result.stdout


def test_rejects_the_default_device_port(launch_args) -> None:
    args, env = launch_args
    env["TREZOR_UDP_PORT"] = "21324"
    result = subprocess.run(args, env=env, capture_output=True, text=True)
    assert result.returncode == 2
    assert "30001" in result.stderr


def test_rejects_one_port_for_relay_and_the_wm(launch_args) -> None:
    args, env = launch_args
    env["WARD_RELAY_PORT"] = env["WARD_WM_PORT"]
    result = subprocess.run(args, env=env, capture_output=True, text=True)
    assert result.returncode == 2
    assert "distinct" in result.stderr


def test_stop_releases_the_emulator_wait_command(tmp_path: Path) -> None:
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"run_dir": str(tmp_path)}))
    wait = subprocess.Popen([sys.executable, str(SCRIPT), "--wait", str(config)])
    try:
        deadline = time.monotonic() + 5
        while not (tmp_path / "emulator.ready").exists():
            assert time.monotonic() < deadline
            time.sleep(0.05)
        subprocess.run(
            [sys.executable, str(SCRIPT), "--stop", str(tmp_path)], check=True
        )
        assert wait.wait(timeout=5) == 0
    finally:
        if wait.poll() is None:
            wait.terminate()
            wait.wait(timeout=5)


def test_display_is_visible_by_default_and_hidden_only_explicitly(launch_args) -> None:
    args, env = launch_args
    root, _ = _launch(args, env)
    try:
        config = json.loads((root / "config.json").read_text())
        emulator, _ = command(config, "emulator", root / "config.json")
        assert "-h" in emulator  # --headless was asked for
        config["gui"] = True
        emulator, _ = command(config, "emulator", root / "config.json")
        assert "-h" not in emulator
    finally:
        shutil.rmtree(root)


def test_every_adapter_step_is_explained() -> None:
    """Each step label the adapter can print has a 'what is tested' in the step logs."""
    from tools.ward_stack_steps import explain

    source = (SCRIPT.parent / "ward_stack_adapter.py").read_text()
    labels = re.findall(r'\bstep\(\s*"([^"]+)"', source)
    assert len(labels) > 40
    # the formatted parts are counters and a date: any number stands in for them
    missing = [
        label
        for label in labels
        if explain(label.replace("%d", "7").replace("%s", "2026-01-01 00:00:00"))
        is None
    ]
    assert missing == []


OPENED = "s1-01-host-1-s-wardd-opened-the-wallet-s-store-for-device-1"
CAUGHT = "s1-02-device-1-s-sync-with-the-wm-down-fails-host-1-s-wardd-answer"


def test_step_logs_cut_the_timeline_at_each_step(tmp_path: Path) -> None:
    from tools.ward_stack_steps import write_step_logs

    lines = [
        ("wm", "2026-12-01T16:55:04.323Z WARD Manager listening"),
        ("adapter", "== WARD stack: one session through wardd"),
        ("wardd", "2026-12-01T16:55:21.343Z [1] #3 openStore ward=a712dc2f9221…"),
        ("wardd", "2026-12-01T16:55:21.400Z [1] #3 openStore ok counter=0 root=-"),
        (
            "adapter",
            "  ok   host 1's wardd opened the wallet's store for device 1 -- counter=0",
        ),
        ("adapter", "== WARD stack: the same device with the WM down"),
        ("wardd", "2026-12-01T16:55:49.125Z [1] #24 sync"),
        ("wardd", "2026-12-01T16:55:49.126Z [1] #24   -> WardSync"),
        ("emulator", "12.3 apps.ward.sync INF sync | refused; 1 < 2"),
        ("wardd", "2026-12-01T16:55:49.126Z [1] #24 sync FAILED wm_unavailable: gone"),
        (
            "adapter",
            "  ok   device 1's sync with the WM down fails: host 1's wardd answers wm_unavailable"
            " -- wm_unavailable: gone",
        ),
        ("adapter", "== WARD stack: all steps passed"),
    ]
    for role, line in lines:
        combined_log(tmp_path / "full.log", role, line)

    index = write_step_logs(tmp_path)
    assert index is not None
    text = index.read_text()
    assert "1 passed, 1 caught" in text
    opened = (tmp_path / f"steps/{OPENED}.md").read_text()
    # the WM's start-up and wardd's call fall into the first step; columns only for who spoke
    assert (
        "| Time (UTC) | WARD Manager | wardd (host 1) | adapter (Suite/Connect of hosts 1 and 2) |"
        in opened
    )
    assert "**PASSED**" in opened
    assert (
        "[1] #3 openStore ok counter=0 root=-" in opened
    )  # its own timestamp moved out
    caught = (tmp_path / f"steps/{CAUGHT}.md").read_text()
    assert "**CAUGHT**" in caught and "wardd must refuse the sync" in caught
    assert "- wardd (host 1): `[1] #24 sync FAILED wm_unavailable: gone`" in caught
    assert (
        "| 12.3 apps.ward.sync INF sync \\| refused; 1 &lt; 2 |" in caught
    )  # cell escapes
    assert f"]({CAUGHT}.diagram.md)" in caught
    diagram = (tmp_path / f"steps/{CAUGHT}.diagram.md").read_text()
    assert "```mermaid\nsequenceDiagram\n" in diagram
    assert "    H1->>W1: sync" in diagram
    assert "    W1->>T1: WardSync" in diagram
    # Mermaid reads `;` as a statement end and `<` as markup: both become entity codes
    assert "Note over T1: sync | refused#59; 1 #60; 2" in diagram
    assert "    W1--xH1: sync FAILED wm_unavailable: gone" in diagram


def test_an_adoption_after_the_device_pulled_links_is_the_stored_head(
    tmp_path: Path,
) -> None:
    """A `WardVerifyChain` the device answers only after pulling links: its `WardAdoptAck` follows
    the host's `WardChainLinkAck`, and still reports the adopted head -- root and all -- which the
    next step's diagram starts from."""
    from tools.ward_stack_steps import write_step_logs

    lines = [
        ("adapter", "== WARD stack: one session through wardd"),
        ("wardd", "2026-12-01T16:55:21.343Z [1] #5 sync"),
        (
            "wardd",
            "2026-12-01T16:55:21.344Z [1] #5   -> WardVerifyChain #0 -> #1 root=aaaaaaaaaaaa…",
        ),
        ("wardd", "2026-12-01T16:55:21.345Z [1] #5   <- WardChainRequest"),
        ("wardd", "2026-12-01T16:55:21.346Z [1] #5   -> WardChainLinkAck"),
        (
            "wardd",
            "2026-12-01T16:55:21.347Z [1] #5   <- WardAdoptAck counter=1 root=bbbbbbbbbbbb…",
        ),
        ("wardd", "2026-12-01T16:55:21.348Z [1] #5 sync ok counter=1"),
        ("adapter", "  ok   device 1 synced"),
        # the next sync: above genesis a WardSyncAck does not say its root
        ("wardd", "2026-12-01T16:55:22.000Z [1] #6 sync"),
        ("wardd", "2026-12-01T16:55:22.001Z [1] #6   -> WardSync"),
        (
            "wardd",
            "2026-12-01T16:55:22.002Z [1] #6   <- WardSyncAck counter=1 nonce=cccccccccccc…",
        ),
        ("adapter", "  ok   device 1 synced again"),
        ("adapter", "== WARD stack: all steps passed"),
    ]
    for role, line in lines:
        combined_log(tmp_path / "full.log", role, line)

    assert write_step_logs(tmp_path) is not None
    second = sorted((tmp_path / "steps").glob("s1-02-*.diagram.md"))
    assert second, sorted(p.name for p in (tmp_path / "steps").iterdir())
    diagram = second[0].read_text()
    assert "start: stored head #35;1, root bbbbbbbbbbbb…" in diagram, diagram
    assert "session: fresh: adopted #35;1, attested by the WM" in diagram, diagram


def test_a_test_jumps_to_its_section_after_unnumbered_preparations(
    tmp_path: Path,
) -> None:
    """`--target` in a later section: the session's first steps, the section's preparations
    (unnumbered), then the section's steps with the session's numbers."""
    from tools.ward_stack_steps import read_records, setup, split_steps

    lines = [
        "== WARD stack: one session through wardd",
        "  setup ok   host 1's wardd opened the wallet's store for device 1 -- counter=0",
        "  prep ok   device 1 wrote q0 = queued_0; the WM accepted it and device 1 adopted the"
        " new head -- counter=1",
        "  prep ok   the stack takes the WM down",
        "== WARD stack: the setup continues at step 15",
        "== WARD stack: the same device with the WM down",
        # the section's own action, unnumbered in every session: it changes the stack, it checks
        # nothing
        "  prep ok   the stack takes the WM down",
        "  ok   host 1's wardd reports the WM unavailable (wmAvailable=false)",
    ]
    for line in lines:
        combined_log(tmp_path / "full.log", "adapter", line)
    steps, _ = split_steps(read_records(tmp_path / "full.log"))
    assert [s.number for s in steps] == [1, 0, 0, 0, 15]
    tested = steps[-1]
    assert not tested.setup and tested.section == "the same device with the WM down"
    assert (
        tested.label == "host 1's wardd reports the WM unavailable (wmAvailable=false)"
    )
    listed = "\n".join(setup(tested))
    assert "- step 1, ok: host 1's wardd opened" in listed
    assert listed.count("- prepared, ok: the stack takes the WM down") == 2


def _codec(seconds: float, body: str) -> str:
    """An emulator line as codec v1 (T3T1) logs a message."""
    return f"{seconds:.3f} trezor.wire.codec.codec_context DBG [USBIF] {body}"


def _received(seconds: float, name: str) -> str:
    return f"{seconds:.3f} trezor.wire.message_handler INF [USBIF] received message: {name}"


def test_codec_v1_device_messages_are_drawn_as_over_thp(tmp_path: Path) -> None:
    """T3T1 logs a device's replies `write: X`, and its waits for the host's answers `expect: X`
    and again `read: X` as they arrive: drawn as T3W1's `write message: X` and `expected type X`,
    each once. A reply codec v1 logs after its wardd's call ended -- here after the step that
    relayed it -- is wardd's to draw, not the host's."""
    from tools.ward_stack_steps import write_step_logs

    lines = [
        ("adapter", "== WARD stack: one session through wardd"),
        ("wardd", "2026-12-01T16:55:21.343Z [1] #5 sync"),
        (
            "wardd",
            "2026-12-01T16:55:21.344Z [1] #5   -> WardVerifyChain #0 -> #1 root=aaaaaaaaaaaa…",
        ),
        ("emulator", _received(4.0, "WardVerifyChain")),
        (
            "wardd",
            "2026-12-01T16:55:21.347Z [1] #5   <- WardAdoptAck counter=1 root=bbbbbbbbbbbb…",
        ),
        ("wardd", "2026-12-01T16:55:21.348Z [1] #5 sync ok counter=1"),
        ("adapter", "  ok   device 1 synced"),
        # logged as sent, after wardd received it and the step ended
        ("emulator", _codec(4.1, "write: WardAdoptAck")),
        ("emulator", _received(5.0, "WardGetEntry")),
        ("emulator", _codec(5.1, "write: WardEntryRequest")),
        ("emulator", _codec(5.2, "expect: WardEntryAck")),
        ("wardd", "2026-12-01T16:55:22.000Z [1] #6 serveEntry entry=3e32801a35c0…"),
        ("wardd", "2026-12-01T16:55:22.001Z [1] #6 serveEntry ok present"),
        ("emulator", _codec(5.3, "read: WardEntryAck")),
        ("emulator", _codec(5.4, "write: WardLeafAck")),
        (
            "emulator",
            "5.500 apps.ward.get_entry INF read: entry proved against #1, the head the WM "
            "attested this session: fresh",
        ),
        (
            "adapter",
            "  ok   device 1 read addr1 back: label_one shown, proved against its root",
        ),
        ("adapter", "== WARD stack: all steps passed"),
    ]
    for role, line in lines:
        combined_log(tmp_path / "full.log", role, line)

    assert write_step_logs(tmp_path) is not None
    first = next((tmp_path / "steps").glob("s1-01-*.diagram.md")).read_text()
    assert "    W1->>T1: WardVerifyChain" in first, first
    assert "    T1-->>W1: WardAdoptAck #35;1" in first, first
    diagram = next((tmp_path / "steps").glob("s1-02-*.diagram.md")).read_text()
    rows = [row.strip() for row in diagram.splitlines()]
    assert "H1->>T1: WardGetEntry" in rows, diagram
    assert "T1-->>H1: WardEntryRequest" in rows, diagram
    assert rows.count("H1->>T1: WardEntryAck") == 1, diagram
    assert "T1-->>H1: WardLeafAck" in rows, diagram
    # the device's own WARD line is a note, not a message called `entry`
    assert any(row.startswith("Note over T1: read: entry proved") for row in rows), (
        diagram
    )
    assert "T1-->>H1: WardAdoptAck" not in rows, diagram


def test_a_persisted_catch_up_moves_the_stored_head(tmp_path: Path) -> None:
    """The MVP: wardd's ack of a catch-up says no head, the device's line says where it caught
    up to and that it persisted it, and the call's result says the root. The next step starts
    there, its note on the host the device is plugged into."""
    from tools.ward_stack_steps import write_step_logs

    root = "c8d622db161f…"
    lines = [
        ("adapter", "== WARD stack: MVP session: sticky policies with no WARD Manager"),
        ("wardd2", "2026-12-01T16:55:21.000Z [2] #3 openStore ward=(the device's own)"),
        ("wardd2", "2026-12-01T16:55:21.001Z [2] #3   -> WardSync"),
        ("emulator2", _received(4.0, "WardSync")),
        ("emulator2", _codec(4.1, "write: WardSyncAck")),
        ("wardd2", "2026-12-01T16:55:21.002Z [2] #3   <- WardSyncAck counter=0 root=-"),
        (
            "wardd2",
            "2026-12-01T16:55:21.003Z [2] #3 openStore ok counter=1 root=" + root,
        ),
        (
            "adapter",
            "  ok   MVP: host 2's wardd received device 1's policy backup from the relay",
        ),
        ("wardd2", "2026-12-01T16:55:22.000Z [2] #6 catchUp"),
        ("wardd2", "2026-12-01T16:55:22.001Z [2] #6   -> WardCatchUp"),
        ("emulator2", _received(5.0, "WardCatchUp")),
        ("emulator2", _codec(5.1, "write: WardChainRequest")),
        ("emulator2", _codec(5.1, "expect: WardChainLinkAck")),
        ("wardd2", "2026-12-01T16:55:22.002Z [2] #6   <- WardChainRequest"),
        ("wardd2", "2026-12-01T16:55:22.003Z [2] #6   -> WardChainLinkAck"),
        ("emulator2", _codec(5.2, "read: WardChainLinkAck")),
        (
            "emulator2",
            "5.300 apps.ward.catch_up INF caught up without the WM: #0 -> #1 (0 revert(s) "
            "crossed), attested at -, persisted",
        ),
        ("emulator2", _codec(5.4, "write: WardAdoptAck")),
        ("wardd2", "2026-12-01T16:55:22.004Z [2] #6   <- WardAdoptAck"),
        ("wardd2", "2026-12-01T16:55:22.005Z [2] #6 catchUp ok counter=1 root=" + root),
        (
            "adapter",
            "  ok   MVP: device 2 caught up to the policy backup along the wallet's own chain "
            "and persisted it",
        ),
        ("emulator2", _received(6.0, "WardQueueGetEntry")),
        ("emulator2", _codec(6.1, "write: WardQueueGetAck")),
        (
            "adapter",
            "  ok   MVP: device 2 reads policy alice-bob-2of2 from its own offline store, with "
            "no host proof",
        ),
        ("adapter", "== WARD stack: all steps passed"),
    ]
    for role, line in lines:
        combined_log(tmp_path / "full.log", role, line)

    assert write_step_logs(tmp_path) is not None
    caught = next((tmp_path / "steps").glob("s2-02-*.diagram.md")).read_text()
    assert "Note over T2: start: stored head #35;0, empty tree" in caught, caught
    diagram = next((tmp_path / "steps").glob("s2-03-*.diagram.md")).read_text()
    assert f"Note over T2: start: stored head #35;1, root {root}" in diagram, diagram
    assert "session: caught up to #35;1 without the WM and persisted it" in diagram, (
        diagram
    )
    assert "    T2-->>H2: WardQueueGetAck" in diagram, diagram
    assert "    Note over H2: ok: MVP: device 2 reads policy" in diagram, diagram


@pytest.mark.parametrize("prepared", [True, False])
def test_a_wm_restored_from_a_backup_starts_at_the_backups_head(
    tmp_path: Path, prepared: bool
) -> None:
    """The WM's register replaced by a backup: the WM's head is the backup's, its root unsaid,
    and none of its sessions survives -- from the stack's preparations, or (a run from before
    them) from the step that checks the restore."""
    from tools.ward_stack_steps import read_records, split_steps

    lines = [
        ("adapter", "== WARD stack: one session through wardd"),
        ("wm", "[advance] ward=a712dc2f9221… #3 -> #4 accepted root=7e582672…"),
        ("adapter", "  ok   device 1 wrote temp"),
        ("adapter", "== WARD stack: the WM restored from a backup, rolled forward"),
    ]
    if prepared:
        lines += [
            ("adapter", "  prep ok   the stack takes the WM down"),
            (
                "adapter",
                "  prep ok   the stack replaced the WM's register with its backup at #1",
            ),
            ("adapter", "  prep ok   the stack brings the WM back up"),
        ]
    lines += [
        ("wardd", "2026-12-01T16:55:22.000Z [1] #9 status"),
        (
            "wardd",
            "2026-12-01T16:55:22.001Z [1] #9 status ok counter=4 root=7e5826720000…",
        ),
        ("adapter", "  ok   the stack restored the WM from its backup at #1 -- {}"),
        (
            "adapter",
            "  ok   device 1 found the restored WM behind its head during sync",
        ),
    ]
    for role, line in lines:
        combined_log(tmp_path / "full.log", role, line)
    steps, _ = split_steps(read_records(tmp_path / "full.log"))
    restored, found = steps[-2], steps[-1]
    assert found.heads["wm"] == (
        1,
        None,
        "",
        "none (sessions do not survive a WM restart)",
    )
    if prepared:
        assert restored.heads["wm"][:3] == (1, None, "")
    assert [s.number for s in steps if not s.setup] == [1, 2, 3]


def test_the_mvp_tag_ignores_housekeeping_lines(tmp_path: Path) -> None:
    """A step that logged nothing of its own but a connection closing, or the end of the
    previous step's call, checks the previous step's exchange: whether either line landed in
    its window must not decide its MVP tag."""
    from tools.ward_stack_steps import read_records, split_steps

    lines = [
        (
            "adapter",
            "== WARD stack: a second device, and conflicting changes queued offline",
        ),
        ("adapter", "== WARD stack: one session through wardd"),
        ("wardd", "2026-12-01T16:55:21.000Z [2] #12 status"),
        ("wm", "[advance] ward=a712dc2f9221… #2 -> #3 accepted root=a5a5fd8489fe…"),
        (
            "adapter",
            "  ok   device 1 flushed its queued contact1 and contact2 as one transition",
        ),
        (
            "wardd",
            "2026-12-01T16:55:21.100Z [2] #12 status ok counter=3 root=a5a5fd8489fe…",
        ),
        ("adapter", "  ok   the Evolu relay stored device 1's contacts transition"),
        ("wm", "[advance] ward=a712dc2f9221… #3 -> #4 accepted root=620584a99f2d…"),
        (
            "adapter",
            "  ok   flushing its queue, device 2 was shown both contact conflicts",
        ),
        ("wardd2", "2026-12-01T16:55:21.200Z [2] closed"),
        ("adapter", "  ok   device 2 resolved contact1 KEEP ORIGINAL"),
        # a call of its own, nothing of the WM's: the step's own exchange decides
        ("wardd2", "2026-12-01T16:55:22.000Z [2] #13 status"),
        (
            "wardd2",
            "2026-12-01T16:55:22.001Z [2] #13 status ok counter=3 root=a5a5fd8489fe…",
        ),
        (
            "adapter",
            "  ok   host 2's replica, rebuilt from the relay, reached the same root",
        ),
    ]
    for role, line in lines:
        combined_log(tmp_path / "full.log", role, line)
    steps, _ = split_steps(read_records(tmp_path / "full.log"))
    assert [s.mvp for s in steps] == [False, False, False, False, True]


def test_a_new_device_session_starts_its_session_afresh(tmp_path: Path) -> None:
    """The adapter's `device N: new session`: the device's stored head stays, its session --
    the sync round, the head attested in it -- does not. It is neither a section nor a step."""
    from tools.ward_stack_steps import _NEW_SESSION_NOTE, read_records, split_steps

    lines = [
        ("adapter", "  device 1: new session"),
        ("adapter", "== WARD stack: one session through wardd"),
        ("wardd", "2026-12-01T16:55:21.343Z [1] #5 sync"),
        (
            "wardd",
            "2026-12-01T16:55:21.344Z [1] #5   -> WardVerifyChain #0 -> #1 root=aaaaaaaaaaaa…",
        ),
        (
            "wardd",
            "2026-12-01T16:55:21.347Z [1] #5   <- WardAdoptAck counter=1 root=bbbbbbbbbbbb…",
        ),
        ("wardd", "2026-12-01T16:55:21.348Z [1] #5 sync ok counter=1"),
        ("adapter", "  ok   device 1 synced"),
        ("adapter", "  device 1: new session"),
        (
            "adapter",
            "  ok   with the WM down, device 1's read proves against its last adopted head",
        ),
    ]
    for role, line in lines:
        combined_log(tmp_path / "full.log", role, line)
    steps, _ = split_steps(read_records(tmp_path / "full.log"))
    assert [(s.number, s.section) for s in steps] == [
        (1, "one session through wardd"),
        (2, "one session through wardd"),
    ]
    assert steps[1].heads["emulator"] == (1, "bbbbbbbbbbbb…", "", _NEW_SESSION_NOTE)


def test_the_revert_gap_steps_are_tagged_revisit() -> None:
    """GAP: a revert hides a queued conflict records a known gap as it behaves today: every step
    of the section is explained, tagged REVISIT, and the legend says what the tag means."""
    from tools.ward_stack_steps import LEGEND, STEPS, _key

    adapter = (Path(__file__).parent.parent / "tools/ward_stack_adapter.py").read_text()
    body = adapter.split("def revert_hides_a_queued_conflict(")[1].split("\ndef ")[0]
    labels = re.findall(r'step\(\s*"([^"]+)"', body)
    assert len(labels) == 6
    for label in labels:
        about = STEPS[_key(label)]
        assert about.revisit, label
    assert "REVISIT:" in LEGEND
