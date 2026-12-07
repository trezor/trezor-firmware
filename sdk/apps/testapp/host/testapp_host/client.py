"""Load the test app and call its modui endpoints."""

from __future__ import annotations

import io
import os
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Optional, Union

from trezorlib import extapp, protobuf
from trezorlib.messages import ExtAppMessage, ExtAppResponse

from . import messages as m

if TYPE_CHECKING:
    from trezorlib.client import Session

REPO = Path(__file__).resolve().parents[5]

# Where `make extapp_build_emu EXTAPP=testapp` puts the build: one
# `<id>-<version>-<lang>-<MODEL>-<target>.{bin,proof}` pair per build, and one
# root packet covering every app built there.
ARTIFACTS = REPO / "sdk" / "apps" / "target" / "artifacts"

# Every request `TestApp.call` sends, by class; the wire id is the MessageType
# of the same name. A progress is not one: it is `TestApp.progress`.
REQUESTS = (
    m.Review,
    m.Summary,
    m.VerifyAddress,
    m.VerifyPubkey,
    m.Done,
    m.StreamData,
)


def connect() -> "Session":
    """Open a standard session on the device at `TREZOR_PATH`, as `trezorctl`
    does, or on the first device found (the emulator).

    Pairs over THP where the device needs it; may show one pairing screen.
    """
    from trezorlib import transport as transport_module
    from trezorlib.client import get_default_client

    # The emulator answers a single short ping, which it can miss while still
    # busy with the previous request, so a miss is retried.
    path = os.environ.get("TREZOR_PATH")
    deadline = time.monotonic() + 5
    while True:
        try:
            transport = transport_module.get_transport(path)
            break
        except transport_module.TransportException:
            if time.monotonic() > deadline:
                raise RuntimeError(
                    "No Trezor found; start the emulator first."
                ) from None
            time.sleep(0.2)
    return get_default_client("testapp", transport).get_session()


def field(
    kind: m.FieldKind, value: Union[str, bytes], label: Optional[str] = None
) -> m.Field:
    """One fact: what it is, its value, and a label unless it is a note or
    warning. A string value is UTF-8 on the wire."""
    if isinstance(value, str):
        value = value.encode()
    return m.Field(kind=kind, label=label, value=value)


def text(label: str, value: str) -> m.Field:
    """Words or a number, shown as written."""
    return field(m.FieldKind.Text, value, label)


def amount(label: str, value: str, ticker: str) -> m.Field:
    """A sum, formatted by the app, and the ticker of what it counts."""
    fact = field(m.FieldKind.Amount, value, label)
    fact.ticker = ticker
    return fact


def address(label: str, value: str) -> m.Field:
    """Something compared character by character."""
    return field(m.FieldKind.Address, value, label)


def text_source(label: str, value: str) -> m.Field:
    """Text the app hands out as core pulls it, paged."""
    return field(m.FieldKind.TextSource, value, label)


def note(value: str) -> m.Field:
    """A sentence with no label."""
    return field(m.FieldKind.Note, value)


def warning(value: str) -> m.Field:
    """A sentence to weigh before confirming."""
    return field(m.FieldKind.Warning, value)


def extras(*items: tuple[str, Iterable[m.Field]]) -> list[m.Extra]:
    """Extras from (label, fields) pairs."""
    return [m.Extra(label=label, fields=list(fields)) for label, fields in items]


class TestApp:
    """The loaded test app on one session."""

    def __init__(self, session: "Session", instance_id: int) -> None:
        self.session = session
        self.instance_id = instance_id

    @classmethod
    def load(
        cls,
        session: "Session",
        artifacts: Path = ARTIFACTS,
        force_reload: bool = True,
    ) -> "TestApp":
        """Load the app from `artifacts`.

        Picks the image built for the connected device: its model, and the
        emulator's or the hardware's architecture. A forced reload makes sure
        the build on disk is what runs, rather than an image the device kept
        from before.
        """
        from trezorlib.transport.udp import UdpTransport

        model = session.client.features.internal_model
        emulator = isinstance(session.client.transport, UdpTransport)
        arch = "linux-x86_64" if emulator else "armv8m"
        images = (artifacts / "serialized").glob(
            f"testapp.trezor.io/*/*_{arch}_*_{model}_*.tapp"
        )
        tapp = max(images, key=lambda p: p.stat().st_mtime, default=None)
        if tapp is None:
            raise FileNotFoundError(f"No testapp build for {model} ({arch})")
        instance_id = extapp.load_tapp(session, tapp, match_fingerprint=force_reload)
        return cls(session, instance_id)

    def call(
        self, request: protobuf.MessageType, timeout: Optional[float] = None
    ) -> m.Reply:
        """Run one endpoint and return how it ended.

        An endpoint that fails answers with a `Failure`, which raises
        `trezorlib.exceptions.TrezorFailure`.
        """
        if not isinstance(request, REQUESTS):
            raise TypeError(f"Not a test app request: {type(request).__name__}")
        return _result(self._exchange(request, timeout))

    @contextmanager
    def progress(self, label: str, total: Optional[int] = None) -> Iterator[Progress]:
        """Show a progress on the device for as long as the `with` block runs.

        `total` is in whatever unit the caller counts; without it the
        progress is indeterminate. The progress ends when the block does,
        however it ends:

            with app.progress("Working...", total=len(chunks)) as p:
                for chunk in chunks:
                    process(chunk)
                    p.step()
        """
        _expect(
            self._exchange(m.ShowProgress(label=label, total=total)),
            m.MessageType.ProgressTick,
        )
        try:
            yield Progress(self)
        finally:
            _result(self._exchange(m.ProgressEnd()))

    def _exchange(
        self, message: protobuf.MessageType, timeout: Optional[float] = None
    ) -> ExtAppResponse:
        """Send one message to the app and return its next message."""
        buf = io.BytesIO()
        protobuf.dump_message(buf, message)
        msg = ExtAppMessage(
            instance_id=self.instance_id,
            message_id=int(m.MessageType[type(message).__name__]),
            data=buf.getvalue(),
        )
        with self.session:
            return self.session.client._call(
                self.session, msg, expect=ExtAppResponse, timeout=timeout
            )


class Progress:
    """A running progress; see `TestApp.progress`."""

    def __init__(self, app: TestApp) -> None:
        self._app = app

    def step(self, units: int = 1) -> None:
        """Report `units` more units of work done."""
        _expect(
            self._app._exchange(m.ProgressStep(units=units)), m.MessageType.ProgressTick
        )

    def label(self, text: str) -> None:
        """Change the text under the bar."""
        _expect(
            self._app._exchange(m.ProgressLabel(label=text)),
            m.MessageType.ProgressTick,
        )


def _expect(resp: ExtAppResponse, message_type: m.MessageType) -> None:
    if resp.message_id != int(message_type):
        raise RuntimeError(f"Unexpected response id {resp.message_id}")


def _result(resp: ExtAppResponse) -> m.Reply:
    _expect(resp, m.MessageType.UiResult)
    result = protobuf.load_message(io.BytesIO(resp.data), m.UiResult)
    return m.Reply(result.reply)
