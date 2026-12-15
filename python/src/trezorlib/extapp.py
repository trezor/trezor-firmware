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

import base64
import json
import logging
import typing as t
from contextlib import contextmanager
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path

import construct as c
from construct_classes import subcon

from . import messages
from .construct_helpers import Reserved, TupleAdapter
from .firmware.sanity_struct import SanityCheckedStruct
from .root_packet import RootPacket
from .tools import workflow, enter_context
from .protobuf import MessageType

if t.TYPE_CHECKING:
    from .client import Session
    from .mapping import ProtobufMapping

    MT = t.TypeVar("MT", bound=MessageType)


LOG = logging.getLogger(__name__)


class Version(t.NamedTuple):
    major: int
    minor: int
    patch: int
    build: int

    def to_proto(self) -> messages.Version:
        return messages.Version(**self._asdict())

    def __str__(self) -> str:
        version_str = f"{self.major}.{self.minor}.{self.patch}"
        if self.build > 0:
            version_str += f".{self.build}"
        return version_str

    def is_satisfied_by(self, version: tuple[int, int, int, int]) -> bool:
        version = Version(*version)
        return self.major == version.major and version >= self


class AppHeader(SanityCheckedStruct):
    # Magic number to identify the app binary format
    magic: bytes
    # Header size in bytes
    header_size: int
    # Unique identifier of the app
    id: str
    # Application name
    name: str
    # Vendor name
    vendor: str
    # Target model
    model: str
    # App version in the format major.minor.patch.build, each as a byte
    version: Version
    # SDK version that the app was built against
    sdk_version: Version
    # ABI version that the app was built against
    abi_version: int
    # Target architecture of the binary payload (e.g., ARMV8M, X86_64)
    target_arch: int
    # Application privilege ring
    app_ring: int
    # Application language
    language: int
    # Size of binary payload in bytes (code + init and relocation data)
    code_size: int
    # Size of RAM required by the app (includes stack, heap, and static data)
    data_size: int
    # Hash of the first payload chunk
    chunk_hash: bytes
    # Size of each chunk of the binary payload
    chunk_size: int
    # Reserved for future use
    reserved_2: bytes
    # Curves used for the app (e.g., secp256k1, ed25519)
    curves: list[str]
    # Allowed BIP32 path prefixes
    paths: list[str]
    # Size in bytes of the IPC inbox Core registers for the app at launch
    ipc_buffer_size: int
    # Reserved for future use
    reserved_3: bytes

    SUBCON = c.Struct(
        "_start_offset" / c.Tell,
        "magic" / c.Const(b"TRZA"),
        "header_size" / c.Int32ul,
        "id" / c.PaddedString(32, "utf-8"),
        "name" / c.PaddedString(32, "utf-8"),
        "vendor" / c.PaddedString(32, "utf-8"),
        "model" / c.PaddedString(4, "utf-8"),
        "version"
        / TupleAdapter(c.Int8ul, c.Int8ul, c.Int8ul, c.Int8ul, tuple_type=Version),
        "sdk_version"
        / TupleAdapter(c.Int8ul, c.Int8ul, c.Int8ul, c.Int8ul, tuple_type=Version),
        "abi_version" / c.Int8ul,
        "target_arch" / c.Int8ul,
        "app_ring" / c.Int8ul,
        "language" / c.Int8ul,
        "code_size" / c.Int32ul,
        "data_size" / c.Int32ul,
        "chunk_hash" / c.Bytes(32),
        "chunk_size" / c.Int16ul,
        "reserved_2" / Reserved(2),
        "curves"
        / c.ExprAdapter(
            c.Bytes(64),
            decoder=lambda obj, ctx: [
                curve.decode("utf-8")
                for curve in t.cast(bytes, obj).split(b"\0")
                if curve
            ],
            encoder=lambda obj, ctx: b"\0".join(
                curve.encode("utf-8") for curve in t.cast(list[str], obj)
            ).ljust(64, b"\0"),
        ),
        "paths"
        / c.ExprAdapter(
            c.Bytes(256),
            decoder=lambda obj, ctx: [
                path.decode("utf-8") for path in t.cast(bytes, obj).split(b"\0") if path
            ],
            encoder=lambda obj, ctx: b"\0".join(
                path.encode("utf-8") for path in t.cast(list[str], obj)
            ).ljust(256, b"\0"),
        ),
        "ipc_buffer_size" / c.Int32ul,
        "_end_offset" / c.Tell,
        "reserved_3"
        / Reserved(c.this.header_size - c.this._end_offset + c.this._start_offset),
    )

    def fingerprint(self) -> bytes:
        return sha256(self.build()).digest()


class AppImage(SanityCheckedStruct):
    # Parsed fixed-size app header
    header: AppHeader = subcon(AppHeader)
    # Image payload (elf file, or other proprietary binary format)
    payload: bytes

    SUBCON = c.Struct(
        "header" / AppHeader.SUBCON,
        "payload" / c.Bytes(c.this.header.code_size),
        c.Terminated,
    )

    def header_bytes(self) -> bytes:
        """Rebuild the original header bytes including padding."""
        return self.header.build()

    def fingerprint(self) -> bytes:
        """Calculate the SHA256 hash of the application header."""
        return self.header.fingerprint()

    def chunks(self) -> t.Iterable[Chunk]:
        """Split the payload into chunks and calculate the hash chain."""
        size = self.header.chunk_size
        chunks = [self.payload[i : i + size] for i in range(0, len(self.payload), size)]

        result: list[Chunk] = []
        hash = b"\x00" * 32

        for chunk in reversed(chunks):
            result.append(Chunk(chunk, hash))
            hash = sha256(hash + chunk).digest()

        if hash != self.header.chunk_hash:
            raise ValueError("Calculated payload hash does not match header")

        return reversed(result)


class Chunk(t.NamedTuple):
    data: bytes
    hash: bytes


@dataclass
class AppArtifact:
    header_bytes: bytes
    proof_bytes: bytes
    root_packet_bytes: bytes
    chunks: list[Chunk]

    header: AppHeader = field(init=False)
    root_packet: RootPacket = field(init=False)
    proof: list[bytes] = field(init=False)

    def __repr__(self) -> str:
        return f"AppArtifact(id={self.id}, version={self.version}, fingerprint={self.fingerprint()})"

    def __post_init__(self) -> None:
        self.header = AppHeader.parse(self.header_bytes)
        self.root_packet = RootPacket.parse(self.root_packet_bytes)
        self.proof = [
            self.proof_bytes[i : i + 32] for i in range(0, len(self.proof_bytes), 32)
        ]

    @property
    def id(self) -> str:
        return self.header.id

    @property
    def version(self) -> Version:
        return self.header.version

    def fingerprint(self) -> bytes:
        return self.header.fingerprint()

    def size(self) -> int:
        return sum(len(chunk.data) for chunk in self.chunks)

    @classmethod
    def from_app_image(
        cls, app_image: AppImage, proof_bytes: bytes, root_packet_bytes: bytes
    ) -> t.Self:
        return cls(
            header_bytes=app_image.header_bytes(),
            proof_bytes=proof_bytes,
            root_packet_bytes=root_packet_bytes,
            chunks=list(app_image.chunks()),
        )

    @classmethod
    def from_tapp(cls, tapp_file: Path) -> t.Self:
        """Load a serialized external application (`.tapp`) onto the device.

        The proof is expected next to the app, sharing its name with a `.proof`
        suffix, and the root packets in the `root-packets` directory of the
        serialized artifacts tree (`<root>/<app_id>/<version>/<app>.tapp`).

        Returns:
            Instance ID of the loaded app
        """
        if not tapp_file.is_file():
            raise FileNotFoundError(f"App file not found: {tapp_file}")
        with open(tapp_file, "rb") as f:
            app_json = json.load(f)
        header = base64.b64decode(app_json["header"])

        proof_path = tapp_file.with_suffix(".proof")
        if not proof_path.is_file():
            raise FileNotFoundError(f"App proof not found: {proof_path}")
        with open(proof_path, "rb") as f:
            proof_json = json.load(f)
        proof = bytes.fromhex("".join(proof_json["proof"]))

        # Pick the root packet based on the app ring stored in the app header:
        # ring 0 -> rootpacket_ring0, rings 1 and 2 -> rootpacket_ring12.
        app_ring = AppHeader.parse(header).app_ring
        root_packet_name = (
            "rootpacket_ring0.tmr" if app_ring == 0 else "rootpacket_ring12.tmr"
        )
        root_packet_path = (
            tapp_file.parent.parent.parent / "root-packets" / root_packet_name
        )
        if not root_packet_path.is_file():
            raise FileNotFoundError(f"Root packet not found: {root_packet_path}")
        with open(root_packet_path, "rb") as f:
            root_packet_json = json.load(f)
        root_packet = base64.b64decode(root_packet_json["root_packet"])

        return cls(
            header_bytes=header,
            proof_bytes=proof,
            root_packet_bytes=root_packet,
            chunks=[
                Chunk(base64.b64decode(chunk), bytes.fromhex(hash))
                for hash, chunk in app_json["chunks"]
            ],
        )


def _handle_app_upload(session: Session, artifact: AppArtifact) -> MessageType:
    # Send the header and proof to the device
    resp = session.call(
        messages.ExtAppHeaderAck(
            header=artifact.header_bytes,
            proof=artifact.proof_bytes,
            root_packet_timestamp=artifact.root_packet.auth.timestamp,
        )
    )

    if isinstance(resp, messages.ExtAppRootPacketRequest):
        resp = session.call(
            messages.ExtAppRootPacketAck(root_packet=artifact.root_packet_bytes)
        )

    LOG.info(
        f"Uploading {artifact.id} {artifact.version} ({artifact.size() / 1024:.1f} KB)"
    )
    # Send the payload in chunks as requested by the device
    while isinstance(resp, messages.ExtAppDataChunkRequest):
        chunk = artifact.chunks[resp.index]
        resp = session.call(
            messages.ExtAppDataChunkAck(data=chunk.data, hash=chunk.hash)
        )

    return resp


@workflow()
def load(
    session: Session,
    artifact: AppArtifact,
    version: Version | None = None,
    match_fingerprint: bool = False,
) -> int:
    """Load an external application onto the device.

    Returns:
        Instance ID of the loaded app
    """
    if version is None:
        version = artifact.version

    if not version.is_satisfied_by(artifact.version):
        raise ValueError(
            f"Application version {artifact.version} "
            f"does not satisfy version requirement {version}"
        )

    LOG.info(f"Requesting {artifact.id} {version}+")

    fingerprint = artifact.fingerprint() if match_fingerprint else None

    # Send a request to the device to load the app, providing the hash, app ID, and minimum version.
    resp = session.call(
        messages.ExtAppLoad(
            fingerprint=fingerprint,
            id=artifact.id,
            version=version.to_proto(),
        )
    )

    # If the device requests the binary, we proceed to upload it.
    if isinstance(resp, messages.ExtAppHeaderRequest):
        resp = _handle_app_upload(session, artifact)

    # After the upload, the device should respond with ExtAppLoaded containing the instance ID.
    resp = messages.ExtAppLoaded.ensure_isinstance(resp)
    return resp.instance_id


@dataclass
class Application:
    app_id: str
    artifact: AppArtifact
    match_fingerprint: bool
    mapping: ProtobufMapping

    @contextmanager
    def in_session(self, session: Session) -> t.Generator[AppSession, None, None]:
        # TODO: this should ideally be wrapped in `with session`, or possibly
        # be a @workflow. Otherwise there's a needless close/open between the `load`
        # and whatever else happens on the returned AppSession.
        # However, that causes problems in tests, where the fixture providing
        # result of `in_session()` outlives the test function, so the last
        # piggy-backed ACK is never sent, so after the restart core waits for
        # retransmission.
        # Seems like a problem that shouldn't be there in theory, but for now
        # the needless close/open stays as a workaround.
        instance_id = load(
            session,
            self.artifact,
            match_fingerprint=self.match_fingerprint,
        )
        yield AppSession(self, session, instance_id)


@dataclass
class AppSession:
    application: Application
    session: Session
    instance_id: int

    def _encode_message(self, message: MessageType) -> messages.ExtAppMessage:
        msg_id, msg_data = self.application.mapping.encode(message)
        return messages.ExtAppMessage(
            instance_id=self.instance_id,
            message_id=msg_id,
            data=msg_data,
        )

    def _decode_message(self, message: messages.ExtAppResponse) -> MessageType:
        return self.application.mapping.decode(message.message_id, message.data)

    def read(self, timeout: float | None = None) -> MessageType:
        """Read a single message from the application."""
        message = self.session.read(timeout)
        extapp_message = messages.ExtAppResponse.ensure_isinstance(message)
        return self._decode_message(extapp_message)

    def write(self, message: MessageType) -> None:
        """Write a single message to the application."""
        self.session.write(self._encode_message(message))

    def call_raw(
        self,
        message: MessageType,
        timeout: float | None = None,
    ) -> MessageType:
        """Call a raw message to the application."""
        self.write(message)
        return self.read(timeout)

    @enter_context
    def call(
        self,
        msg: MessageType,
        *,
        expect: type[MT] = MessageType,
        timeout: float | None = None,
    ) -> MT:
        """Call a method on this session, process and return the response."""
        message = self._encode_message(msg)
        response = self.session.call(message, timeout=timeout)
        extapp_message = messages.ExtAppResponse.ensure_isinstance(response)
        resp = self._decode_message(extapp_message)
        return expect.ensure_isinstance(resp)

    def __enter__(self) -> AppSession:
        self.session.__enter__()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: t.Any,
    ) -> None:
        self.session.__exit__(exc_type, exc_value, traceback)
