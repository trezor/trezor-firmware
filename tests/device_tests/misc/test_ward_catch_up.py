"""WARD catch-up: another device of the wallet follows the authorised transitions to the head.

The first device writes through a host (`WardTrie`), which records each write's transition and
catches the device up to it. The same seed loaded again after a wipe is another device of the
wallet, at genesis: it walks the host's links back from the head the host names and must land on
its own head. Without a WARD Manager the head it reaches is persisted.
"""

from __future__ import annotations

import pytest

from trezorlib import debuglink, device, exceptions, ward
from trezorlib.debuglink import DebugSession as Session
from trezorlib.debuglink import LayoutContent
from trezorlib.debuglink import TrezorTestContext as Client
from trezorlib.ward_trie import WardTrie

from ...input_flows import InputFlowConfirmAllWarnings

# The MVP build's routes: with a WARD Manager, writes need a head the WM attested this session.
pytestmark = [
    pytest.mark.models("core"),
    pytest.mark.altcoin,
    pytest.mark.ward,
    pytest.mark.experimental,
    pytest.mark.ward_wm("without"),
]

APP = "TEST"
MNEMONIC = " ".join(["all"] * 12)


def _run(session: Session, call) -> tuple[ward.WardResult, str]:
    pages: list[str] = []

    def on_page(layout: LayoutContent) -> None:
        pages.append(layout.title() + " " + layout.text_content())

    with session.test_ctx as ctx:
        ctx.set_input_flow(InputFlowConfirmAllWarnings(session, on_page).get())
        result = call()
    return result, "".join(" ".join(pages).split())


def _set(session: Session, store: WardTrie, identifier: bytes, value: bytes) -> None:
    result, _ = _run(
        session,
        lambda: ward.set_entry(
            session, APP, identifier, value, ward.store_provider(store)
        ),
    )
    ward.apply(store, result)
    ward.catch_up(session, store.counter, store.root(), None, store.links_ending_at)


def _get(session: Session, store: WardTrie, identifier: bytes) -> str:
    return _run(
        session,
        lambda: ward.get_entry(session, APP, identifier, ward.store_provider(store)),
    )[1]


def _another_device(client: Client) -> Session:
    """The same wallet on a device that never saw it: wiped, the seed loaded again."""
    device.wipe(client.get_session())
    debuglink.load_device(
        client.get_seedless_session(),
        mnemonic=MNEMONIC,
        pin=None,
        passphrase_protection=False,
        label="test",
    )
    # WARD messages are experimental, and the wipe turned that off again
    device.apply_settings(client.get_seedless_session(), experimental_features=True)
    return client.get_session()


def _written(client: Client) -> WardTrie:
    """Three transitions by the first device: addr1, addr2, then addr1 again."""
    store = WardTrie()
    session = client.get_session()
    ward.catch_up(session, 0, None, None, store.links_ending_at)
    _set(session, store, b"addr1", b"label_one")
    _set(session, store, b"addr2", b"label_two")
    _set(session, store, b"addr1", b"label_three")
    assert store.counter == 3 and len(store.links) == 3
    return store


def test_ward_another_device_catches_up_and_reads(client: Client) -> None:
    store = _written(client)
    session = _another_device(client)

    ack = ward.catch_up(
        session, store.counter, store.root(), None, store.links_ending_at
    )
    assert ack.counter == 3 and ack.persisted
    assert "label_three" in _get(session, store, b"addr1")
    assert "label_two" in _get(session, store, b"addr2")
    # its head is the wallet's now: it writes on top of the other device's changes
    _set(session, store, b"addr3", b"label_four")
    assert store.counter == 4


def test_ward_catch_up_at_the_stored_head_is_a_no_op(client: Client) -> None:
    store = _written(client)
    session = client.get_session()
    assert (
        ward.catch_up(session, 3, store.root(), None, store.links_ending_at).counter
        == 3
    )
    with pytest.raises(exceptions.TrezorFailure, match="another tree"):
        ward.catch_up(session, 3, bytes(32), None, store.links_ending_at)


def test_ward_catch_up_refuses_an_older_head(client: Client) -> None:
    store = _written(client)
    older = store.links[0]
    with pytest.raises(exceptions.TrezorFailure, match="older than"):
        ward.catch_up(
            client.get_session(),
            older.to_counter,
            older.to_root,
            None,
            store.links_ending_at,
        )


def test_ward_catch_up_refuses_a_forged_link(client: Client) -> None:
    store = _written(client)
    session = _another_device(client)

    def forged(to_counter: int, to_root: bytes | None, limit: int) -> list:
        links = store.links_ending_at(to_counter, to_root, limit)
        fc, fr, tc, tr, mac = links[0][:5]
        return [(fc, fr, tc, tr, bytes(b ^ 1 for b in mac))] + links[1:]

    with pytest.raises(exceptions.TrezorFailure, match="not authorised"):
        ward.catch_up(session, store.counter, store.root(), None, forged)


def test_ward_catch_up_refuses_a_head_the_host_cannot_reach(client: Client) -> None:
    store = _written(client)
    session = _another_device(client)
    with pytest.raises(exceptions.TrezorFailure, match="cannot continue the chain"):
        ward.catch_up(session, store.counter, bytes(32), None, store.links_ending_at)
