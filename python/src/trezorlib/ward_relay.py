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

"""The Python binding of the wardd relay, for HWI and anything else built on trezorlib.

`wardd` (the local WARD service) owns the replica, the WM client and the order of every sync and
flush; a binding only carries messages between it and the device on the caller's session. The
contract is `packages/ward-core/relay.md` in trezor-suite, version 1.x:

    client -> wardd   {id, method, params}
    wardd  -> client  {id, deviceCall: {name, message}}    send this to the device
    client -> wardd   {id, deviceReply: {name, message}}   what the device said, pulls included
    wardd  -> client  {id, result} | {id, error: {code, message}}

Messages travel by name with a JSON body (`protobuf.to_dict` / `dict_to_proto`, bytes as hex).
wardd listens on a unix domain socket (a named pipe on Windows), one JSON frame per line; the
client is stdlib-only, so trezorlib takes no new dependency.
"""

from __future__ import annotations

import getpass
import hashlib
import hmac
import json
import os
import socket
import sys
import typing as t
from pathlib import Path

from . import exceptions, messages, protobuf
from .ward import Answer, Leaf, WardResult

if t.TYPE_CHECKING:
    from .client import Session

# 4.0: a unix domain socket (a named pipe on Windows), one JSON frame per line.
# The handshake is 3.0's.
RELAY_PROTOCOL_VERSION = "1.0"
# The handshake's proofs: HMAC-SHA256(utf8(token), utf8(tag) || client nonce || wardd nonce).
# wardd proves the token in `hello`, the client in `auth`; the token never crosses the socket.
_PROOF_WARDD = b"WARD RELAY v1 wardd"
_PROOF_CLIENT = b"WARD RELAY v1 client"
DEFAULT_TOKEN_FILE = Path.home() / ".trezor-ward" / "token"
# wardd's default socket: in its data directory, or the user's named pipe on Windows.
WARDD_DEFAULT_SOCKET = (
    rf"\\.\pipe\trezor-wardd-{getpass.getuser()}"
    if sys.platform == "win32"
    else str(Path.home() / ".trezor-ward" / "wardd.sock")
)

# What wardd may put on the device during each relay method: the messages its conversation for
# that method sends (`packages/wardd/src/host.ts`), the answers to the device's pulls
# (WardChainLinkAck, WardEntryAck) included. Anything else -- another method's message,
# GetPublicKey, a silent GetAddress -- is answered as a Failure without reaching the device, so
# whatever answers on wardd's socket can neither drive the wallet nor make one method do another's
# work. Every method that syncs lists WardCatchUp: a wardd without a WM (the MVP) syncs through it.
# A REJOIN is further limited by its field: see `check_device_call`. Keep in step with the Rust and
# Connect relays (`ward_relay::DEVICE_CALLS`, `RELAY_DEVICE_CALLS`); each pins the table in a test.
_SYNC = (
    "WardSync",
    "WardVerifyChain",
    "WardRollForward",
    "WardCatchUp",
    "WardChainLinkAck",
)
DEVICE_CALLS: dict[str, frozenset[str]] = {
    # without a wardId, the wallet is the device's own
    "openStore": frozenset({"WardSync"}),
    "sync": frozenset(_SYNC),
    "catchUp": frozenset({"WardCatchUp", "WardChainLinkAck"}),
    # a sync before and after every transition published
    "flush": frozenset({*_SYNC, "WardFlushQueue", "WardEntryAck"}),
    # with `sync`: the sync that adopts the result published
    "applyResult": frozenset(_SYNC),
    # a revert needs the WM, so its closing sync never catches up
    "revert": frozenset(
        {
            "WardSync",
            "WardRollback",
            "WardChainLinkAck",
            "WardVerifyChain",
            "WardRollForward",
        }
    ),
    # a wardd started with --adversarial-tests only; nothing `catchUp` may not send
    "adversarialCatchUpToOlderHead": frozenset({"WardCatchUp", "WardChainLinkAck"}),
}


def check_device_call(method: str, params: dict, name: str, message: dict) -> None:
    """Raise unless wardd may put `name` (with body `message`) on the device during `method`,
    called with `params`. Beyond `DEVICE_CALLS`: a WardVerifyChain with `fork_counter` is a
    REJOIN, which discards the device's changes above the fork, and only a `sync` the caller asked
    to rejoin (`rejoin: True`) may send one."""
    if name not in DEVICE_CALLS.get(method, ()):
        raise RuntimeError(f"wardd may not send {name} during {method}")
    rejoin = name == "WardVerifyChain" and message.get("fork_counter") is not None
    if rejoin and not (method == "sync" and params.get("rejoin") is True):
        raise RuntimeError(
            f"wardd may not send a rejoin during {method} without rejoin: true"
        )


# Bound on what a peer may make this client buffer: one whole frame.
_MAX_LINE = 16 << 20


class WarddError(Exception):
    """wardd's refusal. `code` is the contract's code: `wm_conflict`, `needs_rejoin`, ..."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


class _LineSocket:
    """wardd's socket, one JSON frame per line: a unix domain socket, or on Windows a named
    pipe opened as a file."""

    def __init__(self, path: str, timeout: float | None) -> None:
        self._buf = b""
        self._pipe: t.BinaryIO | None = None
        self.sock: socket.socket | None = None
        try:
            if sys.platform == "win32":
                self._pipe = open(path, "r+b", buffering=0)  # noqa: SIM115
            else:
                self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                self.sock.settimeout(timeout)
                self.sock.connect(path)
        except OSError as e:
            if self.sock is not None:
                self.sock.close()
            raise WarddError(
                "unreachable", f"wardd is not reachable at {path}: {e}"
            ) from e

    def _recv(self) -> None:
        if self._pipe is not None:
            chunk = self._pipe.read(65536)
        else:
            assert self.sock is not None
            chunk = self.sock.recv(65536)
        if not chunk:
            raise WarddError("closed", "wardd closed the connection")
        self._buf += chunk

    def send_text(self, text: str) -> None:
        data = text.encode() + b"\n"
        if self._pipe is not None:
            self._pipe.write(data)
        else:
            assert self.sock is not None
            self.sock.sendall(data)

    def recv_text(self) -> str:
        while True:
            while b"\n" not in self._buf:
                if len(self._buf) > _MAX_LINE:
                    raise WarddError("protocol", "wardd sent an oversized frame")
                self._recv()
            line, _, self._buf = self._buf.partition(b"\n")
            if line.strip():
                return line.decode()

    def close(self) -> None:
        try:
            if self._pipe is not None:
                self._pipe.close()
            elif self.sock is not None:
                self.sock.close()
        except OSError:
            pass


# A device for the conversation: (name, json body) -> (name, json body).
DeviceCall = t.Callable[[str, dict], tuple[str, dict]]


class WarddClient:
    """One authenticated socket to wardd. Calls are sequential, as a session's calls are."""

    def __init__(
        self,
        token: str | None = None,
        socket_path: str | os.PathLike = WARDD_DEFAULT_SOCKET,
        timeout: float | None = 120.0,
    ) -> None:
        if token is None:
            token = DEFAULT_TOKEN_FILE.read_text().strip()
        self._ws = _LineSocket(os.fspath(socket_path), timeout)
        self._next_id = 1
        try:
            self._handshake(token)
        except Exception:
            self._ws.close()
            raise

    def _handshake(self, token: str) -> None:
        """wardd proves the token first; nothing else is sent to a wardd that cannot."""
        key = token.encode()
        client_nonce = os.urandom(32)
        hello = self.call(
            "hello", {"version": RELAY_PROTOCOL_VERSION, "nonce": client_nonce.hex()}
        )
        try:
            wardd_nonce = bytes.fromhex(hello["nonce"])
            proof = bytes.fromhex(hello["proof"])
        except (KeyError, TypeError, ValueError):
            wardd_nonce = proof = b""
        expected = hmac.new(
            key, _PROOF_WARDD + client_nonce + wardd_nonce, hashlib.sha256
        ).digest()
        if len(wardd_nonce) != 32 or not hmac.compare_digest(proof, expected):
            raise WarddError("unauthorised", "wardd did not prove the pairing token")
        mine = hmac.new(key, _PROOF_CLIENT + client_nonce + wardd_nonce, hashlib.sha256)
        self.call("auth", {"proof": mine.hexdigest()})

    def __enter__(self) -> "WarddClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        self._ws.close()

    def call(
        self,
        method: str,
        params: dict | None = None,
        device: DeviceCall | None = None,
    ) -> dict:
        """One call; a conversation when wardd needs the device, answered through `device`.
        Every deviceCall gets a deviceReply -- a raising device is answered as a `Failure`."""
        call_id = self._next_id
        self._next_id += 1
        self._ws.send_text(
            json.dumps({"id": call_id, "method": method, "params": params or {}})
        )
        while True:
            try:
                frame = json.loads(self._ws.recv_text())
            except ValueError as e:
                raise WarddError(
                    "protocol", f"wardd sent a frame that is not JSON: {e}"
                ) from e
            if frame.get("id") != call_id:
                continue
            if "deviceCall" in frame:
                call = frame["deviceCall"]
                try:
                    message = call.get("message") or {}
                    check_device_call(method, params or {}, call["name"], message)
                    if device is None:
                        raise RuntimeError(f"no device to answer {call['name']}")
                    name, body = device(call["name"], message)
                except Exception as e:
                    name, body = "Failure", _failure_body(e)
                self._ws.send_text(
                    json.dumps(
                        {"id": call_id, "deviceReply": {"name": name, "message": body}}
                    )
                )
                continue
            if "error" in frame:
                raise WarddError(frame["error"]["code"], frame["error"]["message"])
            return frame["result"]


def _failure_body(e: Exception) -> dict:
    if isinstance(e, exceptions.TrezorFailure):
        return {"code": e.code.name if e.code else None, "message": e.message or str(e)}
    return {"message": str(e)}


def session_device(session: "Session") -> DeviceCall:
    """Put a named message on `session` and return what the device said, pulls included."""

    def device(name: str, body: dict) -> tuple[str, dict]:
        message_type = getattr(messages, name, None)
        if not (
            isinstance(message_type, type)
            and issubclass(message_type, protobuf.MessageType)
        ):
            raise ValueError(f"unknown message {name}")
        res = session.call(protobuf.dict_to_proto(message_type, body))
        return type(res).__name__, protobuf.to_dict(res)

    return device


def open_store(
    session: "Session",
    client: WarddClient,
    ward_id: bytes | None = None,
    evolu_node: bytes | None = None,
) -> dict:
    """Select the wallet in wardd: `ward_id`, or the session's own, which wardd asks the device
    for (`WardSync`) through this session, as it does every other device request.
    Derives the WARD-only owner from the device's `EvoluGetNode` node locally.
    An in-memory wardd needs no credential."""
    params: dict = {} if ward_id is None else {"wardId": ward_id.hex()}
    if evolu_node is not None:
        if len(evolu_node) != 64:
            raise ValueError("evolu_node must be a 64-byte SLIP-21 node")
        params["wardOwnerSecret"] = hmac.digest(evolu_node[:32], b"\x00WARD", "sha512")[
            32:
        ].hex()
    return client.call(
        "openStore", params, None if ward_id is not None else session_device(session)
    )


def sync(session: "Session", client: WarddClient, rejoin: bool = False) -> dict:
    """Bring the device to the WM's head (the chain walk, or -- with `rejoin` -- a rejoin after a
    fork, which discards this device's changes above it and is confirmed on the
    device). Run `open_store` first, on the same session."""
    return client.call("sync", {"rejoin": rejoin}, session_device(session))


def recovery_targets(client: WarddClient) -> list[dict]:
    """List earlier manager-attested heads this host can serve."""
    return client.call("recoveryTargets")["targets"]


def revert(
    session: "Session", client: WarddClient, counter: int, root: bytes | None
) -> dict:
    """Confirm a historical target on the device and publish it as a new manager head."""
    return client.call(
        "revert",
        {"counter": counter, "root": root.hex() if root else None},
        session_device(session),
    )


def flush(session: "Session", client: WarddClient, max_batch: int = 1) -> dict:
    """Publish everything the device holds queued, syncing after each transition -- one change per
    transition, or up to `max_batch` folded into one. One session for the whole drain: the device's
    sync state belongs to the session."""
    return client.call("flush", {"maxBatch": max_batch}, session_device(session))


def catch_up(session: "Session", client: WarddClient) -> dict:
    """Walk the device up WITHOUT the WM, for this session only, to the newest head on the
    replica's chain that a WM attestation wardd kept names: what a host can do while the WM is
    down. Run `open_store` first, on the same session."""
    return client.call("catchUp", {}, session_device(session))


def status(client: WarddClient) -> dict:
    """The replica's head and the WM's, for the store last opened."""
    return client.call("status")


class WarddProvider:
    """An `EntryProvider` backed by wardd's replica, for the trezorlib calls that pull. Open the
    store first; after a write, `apply_result` makes wardd store and publish it."""

    def __init__(self, client: WarddClient, staged: list | None = None) -> None:
        self.client = client
        self.staged = staged or []

    def _serve(self, entry_key: bytes) -> dict:
        return self.client.call(
            "serveEntry",
            {
                "request": {"entry_key": entry_key.hex()},
                "staged": [[k.hex(), c.hex()] for k, c in self.staged],
            },
        )

    def __call__(self, entry_key: bytes) -> Answer:
        ack = self._serve(entry_key)

        def unhex(name: str) -> bytes | None:
            return bytes.fromhex(ack[name]) if ack.get(name) else None

        # A read never needs the identity: only the sealed content is served.
        content = unhex("sealed_content")
        return Answer(
            leaf=Leaf(None, content) if content else None,
            proof=[bytes.fromhex(p) for p in ack.get("proof") or []],
            witness_entry_key=unhex("witness_entry_key"),
            witness_commit=unhex("witness_commit"),
        )

    def with_staged(self, staged: list) -> "WarddProvider":
        return WarddProvider(self.client, list(staged))

    def apply_result(
        self, result: WardResult, session: "Session | None" = None
    ) -> dict:
        """Store the write and publish it. With `session`, wardd also syncs the device at once
        (the result's `synced`): signing a write leaves the device's head unconfirmed until a sync
        adopts it, so syncing here keeps its reads fresh."""
        if session is None:
            return self.client.call("applyResult", protobuf.to_dict(result.response))
        return self.client.call(
            "applyResult",
            {**protobuf.to_dict(result.response), "sync": True},
            session_device(session),
        )
