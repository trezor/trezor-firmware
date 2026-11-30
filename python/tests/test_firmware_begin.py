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

"""Phase 1 of a Merkle-tree install: how firmware_begin serves the device's
FirmwareRequests by their stream."""

from __future__ import annotations

import typing as t
from types import SimpleNamespace

import pytest

from trezorlib import firmware, messages
from trezorlib.client import Session

CODE = bytes(range(64))
NRF = bytes(range(64, 128))


class FakeSession:
    """Answers FirmwareBegin with scripted FirmwareRequests, one per call, and
    records the payloads uploaded in reply."""

    def __init__(self, requests: t.Sequence[messages.FirmwareRequest]) -> None:
        self.features = SimpleNamespace(bootloader_mode=True)
        self.replies: list[t.Any] = [*requests, messages.Success()]
        self.begin: messages.FirmwareBegin | None = None
        self.uploads: list[bytes] = []

    def call(self, msg: t.Any, **kwargs: t.Any) -> t.Any:
        if isinstance(msg, messages.FirmwareBegin):
            self.begin = msg
        else:
            assert isinstance(msg, messages.FirmwareUpload)
            self.uploads.append(msg.payload)
        return self.replies.pop(0)


def begin(session: FakeSession) -> dict[str, int]:
    return firmware.firmware_begin(
        t.cast(Session, session),
        boot_header=b"header",
        manifest=b"manifest",
        manifest_proof=b"\x00" * 4,
        code=CODE,
        nrf_image=NRF,
        nrf_co_path=b"\x00" * 32,
    )


def test_streams_route_to_their_images() -> None:
    session = FakeSession(
        [
            # absent stream: the primary image, the bootloader code
            messages.FirmwareRequest(offset=0, length=16),
            messages.FirmwareRequest(
                offset=16, length=16, stream=messages.FirmwareStream.Primary
            ),
            messages.FirmwareRequest(
                offset=8, length=8, stream=messages.FirmwareStream.Nrf
            ),
        ]
    )
    served = begin(session)
    assert session.uploads == [CODE[0:16], CODE[16:32], NRF[8:16]]
    assert served == {"code": 32, "nrf": 8}
    assert session.begin is not None
    assert session.begin.bootloader_code_length == len(CODE)
    assert session.begin.nrf_length == len(NRF)


def test_unknown_stream_is_refused() -> None:
    # a newer device's stream decodes as a plain int; serving the bootloader code
    # for it would hand the device the wrong image
    request = messages.FirmwareRequest(offset=0, length=16)
    request.stream = 2  # type: ignore [assignment]
    session = FakeSession([request])
    with pytest.raises(RuntimeError, match="unsupported firmware stream 2"):
        begin(session)
    assert session.uploads == []
