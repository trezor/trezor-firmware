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

PEER = "0123456789abcdef"

pytestmark = pytest.mark.requires_command(
    Cmd.RF_TEST_RUN, Cmd.RF_TEST_STATUS, Cmd.RF_TEST_RESULT, Cmd.RF_TEST_ABORT
)


def _run(client: ProdtestClient, *args: str) -> list[str]:
    return client.command_ok(ProdtestCommand(Cmd.RF_TEST_RUN, *args)).args.split()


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
    steps = [
        "wait:ms=50",
        "carrier:ch=0,pwr=4,ms=100",
        "emit:ch=40,pwr=0,ms=200,mask=ffff",
        f"rx-packets:ch=80,peer={PEER},ms=100",
        "rx-energy:ch=12,ms=100",
    ]
    run_id, duration = _run(client, "1a2b", "delay=0", "guard=20", *steps)
    assert run_id == "00001A2B"
    # 6 gaps of 20 ms and 550 ms of steps
    assert int(duration) == 6 * 20 + 550

    assert _wait_finished(client) == ["done", "00001A2B", "5/5"]

    resp = client.command_ok(ProdtestCommand(Cmd.RF_TEST_RESULT, "1a2b"))
    assert resp.args == "00001A2B done 5/5"
    assert resp.progress is not None
    lines = [line.split() for line in resp.progress]
    assert [line[:3] for line in lines] == [
        ["1", "wait", "ok"],
        ["2", "carrier", "ok"],
        ["3", "emit", "ok"],
        ["4", "rx-packets", "ok"],
        ["5", "rx-energy", "ok"],
    ]
    emit = dict(field.split("=") for field in lines[2][3:])
    assert int(emit["tx"]) > 0
    rxp = dict(field.split("=") for field in lines[3][3:])
    assert set(rxp) == {
        "good",
        "crc",
        "foreign",
        "dup",
        "first",
        "last",
        "rssi_n",
        "rssi_min",
        "rssi_avg",
        "rssi_max",
    }
    assert int(rxp["rssi_min"]) <= int(rxp["rssi_avg"]) <= int(rxp["rssi_max"]) < 0


def test_rf_test_busy_while_running(client: ProdtestClient) -> None:
    _run(client, "5", "delay=0", "wait:ms=10000")
    assert _status(client)[:2] == ["running", "00000005"]

    # Other commands are refused, ping and rf-test-* still work
    resp = assert_command_fails(client, ProdtestCommand(Cmd.PRODTEST_UPTIME))
    assert resp.error_code == PRODTEST_ERR_RF_TEST_BUSY
    client.command_ok(ProdtestCommand(Cmd.PING))

    resp = assert_command_fails(
        client, ProdtestCommand(Cmd.RF_TEST_RUN, "6", "wait:ms=10")
    )
    assert resp.error_code == PRODTEST_ERR_RF_TEST_BUSY

    resp = assert_command_fails(client, ProdtestCommand(Cmd.RF_TEST_RESULT, "5"))
    assert resp.error_code == PRODTEST_ERR_RF_TEST_RUNNING


def test_rf_test_abort(client: ProdtestClient) -> None:
    _run(
        client,
        "abc",
        "delay=0",
        "guard=0",
        "wait:ms=10",
        "rx-energy:ch=1,ms=10000",
        "wait:ms=10",
    )
    # Let the run reach the second step
    time.sleep(1)
    client.command_ok(ProdtestCommand(Cmd.RF_TEST_ABORT))
    assert _status(client) == ["aborted", "00000ABC", "2/3"]

    resp = client.command_ok(ProdtestCommand(Cmd.RF_TEST_RESULT, "ABC"))
    assert resp.args == "00000ABC aborted 2/3"
    assert resp.progress == [
        "1 wait ok",
        "2 rx-energy aborted",
        "3 wait skipped",
    ]

    resp = assert_command_fails(client, ProdtestCommand(Cmd.RF_TEST_ABORT))
    assert resp.error_code == PRODTEST_ERR_RF_TEST_NOT_RUNNING


def test_rf_test_abort_during_countdown(client: ProdtestClient) -> None:
    _run(client, "77", "delay=10000", "wait:ms=10")
    client.command_ok(ProdtestCommand(Cmd.RF_TEST_ABORT))
    assert _status(client) == ["aborted", "00000077", "0/1"]


def test_rf_test_result_of_other_run(client: ProdtestClient) -> None:
    _run(client, "10", "delay=0", "guard=0", "wait:ms=10")
    _wait_finished(client)
    resp = assert_command_fails(client, ProdtestCommand(Cmd.RF_TEST_RESULT, "11"))
    assert resp.error_code == PRODTEST_ERR_RF_TEST_NO_RUN


@pytest.mark.parametrize(
    "args",
    [
        pytest.param(["1a2b"], id="no-steps"),
        pytest.param(["xyz", "wait:ms=10"], id="bad-run-id"),
        pytest.param(["123456789", "wait:ms=10"], id="run-id-too-long"),
        pytest.param(["1", "beep:ms=10"], id="unknown-step"),
        pytest.param(["1", "wait"], id="missing-key"),
        pytest.param(["1", "wait:ms=0"], id="zero-duration"),
        pytest.param(["1", "wait:ms=60001"], id="step-too-long"),
        pytest.param(["1", "wait:ms=10,ms=10"], id="duplicate-key"),
        pytest.param(["1", "wait:ms=10,"], id="trailing-comma"),
        pytest.param(["1", "wait:ms=10,ch=1"], id="key-not-valid"),
        pytest.param(["1", "carrier:ch=81,pwr=0,ms=10"], id="channel-range"),
        pytest.param(["1", "carrier:ch=1,pwr=3,ms=10"], id="power-level"),
        pytest.param(["1", "carrier:ch=-1,pwr=0,ms=10"], id="negative-channel"),
        pytest.param(["1", "emit:ch=1,pwr=0,ms=10,mask=123456789"], id="mask-long"),
        pytest.param(["1", "rx-packets:ch=1,ms=10,peer=0123"], id="peer-short"),
        pytest.param(["1", "delay=x", "wait:ms=10"], id="bad-delay"),
        pytest.param(["1", "guard=5001", "wait:ms=10"], id="guard-range"),
        pytest.param(["1"] + ["wait:ms=60000"] * 6, id="run-too-long"),
        pytest.param(["1"] + ["wait:ms=1"] * 33, id="too-many-steps"),
    ],
)
def test_rf_test_run_invalid(client: ProdtestClient, args: list[str]) -> None:
    resp = assert_command_fails(client, ProdtestCommand(Cmd.RF_TEST_RUN, *args))
    assert resp.error_code == CLI_ERROR_INVALID_ARG
