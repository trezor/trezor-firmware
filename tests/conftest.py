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
# You should have received a copy of the License along with this library.
# If not, see <https://www.gnu.org/licenses/lgpl-3.0.html>.

from __future__ import annotations

import logging
import os
import tempfile
import typing as t
from pathlib import Path
from types import ModuleType

import pytest
import xdist

from trezorlib import messages
from trezorlib._internal.emulator import TropicModel
from trezorlib.debuglink import TrezorTestContext
from trezorlib.testing import translations
from trezorlib.testing.pytest_plugin import check_protocol
from trezorlib.transport.ble import BleTransport

from . import ui_tests
from .emulators import (
    TROPIC_MODEL_CURRENT_CONFIG,
    EmulatorWrapper,
    delete_profile,
    get_logfile,
    get_tropic_model_port,
)

if t.TYPE_CHECKING:
    from _pytest.config import Config
    from _pytest.config.argparsing import Parser

    from trezorlib._internal.emulator import Emulator

pytest_plugins = ["trezorlib.testing.pytest_plugin"]

HERE = Path(__file__).resolve().parent
CORE = HERE.parent / "core"

LOG = logging.getLogger(__name__)

# So that we see details of failed asserts from this module
pytest.register_assert_rewrite("tests.common")
pytest.register_assert_rewrite("tests.input_flows")
pytest.register_assert_rewrite("tests.input_flows_helpers")


def _emulator_wrapper_main_args() -> list[str]:
    """Look at TREZOR_PROFILING env variable, so that we can generate coverage reports."""
    do_profiling = os.environ.get("TREZOR_PROFILING") == "1"
    if do_profiling:
        src_dir = HERE.parent / "core" / "src"
        # So that the coverage reports have the correct paths
        os.environ["TREZOR_SRC"] = str(src_dir)
        return ["-m", "prof"]
    else:
        return ["-m", "main"]


def _get_worker_id(request: pytest.FixtureRequest) -> int:
    worker_id = xdist.get_xdist_worker_id(request)
    if worker_id == "master":
        return 0
    assert worker_id.startswith("gw")
    return 1 + int(worker_id[2:])


@pytest.fixture(scope="session")
def tropic_model_port(request: pytest.FixtureRequest) -> t.Iterator[int | None]:
    """Fixture that starts Tropic01 model and returns the TCP port it's running on.
    It returns None if the currently tested emulator does not need it."""
    worker_id = _get_worker_id(request)

    emulator_wrapper = EmulatorWrapper(
        request.session.config.getoption("model") or "core"
    )
    if not emulator_wrapper.executable_is_tropic_capable():
        LOG.debug(f"Not starting tropic model (worker {worker_id})")
        yield None
        return

    logfile = get_logfile(f"trezor-tropic-model-{worker_id}.log")
    port = get_tropic_model_port(worker_id)

    with tempfile.TemporaryDirectory(
        prefix="trezor-tropic-model-", delete=delete_profile()
    ) as temp_dir:
        LOG.debug(
            f"Tropic model workdir: {temp_dir} (delete: {delete_profile()}), port: {port}, log: {logfile}"
        )
        with TropicModel(
            profile_dir=temp_dir,
            configfile=TROPIC_MODEL_CURRENT_CONFIG,
            port=port,
            logfile=logfile,
        ) as tropic_model:
            tropic_model.start()
            yield tropic_model.port


@pytest.fixture
def core_emulator(
    tropic_model_port: int | None, request: pytest.FixtureRequest
) -> t.Iterator[Emulator]:
    """Fixture returning default core emulator with possibility of screen recording."""
    with EmulatorWrapper(
        "core",
        main_args=_emulator_wrapper_main_args(),
        tropic_model_port=tropic_model_port,
    ) as emu:
        # Modifying emu.client to add screen recording (when --ui=test is used)
        check_protocol(request, emu.client)
        # core_emulator bypasses the client/session fixtures that normally sync
        # TR's per-thread layout type, so TR.translate() would otherwise resolve
        # per-model strings against the default (Bolt) instead of this emulator's
        # actual layout.
        translations.set_layout_type_and_lang(emu.client.debug.layout_type, "en")
        with ui_tests.screen_recording(emu.client, request, lambda: emu.client) as _:
            yield emu


@pytest.fixture(scope="session")
def emulator(
    tropic_model_port: int | None, request: pytest.FixtureRequest
) -> t.Generator[Emulator, None, None]:
    """Fixture for getting emulator connection in case tests should operate it on their own.

    Is responsible for starting it at the start of the session and stopping
    it at the end of the session - using `with EmulatorWrapper...`.

    Makes sure that each process will run the emulator on a different
    port and with different profile directory, which is cleaned afterwards.

    Used so that we can run the device tests in parallel using `pytest-xdist` plugin.
    Docs: https://pypi.org/project/pytest-xdist/

    NOTE for parallel tests:
    So that all worker processes will explore the tests in the exact same order,
    we cannot use the "built-in" random order, we need to specify our own,
    so that all the processes share the same order.
    Done by appending `--random-order-seed=$RANDOM` as a `pytest` argument,
    using system RNG.
    """

    model = str(request.session.config.getoption("model"))
    interact = os.environ.get("INTERACT") == "1"

    assert model in ("core", "legacy")
    if model == "legacy":
        raise RuntimeError(
            "Legacy emulator is not supported until it can be run on arbitrary ports."
        )

    with EmulatorWrapper(
        model,
        worker_id=_get_worker_id(request),
        headless=True,
        auto_interact=not interact,
        main_args=_emulator_wrapper_main_args(),
        tropic_model_port=tropic_model_port,
    ) as emu:
        yield emu


def pytest_trezor_ui(config: Config) -> ModuleType:
    return ui_tests


def pytest_trezor_test_setup(
    request: pytest.FixtureRequest, test_ctx: TrezorTestContext
) -> None:
    is_btc_only = messages.Capability.Bitcoin_like not in test_ctx.capabilities
    if request.node.get_closest_marker("altcoin") and is_btc_only:
        pytest.skip("Skipping altcoin test")

    if (capabilities := request.node.get_closest_marker("capabilities")) is not None:
        if missing := set(capabilities.args) - set(test_ctx.capabilities):
            pytest.skip(f"Skipping test - missing {missing}")

    if (
        request.node.get_closest_marker("xfail_if_no_optiga")
        and not test_ctx.has_optiga
    ):
        pytest.xfail("Optiga is not available on this device.")

    ble_marker = request.node.get_closest_marker("ble")
    if ble_marker and isinstance(test_ctx.transport, BleTransport):
        if reason := ble_marker.kwargs.get("skip", False):
            assert isinstance(reason, str)
            pytest.skip(f"Test not supported over BLE: {reason}")

        if ble_marker.kwargs.get("wipe", False):
            pytest.skip("Wipe over BLE not implemented yet")

    sd_marker = request.node.get_closest_marker("sd_card")
    if sd_marker:
        if not test_ctx.sd_card_present:
            raise RuntimeError(
                "This test requires SD card.\n"
                "To skip all such tests, run:\n"
                "  pytest -m 'not sd_card' <test path>"
            )
        should_format = sd_marker.kwargs.get("formatted", True)
        test_ctx.debug.erase_sd_card(format=should_format)


def pytest_addoption(parser: Parser) -> None:
    parser.addoption(
        "--control-emulators",
        action="store_true",
        default=False,
        help="Pytest will be responsible for starting and stopping the emulators. "
        "Useful when running tests in parallel.",
    )
    parser.addoption(
        "--model",
        action="store",
        choices=["core", "legacy"],
        help="Which emulator to use: 'core' or 'legacy'. "
        "Only valid in connection with `--control-emulators`",
    )
    parser.addoption(
        "--record-text-layout",
        action="store_true",
        default=False,
        help="Saving debugging traces for each screen change. "
        "Will generate a report with text from all test-cases.",
    )
    parser.addoption(
        "--warn-on-gc-leak",
        action="store_true",
        default=False,
        help="Issue a warning when GC leak detected (otherwise, fail the test)",
    )
    parser.addoption(
        "--ble",
        action="store_true",
        default=False,
        help="Force tests over BLE transport (with DebugLink over USB)",
    )


def pytest_configure(config: Config) -> None:
    """Called at testsuite setup time.

    Registers known markers, enables verbose output if requested.
    """
    with open(os.path.join(os.path.dirname(__file__), "REGISTERED_MARKERS")) as f:
        for line in f:
            config.addinivalue_line("markers", line.strip())


BACKUP_METHODS = [
    pytest.param(arg, id=arg.name)
    for arg in [
        messages.BackupMethod.Display,
        messages.BackupMethod.K1N1,
    ]
]


@pytest.fixture(scope="session", params=BACKUP_METHODS)
def backup_method(
    request: pytest.FixtureRequest, _raw_test_ctx: TrezorTestContext
) -> messages.BackupMethod:
    """
    Return supported backup methods for current device using parametrized fixture.

    See https://docs.pytest.org/en/stable/how-to/fixtures.html#parametrizing-fixtures.
    """
    REQUIRED_CAPABILITY = {
        messages.BackupMethod.K1N1: messages.Capability.K1N1,
    }
    method: messages.BackupMethod = request.param
    if (capability := REQUIRED_CAPABILITY.get(method)) is not None:
        if capability not in _raw_test_ctx.capabilities:
            pytest.skip(f"Missing {capability.name}")

    return method
