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
from dataclasses import asdict, dataclass
from enum import IntEnum
from pathlib import Path

import pytest
import xdist
from _pytest.python import IdMaker
from _pytest.reports import TestReport

from trezorlib import client as client_module
from trezorlib import debuglink, log, messages, models
from trezorlib._internal.emulator import TropicModel
from trezorlib.debuglink import TrezorTestContext
from trezorlib.device import apply_settings
from trezorlib.transport import _get_transport_prefer_full, enumerate_devices
from trezorlib.transport.ble import BleTransport

# register rewrites before importing from local package
# so that we see details of failed asserts from this module
pytest.register_assert_rewrite("tests.common")

from trezorlib.testing import translations
from trezorlib.testing.device_handler import BackgroundDeviceHandler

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
    from _pytest.mark import Mark
    from _pytest.nodes import Node
    from _pytest.terminal import TerminalReporter

    from trezorlib._internal.emulator import Emulator
    from trezorlib.client import Session
    from trezorlib.transport import Transport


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
        _check_protocol(request, emu.client)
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


@pytest.fixture(scope="session")
def _raw_test_ctx(request: pytest.FixtureRequest) -> TrezorTestContext:
    # In case tests run in parallel, each process has its own emulator/client.
    # Requesting the emulator fixture only if relevant.
    if request.session.config.getoption("control_emulators"):
        emu_fixture = request.getfixturevalue("emulator")
        test_ctx = emu_fixture.client
    else:
        ble = request.session.config.getoption("ble")
        if not (os.environ.get("TREZOR_BLE") == "1" or ble):
            BleTransport.ENABLED = False
        # No BLE DebugLink yet, use WebUSB
        BleTransport._DEBUG_TRANSPORT = "webusb:"

        interact = os.environ.get("INTERACT") == "1"
        if not interact:
            # prevent tests from getting stuck in case there is an USB packet loss
            client_module._DEFAULT_READ_TIMEOUT = 50.0

        path = os.environ.get("TREZOR_PATH")
        try:
            if path:
                test_ctx = _test_ctx_from_path(path, interact)
            elif ble:
                test_ctx = _find_test_ctx(interact, transport=BleTransport)
            else:
                test_ctx = _find_test_ctx(interact)
        except Exception:
            request.session.shouldstop = "Failed to communicate with Trezor"
            raise

        assert not ble or isinstance(test_ctx.transport, BleTransport)

    return test_ctx


def _test_ctx_from_path(path: str | None, interact: bool) -> TrezorTestContext:
    transport = _get_transport_prefer_full(path)
    return TrezorTestContext(transport, auto_interact=not interact, force_wipe=True)


def _find_test_ctx(
    interact: bool, transport: type[Transport] | None = None
) -> TrezorTestContext:
    devices = transport.enumerate() if transport else enumerate_devices()
    for device in devices:
        try:
            return TrezorTestContext(
                device, auto_interact=not interact, force_wipe=True
            )
        except Exception as exc:
            LOG.warning("%s: %s", device, exc)

    raise RuntimeError("No debuggable device found")


class ModelsFilter:
    MODEL_SHORTCUTS = {
        "core": models.CORE_MODELS,
        "legacy": models.LEGACY_MODELS,
        "t1": {models.T1B1},
        "t2": {models.T2T1},
        "tt": {models.T2T1},
        "safe": {models.T2B1, models.T3T1, models.T3B1, models.T3W1},
        "safe3": {models.T2B1, models.T3B1},
        "safe5": {models.T3T1},
        "delizia": {models.T3T1},
        "eckhart": {models.T3W1},
    }

    def __init__(self, node: Node) -> None:
        markers = node.iter_markers("models")
        self.models = set(models.ALL_MODELS)
        for marker in markers:
            self._refine_by_marker(marker)

    def __contains__(self, model: models.TrezorModel) -> bool:
        return model in self.models

    def __bool__(self) -> bool:
        return bool(self.models)

    def _refine_by_marker(self, marker: Mark) -> None:
        """Apply the marker selector to the current models selection."""
        if marker.args:
            self.models &= self._set_from_marker_list(marker.args)
        if "skip" in marker.kwargs:
            self.models -= self._set_from_marker_list(marker.kwargs["skip"])

    @classmethod
    def _set_from_marker_list(
        cls, marker_list: str | t.Sequence[str] | t.Sequence[models.TrezorModel]
    ) -> set[models.TrezorModel]:
        """Given either a possible value of pytest.mark.models positional args,
        or a value of the `skip` kwarg, return a set of models specified by that value.
        """
        if not marker_list:
            raise ValueError("No models specified")

        if isinstance(marker_list[0], models.TrezorModel):
            # raw list of TrezorModels
            return set(marker_list)  # type: ignore [is not assignable to return type]

        if len(marker_list) == 1:
            # @pytest.mark.models("t2t1,t2b1") -> ("t2t1,t2b1",) -> "t2t1,t2b1"
            marker_list = marker_list[0]

        if isinstance(marker_list, str):
            # either a single model / shortcut, or a comma-separated text list
            # @pytest.mark.models("t2t1,t2b1") -> "t2t1,t2b1" -> ["t2t1", "t2b1"]
            marker_list = [s.strip() for s in marker_list.split(",")]

        selected_models = set()
        for marker in marker_list:
            assert isinstance(marker, str)
            if marker in cls.MODEL_SHORTCUTS:
                selected_models |= cls.MODEL_SHORTCUTS[marker]
            elif (model := models.by_internal_name(marker.upper())) is not None:
                selected_models.add(model)
            else:
                raise ValueError(f"Unknown model: {marker}")

        return selected_models


@dataclass
class SetupParams:
    uninitialized: bool = False
    mnemonic: str = " ".join(["all"] * 12)
    pin: str | None = None
    passphrase: bool | str = False
    needs_backup: bool = False
    no_backup: bool = False
    unfinished_backup: bool | None = None
    experimental: bool = False
    label: str = "test"

    @classmethod
    def from_request(cls, request: pytest.FixtureRequest) -> SetupParams:
        default_params = asdict(cls())
        marker = request.node.get_closest_marker("setup_client")
        if marker:
            default_params.update(marker.kwargs)
        if request.node.get_closest_marker("experimental"):
            default_params["experimental"] = True
        return cls(**default_params)

    @property
    def use_passphrase(self) -> bool:
        return self.passphrase is True or isinstance(self.passphrase, str)

    def passphrase_value(self) -> str | None:
        if self.uninitialized:
            return None
        if isinstance(self.passphrase, str):
            return self.passphrase
        return ""

    def configure_client(self, session: Session) -> None:
        if not self.uninitialized:
            debuglink.load_device(
                session,
                mnemonic=self.mnemonic,
                pin=self.pin,
                passphrase_protection=self.use_passphrase,
                label=self.label,
                needs_backup=self.needs_backup,
                no_backup=self.no_backup,
                unfinished_backup=self.unfinished_backup,
            )
            if self.experimental:
                apply_settings(session, experimental_features=True)


@pytest.fixture(scope="function")
def setup_params(request: pytest.FixtureRequest) -> SetupParams:
    return SetupParams.from_request(request)


@pytest.fixture(scope="function")
def _prepared_test_ctx(
    request: pytest.FixtureRequest,
    _raw_test_ctx: TrezorTestContext,
    setup_params: SetupParams,
) -> t.Generator[TrezorTestContext, None, None]:
    """TrezorTestContext fixture.

    Every test function that requires a client instance will get it from here.
    If we can't connect to a debuggable device, the test will fail.
    If 'skip_t2t1' is used and TT is connected, the test is skipped. Vice versa with T1
    and 'skip_t1b1'. Same with T2B1, T3T1.

    The client instance is wiped and preconfigured with "all all all..." mnemonic, no
    password and no pin. It is possible to customize this with the `setup_client`
    marker.

    To specify a custom mnemonic and/or custom pin and/or enable passphrase:

    @pytest.mark.setup_client(mnemonic=MY_MNEMONIC, pin="9999", passphrase=True)

    To receive a client instance that was not initialized:

    @pytest.mark.setup_client(uninitialized=True)

    To enable experimental features:

    @pytest.mark.experimental
    """
    # Early exit, if the test cannot be run:
    models_filter = ModelsFilter(request.node)
    if _raw_test_ctx.model not in models_filter:
        pytest.skip(f"Skipping test for model {_raw_test_ctx.model.internal_name}")

    if request.node.get_closest_marker("emulator") and not _raw_test_ctx.is_emulator:
        pytest.skip("Skipping emulator-only test")

    is_btc_only = messages.Capability.Bitcoin_like not in _raw_test_ctx.capabilities
    if request.node.get_closest_marker("altcoin") and is_btc_only:
        pytest.skip("Skipping altcoin test")

    if (capabilities := request.node.get_closest_marker("capabilities")) is not None:
        if missing := set(capabilities.args) - set(_raw_test_ctx.capabilities):
            pytest.skip(f"Skipping test - missing {missing}")

    # WARD -- and `display_address`, its only on-device consumer -- is registered behind the
    # same `BITCOIN_ONLY` guard in `workflow_handlers.find_message_handler`, and its message
    # types are absent from `MessageType` on such a build. A BTC-only device answers every one
    # of them with `UnexpectedMessage`, so these tests are inapplicable there rather than
    # failing.
    if request.node.get_closest_marker("ward") and is_btc_only:
        pytest.skip("Skipping WARD test on a Bitcoin-only build")

    if (
        request.node.get_closest_marker("xfail_if_no_optiga")
        and not _raw_test_ctx.has_optiga
    ):
        pytest.xfail("Optiga is not available on this device.")

    _check_protocol(request, _raw_test_ctx)
    _check_ward_transport(request, _raw_test_ctx)
    _check_ward_wm(request, _raw_test_ctx)

    sd_marker = request.node.get_closest_marker("sd_card")
    if sd_marker and not _raw_test_ctx.sd_card_present:
        raise RuntimeError(
            "This test requires SD card.\n"
            "To skip all such tests, run:\n"
            "  pytest -m 'not sd_card' <test path>"
        )

    ble_marker = request.node.get_closest_marker("ble")
    if ble_marker and isinstance(_raw_test_ctx.transport, BleTransport):
        if reason := ble_marker.kwargs.get("skip", False):
            assert isinstance(reason, str)
            pytest.skip(f"Test not supported over BLE: {reason}")

        if ble_marker.kwargs.get("wipe", False):
            pytest.skip("Wipe over BLE not implemented yet")

    fail_on_gc_leak = not request.config.getoption("warn_on_gc_leak")

    # First, make sure the device is responsive:
    _raw_test_ctx.reset_debug_features()
    try:
        _raw_test_ctx.sync_responses()
    except Exception:
        msg = "Failed to communicate with Trezor"
        LOG.exception(msg)
        request.session.shouldstop = msg
        pytest.fail(msg)

    # Use DebugLink to wipe (since THP channel requires unlocked device)
    _raw_test_ctx.wipe_device()

    # Make sure there are no GC leaks from previous tests
    # Also wait for the event loop restart after wipe
    _raw_test_ctx.debug.check_gc_info(fail_on_gc_leak)

    if sd_marker:
        should_format = sd_marker.kwargs.get("formatted", True)
        _raw_test_ctx.debug.erase_sd_card(format=should_format)

    # Re-open client for this test
    # _raw_test_ctx.reset_instance()
    session = _raw_test_ctx.get_session(passphrase=None)

    if not _raw_test_ctx.features.bootloader_mode:
        _raw_test_ctx.refresh_features()

    # Load language again, as it got erased in wipe
    if _raw_test_ctx.model is not models.T1B1:
        lang = request.session.config.getoption("lang") or "en"
        assert isinstance(lang, str)
        translations.set_language(session, lang)

    setup_params.configure_client(session)
    session.close()

    try:
        yield _raw_test_ctx
    finally:
        # Make sure there are no GC leaks from this test
        _raw_test_ctx.debug.check_gc_info(fail_on_gc_leak)


@pytest.fixture(scope="function")
def test_ctx(
    request: pytest.FixtureRequest, _prepared_test_ctx: TrezorTestContext
) -> t.Generator[TrezorTestContext, None, None]:
    _prepared_test_ctx.lock()
    with ui_tests.screen_recording(_prepared_test_ctx, request):
        yield _prepared_test_ctx


@pytest.fixture(scope="function")
def client(test_ctx: TrezorTestContext) -> t.Generator[TrezorTestContext, None, None]:
    yield test_ctx


@pytest.fixture(scope="function")
def session(
    request: pytest.FixtureRequest,
    _prepared_test_ctx: TrezorTestContext,
    setup_params: SetupParams,
) -> t.Generator[Session, None, None]:
    derive_cardano = bool(request.node.get_closest_marker("cardano"))
    if setup_params.pin:
        _prepared_test_ctx.use_pin_sequence([setup_params.pin])
    session = _prepared_test_ctx.get_session(
        derive_cardano=derive_cardano, passphrase=setup_params.passphrase_value()
    )

    if setup_params.pin:
        session.lock()
    with ui_tests.screen_recording(_prepared_test_ctx, request):
        yield session
    # Calling session.end() is not needed since the device gets wiped later anyway.


def _check_protocol(request: pytest.FixtureRequest, client: TrezorTestContext) -> None:
    protocol_marker = request.node.get_closest_marker("protocol")
    if not protocol_marker:
        return

    if client.protocol_version.value not in protocol_marker.args:
        pytest.skip(
            f"Test does not support protocol '{client.protocol_version.value}'."
        )


def _check_ward_transport(
    request: pytest.FixtureRequest, client: TrezorTestContext
) -> None:
    """Skip a test that does not apply to how this firmware serves WARD.

    The two transports are MUTUALLY EXCLUSIVE by build: a firmware serves WARD either over the
    ordinary connection or over a channel of its own, never both, and there is no runtime
    fallback. So the connect-mode request set does not exist in a service build and vice versa,
    and a test written against one of them is not a failure on the other -- it is inapplicable.

    Detected by probing for the service interface rather than by asking the device. There is no
    feature flag for this and deliberately so: a host that has to be told which transport to use
    is a host that can be lied to about it.
    """
    marker = request.node.get_closest_marker("ward_transport")
    if not marker:
        return

    from .ward_service import ward_service_transport

    service = ward_service_transport(client)
    if service is None:
        actual = "connect"
        applicable = {"connect"}
    else:
        # TWO NAMES FOR A SERVICE BUILD, because "service" stopped implying a transport. The
        # service interface speaks codec v1 on every build by default and THP only behind
        # `USE_WARD_SERVICE_THP`, so a test about BINDING or SYNCING wants either ("service")
        # while a test about channel displacement or the daemon pin wants one of them by name.
        actual = f"service-{service}"
        applicable = {"service", actual}

    if not applicable.intersection(marker.args):
        pytest.skip(f"Test does not apply to a '{actual}' WARD build.")


_WARD_BUILD: str | None = None  # with / without / absent


def _check_ward_wm(request: pytest.FixtureRequest, client: TrezorTestContext) -> None:
    """Skip a WARD test that does not apply to whether this firmware has a WARD Manager.

    `ward_wm("with")`, `ward_wm("without")`, or both. A WARD test without the marker needs a WM:
    the MVP build (`--ward-without-wm`) refuses every WM route, so the rest of the suite is
    inapplicable there rather than failing. A firmware built without WARD (no `--ward`, as the
    rest of CI builds it) does not know the messages at all: every WARD test is skipped there.

    Probed by `WardSetPersistWithoutWm` on a seedless session, which a firmware without WARD
    answers as an unknown message, the MVP build refuses for being one before anything else, and a
    WM build refuses for wanting a seed: no state changes.
    """
    if not request.node.get_closest_marker("ward"):
        return
    marker = request.node.get_closest_marker("ward_wm")
    wanted = set(marker.args) if marker else {"with"}

    global _WARD_BUILD
    if _WARD_BUILD is None:
        from trezorlib import exceptions as trezor_exceptions

        try:
            client.get_seedless_session().call(
                messages.WardSetPersistWithoutWm(allow=False), expect=messages.Success
            )
            _WARD_BUILD = "with"
        except trezor_exceptions.TrezorFailure as e:
            if e.code == messages.FailureType.UnexpectedMessage:
                _WARD_BUILD = "absent"
            elif "no WARD Manager" in (e.message or ""):
                _WARD_BUILD = "without"
            else:
                _WARD_BUILD = "with"

    if _WARD_BUILD == "absent":
        pytest.skip("Firmware built without WARD.")
    if _WARD_BUILD not in wanted:
        pytest.skip(f"Test does not apply to a WARD build {_WARD_BUILD} a WM.")


def _is_main_runner(session_or_request: pytest.Session | pytest.FixtureRequest) -> bool:
    """Return True if the current process is the main test runner.

    In case tests are run in parallel, the main runner is the xdist controller.
    We cannot use `is_xdist_controller` directly because it is False when xdist is
    not used.
    """
    return xdist.get_xdist_worker_id(session_or_request) == "master"


def pytest_sessionstart(session: pytest.Session) -> None:
    if session.config.getoption("ui"):
        ui_tests.setup(main_runner=_is_main_runner(session))


def pytest_sessionfinish(session: pytest.Session, exitstatus: pytest.ExitCode) -> None:
    test_ui = session.config.getoption("ui")
    if test_ui and _is_main_runner(session):
        session.exitstatus = ui_tests.sessionfinish(
            exitstatus,
            test_ui,
            bool(session.config.getoption("ui_check_missing")),
            bool(session.config.getoption("do_master_diff")),
        )


def pytest_terminal_summary(
    terminalreporter: TerminalReporter, exitstatus: pytest.ExitCode, config: Config
) -> None:
    println = terminalreporter.write_line
    println("")

    ui_option = config.getoption("ui")
    if ui_option:
        ui_tests.terminal_summary(
            terminalreporter.write_line,
            ui_option,
            bool(config.getoption("ui_check_missing")),
            exitstatus,
        )


def pytest_addoption(parser: Parser) -> None:
    parser.addoption(
        "--ui",
        action="store",
        choices=["test", "record"],
        help="Enable UI integration tests: 'record' or 'test'",
    )
    parser.addoption(
        "--ui-check-missing",
        action="store_true",
        default=False,
        help="Check UI fixtures are containing the appropriate test cases (fails on `test`,"
        "deletes old ones on `record`).",
    )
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
        "--do-master-diff",
        action="store_true",
        default=False,
        help="Generating a master-diff report. "
        "This shows all unique differing screens compared to master.",
    )
    parser.addoption(
        "--lang",
        action="store",
        choices=translations.LANGUAGES,
        help="Run tests with a specified language: 'en' is the default",
    )
    parser.addoption(
        "--verbose-log-file",
        action="store",
        default=None,
        help="File path for verbose logging",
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
    # register known markers
    config.addinivalue_line(
        "markers",
        'models("core", "t1b1", ..., skip=[...], reason="..."): select which models or families to run the test on',
    )
    config.addinivalue_line(
        "markers", "experimental: enable experimental features on Trezor"
    )
    config.addinivalue_line(
        "markers",
        'setup_client(mnemonic="all all all...", pin=None, passphrase=False, uninitialized=False): configure the client instance',
    )
    with open(os.path.join(os.path.dirname(__file__), "REGISTERED_MARKERS")) as f:
        for line in f:
            config.addinivalue_line("markers", line.strip())

    # enable debug if `-v` flag is passed (use multiple times for higher verbosity)
    verbosity = config.getoption("verbose")
    if verbosity:
        log.enable_debug_output(verbosity)
        handler = logging.StreamHandler()

        verbose_log_file = config.getoption("verbose_log_file")
        if verbose_log_file:
            handler = logging.FileHandler(verbose_log_file)
            log.enable_debug_output(verbosity, handler)

        # enable logging for test cases and fixtures
        logger = logging.getLogger(__name__.rsplit(".", 1)[0])
        handler.setFormatter(log.PrettyProtobufFormatter())
        logger.setLevel(logging.DEBUG)
        logger.addHandler(handler)

    idval_orig = IdMaker._idval_from_value

    def idval_from_value(self: IdMaker, val: object) -> str | None:
        if isinstance(val, IntEnum):
            return f"{type(val).__name__}.{val.name}"
        return idval_orig(self, val)

    IdMaker._idval_from_value = idval_from_value


def pytest_runtest_setup(item: pytest.Item) -> None:
    """Called for each test item (class, individual tests).

    Ensures that altcoin tests are skipped, and that no test is skipped for all models.
    """
    models_filter = ModelsFilter(item)
    if not models_filter:
        raise RuntimeError("Don't skip tests for all trezor models!")


@pytest.hookimpl(tryfirst=True, hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call) -> t.Generator:
    # Make test results available in fixtures.
    # See https://docs.pytest.org/en/latest/example/simple.html#making-test-result-information-available-in-fixtures
    # The device_handler fixture uses this as 'request.node.rep_call.passed' attribute,
    # in order to raise error only if the test passed.
    outcome = yield
    rep = outcome.get_result()  # type: ignore [Cannot access attribute]
    setattr(item, f"rep_{rep.when}", rep)


@pytest.hookimpl(tryfirst=True)
def pytest_report_teststatus(
    report: TestReport, config: Config
) -> tuple[str, str, tuple[str, dict[str, bool]]] | None:
    if report.passed:
        for prop, _ in report.user_properties:
            if prop == "ui_failed":
                return "ui_failed", "U", ("UI-FAILED", {"red": True})
            if prop == "ui_missing":
                return "ui_missing", "M", ("UI-MISSING", {"yellow": True})
    # else use default handling
    return None


@pytest.fixture
def device_handler(
    client: TrezorTestContext, request: pytest.FixtureRequest
) -> t.Generator:
    device_handler = BackgroundDeviceHandler(client)
    yield device_handler

    # get call test result
    test_res = ui_tests.common.get_last_call_test_result(request)

    if test_res is None:
        return

    # if test finished, make sure all background tasks are done
    finalized_ok = device_handler.check_finalize()
    if test_res and not finalized_ok:
        raise RuntimeError("Test did not check result of background task")


BACKUP_METHODS = [
    pytest.param(arg, id=arg.name)
    for arg in [
        messages.BackupMethod.Display,
        messages.BackupMethod.K1N1,
    ]
]


@pytest.fixture(scope="session", params=BACKUP_METHODS)
def backup_method(request, _raw_test_ctx: TrezorTestContext) -> messages.BackupMethod:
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
