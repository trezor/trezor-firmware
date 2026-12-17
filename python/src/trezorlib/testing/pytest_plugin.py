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

"""Shared pytest fixtures and hooks for Trezor device tests."""

from __future__ import annotations

import logging
import os
import typing as t
from dataclasses import asdict, dataclass
from enum import IntEnum
from types import ModuleType

import pytest
import xdist
from _pytest.python import IdMaker
from _pytest.reports import TestReport

from .. import client as client_module
from .. import debuglink, log, messages, models
from ..debuglink import TrezorTestContext
from ..device import apply_settings
from ..transport import _get_transport_prefer_full, enumerate_devices
from ..transport.ble import BleTransport
from . import translations
from .device_handler import BackgroundDeviceHandler

if t.TYPE_CHECKING:
    from _pytest.config import Config, PytestPluginManager
    from _pytest.config.argparsing import Parser
    from _pytest.mark import Mark
    from _pytest.nodes import Node
    from _pytest.terminal import TerminalReporter

    from ..client import Session
    from ..transport import Transport

LOG = logging.getLogger(__name__)


class UiTests(t.Protocol):
    """The surface of a test suite's `ui_tests` module."""

    def setup(self, main_runner: bool) -> None: ...

    def screen_recording(
        self,
        client: TrezorTestContext,
        request: pytest.FixtureRequest,
        client_callback: t.Callable[[], TrezorTestContext] | None = None,
    ) -> t.ContextManager[None]: ...

    def sessionfinish(
        self,
        exitstatus: pytest.ExitCode,
        test_ui: str,
        check_missing: bool,
        do_master_diff: bool,
    ) -> pytest.ExitCode: ...

    def terminal_summary(
        self,
        println: t.Callable[[str], None],
        ui_option: str,
        check_missing: bool,
        exitstatus: pytest.ExitCode,
    ) -> None: ...


class TrezorPytestHooks:
    @pytest.hookspec(firstresult=True)
    def pytest_trezor_ui(self, config: Config) -> ModuleType:
        """Return the `ui_tests` module for the current test suite."""
        raise NotImplementedError

    @pytest.hookspec
    def pytest_trezor_test_setup(
        self, request: pytest.FixtureRequest, test_ctx: TrezorTestContext
    ) -> None:
        """Apply suite-specific skips or preconditions before wiping the device."""
        raise NotImplementedError

    @pytest.hookspec
    def pytest_trezor_test_teardown(
        self, request: pytest.FixtureRequest, test_ctx: TrezorTestContext
    ) -> None:
        """Apply suite-specific checks after a test has finished."""
        raise NotImplementedError


def pytest_addhooks(pluginmanager: PytestPluginManager) -> None:
    pluginmanager.add_hookspecs(TrezorPytestHooks)


def check_protocol(request: pytest.FixtureRequest, test_ctx: TrezorTestContext) -> None:
    protocol_marker = request.node.get_closest_marker("protocol")
    if not protocol_marker:
        return

    if test_ctx.protocol_version.value not in protocol_marker.args:
        pytest.skip(
            f"Test does not support protocol '{test_ctx.protocol_version.value}'."
        )


def _get_ui(config: Config) -> UiTests:
    ui = config.hook.pytest_trezor_ui(config=config)
    if ui is None:
        raise RuntimeError(
            "No ui_tests module registered; implement pytest_trezor_ui in conftest.py"
        )
    return t.cast(UiTests, ui)


def _get_last_call_test_result(request: pytest.FixtureRequest) -> bool | None:
    if not hasattr(request.node, "rep_call"):
        return None
    return t.cast(bool, request.node.rep_call.passed)  # type: ignore[attr-defined]


@pytest.fixture(scope="session")
def _raw_test_ctx(request: pytest.FixtureRequest) -> TrezorTestContext:
    # In case tests run in parallel, each process has its own emulator/client.
    # Requesting the emulator fixture only if relevant.
    if request.session.config.getoption("control_emulators", False):
        emu_fixture = request.getfixturevalue("emulator")
        test_ctx = emu_fixture.client
    else:
        ble = request.session.config.getoption("ble", False)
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
            return set(t.cast(t.Sequence[models.TrezorModel], marker_list))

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


def _maybe_fail_on_gc_leak(
    request: pytest.FixtureRequest, test_ctx: TrezorTestContext
) -> None:
    fail_on_gc_leak = not request.config.getoption("warn_on_gc_leak")
    # Make sure there are no GC leaks from previous tests
    # Also wait for the event loop restart after wipe
    test_ctx.debug.check_gc_info(fail_on_gc_leak)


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

    check_protocol(request, _raw_test_ctx)

    # First, make sure the device is responsive:
    _raw_test_ctx.reset_debug_features()
    try:
        _raw_test_ctx.sync_responses()
    except Exception:
        msg = "Failed to communicate with Trezor"
        LOG.exception(msg)
        request.session.shouldstop = msg
        pytest.fail(msg)

    request.config.hook.pytest_trezor_test_setup(
        request=request, test_ctx=_raw_test_ctx
    )

    # Use DebugLink to wipe (since THP channel requires unlocked device)
    _raw_test_ctx.wipe_device()
    _maybe_fail_on_gc_leak(request, _raw_test_ctx)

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
        _maybe_fail_on_gc_leak(request, _raw_test_ctx)


@pytest.fixture(scope="function")
def test_ctx(
    request: pytest.FixtureRequest, _prepared_test_ctx: TrezorTestContext
) -> t.Generator[TrezorTestContext, None, None]:
    _prepared_test_ctx.lock()
    ui = _get_ui(request.config)
    with ui.screen_recording(_prepared_test_ctx, request):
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
    ui = _get_ui(request.config)
    with ui.screen_recording(_prepared_test_ctx, request):
        yield session
    # Calling session.end() is not needed since the device gets wiped later anyway.


def _is_main_runner(session_or_request: pytest.Session | pytest.FixtureRequest) -> bool:
    """Return True if the current process is the main test runner.

    In case tests are run in parallel, the main runner is the xdist controller.
    We cannot use `is_xdist_controller` directly because it is False when xdist is
    not used.
    """
    return xdist.get_xdist_worker_id(session_or_request) == "master"


def pytest_sessionstart(session: pytest.Session) -> None:
    if session.config.getoption("ui"):
        _get_ui(session.config).setup(main_runner=_is_main_runner(session))


def pytest_sessionfinish(session: pytest.Session, exitstatus: pytest.ExitCode) -> None:
    test_ui = session.config.getoption("ui")
    if test_ui and _is_main_runner(session):
        session.exitstatus = _get_ui(session.config).sessionfinish(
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
        _get_ui(config).terminal_summary(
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


def pytest_configure(config: Config) -> None:
    """Register shared markers, configure pytest ID formatting, set up logging verbosity."""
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

    idval_orig = IdMaker._idval_from_value

    def idval_from_value(self: IdMaker, val: object) -> str | None:
        if isinstance(val, IntEnum):
            return f"{type(val).__name__}.{val.name}"
        return idval_orig(self, val)

    IdMaker._idval_from_value = idval_from_value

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


def pytest_runtest_setup(item: pytest.Item) -> None:
    """Called for each test item (class, individual tests).

    Ensures that altcoin tests are skipped, and that no test is skipped for all models.
    """
    models_filter = ModelsFilter(item)
    if not models_filter:
        raise RuntimeError("Don't skip tests for all trezor models!")


@pytest.hookimpl(tryfirst=True, hookwrapper=True)
def pytest_runtest_makereport(
    item: pytest.Item, call: t.Any
) -> t.Generator[t.Any, None, None]:
    # Make test results available in fixtures.
    # See https://docs.pytest.org/en/latest/example/simple.html#making-test-result-information-available-in-fixtures
    # The device_handler fixture uses this as 'request.node.rep_call.passed' attribute,
    # in order to raise error only if the test passed.
    outcome = yield
    rep = outcome.get_result()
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
) -> t.Generator[BackgroundDeviceHandler, None, None]:
    device_handler = BackgroundDeviceHandler(client)
    yield device_handler

    # get call test result
    test_res = _get_last_call_test_result(request)

    if test_res is None:
        return

    # if test finished, make sure all background tasks are done
    finalized_ok = device_handler.check_finalize()
    if test_res and not finalized_ok:
        raise RuntimeError("Test did not check result of background task")
