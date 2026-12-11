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
# GNU General Public License for more details.
#
# You should have received a copy of the License along with this library.
# If not, see <https://www.gnu.org/licenses/lgpl-3.0.html>.

"""Autonomous RF test runs (rf-test-*), exercised with the stub backend."""

from __future__ import annotations

import time
from collections.abc import Iterator

import pytest

from trezorlib._internal.prodtest_client import Cmd, ProdtestClient, ProdtestCommand

from . import CLI_ERROR_INVALID_ARG, assert_command_fails

PRODTEST_ERR_RF_TEST_BUSY = 27010
PRODTEST_ERR_RF_TEST_NO_RUN = 27011
PRODTEST_ERR_RF_TEST_RUNNING = 27012
PRODTEST_ERR_RF_TEST_NOT_RUNNING = 27013
PRODTEST_ERR_RF_TEST_CONFLICT = 27014

# Device ID of the stub backend's simulated radio
STUB_UID = "5354554200000001"

PEER = "0123456789abcdef"

pytestmark = pytest.mark.requires_command(
    Cmd.RF_TEST_RUN, Cmd.RF_TEST_STATUS, Cmd.RF_TEST_RESULT, Cmd.RF_TEST_ABORT
)


def _script(*items: str) -> str:
    return ";".join(("v1",) + items)


def _run(client: ProdtestClient, run_id: str, *items: str) -> list[str]:
    resp = client.command_ok(ProdtestCommand(Cmd.RF_TEST_RUN, run_id, _script(*items)))
    return resp.args.split()


def _status(client: ProdtestClient) -> list[str]:
    return client.command_ok(ProdtestCommand(Cmd.RF_TEST_STATUS)).args.split()


def _wait_finished(client: ProdtestClient, timeout: float = 20) -> list[str]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = _status(client)
        if status[0] != "running":
            return status
        time.sleep(0.1)
    raise AssertionError("RF test run did not finish")


@pytest.fixture(autouse=True)
def no_active_run(client: ProdtestClient) -> Iterator[None]:
    """Make sure no run is left active before or after a test."""
    client.command(ProdtestCommand(Cmd.RF_TEST_ABORT))
    yield
    client.command(ProdtestCommand(Cmd.RF_TEST_ABORT))


def test_rf_test_full_run(client: ProdtestClient) -> None:
    items = [
        "delay:0",
        "guard:20",
        "wait:50",
        "carrier:0:4:100",
        "emit:40:0:200:ffff",
        f"rx-packets:80:{PEER}:100",
        "rx-energy:12:100",
    ]
    # <version> <run-id> <uid> <steps> <duration-ms>: 6 gaps of 20 ms and
    # 550 ms of steps
    assert _run(client, "00001a2b", *items) == [
        "1",
        "00001A2B",
        STUB_UID,
        "5",
        str(6 * 20 + 550),
    ]

    assert _wait_finished(client) == ["done", "00001A2B", "5/5"]

    resp = client.command_ok(ProdtestCommand(Cmd.RF_TEST_RESULT, "00001a2b"))
    assert resp.args == "00001A2B done 5/5"
    assert resp.progress is not None
    lines = [line.split() for line in resp.progress]
    assert lines[0] == ["run", "00001A2B", STUB_UID, "5"]
    # <index> <type> <status> <ch> <pwr>
    assert [line[:5] for line in lines[1:]] == [
        ["0", "wait", "ok", "-", "-"],
        ["1", "carrier", "ok", "0", "4"],
        ["2", "emit", "ok", "40", "0"],
        ["3", "rx-packets", "ok", "80", "-"],
        ["4", "rx-energy", "ok", "12", "-"],
    ]
    assert [len(line) for line in lines[1:]] == [5, 5, 7, 15, 9]
    # emit: <block> <tx>; the first emit step carries the run ID
    assert lines[3][5] == "00001A2B"
    assert int(lines[3][6]) > 0
    rssi_min, rssi_avg, rssi_max = (int(v) for v in lines[4][12:15])
    assert rssi_min <= rssi_avg <= rssi_max < 0

    # Reading does not clear the results
    again = client.command_ok(ProdtestCommand(Cmd.RF_TEST_RESULT, "00001A2B"))
    assert again.progress == resp.progress


def test_rf_test_emit_block_ids(client: ProdtestClient) -> None:
    """The k-th emit step transmits block run + k, wrapping past FFFFFFFF."""
    _run(
        client,
        "fffffffe",
        "delay:0",
        "guard:0",
        "emit:1:0:10",
        "wait:10",
        "emit:2:0:10",
        "carrier:3:0:10",
        "emit:3:0:10",
    )
    assert _wait_finished(client) == ["done", "FFFFFFFE", "5/5"]

    resp = client.command_ok(ProdtestCommand(Cmd.RF_TEST_RESULT, "fffffffe"))
    assert resp.progress is not None
    emits = [line.split() for line in resp.progress if line.split()[1:2] == ["emit"]]
    assert [line[5] for line in emits] == ["FFFFFFFE", "FFFFFFFF", "00000000"]


def test_rf_test_busy_while_running(client: ProdtestClient) -> None:
    _run(client, "00000005", "delay:0", "wait:10000")
    assert _status(client)[:2] == ["running", "00000005"]

    # Other commands are refused, ping and rf-test-* still work
    resp = assert_command_fails(client, ProdtestCommand(Cmd.PRODTEST_UPTIME))
    assert resp.error_code == PRODTEST_ERR_RF_TEST_BUSY
    client.command_ok(ProdtestCommand(Cmd.PING))

    resp = assert_command_fails(
        client, ProdtestCommand(Cmd.RF_TEST_RUN, "00000006", _script("wait:10"))
    )
    assert resp.error_code == PRODTEST_ERR_RF_TEST_BUSY

    resp = assert_command_fails(client, ProdtestCommand(Cmd.RF_TEST_RESULT, "00000005"))
    assert resp.error_code == PRODTEST_ERR_RF_TEST_RUNNING


def test_rf_test_abort(client: ProdtestClient) -> None:
    _run(
        client,
        "00000abc",
        "delay:0",
        "guard:0",
        "wait:10",
        "rx-energy:1:10000",
        "wait:10",
    )
    # Let the run reach the second step
    time.sleep(1)
    client.command_ok(ProdtestCommand(Cmd.RF_TEST_ABORT))
    assert _status(client) == ["aborted", "00000ABC", "2/3"]

    resp = client.command_ok(ProdtestCommand(Cmd.RF_TEST_RESULT, "00000ABC"))
    assert resp.args == "00000ABC aborted 2/3"
    assert resp.progress == [
        f"run 00000ABC {STUB_UID} 3",
        "0 wait ok - -",
        "1 rx-energy aborted 1 -",
        "2 wait skipped - -",
    ]

    resp = assert_command_fails(client, ProdtestCommand(Cmd.RF_TEST_ABORT))
    assert resp.error_code == PRODTEST_ERR_RF_TEST_NOT_RUNNING


def test_rf_test_abort_during_countdown(client: ProdtestClient) -> None:
    _run(client, "00000077", "delay:10000", "wait:10")
    client.command_ok(ProdtestCommand(Cmd.RF_TEST_ABORT))
    assert _status(client) == ["aborted", "00000077", "0/1"]


def test_rf_test_result_of_other_run(client: ProdtestClient) -> None:
    _run(client, "00000010", "delay:0", "guard:0", "wait:10")
    _wait_finished(client)
    resp = assert_command_fails(client, ProdtestCommand(Cmd.RF_TEST_RESULT, "00000011"))
    assert resp.error_code == PRODTEST_ERR_RF_TEST_NO_RUN


def test_rf_test_repeated_submission(client: ProdtestClient) -> None:
    script = _script("delay:0", "guard:0", "wait:3000")
    first = client.command_ok(ProdtestCommand(Cmd.RF_TEST_RUN, "00000020", script))
    # A retry (e.g. after a lost response) gets the original response and does
    # not restart the run
    resp = client.command_ok(ProdtestCommand(Cmd.RF_TEST_RUN, "00000020", script))
    assert resp.args == first.args
    assert resp.traces is not None
    assert any(t.startswith("Repeated: running") for t in resp.traces)

    # Same run ID with a different script
    resp = assert_command_fails(
        client, ProdtestCommand(Cmd.RF_TEST_RUN, "00000020", _script("wait:10"))
    )
    assert resp.error_code == PRODTEST_ERR_RF_TEST_CONFLICT

    client.command_ok(ProdtestCommand(Cmd.RF_TEST_ABORT))
    assert _status(client)[:2] == ["aborted", "00000020"]

    # Not restarted once finished either
    client.command_ok(ProdtestCommand(Cmd.RF_TEST_RUN, "00000020", script))
    assert _status(client)[0] == "aborted"
    resp = assert_command_fails(
        client, ProdtestCommand(Cmd.RF_TEST_RUN, "00000020", _script("wait:10"))
    )
    assert resp.error_code == PRODTEST_ERR_RF_TEST_CONFLICT


def test_rf_test_long_delay_accepted(client: ProdtestClient) -> None:
    ack = _run(client, "00000030", "delay:3600000", "guard:0", "wait:10")
    assert ack[4] == str(3600000 + 10)
    assert _status(client)[0] == "running"


@pytest.mark.parametrize(
    "args",
    [
        pytest.param(["00001a2b"], id="no-script"),
        pytest.param(["00001a2b", "v1;wait:10", "x"], id="extra-arg"),
        pytest.param(["xyzxyzxy", "v1;wait:10"], id="bad-run-id"),
        pytest.param(["123456789", "v1;wait:10"], id="run-id-too-long"),
        pytest.param(["1a2b", "v1;wait:10"], id="run-id-too-short"),
        pytest.param(["00000001", "v1"], id="no-steps"),
        pytest.param(["00000001", "wait:10"], id="no-version"),
        pytest.param(["00000001", "v2;wait:10"], id="unknown-version"),
        pytest.param(["00000001", "v1;beep:10"], id="unknown-item"),
        pytest.param(["00000001", "v1;wait"], id="missing-field"),
        pytest.param(["00000001", "v1;wait:10:10"], id="extra-field"),
        pytest.param(["00000001", "v1;wait:0"], id="zero-duration"),
        pytest.param(["00000001", "v1;wait:60001"], id="step-too-long"),
        pytest.param(["00000001", "v1;wait:10;"], id="trailing-semicolon"),
        pytest.param(["00000001", "v1;;wait:10"], id="empty-item"),
        pytest.param(["00000001", "v1;carrier:1::10"], id="empty-field"),
        pytest.param(["00000001", "v1;carrier:81:0:10"], id="channel-range"),
        pytest.param(["00000001", "v1;carrier:1:3:10"], id="power-level"),
        pytest.param(["00000001", "v1;carrier:-1:0:10"], id="negative-channel"),
        pytest.param(["00000001", "v1;emit:1:0:10:123456789"], id="mask-long"),
        pytest.param(["00000001", "v1;rx-packets:1:0123:10"], id="peer-short"),
        pytest.param(["00000001", "v1;delay:x;wait:10"], id="bad-delay"),
        pytest.param(["00000001", "v1;delay:1;delay:1;wait:10"], id="duplicate-delay"),
        pytest.param(["00000001", "v1;guard:5001;wait:10"], id="guard-range"),
        pytest.param(["00000001", "v1;delay:3600001;wait:10"], id="delay-range"),
        pytest.param(
            ["00000001", _script("delay:3600000", *["wait:60000"] * 60)],
            id="run-too-long",
        ),
        pytest.param(["00000001", _script(*["wait:1"] * 129)], id="too-many-steps"),
        pytest.param(
            ["00000001", _script(*["wait:10000"] * 200)], id="script-too-long"
        ),
    ],
)
def test_rf_test_run_invalid(client: ProdtestClient, args: list[str]) -> None:
    resp = assert_command_fails(client, ProdtestCommand(Cmd.RF_TEST_RUN, *args))
    assert resp.error_code == CLI_ERROR_INVALID_ARG


def test_rf_test_block_plan(client: ProdtestClient) -> None:
    """6 channel/power combinations x 11 blocks of 1.92 s every 5 s."""
    combos = ["24:4", "50:4", "76:4", "24:-8", "50:-8", "76:-8"]
    emits = [f"emit:{combo}:1920" for combo in combos for _ in range(11)]
    ack = _run(client, "12345678", "delay:11920", "guard:3080", *emits)
    assert ack == ["1", "12345678", STUB_UID, "66", str(15000 + 66 * 5000)]
