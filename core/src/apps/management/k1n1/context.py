from micropython import const
from typing import TYPE_CHECKING

import trezornfc as nfc
from trezor import io, log, loop, utils
from trezor.ui import Layout

from .crypto import get_trezor_static_key_pair

if TYPE_CHECKING:
    from buffer_types import AnyBytes
    from collections.abc import Callable, Iterator
    from typing import Any

    from typing_extensions import Self

    ProgressCallback = Callable[[], None]


COMMAND_INTERNAL_ERROR = const(0xF104)


# TODO: not a final encoding
def _encode_share(val: AnyBytes, length: int = 256) -> bytes:
    size = len(val)
    if size > length:
        raise ValueError("Share too long")
    return bytes(val) + (b"\x00" * (length - size))


def _decode_share(val: bytes) -> bytes:
    return val.rstrip(b"\x00")


class K1N1Context:
    def __enter__(self) -> Self:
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
        self.pin = None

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
        self.conn.send_command(ins, data)
        await self._wait_for_event(io.NFC_TRANSCEIVE_DONE)
        return self.conn.recv_response()

    async def connect(self) -> None:
        """Wait for K1N1 connection notification."""
        if not nfc.is_connected():  # do not hang if we missed the event
            await self._wait_for_event(io.NFC_CONNECTED)
        self.conn = nfc.connect()
        log.debug(__name__, "Connected to %s", utils.hexlify_if_bytes(self.conn.uid()))

    async def read_share(self) -> bytes | None:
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

    async def write_share(self, value: AnyBytes) -> None:
        await self._ensure_secure_channel()
        value = _encode_share(value)
        await self._command(nfc.WRITE_SEED, data=value)

    async def uid(self) -> bytes:
        """Read card UID as bytes."""
        val = await self._command(nfc.GET_UID, data=None)
        if val is None or len(val) == 0:
            raise ValueError("Card has no UID")
        return val

    async def confirm_connect(
        self,
        *,
        title: str,
        description: str,
        button: str = "Hold the card to the back of\u00a0the\u00a0Trezor.",
        br_name: str | None,
        pin: str | None = "",
    ) -> None:
        """Show a layout waiting for K1N1 connection, allowing cancellation."""

        from trezor import TR
        from trezor.ui.layouts.menu import Menu, cancel_leaf, confirm_with_menu
        from trezorui_api import show_info

        self.pin = pin
        self_ctx: K1N1Context = self

        class _Connect(Layout):
            def create_tasks(self) -> Iterator[loop.Task[None]]:
                from trezor.ui import Shutdown
                from trezorui_api import CONFIRMED

                async def _task() -> None:
                    await self_ctx.connect()  # blocks until K1N1 is connected.
                    try:
                        # emitting a message raises Shutdown exception
                        self._emit_message(CONFIRMED)
                    except Shutdown:
                        pass

                yield from super().create_tasks()
                yield _task()

        with show_info(
            title=title,
            description=description,
            button=(button, False),
            external_menu=True,
        ) as main:
            return await confirm_with_menu(
                main,
                Menu([cancel_leaf(TR.buttons__cancel)]),  # TODO: troubleshooting
                br_name=br_name,
                layout_type=_Connect,
            )


ctx = K1N1Context()
