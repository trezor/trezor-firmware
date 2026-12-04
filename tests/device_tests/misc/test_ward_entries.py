"""WARD insert, look up and delete on one device, with the host's tree in a local `WardTrie`.

The device proves every pull against the head it stored and adopts the root of its own write;
the host stores each leaf it returns (`ward.apply`).
"""

from __future__ import annotations

import typing as t

import pytest

from trezorlib import exceptions, ward
from trezorlib.debuglink import DebugSession as Session
from trezorlib.debuglink import LayoutContent
from trezorlib.ward_trie import WardTrie

from ...input_flows import InputFlowConfirmAllWarnings

pytestmark = [pytest.mark.models("core"), pytest.mark.altcoin]

APP = "TEST"


class _Screens:
    """What the confirmed screens showed, squashed: text wraps differently per model."""

    def __init__(self) -> None:
        self.pages: list[str] = []

    def on_page(self, layout: LayoutContent) -> None:
        self.pages.append(layout.title() + " " + layout.text_content())

    @property
    def text(self) -> str:
        return "".join(" ".join(self.pages).split())


def _run(session: Session, call) -> tuple[ward.WardResult, str]:
    screens = _Screens()
    with session.test_ctx as ctx:
        ctx.set_input_flow(InputFlowConfirmAllWarnings(session, screens.on_page).get())
        result = call()
    return result, screens.text


def _set(session: Session, store: WardTrie, identifier: bytes, value: bytes) -> str:
    result, shown = _run(
        session,
        lambda: ward.set_entry(
            session, APP, identifier, value, ward.store_provider(store)
        ),
    )
    ward.apply(store, result)
    return shown


def _get(session: Session, store: WardTrie, identifier: bytes) -> str:
    _result, shown = _run(
        session,
        lambda: ward.get_entry(session, APP, identifier, ward.store_provider(store)),
    )
    return shown


def test_ward_insert_then_look_up(session: Session) -> None:
    store = WardTrie()
    shown = _set(session, store, b"addr1", b"label_one")
    assert "Addentry" in shown and "label_one" in shown
    assert store.counter == 1 and len(store) == 1
    # the write is a transition: genesis -> #1, authorised, recorded as the link into the head
    (link,) = store.links
    assert (link.from_counter, link.to_counter) == (0, 1)
    assert link.to_root == store.root() and len(link.auth_commit) == 32
    assert "label_one" in _get(session, store, b"addr1")


def test_ward_update_names_what_it_replaces(session: Session) -> None:
    store = WardTrie()
    _set(session, store, b"addr1", b"label_one")
    shown = _set(session, store, b"addr1", b"label_two")
    assert "Updateentry" in shown and "label_one" in shown and "label_two" in shown
    assert store.counter == 2 and len(store) == 1
    assert "label_two" in _get(session, store, b"addr1")


def test_ward_delete_then_look_up_proves_the_absence(session: Session) -> None:
    store = WardTrie()
    _set(session, store, b"addr1", b"label_one")
    _set(session, store, b"addr2", b"label_two")
    result, shown = _run(
        session,
        lambda: ward.delete_entry(session, APP, b"addr1", ward.store_provider(store)),
    )
    assert "Deleteentry" in shown and "label_one" in shown
    ward.apply(store, result)
    assert len(store) == 1
    assert "Entrynotfound" in _get(session, store, b"addr1")
    assert "label_two" in _get(session, store, b"addr2")


def test_ward_look_up_of_an_unknown_key_proves_the_absence(session: Session) -> None:
    store = WardTrie()
    _set(session, store, b"addr1", b"label_one")
    assert "Entrynotfound" in _get(session, store, b"other")


def test_ward_refuses_a_host_that_hides_an_entry(session: Session) -> None:
    """The device stored the head with addr1 in it: a host that serves a tree without it cannot
    prove the absence."""
    store = WardTrie()
    _set(session, store, b"addr1", b"label_one")
    _set(session, store, b"addr2", b"label_two")
    entry_key = next(iter(store.blobs))
    hiding = WardTrie()
    for key, leaf in store.blobs.items():
        if key != entry_key:
            hiding.set(key, leaf)
    with pytest.raises(exceptions.TrezorFailure, match="match the trusted root"):
        ward.get_entry(session, APP, b"addr1", ward.store_provider(hiding))
    with pytest.raises(exceptions.TrezorFailure, match="match the trusted root"):
        ward.get_entry(session, APP, b"addr2", ward.store_provider(hiding))


def test_ward_refuses_a_tampered_leaf(session: Session) -> None:
    store = WardTrie()
    _set(session, store, b"addr1", b"label_one")
    ((entry_key, stored),) = store.blobs.items()
    leaf = t.cast(ward.Leaf, stored)
    assert leaf.content is not None
    content = bytearray(leaf.content)
    content[-1] ^= 1
    store.blobs[entry_key] = ward.Leaf(leaf.identity, bytes(content))
    with pytest.raises(exceptions.TrezorFailure):
        ward.get_entry(session, APP, b"addr1", ward.store_provider(store))


def test_ward_delete_of_an_absent_entry_is_refused(session: Session) -> None:
    store = WardTrie()
    _set(session, store, b"addr1", b"label_one")
    with pytest.raises(exceptions.TrezorFailure, match="no such entry"):
        ward.delete_entry(session, APP, b"missing", ward.store_provider(store))


def test_ward_requires_app_id_and_identifier(session: Session) -> None:
    store = WardTrie()
    with pytest.raises(exceptions.TrezorFailure, match="required"):
        ward.set_entry(session, "", b"addr1", b"v", ward.store_provider(store))
    with pytest.raises(exceptions.TrezorFailure, match="required"):
        ward.get_entry(session, APP, b"", ward.store_provider(store))
