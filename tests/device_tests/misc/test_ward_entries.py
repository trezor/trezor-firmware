"""WARD insert, look up and delete on one device, without a WARD Manager, with the host's tree in a
local `WardTrie`.

The device proves every pull against the head it stored. A write is a transition the device
authorises and signs for the host; the host stores it (`ward.apply`) and catches the device up to
it (`ward.catch_up`), which is how the stored head moves.
"""

from __future__ import annotations

import hashlib
import typing as t

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from trezorlib import display_address, exceptions, ward
from trezorlib import messages as m
from trezorlib.debuglink import DebugSession as Session
from trezorlib.debuglink import LayoutContent
from trezorlib.ward_trie import WardTrie

from ...input_flows import InputFlowConfirmAllWarnings
from ...ward_app import (  # noqa: F401  -- ward_app_pinned is an autouse fixture
    ward_app_pinned,
)

# The MVP build's routes: with a WARD Manager, writes need a head the WM attested this session.
pytestmark = [
    pytest.mark.models("core"),
    pytest.mark.altcoin,
    pytest.mark.ward,
    pytest.mark.experimental,
    pytest.mark.ward_wm("without"),
]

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


def _stored(session: Session, store: WardTrie) -> WardTrie:
    """A wallet the device holds a head for: caught up to the host's head, genesis included."""
    ward.catch_up(session, store.counter, store.root(), None, store.links_ending_at)
    return store


def _set(session: Session, store: WardTrie, identifier: bytes, value: bytes) -> str:
    """Write, store the write, and catch the device up to it."""
    result, shown = _run(
        session,
        lambda: ward.set_entry(
            session, APP, identifier, value, ward.store_provider(store)
        ),
    )
    ward.apply(store, result)
    _stored(session, store)
    return shown


def _get(session: Session, store: WardTrie, identifier: bytes) -> str:
    _result, shown = _run(
        session,
        lambda: ward.get_entry(session, APP, identifier, ward.store_provider(store)),
    )
    return shown


def test_ward_insert_then_look_up(session: Session) -> None:
    store = _stored(session, WardTrie())
    shown = _set(session, store, b"addr1", b"label_one")
    assert "Addentry" in shown and "label_one" in shown
    assert store.counter == 1 and len(store) == 1
    # the write is a transition: genesis -> #1, authorised, recorded as the link into the head
    (link,) = store.links
    assert (link.from_counter, link.to_counter) == (0, 1)
    assert link.to_root == store.root() and len(link.auth_commit) == 32
    assert "label_one" in _get(session, store, b"addr1")


def test_ward_update_names_what_it_replaces(session: Session) -> None:
    store = _stored(session, WardTrie())
    _set(session, store, b"addr1", b"label_one")
    shown = _set(session, store, b"addr1", b"label_two")
    assert "Updateentry" in shown and "label_one" in shown and "label_two" in shown
    assert store.counter == 2 and len(store) == 1
    assert "label_two" in _get(session, store, b"addr1")


def test_ward_delete_then_look_up_proves_the_absence(session: Session) -> None:
    store = _stored(session, WardTrie())
    _set(session, store, b"addr1", b"label_one")
    _set(session, store, b"addr2", b"label_two")
    result, shown = _run(
        session,
        lambda: ward.delete_entry(session, APP, b"addr1", ward.store_provider(store)),
    )
    assert "Deleteentry" in shown and "label_one" in shown
    ward.apply(store, result)
    _stored(session, store)
    assert len(store) == 1
    assert "Entrynotfound" in _get(session, store, b"addr1")
    assert "label_two" in _get(session, store, b"addr2")


def test_ward_look_up_of_an_unknown_key_proves_the_absence(session: Session) -> None:
    store = _stored(session, WardTrie())
    _set(session, store, b"addr1", b"label_one")
    assert "Entrynotfound" in _get(session, store, b"other")


def test_ward_refuses_a_host_that_hides_an_entry(session: Session) -> None:
    """The device stored the head with addr1 in it: a host that serves a tree without it cannot
    prove the absence."""
    store = _stored(session, WardTrie())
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
    store = _stored(session, WardTrie())
    _set(session, store, b"addr1", b"label_one")
    ((entry_key, stored),) = store.blobs.items()
    leaf = t.cast(ward.Leaf, stored)
    assert leaf.content is not None
    content = bytearray(leaf.content)
    content[-1] ^= 1
    store.blobs[entry_key] = ward.Leaf(leaf.identity, bytes(content))
    with pytest.raises(exceptions.TrezorFailure):
        ward.get_entry(session, APP, b"addr1", ward.store_provider(store))


def test_ward_delete_of_an_absent_entry_is_no_transition(session: Session) -> None:
    """A proved absence is already deleted: no screen, no counter change, no authorisation."""
    store = _stored(session, WardTrie())
    _set(session, store, b"addr1", b"label_one")
    result = ward.delete_entry(session, APP, b"missing", ward.store_provider(store))
    assert result.auth_commit is None and result.wm_sig is None
    assert ward.sync(session).counter == store.counter == 1


def test_ward_writes_need_a_stored_head(session: Session) -> None:
    """Nothing to derive a write from until the host has caught the device up (genesis too)."""
    with pytest.raises(exceptions.TrezorFailure, match="sync|catch"):
        ward.set_entry(session, APP, b"addr1", b"v", ward.store_provider(WardTrie()))


def _preimage(tag: bytes, ward_id: bytes, link: tuple) -> bytes:
    empty = hashlib.sha256(b"\x02").digest()
    fc, fr, tc, tr = link[:4]
    return (
        bytes([len(tag)])
        + tag
        + ward_id
        + fc.to_bytes(4, "big")
        + (fr or empty)
        + tc.to_bytes(4, "big")
        + (tr or empty)
    )


def test_ward_a_write_is_signed_for_the_host(session: Session) -> None:
    """THE HOST'S ONE CHECK: every step is signed under K_sig, so a host verifies it with `ward_id`
    alone and refuses to store a write no device of this wallet made."""
    store = _stored(session, WardTrie())
    ward_id = ward.sync(session).ward_id
    result, _ = _run(
        session,
        lambda: ward.set_entry(
            session, APP, b"addr1", b"v", ward.store_provider(store)
        ),
    )
    ward.apply(store, result)
    link = store.links[-1]
    assert result.wm_sig is not None
    key = Ed25519PublicKey.from_public_bytes(ward_id)
    key.verify(result.wm_sig, _preimage(b"WARD STEP v2", ward_id, link))


def test_ward_sync_names_the_wallet_and_its_counter(session: Session) -> None:
    store = _stored(session, WardTrie())
    ack = ward.sync(session)
    assert len(ack.ward_id) == 32 and ack.counter == 0
    _set(session, store, b"addr1", b"v")
    assert ward.sync(session).counter == 1


def test_ward_a_queued_change_is_published_by_the_flush(session: Session) -> None:
    """Queued while the host was away, published later: the flush re-derives the change against
    the stored head, the host stores it, and the catch-up settles it."""
    store = _stored(session, WardTrie())
    _run(session, lambda: ward.queue_set_entry(session, APP, b"addr1", b"queued"))
    result, _ = _run(
        session, lambda: ward.flush_queue(session, ward.store_provider(store))
    )
    ward.apply(store, result)
    _stored(session, store)
    assert store.counter == 1
    assert "queued" in _get(session, store, b"addr1")
    assert not ward.queue_get_entry(session, APP, b"addr1").pending


def test_ward_requires_app_id_and_identifier(session: Session) -> None:
    store = _stored(session, WardTrie())
    with pytest.raises(exceptions.TrezorFailure, match="required"):
        ward.set_entry(session, "", b"addr1", b"v", ward.store_provider(store))
    with pytest.raises(exceptions.TrezorFailure, match="required"):
        ward.get_entry(session, APP, b"", ward.store_provider(store))


def test_ward_pin_keeps_a_verified_copy_on_the_device(session: Session) -> None:
    """A pin keeps the entry as proved against the stored head, so it reads offline later."""
    store = _stored(session, WardTrie())
    _set(session, store, b"addr1", b"label_one")
    _run(
        session,
        lambda: ward.pin_cached_entry(
            session, APP, b"addr1", ward.store_provider(store)
        ),
    )
    kept = ward.queue_get_entry(session, APP, b"addr1")
    assert not kept.missing and not kept.pending
    assert kept.value == b"label_one"


ADDRESS = "bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4"


def _show(session: Session, provider) -> str:
    _result, shown = _run(
        session,
        lambda: display_address.show_address(
            session, ADDRESS, app_id=APP, provider=provider
        ),
    )
    return shown


def test_ward_display_address_shows_a_proven_label(session: Session) -> None:
    """Pulled and proved against the stored head -- and said to be NOT checked as current,
    since without a WARD Manager nothing proves the head is the latest."""
    store = _stored(session, WardTrie())
    _set(session, store, ADDRESS.encode(), b"alice-savings")
    shown = _show(session, ward.store_provider(store))
    assert "alice-savings" in shown and "notcheckedascurrent" in shown.lower()


def test_ward_display_address_without_a_stored_head_uses_the_device_store(
    session: Session,
) -> None:
    """With no stored head there is nothing to prove against, so nothing is pulled: a queued
    label comes from the device's own store, and says it is not published yet."""

    def refuse(_entry_key: bytes) -> ward.Answer:
        raise AssertionError("a device with no stored head must not pull")

    _run(
        session,
        lambda: ward.queue_set_entry(session, APP, ADDRESS.encode(), b"alice-savings"),
    )
    shown = _show(session, refuse)
    assert "alice-savings" in shown and "notpublishedyet" in shown.lower()


@pytest.mark.ward_wm("without")
def test_ward_persisting_without_a_manager_is_not_a_setting(session: Session) -> None:
    """Without a WARD Manager catch-up always persists, so there is nothing to allow."""
    with pytest.raises(exceptions.TrezorFailure, match="no WARD Manager"):
        ward.set_persist_without_wm(session, True)


@pytest.mark.ward_wm("with")
def test_ward_persisting_without_the_manager_is_held_to_allow(session: Session) -> None:
    """Allowing names its cost on a held screen; withdrawing only makes the device stricter, so it
    asks nothing."""
    screens = _Screens()
    with session.test_ctx as ctx:
        ctx.set_expected_responses(
            [m.ButtonRequest(name="ward_persist_without_wm"), m.Success]
        )
        ctx.set_input_flow(InputFlowConfirmAllWarnings(session, screens.on_page).get())
        ward.set_persist_without_wm(session, True)
    assert "keepstatewithoutwm" in screens.text.lower()

    with session.test_ctx as ctx:
        ctx.set_expected_responses([m.Success])
        ward.set_persist_without_wm(session, False)
