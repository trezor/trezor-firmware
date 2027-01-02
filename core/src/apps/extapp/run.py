from micropython import const
from typing import TYPE_CHECKING

import ustruct  # pyright: ignore[reportMissingImports]
from storage import cache_common as cc
from trezor import TR, app, io, loop
from trezor.enums import MessageType
from trezor.messages import ExtAppMessage
from trezor.ui import Shutdown as ui_shutdown
from trezor.ui.layouts import error_popup, interact_simple
from trezor.wire import context
from trezor.wire.errors import AppError, DataError, Error

from apps.common import paths

from . import crypto, progress, ui, wire
from .session import (
    IPC_TIMEOUT_MS,
    LIFECYCLE_ABORT,
    SERVICE_CRYPTO,
    SERVICE_LIFECYCLE,
    SERVICE_PROGRESS,
    SERVICE_UI,
    SERVICE_WIRE,
    SERVICE_WIRE_ERROR,
    Session,
    describe,
)

if __debug__:
    from trezor import log

if TYPE_CHECKING:
    from collections.abc import Container
    from trezorio import IpcMessage
    from typing import Any

    from trezor.messages import ExtAppResponse

# Limits of the path patterns in an app's manifest:
# - at least 3 components, all 3 hardened, and no trailing wildcard
# - the first two allow at most 10 values each, the third an account range
_PATTERN_MIN_LENGTH = const(3)
_PREFIX_MAX_VALUES = const(10)
_ACCOUNT_MAX_VALUES = const(101)  # `account` in `PathSchema`, 0-100

_HARDENED = const(0x8000_0000)

# Coins and key spaces that no app may use, whatever its manifest says
_BLACKLISTED_SLIP44 = (0, 60)  # Bitcoin, Ethereum
_BLACKLISTED_PREFIXES = (
    (3 | _HARDENED,),  # GreenAddress
    (44 | _HARDENED, 0 | _HARDENED),
    (44 | _HARDENED, 60 | _HARDENED),
    (45 | _HARDENED,),
    (48 | _HARDENED, 0 | _HARDENED),
    (49 | _HARDENED, 0 | _HARDENED),
    (84 | _HARDENED, 0 | _HARDENED),
    (86 | _HARDENED, 0 | _HARDENED),
    (10025 | _HARDENED,),
)

# how long the error screen stays up before the app's failure is reported
_ERROR_POPUP_TIMEOUT_MS = const(2000)

# how long a stopped app has to exit on its own
_STOP_TIMEOUT_MS = const(250)

_IPC_EVENT = io.IPC2_EVENT | io.POLL_READ
_APP_EXIT_EVENT = io.APP_ARENA_EVENT | io.POLL_READ


async def run(request: ExtAppMessage) -> ExtAppResponse | None:
    """Restart the app, forward `request` to it and serve it until it exits or
    has to stop. Returns the final response of an app that exited after sending
    it, the other responses go straight to the host."""
    session = await _start_app(request)
    response = None
    try:
        try:
            response = await _serve(session, request)
        except (GeneratorExit, loop.TaskClosed):
            # a closed workflow can't wait for the app anymore
            session.stop()
            raise
        finally:
            try:
                await _stop_app(session)
            except (GeneratorExit, loop.TaskClosed):
                # closed while waiting for the app to exit
                session.stop()
                raise
            finally:
                # the app is gone, its unread messages would outlive it
                _ipc_cleanup()
        if not session.response_sent:
            session.die("App exited without a response")
        return response
    except Exception as e:
        if session.dead:
            await _show_error(session, e)
        raise


async def _show_error(session: Session, exception: Exception) -> None:
    """Briefly show why the app was stopped."""
    try:
        session.progress = None
        session.progress_state = None
        # passed as a parameter so braces in the message aren't format fields
        with error_popup(
            TR.words__error,
            "{}",
            description_param=describe(exception),
            timeout_ms=_ERROR_POPUP_TIMEOUT_MS,
        ) as popup:
            await interact_simple(popup)
    except Exception as e:
        # never let the screen hide the app's real failure
        if __debug__:
            log.error(__name__, f"Failed to show error screen: {describe(e)}")


async def _start_app(request: ExtAppMessage) -> Session:
    """Check that `request` targets the loaded app, then start it anew."""
    if request.message_id > 0xFFFF:
        raise DataError("Invalid message ID")

    instance_ids = context.cache_get(cc.APP_EXTAPP_IDS)
    if instance_ids is None:
        raise DataError("Invalid instance ID")
    image_handle, instance_id = ustruct.unpack("<II", instance_ids)
    if instance_id != request.instance_id:
        raise DataError("Invalid instance ID")

    image = app.image_by_handle(image_handle)
    image.stop()
    _ipc_cleanup()

    curves: list[str] = list(image.allowed_curves())
    patterns: list[str] = list(image.allowed_paths())
    if __debug__:
        log.debug(__name__, f"Allowed curves: {curves}, patterns: {patterns}")
    # the manifest's SLIP-44 ID fills the patterns' `coin_type`; a hardened one
    # would also harden an unhardened `coin_type`
    slip44 = image.slip44()
    if slip44 & paths.HARDENED:
        if __debug__:
            log.error(__name__, f"SLIP-44 ID {slip44} is hardened")
        raise DataError("Invalid app manifest")
    # an app with a manifest that isn't allowed doesn't start
    if slip44 in _BLACKLISTED_SLIP44:
        if __debug__:
            log.error(__name__, f"SLIP-44 ID {slip44} blacklisted")
        raise DataError("Invalid app manifest")
    schemas = _parse_schemas(patterns, slip44)

    try:
        image.run()
        if not image.is_running():
            raise RuntimeError("App exited during startup")
        return Session(image, instance_id, curves, schemas)
    except Exception as e:
        # no session yet, so `run()`'s cleanup doesn't cover this
        if __debug__:
            log.error(__name__, f"App failed to start: {describe(e)}")
        image.stop()
        _ipc_cleanup()
        raise AppError()


def _component_values(component: Container[int]) -> tuple[int, bool]:
    """How many values a schema component allows, and whether all of them are
    hardened."""
    if isinstance(component, paths.Interval):
        low, high = component.min, component.max
        return max(high - low + 1, 0), bool(low & high & paths.HARDENED)
    if isinstance(component, (tuple, set)):
        return len(component), all(value & paths.HARDENED for value in component)
    raise ValueError("Unsupported path component")


def _check_schema(schema: paths.PathSchema) -> None:
    """Raise unless `schema` keeps the app within its own key space, see the
    limits above."""
    components = schema.schema
    if len(components) < _PATTERN_MIN_LENGTH:
        raise ValueError("Path pattern too short")
    if schema.trailing_components:
        raise ValueError("Path pattern ends with a wildcard")
    for i in range(_PATTERN_MIN_LENGTH):
        count, hardened = _component_values(components[i])
        max_count = _PREFIX_MAX_VALUES if i < 2 else _ACCOUNT_MAX_VALUES
        if not hardened:
            raise ValueError("Path pattern prefix not hardened")
        if not 0 < count <= max_count:
            raise ValueError("Path pattern prefix too broad")


def _matches_prefix(schema: paths.PathSchema, prefix: tuple[int, ...]) -> bool:
    """Whether `schema` allows a path starting with `prefix`. Exact for any
    component: a constant, a range or a set."""
    components = schema.schema
    for i, value in enumerate(prefix):
        if i < len(components):
            allowed = components[i]
        else:
            allowed = schema.trailing_components
        if value not in allowed:
            return False
    return True


def _check_blacklist(schema: paths.PathSchema) -> None:
    """Raise if `schema` allows a path in a blacklisted key space."""
    for prefix in _BLACKLISTED_PREFIXES:
        if _matches_prefix(schema, prefix):
            raise ValueError("Path pattern blacklisted")


def _parse_schemas(patterns: list[str], slip44: int) -> list[paths.PathSchema]:
    """Schemas of the app's path patterns, `coin_type` being `slip44`; raises
    `DataError` if any of them is invalid or not allowed."""
    schemas = []
    for pattern in patterns:
        try:
            schema = paths.PathSchema.parse(pattern, slip44)
            _check_schema(schema)
            _check_blacklist(schema)
        except Exception as e:
            if __debug__:
                log.error(__name__, f"Path pattern {pattern}: {describe(e)}")
            raise DataError("Invalid app manifest")
        schemas.append(schema)
    # allocate the schemas in a contiguous block of memory
    return [s.copy() for s in schemas]


async def _poll_message() -> IpcMessage | None:
    """A message already queued from the app, or `None`; does not block."""
    try:
        return await loop.wait(_IPC_EVENT, timeout_ms=0)
    except loop.Timeout:
        return None


def _ipc_cleanup() -> None:
    """Core's queue outlives the app, so a killed app can leave messages in it.
    Doesn't block or await, so it also works in a closed workflow."""
    msg_entry: list[Any] = [0, 0]
    while io.poll((_IPC_EVENT,), msg_entry, 0):
        pass


async def _stop_app(session: Session) -> None:
    """Have the app exit on its own, or kill it. The app must be gone once
    this returns."""
    if session.stopped:
        return

    image = session.image
    if image.is_running():
        try:
            session.send(SERVICE_LIFECYCLE, LIFECYCLE_ABORT, b"", die_on_error=False)
        except Exception:
            pass  # the timeout below takes care of it
        try:
            await loop.wait(_APP_EXIT_EVENT, timeout_ms=_STOP_TIMEOUT_MS)
        except loop.Timeout:
            session.die("App did not stop")
        if image.is_running():
            session.die("App still running after its exit event")  # can't happen

    if not image.exited_normally():
        session.die("App crashed")


async def _next_message(session: Session) -> IpcMessage | None:
    """Next message from the app, or `None` once the app has exited and
    everything it sent is handled. The host's messages are passed to the app."""
    while True:
        if not session.image.is_running():
            # the app's last messages outlive it
            return await _poll_message()

        msg: Any
        app_exit = loop.wait(_APP_EXIT_EVENT)
        if session.response_sent:
            # the app has answered, it's up to the host now
            host = context.get_context().read(
                (MessageType.ExtAppMessage,), ExtAppMessage
            )
            msg = await loop.race(loop.wait(_IPC_EVENT), app_exit, host)
        else:
            app_message = loop.wait(_IPC_EVENT, timeout_ms=IPC_TIMEOUT_MS)
            msg = await loop.race(app_message, app_exit)

        if msg is None:
            continue
        if not ExtAppMessage.is_type_of(msg):
            return msg
        wire.handle_host_message(session, msg)


async def _serve(session: Session, request: ExtAppMessage) -> ExtAppResponse | None:
    # `image.run()` only returns once the app waits for messages, so its
    # inbox is there
    session.send(SERVICE_WIRE, request.message_id, request.data)

    # last service the app called, to tell where it stopped
    last_service = SERVICE_WIRE
    while True:
        try:
            msg = await _next_message(session)
        except loop.Timeout:
            session.die(
                "No message from app within %d ms after service %d",
                IPC_TIMEOUT_MS,
                last_service,
            )

        if msg is None:
            return None

        service = msg.service
        last_service = service
        try:
            if service == SERVICE_WIRE:
                if not session.image.is_running():
                    # like any workflow result, the app's last message is sent
                    # once the workflow has ended and the homescreen is back
                    return wire.final_response(session, msg)
                await wire.handle(session, msg)
            elif service == SERVICE_WIRE_ERROR:
                wire.handle_error(session, msg)
            elif service == SERVICE_UI:
                await ui.handle(session, msg)
            elif service == SERVICE_PROGRESS:
                progress.handle(session, msg)
            elif service == SERVICE_CRYPTO:
                await crypto.handle(session, msg)
            else:
                session.die(
                    "Unknown IPC service %d (message %d)", service, msg.message_id
                )
        except (
            Error,
            MemoryError,
            loop.TaskClosed,
            ui_shutdown,
            context.UnexpectedMessageException,
        ):
            # failures with their own code and message, and workflow control flow
            raise
        except Exception as e:
            # stop the app, it may still be waiting for Core's answer
            session.die(
                "Service %d (message %d) failed: %s: %s",
                service,
                msg.message_id,
                e.__class__.__name__,
                e,
            )
