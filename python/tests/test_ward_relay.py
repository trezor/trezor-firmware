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

"""`trezorlib.ward_relay` against a scripted wardd, and -- when the suite checkout is at hand
(`WARDD_SUITE_DIR`) -- against the real one, with a small fake device whose signatures wardd
verifies for real."""

from __future__ import annotations

import hashlib
import json
import os
import socket
import subprocess
import tempfile
import threading
import time
import typing as t
from pathlib import Path

import pytest

from trezorlib import _ed25519, exceptions, messages, protobuf, ward_trie
from trezorlib.ward_relay import (
    DEVICE_CALLS,
    WarddClient,
    WarddError,
    WarddProvider,
    catch_up,
    check_device_call,
    flush,
    open_store,
    session_device,
    status,
    sync,
)

if t.TYPE_CHECKING:
    from trezorlib.client import Session

pytestmark = pytest.mark.skipif(
    not hasattr(socket, "AF_UNIX"), reason="wardd's socket is a unix domain socket"
)


# --- a scripted wardd: one JSON frame per line, one conversation script per method ---------------


class _ServerConn:
    def __init__(self, sock: socket.socket) -> None:
        self.sock = sock
        self.buf = b""

    def recv(self) -> dict:
        while b"\n" not in self.buf:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError
            self.buf += chunk
        line, _, self.buf = self.buf.partition(b"\n")
        return json.loads(line)

    def send(self, frame: dict, blank_first: bool = False) -> None:
        # an empty line first: a client must skip it
        self.sock.sendall(
            (b"\n" if blank_first else b"") + json.dumps(frame).encode() + b"\n"
        )


def _socket_path() -> str:
    """A socket path in a fresh directory only this user can enter, as wardd requires."""
    return os.path.join(tempfile.mkdtemp(prefix="wardd-"), "wardd.sock")


def _proof(tag: bytes, client_nonce: bytes, wardd_nonce: bytes) -> bytes:
    """The stub holds the token 'good'."""
    import hmac

    return hmac.new(b"good", tag + client_nonce + wardd_nonce, hashlib.sha256).digest()


class StubWardd:
    """Accepts connections; answers `hello`, runs SCRIPTS (method -> fn(conn, frame))."""

    def __init__(self, scripts: dict[str, t.Callable]) -> None:
        self.scripts = scripts
        self.received: list[dict] = []
        # answers `hello` with a proof made without the token
        self.impostor = False
        self.url = _socket_path()
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.listener.bind(self.url)
        self.listener.listen()
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while True:
            try:
                sock, _ = self.listener.accept()
            except OSError:
                return
            threading.Thread(target=self._conn, args=(sock,), daemon=True).start()

    def _conn(self, sock: socket.socket) -> None:
        conn = _ServerConn(sock)
        expected = b""
        try:
            while True:
                frame = conn.recv()
                self.received.append(frame)
                if frame["method"] == "hello":
                    cn = bytes.fromhex(frame["params"]["nonce"])
                    sn = os.urandom(32)
                    expected = _proof(b"WARD RELAY v1 client", cn, sn)
                    mine = (
                        os.urandom(32)
                        if self.impostor
                        else _proof(b"WARD RELAY v1 wardd", cn, sn)
                    )
                    conn.send(
                        {
                            "id": frame["id"],
                            "result": {
                                "version": "1.0",
                                "nonce": sn.hex(),
                                "proof": mine.hex(),
                            },
                        }
                    )
                    continue
                if frame["method"] == "auth":
                    if frame["params"]["proof"] == expected.hex():
                        conn.send({"id": frame["id"], "result": {}})
                    else:
                        conn.send(
                            {
                                "id": frame["id"],
                                "error": {"code": "unauthorised", "message": "no"},
                            }
                        )
                    continue
                if "deviceCalls" in frame["params"]:
                    _device_calls(conn, frame)
                else:
                    self.scripts[frame["method"]](conn, frame)
        except ConnectionError:
            pass

    def close(self) -> None:
        self.listener.close()


def _conversation(conn: _ServerConn, frame: dict) -> None:
    i = frame["id"]
    conn.send(
        {"id": i, "deviceCall": {"name": "WardSync", "message": {}}}, blank_first=True
    )
    first = conn.recv()["deviceReply"]
    conn.send({"id": i, "deviceCall": {"name": "WardVerifyChain", "message": {}}})
    second = conn.recv()["deviceReply"]
    conn.send({"id": i, "result": {"replies": [first, second]}})


def _device_calls(conn: _ServerConn, frame: dict) -> None:
    """Any method: put `deviceCalls` on the device in turn and return the replies."""
    i = frame["id"]
    replies = []
    for call in frame["params"]["deviceCalls"]:
        conn.send({"id": i, "deviceCall": call})
        replies.append(conn.recv()["deviceReply"])
    conn.send({"id": i, "result": {"replies": replies}})


def _forbidden(conn: _ServerConn, frame: dict) -> None:
    i = frame["id"]
    conn.send({"id": i, "deviceCall": {"name": "GetPublicKey", "message": {}}})
    conn.send({"id": i, "result": conn.recv()["deviceReply"]})


def _hostile(conn: _ServerConn, frame: dict) -> None:
    # a line that never ends, or one that is not JSON
    if frame["params"].get("garbage"):
        conn.sock.sendall(b"{not json\n")
    else:
        conn.sock.sendall(b"x" * (17 << 20))


def _echo(conn: _ServerConn, frame: dict) -> None:
    conn.send(
        {"id": frame["id"], "result": {"params": frame["params"], "big": "x" * 70000}}
    )


def _refuse(conn: _ServerConn, frame: dict) -> None:
    conn.send(
        {"id": frame["id"], "error": {"code": "needs_rejoin", "message": "fork at 3"}}
    )


@pytest.fixture
def stub() -> t.Iterator[StubWardd]:
    s = StubWardd(
        {
            "sync": _conversation,
            "openStore": _echo,
            "echo": _echo,
            "refused": _refuse,
            "forbidden": _forbidden,
            "hostile": _hostile,
        }
    )
    yield s
    s.close()


def test_the_handshake_never_sends_the_token(stub: StubWardd) -> None:
    WarddClient("good", stub.url).close()
    assert [f["method"] for f in stub.received] == ["hello", "auth"]
    assert stub.received[0]["params"]["version"] == "1.0"
    assert "good" not in json.dumps(stub.received)


def test_a_wrong_token_is_refused_with_its_code(stub: StubWardd) -> None:
    with pytest.raises(WarddError) as e:
        WarddClient("bad", stub.url)
    assert e.value.code == "unauthorised"
    # wardd's proof failed first: the client never got as far as `auth`
    assert [f["method"] for f in stub.received] == ["hello"]


def test_nothing_follows_hello_to_a_wardd_that_cannot_prove_the_token(
    stub: StubWardd,
) -> None:
    stub.impostor = True
    with pytest.raises(WarddError, match="did not prove"):
        WarddClient("good", stub.url)
    assert [f["method"] for f in stub.received] == ["hello"]


def test_open_store_sends_only_the_ward_owner_secret(stub: StubWardd) -> None:
    with WarddClient("good", stub.url) as client:
        result = open_store(
            t.cast("Session", None), client, bytes.fromhex("ab" * 32), bytes(range(64))
        )
    assert result["params"] == {
        "wardId": "ab" * 32,
        "wardOwnerSecret": "fa46e3e20d89f32d8e70c6864f06407a79d036a7cf851d2fcfbb5228ffce42d3",
    }


def test_open_store_leaves_the_wallet_lookup_to_wardd(stub: StubWardd) -> None:
    def open_own(conn: _ServerConn, frame: dict) -> None:
        i = frame["id"]
        conn.send({"id": i, "deviceCall": {"name": "WardSync", "message": {}}})
        reply = conn.recv()["deviceReply"]
        conn.send({"id": i, "result": {"params": frame["params"], "reply": reply}})

    class Session:
        def call(self, msg: protobuf.MessageType, **_: object) -> protobuf.MessageType:
            assert isinstance(msg, messages.WardSync)
            return messages.WardSyncAck(ward_id=bytes.fromhex("cd" * 32))

    stub.scripts["openStore"] = open_own
    with WarddClient("good", stub.url) as client:
        result = open_store(t.cast("Session", Session()), client)
    # no wardId of its own: wardd asked the device, through the session
    assert result["params"] == {}
    assert result["reply"]["name"] == "WardSyncAck"
    assert result["reply"]["message"]["ward_id"] == "cd" * 32


def test_wardd_not_running_is_said_plainly() -> None:
    with pytest.raises(WarddError, match="not reachable"):
        WarddClient("good", _socket_path())


def test_a_conversation_answers_each_device_call_in_order(stub: StubWardd) -> None:
    seen = []

    def device(name: str, body: dict) -> tuple[str, dict]:
        seen.append(name)
        return {"WardVerifyChain": "WardAdoptAck"}.get(name, f"{name}Ack"), {
            "n": len(seen)
        }

    with WarddClient("good", stub.url) as client:
        result = client.call("sync", {}, device)
    assert seen == ["WardSync", "WardVerifyChain"]
    assert result == {
        "replies": [
            {"name": "WardSyncAck", "message": {"n": 1}},
            {"name": "WardAdoptAck", "message": {"n": 2}},
        ]
    }


def test_a_device_that_raises_is_answered_as_a_failure(stub: StubWardd) -> None:
    def device(name: str, body: dict) -> tuple[str, dict]:
        raise exceptions.TrezorFailure(
            messages.Failure(code=messages.FailureType.DataError, message="no")
        )

    with WarddClient("good", stub.url) as client:
        result = client.call("sync", {}, device)
    assert result["replies"][0] == {
        "name": "Failure",
        "message": {"code": "DataError", "message": "no"},
    }


def test_a_message_outside_the_sync_conversation_never_reaches_the_device(
    stub: StubWardd,
) -> None:
    seen = []
    with WarddClient("good", stub.url) as client:
        result = client.call("forbidden", {}, lambda n, b: seen.append(n) or ("X", {}))
    assert seen == []
    assert result == {
        "name": "Failure",
        "message": {"message": "wardd may not send GetPublicKey during forbidden"},
    }


# The table every relay holds: the Rust relay's test and Connect's assert the same rows.
PINNED_DEVICE_CALLS = {
    "openStore": {"WardSync"},
    "sync": {
        "WardSync",
        "WardVerifyChain",
        "WardRollForward",
        "WardCatchUp",
        "WardChainLinkAck",
    },
    "catchUp": {"WardCatchUp", "WardChainLinkAck"},
    "flush": {
        "WardSync",
        "WardVerifyChain",
        "WardRollForward",
        "WardCatchUp",
        "WardChainLinkAck",
        "WardFlushQueue",
        "WardEntryAck",
    },
    "applyResult": {
        "WardSync",
        "WardVerifyChain",
        "WardRollForward",
        "WardCatchUp",
        "WardChainLinkAck",
    },
    "revert": {
        "WardSync",
        "WardRollback",
        "WardChainLinkAck",
        "WardVerifyChain",
        "WardRollForward",
    },
    "adversarialCatchUpToOlderHead": {"WardCatchUp", "WardChainLinkAck"},
}

WARD_CALLS = [
    "WardSync",
    "WardVerifyChain",
    "WardRollForward",
    "WardCatchUp",
    "WardRollback",
    "WardFlushQueue",
    "WardEntryAck",
    "WardChainLinkAck",
    "WardGetEntry",
]


def test_the_device_call_table_is_the_one_every_relay_holds() -> None:
    assert DEVICE_CALLS == PINNED_DEVICE_CALLS


def _scripted(seen: list) -> t.Callable[[str, dict], tuple[str, dict]]:
    def device(name: str, body: dict) -> tuple[str, dict]:
        seen.append(name)
        return {"WardVerifyChain": "WardAdoptAck"}.get(name, f"{name}Ack"), {}

    return device


@pytest.mark.parametrize(
    "method", [*PINNED_DEVICE_CALLS, "status", "serveEntry", "recoveryTargets"]
)
def test_each_method_reaches_the_device_with_its_own_messages_only(
    stub: StubWardd, method: str
) -> None:
    allowed = PINNED_DEVICE_CALLS.get(method, set())
    seen: list[str] = []
    calls = [{"name": n, "message": {}} for n in WARD_CALLS]
    with WarddClient("good", stub.url) as client:
        out = client.call(method, {"deviceCalls": calls}, _scripted(seen))
    assert seen == [n for n in WARD_CALLS if n in allowed]
    for name, reply in zip(WARD_CALLS, out["replies"]):
        if name not in allowed:
            assert reply == {
                "name": "Failure",
                "message": {"message": f"wardd may not send {name} during {method}"},
            }


@pytest.mark.parametrize(
    "method, asked",
    [
        ("sync", True),
        ("sync", False),
        ("sync", None),
        ("sync", "yes"),
        ("flush", True),
        ("applyResult", True),
        ("revert", True),
    ],
)
def test_a_rejoin_reaches_the_device_only_from_a_sync_asked_to_rejoin(
    stub: StubWardd, method: str, asked: object
) -> None:
    seen: list[str] = []
    rejoin = {
        "name": "WardVerifyChain",
        "message": {"fork_counter": 2, "to_counter": 5},
    }
    with WarddClient("good", stub.url) as client:
        out = client.call(
            method, {"deviceCalls": [rejoin], "rejoin": asked}, _scripted(seen)
        )
    if method == "sync" and asked is True:
        assert seen == ["WardVerifyChain"]
        assert out["replies"][0]["name"] == "WardAdoptAck"
    else:
        assert seen == []
        assert out["replies"][0]["message"] == {
            "message": f"wardd may not send a rejoin during {method} without rejoin: true"
        }


def test_a_verify_chain_without_fork_counter_is_no_rejoin() -> None:
    for method in ("sync", "flush", "applyResult", "revert"):
        for message in ({}, {"fork_counter": None, "to_counter": 3}):
            check_device_call(method, {}, "WardVerifyChain", message)
        with pytest.raises(RuntimeError, match="rejoin"):
            check_device_call(method, {}, "WardVerifyChain", {"fork_counter": 0})
    # the MVP's sync: a catch-up, under every method that syncs
    for method in ("sync", "flush", "applyResult", "catchUp"):
        check_device_call(method, {}, "WardCatchUp", {})
    with pytest.raises(RuntimeError, match="may not send WardCatchUp during revert"):
        check_device_call("revert", {}, "WardCatchUp", {})


def test_an_endless_line_is_refused(stub: StubWardd) -> None:
    with WarddClient("good", stub.url) as client:
        with pytest.raises(WarddError) as e:
            client.call("hostile", {})
    assert e.value.code == "protocol"


def test_a_line_that_is_not_json_is_refused(stub: StubWardd) -> None:
    with WarddClient("good", stub.url) as client:
        with pytest.raises(WarddError) as e:
            client.call("hostile", {"garbage": True})
    assert e.value.code == "protocol"


def test_large_frames_and_error_codes(stub: StubWardd) -> None:
    with WarddClient("good", stub.url) as client:
        out = client.call("echo", {"blob": "y" * 300})
        assert len(out["big"]) == 70000 and out["params"] == {"blob": "y" * 300}
        with pytest.raises(WarddError) as e:
            client.call("refused")
        assert e.value.code == "needs_rejoin"


def test_session_device_maps_names_to_messages_and_back() -> None:
    class Session:
        def call(self, msg: protobuf.MessageType) -> protobuf.MessageType:
            assert isinstance(msg, messages.WardFlushQueue) and msg.max_batch == 4
            return messages.WardEntryRequest(entry_key=b"\x11" * 32)

    device = session_device(Session())  # type: ignore [arg-type]
    assert device("WardFlushQueue", {"max_batch": 4}) == (
        "WardEntryRequest",
        {"entry_key": "11" * 32},
    )
    with pytest.raises(ValueError, match="unknown message"):
        device("NotAMessage", {})


def test_the_provider_converts_wardds_answer_and_sends_the_staged_set(
    stub: StubWardd,
) -> None:
    def serve(conn: _ServerConn, frame: dict) -> None:
        conn.send(
            {
                "id": frame["id"],
                "result": {
                    "sealed_content": "aa",
                    "proof": ["00" * 34],
                    "staged_seen": frame["params"]["staged"],
                },
            }
        )

    stub.scripts["serveEntry"] = serve
    with WarddClient("good", stub.url) as client:
        answer = WarddProvider(client).with_staged([(b"\x01" * 32, b"\x02" * 32)])(
            b"\x03" * 32
        )
    assert answer.leaf is not None and answer.leaf.identity is None
    assert answer.leaf.content == b"\xaa"
    assert answer.proof == [b"\x00" * 34]
    assert stub.received[-1]["params"]["staged"] == [["01" * 32, "02" * 32]]


# --- against the real wardd -------------------------------------------------------------------

SUITE = os.environ.get("WARDD_SUITE_DIR")
TAG_WM_HEAD = b"WARD WM COMMIT v1"
TAG_WM_INIT = b"WARD WM INIT v1"


def _preimage(
    tag: bytes, ward_id: bytes, fc: int, fr: bytes | None, tc: int, tr: bytes | None
) -> bytes:
    empty = ward_trie.EMPTY_ROOT
    return (
        bytes([len(tag)])
        + tag
        + ward_id
        + fc.to_bytes(4, "big")
        + (fr or empty)
        + tc.to_bytes(4, "big")
        + (tr or empty)
    )


class FakeDevice:
    """Just enough of a device for wardd: genuine signatures, a one-entry queue, no checks of
    its own -- the Rust and TS fakes verify the host; this one exists to exercise the binding.
    """

    def __init__(self) -> None:
        self.k_sig = os.urandom(32)
        self.ward_id = _ed25519.publickey_unsafe(self.k_sig)
        self.counter: int = 0
        self.root: bytes | None = None
        self.inflight: int | None = None  # the counter the change in flight would reach
        self.queue: list[tuple[bytes, bytes]] = []  # (entry_key, sealed_content)

    def _sign(self, preimage: bytes) -> bytes:
        return _ed25519.signature_unsafe(preimage, self.k_sig, self.ward_id)

    def call(self, msg: protobuf.MessageType, **_: object) -> protobuf.MessageType:
        if isinstance(msg, messages.WardSync):
            pre = _preimage(
                TAG_WM_INIT,
                self.ward_id,
                self.counter,
                self.root,
                self.counter,
                self.root,
            )
            # the session nonce: this device picks it, and binds its next wm_sig to it
            self.session = os.urandom(32)
            # with the WM's challenge, prove the opening, as the firmware does
            proof = (
                self._sign(
                    b"WARD SESSION OPEN v1"
                    + self.ward_id
                    + msg.wm_challenge
                    + self.session
                )
                if msg.wm_challenge
                else None
            )
            return messages.WardSyncAck(
                nonce=self.session,
                ward_id=self.ward_id,
                counter=self.counter,
                # as the firmware: the root only at genesis (apps/ward/sync.py)
                root=self.root if self.counter == 0 else None,
                head_init_sig=self._sign(pre),
                session_proof=proof,
            )
        if isinstance(msg, messages.WardVerifyChain):
            # the attestation travels with the adoption; this fake adopts the head it names
            assert msg.to_counter is not None
            self.counter, self.root = msg.to_counter, msg.to_root
            if self.inflight is not None and self.counter == self.inflight:
                self.queue.pop(0)
            self.inflight = None
            return messages.WardAdoptAck(counter=self.counter, new_root=self.root)
        if isinstance(msg, messages.WardCatchUp):
            # without a WM: the replica's head, which this fake persists unchecked
            self.counter, self.root = msg.to_counter or 0, msg.to_root
            return messages.WardAdoptAck(counter=self.counter, persisted=True)
        if isinstance(msg, messages.WardFlushQueue):
            if not self.queue:
                return messages.WardLeafAck(remaining=0)
            return messages.WardEntryRequest(entry_key=self.queue[0][0])
        if isinstance(msg, messages.WardEntryAck):
            # the tree is empty in this scenario, so the new root is the one leaf
            entry_key, content = self.queue[0]
            assert msg.proof == [] and msg.witness_entry_key is None
            root = ward_trie.leaf_hash(entry_key, ward_trie.value_digest(content))
            to = self.counter + 1
            self.inflight = to
            wm_sig = self._sign(
                _preimage(TAG_WM_HEAD, self.ward_id, self.counter, self.root, to, root)
                + self.session
            )
            return messages.WardLeafAck(
                entry_key=entry_key,
                sealed_identity=b"\x01" + bytes(28) + b"id",
                sealed_content=content,
                counter=to,
                auth_commit=os.urandom(32),
                wm_sig=wm_sig,
                remaining=len(self.queue) - 1,
            )
        raise AssertionError(f"unexpected {type(msg).__name__}")


@pytest.fixture
def wardd(tmp_path: Path) -> t.Iterator[str]:
    yield from _wardd(tmp_path)


@pytest.fixture
def wardd_without_wm(tmp_path: Path) -> t.Iterator[str]:
    """wardd for firmware built without a WM (the MVP): a sync is a catch-up."""
    yield from _wardd(tmp_path, "--without-wm")


# The pairing token the real wardd is started with.
WARDD_TOKEN = "7a1c4f0e9b2d8a63c5e1f7092b4d6a8ce3f10b5d7a9c2e4f6081a3b5c7d9e2f4"


def _wardd(tmp_path: Path, *extra: str) -> t.Iterator[str]:
    if not SUITE:
        pytest.skip(
            "set WARDD_SUITE_DIR to the trezor-suite checkout to run against real wardd"
        )
    tmp_path.chmod(0o700)
    (tmp_path / "token").write_text(WARDD_TOKEN)
    # wardd takes only a 32-byte hex token, from a file other users cannot read
    (tmp_path / "token").chmod(0o600)
    log = (tmp_path / "wardd.log").open("w")
    # `node --import tsx`, not the tsx binary: that one spawns a child node, and terminating it
    # would orphan the daemon
    proc = subprocess.Popen(
        [
            "node",
            "--import",
            "tsx",
            "packages/wardd/src/cli.ts",
            "--memory",
            "--socket",
            str(tmp_path / "wardd.sock"),
            "--data-dir",
            str(tmp_path),
            "--token-file",
            str(tmp_path / "token"),
            *extra,
        ],
        cwd=SUITE,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    url = str(tmp_path / "wardd.sock")
    for _ in range(100):
        try:
            WarddClient(WARDD_TOKEN, url).close()
            break
        except WarddError:
            time.sleep(0.1)
    else:
        proc.kill()
        pytest.fail(f"wardd did not start: {(tmp_path / 'wardd.log').read_text()}")
    yield url
    proc.terminate()
    proc.wait(10)
    log.close()


def test_against_wardd_sync_flush_status(wardd: str) -> None:
    device = FakeDevice()
    device.queue.append(
        (
            os.urandom(32),
            b"\x01" + bytes(28) + b"bc1q",  # sealed-shaped; never opened
        )
    )
    with WarddClient(WARDD_TOKEN, wardd) as client:
        assert open_store(device, client)["counter"] == 0  # type: ignore [arg-type]
        assert sync(device, client) == {
            "counter": 0,
            "root": None,
            "how": "verifyChain",
        }  # type: ignore [arg-type]
        out = flush(device, client)  # type: ignore [arg-type]
        assert out["counter"] == 1 and out["published"] == 1 and out["remaining"] == 0
        assert device.counter == 1 and device.root is not None
        assert out["root"] == device.root.hex()
        assert status(client)["wmCounter"] == 1


def test_against_wardd_without_wm_sync_is_a_catch_up(wardd_without_wm: str) -> None:
    device = FakeDevice()
    with WarddClient(WARDD_TOKEN, wardd_without_wm) as client:
        assert open_store(device, client)["counter"] == 0  # type: ignore [arg-type]
        # the MVP's sync goes through WardCatchUp, which the relay lets `sync` send
        assert sync(device, client) == {"counter": 0, "root": None, "how": "catchUp"}  # type: ignore [arg-type]
        assert catch_up(device, client)["counter"] == 0  # type: ignore [arg-type]
