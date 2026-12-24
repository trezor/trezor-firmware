import utime
from micropython import const
from typing import TYPE_CHECKING

import trezornfc as nfc
from trezor import TR, io, log, loop, utils
from trezor.ui import Layout, ProgressLayout

from .crypto import get_trezor_static_key_pair

if TYPE_CHECKING:
    from buffer_types import AnyBytes
    from collections.abc import Callable, Iterator
    from typing import Any

    from trezor.ui.layouts.menu import Menu
    from trezorui_api import LayoutContext, UiResult
    from typing_extensions import Self


COMMAND_INTERNAL_ERROR = const(0xF104)
CONTINUE_IN_APP_MS = const(1500)


class CardSlipped(Exception):
    """The card left the field during the exchange ("Tag disconnected",
    "Driver error", ...)."""


# TODO: not a final encoding
def _encode_share(val: str, length: int = 256) -> bytes:
    blob = val.encode("utf-8")
    size = len(blob)
    if size > length:
        raise ValueError("Share too long")
    return blob + (b"\x00" * (length - size))


def _decode_share(val: bytes) -> str:
    return val.rstrip(b"\x00").decode("utf-8")


class _Progress:
    """Progress layout shown during a K1N1 exchange, deallocated on exit.

    The card does not report progress, so it is estimated from the expected
    duration of the exchange."""

    def __init__(self, title: str, duration_ms: int) -> None:
        self.title = title
        self.duration_ms = duration_ms
        self.layout: ProgressLayout | None = None
        self.task: loop.spawn | None = None

    def __enter__(self) -> None:
        from trezor.ui.layouts.progress import progress

        self.layout = progress(title=self.title, description=TR.k1n1__wait)
        self.layout.start()
        self.task = loop.spawn(self._report(self.layout, utime.ticks_ms()))

    def __exit__(self, exc_type: Any, exc_val: Any, tb: Any) -> None:
        assert self.layout is not None and self.task is not None
        self.task.close()
        self.layout.stop()
        self.layout.layout.__exit__(exc_type, exc_val, tb)
        self.layout = None
        self.task = None

    async def _report(self, layout: ProgressLayout, started: int) -> None:
        s = loop.sleep(40)
        while True:
            await s
            elapsed = utime.ticks_diff(utime.ticks_ms(), started)
            value = elapsed * 1000 // self.duration_ms
            layout.report(min(value, 1000), TR.k1n1__wait)
            if value >= 1000:
                break


class K1N1Context:
    def __enter__(self) -> Self:
        self._uid: bytes | None = None
        self.pin: str | None = None
        self.secure_channel = False
        self.conn: nfc.TagConnection | None = None
        log.debug(__name__, "K1N1 exchange start")
        nfc.start_discovery()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, tb: Any) -> None:
        log.debug(__name__, "K1N1 exchange done")
        nfc.stop_discovery()
        if self.conn is not None:
            self.conn.__del__()
            self.conn = None
        self._uid = None
        self.pin = None

        if exc_type is None:
            io.haptic.haptic_play(nfc.HAPTIC_SUCCESS)

    async def _wait_for_event(self, awaited_event: int) -> None:
        nfc = loop.wait(io.NFC_EVENT)
        while True:
            event = await nfc
            if __debug__:
                log.debug(__name__, "NFC event: %s", event)
            if event == awaited_event:
                return

    async def _ensure_secure_channel(self) -> None:
        assert self.conn is not None
        if self.secure_channel:
            return

        def verify_cert(static_public_key: AnyBytes, cert: AnyBytes) -> bool:
            log.warning(__name__, "K1N1 certificate verification not implemented.")
            if __debug__:
                log.info(
                    __name__, "Card key: %s", utils.hexlify_if_bytes(static_public_key)
                )
                log.info(__name__, "Card cert: %s", utils.hexlify_if_bytes(cert))
            return True

        static_private_key, static_public_key = get_trezor_static_key_pair()
        while not self.conn.setup(
            static_private_key, static_public_key, self.pin, verify_cert
        ):
            await self._wait_for_event(io.NFC_TRANSCEIVE_DONE)
        self.secure_channel = True

    async def _command(
        self,
        ins: int,
        data: AnyBytes | None,
    ) -> bytes | None:
        assert self.conn is not None
        try:
            self.conn.send_command(ins, data)
            await self._wait_for_event(io.NFC_TRANSCEIVE_DONE)
            return self.conn.recv_response()
        except (EOFError, OSError) as e:
            log.error(__name__, f"Operation {ins} retryable failure")
            log.exception(__name__, e)
            raise CardSlipped

    async def connect(self, skip_uid: bytes | None = None) -> bytes:
        """Wait for K1N1 connection notification.

        A card with `skip_uid` (one just rejected as used or corrupted) is ignored
        until it is taken away, so it is not read again and again."""
        while True:
            if not nfc.is_connected():  # do not hang if we missed the event
                await self._wait_for_event(io.NFC_CONNECTED)
            self._uid = None
            if self.conn is not None:
                self.conn.__del__()
            self.conn = nfc.connect()
            log.debug(
                __name__, "Connected to %s", utils.hexlify_if_bytes(self.conn.uid())
            )
            uid = await self.uid()
            if skip_uid is None or uid != skip_uid:
                return uid
            log.debug(__name__, "Same card still connected, waiting for another")
            if nfc.is_connected():  # do not hang if we missed the event
                await self._wait_for_event(io.NFC_DISCONNECTED)

    async def read_share(self) -> str | None:
        await self._ensure_secure_channel()
        try:
            val = await self._command(nfc.READ_SEED, data=None)
            if val is not None:
                return _decode_share(val)
            return None
        except nfc.NfcCommandFailed as e:
            # APIv2 returns CommandInternalError if there's no seed
            if e.args[0] == COMMAND_INTERNAL_ERROR:
                return None
            raise

    async def write_share(self, value: str) -> None:
        await self._ensure_secure_channel()
        blob = _encode_share(value)
        await self._command(nfc.WRITE_SEED, data=blob)

    async def uid(self) -> bytes:
        """Read card UID as bytes."""
        if self._uid:
            return self._uid

        val = await self._command(nfc.GET_UID, data=None)
        if val is None or len(val) == 0:
            raise ValueError("Card has no UID")
        self._uid = val
        return val

    async def confirm_connect(
        self,
        *,
        title: str,
        description: str,
        br_name: str | None,
        cancel_confirm: (Callable[[], LayoutContext[UiResult]] | None) = None,
        warning: bool = False,
        highlight: bool = False,
        menu: "Menu | None" = None,
        pin: str | None = "",
        skip_uid: bytes | None = None,
    ) -> bytes:
        """Show a layout waiting for K1N1 connection, allowing cancellation.

        If `cancel_confirm` is given, "Cancel" in the menu shows that layout
        first and only cancels when it is confirmed.  A custom `menu` is for the recovery
        screens."""

        from trezor.ui.layouts.menu import Menu, cancel_leaf, confirm_with_menu
        from trezorui_api import show_nfc_tap

        self.pin = pin
        self_ctx: K1N1Context = self

        class _Connect(Layout):
            def create_tasks(self) -> Iterator[loop.Task[None]]:
                from trezor.ui import Shutdown
                from trezorui_api import CONFIRMED

                async def _task() -> None:
                    # blocks until K1N1 is connected.
                    await self_ctx.connect(skip_uid)
                    try:
                        # emitting a message raises Shutdown exception
                        self._emit_message(CONFIRMED)
                    except Shutdown:
                        pass

                yield from super().create_tasks()
                yield _task()

        with show_nfc_tap(
            title=title,
            description=description,
            warning=warning,
            highlight=highlight,
        ) as main:
            await confirm_with_menu(
                main,
                menu or Menu([cancel_leaf(TR.buttons__cancel, confirm=cancel_confirm)]),
                br_name=br_name,
                layout_type=_Connect,
            )

        io.haptic.haptic_play(nfc.HAPTIC_FOUND)
        return await self.uid()

    def show_progress(
        self, title: str, handshake: bool = True, n_ops: int = 1
    ) -> _Progress:
        """Context manager showing progress while the exchange runs."""
        # upper bound estimate of the duration of N operations in ms
        duration_ms = int(handshake) * 1800 + (n_ops * 130)
        return _Progress(title, duration_ms)


ctx = K1N1Context()
