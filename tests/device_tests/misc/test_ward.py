# This file is part of the Trezor project.
#
# Copyright (C) 2012-2019 SatoshiLabs and contributors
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

"""WARD: sealed two-part leaf, PULL-only, keyed path.

The device holds nothing. It derives an opaque 32-byte `entry_key` from a seed the host
does not have, asks the host for the leaf at THAT path, and displays what comes back. The
host's store is keyed by the opaque key and holds two sealed blobs -- no identifier and no
value anywhere in it.

Once the device holds a root (adopted in a sync round: the WM attests a head, and the device
walks the authorised links back from it to its own), the host must PROVE its answers: a present
leaf comes with a membership proof, an absent one with a witness. That is what finally
makes a stale or suppressed entry detectable.

These tests assert six separable things:
  - the pull happens, and names only the opaque key (protocol);
  - the key is the RIGHT one, i.e. the actual HMAC of the scope (crypto, via the
    test-only oracle in `tests/ward_keys.py`);
  - a leaf the device built survives a round trip through the host and decodes back to
    the same value (framing);
  - what the host holds reveals nothing, and a leaf that was tampered with or served from
    another path is REJECTED (confidentiality and authenticity);
  - a stale leaf or an unproved denial is REJECTED against the trusted root (freshness);
  - the screen warns when the read is NOT backed by this session's WM attestation -- no
    sync yet, or a write signed since -- and stays plain once it is (UI).

The host never builds a leaf -- it cannot, having none of the keys -- so entries are
created by asking the device, which is also how a real host must work.
"""

import pytest

from trezorlib import exceptions, ward
from trezorlib import messages as m
from trezorlib.debuglink import DebugSession as Session
from trezorlib.debuglink import LayoutContent, TrezorTestContext

from ...input_flows import InputFlowConfirmAllWarnings

# The role fixture, and the reject flow it lives beside: the device pins ONE app for WARD, on a held
# confirmation, and none of the tests in this file are about that -- so the role is taken once,
# before each test body, and the sequences below stay about what they were written for. See
# `tests/ward_app.py`.
from ...ward_app import (  # noqa: F401  -- ward_app_pinned is an autouse fixture
    reject_flow,
    session_switch_prefix,
    ward_app_pinned,
)
from ...ward_keys import (
    EMPTY_ROOT,
    TAG_COMMIT,
    TAG_REVERT,
    TAG_STEP,
    TAG_WM_HEAD,
    TAG_WM_REVERT,
    auth_commit,
    bip39_seed,
    derive_k_auth,
    derive_k_data,
    derive_k_ident,
    derive_k_path,
    derive_k_sig,
    derive_ward_id,
    open_content,
    open_identity,
    seal_content,
    seal_identity,
    session_proof,
    transition_preimage,
    unpack_content,
    unpack_identity,
    verify_wm_sig,
)
from ...ward_keys import entry_key as expected_entry_key
from ...ward_keys import wm_sig as oracle_wm_sig
from ...ward_trie import TransitionLog, WardTrie, addr_bit
from ...ward_wm import MockWM

# WARD tests: skipped on a firmware built without WARD (`--ward`) or Bitcoin-only, where every
# WARD message is unknown. A test without a `ward_wm` marker also needs a WM build; see
# `_check_ward_wm` in tests/conftest.py.
pytestmark = [pytest.mark.ward, pytest.mark.experimental]

_APP = "TEST"

# The device under test is set up with the default mnemonic and no passphrase
# (`SetupParams` in tests/conftest.py), so the oracle can reproduce its keys.
_MNEMONIC = " ".join(["all"] * 12)
_SEED = bip39_seed(_MNEMONIC)
_K_PATH = derive_k_path(_SEED)
_K_IDENT = derive_k_ident(_SEED)
_K_DATA = derive_k_data(_SEED, _APP)
_K_AUTH = derive_k_auth(_SEED)

# A fixed wall-clock base for attestations. The device has no clock; it only ever compares
# what it was told last with what it is being told now.
_T0 = 1_700_000_000
# Mirrors `apps.ward.transition.MAX_BATCH`: the most changes one transition may carry.
_MAX_BATCH = 8
_WARD_ID = derive_ward_id(_SEED)


class _Recorded:
    """Everything a confirm screen showed, accumulated page by page.

    Title and body are kept APART because `text_content()` does not include the title --
    asserting a title against the body silently never matches, and worse, a loose
    substring can match the body by accident (`"add"` is inside `"addr1"`, which made an
    add/update assertion pass for any title at all). Titles are matched as whole phrases
    against `title`, values against `text`.

    Paging is delegated to `InputFlowConfirmAllWarnings`, which knows how each layout
    advances -- notably T3W1 clicks OK while the others swipe up (see
    `DebugUI._paginate_and_confirm`). Hand-rolling `swipe_up()` here read page one twice
    on T3W1, so anything below the fold went unasserted.
    """

    def __init__(self) -> None:
        self._titles: list[str] = []
        self._texts: list[str] = []
        # Set by helpers that also want the ack back, e.g. `_offline_read` -- the screen and the
        # message are two halves of the same answer and asserting one without the other has
        # already let a wrong flag through.
        self.ack = None

    def on_page(self, layout: LayoutContent) -> None:
        self._titles.append(layout.title())
        self._texts.append(layout.text_content())

    @property
    def title(self) -> str:
        """Every page's title, lowercased -- titles are ours to spell, so case is noise."""
        return "\n".join(self._titles).lower()

    @property
    def text(self) -> str:
        """Every page's body, case preserved -- values under test are case-sensitive."""
        return "\n".join(self._texts)

    @property
    def squashed(self) -> str:
        """The body with all whitespace removed.

        A value long enough to WRAP gets a space inserted mid-token by the layout --
        `from_another_device` renders as `from_another_d evice` -- so a substring match on
        `text` fails for a reason that has nothing to do with what was shown.
        `text_content()` repairs hyphen-broken words but not plain wraps.

        Match VALUES here; match prose in `text`, where the spacing is the point.
        """
        return "".join("".join(self._texts).split())


def _expected(br_name: str, final=m.Success) -> list:
    """The full PULL round: the device asks for the entry, we answer, then it confirms.

    Pinning the sequence is what proves the pull happened at the protocol level; the
    screen assertions only prove what was rendered. A read ends in Success; a write or
    delete ends in WardLeafAck, because the host needs the leaf the device built.
    """
    return [
        m.WardEntryRequest,
        m.ButtonRequest(name=br_name),
        final,
    ]


def _write(
    session: Session, store: WardTrie, call, br_name: str, switched: bool = False
) -> tuple:
    """Run a write/delete, walking its screen, and return (result, recorder).

    `switched` when the caller has been using ANOTHER session since this one last spoke -- see
    `session_switch_prefix`, which is about protocol v1 and not about WARD.
    """
    rec = _Recorded()
    with session.test_ctx as ctx:
        ctx.set_expected_responses(
            (session_switch_prefix() if switched else [])
            + _expected(br_name, m.WardLeafAck)
        )
        ctx.set_input_flow(
            InputFlowConfirmAllWarnings(session, on_page=rec.on_page).get()
        )
        res = call(ward.store_provider(store))
    return res, rec


def _read(session: Session, store: WardTrie, call) -> tuple:
    """Run a read, walking its screen, and return (result, recorder)."""
    rec = _Recorded()
    with session.test_ctx as ctx:
        ctx.set_expected_responses(_expected("ward_get_entry"))
        ctx.set_input_flow(
            InputFlowConfirmAllWarnings(session, on_page=rec.on_page).get()
        )
        res = call(ward.store_provider(store))
    return res, rec


def _wm_for(store: WardTrie) -> MockWM:
    """The ONE WM this store's wallet talks to, created on first use.

    ONE WM PER WALLET, because the WM checks the predecessor against the head it holds and archives
    the attestations a rollback needs; a throwaway WM per round would lose both.

    Tests that WANT a different WM say so explicitly, by constructing one -- an impostor with its
    own seed, or a standby in a failover.
    """
    wm = getattr(store, "_wm", None)
    if wm is None:
        wm = MockWM()
        store._wm = wm
    return wm


def _sync_challenge(session: Session, wm: MockWM):
    wallet = ward.sync(session).ward_id
    return ward.sync(session, wm.challenge(wallet))


def _head_init_for(counter: int, root):
    """The opening-head authorisation a connect host relays from `WardSyncAck`.

    A WM with no record of this wallet has nothing to compare against, so the first head it holds
    must be supplied by the device and signed. In production this comes off `WardSyncAck`; here
    the oracle mints it, which is the same statement made by the same key.
    """
    from ...ward_keys import head_init_sig as _oracle_head_init

    return _oracle_head_init(derive_k_sig(_SEED), _WARD_ID, counter, root)


def _publish(wm: MockWM, res, store: WardTrie) -> None:
    """Hand the WM what the write produced, WITH the device's authorisation for it.

    A real host does exactly this: the device is the counter authority, and the WM takes the
    advance only from a party that can prove a holder of this wallet's K_sig authorised it.
    Skipping the publish means the write never takes effect -- the device's head simply does not
    move -- and skipping the SIGNATURE means the WM refuses it outright, which is the property
    `wm_sig` exists for.

    THE AUTHENTICATED PATH, deliberately, because this is where connect-mode `wm_sig` gets
    exercised at all. `MockWM.force_head` would also work and would test nothing:
    it is there for fixtures standing in for history, not for a write this test just made.
    """
    # THE WHOLE STEP, not just the head it reaches. Both roots are the host's own -- it derived
    # them by applying the leaf the device handed back -- and the predecessor is what the WM
    # checks the predecessor against.
    root = store.root()
    from_counter, from_root = _step_into(store, res.counter, root)
    wm.advance(
        _WARD_ID,
        from_counter,
        from_root,
        res.counter,
        root,
        res.wm_sig,
        _T0 + res.counter,
    )


def _go_online(
    session: Session,
    store: WardTrie,
    wm: "MockWM | None" = None,
) -> MockWM:
    """Bring the session out of offline mode by completing one sync round.

    RETURNS THE WM IT USED, whether it was given one or made one, so a test that then publishes a
    `wm_sig` can reach the WM that checks the predecessor against it rather than have it swallowed
    here.

    A SESSION STARTS OFFLINE and stays there until an adoption succeeds -- the device has no
    reason to believe anything it holds is current before then. Offline, `WardGetEntry` and
    `WardSetEntry` REFUSE (the local store has its own requests now), so any test that means to
    exercise the host path has to sync first. A real host does this on connect; the tests simply
    have to say so.

    Adopting the head the host already holds, at the counter it already has, so this changes
    no state -- it only tells the device that what it has is confirmed.
    """
    wm = wm or _wm_for(store)
    _attest(session, wm, store)
    return wm


def _seed(
    session: Session,
    store: WardTrie,
    identifier: bytes,
    value: bytes,
) -> bytes:
    """Create an entry the only way a host can: ask the device to build the leaf.

    The host cannot synthesise one -- that is the point of the device being the encoder --
    so every fixture below goes through a real confirmed write.

    The write alone does not move the device's head: since commit-on-WM-confirmation, only
    an attestation does. So seeding an entry means sync, write, apply, and then run the round
    again -- which is what a real host does too, and why it is folded in here rather than
    repeated at eighty call sites.

    The LEADING round is what makes the write possible at all: offline, `WardSetEntry` refuses,
    because with no host to pull from there is no current state to derive a root against. Holding
    the change instead is `WardQueueSetEntry`, a different request with a different ack.
    """
    _go_online(session, store)
    res, _rec = _write(
        session,
        store,
        lambda p: ward.set_entry(session, _APP, identifier, value, p),
        "ward_set_entry",
    )
    ward.apply(store, res)
    _confirm(session, store)
    return res.entry_key


def _confirm(
    session: Session,
    store: WardTrie,
    wm: "MockWM | None" = None,
) -> None:
    """Run the WM round that makes the device adopt the head the host now holds.

    The store's own WM is used unless the test names one -- see `_wm_for`.
    """
    wm = wm or _wm_for(store)
    _attest(session, wm, store)
    return wm


# --- the keyed path --------------------------------------------------------------


@pytest.mark.models("core")
def test_ward_pull_names_only_the_opaque_key(session: Session):
    """The request must carry a 32-byte key and NOTHING that reveals the entry."""
    _go_online(session, WardTrie())
    identifier = b"addr1"
    asked: list[bytes] = []

    def provider(entry_key: bytes):
        asked.append(entry_key)
        return ward.Answer()

    rec = _Recorded()
    with session.test_ctx as ctx:
        ctx.set_expected_responses(_expected("ward_get_entry"))
        ctx.set_input_flow(
            InputFlowConfirmAllWarnings(session, on_page=rec.on_page).get()
        )
        ward.get_entry(session, _APP, identifier, provider)

    assert len(asked) == 1
    key = asked[0]
    assert len(key) == 32
    assert identifier not in key
    assert _APP.encode() not in key


@pytest.mark.models("core")
def test_ward_pull_key_is_the_expected_hmac(session: Session):
    """The key is not merely opaque, it is the RIGHT 32 bytes.

    Computed independently from the device's known test seed -- see the warning in
    tests/ward_keys.py about why only a test may do this. A device that derived from the
    wrong SLIP-21 label, or built the scope differently, would still pass every other
    test in this file while putting every entry at the wrong path.
    """
    _go_online(session, WardTrie())
    res, _rec = _read(
        session, WardTrie(), lambda p: ward.get_entry(session, _APP, b"addr1", p)
    )
    assert res.entry_key == expected_entry_key(_K_PATH, _APP, b"addr1")


@pytest.mark.models("core")
def test_ward_pull_key_is_deterministic_and_domain_separated(session: Session):
    """Same (app_id, identifier) -> same key; different app_id -> different key.

    Determinism is what makes the store usable at all; domain separation is what stops
    one app's entry from resolving another's. Both are observable from the host side
    without any knowledge of the seed.
    """
    _go_online(session, WardTrie())
    keys = [
        _read(
            session,
            WardTrie(),
            lambda p, a=app: ward.get_entry(session, a, b"addr1", p),
        )[0].entry_key
        for app in (_APP, _APP, "OTHER")
    ]
    first, again, other = keys
    assert first == again
    assert first != other


# --- the leaf ---------------------------------------------------------------------


@pytest.mark.models("core")
def test_ward_leaf_round_trips_through_the_host(session: Session):
    """A leaf the device built, stored verbatim by the host, decodes back to the same
    value when the device reads it again.

    This is the framing assertion: it would fail on any disagreement between the
    device's encode and decode paths, or on the host mangling what it stored.
    """
    store = WardTrie()
    key = _seed(session, store, b"addr1", b"Petr_label")

    assert list(store.blobs) == [key]
    _res, rec = _read(
        session, store, lambda p: ward.get_entry(session, _APP, b"addr1", p)
    )
    assert "Petr_label" in rec.text


@pytest.mark.models("core")
def test_ward_leaf_is_sealed_and_hides_what_it_holds(session: Session):
    """What the host ends up holding must reveal neither the identifier nor the value.

    This is the confidentiality property, asserted on the actual stored bytes rather than
    inferred from the scheme byte -- a build that set it while forgetting to seal would pass
    a weaker check.
    """
    store = WardTrie()
    key = _seed(session, store, b"addr1", b"Petr_label")
    leaf = store.blobs[key]

    # both parts sealed: scheme 0x01 (AES-256-GCM), a 12-byte nonce and a 16-byte tag
    for part in (leaf.identity, leaf.content):
        assert part[0] == 0x01 and len(part) >= 1 + 12 + 16

    blob = leaf.identity + leaf.content
    assert b"addr1" not in blob
    assert b"Petr_label" not in blob
    assert _APP.encode() not in blob


@pytest.mark.models("core")
def test_ward_sealed_leaf_really_contains_the_preimage(session: Session):
    """...and it is genuinely the right plaintext under there, not just opaque bytes.

    Opened with the test-only oracle; a real host holds neither key. The identity part
    has no reader on the device either -- it already knows the identifier, having derived
    the path from it -- so this is currently the only thing that looks inside it. It is
    populated now so the leaf reaches its final shape before anything hashes it.
    """
    store = WardTrie()
    key = _seed(session, store, b"addr1", b"Petr_label")
    leaf = store.blobs[key]

    identity = open_identity(_K_IDENT, key, leaf.identity)
    assert unpack_identity(identity) == (b"addr1", _APP.encode(), 0)
    assert expected_entry_key(_K_PATH, _APP, b"addr1") == key

    content = open_content(_K_DATA, key, leaf.content)
    entry_type, c_leaf, value = unpack_content(content)
    assert (entry_type, value) == ("address", b"Petr_label")
    # the leaf is stamped with the counter it was written at, so a later per-leaf
    # staleness check has something to compare; nothing reads it yet
    assert c_leaf >= 1


def _export(session: Session, app_id: str) -> bytes:
    """`WardExportKeys`, its held screen confirmed."""
    with session.test_ctx as ctx:
        ctx.set_expected_responses(
            [m.ButtonRequest(name="ward_export_keys"), m.WardExportKeysAck]
        )
        ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
        return ward.export_keys(session, app_id)


@pytest.mark.models("core")
def test_ward_exported_key_opens_its_applications_values_and_no_others(
    session: Session,
):
    """F5.3: the released key is exactly K_data(app), and a host holding it opens the leaves that
    application wrote -- the bytes the host stores, with no device -- while another application's
    leaf does not open under it, and its own key opens only its own leaf."""
    store = WardTrie()
    mine = _seed(session, store, b"addr1", b"Petr_label")
    _go_online(session, store)
    res, _rec = _write(
        session,
        store,
        lambda p: ward.set_entry(session, "OTHER", b"addr1", b"other_label", p),
        "ward_set_entry",
    )
    ward.apply(store, res)
    _confirm(session, store)
    theirs = res.entry_key

    key = _export(session, _APP)
    assert key == derive_k_data(_SEED, _APP)

    opened = ward.open_released(key, mine, store.blobs[mine].content)
    assert (opened.entry_type, opened.value) == ("address", b"Petr_label")
    assert opened.c_leaf >= 1
    with pytest.raises(ValueError):
        ward.open_released(key, theirs, store.blobs[theirs].content)
    # moved to another path, the part does not open either: the AAD binds it to its entry_key
    with pytest.raises(ValueError):
        ward.open_released(key, theirs, store.blobs[mine].content)

    other = _export(session, "OTHER")
    assert other != key
    assert ward.open_released(other, theirs, store.blobs[theirs].content).value == (
        b"other_label"
    )


@pytest.mark.models("core")
def test_ward_key_export_declined_releases_nothing(session: Session):
    """The release is the user's: declining the held screen releases no key."""

    def decline():
        yield
        session.debug.press_no()

    with pytest.raises(exceptions.Cancelled), session.test_ctx as ctx:
        ctx.set_input_flow(decline)
        ward.export_keys(session, _APP)


@pytest.mark.models("core")
@pytest.mark.parametrize("app_id", ["", "TE\x00ST"])
def test_ward_key_export_refuses_a_malformed_app_id(session: Session, app_id: str):
    """An empty or NUL-split name is refused before any screen: no entry is sealed under it."""
    with pytest.raises(exceptions.TrezorFailure, match="app_id"):
        ward.export_keys(session, app_id)


@pytest.mark.models("core")
def test_ward_content_is_sealed_under_its_application_key_only(session: Session):
    """The content is sealed under K_data(app) of the application that wrote it: neither
    another application's key nor the retired global ["ward", "K_data"] opens it, so a key
    released for one application (F5.3) reads that application's values and nothing else."""
    from cryptography.exceptions import InvalidTag

    from ...ward_keys import slip21_key

    store = WardTrie()
    key = _seed(session, store, b"addr1", b"Petr_label")
    content = store.blobs[key].content
    assert unpack_content(open_content(derive_k_data(_SEED, _APP), key, content))[
        2
    ] == (b"Petr_label")
    for other in (
        derive_k_data(_SEED, "OTHER"),
        slip21_key(_SEED, [b"ward", b"K_data"]),
    ):
        with pytest.raises(InvalidTag):
            open_content(other, key, content)


@pytest.mark.models("core")
def test_ward_sealed_part_is_bound_to_its_path(session: Session):
    """A leaf cannot be served for another entry's path.

    The AAD no longer names the path; the trie does: the leaf hash commits to the path and
    the sealed content together, so a host answering a request for one entry with another
    entry's leaf and genuine proof is refused against the root.
    """
    store = WardTrie()
    key = _seed(session, store, b"addr1", b"Petr_label")

    def swapped(_entry_key: bytes) -> ward.Answer:
        return ward.Answer(leaf=store.blobs[key], proof=store.membership_proof(key))

    with pytest.raises(exceptions.TrezorFailure, match="trusted root"):
        ward.get_entry(session, _APP, b"addr2", swapped)


@pytest.mark.models("core")
def test_ward_delete_returns_a_leaf_with_both_parts_empty(session: Session):
    """A full delete, not a tombstone: the host removes the record entirely.

    The reference keeps the identity part alive on delete, which leaves behind a record
    of which entries once existed.
    """
    store = WardTrie()
    key = _seed(session, store, b"addr1", b"doomed")

    res, _rec = _write(
        session,
        store,
        lambda p: ward.delete_entry(session, _APP, b"addr1", p),
        "ward_delete_entry",
    )
    assert res.entry_key == key
    assert res.leaf is not None
    # An empty sealed_content is the delete marker; a delete carries no identity either.
    assert not res.leaf.content
    assert not res.leaf.identity

    ward.apply(store, res)
    _confirm(session, store)
    assert len(store) == 0


def _delete(session: Session, store: WardTrie, identifier: bytes) -> None:
    res, _rec = _write(
        session,
        store,
        lambda p: ward.delete_entry(session, _APP, identifier, p),
        "ward_delete_entry",
    )
    ward.apply(store, res)
    # the device adopts only the root it derived itself, so this is the DEVICE's root too
    _confirm(session, store)


@pytest.mark.models("core")
def test_ward_add_then_delete_from_genesis_is_the_empty_tree(session: Session):
    store = WardTrie()
    _seed(session, store, b"temp", b"short_lived")
    assert store.root() is not None

    _delete(session, store, b"temp")
    # the wire's absent root, and in preimage form the same EMPTY_ROOT as a wallet never written
    assert store.root() is None
    assert store.root_or_empty() == EMPTY_ROOT


@pytest.mark.models("core")
def test_ward_add_then_delete_restores_the_root_exactly(session: Session):
    """History independence: the tree depends on what it holds, not on what it once held."""
    store = WardTrie()
    keys = [_seed(session, store, name, b"v_" + name) for name in (b"a", b"b", b"c")]
    before = store.root()

    _seed(session, store, b"temp", b"short_lived")
    assert store.root() != before
    _delete(session, store, b"temp")

    assert store.root() == before
    # and the device proves against it: a read of an untouched entry still verifies
    _res, rec = _read(session, store, lambda p: ward.get_entry(session, _APP, b"b", p))
    assert "v_b" in rec.text
    assert len(store) == len(keys)


@pytest.mark.models("core")
def test_ward_an_entry_added_first_and_deleted_last_leaves_no_trace(session: Session):
    """The same root as a tree the entry was NEVER added to, whatever came in between."""
    store = WardTrie()
    _seed(session, store, b"temp", b"short_lived")
    keys = [_seed(session, store, name, b"v_" + name) for name in (b"a", b"b", b"c")]

    _delete(session, store, b"temp")

    # a tree holding only the other three, assembled from scratch from the same sealed leaves
    assert store.root() == _subset(store, keys).root()


# --- pointers ----------------------------------------------------------------------


def _point(
    session: Session, store: WardTrie, identifier: bytes, target: bytes
) -> tuple:
    """Make `identifier` a pointer to `target` and adopt it, as `_seed` does for a value."""
    _go_online(session, store)
    res, rec = _write(
        session,
        store,
        lambda p: ward.set_pointer(session, _APP, identifier, target, p),
        "ward_set_pointer",
    )
    ward.apply(store, res)
    _confirm(session, store)
    return res, rec


@pytest.mark.models("core")
def test_ward_pointer_is_a_sealed_leaf_naming_its_target(session: Session):
    """A pointer is an ordinary leaf at its own path whose content is entry_type "pointer"
    and whose value is the target's leaf_identity, in the same app_id."""
    store = WardTrie()
    _seed(session, store, b"addr1", b"Petr_label")
    res, rec = _point(session, store, b"alias", b"addr1")

    assert "add pointer" in rec.title
    assert "addr1" in rec.squashed
    assert res.entry_key == expected_entry_key(_K_PATH, _APP, b"alias")
    entry_type, _c_leaf, value = _opened(res)
    assert entry_type == "pointer"
    assert unpack_identity(value) == (b"addr1", _APP.encode(), 0)
    identity = open_identity(_K_IDENT, res.entry_key, res.leaf.identity)
    assert unpack_identity(identity) == (
        b"alias",
        _APP.encode(),
        0,
    )


@pytest.mark.models("core")
def test_ward_read_follows_a_pointer_one_hop(session: Session):
    """A read of the pointer pulls the pointer, then its target against the same root, and
    shows the target's value with what it points to."""
    store = WardTrie()
    target_key = _seed(session, store, b"addr1", b"Petr_label")
    _point(session, store, b"alias", b"addr1")

    asked: list = []

    def provider(entry_key: bytes) -> ward.Answer:
        asked.append(entry_key)
        return ward.store_provider(store)(entry_key)

    rec = _Recorded()
    with session.test_ctx as ctx:
        ctx.set_expected_responses(
            [
                m.WardEntryRequest,
                m.WardEntryRequest,
                m.ButtonRequest(name="ward_get_entry"),
                m.Success,
            ]
        )
        ctx.set_input_flow(
            InputFlowConfirmAllWarnings(session, on_page=rec.on_page).get()
        )
        ward.get_entry(session, _APP, b"alias", provider)

    assert asked == [expected_entry_key(_K_PATH, _APP, b"alias"), target_key]
    assert "Petr_label" in rec.squashed
    assert "addr1" in rec.squashed


@pytest.mark.models("core")
def test_ward_pointer_to_an_absent_target_reads_as_not_found(session: Session):
    """The target need not exist when the pointer is written; reading it is then a proven
    absence, not an error."""
    store = WardTrie()
    _seed(session, store, b"other", b"unrelated")
    _point(session, store, b"alias", b"missing")

    rec = _Recorded()
    with session.test_ctx as ctx:
        ctx.set_expected_responses(
            [
                m.WardEntryRequest,
                m.WardEntryRequest,
                m.ButtonRequest(name="ward_get_entry"),
                m.Success,
            ]
        )
        ctx.set_input_flow(
            InputFlowConfirmAllWarnings(session, on_page=rec.on_page).get()
        )
        ward.get_entry(session, _APP, b"alias", ward.store_provider(store))
    assert "not found" in rec.title


@pytest.mark.models("core")
def test_ward_pointer_to_a_pointer_is_refused(session: Session):
    """Only one hop is followed: a chain fails the read rather than being walked."""
    store = WardTrie()
    _seed(session, store, b"addr1", b"Petr_label")
    _point(session, store, b"hop1", b"addr1")
    _point(session, store, b"hop2", b"hop1")

    with session.test_ctx as ctx:
        ctx.set_expected_responses([m.WardEntryRequest, m.WardEntryRequest, m.Failure])
        with pytest.raises(exceptions.TrezorFailure, match="another pointer"):
            ward.get_entry(session, _APP, b"hop2", ward.store_provider(store))


@pytest.mark.models("core")
def test_ward_pointer_cannot_point_at_itself(session: Session):
    store = WardTrie()
    _go_online(session, store)
    with pytest.raises(exceptions.TrezorFailure, match="itself"):
        ward.set_pointer(session, _APP, b"loop", b"loop", ward.store_provider(store))


@pytest.mark.models("core")
def test_ward_overwriting_a_pointer_shows_what_it_pointed_to(session: Session):
    """A value written over a pointer names the replaced target, not raw identity bytes."""
    store = WardTrie()
    _seed(session, store, b"addr1", b"Petr_label")
    _point(session, store, b"alias", b"addr1")

    _go_online(session, store)
    _res, rec = _write(
        session,
        store,
        lambda p: ward.set_entry(session, _APP, b"alias", b"plain_now", p),
        "ward_set_entry",
    )
    assert "update entry" in rec.title
    assert "->addr1" in rec.squashed


@pytest.mark.models("core")
def test_ward_rejects_a_tampered_leaf(session: Session):
    """A leaf the host edited is refused.

    Two layers would each catch this and the ROOT gets there first, because a changed
    ciphertext changes the leaf hash. That makes the tag unreachable on this path, so the
    seal itself is pinned by the unit tests (`TestWardSealedLeaf`) rather than here; what
    this asserts is that the device refuses at all.
    """
    store = WardTrie()
    key = _seed(session, store, b"addr1", b"Petr_label")

    sealed = store.blobs[key].content
    flipped = sealed[:-1] + bytes([sealed[-1] ^ 1])
    store.set(key, ward.Leaf(store.blobs[key].identity, flipped))

    with pytest.raises(exceptions.TrezorFailure, match="trusted root"):
        ward.get_entry(session, _APP, b"addr1", ward.store_provider(store))


@pytest.mark.models("core")
def test_ward_rejects_a_leaf_served_from_another_path(session: Session):
    """The host answers a request for one entry with a different entry's real leaf.

    Every byte is authentic -- this device sealed it -- so neither the keyed path nor the
    ciphertext is wrong; only its POSITION is. The root catches it here (the leaf is not at
    that path in the tree), and the AAD binding would too. The keyed path alone could not:
    the host chooses which stored bytes to hand back.
    """
    store = WardTrie()
    key1 = _seed(session, store, b"addr1", b"one")
    key2 = _seed(session, store, b"addr2", b"two")

    swapped = WardTrie()
    swapped.set(key1, store.blobs[key2])
    with pytest.raises(exceptions.TrezorFailure, match="trusted root"):
        ward.get_entry(session, _APP, b"addr1", ward.store_provider(swapped))


# --- read -------------------------------------------------------------------------


@pytest.mark.models("core")
def test_ward_get_entry_pulls_and_shows(session: Session):
    """The device pulls the value from the host and renders it."""
    store = WardTrie()
    key = _seed(session, store, b"addr1", b"Petr_label")

    res, rec = _read(
        session, store, lambda p: ward.get_entry(session, _APP, b"addr1", p)
    )

    assert res.entry_key == key
    assert res.response.message == "WARD entry shown"
    assert res.leaf is None  # a read builds no leaf

    # proved against the head the WM attested in THIS session: authentic and current, so the
    # screen carries no freshness warning
    assert "unverified" not in rec.title
    assert "Petr_label" in rec.text
    assert "not proven current" not in rec.text.lower()
    assert "manager-signeddate" not in rec.squashed.lower()


@pytest.mark.models("core")
def test_ward_get_entry_without_the_wm_proves_against_the_stored_head_and_warns(
    session: Session,
):
    """No WM this session (a new session that never synced): the read is still PROVED, against
    the head this device last adopted, but its freshness is not -- so it says so.

    A host that skips or fails the sync on purpose can therefore put only a value from the
    device's own last head on screen, and only under the warning; a leaf from any other tree is
    refused, as in the synced session.
    """
    store = WardTrie()
    _seed(session, store, b"addr1", b"Petr_label")

    fresh = session.test_ctx.get_session()
    _res, rec = _read(fresh, store, lambda p: ward.get_entry(fresh, _APP, b"addr1", p))
    assert "unverified entry" in rec.title
    assert "Petr_label" in rec.text
    # dated by the WM's timestamp for the stored head, which `_attest` sets at _T0 + counter
    assert _signed_date_warning(_T0 + store.counter) in rec.squashed

    # the same leaf in another tree: authentic content, but not under the stored head
    key = expected_entry_key(_K_PATH, _APP, b"addr1")
    other = WardTrie()
    other.set(key, store.blobs[key])
    other.set(expected_entry_key(_K_PATH, _APP, b"addr2"), store.blobs[key])
    another = session.test_ctx.get_session()
    with pytest.raises(exceptions.TrezorFailure, match="trusted root"):
        ward.get_entry(another, _APP, b"addr1", ward.store_provider(other))


@pytest.mark.models("core")
def test_ward_get_entry_absent_is_distinct_from_empty(session: Session):
    """A missing entry (provider returns None) must not look like an entry whose value
    happens to be empty: the device says it was not found."""
    _go_online(session, WardTrie())
    _res, rec = _read(
        session, WardTrie(), lambda p: ward.get_entry(session, _APP, b"nope", p)
    )

    assert "entry not found" in rec.title
    assert "no entry" in rec.text.lower()


@pytest.mark.models("core")
def test_ward_get_entry_empty_value_is_shown_as_an_entry(session: Session):
    """The converse of the above, end to end: a present-but-empty value IS an entry.

    This is the assertion that pins the divergence from the reference, which encodes any
    empty value as an empty part -- i.e. as a delete -- and so could not represent this
    state at all. The value survives a real write and a real read.
    """
    store = WardTrie()
    _seed(session, store, b"addr1", b"")
    assert len(store) == 1  # an empty value is a STORED entry, not a deletion

    _res, rec = _read(
        session, store, lambda p: ward.get_entry(session, _APP, b"addr1", p)
    )

    assert "entry" in rec.title
    assert "not found" not in rec.title
    assert "no entry" not in rec.text.lower()


@pytest.mark.models("core")
def test_ward_get_entry_serves_the_right_one_of_several(session: Session):
    """The store holds several leaves under opaque keys and serves the one asked for."""
    store = WardTrie()
    _seed(session, store, b"addr1", b"one")
    _seed(session, store, b"addr2", b"two")
    assert len(store) == 2

    _res, rec = _read(
        session, store, lambda p: ward.get_entry(session, _APP, b"addr2", p)
    )

    assert "two" in rec.text
    assert "one" not in rec.text


# --- add / update -----------------------------------------------------------------


@pytest.mark.models("core")
def test_ward_set_entry_add_shows_the_new_value(session: Session):
    """Writing a key the host does not hold is an ADD: nothing is being replaced, so the
    screen must not claim otherwise."""
    store = WardTrie()
    _go_online(session, store)

    res, rec = _write(
        session,
        store,
        lambda p: ward.set_entry(session, _APP, b"addr1", b"fresh", p),
        "ward_set_entry",
    )

    assert "add entry" in rec.title
    assert "fresh" in rec.text
    assert "replaces" not in rec.text.lower()

    # the device built the leaf; storing it is the host's job, under the key it was given
    # -- which the host could not have computed for itself
    ward.apply(store, res)
    _confirm(session, store)
    assert list(store.blobs) == [expected_entry_key(_K_PATH, _APP, b"addr1")]


@pytest.mark.models("core")
def test_ward_set_entry_update_names_the_value_it_replaces(session: Session):
    """Writing a key the host already holds is an OVERWRITE. Silently replacing a value
    the user cannot see is the failure mode this screen exists to prevent, so BOTH the
    old and the new value must be on screen.

    The old value is read back out of a leaf the device built earlier, so this also
    proves the decode path against real stored bytes rather than a fixture.
    """
    store = WardTrie()
    key = _seed(session, store, b"addr1", b"old_label")

    res, rec = _write(
        session,
        store,
        lambda p: ward.set_entry(session, _APP, b"addr1", b"new_label", p),
        "ward_set_entry",
    )

    assert "update entry" in rec.title
    # the old value is not merely present, it is labelled as the one being replaced
    assert "replaces" in rec.text.lower()
    assert "old_label" in rec.text
    assert "new_label" in rec.text

    # the write lands on the SAME key it read from -- an update, not a second entry
    assert res.entry_key == key
    ward.apply(store, res)
    _confirm(session, store)
    assert list(store.blobs) == [key]


@pytest.mark.models("core")
def test_ward_set_entry_rejects_an_absent_value(session: Session):
    """An absent value is refused, rather than silently blanking the entry.

    This fails before the pull, so there is no input flow and no screen.
    """
    with pytest.raises(exceptions.TrezorFailure, match="value is required"):
        ward.set_entry(session, _APP, b"addr1", None, lambda _k: ward.Answer())


# --- delete -----------------------------------------------------------------------


@pytest.mark.models("core")
def test_ward_delete_entry_names_the_value_being_removed(session: Session):
    """Confirming a deletion by key alone tells the user nothing about what they lose,
    so the device pulls the entry and puts its value on screen."""
    store = WardTrie()
    doomed = _seed(session, store, b"addr1", b"doomed_label")
    keep = _seed(session, store, b"addr2", b"keep_me")

    res, rec = _write(
        session,
        store,
        lambda p: ward.delete_entry(session, _APP, b"addr1", p),
        "ward_delete_entry",
    )

    assert res.entry_key == doomed
    assert "delete entry" in rec.title
    # the value is labelled as the one being removed, not just shown
    assert "deleting value" in rec.text.lower()
    assert "doomed_label" in rec.text

    # the device confirmed; the host performs the removal -- and only of that one entry
    ward.apply(store, res)
    _confirm(session, store)
    assert list(store.blobs) == [keep]


@pytest.mark.models("core")
def test_ward_delete_entry_is_idempotent_on_a_proved_absence(session: Session):
    """Deleting a path that already holds nothing succeeds, and changes nothing.

    The absence is PROVED before this decides anything -- the pull demands a
    non-membership witness against the trusted root -- so the device is not taking the
    host's word for it. That is what makes idempotence safe here rather than lax.

    No screen: a hold-to-confirm that always means "nothing happened" is one that gets
    approved without being read. Hence no input flow, and WardLeafAck arrives with no
    ButtonRequest before it.
    """
    store = WardTrie()
    _seed(session, store, b"addr1", b"keep_me")  # so absence needs a real witness
    before = store.counter

    with session.test_ctx as ctx:
        ctx.set_expected_responses([m.WardEntryRequest, m.WardLeafAck])
        res = ward.delete_entry(session, _APP, b"ghost", ward.store_provider(store))

    # the same empty leaf a real delete returns, so a host applies both the same way
    assert res.leaf is not None
    assert not res.leaf.content
    # ...but nothing moved: no transition happened, so none was authorised
    assert res.auth_commit is None
    assert res.counter == before

    ward.apply(store, res)
    _confirm(session, store)
    assert list(store.blobs) == [expected_entry_key(_K_PATH, _APP, b"addr1")]
    assert store.counter == before


@pytest.mark.models("core")
def test_ward_delete_entry_retry_after_a_lost_response_succeeds(session: Session):
    """A lost response is now a no-op rather than a stuck state.

    The device did not commit, so the delete never happened and the retry is an ordinary
    fresh attempt against unchanged state. Under commit-on-write the device HAD advanced
    while the host had not, so the retry served a proof against a root the device had moved
    past and was refused with nothing to say why -- which is what idempotent delete and the
    sync counter were both introduced to soften.
    """
    store = WardTrie()
    _seed(session, store, b"addr1", b"doomed")
    keep = _seed(session, store, b"addr2", b"keep_me")
    before = ward.sync(session).counter

    _res, _rec = _write(
        session,
        store,
        lambda p: ward.delete_entry(session, _APP, b"addr1", p),
        "ward_delete_entry",
    )
    assert ward.sync(session).counter == before  # the ack was lost; nothing landed
    # signing the delete ended the session's freshness: the retry starts with a sync
    _go_online(session, store)

    res2, _rec = _write(
        session,
        store,
        lambda p: ward.delete_entry(session, _APP, b"addr1", p),
        "ward_delete_entry",
    )
    ward.apply(store, res2)
    _confirm(session, store)
    assert list(store.blobs) == [keep]


@pytest.mark.models("core")
def test_ward_delete_entry_still_refuses_an_unproved_absence(session: Session):
    """Idempotence rests on the proof, so an unwitnessed denial is still refused.

    Without this, "delete succeeds when the host says the entry is gone" would let a host
    suppress an entry and have the device agree it never existed.
    """
    store = WardTrie()
    _seed(session, store, b"addr1", b"present")

    def denies_everything(_entry_key: bytes) -> ward.Answer:
        return ward.Answer()

    with pytest.raises(exceptions.TrezorFailure, match="witness"):
        ward.delete_entry(session, _APP, b"addr1", denies_everything)


@pytest.mark.models("core")
def test_ward_apply_refuses_to_drop_a_no_change_result_on_a_live_entry(
    session: Session,
):
    """Host-side guard: "nothing changed" must not be applied over an entry that exists.

    If the device reports no transition while the store still holds the entry, the two
    disagree about the world. Silently carrying on leaves a row the device believes is
    gone, and every later proof for it is refused with nothing to say why.
    """
    store = WardTrie()
    key = _seed(session, store, b"addr1", b"present")

    with session.test_ctx as ctx:
        ctx.set_expected_responses([m.WardEntryRequest, m.WardLeafAck])
        res = ward.delete_entry(session, _APP, b"ghost", ward.store_provider(store))

    # pretend the no-change result was for the live entry -- the shape a confused host
    # would produce
    with pytest.raises(ValueError, match="disagree about the current state"):
        ward.apply(store, res._replace(entry_key=key))


@pytest.mark.models("core")
def test_ward_delete_entry_deletes_an_empty_valued_entry(session: Session):
    """An entry whose value is empty still exists, so deleting it must be allowed.

    The absent/empty distinction has to hold on this path too, or empty entries become
    undeletable -- the device would refuse, reading "empty" as "not there".
    """
    store = WardTrie()
    _seed(session, store, b"addr1", b"")

    res, rec = _write(
        session,
        store,
        lambda p: ward.delete_entry(session, _APP, b"addr1", p),
        "ward_delete_entry",
    )

    assert "delete entry" in rec.title
    ward.apply(store, res)
    _confirm(session, store)
    assert len(store) == 0


# --- shared validation ------------------------------------------------------------


@pytest.mark.models("core")
@pytest.mark.parametrize(
    "call",
    [
        pytest.param(
            lambda s: ward.get_entry(s, _APP, b"", lambda _k: ward.Answer()), id="get"
        ),
        pytest.param(
            lambda s: ward.set_entry(s, _APP, b"", b"v", lambda _k: ward.Answer()),
            id="set",
        ),
        pytest.param(
            lambda s: ward.delete_entry(s, _APP, b"", lambda _k: ward.Answer()),
            id="delete",
        ),
        pytest.param(
            lambda s: ward.get_entry(s, "", b"addr1", lambda _k: ward.Answer()),
            id="get-no-app",
        ),
    ],
)
def test_ward_rejects_an_incomplete_key(session: Session, call):
    """Every request validates (app_id, identifier) before deriving, pulling or showing.

    The wire fields are `optional` on purpose -- a proto2 `required` field a caller
    forgets to set is an encode-time failure in every binding, which has bitten this
    protocol before -- so the check has to live in the handler. It fails before any
    screen, hence no input flow.
    """
    with pytest.raises(exceptions.TrezorFailure, match="required"):
        call(session)


# --- proofs against the trusted root ----------------------------------------------


@pytest.mark.models("core")
def test_ward_rejects_a_rolled_back_leaf(session: Session):
    """The host serves an OLDER version of an entry it really did hold once.

    Every byte is authentic -- this device sealed that leaf, for this very path -- so
    neither the keyed path nor the AEAD can catch it. Only the root can: the old leaf
    hashes to a root the device no longer trusts. This is the first time WARD can detect
    a rollback, and it is the reason a root is worth having at all.
    """
    store = WardTrie()
    key = _seed(session, store, b"addr1", b"old_value")
    stale_leaf = store.blobs[key]

    # One applied update. The device derives a new root from it, so the leaf above is now
    # history -- and the store must be kept in step, or the NEXT pull would serve a proof
    # against a root the device has already moved past.
    res, _rec = _write(
        session,
        store,
        lambda p: ward.set_entry(session, _APP, b"addr1", b"new_value", p),
        "ward_set_entry",
    )
    ward.apply(store, res)
    _confirm(session, store)

    rolled_back = WardTrie()
    rolled_back.set(key, stale_leaf)
    with pytest.raises(exceptions.TrezorFailure, match="trusted root"):
        ward.get_entry(session, _APP, b"addr1", ward.store_provider(rolled_back))


@pytest.mark.models("core")
def test_ward_rejects_an_unproved_denial(session: Session):
    """The host hides an entry by claiming it holds none.

    Suppression is the other half of what a root buys. Without a proof the device would
    have to take "no such entry" on trust, and a host could bury any entry it disliked.
    """
    store = WardTrie()
    _seed(session, store, b"addr1", b"present")

    def denies_everything(_entry_key: bytes) -> ward.Answer:
        return ward.Answer()

    with pytest.raises(exceptions.TrezorFailure, match="witness"):
        ward.get_entry(session, _APP, b"addr1", denies_everything)


@pytest.mark.models("core")
def test_ward_rejects_a_membership_answer_without_a_proof(session: Session):
    """A leaf offered with no proof at all is refused once a root is held.

    TWO entries, not one: in a single-leaf tree the root IS the leaf hash, so the empty
    proof is the correct proof and withholding it proves nothing. This test only means
    something where a real proof would have had to be non-empty.
    """
    store = WardTrie()
    key = _seed(session, store, b"addr1", b"present")
    _seed(session, store, b"addr2", b"other")
    assert len(store.membership_proof(key)) > 0  # the proof being withheld is real

    def no_proof(_entry_key: bytes) -> ward.Answer:
        return ward.Answer(leaf=store.blobs[key], proof=[])

    with pytest.raises(exceptions.TrezorFailure, match="trusted root"):
        ward.get_entry(session, _APP, b"addr1", no_proof)


@pytest.mark.models("core")
def test_ward_accepts_a_proved_absence(session: Session):
    """The converse: a properly witnessed absence is accepted and shown as not found.

    Without this the rejection tests above would pass just as well on a device that
    refused every denial, which would be useless rather than secure.
    """
    store = WardTrie()
    _seed(session, store, b"addr1", b"present")

    _res, rec = _read(
        session, store, lambda p: ward.get_entry(session, _APP, b"absent", p)
    )
    assert "entry not found" in rec.title


@pytest.mark.models("core")
def test_ward_verifies_a_present_entry_against_the_root(session: Session):
    """And a well-proved present entry still shows its value."""
    store = WardTrie()
    _seed(session, store, b"addr1", b"Petr_label")

    _res, rec = _read(
        session, store, lambda p: ward.get_entry(session, _APP, b"addr1", p)
    )
    assert "Petr_label" in rec.text


# --- the root outlives the session -------------------------------------------------


@pytest.mark.models("core")
def test_ward_root_survives_a_new_session(session: Session):
    """A root written in one session is still there in the next.

    This is what persistence buys. Before it, a device that lost its session verified
    nothing until the next write -- and "nothing is checked" reads exactly like ordinary
    operation, so it is the failure that hides. The second session performs NO write, so
    the only root it can be verifying against is the stored one.
    """
    store = WardTrie()
    _seed(session, store, b"addr1", b"Petr_label")

    # via the test context, not session.client: that returns a bare ThpSession with no
    # debug plumbing, so the input flows and expected-response checks would not attach
    fresh = session.test_ctx.get_session()
    _go_online(fresh, store)
    _res, rec = _read(fresh, store, lambda p: ward.get_entry(fresh, _APP, b"addr1", p))
    assert "Petr_label" in rec.text

    # and it is really verifying: a rolled-back leaf is refused in the new session too
    stale = WardTrie()
    stale.set(
        expected_entry_key(_K_PATH, _APP, b"addr1"),
        store.blobs[expected_entry_key(_K_PATH, _APP, b"addr1")],
    )
    res, _rec = _write(
        session,
        store,
        lambda p: ward.set_entry(session, _APP, b"addr1", b"moved_on", p),
        "ward_set_entry",
        # `fresh` has been speaking since this session last did; on v1 coming back costs an
        # Initialize round trip.
        switched=True,
    )
    ward.apply(store, res)
    _confirm(session, store)

    # Sync first: a session that has not is served from the device's own store, and would
    # never ask the host for this leaf at all -- so there would be nothing to refuse.
    another = session.test_ctx.get_session()
    _go_online(another, store)
    with pytest.raises(exceptions.TrezorFailure, match="trusted root"):
        ward.get_entry(another, _APP, b"addr1", ward.store_provider(stale))


@pytest.mark.models("core")
@pytest.mark.setup_client(passphrase=True)
def test_ward_is_isolated_per_hidden_wallet(test_ctx: TrezorTestContext):
    """Two hidden wallets share a device and share nothing else.

    Everything WARD holds hangs off the passphrase-dependent seed: K_path, so the same
    (app_id, identifier) lands on a DIFFERENT path; and the stored root and counter, which
    `storage.ward` keys by a wallet_id derived from that seed. Until now that isolation was
    asserted only at the storage level, where a slot-keying bug is visible but a derivation
    one is not -- a device that derived every wallet's K_path from a passphrase-free seed
    would pass those tests and silently put two wallets' entries at one path.

    Asserted three ways, because each catches a different failure:
      the paths differ, and each matches what the oracle derives for THAT passphrase --
        so the device really is deriving per wallet, not merely inconsistently;
      one wallet's leaf is refused by the other, since their roots are independent;
      the counters advance independently.
    """
    alpha = test_ctx.get_session(passphrase="alpha")
    beta = test_ctx.get_session(passphrase="beta")

    _SEED_ALPHA = bip39_seed(_MNEMONIC, "alpha")
    _SEED_BETA = bip39_seed(_MNEMONIC, "beta")
    k_alpha = derive_k_path(_SEED_ALPHA)
    k_beta = derive_k_path(_SEED_BETA)
    assert k_alpha != k_beta  # the oracle's own premise, cheap to state

    store_a, store_b = WardTrie(), WardTrie()
    key_a = _seed(alpha, store_a, b"addr1", b"alpha_value")
    key_b = _seed(beta, store_b, b"addr1", b"beta_value")

    # SAME app_id and identifier, different paths -- and each is the right one
    assert key_a == expected_entry_key(k_alpha, _APP, b"addr1")
    assert key_b == expected_entry_key(k_beta, _APP, b"addr1")
    assert key_a != key_b

    # ...so neither wallet can be served the other's leaf. Both have written by now, so both
    # hold a root: without that, "no root" would mean "verify nothing" and this would pass
    # for the wrong reason.
    with pytest.raises(exceptions.TrezorFailure, match="trusted root"):
        ward.get_entry(alpha, _APP, b"addr1", ward.store_provider(store_b))

    # and the counters are each wallet's own
    _seed(alpha, store_a, b"addr2", b"more")
    _seed(alpha, store_a, b"addr3", b"more")
    assert ward.sync(alpha).counter == store_a.counter
    assert ward.sync(beta).counter == store_b.counter
    assert store_a.counter > store_b.counter  # 3 writes vs 1


# --- the sync round: adopting a tree the device did not build ----------------------


def _subset(store: WardTrie, keys) -> WardTrie:
    """A trie holding some of `store`'s leaves -- a shape the device never computed.

    Assembled from leaves the device really did seal, so they still open; only the TREE is
    new. Building one by writing into a second empty store does not work: the device's root
    tracks whichever store it last wrote through, so a pull against the other one cannot
    produce a witness and fails before the test reaches its point.
    """
    out = WardTrie()
    for k in keys:
        out.set(k, store.blobs[k])
    out.counter = store.counter
    # THE TRANSITION LOG AND THE ARCHIVE COME ALONG, because a subset is still the same HOST
    # holding the same history -- only its view of the tree differs. Leaving them behind was
    # invisible while a sync round needed nothing but a root; now `_attest` folds the link into
    # the head it adopts, so a subset without `links` cannot complete one and fails inside the
    # helper rather than at the device.
    out.links = list(store.links)
    # NOTE: a subset holding every leaf of its source has the SAME root. Where a test
    # needs a genuinely different tree, assert that -- otherwise it can silently become a
    # test of the identical tree, which passes for the wrong reason.
    return out


def _step_into(store: WardTrie, to_counter: int, to_root, links=()):
    """The step a WM would attest for `(to_counter, to_root)` -- its `from` end.

    Taken from the transition log, which is where a real WM's predecessor comes from too: it
    checked the predecessor against that end before installing this head.

    `links` is searched FIRST, for the catch-up tests that mint a history "made elsewhere while
    this device was away". Those steps never entered this host's own log, but they are the real
    ones -- and since the device now checks that the walk's first link begins where the
    attestation said it did, naming anything else would make the fixture, not the firmware, the
    thing under test.

    A SYNTHETIC head -- a counter no transition produced, which a few tests attest deliberately to
    reach the device's counter rules -- has no entry anywhere, so it falls back to naming the
    state one counter back. That satisfies contiguity without claiming a link exists.

    Genesis attests itself: counter 0 had no predecessor.
    """
    if to_counter == 0:
        return 0, to_root
    for fc, fr, tc, tr in (lnk[:4] for lnk in list(links) + list(store.links)):
        if tc == to_counter and (tr or None) == (to_root or None):
            return fc, fr
    return to_counter - 1, None


def _link_into(store: WardTrie, to_counter: int):
    """The transition log entry that PRODUCED the state at `to_counter`, or None at genesis.

    Note it is the link INTO the target, not the one out of it: the walk back from an attested
    head asks first for the transition that created that head.

    NONE AT COUNTER 0. The tree is empty there and no transition made it, so there is nothing to
    authorise -- which the adoption requires rather than merely tolerates, since a link claiming
    to produce counter 0 would be describing a transition that cannot exist.
    """
    if to_counter == 0:
        return None
    # NEWEST FIRST. A counter can be produced TWICE once a demotion exists: the original write
    # reached it, and a recovery minted a REVERT that reaches it again carrying an older root.
    # The later one is the live history, so scanning forward would hand back a link into a head
    # the wallet has moved off -- authentic, and not the one the WM attested.
    for link in reversed(store.links):
        if link[2] == to_counter:
            return link
    raise AssertionError(f"no link produces counter {to_counter}")


_DERIVE_LINK = object()


def _attest(
    session: Session,
    wm: MockWM,
    store: WardTrie,
    counter: int | None = None,
    timestamp: int | None = None,
    link=_DERIVE_LINK,
) -> None:
    """Run a full sync round: nonce, WM attestation, the link into the head.

    THE WM IS TOLD THE ROOT. It holds `(counter, root)` in the clear, so nothing here needs a key
    of the wallet's -- which is why the `k_mac` this helper used to thread through every fixture
    is gone. What the device will not take on the WM's word is that the state is REAL, so the
    adoption below also serves it the authorised link into that head.

    `link` OVERRIDES the one taken from the host's log, and exists for the tests that attest a
    SYNTHETIC head -- a counter no transition ever produced, used to reach the device's counter
    rules. The host's log cannot hold a link into a state that never happened, so those tests mint
    one with `_link`, which they can do because the oracle holds K_auth. Pass nothing and the real
    link is used, which is what every ordinary fixture wants.
    """
    if counter is None:
        counter = store.counter
    if timestamp is None:
        timestamp = (
            _T0 + counter
        )  # time moves with the counter, as it would in practice
    ack = _sync_challenge(session, wm)
    # ward_id comes from the DEVICE, since it is passphrase-dependent and this helper is used by
    # more than the default wallet. The root is the host's own -- no wallet key involved.
    root = store.root()
    # THE STEP THE WM ATTESTS, not the head alone. Taken from the link being presented below, so
    # the two descriptions of this transition agree -- which is the whole point of the attestation
    # naming one. `link` overrides it for the synthetic-head tests, which have no real link.
    into = _link_into(store, counter) if link is _DERIVE_LINK else link
    from_counter, from_root = (into[0], into[1]) if into is not None else (0, None)
    wm.force_head(ack.ward_id, counter, root, timestamp, from_counter, from_root)
    _fc, _fr, _c, _m, _t, sig = wm.open_session(
        ack.ward_id, ack.nonce, ack.session_proof
    )
    # THE LINK INTO THE HEAD, which the walk back pulls: an attestation says the WM calls this
    # head current, and only the link says a device of this wallet ever produced it. None at
    # counter 0, where the tree is empty and no transition made it.
    ward.verify_chain(
        session,
        (from_counter, from_root, counter, root, timestamp, sig),
        _serves([into] if into is not None else []),
    )
    store.counter = counter  # device and store now agree
    store.timestamp = timestamp


@pytest.mark.models("core")
def test_ward_adopts_an_attested_tree_it_never_built(session: Session):
    """The device adopts a tree built somewhere else, and then verifies against it.

    This is what the sync round is for. `foreign` was never written through this device --
    it holds entries the device has no record of -- and after one attested round the
    device checks proofs against it and rejects its own former tree.

    (A genuinely blank device cannot be staged here: the root lives in flash keyed by
    wallet, so a new session inherits it. Adopting at a higher counter exercises the same
    path, and additionally shows a local tree being superseded -- the documented window
    where writes that never reached the WM are discarded.)
    """
    store = WardTrie()
    _seed(session, store, b"addr1", b"local_only")
    foreign_key = _seed(session, store, b"elsewhere", b"from_another_device")

    # a tree the device never built: the same leaves, minus one. It has to be attested
    # ABOVE the counter the device's own writes reached -- an older one is a rollback and
    # is refused, which is the whole point of the floor.
    foreign = _subset(store, [foreign_key])

    wm = _wm_for(store)
    # A MINTED LINK, because no real one exists: this head is synthetic -- nobody ever wrote the
    # transition that would have produced it. The oracle holds K_auth, so it can authorise one,
    # which is exactly what a second device of this wallet would have done.
    _attest(
        session,
        wm,
        foreign,
        counter=store.counter + 1,
        link=_link(store.counter, store.root(), store.counter + 1, foreign.root()),
    )

    _res, rec = _read(
        session, foreign, lambda p: ward.get_entry(session, _APP, b"elsewhere", p)
    )
    assert "from_another_device" in rec.squashed  # long enough to wrap; see `squashed`
    assert foreign_key in foreign.blobs

    # ...and the entry the adopted tree does not contain is now provably absent, which the
    # device could not have concluded from a tree it computed itself
    _res, rec = _read(
        session, foreign, lambda p: ward.get_entry(session, _APP, b"addr1", p)
    )
    assert "entry not found" in rec.title


@pytest.mark.models("core")
def test_ward_refuses_an_attestation_from_the_wrong_signer(session: Session):
    """Only the provisioned WM key counts. Everything else about the message can be
    perfectly well-formed."""
    store = WardTrie()
    _seed(session, store, b"addr1", b"v")

    impostor = MockWM(seed=b"NOT THE WARD MANAGER DEBUG KEY!!")
    counter = store.counter
    ack = ward.sync(session)
    root = store.root()
    sig = impostor.sign(
        ack.ward_id,
        ack.nonce,
        *_step_into(store, counter, root),
        counter,
        root,
        _T0 + counter,
    )

    with pytest.raises(
        exceptions.TrezorFailure, match="attestation verification failed"
    ):
        ward.verify_chain(
            session,
            (*_step_into(store, counter, root), counter, root, _T0 + counter, sig),
            _serves([]),
        )


@pytest.mark.models("core")
def test_ward_refuses_an_attestation_bound_to_another_nonce(session: Session):
    """A stockpiled anchor is useless: the signature is bound to a nonce the device minted
    for THIS round, which the WM could not have known in advance.

    Without this a host could collect signed anchors while the network was in a state it
    liked and serve one whenever it suited.
    """
    store = WardTrie()
    _seed(session, store, b"addr1", b"v")
    wm = _wm_for(store)

    # an anchor signed against an earlier round's nonce
    counter = store.counter
    stale_ack = ward.sync(session)
    root = store.root()
    stale_sig = wm.sign(
        stale_ack.ward_id,
        stale_ack.nonce,
        *_step_into(store, counter, root),
        counter,
        root,
        _T0 + counter,
    )

    ward.sync(session)  # a new round, a new nonce
    with pytest.raises(
        exceptions.TrezorFailure, match="attestation verification failed"
    ):
        ward.verify_chain(
            session,
            (
                *_step_into(store, counter, root),
                counter,
                root,
                _T0 + counter,
                stale_sig,
            ),
            _serves([]),
        )


@pytest.mark.models("core")
def test_ward_refuses_an_attested_counter_below_the_floor(session: Session):
    """Anti-rollback. The floor is what stops a WM replaying an old head and freezing the
    device there -- and since the WM now attests roots in the clear, it is the ONLY bound left
    on a WM that lies about which state is current. Not a Failure: the ack says `wm_behind` and
    nothing is adopted."""
    store = WardTrie()
    _seed(session, store, b"addr1", b"v")
    wm = _wm_for(store)

    # RAISED ONE STEP AT A TIME, one served link per round: the walk back pulls the link into
    # each attested head, and a device cannot be carried across counters it has no link for.
    # Each step keeps the same root, so only the counter moves -- all this test needs is a floor
    # well above where it will aim next.
    for _ in range(5):
        at = store.counter + 1
        _attest(
            session,
            wm,
            store,
            counter=at,
            link=_link(at - 1, store.root(), at, store.root()),
        )

    behind = store.counter - 1
    ack = ward.sync(session)
    old_root = store.root()
    sig = wm.sign(
        ack.ward_id,
        ack.nonce,
        *_step_into(store, behind, old_root),
        behind,
        old_root,
        _T0 + behind,
    )
    _held_at_floor(
        session,
        ward.verify_chain(
            session,
            (*_step_into(store, behind, old_root), behind, old_root, _T0 + behind, sig),
            _serves([]),
        ),
        store.counter,
    )


@pytest.mark.models("core")
def test_ward_a_gap_is_walked_not_taken_on_the_wms_word(session: Session):
    """ONE LINK DOES NOT CARRY A DEVICE ACROSS A GAP: the walk must reach this device's head.

    A device at 10 must not be moved to 40 on the strength of one link, with 11..39 taken on the
    WM's word alone. That would make the WM an authority on LINEAGE, which it is not: an
    attestation establishes freshness and ordering, and DESCENT establishes state.

    Everything here is cryptographically genuine -- the attestation verifies, the link verifies,
    both under the real keys. What is refused is the GAP between them and this device's head.
    """
    store = WardTrie()
    _seed(session, store, b"addr1", b"v")
    wm = _wm_for(store)

    target = store.counter + 2
    root = store.root()
    ack = ward.sync(session)
    # A genuine attested step, two counters ahead: contiguous with ITSELF, which is all the
    # attestation check asks, and disconnected from where this device stands, which is what the
    # handler now asks as well.
    sig = wm.sign(ack.ward_id, ack.nonce, target - 1, root, target, root, _T0 + target)
    with pytest.raises(exceptions.TrezorFailure, match="cannot continue the chain"):
        ward.verify_chain(
            session,
            (target - 1, root, target, root, _T0 + target, sig),
            _serves([_link(target - 1, root, target, root)]),
        )


@pytest.mark.models("core")
def test_ward_refuses_a_lower_counter_outside_recovery(session: Session):
    """A DEMOTION NEEDS THE USER, and the round is where that consent is recorded.

    A demotion refuses to run without the user's hold, and records consent for one counter before
    marking the round. Reaching an attested round any other way and then naming a lower counter
    must not inherit that exemption -- and cannot, because the exemption lives in the round's
    state rather than being inferred from the shape of the counters.

    The attestation's floor is what stops it here (`wm_behind`, nothing adopted); this test pins
    that the two rules together leave no way to lower the head without the screen.
    """
    store = WardTrie()
    _seed(session, store, b"a", b"one")
    _seed(session, store, b"b", b"two")
    wm = _wm_for(store)

    behind = store.counter - 1
    root = store.root()
    ack = ward.sync(session)
    sig = wm.sign(ack.ward_id, ack.nonce, behind - 1, root, behind, root, _T0 + behind)
    _held_at_floor(
        session,
        ward.verify_chain(
            session, (behind - 1, root, behind, root, _T0 + behind, sig), _serves([])
        ),
        store.counter,
    )


@pytest.mark.models("core")
def test_ward_a_write_authorises_its_advance_to_the_wm(session: Session):
    """CONNECT-MODE WRITES CARRY `wm_sig`, which is what lets a WM refuse an unauthorised advance.

    Without it the WM has nothing to check when a host publishes `(counter, root)`, so whoever
    knows `ward_id` can advance the counter and have every genuine device refused from then on --
    the WM becomes a denial-of-service oracle.

    Pinned against the ORACLE, which implements the preimage independently: a device that signed
    different bytes would be caught here rather than at a WM that cannot tell us why.
    """
    from ...ward_keys import TAG_WM_REVERT, verify_wm_sig

    store = WardTrie()
    wm = _go_online(session, store)
    res, _rec = _write(
        session,
        store,
        lambda p: ward.set_entry(session, _APP, b"addr1", b"v", p),
        "ward_set_entry",
    )

    assert res.wm_sig is not None
    assert len(res.wm_sig) == 64

    from_root = None  # the first write starts from an empty tree
    ward.apply(store, res)
    # the round nonce the device picked for the sync above, which the WM holds as the session
    session_nonce = wm.session(_WARD_ID)
    assert session_nonce is not None

    # It verifies against `ward_id` -- which IS the public half of K_sig, so a WM needs no
    # enrolment and no second per-wallet value -- over exactly the transition that happened,
    # bound to the session.
    assert verify_wm_sig(
        _WARD_ID,
        res.counter - 1,
        from_root,
        res.counter,
        store.root(),
        res.wm_sig,
        TAG_WM_HEAD,
        session_nonce,
    )
    # ...and only in that session: not without it, and not in another.
    assert not verify_wm_sig(
        _WARD_ID, res.counter - 1, from_root, res.counter, store.root(), res.wm_sig
    )
    assert not verify_wm_sig(
        _WARD_ID,
        res.counter - 1,
        from_root,
        res.counter,
        store.root(),
        res.wm_sig,
        TAG_WM_HEAD,
        bytes(32),
    )
    # ...and only under the ORDINARY tag. A write is not a demotion, and a WM that could not
    # tell them apart could not apply policy to one.
    assert not verify_wm_sig(
        _WARD_ID,
        res.counter - 1,
        from_root,
        res.counter,
        store.root(),
        res.wm_sig,
        TAG_WM_REVERT,
        session_nonce,
    )
    # ...and NOT over any other transition: both ends are bound.
    assert not verify_wm_sig(
        _WARD_ID,
        res.counter - 1,
        from_root,
        res.counter + 1,
        store.root(),
        res.wm_sig,
        TAG_WM_HEAD,
        session_nonce,
    )


@pytest.mark.models("core")
def test_ward_the_wm_refuses_an_unauthorised_advance(session: Session):
    """The other half of the same property, asserted where it bites: at the WM.

    A host that publishes without the device's signature, or with one minted by another key, is
    refused. This is the denial of service `wm_sig` closes, demonstrated rather than described.
    """
    store = WardTrie()
    _go_online(session, store)
    res, _rec = _write(
        session,
        store,
        lambda p: ward.set_entry(session, _APP, b"addr2", b"v", p),
        "ward_set_entry",
    )
    ward.apply(store, res)

    # THE WM MUST ALREADY KNOW THE WALLET, because an advance cannot enrol: a predecessor check
    # needs a head, and a WM that has never seen this wallet holds none. Enrolment is a sync-path operation. Here a fixture stands in for the history that put this
    # head there.
    wm = _wm_for(store)
    from_counter, from_root = _step_into(store, res.counter, store.root())
    wm.force_head(_WARD_ID, from_counter, from_root, _T0 + from_counter)

    with pytest.raises(ValueError, match="not authorised"):
        wm.advance(
            _WARD_ID,
            from_counter,
            from_root,
            res.counter,
            store.root(),
            bytes(64),  # no signature at all
            _T0 + res.counter,
        )

    # ...and one from a wallet that is not this one is no better.
    other = _link(from_counter, from_root, res.counter, store.root())
    assert (
        other
    )  # the oracle's K_auth MAC, not an Ed25519 signature over this transition
    with pytest.raises(ValueError, match="not authorised"):
        wm.advance(
            _WARD_ID,
            from_counter,
            from_root,
            res.counter,
            store.root(),
            other[4] + other[4],  # 64 bytes of the wrong thing
            _T0 + res.counter,
        )


@pytest.mark.models("core")
def test_ward_refuses_a_different_state_at_the_same_counter(session: Session):
    """One counter names one state.

    Roots repeat whenever contents repeat, so a counter is what distinguishes moments. If
    the WM attests the counter this device already holds, the state it names has to be the
    state the device already has -- otherwise one of them is wrong, and adopting either
    silently discards the other.
    """
    store = WardTrie()
    _seed(session, store, b"addr1", b"v")
    other_key = _seed(session, store, b"addr9", b"other")
    wm = _wm_for(store)
    _attest(session, wm, store)  # the device's real state, at its own counter

    # a DIFFERENT state offered at that same counter
    divergent = _subset(store, [other_key])
    counter = store.counter

    ack = ward.sync(session)
    root = divergent.root()
    sig = wm.sign(
        ack.ward_id,
        ack.nonce,
        *_step_into(store, counter, root),
        counter,
        root,
        _T0 + counter,
    )
    # THE LINK IS GENUINE, and minted over EXACTLY the step the attestation names -- the same
    # `_step_into` both sides use. It is never asked for: the device already stands at this
    # counter, so there is nothing to walk, and one counter names one state -- the attested root
    # is not this device's, which is what refuses it.
    fc, fr = _step_into(store, counter, root)
    with pytest.raises(
        exceptions.TrezorFailure, match="does not descend from this device's head"
    ):
        ward.verify_chain(
            session,
            (fc, fr, counter, root, _T0 + counter, sig),
            _serves([_link(fc, fr, counter, root)]),
        )


@pytest.mark.models("core")
def test_ward_an_adoption_needs_the_wms_signature(session: Session):
    """A root on its own adopts nothing -- otherwise the host could simply announce one."""
    store = WardTrie()
    _seed(session, store, b"addr1", b"v")
    link = _link_into(store, store.counter)

    ward.sync(session)  # round open
    with pytest.raises(exceptions.TrezorFailure, match="wm_signature are required"):
        ward.verify_chain(
            session,
            (link[0], link[1], store.counter, store.root(), 0, None),
            _serves([link]),
        )


@pytest.mark.models("core")
def test_ward_an_attestation_cannot_be_adopted_twice(session: Session):
    """The round closes on adoption, so a replayed attestation has no round to answer."""
    store = WardTrie()
    _seed(session, store, b"addr1", b"v")
    wm = _wm_for(store)
    _attest(session, wm, store)  # the WM now holds this head
    ack = _sync_challenge(session, wm)
    attestation = wm.open_session(ack.ward_id, ack.nonce, ack.session_proof)
    source = _serves([_link_into(store, store.counter)])
    ward.verify_chain(session, attestation, source)

    with pytest.raises(exceptions.TrezorFailure, match="no sync round in progress"):
        ward.verify_chain(session, attestation, source)


# --- writes advance the counter -----------------------------------------------------


@pytest.mark.models("core")
def test_ward_a_write_does_not_move_the_head_until_confirmed(session: Session):
    """THE invariant of commit-on-WM-confirmation, asserted directly.

    A write hands back the counter the host must publish, with its `auth_commit` and `wm_sig`,
    but the device itself does not take them. Its head moves only when a WM attestation names
    that state and the walk back reaches it through the write's own link. That is what makes two devices unable to hold the same unconfirmed
    counter -- neither holds one at all -- and it is what lets the stored head be treated as
    always-confirmed.
    """
    store = WardTrie()
    _go_online(session, store)
    before = ward.sync(session).counter

    res, _rec = _write(
        session,
        store,
        lambda p: ward.set_entry(session, _APP, b"addr1", b"one", p),
        "ward_set_entry",
    )
    assert res.counter == before + 1  # the ack names the next counter...
    assert ward.sync(session).counter == before  # ...and the device has NOT taken it

    ward.apply(store, res)
    _confirm(session, store)
    assert ward.sync(session).counter == res.counter  # only now


@pytest.mark.models("core")
def test_ward_a_published_write_syncs_cleanly(session: Session):
    """Publish what the write produced and the next sync is a no-op, not a conflict.

    Same counter, same root -- so the device accepts, and nothing is discarded. This is
    the round trip that closes the window the previous step had to document.
    """
    store = WardTrie()
    _go_online(session, store)
    res, _rec = _write(
        session,
        store,
        lambda p: ward.set_entry(session, _APP, b"addr1", b"kept", p),
        "ward_set_entry",
    )
    ward.apply(store, res)

    # PUBLISHED, not installed by fiat, and that ordering matters now that one WM serves the
    # whole wallet: `_confirm` would put the head there itself, leaving this authenticated
    # advance nothing to move and turning the round trip under test into a conflict.
    wm = _wm_for(store)
    _publish(wm, res, store)

    ack = _sync_challenge(session, wm)
    # RELAYED, not recomputed: the host forwards the step the WM signed. Deriving it again here
    # would be the fixture agreeing with itself, and would break the moment the two disagreed.
    fc, fr, counter, root, ts, sig = wm.open_session(
        ack.ward_id, ack.nonce, ack.session_proof
    )
    ward.verify_chain(
        session, (fc, fr, counter, root, ts, sig), _serves([_link_into(store, counter)])
    )
    store.counter = counter  # device and store now agree

    # the entry survived the round trip
    _res, rec = _read(
        session, store, lambda p: ward.get_entry(session, _APP, b"addr1", p)
    )
    assert "kept" in rec.text


@pytest.mark.models("core")
def test_ward_an_unpublished_write_simply_does_not_happen(session: Session):
    """A write the host never publishes leaves no trace, instead of wedging the wallet.

    This replaces a test of the opposite behaviour. Under commit-on-write the device advanced
    locally, so an unpublished write put it AHEAD of the WM, every sync was refused as a
    rollback, and the only ways out were publishing the pair or reverting. There is now
    nothing to be ahead of, so the failure mode is gone rather than handled.
    """
    store = WardTrie()
    _seed(session, store, b"addr1", b"kept")
    before = ward.sync(session).counter

    _res, _rec = _write(
        session,
        store,
        lambda p: ward.set_entry(session, _APP, b"addr2", b"unpublished", p),
        "ward_set_entry",
    )
    # neither applied nor confirmed: the host drops it on the floor
    assert ward.sync(session).counter == before

    # and the wallet still works -- no stuck state to escape from
    _res, rec = _read(
        session, store, lambda p: ward.get_entry(session, _APP, b"addr1", p)
    )
    assert "kept" in rec.squashed


def _held_at_floor(session: Session, adopt_ack, counter: int) -> None:
    """A head below this device's: the adoption reports `wm_behind` and adopts nothing -- the
    ack's `counter` is the device's own head, `counter`, unchanged, and the round can only
    continue with a roll-forward the user approves."""
    assert adopt_ack.wm_behind is True
    assert adopt_ack.counter == counter
    assert adopt_ack.new_root is None


def _link(from_counter, from_root, to_counter, to_root):
    """A transition minted by "another device of this wallet".

    The oracle holds K_auth because it holds the seed, which is exactly what a second
    device would. That is what lets a single-emulator test exercise catch-up at all: this
    device is always at its own latest counter, so it can never fall behind itself.
    """
    return (
        from_counter,
        from_root,
        to_counter,
        to_root,
        auth_commit(_K_AUTH, _WARD_ID, from_counter, from_root, to_counter, to_root),
        "commit",
    )


def _revert_link(from_counter, from_root, to_counter, to_root):
    """A DEMOTION minted by "another device of this wallet".

    The counter still moves FORWARD -- `rollback` emits (c, head) -> (c+1, an older root), so a
    revert is a real transition and the history containing it stays walkable. What makes it a
    revert is the tag, which is the only thing telling the WM (and a catching-up device) that the
    state it carries is being restored rather than written.
    """
    return (
        from_counter,
        from_root,
        to_counter,
        to_root,
        auth_commit(
            _K_AUTH,
            _WARD_ID,
            from_counter,
            from_root,
            to_counter,
            to_root,
            TAG_REVERT,
        ),
        "revert",
    )


def _revert_warning(reverts: int) -> str:
    """`verify_chain.warn_reached_by_revert`'s text, as `_Recorded.squashed` holds it."""
    return "".join(
        (
            f"Changes were discarded by {reverts} revert(s) since this device last synced. This is now the wallet's state."
        ).split()
    )


def _serves(links):
    """A `link_source` for `ward.verify_chain` backed by a fixed list of links.

    The device walks BACKWARDS from the anchored head, asking for the link that ends at a
    specific (counter, root) -- so this answers by the `to` end, newest first, exactly as a host
    indexing its transition log would. A real host uses `WardTrie.links_ending_at`; these tests
    build their links by hand, so they need the same lookup over a plain list.

    REVERSED, for the reason `links_ending_at` gives: several rows can end at one `(counter,
    root)` once a demotion exists, and the newest is the live history.
    """

    def source(to_counter, to_root, limit):
        out = []
        counter, root = to_counter, to_root
        while len(out) < limit:
            for link in reversed(links):
                fc, fr, tc, tr = link[:4]
                if tc == counter and (tr or None) == (root or None):
                    out.append(link)
                    counter, root = fc, fr
                    break
            else:
                break
        return out

    return source


@pytest.mark.models("core")
def test_ward_catches_up_across_transitions_it_never_saw(session: Session):
    """The device adopts a head two steps ahead, by verifying each step.

    One link would take this head on the WM's word alone. The chain additionally shows
    every intervening step was authorised by a device of this wallet and that none was
    skipped -- so the head is on this wallet's history, not a fork of it.
    """
    store = WardTrie()
    k1 = _seed(session, store, b"a", b"one")
    k2 = _seed(session, store, b"b", b"two")
    base_counter, base_root = store.counter, store.root()

    # two transitions made elsewhere while this device was away
    mid = _subset(store, [k1])
    head = _subset(store, [k2])
    links = [
        _link(base_counter, base_root, base_counter + 1, mid.root()),
        _link(base_counter + 1, mid.root(), base_counter + 2, head.root()),
    ]
    target = base_counter + 2

    wm = _wm_for(store)
    ack = ward.sync(session)
    root = head.root()
    sig = wm.sign(
        ack.ward_id,
        ack.nonce,
        *_step_into(store, target, root, links),
        target,
        root,
        _T0 + target,
    )
    res = ward.verify_chain(
        session,
        (*_step_into(store, target, root, links), target, root, _T0 + target, sig),
        _serves(links),
    )

    assert res.counter == target
    assert res.new_root == head.root()

    # the adopted tree is the one it now verifies against
    head.counter = target
    _res, rec = _read(session, head, lambda p: ward.get_entry(session, _APP, b"b", p))
    assert "two" in rec.text


def _away(session: Session, store: WardTrie) -> tuple:
    """Two transitions another device made: `(links, head_tree, target, base_root)`."""
    k1 = _seed(session, store, b"a", b"one")
    k2 = _seed(session, store, b"b", b"two")
    base_counter, base_root = store.counter, store.root()
    mid = _subset(store, [k1])
    head = _subset(store, [k2])
    links = [
        _link(base_counter, base_root, base_counter + 1, mid.root()),
        _link(base_counter + 1, mid.root(), base_counter + 2, head.root()),
    ]
    head.counter = base_counter + 2
    return links, head, base_counter + 2, base_root


def _signed_date_warning(timestamp: int) -> str:
    """The dated freshness warning as `_Recorded.squashed` holds it."""
    from datetime import datetime, timezone

    when = datetime.fromtimestamp(timestamp, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    return "".join(
        f"Manager-signed date: {when} UTC. Later changes and reverts may be missing.".split()
    )


def _cached(
    store: WardTrie,
    links: list,
    timestamp: int,
    to: "tuple | None" = None,
) -> ward.CachedAttestation:
    """What a host keeps from a sync round: the WM's attestation of the step into the last of
    `links`, signed over a round nonce this device never minted -- an earlier round's, or another
    device's. `to` overrides the head it names, to attest a head the links do not reach."""
    wm = _wm_for(store)
    from_counter, from_root, to_counter, to_root = links[-1][:4]
    if to is not None:
        to_counter, to_root = to
    nonce = bytes(range(32))
    sig = wm.sign(
        _WARD_ID,
        nonce,
        from_counter,
        from_root,
        to_counter,
        to_root,
        timestamp,
    )
    return ward.CachedAttestation(nonce, from_counter, from_root, timestamp, sig)


@pytest.mark.models("core")
def test_ward_catch_up_without_the_wm_reads_the_newer_head_with_the_warning(
    session: Session,
):
    """No WM: a cached attestation and the chain move the session's reads forward, and the screen
    says the value does not reflect anything since the WM's timestamp for that head."""
    store = WardTrie()
    links, head, target, _base_root = _away(session, store)

    offline = session.test_ctx.get_session()
    ack = ward.catch_up(
        offline,
        target,
        head.root(),
        _cached(store, links, _T0 + target),
        _serves(links),
    )
    assert ack.counter == target
    assert (
        ack.new_root == head.root()
    )  # the head read against, though nothing is persisted
    assert not ack.persisted

    _res, rec = _read(offline, head, lambda p: ward.get_entry(offline, _APP, b"b", p))
    assert "two" in rec.text
    assert "unverified entry" in rec.title
    assert _signed_date_warning(_T0 + target) in rec.squashed


def _allow_persist(session: Session) -> _Recorded:
    """Allow catch-up to persist for this wallet, walking the held screen."""
    rec = _Recorded()
    with session.test_ctx as ctx:
        ctx.set_input_flow(
            InputFlowConfirmAllWarnings(session, on_page=rec.on_page).get()
        )
        ward.set_persist_without_wm(session, True)
    return rec


@pytest.mark.models("core")
def test_ward_catch_up_persists_when_the_user_allows_it(session: Session):
    """THE USER'S SETTING: the cached-attested head becomes the STORED head, so a later session
    reads from it too -- still under the dated warning, since no WM attested it live."""
    store = WardTrie()
    links, head, target, _base_root = _away(session, store)
    rec = _allow_persist(session)
    assert "keep state without wm" in rec.title

    ack = ward.catch_up(
        session.test_ctx.get_session(),
        target,
        head.root(),
        _cached(store, links, _T0 + target),
        _serves(links),
    )
    assert ack.persisted
    assert (ack.counter, ack.new_root) == (target, head.root())

    later = session.test_ctx.get_session()
    _res, rec = _read(later, head, lambda p: ward.get_entry(later, _APP, b"b", p))
    assert "two" in rec.text
    assert _signed_date_warning(_T0 + target) in rec.squashed


@pytest.mark.models("core")
def test_ward_catch_up_stops_persisting_once_the_user_withdraws(session: Session):
    """Withdrawing needs no screen, and the next catch-up is for its session only again."""
    store = WardTrie()
    links, head, target, _base_root = _away(session, store)
    _allow_persist(session)
    ward.set_persist_without_wm(session, False)

    ack = ward.catch_up(
        session.test_ctx.get_session(),
        target,
        head.root(),
        _cached(store, links, _T0 + target),
        _serves(links),
    )
    assert not ack.persisted


@pytest.mark.models("core")
def test_ward_persists_a_verified_head_with_an_earlier_date(session: Session):
    """A signed date is display metadata, including when the manager clock moves back."""
    store = WardTrie()
    links, head, target, _base_root = _away(session, store)
    _allow_persist(session)
    ack = ward.catch_up(
        session.test_ctx.get_session(),
        target,
        head.root(),
        _cached(store, links, _T0),
        _serves(links),
    )
    assert ack.counter == target
    assert ack.persisted


# --- the MVP build: no WARD Manager (`--ward-without-wm`) ----------------------------------


@pytest.mark.models("core")
@pytest.mark.ward_wm("without")
def test_ward_without_a_wm_catches_up_and_writes_on_its_own_chain(session: Session):
    """THE MVP LOOP: catch up to genesis, write, store the write, catch up to it. Every head is
    moved by the chain alone and persisted, the write is signed for the HOST (TAG_STEP) so it can
    refuse one this wallet did not make, and a read is proved but never current."""
    store = WardTrie()
    ack = ward.catch_up(session, 0, None, None, store.links_ending_at)
    assert ack.persisted and ack.counter == 0
    assert ack.new_root is None  # genesis: the empty tree

    res, _rec = _write(
        session,
        store,
        lambda p: ward.set_entry(session, _APP, b"addr1", b"Petr_label", p),
        "ward_set_entry",
    )
    ward.apply(store, res)
    link = store.links[-1]
    assert verify_wm_sig(
        _WARD_ID, link[0], link[1], link[2], link[3], res.wm_sig, TAG_STEP
    )
    # ...and it is not a WM authorisation: the WM's tag does not verify over the same bytes
    assert not verify_wm_sig(_WARD_ID, link[0], link[1], link[2], link[3], res.wm_sig)

    ack = ward.catch_up(
        session, store.counter, store.root(), None, store.links_ending_at
    )
    assert ack.persisted and ack.counter == store.counter == 1
    assert ack.new_root == store.root()

    later = session.test_ctx.get_session()
    _res, rec = _read(later, store, lambda p: ward.get_entry(later, _APP, b"addr1", p))
    assert "Petr_label" in rec.text
    assert "unverified entry" in rec.title
    assert "not proven current" in rec.text.lower()


@pytest.mark.models("core")
@pytest.mark.ward_wm("without")
def test_ward_without_a_wm_refuses_the_wm_routes_and_the_setting(session: Session):
    # A sync is only the lookup a host opens the wallet's store with: it opens no round, so every
    # WM route has none to stand on.
    ack = ward.sync(session)
    assert ack.nonce is None and ack.session_proof is None
    with pytest.raises(exceptions.TrezorFailure, match="no sync round in progress"):
        ward.verify_chain(session, (0, None, 0, None, 0, bytes(64)), _serves([]))
    # the rejoin is a WardVerifyChain too, and needs the same round
    with pytest.raises(exceptions.TrezorFailure, match="no sync round in progress"):
        ward.rejoin(session, 0, (0, None, 1, None, 0, bytes(64)), _serves([]))
    with pytest.raises(exceptions.TrezorFailure, match="no WARD Manager"):
        ward.set_persist_without_wm(session, True)


@pytest.mark.models("core")
@pytest.mark.ward_wm("without")
def test_ward_without_a_wm_still_refuses_an_older_head_or_a_foreign_chain(
    session: Session,
):
    """The chain is the only authority here, so its two checks matter more, not less."""
    store = WardTrie()
    ward.catch_up(session, 0, None, None, store.links_ending_at)
    for value in (b"one", b"two"):
        res, _rec = _write(
            session,
            store,
            lambda p, v=value: ward.set_entry(session, _APP, b"a", v, p),
            "ward_set_entry",
        )
        ward.apply(store, res)
        older = (store.counter - 1, store.links[-1][1])
        ward.catch_up(session, store.counter, store.root(), None, store.links_ending_at)

    with pytest.raises(exceptions.TrezorFailure, match="older than this device"):
        ward.catch_up(session, older[0], older[1], None, store.links_ending_at)

    forged = [_link(store.counter, b"\x00" * 32, store.counter + 1, b"\xbb" * 32)]
    with pytest.raises(
        exceptions.TrezorFailure,
        match="that head does not descend from this device's head",
    ):
        ward.catch_up(session, store.counter + 1, b"\xbb" * 32, None, _serves(forged))


@pytest.mark.models("core")
def test_ward_catch_up_refuses_a_head_the_wm_never_attested(session: Session):
    """A LOST RACE, or a head built from authorisations that were never published: every link is
    genuine, but no WM signature names the head, so the device does not read from it."""
    store = WardTrie()
    links, head, target, _base_root = _away(session, store)
    forged = _cached(store, links, _T0 + target, to=(target, b"\xbb" * 32))

    with pytest.raises(exceptions.TrezorFailure, match="never attested"):
        ward.catch_up(
            session.test_ctx.get_session(), target, head.root(), forged, _serves(links)
        )


@pytest.mark.models("core")
def test_ward_catch_up_accepts_verified_history_with_an_earlier_date(session: Session):
    """A signed date is display metadata, including when the manager clock moves back."""
    store = WardTrie()
    links, head, target, _base_root = _away(session, store)
    ack = ward.catch_up(
        session.test_ctx.get_session(),
        target,
        head.root(),
        _cached(store, links, _T0),
        _serves(links),
    )
    assert ack.counter == target
    assert not ack.persisted


@pytest.mark.models("core")
def test_ward_catch_up_persists_nothing(session: Session):
    """The next session reads the STORED head again: a proof against the caught-up tree fails."""
    store = WardTrie()
    links, head, target, _base_root = _away(session, store)
    ward.catch_up(
        session.test_ctx.get_session(),
        target,
        head.root(),
        _cached(store, links, _T0 + target),
        _serves(links),
    )

    later = session.test_ctx.get_session()
    with pytest.raises(exceptions.TrezorFailure, match="trusted root"):
        ward.get_entry(later, _APP, b"b", ward.store_provider(head))


@pytest.mark.models("core")
def test_ward_catch_up_refuses_a_head_older_than_the_stored_one(session: Session):
    """Serving a device an older head without the WM is detected before any link is asked."""
    store = WardTrie()
    _seed(session, store, b"a", b"one")
    old_counter, old_root = store.counter, store.root()
    _seed(session, store, b"b", b"two")

    offline = session.test_ctx.get_session()

    def no_links(*_args):
        raise AssertionError("the device must refuse before asking for links")

    attested = _cached(
        store, [(old_counter - 1, None, old_counter, old_root, b"")], _T0
    )
    with pytest.raises(exceptions.TrezorFailure, match="older than this device"):
        ward.catch_up(offline, old_counter, old_root, attested, no_links)


@pytest.mark.models("core")
def test_ward_without_the_wm_a_read_from_an_older_tree_is_refused(session: Session):
    """The other way to serve an older root: answer a read with a proof from an earlier tree."""
    store = WardTrie()
    _seed(session, store, b"a", b"one")
    older = _subset(store, [expected_entry_key(_K_PATH, _APP, b"a")])
    older.counter = store.counter
    _seed(session, store, b"b", b"two")

    offline = session.test_ctx.get_session()
    with pytest.raises(exceptions.TrezorFailure, match="trusted root"):
        ward.get_entry(offline, _APP, b"a", ward.store_provider(older))


@pytest.mark.models("core")
def test_ward_catch_up_refuses_a_chain_that_does_not_reach_the_stored_head(
    session: Session,
):
    """Every link genuine and the head genuinely attested -- but the chain under it starts from
    another state at this device's counter, so it is not this device's history. A tampered link
    is refused a step earlier, on its MAC."""
    store = WardTrie()
    links, head, target, base_root = _away(session, store)
    base_counter = target - 2
    elsewhere = bytes([0xEE]) * 32
    assert elsewhere != base_root
    # the same two steps, re-minted from a root this device never held
    other = [_link(base_counter, elsewhere, base_counter + 1, links[0][3]), links[1]]

    with pytest.raises(
        exceptions.TrezorFailure,
        match="that head does not descend from this device's head",
    ):
        ward.catch_up(
            session.test_ctx.get_session(),
            target,
            head.root(),
            _cached(store, links, _T0 + target),
            _serves(other),
        )

    # the host's own link with its predecessor edited: the MAC no longer covers it
    tampered = [links[0][:1] + (links[0][1][:-1] + b"\x00",) + links[0][2:], links[1]]
    with pytest.raises(exceptions.TrezorFailure, match="chain link is not authorised"):
        ward.catch_up(
            session.test_ctx.get_session(),
            target,
            head.root(),
            _cached(store, links, _T0 + target),
            _serves(tampered),
        )


@pytest.mark.models("core")
def test_ward_catch_up_is_refused_with_an_attested_head(session: Session):
    store = WardTrie()
    links, head, target, _base_root = _away(session, store)
    with pytest.raises(
        exceptions.TrezorFailure, match="already has a WM-attested head"
    ):
        ward.catch_up(
            session,
            target,
            head.root(),
            _cached(store, links, _T0 + target),
            _serves(links),
        )


@pytest.mark.models("core")
def test_ward_catches_up_further_than_one_ack_can_carry(session: Session):
    """THE REASON THE WALK IS A PULL, and the case the old forward push could not express.

    Links used to travel as one unchunked repeated field in an 8704-byte buffer -- about 77 of
    them -- so a device further behind than that could not catch up in a single message at all,
    and the workaround was to persist intermediate heads proved by archived attestations. Pulling
    them instead moves that ceiling from the WALK to one ACK: the device asks again, and again,
    and nothing is persisted until it arrives.

    `max_links_per_ack=2` here stands in for the buffer. Five transitions therefore take three
    round trips, and the call count is asserted rather than assumed -- a walk that silently fitted
    everything into one ack would pass every other assertion in this test.
    """
    store = WardTrie()
    k1 = _seed(session, store, b"a", b"one")
    k2 = _seed(session, store, b"b", b"two")
    k3 = _seed(session, store, b"c", b"three")
    base_counter, base_root = store.counter, store.root()

    # five transitions made elsewhere while this device was away; distinct leaf sets, so
    # distinct roots -- a repeat would let a step be satisfied by the wrong link
    states = [
        _subset(store, [k1]),
        _subset(store, [k1, k2]),
        _subset(store, [k2, k3]),
        _subset(store, [k1, k2, k3]),
        _subset(store, [k3]),
    ]
    assert len({st.root() for st in states}) == len(states)

    links = []
    counter, root = base_counter, base_root
    for st in states:
        links.append(_link(counter, root, counter + 1, st.root()))
        counter, root = counter + 1, st.root()
    head, target = states[-1], counter

    wm = _wm_for(store)
    ack = ward.sync(session)
    root = head.root()
    sig = wm.sign(
        ack.ward_id,
        ack.nonce,
        *_step_into(store, target, root, links),
        target,
        root,
        _T0 + target,
    )
    attestation = (
        *_step_into(store, target, root, links),
        target,
        root,
        _T0 + target,
        sig,
    )

    asked = []
    serve = _serves(links)

    def counting(to_counter, to_root, limit):
        asked.append(to_counter)
        return serve(to_counter, to_root, limit)

    res = ward.verify_chain(session, attestation, counting, max_links_per_ack=2)

    assert res.counter == target
    assert res.new_root == head.root()
    # THE PULL ACTUALLY LOOPED: three acks for five links, each request naming the state whose
    # predecessor it wants -- walking DOWN from the anchored head, not up from our own.
    assert asked == [target, target - 2, target - 4]

    # ...and the tree it adopted is the one it now verifies reads against
    head.counter = target
    _res, rec = _read(session, head, lambda p: ward.get_entry(session, _APP, b"c", p))
    assert "three" in rec.text


@pytest.mark.models("core")
def test_ward_catches_up_across_a_revert_to_a_state_below_its_own_head(
    session: Session,
):
    """The walk crosses a DEMOTION, and the state it restores is one from below this device.

    Another device rolled the wallet back while this one was away. The counter still moved
    forward -- `rollback` emits (c, head) -> (c+1, an older root) -- so the history is walkable
    and the backward chain reaches this device's head exactly as it would across ordinary writes.
    What comes out the far end is a HIGHER counter carrying an OLDER tree: the adopted root here
    is the one the wallet had before this device's own last write.

    That combination is what makes a revert different from everything else the walk can cross. An
    ordinary catch-up only ever adds; this one takes away, and what it takes away is a change this
    device already saw as committed.

    SO THE DEVICE SAYS SO, AND ONLY SAYS SO. `warn_reached_by_revert` shows a warning after the
    adoption. Not a confirmation: the demotion already happened, a holder of this wallet's K_auth
    issued it behind a hold-to-confirm screen, and the WM accepted it. This device is catching up
    to what the wallet already is, and refusing would not undo anything -- it would only leave the
    device unable to sync. A prompt answerable one way is an obstacle, not consent.

    DELIBERATELY NOT DONE: re-queuing the discarded changes. A rollback is a deliberate act, and
    republishing what it discarded is this device overruling another's decision -- with two
    devices it does not even terminate, since A reverts, B republishes and A reverts again.

    A COUNT IS THE WHOLE ANSWER, decided rather than settled for. Naming the discarded entries
    would need the counter the restored root originally belonged to, which is not on
    `WardChainLink` and could only be put there inside `auth_commit`'s preimage -- anything
    outside the MAC is forgeable. What a user acts on is that the wallet went backwards and by how
    many steps; the entries themselves are what the next read shows against the restored tree.
    """
    store = WardTrie()
    k1 = _seed(session, store, b"a", b"one")
    _seed(session, store, b"b", b"two")
    here_counter, here_root = store.counter, store.root()

    # The state the wallet held BEFORE this device's last write -- a1 alone. This is what the
    # demotion restores, and it sits below `here_counter`.
    restored = _subset(store, [k1])
    assert restored.root() != here_root

    # elsewhere: one ordinary write, then a demotion back past both of them
    mid = _subset(store, [])
    links = [
        _link(here_counter, here_root, here_counter + 1, mid.root()),
        _revert_link(here_counter + 1, mid.root(), here_counter + 2, restored.root()),
    ]
    target = here_counter + 2

    wm = _wm_for(store)
    ack = ward.sync(session)
    root = restored.root()
    sig = wm.sign(
        ack.ward_id,
        ack.nonce,
        *_step_into(store, target, root, links),
        target,
        root,
        _T0 + target,
    )
    attestation = (
        *_step_into(store, target, root, links),
        target,
        root,
        _T0 + target,
        sig,
    )

    # ONE REQUEST: the host serves both predecessors in a single ack, since `_serves` walks the
    # chain it was given. Then the WARNING, then the ack.
    rec = _Recorded()
    with session.test_ctx as ctx:
        ctx.set_expected_responses(
            [
                m.WardChainRequest,
                m.ButtonRequest(name="ward_chain_revert"),
                m.WardAdoptAck,
            ]
        )
        ctx.set_input_flow(
            InputFlowConfirmAllWarnings(session, on_page=rec.on_page).get()
        )
        res = ward.verify_chain(session, attestation, _serves(links))

    # THE SCREEN IS THE POINT. Adoption already happened and cannot be refused -- declining would
    # not undo the demotion, only leave this device unable to sync -- so this is told, not asked.
    # What must not happen is silence: a change the user approved is gone.
    # A COUNT OF REVERTS, not of the changes they discarded: the link does not say which counter
    # the restored root came from (here it discarded two), so the device cannot count those.
    assert _revert_warning(1) in rec.squashed
    # ...and the same count goes back to the host, for a UI that wants to say it too
    assert res.reverts_crossed == 1

    # A HIGHER COUNTER CARRYING AN OLDER TREE. Both halves matter: the counter must advance or the
    # device would be going backwards, and the root must be the old one or nothing was restored.
    assert res.counter == target
    assert res.new_root == restored.root()
    assert res.new_root != here_root

    # the restored tree is what reads verify against now, and the entry that survived the
    # demotion still opens
    restored.counter = target
    _res, rec = _read(
        session, restored, lambda p: ward.get_entry(session, _APP, b"a", p)
    )
    assert "one" in rec.text


@pytest.mark.models("core")
def test_ward_catch_up_across_a_revert_reports_it_in_the_ack(session: Session):
    """WardCatchUp crosses a revert like the chain walk does and reports it in `reverts_crossed`
    and the restored `new_root`. It shows NO screen for it: nothing is adopted live, and every
    read of a caught-up head already carries the warning that reverts may be missing."""
    store = WardTrie()
    k1 = _seed(session, store, b"a", b"one")
    _seed(session, store, b"b", b"two")
    here_counter, here_root = store.counter, store.root()
    restored = _subset(store, [k1])
    mid = _subset(store, [])
    links = [
        _link(here_counter, here_root, here_counter + 1, mid.root()),
        _revert_link(here_counter + 1, mid.root(), here_counter + 2, restored.root()),
    ]
    target = here_counter + 2

    offline = session.test_ctx.get_session()
    with offline.test_ctx as ctx:
        ctx.set_expected_responses([m.WardChainRequest, m.WardAdoptAck])
        ack = ward.catch_up(
            offline,
            target,
            restored.root(),
            _cached(store, links, _T0 + target),
            _serves(links),
        )
    assert ack.counter == target
    assert ack.new_root == restored.root()
    assert ack.reverts_crossed == 1
    assert not ack.persisted
    assert ack.wm_behind is None and ack.discarded is None


@pytest.mark.models("core")
def test_ward_gap_a_rolled_back_device_cannot_adopt_without_its_links(session: Session):
    """GAP: a device stands on a state a rollback removed, and its host lacks the links up to it.

    This device wrote #2 (b) on top of #1 (a). Elsewhere, another device wrote #3 on top of #2 and
    the wallet was then ROLLED BACK to #1: the revert #3 -> #4 carries #1's root. A rollback is
    what a wallet does when hosts lost history, so the host this device now syncs through holds
    the history up to #1 and the revert -- but neither this device's own #1 -> #2 nor #2 -> #3.

    EVERY WAY FORWARD WALKS THOSE LINKS, so each is refused:
    - the ordinary sync (`WardVerifyChain`) walks back from #4 to this device's #2: it needs
      #2 -> #3;
    - rejoin (`WardVerifyChain` with `fork_counter`) walks both branches back to the fork point: the same links;
    - a rollback to the attested #1 (`WardRollback` with `attested_target`) checks #1 against
      this device's own history: it needs #1 -> #2.
    The device can neither adopt the wallet's head, nor roll back, nor write, until the links
    turn up; the control at the end shows that, served them, the ordinary sync adopts #4 at once.

    Nothing here is wrong in itself -- each refusal guards a real check -- but together they
    strand the device for as long as the links stay lost. WHEN THE GAP IS CLOSED (an adoption
    that leans on the WM's archived acceptance of this device's head instead of the lost links),
    the refusals below become that path.
    """
    store = WardTrie()
    _seed(session, store, b"a", b"one")
    target_counter, target_root = store.counter, store.root()
    into_target = _link_into(store, target_counter)
    _seed(session, store, b"b", b"two")
    here_counter, here_root = store.counter, store.root()
    own_link = _link_into(store, here_counter)

    # elsewhere: one more write on top of this device's head, then the rollback to #1
    n_counter, n_root = here_counter + 1, _subset(store, []).root()
    assert n_root not in (here_root, target_root)
    write = _link(here_counter, here_root, n_counter, n_root)
    revert = _revert_link(n_counter, n_root, n_counter + 1, target_root)
    head_counter = n_counter + 1

    wm = _wm_for(store)
    wm.force_head(
        _WARD_ID, head_counter, target_root, _T0 + head_counter, n_counter, n_root
    )

    # what the host holds: the history up to #1 and the revert, nothing between
    held = [lnk for lnk in store.links if lnk is not own_link] + [revert]

    def open_round() -> tuple:
        ack = _sync_challenge(session, wm)
        return wm.open_session(ack.ward_id, ack.nonce, ack.session_proof)

    # 1. the ordinary sync: the walk back from #4 stops at #3
    with pytest.raises(exceptions.TrezorFailure, match="cannot continue the chain"):
        ward.verify_chain(session, open_round(), _serves(held))

    # 2. rejoin at #1, the last state both would share: the same walk
    with pytest.raises(exceptions.TrezorFailure, match="cannot continue the chain"):
        ward.rejoin(session, target_counter, open_round(), _serves(held))

    # 3. a rollback to the attested #1: checked against this device's own #2, via #1 -> #2
    receipt = wm.acceptance(_WARD_ID, *into_target[:4])
    assert receipt is not None
    evidence = m.WardChainLink(
        from_counter=into_target[0],
        from_root=into_target[1],
        to_counter=into_target[2],
        to_root=into_target[3],
        auth_commit=into_target[4],
        acceptance=receipt,
    )
    ack = _sync_challenge(session, wm)
    fc, fr, tc, tr, ts, sig = wm.open_session(ack.ward_id, ack.nonce, ack.session_proof)
    with pytest.raises(exceptions.TrezorFailure, match="cannot continue the chain"):
        with session.test_ctx as ctx:
            ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
            ward.rollback(
                session,
                fc,
                fr,
                tc,
                tr,
                sig,
                recovered_counter=target_counter,
                recovered_root=target_root,
                timestamp=ts,
                attested_target=evidence,
                link_source=_serves(held),
                acceptance_source=wm.acceptance_source(_WARD_ID),
            )

    # the device is where it was: nothing above was adopted
    assert ward.sync(session).counter == here_counter

    # CONTROL: served the lost links, the ordinary sync adopts #4 and says what it discarded
    attestation = open_round()
    rec = _Recorded()
    with session.test_ctx as ctx:
        ctx.set_input_flow(
            InputFlowConfirmAllWarnings(session, on_page=rec.on_page).get()
        )
        res = ward.verify_chain(session, attestation, _serves(held + [own_link, write]))
    assert res.reverts_crossed == 1
    assert "discarded" in rec.text
    assert ward.sync(session).counter == head_counter


@pytest.mark.models("core")
def test_ward_gap_a_device_at_the_rollback_target_cannot_adopt_it(session: Session):
    """GAP, WIDER THAN IT LOOKS: the device stands exactly ON the state the wallet rolled back to.

    This device holds #1. Elsewhere another device wrote #2, whose records never reached a host,
    and the wallet was rolled back to #1 because no host could build #2: the revert #2 -> #3
    carries #1's root -- THIS device's root. Yet the device cannot adopt #3: walking back from
    #3, the revert lands on #2, and the link into #2 is the very record that was lost. Served on
    its own, the revert is a step from #2, not from #1.

    So after an attested rollback over lost records, EVERY device except the one that approved
    it is stranded until the lost records turn up -- even one whose tree already is the new
    head's tree. Only the approving device gets through, on the demotion consent it recorded.
    """
    store = WardTrie()
    _seed(session, store, b"a", b"one")
    here_counter, here_root = store.counter, store.root()

    # elsewhere: #2, lost before any host held it, then the rollback to #1
    lost_counter, lost_root = here_counter + 1, _subset(store, []).root()
    assert lost_root != here_root
    lost = _link(here_counter, here_root, lost_counter, lost_root)
    revert = _revert_link(lost_counter, lost_root, lost_counter + 1, here_root)
    head_counter = lost_counter + 1

    wm = _wm_for(store)
    wm.force_head(
        _WARD_ID, head_counter, here_root, _T0 + head_counter, lost_counter, lost_root
    )
    held = list(store.links) + [revert]

    def open_round() -> tuple:
        ack = _sync_challenge(session, wm)
        return wm.open_session(ack.ward_id, ack.nonce, ack.session_proof)

    # the walk: from #3 the revert lands on #2, and the link into #2 is lost
    with pytest.raises(exceptions.TrezorFailure, match="cannot continue the chain"):
        ward.verify_chain(session, open_round(), _serves(held))

    # the one step a host can offer instead -- the revert itself -- starts at #2, not here
    with pytest.raises(exceptions.TrezorFailure, match="cannot continue the chain"):
        ward.verify_chain(session, open_round(), _serves([revert]))

    assert ward.sync(session).counter == here_counter

    # CONTROL: with the lost link, the walk adopts #3 -- the same tree, one revert crossed
    attestation = open_round()
    with session.test_ctx as ctx:
        ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
        res = ward.verify_chain(session, attestation, _serves(held + [lost]))
    assert res.reverts_crossed == 1
    assert ward.sync(session).counter == head_counter


@pytest.mark.models("core")
def test_ward_verify_chain_brings_a_fresh_session_online(session: Session):
    """Adopting through the chain latches the session online, as every adoption does.

    Both routes end in the same place -- a head bound to a WM attestation -- and this one is
    the STRICTER, since it also proves authorised descent from the head the device already
    held. It nevertheless used to leave the session OFFLINE: the single-step adoption that existed
    beside it called `mark_online` and `verify_chain` did not. Every read then fell back to the offline store and every write
    refused, with nothing on screen to say why.

    IT HID BECAUSE THE LATCH IS PER SESSION WHILE THE ROOT IS IN FLASH. Any test that seeds an
    entry has already adopted a head, so it is online long before the chain is exercised -- which is
    why `test_ward_catches_up_across_transitions_it_never_saw` reads successfully either way. A
    fresh session is what separates the two, and it is also the real case: multi-device catch-up
    arrives on a connection that has not adopted yet, so the stronger route was precisely the one
    a device could not come online by.
    """
    store = WardTrie()
    _seed(session, store, b"addr1", b"Petr_label")

    # A new session starts offline; the stored root survives -- see
    # `test_ward_root_survives_a_new_session`.
    fresh = session.test_ctx.get_session()

    # Confirm the head the device already holds: a walk of no links.
    # NO LINKS: the attested head IS the device's head, so there is nothing to fold. The empty
    # chain is the "what I hold is current" case, and the terminal counter and root checks still
    # have to agree -- so this exercises adoption without needing transitions to invent.
    wm = _wm_for(store)
    ack = _sync_challenge(fresh, wm)
    root = store.root()
    wm.force_head(
        ack.ward_id,
        store.counter,
        root,
        _T0 + store.counter,
        *_step_into(store, store.counter, root),
    )
    fc, fr, c, r, _t, sig = wm.open_session(ack.ward_id, ack.nonce, ack.session_proof)

    res = ward.verify_chain(
        fresh, (fc, fr, c, r, _T0 + store.counter, sig), _serves([])
    )
    assert res.counter == store.counter
    assert res.new_root == store.root()

    # THE ASSERTION. A read only reaches the host once the session is online -- offline it is
    # served from the device's own store and never emits `WardEntryRequest` at all -- so
    # `_read`'s expected-response check is itself the test, and the value merely confirms the
    # answer came from the tree the chain adopted.
    _res, rec = _read(fresh, store, lambda p: ward.get_entry(fresh, _APP, b"addr1", p))
    assert "Petr_label" in rec.text


@pytest.mark.models("core")
def test_ward_refuses_a_chain_with_a_gap(session: Session):
    """A jump longer than any batch may carry is refused, however authentic the link.

    A batch legitimately advances by the changes it carries, up to MAX_BATCH; anything longer is
    not a transition any device mints, so it is refused before its MAC is computed."""
    store = WardTrie()
    k1 = _seed(session, store, b"a", b"one")
    base_counter, base_root = store.counter, store.root()
    head = _subset(store, [k1])

    # jumps further than MAX_BATCH counters in one link
    far = _MAX_BATCH + 1
    links = [_link(base_counter, base_root, base_counter + far, head.root())]

    wm = _wm_for(store)
    ack = ward.sync(session)
    target = base_counter + far
    root = head.root()
    # THE ATTESTATION IS CONTIGUOUS, deliberately -- an attested step longer than MAX_BATCH is
    # refused at the attestation check, before the walk. Naming `target - 1` puts the gap where
    # this test wants it: in the LINK, so `verify_chain_step_back` is the thing that refuses it.
    sig = wm.sign(
        ack.ward_id, ack.nonce, target - 1, base_root, target, root, _T0 + target
    )
    attestation = (target - 1, base_root, target, root, _T0 + target, sig)

    with pytest.raises(
        exceptions.TrezorFailure,
        match="chain link must step the counter back by 1 to MAX_BATCH",
    ):
        ward.verify_chain(session, attestation, _serves(links))


@pytest.mark.models("core")
def test_ward_refuses_a_chain_that_does_not_start_at_its_own_head(session: Session):
    """The baseline is the device's own head, never one the host names."""
    store = WardTrie()
    k1 = _seed(session, store, b"a", b"one")
    _seed(session, store, b"b", b"two")
    head = _subset(store, [k1])
    # ...and it must genuinely differ, or the "wrong" baseline is the device's own head
    # and the chain verifies correctly -- a test that cannot fail for its stated reason
    assert head.root() != store.root()

    target = store.counter + 1
    # a link starting from a root this device is not at
    links = [_link(store.counter, head.root(), target, head.root())]

    wm = _wm_for(store)
    ack = ward.sync(session)
    root = head.root()
    sig = wm.sign(
        ack.ward_id,
        ack.nonce,
        *_step_into(store, target, root, links),
        target,
        root,
        _T0 + target,
    )
    attestation = (
        *_step_into(store, target, root, links),
        target,
        root,
        _T0 + target,
        sig,
    )

    with pytest.raises(
        exceptions.TrezorFailure, match="does not descend from this device's head"
    ):
        ward.verify_chain(session, attestation, _serves(links))


@pytest.mark.models("core")
def test_ward_refuses_an_unauthorised_link(session: Session):
    """Without K_auth a link cannot be minted, so the host cannot invent a step."""
    store = WardTrie()
    k1 = _seed(session, store, b"a", b"one")
    base_counter, base_root = store.counter, store.root()
    head = _subset(store, [k1])
    target = base_counter + 1

    forged = [(base_counter, base_root, target, head.root(), bytes(32))]

    wm = _wm_for(store)
    ack = ward.sync(session)
    root = head.root()
    # A SYNTHETIC STEP OUT OF THE DEVICE'S HEAD.
    sig = wm.sign(
        ack.ward_id,
        ack.nonce,
        *_step_into(store, target, root, forged),
        target,
        root,
        _T0 + target,
    )
    attestation = (
        *_step_into(store, target, root, forged),
        target,
        root,
        _T0 + target,
        sig,
    )

    # The attestation names the step this forged link claims, so the walk gets as far as the MAC
    # -- which is the check under test. Naming anything else would refuse it a gate earlier, on
    # the predecessor, and this test would stop exercising `verify_chain_step_back`.
    with pytest.raises(exceptions.TrezorFailure, match="not authorised"):
        ward.verify_chain(session, attestation, _serves(forged))


@pytest.mark.models("core")
def test_ward_refuses_a_chain_that_ends_somewhere_else(session: Session):
    """Descent is not currency. A perfectly authorised chain to a DIFFERENT head than the
    one attested must still be refused, or the two guarantees would not compose."""
    store = WardTrie()
    k1 = _seed(session, store, b"a", b"one")
    base_counter, base_root = store.counter, store.root()
    elsewhere = _subset(store, [k1])
    attested = _subset(store, [])
    # the whole point is that the chain ends somewhere the attestation did not name
    assert elsewhere.root() != attested.root()

    links = [_link(base_counter, base_root, base_counter + 1, elsewhere.root())]
    target = base_counter + 1

    wm = _wm_for(store)
    ack = ward.sync(session)
    root = attested.root()  # attests a different root than the walk will reach
    sig = wm.sign(
        ack.ward_id,
        ack.nonce,
        *_step_into(store, target, root, links),
        target,
        root,
        _T0 + target,
    )
    attestation = (
        *_step_into(store, target, root, links),
        target,
        root,
        _T0 + target,
        sig,
    )

    # SERVED UNCONDITIONALLY, not through `_serves`. The anchor is the ATTESTED root now, so an
    # HONEST host would filter this link out -- it ends somewhere the device never asked about --
    # and the walk would die on "the host cannot continue the chain" without the firmware's
    # end-of-link check ever running. A MISBEHAVING host is exactly what that check exists for,
    # so the source here answers every request with the same wrong link.
    with pytest.raises(
        exceptions.TrezorFailure, match="does not end at the running root"
    ):
        ward.verify_chain(session, attestation, lambda _tc, _tr, _limit: links)


@pytest.mark.models("core")
def test_ward_a_write_emits_its_own_authorisation(session: Session):
    """Each write hands back the link that authorises it, and the host records it.

    Those links are what a device catching up later consumes; a host that dropped them
    could not prove its own history.
    """
    store = WardTrie()
    _seed(session, store, b"a", b"one")
    _seed(session, store, b"b", b"two")

    assert len(store.links) == 2
    for from_counter, _fr, to_counter, _tr, ac in (lnk[:5] for lnk in store.links):
        assert to_counter == from_counter + 1
        assert ac is not None and len(ac) == 32
    # ...and they chain: each link starts where the previous ended
    assert store.links[0][2] == store.links[1][0]
    assert store.links[0][3] == store.links[1][1]


# --- rollback: the escape from a stuck wallet ----------------------------------------


class _World:
    """One wallet seen from a sync test: this device, a host, the WM -- and the wallet's OTHER devices.

    A scenario builder, so a test says what happened rather than how to stage it:

        world.write(b"a", b"one")                 this device writes, and the WM confirms it
        world.wm_restores_to(state)               the WM's register comes back from a backup
        world.other_device_writes(root, ...)      another device advances the WM, AUTHENTICATED
        world.sync()                              a round: the WM's attestation of its head, kept

    THE OTHER DEVICES ARE THE ORACLE, which holds K_auth and K_sig because it holds the seed --
    exactly what a second device of this wallet would. Their writes go through `MockWM.advance`,
    so the WM checks the predecessor against its own head and verifies a real `wm_sig`, rather than
    being told a head. The links they mint are kept in `elsewhere`, and the host serves them
    alongside its own log -- a host sees every device's publications.
    """

    def __init__(self, session: Session) -> None:
        self.session = session
        self.store = WardTrie()
        self.wm = _wm_for(self.store)
        self.elsewhere: list = []
        self._k_sig = derive_k_sig(_SEED)

    @property
    def head(self) -> tuple:
        """This device's head as the host last recorded it: (counter, root)."""
        return self.store.counter, self.store.root()

    def key(self, identifier: bytes) -> bytes:
        return expected_entry_key(_K_PATH, _APP, identifier)

    def write(self, identifier: bytes, value: bytes) -> bytes:
        """This device writes, the host applies it, and the next round adopts it."""
        return _seed(self.session, self.store, identifier, value)

    def delete(self, identifier: bytes) -> None:
        """This device deletes an entry, the host applies it, and the next round adopts it."""
        res, _rec = _write(
            self.session,
            self.store,
            lambda p: ward.delete_entry(self.session, _APP, identifier, p),
            "ward_delete_entry",
        )
        ward.apply(self.store, res)
        _confirm(self.session, self.store)

    def tree_of(self, *identifiers: bytes) -> bytes:
        """The root of a tree holding only these of this wallet's genuine leaves."""
        return _subset(self.store, [self.key(i) for i in identifiers]).root()

    def wm_restores_to(self, state: tuple) -> None:
        """DISASTER RECOVERY: the WM's register comes back from a backup taken at `state`."""
        counter, root = state
        self.wm.restore_backup(
            _WARD_ID,
            counter,
            root,
            _T0 + counter,
            *_step_into(self.store, counter, root),
        )

    def _other_session(self) -> bytes:
        """Another device syncs: its own round nonce becomes the WM's session, which ends this
        device's -- its next publication needs a sync first, as in practice."""
        import os

        nonce = os.urandom(32)
        self.wm.open_session(
            _WARD_ID,
            nonce,
            session_proof(self._k_sig, _WARD_ID, self.wm.challenge(_WARD_ID), nonce),
        )
        return nonce

    def other_device_writes(self, *roots: bytes) -> tuple:
        """Another device syncs, then advances the WM from its current head, one new root per
        step, all in its one session."""
        counter, root = self.wm.head(_WARD_ID)
        other = self._other_session()
        for new_root in roots:
            sig = oracle_wm_sig(
                self._k_sig,
                _WARD_ID,
                counter,
                root,
                counter + 1,
                new_root,
                TAG_WM_HEAD,
                other,
            )
            self.wm.advance(
                _WARD_ID, counter, root, counter + 1, new_root, sig, _T0 + counter + 1
            )
            self.elsewhere.append(_link(counter, root, counter + 1, new_root))
            counter, root = counter + 1, new_root
        return counter, root

    def other_device_writes_batch(self, n: int, new_root: bytes) -> tuple:
        """Another device syncs and publishes ONE transition carrying `n` changes: counter += n,
        one link."""
        counter, root = self.wm.head(_WARD_ID)
        sig = oracle_wm_sig(
            self._k_sig,
            _WARD_ID,
            counter,
            root,
            counter + n,
            new_root,
            TAG_WM_HEAD,
            self._other_session(),
        )
        self.wm.advance(
            _WARD_ID, counter, root, counter + n, new_root, sig, _T0 + counter + n
        )
        self.elsewhere.append(_link(counter, root, counter + n, new_root))
        return counter + n, new_root

    def other_device_reverts(self, restored_root: bytes) -> tuple:
        """Another device syncs and publishes a REVERT from the WM's head to `restored_root`,
        one counter on -- what its `WardRollback` mints."""
        counter, root = self.wm.head(_WARD_ID)
        sig = oracle_wm_sig(
            self._k_sig,
            _WARD_ID,
            counter,
            root,
            counter + 1,
            restored_root,
            TAG_WM_REVERT,
            self._other_session(),
        )
        self.wm.advance(
            _WARD_ID, counter, root, counter + 1, restored_root, sig, _T0 + counter + 1
        )
        self.elsewhere.append(_revert_link(counter, root, counter + 1, restored_root))
        return counter + 1, restored_root

    def links(self) -> list:
        """Every link a host holds: its own log, then what other devices published."""
        return self.store.links + self.elsewhere

    def serve(self, links: "list | None" = None):
        return _serves(self.links() if links is None else links)

    def fork_point(self, a: tuple, b: tuple) -> "int | None":
        log = TransitionLog()
        log.links = self.links()
        return log.fork_point(a, b)

    def sync(self) -> tuple:
        """Nonce, then the WM's attestation of its current head -- kept for the route that adopts.

        Returns the attestation, so an attacking host can KEEP it and replay it later.
        """
        ack = _sync_challenge(self.session, self.wm)
        self.attestation = self.wm.open_session(
            ack.ward_id, ack.nonce, ack.session_proof
        )
        return self.attestation

    def rejoin(self, fork_counter: int, links: "list | None" = None) -> tuple:
        """Walk the rejoin confirmation; returns (ack, recorder)."""
        rec = _Recorded()
        with self.session.test_ctx as ctx:
            ctx.set_input_flow(
                InputFlowConfirmAllWarnings(self.session, on_page=rec.on_page).get()
            )
            ack = ward.rejoin(
                self.session, fork_counter, self.attestation, self.serve(links)
            )
        return ack, rec

    # --- adopting the attested head (both are WardVerifyChain) ------------------------------

    def adopt_one_step(self):
        """Adopt a ONE-step advance: the walk back crosses the newest link another device published."""
        return ward.verify_chain(
            self.session, self.attestation, _serves([self.elsewhere[-1]])
        )

    def verify_chain(self):
        """Adopt the attested head across a GAP by walking back to this device's own head."""
        return ward.verify_chain(self.session, self.attestation, self.serve())

    def rollback(self, target: tuple) -> tuple:
        """Mint a REVERT from the WM's head as it stands now; returns (ack, recorder).

        Unlike `_rollback`, this never restages the WM -- the scenario already put it where it
        is (`wm_restores_to`), and the demotion must be built on exactly that head.
        """
        ack_sync = _sync_challenge(self.session, self.wm)
        fc, fr, tc, tr, ts, sig = self.wm.open_session(
            ack_sync.ward_id, ack_sync.nonce, ack_sync.session_proof
        )
        recovered_counter, recovered_root = target
        rec = _Recorded()
        with self.session.test_ctx as ctx:
            ctx.set_input_flow(
                InputFlowConfirmAllWarnings(self.session, on_page=rec.on_page).get()
            )
            ack = ward.rollback(
                self.session,
                fc,
                fr,
                tc,
                tr,
                sig,
                recovered_counter=recovered_counter,
                link_source=self.serve(),
                acceptance_source=self.wm.acceptance_source(_WARD_ID),
                recovered_root=recovered_root,
                timestamp=ts,
            )
        return ack, rec

    def adopt_demotion(self, ack) -> None:
        """Publish the REVERT to the WM, then run the round that adopts it.

        The predecessor is the WM's head read BEFORE publishing: that is what the device minted
        the REVERT over, and it differs from this device's own head exactly when the WM is behind.
        """
        self.adopt(self.publish_demotion(ack))

    def publish_demotion(self, ack) -> tuple:
        """Hand a minted REVERT to the WM (an authenticated advance) and log it. Returns the link."""
        wm_counter, wm_root = self.wm.head(_WARD_ID)
        return _publish_demotion(self.wm, self.store, ack, wm_counter, wm_root)

    def adopt(self, link: tuple) -> tuple:
        """Sync, and adopt the WM's head by the one `link` into it. Returns the attestation."""
        attestation = self.sync()
        ward.verify_chain(self.session, attestation, _serves([link]))
        return attestation


def _lost_branch(session: Session, sync: bool = True) -> tuple:
    """Leave this device on a branch the WM has LOST. Returns (world, base, own, head).

    This device writes a, b, c and adopts each, so it stands on (3, R3') -- a head the WM really
    attested. Then the WM's register is restored from a backup taken at (2, R2), and another device
    writes on from there: (2,R2) -> (3,X3) -> (4,X4). This device's own branch link stays in the
    host's log, which is what a rejoin needs to prove it.
    """
    world = _World(session)
    world.write(b"a", b"one")
    world.write(b"b", b"two")
    base = world.head
    world.write(b"c", b"lost")
    own = world.head

    world.wm_restores_to(base)
    x3, x4 = world.tree_of(b"a"), world.tree_of(b"b")
    # the fixture only means something if the branches really differ where they are compared
    assert x3 != own[1] and x4 != own[1] and x3 != x4
    head = world.other_device_writes(x3, x4)
    if sync:
        world.sync()
    return world, base, own, head


@pytest.mark.models("core")
def test_ward_a_device_on_a_lost_branch_cannot_catch_up(session: Session):
    """The gap the rejoin exists for: the walk reaches this device's counter at another root.

    Refusing is right -- adopting a history that does not continue the one it holds is exactly
    what the descent check exists to stop -- but on its own it strands the device for good.
    """
    world, _base, _own, _head = _lost_branch(session)

    with pytest.raises(exceptions.TrezorFailure, match="does not descend"):
        ward.verify_chain(session, world.attestation, world.serve())


@pytest.mark.models("core")
def test_ward_rejoin_adopts_the_wm_head_after_the_wm_lost_a_branch(session: Session):
    """Both branches proved, the loss shown, the WM's head adopted -- and verified against."""
    world, base, own, head = _lost_branch(session)

    # the host finds the fork point from the links it holds
    assert world.fork_point(own, head) == base[0]

    ack, rec = world.rejoin(base[0])

    assert ack.counter == head[0]
    assert ack.new_root == head[1]
    assert ack.discarded == 1
    assert ack.reverts_crossed == 0
    assert "rejoin" in rec.title
    for shown in (f"#{own[0]}", f"#{base[0]}", f"#{head[0]}", "1change"):
        assert shown in rec.squashed

    # the adopted tree is the one it verifies against now, and the session is online
    head_store = _subset(world.store, [world.key(b"b")])
    head_store.counter = head[0]
    assert head_store.root() == head[1]
    _res, read = _read(
        session, head_store, lambda p: ward.get_entry(session, _APP, b"b", p)
    )
    assert "two" in read.text


@pytest.mark.models("core")
def test_ward_rejoin_declined_leaves_the_device_where_it_was(session: Session):
    world, base, own, _head = _lost_branch(session)

    with session.test_ctx as ctx:
        ctx.set_input_flow(reject_flow(session))
        with pytest.raises(exceptions.Cancelled):
            ward.rejoin(session, base[0], world.attestation, world.serve())

    assert ward.sync(session).counter == own[0]


@pytest.mark.models("core")
def test_ward_rejoin_needs_the_devices_own_branch(session: Session):
    """No proof of this device's branch, no rejoin: that proof is what makes the fork genuine."""
    world, base, _own, _head = _lost_branch(session)

    own_branch_link = world.store.links[-1]
    served = [lnk for lnk in world.links() if lnk is not own_branch_link]
    with pytest.raises(exceptions.TrezorFailure, match="cannot continue the chain"):
        world.rejoin(base[0], links=served)


@pytest.mark.models("core")
def test_ward_rejoin_refuses_a_fork_point_that_is_not_the_latest(session: Session):
    """Naming a LOWER counter would inflate the count on screen; the branches must part above it."""
    world, base, _own, _head = _lost_branch(session)

    with pytest.raises(exceptions.TrezorFailure, match="do not part"):
        world.rejoin(base[0] - 1)


@pytest.mark.models("core")
def test_ward_rejoin_refuses_a_fork_point_at_or_above_a_head(session: Session):
    world, _base, own, _head = _lost_branch(session)

    with pytest.raises(exceptions.TrezorFailure, match="below both heads"):
        world.rejoin(own[0])


@pytest.mark.models("core")
def test_ward_rejoin_refuses_a_device_that_is_not_on_a_fork(session: Session):
    """A device on the WM's own branch catches up with verify_chain; the branches never part."""
    world = _World(session)
    world.write(b"a", b"one")
    world.write(b"b", b"two")
    base = world.head
    world.other_device_writes(world.tree_of(b"a"))
    world.sync()

    with pytest.raises(exceptions.TrezorFailure, match="do not part"):
        world.rejoin(base[0] - 1)


@pytest.mark.models("core")
def test_ward_rejoin_needs_an_attested_round(session: Session):
    """The WM's head comes from this round's attestation, never from the host: one that answered
    an earlier round is refused."""
    world, base, _own, _head = _lost_branch(session, sync=False)
    world.sync()
    ward.sync(session)  # a new round; the kept attestation answers the one before

    with pytest.raises(exceptions.TrezorFailure, match="verification failed"):
        world.rejoin(base[0])


@pytest.mark.models("core")
def test_ward_rejoin_refuses_a_forged_link(session: Session):
    """Neither branch can be invented: every link needs K_auth, which the host does not hold."""
    world, base, _own, _head = _lost_branch(session)

    forged = list(world.elsewhere[0])
    forged[4] = bytes(32)
    links = world.store.links + [tuple(forged)] + world.elsewhere[1:]
    with pytest.raises(exceptions.TrezorFailure, match="not authorised"):
        world.rejoin(base[0], links=links)


@pytest.mark.models("core")
def test_ward_rejoin_across_a_revert_warns_and_counts_it(session: Session):
    """The WM's branch above the fork carries a REVERT another device made: the rejoin shows its
    own hold, then the revert warning, and the ack counts both what was discarded here and the
    revert crossed."""
    world = _World(session)
    world.write(b"a", b"one")
    world.write(b"b", b"two")
    base = world.head
    world.write(b"c", b"lost")
    own = world.head

    world.wm_restores_to(base)
    x3 = world.tree_of(b"a")
    world.other_device_writes(x3)
    head = world.other_device_reverts(
        base[1]
    )  # back to the state at the fork, one counter on
    world.sync()

    rec = _Recorded()
    with session.test_ctx as ctx:
        ctx.actual_responses.clear()
        ctx.set_input_flow(
            InputFlowConfirmAllWarnings(session, on_page=rec.on_page).get()
        )
        ack = ward.rejoin(session, base[0], world.attestation, world.serve())
        screens = [
            r.name for r in ctx.actual_responses if isinstance(r, m.ButtonRequest)
        ]
    assert screens == ["ward_rejoin", "ward_chain_revert"]
    assert (ack.counter, ack.new_root) == head == (own[0] + 1, base[1])
    assert ack.discarded == 1
    assert ack.reverts_crossed == 1
    assert _revert_warning(1) in rec.squashed


@pytest.mark.models("core")
def test_ward_rejoin_offers_a_lost_change_again(session: Session):
    """A queued change this device flushed and the host published -- to a WM whose register then
    went back -- is not on the WM's branch. The rejoin crosses only the WM's links, so the change
    settles as NOT landed: it stays queued and the next flush offers it again, on the new head."""
    world = _World(session)
    world.write(b"a", b"one")
    world.write(b"b", b"two")
    base = world.head
    world.write(b"c", b"lost")
    own = world.head

    with session.test_ctx as ctx:
        ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
        ward.queue_set_entry(session, _APP, b"d", b"offer_me_again")
    offered = ward.flush_queue(session, ward.store_provider(world.store))
    assert offered.counter == own[0] + 1 and offered.remaining == 0
    ward.apply(world.store, offered)
    _publish(world.wm, offered, world.store)  # the WM took it -- and then lost it

    world.wm_restores_to(base)
    x3, x4 = world.tree_of(b"a"), world.tree_of(b"b")
    head = world.other_device_writes(x3, x4)
    world.sync()
    ack, _rec = world.rejoin(base[0])
    assert (ack.counter, ack.new_root) == head

    still = _offline_read(session.test_ctx.get_session(), b"d").ack
    assert still.pending is True
    assert still.value == b"offer_me_again"

    head_store = _subset(world.store, [world.key(b"b")])
    head_store.counter = head[0]
    assert head_store.root() == head[1]
    again = ward.flush_queue(session, ward.store_provider(head_store))
    assert again.counter == head[0] + 1
    assert again.entry_key == offered.entry_key
    assert _opened(again)[2] == b"offer_me_again"


def _behind_device(session: Session) -> tuple:
    """Leave the WM BEHIND this device. Returns (world, base, own).

    This device writes a, b, c and adopts each, so it stands on (3, R3). Then the WM's register is
    restored from a backup taken at (1, R1) -- disaster recovery -- and nobody has written since.
    The host still holds every leaf, so a recovery can choose to lose nothing.
    """
    world = _World(session)
    world.write(b"a", b"one")
    base = world.head
    world.write(b"b", b"two")
    world.write(b"c", b"three")
    own = world.head
    world.wm_restores_to(base)
    return world, base, own


# --- the three positions a device can be in against the WM's head ----------------------------
#
#   fast-forward  device head is an ANCESTOR of the WM's    verify_chain, no screen
#   fork          common ancestor, but not an ancestor       rejoin (above), hold to confirm
#   WM behind     the WM's register went back (DR restore)   rollback -> publish -> adopt, hold
#
# Each test also pins the routes that must REFUSE, so which operation owns which case is a
# tested fact rather than a comment.


@pytest.mark.models("core")
def test_ward_scenario_fast_forward_one_step_needs_no_confirmation(session: Session):
    world = _World(session)
    world.write(b"a", b"one")
    world.write(b"b", b"two")
    head = world.other_device_writes(world.tree_of(b"a"))
    world.sync()

    with session.test_ctx as ctx:
        # no ButtonRequest: nothing to approve
        ctx.set_expected_responses([m.WardChainRequest, m.WardAdoptAck])
        world.adopt_one_step()

    assert ward.sync(session).counter == head[0]


@pytest.mark.models("core")
def test_ward_scenario_fast_forward_across_a_gap(session: Session):
    world = _World(session)
    world.write(b"a", b"one")
    world.write(b"b", b"two")
    base = world.head
    head = world.other_device_writes(world.tree_of(b"a"), world.tree_of(b"b"))
    world.sync()

    # not a fork, so the rejoin has nothing to do: the branches never part
    with pytest.raises(exceptions.TrezorFailure, match="do not part"):
        world.rejoin(base[0] - 1)

    with session.test_ctx as ctx:
        # one pull carries both links; no ButtonRequest -- a fast-forward discards nothing
        ctx.set_expected_responses([m.WardChainRequest, m.WardAdoptAck])
        ack = world.verify_chain()
    assert (ack.counter, ack.new_root) == head


@pytest.mark.models("core")
def test_ward_scenario_wm_behind_adopts_nothing_and_recovers_by_rollback(
    session: Session,
):
    """DR restore on the WM. Nothing is adopted (`wm_behind`) until the user approves a demotion.

    The recovered tree here is this device's OWN current one, which the host still holds, so the
    recovery loses no entry: only the counter comes down, from 3 to base + 1.
    """
    world, base, own = _behind_device(session)

    # the symptom: an attested head below the floor is not adopted, whoever signed it
    world.sync()
    _held_at_floor(session, world.verify_chain(), own[0])
    # and the rejoin is refused on the same floor -- this is not its case
    with pytest.raises(exceptions.TrezorFailure, match="use WardRollback"):
        world.rejoin(base[0])

    ack, rec = world.rollback(own)
    assert (ack.counter, ack.new_root) == (base[0] + 1, own[1])
    for shown in (f"#{own[0]}", f"#{base[0] + 1}", "0changes"):
        assert shown in rec.squashed

    world.adopt_demotion(ack)
    assert ward.sync(session).counter == ack.counter
    _res, read = _read(
        session, world.store, lambda p: ward.get_entry(session, _APP, b"c", p)
    )
    assert "three" in read.text  # nothing was lost


@pytest.mark.models("core")
def test_ward_scenario_wm_behind_to_an_older_tree_discards_its_entries(
    session: Session,
):
    """The same recovery onto an OLDER tree: the entries it lacks are gone, as the screen warned."""
    world, base, _own = _behind_device(session)

    older = world.tree_of(b"a")
    ack, rec = world.rollback((base[0], older))
    assert "2changes" in rec.squashed

    world.adopt_demotion(ack)
    rewound = _subset(world.store, [world.key(b"a")])
    rewound.counter = ack.counter
    assert rewound.root() == older
    _res, read = _read(
        session, rewound, lambda p: ward.get_entry(session, _APP, b"c", p)
    )
    assert "entry not found" in read.title


# --- batch links: variable-length steps, and why every walk must land EXACTLY ----------------


@pytest.mark.models("core")
def test_ward_a_batch_link_cannot_jump_over_the_devices_head(session: Session):
    """SKIP-OVER SPLICING, the attack a variable-length step makes possible, refused.

    Roots are content-addressed and repeat: set x then delete x returns to the tree before it. So
    this device stands at (3, R3) with R3 == R1. A genuine batch link (1, R1) -> (5, R5) exists --
    another device published it after the WM was restored to (1, R1). Walking back from the
    attested head, that one link steps from 5 straight to 1, OVER counter 3, and arrives at a root
    equal to this device's own. A walk that compared only the root would adopt a history that
    never passed through this device's real head; landing exactly on counter 3 is what refuses it.
    """
    world = _World(session)
    world.write(b"a", b"one")
    base = world.head
    world.write(b"x", b"transient")
    world.delete(b"x")
    own = world.head
    assert (
        own[0] == base[0] + 2 and own[1] == base[1]
    )  # the precondition: the root repeats

    world.wm_restores_to(base)
    world.other_device_writes_batch(4, bytes([0x55]) * 32)
    world.sync()

    with pytest.raises(exceptions.TrezorFailure, match="does not land on counter"):
        world.verify_chain()


@pytest.mark.models("core")
def test_ward_catches_up_across_another_devices_batch(session: Session):
    """A batch of n changes is ONE authorised transition: one link, the counter moved by n."""
    world = _World(session)
    world.write(b"a", b"one")
    world.write(b"b", b"two")
    head = world.other_device_writes_batch(3, world.tree_of(b"a"))
    world.sync()

    # one link, starting at this device's own head -- so the walk adopts it outright
    world.adopt_one_step()
    assert ward.sync(session).counter == head[0]


@pytest.mark.models("core")
def test_ward_rejoin_across_a_batch_counts_changes_and_refuses_a_point_inside_it(
    session: Session,
):
    """The WM's branch is one batch link 2 -> 5; this device's branch is 2 -> 3 -> 4.

    The fork point is 2 and the discard count is this device's two changes. A fork point of 3 --
    inside the batch's span, a counter the WM's branch never stood at -- is refused because the
    walk cannot land there, and the "part above" check compares STATES: the two branches sit at
    different counters above the fork point, which is still a genuine parting.
    """
    world = _World(session)
    world.write(b"a", b"one")
    world.write(b"b", b"two")
    base = world.head
    world.write(b"c", b"lost")
    world.write(b"d", b"lost too")
    own = world.head
    world.wm_restores_to(base)
    head = world.other_device_writes_batch(3, world.tree_of(b"a"))
    world.sync()

    with pytest.raises(exceptions.TrezorFailure, match="does not land on counter"):
        world.rejoin(base[0] + 1)

    ack, rec = world.rejoin(base[0])
    assert (ack.counter, ack.new_root) == head
    assert ack.discarded == own[0] - base[0] == 2
    assert "2changes" in rec.squashed


# --- attack mocks: a hostile host holding GENUINE material -----------------------------------
#
# Every attack below uses only what a real host legitimately ends up holding -- attestations it was
# handed, authorisations the device minted, links from every branch any device ever wrote -- and
# replays, reorders or recombines them. None needs a key. Each test shows the attack refused, and
# where it matters that the honest path still works afterwards.


def _foreign_link(from_counter, from_root, to_counter, to_root) -> tuple:
    """A transition authorised under a key that is NOT this wallet's K_auth -- another wallet's."""
    return (
        from_counter,
        from_root,
        to_counter,
        to_root,
        auth_commit(
            b"\x99" * 32, _WARD_ID, from_counter, from_root, to_counter, to_root
        ),
        "commit",
    )


@pytest.mark.models("core")
def test_ward_attack_recovery_replay(session: Session):
    """RECOVERY REPLAY: the host re-presents a recovery that already happened.

    After a WM restore the user approves a demotion and the device adopts it. The host kept both
    halves of that recovery -- the WM attestation of the demoted head, and the REVERT's `wm_sig` --
    and replays them once the wallet has moved on. The attestation is bound to the round nonce the
    device minted then, so it is single-use. So is the `wm_sig`: it is bound to that round's
    session, which a second restore ends.
    """
    world, base, own = _behind_device(session)
    ack, _rec = world.rollback(own)
    link = world.publish_demotion(ack)
    kept_attestation = world.adopt(link)
    world.write(b"d", b"after the recovery")

    # the device: an old attestation answers an old round, not this one
    ward.sync(session)
    with pytest.raises(exceptions.TrezorFailure, match="verification failed"):
        ward.verify_chain(session, kept_attestation, _serves([]))

    # the WM: put its register back at the revert's predecessor, as a second restore would --
    # the REVERT's session ended with it, so its authorisation does not land again
    world.wm_restores_to(base)
    with pytest.raises(ValueError, match="no session"):
        world.wm.advance(
            _WARD_ID,
            base[0],
            base[1],
            ack.counter,
            ack.new_root,
            ack.wm_sig,
            _T0 + ack.counter,
        )


@pytest.mark.models("core")
def test_ward_attack_fork_and_switch(session: Session):
    """FORK & SWITCH: the host tries to move the device onto a branch the WM never accepted.

    This device's own write is a genuine transition the WM refused -- another device won the race
    -- so the host holds an authentic ORPHAN link. It tries to splice it into the catch-up walk,
    and to adopt onto it alone. The walk pins every link's `to` end to a state already established
    from the WM's head, so the orphan is refused before its MAC is computed.
    """
    world = _World(session)
    world.write(b"a", b"one")
    world.write(b"b", b"two")
    base = world.head

    # this device's write, handed to the host but never published: the orphan
    res, _rec = _write(
        session,
        world.store,
        lambda p: ward.set_entry(session, _APP, b"c", b"orphan", p),
        "ward_set_entry",
    )
    fork = _subset(world.store, [world.key(b"a"), world.key(b"b")])
    fork.set(res.entry_key, res.leaf)
    orphan = (base[0], base[1], res.counter, fork.root(), res.auth_commit, "commit")

    # another device wins the race at the same counter, and writes on
    head = world.other_device_writes(world.tree_of(b"a"), world.tree_of(b"b"))
    world.sync()

    def switching(to_counter, to_root, limit):
        # the genuine link into the head, then the ORPHAN where the real link into base+1 goes --
        # one ack, the way a host would slip it in
        assert to_counter == head[0]
        return [world.elsewhere[-1], orphan]

    with pytest.raises(exceptions.TrezorFailure, match="does not end at the running"):
        ward.verify_chain(session, world.attestation, switching)
    # served on its own, the orphan ends where no attested walk asked for anything
    with pytest.raises(exceptions.TrezorFailure, match="does not end at the running"):
        ward.verify_chain(session, world.attestation, lambda _tc, _tr, _limit: [orphan])

    # the honest catch-up still works
    assert world.verify_chain().counter == head[0]


@pytest.mark.models("core")
def test_ward_attack_splicing_unrelated_genuine_transitions(session: Session):
    """SPLICING: stitch a genuine link from elsewhere into the walk, where its ends seem to fit.

    Roots repeat, so a link from much earlier in history can END AT THE SAME ROOT as the state the
    walk has reached -- here R1, reached at counter 1 by this device and again at counter 3 by
    another device's set-and-delete. Pinning the COUNTER as well as the root refuses it. A link
    minted under another wallet's key, for exactly the right step, fails its MAC.
    """
    world = _World(session)
    world.write(b"a", b"one")
    base = world.head  # (1, R1)
    rx, r4 = bytes([0x77]) * 32, bytes([0x88]) * 32
    # another device: set x (1 -> 2), delete x (2 -> 3, back to R1), then one more write
    head = world.other_device_writes(rx, base[1], r4)
    world.sync()

    earliest_into_r1 = world.store.links[
        0
    ]  # (0, empty) -> (1, R1): genuine, and unrelated

    def splicing(to_counter, to_root, limit):
        # the genuine link into the head, which lands on (3, R1) -- then the link into (1, R1),
        # whose root fits and whose counter does not
        assert to_counter == head[0]
        return [world.elsewhere[-1], earliest_into_r1]

    with pytest.raises(
        exceptions.TrezorFailure, match="does not end at the running counter"
    ):
        ward.verify_chain(session, world.attestation, splicing)

    foreign = [_foreign_link(*lnk[:4]) for lnk in world.elsewhere]
    with pytest.raises(exceptions.TrezorFailure, match="not authorised"):
        ward.verify_chain(
            session, world.attestation, _serves(world.store.links + foreign)
        )

    assert world.verify_chain().counter == head[0]


@pytest.mark.models("core")
def test_ward_attack_pending_revert_authorization(session: Session):
    """A REVERT the user approved but the host never published is a live authorisation -- until
    the wallet moves. Then the WM's predecessor check refuses it, because its head moved, and the
    next sync ends the session it was bound to.

    A register put back at the revert's predecessor refuses it too: a restore ends every session,
    and a later sync opens a session the REVERT is not bound to.
    """
    world = _World(session)
    world.write(b"a", b"one")
    base = world.head
    world.write(b"b", b"two")
    own = world.head

    pending, _rec = world.rollback(
        base
    )  # approved and held by the host, never published
    world.write(b"c", b"the wallet moves on")

    with pytest.raises(MockWM.Conflict):
        world.wm.advance(
            _WARD_ID,
            own[0],
            own[1],
            pending.counter,
            pending.new_root,
            pending.wm_sig,
            _T0 + pending.counter,
        )

    world.wm_restores_to(own)
    with pytest.raises(ValueError, match="no session"):
        world.wm.advance(
            _WARD_ID,
            own[0],
            own[1],
            pending.counter,
            pending.new_root,
            pending.wm_sig,
            _T0 + pending.counter,
        )
    world._other_session()  # any later sync
    with pytest.raises(ValueError, match="not authorised"):
        world.wm.advance(
            _WARD_ID,
            own[0],
            own[1],
            pending.counter,
            pending.new_root,
            pending.wm_sig,
            _T0 + pending.counter,
        )


@pytest.mark.models("core")
def test_ward_attack_multiple_approved_demotions(session: Session):
    """TWO APPROVED DEMOTIONS: the host cannot land the one the user approved FIRST.

    After a WM restore the user holds to confirm twice, choosing a different target each time.
    Both REVERTs are genuine and both start from the same WM head. Each was minted in its own
    sync, and the second sync ended the first's session, so the WM refuses the first. The device's
    consent also names the LAST approval only. Either way a host cannot pick among the user's
    approvals.
    """
    world, base, own = _behind_device(session)
    first, _r1 = world.rollback(own)
    second, _r2 = world.rollback(base)
    assert first.counter == second.counter and first.new_root != second.new_root

    # the FIRST approval belongs to a session that has ended
    with pytest.raises(ValueError, match="not authorised"):
        world.publish_demotion(first)
    assert world.wm.head(_WARD_ID)[0] < own[0]


# --- sessions: an authorisation lives only as long as the sync it was minted in ------------
#
# The device binds every `wm_sig` to the round nonce of its latest sync, and the WM keeps the
# nonce of the wallet's latest sync. A NEW SYNC, by this device or any other of the wallet, ends
# the session: what was minted in it and not yet published can no longer land. See
# docs/ward/ward_transitions.md.


def _mint_unpublished(
    session: Session, store: WardTrie, identifier: bytes, value: bytes
):
    """A write the device authorises and the host holds back: `(result, the tree it builds)`.
    The store itself stays at the head, so the device can be synced again on it."""
    import copy

    res, _rec = _write(
        session,
        store,
        lambda p: ward.set_entry(session, _APP, identifier, value, p),
        "ward_set_entry",
    )
    pending = copy.deepcopy(store)
    ward.apply(pending, res)
    return res, pending


@pytest.mark.models("core")
def test_ward_attack_a_write_from_an_ended_session_is_refused(session: Session):
    """THE HOST HOLDS A WRITE BACK AND SYNCS THE DEVICE AGAIN: the held write is dead.

    A host that could keep an authorisation and publish it whenever it liked could land a change
    the user made at a moment of its choosing. The new sync replaced the WM's session nonce, so
    the WM refuses the held `wm_sig` even though its predecessor is still the head.
    """
    store = WardTrie()
    _seed(session, store, b"a", b"one")
    wm = _wm_for(store)
    _go_online(session, store, wm)

    held, pending = _mint_unpublished(session, store, b"b", b"two")
    assert wm.head(_WARD_ID)[:2] == (store.counter, store.root())  # nothing has moved

    # another sync round: the device mints a fresh nonce, and the WM attests against it
    ack = _sync_challenge(session, wm)
    wm.open_session(ack.ward_id, ack.nonce, ack.session_proof)

    with pytest.raises(ValueError, match="not authorised"):
        _publish(wm, held, pending)
    assert wm.head(_WARD_ID)[:2] == (store.counter, store.root())


@pytest.mark.models("core")
def test_ward_attack_another_devices_sync_ends_this_devices_session(session: Session):
    """THE SAME, WITH ANOTHER DEVICE OF THE WALLET SYNCING IN BETWEEN.

    The WM holds one session per wallet: the latest sync, whoever ran it. This device's pending
    write is refused, and the change goes through only once the device syncs and mints it again,
    under the session that is now current.
    """
    import os

    store = WardTrie()
    _seed(session, store, b"a", b"one")
    wm = _wm_for(store)
    _go_online(session, store, wm)

    held, pending = _mint_unpublished(session, store, b"b", b"two")
    nonce = os.urandom(32)
    wm.open_session(
        _WARD_ID,
        nonce,
        session_proof(derive_k_sig(_SEED), _WARD_ID, wm.challenge(_WARD_ID), nonce),
    )

    with pytest.raises(ValueError, match="not authorised"):
        _publish(wm, held, pending)

    # this device syncs and mints the change again, in the session that is now current
    _go_online(session, store, wm)
    again, rebuilt = _mint_unpublished(session, store, b"b", b"two")
    assert again.counter == held.counter
    _publish(wm, again, rebuilt)
    assert wm.head(_WARD_ID)[:2] == (again.counter, rebuilt.root())


@pytest.mark.models("core")
def test_ward_a_write_is_bound_to_the_latest_sync(session: Session):
    """The device binds to the nonce of the LATEST attestation it verified, not an earlier one:
    after two syncs, the write's `wm_sig` verifies under the second nonce only."""
    store = WardTrie()
    _seed(session, store, b"a", b"one")
    wm = _wm_for(store)
    _go_online(session, store, wm)
    first = wm.session(_WARD_ID)
    _go_online(session, store, wm)
    second = wm.session(_WARD_ID)
    assert first != second

    res, pending = _mint_unpublished(session, store, b"b", b"two")
    ops = (
        _WARD_ID,
        store.counter,
        store.root(),
        res.counter,
        pending.root(),
        res.wm_sig,
    )
    assert verify_wm_sig(*ops, TAG_WM_HEAD, second)
    assert not verify_wm_sig(*ops, TAG_WM_HEAD, first)


# --- a lost race: the same write presented again ---------------------------------------------
#
# Two devices write from the same head; one lands. The loser's host syncs and presents the losing
# write again with the retry token its WardLeafAck carried. The device re-signs silently when the
# entry is untouched since, answers a no-op when the entry already holds this change, and otherwise
# shows both values and keeps the user's only on confirmation.


def _lost_race(session: Session, mine: tuple, theirs: tuple) -> tuple:
    """`mine` is formed and held back; `theirs` lands first, written in ANOTHER session of the
    same wallet, as another device would. The loser's session then syncs onto the winner's head.
    Returns (store at the new head, my held result)."""
    store = WardTrie()
    _seed(session, store, b"a", b"one")
    _go_online(session, store)
    held, _pending = _mint_unpublished(session, store, *mine)

    winner = session.test_ctx.get_session()
    _go_online(winner, store)
    res, _rec = _write(
        winner,
        store,
        lambda p: ward.set_entry(winner, _APP, theirs[0], theirs[1], p),
        "ward_set_entry",
    )
    ward.apply(store, res)
    # NOT adopted by `winner`: both sessions share this device's flash, and the loser's sync must
    # start from the head it wrote on, as another device's would. It crosses the winner's link.
    _confirm(session, store)
    assert held.response.retry is not None
    return store, held


def _retry(
    session: Session,
    store: WardTrie,
    identifier: bytes,
    value: bytes,
    held,
    screen=None,
):
    """Present `held` again. `screen`: the conflict screen's name, or None for no screen."""
    rec = _Recorded()
    with session.test_ctx as ctx:
        ctx.set_expected_responses(
            [m.WardEntryRequest]
            + ([m.ButtonRequest(name=screen)] if screen else [])
            + [m.WardLeafAck]
        )
        if screen:
            ctx.set_input_flow(
                InputFlowConfirmAllWarnings(session, on_page=rec.on_page).get()
            )
        res = ward.set_entry(
            session,
            _APP,
            identifier,
            value,
            ward.store_provider(store),
            retry=held.response.retry,
        )
    return res, rec


def _opened(res) -> tuple:
    """(entry_type, c_leaf, value) of the leaf a write or flush returned, at its path."""
    return unpack_content(open_content(_K_DATA, res.entry_key, res.leaf.content))


def _value(store: WardTrie, identifier: bytes) -> bytes:
    key = expected_entry_key(_K_PATH, _APP, identifier)
    return unpack_content(open_content(_K_DATA, key, store.blobs[key].content))[2]


@pytest.mark.models("core")
def test_ward_lost_race_on_another_entry_is_signed_again_without_asking(
    session: Session,
):
    """The winner changed a different entry, so mine is untouched since I formed it: the user's
    approval still covers it, and the device signs it again on the new head with no screen."""
    store, held = _lost_race(session, (b"b", b"mine"), (b"c", b"theirs"))

    res, _rec = _retry(session, store, b"b", b"mine", held)

    assert res.auth_commit is not None and res.counter == held.counter + 1
    ward.apply(store, res)
    _confirm(session, store)
    assert _value(store, b"b") == b"mine" and _value(store, b"c") == b"theirs"


@pytest.mark.models("core")
def test_ward_lost_race_on_the_same_entry_asks_and_keeps_mine(session: Session):
    """The winner wrote the same entry with another value: a conflict. The device shows the value
    now and mine, and keeps mine only on confirmation."""
    store, held = _lost_race(session, (b"b", b"mine"), (b"b", b"theirs"))

    res, rec = _retry(session, store, b"b", b"mine", held, screen="ward_write_conflict")

    assert "changed on another device" in rec.title
    assert "theirs" in rec.squashed and "mine" in rec.squashed
    assert res.auth_commit is not None
    ward.apply(store, res)
    _confirm(session, store)
    assert _value(store, b"b") == b"mine"


@pytest.mark.models("delizia")
def test_ward_lost_race_on_the_same_entry_declined_keeps_theirs(session: Session):
    """Declining the conflict signs nothing: the value the winner wrote stays.

    Delizia only: declining is a different gesture per layout."""
    store, held = _lost_race(session, (b"b", b"mine"), (b"b", b"theirs"))
    debug = session.test_ctx.debug

    def decline():
        br = yield
        assert br.name == "ward_write_conflict"
        for _ in range((br.pages or 1) - 1):
            debug.swipe_up()
        debug.press_no()

    with pytest.raises(exceptions.Cancelled), session.test_ctx as ctx:
        ctx.set_input_flow(decline)
        ward.set_entry(
            session,
            _APP,
            b"b",
            b"mine",
            ward.store_provider(store),
            retry=held.response.retry,
        )
    assert _value(store, b"b") == b"theirs"


@pytest.mark.models("core")
def test_ward_lost_race_to_the_same_value_is_a_no_op(session: Session):
    """The winner wrote exactly my change: nothing to write, no screen, no authorisation."""
    store, held = _lost_race(session, (b"b", b"same"), (b"b", b"same"))
    counter = store.counter

    res, _rec = _retry(session, store, b"b", b"same", held)

    assert res.auth_commit is None and res.wm_sig is None and res.counter == counter


@pytest.mark.models("core")
def test_ward_attack_a_landed_write_replayed_after_a_delete_asks_again(
    session: Session,
):
    """A RETRY TOKEN IS NOT A STANDING AUTHORISATION.

    The write landed, then the user deleted the entry. The entry is absent again, exactly as when
    the token was minted (`seen == 0`), so the MAC alone cannot tell "lost a race" from "landed and
    was deleted since". The host replays the token: the device must ask, not recreate it silently.
    """
    store = WardTrie()
    _seed(session, store, b"a", b"one")
    _go_online(session, store)
    res, _rec = _write(
        session,
        store,
        lambda p: ward.set_entry(session, _APP, b"b", b"mine", p),
        "ward_set_entry",
    )
    token = res.response.retry
    assert token is not None and token.seen == 0
    ward.apply(store, res)
    _confirm(session, store)

    res, _rec = _write(
        session,
        store,
        lambda p: ward.delete_entry(session, _APP, b"b", p),
        "ward_delete_entry",
    )
    ward.apply(store, res)
    _confirm(session, store)

    from types import SimpleNamespace

    replayed = SimpleNamespace(response=SimpleNamespace(retry=token))
    _res, rec = _retry(
        session, store, b"b", b"mine", replayed, screen="ward_write_retry"
    )
    assert "confirm your change" in rec.title


@pytest.mark.models("core")
def test_ward_retry_from_another_session_asks_again(session: Session):
    """A token is live only in the session that minted it: elsewhere the user confirms again."""
    store, held = _lost_race(session, (b"b", b"mine"), (b"c", b"theirs"))
    other = session.test_ctx.get_session()
    _go_online(other, store)

    res, rec = _retry(other, store, b"b", b"mine", held, screen="ward_write_retry")
    assert "confirm your change" in rec.title
    assert res.auth_commit is not None


@pytest.mark.models("core")
def test_ward_retry_is_spent_on_use(session: Session):
    """Redeeming a token spends it: presenting it a second time asks."""
    store, held = _lost_race(session, (b"b", b"mine"), (b"c", b"theirs"))
    _retry(session, store, b"b", b"mine", held)
    # the re-signed write is held back too; the head has not moved
    _go_online(session, store)
    _retry(session, store, b"b", b"mine", held, screen="ward_write_retry")


@pytest.mark.models("core")
def test_ward_attack_a_forged_retry_is_refused(session: Session):
    """A host cannot skip the confirmation by inventing a retry: the token is this wallet's MAC
    over the exact write, so another value or a forged MAC is refused."""
    store, held = _lost_race(session, (b"b", b"mine"), (b"c", b"theirs"))
    forged = m.WardWriteRetry(
        base=held.response.retry.base, seen=held.response.retry.seen, mac=bytes(32)
    )

    for value, retry in ((b"other", held.response.retry), (b"mine", forged)):
        with pytest.raises(
            exceptions.TrezorFailure, match="not a write this wallet formed"
        ):
            ward.set_entry(
                session, _APP, b"b", value, ward.store_provider(store), retry=retry
            )


@pytest.mark.models("core")
def test_ward_attack_a_revert_from_an_ended_session_is_refused(session: Session):
    """A DEMOTION THE USER APPROVED, HELD BACK PAST A NEW SYNC: refused like any other write.

    The REVERT is bound to the round that attested the WM head it extends. A host that keeps it
    and syncs the wallet again can no longer land it -- a demotion happens in the sync the user
    confirmed it in, or not at all.
    """
    store = WardTrie()
    _seed(session, store, b"a", b"one")
    before_root = store.root()
    _seed(session, store, b"b", b"two")
    wm = _wm_for(store)
    _attest(session, wm, store)
    ack, _rec = _rollback(session, wm, store, before_root, recovered_counter=1)

    ack_sync = _sync_challenge(session, wm)
    wm.open_session(ack_sync.ward_id, ack_sync.nonce, ack_sync.session_proof)

    with pytest.raises(ValueError, match="not authorised"):
        _publish_demotion(wm, store, ack, store.counter, store.root())
    assert wm.head(_WARD_ID)[:2] == (store.counter, store.root())


# --- roll-forward: a restored WM, brought back by the device signing again -------------------
#
# A restored WM holds an old head and no session. The signatures a host stored are bound to
# sessions that are gone, so the host feeds the device the accepted transitions instead, each with
# the WM's record that it accepted that step. The device DETECTS the restored WM when it verifies
# the attestation, the user APPROVES, the device checks its own auth_commit AND the WM's record,
# signs each step again for this round's session, and on the last page SHOWS when the WM last
# confirmed the last restored change. See docs/ward/ward_roll_forward.md.


def _restored_three(session: Session):
    """Three changes accepted, then the WM restored to counter 1. Returns (store, wm, links 1->3)."""
    store = WardTrie()
    for identifier in (b"a", b"b", b"c"):
        _seed(session, store, identifier, identifier * 2)
    wm = _wm_for(store)
    one = next(lnk for lnk in store.links if lnk[2] == 1)
    wm.restore_backup(_WARD_ID, 1, one[3], _T0 + 1, *_step_into(store, 1, one[3]))
    return store, wm, [lnk for lnk in store.links if lnk[0] >= 1]


def _fed(wm: MockWM, link, acceptance=_DERIVE_LINK) -> m.WardChainLink:
    """A link as a host feeds it to WardRollForward: with the WM's record of exactly that step."""
    fc, fr, tc, tr, ac = link[:5]
    if acceptance is _DERIVE_LINK:
        acceptance = wm.acceptance(_WARD_ID, fc, fr, tc, tr)
    return m.WardChainLink(
        from_counter=fc,
        from_root=fr,
        to_counter=tc,
        to_root=tr,
        auth_commit=ac,
        acceptance=acceptance,
    )


def _detect(session: Session, wm: MockWM) -> tuple:
    """A sync round in which the device verifies the restored WM's attestation and reports it behind."""
    ack = _sync_challenge(session, wm)
    attestation = wm.open_session(ack.ward_id, ack.nonce, ack.session_proof)
    fc, fr, tc, tr, ts, sig = attestation
    behind = ward.verify_chain(session, (fc, fr, tc, tr, ts, sig), _serves([]))
    assert behind.wm_behind and behind.counter > tc
    return ack.nonce, attestation


def _roll_forward_page(
    session: Session, attestation: tuple, fed: list, final: bool = True
):
    """One WardRollForward page on the round's attestation, walking its screens."""
    fc, fr, tc, tr, ts, sig = attestation
    rec = _Recorded()
    with session.test_ctx as ctx:
        ctx.set_input_flow(
            InputFlowConfirmAllWarnings(session, on_page=rec.on_page).get()
        )
        res = ward.roll_forward(session, fc, fr, tc, tr, sig, fed, ts, final=final)
    return res, rec


def _roll_forward(session: Session, wm: MockWM, fed: list):
    """Detect, then one final WardRollForward page: `(round nonce, ack, recorder)`."""
    nonce, attestation = _detect(session, wm)
    res, rec = _roll_forward_page(session, attestation, fed)
    return nonce, res, rec


@pytest.mark.models("core")
def test_ward_roll_forward_brings_a_restored_wm_back(session: Session):
    """The device signs each accepted step again for the current session; submitted as ordinary
    advances they return the WM to the head the device holds, and the next sync just adopts it."""
    store, wm, links = _restored_three(session)
    _nonce, res, rec = _roll_forward(session, wm, [_fed(wm, lnk) for lnk in links])
    assert len(res.wm_sigs) == len(links)
    # the user approved, and was then told when the WM last confirmed the last restored change
    last = wm.acceptance(_WARD_ID, *links[-1][:4]).timestamp
    assert res.last_timestamp == last
    assert "restore ward history" in rec.title
    assert "ward history restored" in rec.title
    assert f"#{store.counter}" in rec.squashed
    assert "lastconfirmed" in rec.squashed.lower() and "UTC" in rec.text
    for lnk, sig in zip(links, res.wm_sigs):
        wm.advance(_WARD_ID, *lnk[:4], sig, _T0 + lnk[2])
    assert wm.head(_WARD_ID)[:2] == (store.counter, store.root())
    _attest(session, wm, store)
    assert ward.sync(session).counter == store.counter


@pytest.mark.models("core")
def test_ward_roll_forward_runs_in_pages_with_one_approval(session: Session):
    """Pages of one round: the user approves once; each later page starts where the WM now
    stands -- the host advances the WM and has it attest again under the same round nonce."""
    store, wm, links = _restored_three(session)
    nonce, attestation = _detect(session, wm)
    first, rec1 = _roll_forward_page(
        session, attestation, [_fed(wm, links[0])], final=False
    )
    assert "restore ward history" in rec1.title
    assert "ward history restored" not in rec1.title
    wm.advance(_WARD_ID, *links[0][:4], first.wm_sigs[0], _T0 + links[0][2])

    # a page that does not start where the roll-forward stands is refused
    with pytest.raises(
        exceptions.TrezorFailure, match="not where the roll-forward stands"
    ):
        _roll_forward_page(session, attestation, [_fed(wm, links[1])])

    second, rec2 = _roll_forward_page(
        session, wm.attest(_WARD_ID, nonce), [_fed(wm, links[1])]
    )
    assert "restore ward history" not in rec2.title  # approved once
    assert "ward history restored" in rec2.title
    wm.advance(_WARD_ID, *links[1][:4], second.wm_sigs[0], _T0 + links[1][2])
    assert wm.head(_WARD_ID)[:2] == (store.counter, store.root())


@pytest.mark.models("core")
def test_ward_attack_roll_forward_needs_a_detected_restore(session: Session):
    """Not in a round whose attestation did not find the WM behind: a host cannot have the device
    re-sign history at will."""
    _store, wm, links = _restored_three(session)
    ack = _sync_challenge(session, wm)
    fc, fr, tc, tr, ts, sig = wm.open_session(ack.ward_id, ack.nonce, ack.session_proof)
    with pytest.raises(exceptions.TrezorFailure, match="no restored WM detected"):
        ward.roll_forward(session, fc, fr, tc, tr, sig, [_fed(wm, links[0])], ts)


@pytest.mark.models("core")
def test_ward_roll_forward_declined_signs_nothing(session: Session):
    """The user can decline: nothing is signed, and the WM stays where it was restored to."""
    _store, wm, links = _restored_three(session)
    _nonce, attestation = _detect(session, wm)
    fc, fr, tc, tr, ts, sig = attestation

    def decline():
        yield
        session.debug.press_no()

    with pytest.raises(exceptions.Cancelled), session.test_ctx as ctx:
        ctx.set_input_flow(decline)
        ward.roll_forward(
            session, fc, fr, tc, tr, sig, [_fed(wm, lnk) for lnk in links], ts
        )
    assert wm.head(_WARD_ID)[0] == 1


@pytest.mark.models("core")
def test_ward_roll_forward_signatures_are_bound_to_the_round(session: Session):
    """The re-signed steps belong to the round they were minted in, like any other authorisation:
    after another sync they are refused."""
    _store, wm, links = _restored_three(session)
    _nonce, res, _rec = _roll_forward(session, wm, [_fed(wm, lnk) for lnk in links])
    ack = _sync_challenge(session, wm)
    wm.open_session(ack.ward_id, ack.nonce, ack.session_proof)
    with pytest.raises(ValueError, match="not authorised"):
        wm.advance(_WARD_ID, *links[0][:4], res.wm_sigs[0], _T0 + links[0][2])


@pytest.mark.models("core")
def test_ward_attack_roll_forward_needs_the_wms_record(session: Session):
    """A step the WM never recorded as accepted -- a lost race, a write held back -- is not signed
    again: the device's own auth_commit is not enough."""
    _store, wm, links = _restored_three(session)
    with pytest.raises(exceptions.TrezorFailure, match="no WM record"):
        _roll_forward(session, wm, [_fed(wm, links[0], acceptance=None)])

    # ...nor the WM's record of ANOTHER step, nor one re-dated
    other = wm.acceptance(_WARD_ID, *links[1][:4])
    with pytest.raises(exceptions.TrezorFailure, match="no WM record"):
        _roll_forward(session, wm, [_fed(wm, links[0], acceptance=other)])
    own = wm.acceptance(_WARD_ID, *links[0][:4])
    redated = m.WardChainAcceptance(
        nonce=own.nonce, timestamp=own.timestamp + 1, wm_signature=own.wm_signature
    )
    with pytest.raises(exceptions.TrezorFailure, match="no WM record"):
        _roll_forward(session, wm, [_fed(wm, links[0], acceptance=redated)])


@pytest.mark.models("core")
def test_ward_attack_roll_forward_needs_the_devices_own_mac(session: Session):
    """The WM's record alone is not enough either: a step the WM signed must also carry an
    auth_commit this wallet made. A hostile WM cannot sign itself a history."""
    _store, wm, links = _restored_three(session)
    fc, fr, tc, tr = links[0][:4]
    forged = (fc, fr, tc, tr, bytes(32))
    with pytest.raises(exceptions.TrezorFailure, match="not authorised"):
        _roll_forward(
            session, wm, [_fed(wm, forged, wm.acceptance(_WARD_ID, fc, fr, tc, tr))]
        )


@pytest.mark.models("core")
def test_ward_attack_roll_forward_starts_at_the_attested_head(session: Session):
    """The first step must start at the head the WM attests in this round, and each next one where
    the previous ended: a host cannot splice in steps from elsewhere."""
    _store, wm, links = _restored_three(session)
    with pytest.raises(exceptions.TrezorFailure, match="does not follow"):
        _roll_forward(session, wm, [_fed(wm, links[1])])
    with pytest.raises(exceptions.TrezorFailure, match="does not follow"):
        _roll_forward(session, wm, [_fed(wm, links[0]), _fed(wm, links[0])])


@pytest.mark.models("core")
def test_ward_attack_roll_forward_refuses_a_branch_off_this_devices_history(
    session: Session,
):
    """Genuine steps on another branch -- made by this wallet and accepted by a WM -- that reach
    this device's counter with another root are not signed again: the device re-authorises only
    history it is on."""
    store, wm, links = _restored_three(session)
    one = links[0][:2]
    other_two, other_three = b"\x21" * 32, b"\x31" * 32
    branch = [
        _link(*one, 2, other_two),
        _link(2, other_two, store.counter, other_three),
    ]
    fed = [
        _fed(
            wm,
            lnk,
            m.WardChainAcceptance(
                nonce=b"\x55" * 32,
                timestamp=_T0,
                wm_signature=wm.sign(_WARD_ID, b"\x55" * 32, *lnk[:4], _T0),
            ),
        )
        for lnk in branch
    ]
    with pytest.raises(exceptions.TrezorFailure, match="not on this device's history"):
        _roll_forward(session, wm, fed)


# --- opt-in batching: several queued changes, ONE transition --------------------------------


def _queue(session: Session, *identifiers: bytes) -> None:
    """Queue one change per identifier, value b"v-" + identifier, confirming each."""
    for identifier in identifiers:
        with session.test_ctx as ctx:
            ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
            ward.queue_set_entry(session, _APP, identifier, b"v-" + identifier)


@pytest.mark.models("core")
def test_ward_batched_flush_publishes_one_transition_for_several_changes(
    session: Session,
):
    """Three queued changes, one flush: one link F -> F+3, one authorisation, three leaves.

    Each leaf is stamped with its own counter, so the counter still counts changes; and one
    adopted link settles all three claims, so every record becomes an offline copy.
    """
    store = WardTrie()
    _queue(session, b"q1", b"q2", b"q3")
    _go_online(session, store)
    start = store.counter

    res = ward.flush_queue(session, ward.store_provider(store), max_batch=8)

    assert [k for k, _leaf in res.leaves] == [
        expected_entry_key(_K_PATH, _APP, i) for i in (b"q1", b"q2", b"q3")
    ]
    assert (res.from_counter, res.counter, res.remaining) == (start, start + 3, 0)
    stamps = [
        unpack_content(open_content(_K_DATA, k, leaf.content))[1]
        for k, leaf in res.leaves
    ]
    assert stamps == [start + 1, start + 2, start + 3]

    ward.apply(store, res)
    assert len(store.links) == 1 and store.links[0][:3] == (start, None, start + 3)
    _publish(_wm_for(store), res, store)
    _confirm(session, store)

    for identifier in (b"q1", b"q2", b"q3"):
        rec = _offline_read(session.test_ctx.get_session(), identifier)
        assert "offline copy" in rec.title


@pytest.mark.models("core")
def test_ward_a_batch_that_loses_the_race_stays_queued_whole(session: Session):
    """All or nothing at the WM too: another device wins, the batch is refused as one, and every
    change in it is offered again -- rebuilt on the new head."""
    world = _World(session)
    _queue(session, b"q1", b"q2", b"q3")
    world.write(b"a", b"one")
    start = world.head[0]

    lost = ward.flush_queue(session, ward.store_provider(world.store), max_batch=8)
    assert len(lost.leaves) == 3

    # another device publishes first; ours can no longer pass the predecessor check
    world.other_device_writes(world.tree_of(b"a"))
    with pytest.raises(MockWM.Conflict):
        world.wm.advance(
            _WARD_ID, start, world.head[1], lost.counter, bytes(32), lost.wm_sig, _T0
        )
    world.sync()
    world.adopt_one_step()  # adopting the winner settles all three claims as NOT landed

    again = ward.flush_queue(session, ward.store_provider(world.store), max_batch=8)
    assert len(again.leaves) == 3
    assert (again.from_counter, again.counter) == (start + 1, start + 4)


@pytest.mark.models("core")
def test_ward_a_batch_is_capped_at_max_batch(session: Session):
    store = WardTrie()
    _queue(session, *[b"q%d" % i for i in range(10)])
    _go_online(session, store)

    res = ward.flush_queue(session, ward.store_provider(store), max_batch=20)
    assert len(res.leaves) == _MAX_BATCH
    assert res.remaining == 10 - _MAX_BATCH


@pytest.mark.models("core")
def test_ward_a_batch_with_one_bad_proof_files_nothing(session: Session):
    """The second change's proof is wrong: the whole batch aborts, and nothing is offered."""
    store = WardTrie()
    _queue(session, b"q1", b"q2", b"q3")
    _go_online(session, store)
    honest = ward.store_provider(store)

    class Lying:
        def __call__(self, entry_key: bytes) -> ward.Answer:
            return honest(entry_key)

        def with_staged(self, staged: list):
            return lambda _entry_key: ward.Answer()  # "absent", with no witness

    with pytest.raises(exceptions.TrezorFailure, match="without a witness"):
        ward.flush_queue(session, Lying(), max_batch=8)

    # nothing was filed or flagged: the same three are still there to publish
    res = ward.flush_queue(session, honest, max_batch=8)
    assert len(res.leaves) == 3


def _rollback(
    session: Session,
    wm: MockWM,
    store: WardTrie,
    recovered_root,
    *,
    recovered_counter: int,
    wm_counter: "int | None" = None,
    wm_root=None,
    include_archive: bool = True,
    attested_target=None,
    link_source=None,
):
    """Walk the demotion confirmation and return (ack, recorder).

    `wm_counter`/`wm_root` stage a REGRESSED WM -- its register restored from a backup, which
    is exactly `MockWM.restore_backup`: the head goes back.
    Omit them to restore a predecessor of the WM's current head.
    """
    if wm_counter is None:
        wm_counter, wm_root = store.counter, store.root()
    else:
        wm.restore_backup(
            _WARD_ID,
            wm_counter,
            wm_root,
            _T0 + wm_counter,
            *_step_into(store, wm_counter, wm_root),
        )

    ack_sync = _sync_challenge(session, wm)
    fc, fr, tc, tr, ts, sig = wm.open_session(
        ack_sync.ward_id, ack_sync.nonce, ack_sync.session_proof
    )

    rec = _Recorded()
    with session.test_ctx as ctx:
        ctx.set_input_flow(
            InputFlowConfirmAllWarnings(session, on_page=rec.on_page).get()
        )
        ack = ward.rollback(
            session,
            fc,
            fr,
            tc,
            tr,
            sig,
            recovered_counter=recovered_counter,
            link_source=link_source or store.links_ending_at,
            attested_target=attested_target,
            acceptance_source=(
                wm.acceptance_source(_WARD_ID) if include_archive else None
            ),
            recovered_root=recovered_root,
            timestamp=ts,
        )
    return ack, rec


def _publish_demotion(
    wm: MockWM, store: WardTrie, ack, from_counter: int, from_root
) -> tuple:
    """Put the minted demotion into the WM, as a host does, and record it in the log.

    THE WM VERIFIES IT like any other advance: predecessor check on the head it holds, and
    `wm_sig` under the REVERT tag. A demotion the WM refuses simply does not happen.
    """
    wm.advance(
        _WARD_ID,
        from_counter,
        from_root,
        ack.counter,
        ack.new_root,
        ack.wm_sig,
        _T0 + ack.counter,
    )
    # THE PREDECESSOR IS THE WM'S HEAD, passed in, not the store's -- the two differ exactly when
    # the WM's register has regressed, which is the case this helper exists for. It is what the
    # device minted the REVERT over, so it is what the recorded link must name.
    link = (
        from_counter,
        from_root,
        ack.counter,
        ack.new_root,
        ack.auth_commit,
        "revert",
    )
    store.links.append(link)
    store.wm_sigs[ack.counter] = ack.wm_sig
    store.counter = ack.counter
    return link


def _adopt_demotion(session: Session, wm: MockWM, store: WardTrie, ack, link):
    """Publish, attest and adopt -- the round trip a host runs after a demotion is minted."""
    sync = _sync_challenge(session, wm)
    fc, fr, tc, tr, ts, sig = wm.open_session(_WARD_ID, sync.nonce, sync.session_proof)
    ward.verify_chain(session, (fc, fr, tc, tr, ts, sig), _serves([link]))


@pytest.mark.models("core")
def test_ward_rollback_undoes_the_last_write(session: Session):
    """The wallet returns to the state before its most recent change.

    THE COUNTER STILL GOES FORWARD. Reusing it would let the undone write replay, since its own
    authorisation names that counter -- and it is also what lets the WM accept the demotion as an
    ordinary advance, needing no special handling.
    """
    store = WardTrie()
    key_a = _seed(session, store, b"a", b"one")
    before_root = store.root()
    _seed(session, store, b"b", b"two")

    wm = _wm_for(store)
    _attest(session, wm, store)
    ack, rec = _rollback(session, wm, store, before_root, recovered_counter=1)

    assert ack.counter == store.counter + 1  # forward, though the head moves back
    assert ack.new_root == before_root
    assert "revert" in rec.title.lower()
    assert "restore state from" in rec.text.lower()
    assert "#1" in rec.squashed
    assert "1change" in rec.squashed

    from_counter, from_root = store.counter, store.root()
    link = _publish_demotion(wm, store, ack, from_counter, from_root)
    _adopt_demotion(session, wm, store, ack, link)

    rewound = _subset(store, [key_a])
    rewound.counter = ack.counter
    assert rewound.root() == before_root
    _res, rec = _read(
        session, rewound, lambda p: ward.get_entry(session, _APP, b"b", p)
    )
    assert "entry not found" in rec.title


@pytest.mark.models("core")
@pytest.mark.parametrize("writer_was_local", [True, False])
def test_ward_revert_to_attested_target_with_missing_history(
    session: Session, writer_was_local
):
    store = WardTrie()
    _seed(session, store, b"a", b"one")
    target = store.root()
    wm = _wm_for(store)
    fc, fr, tc, tr, mac = _link_into(store, 1)[:5]
    receipt = wm.acceptance(_WARD_ID, fc, fr, tc, tr)
    assert receipt is not None
    evidence = m.WardChainLink(
        from_counter=fc,
        from_root=fr,
        to_counter=tc,
        to_root=tr,
        auth_commit=mac,
        acceptance=receipt,
    )
    if writer_was_local:
        _seed(session, store, b"b", b"two")
        _seed(session, store, b"c", b"three")
        live_root = store.root()
    else:
        # Another writer moved the manager. This Trezor still holds the target at #1.
        live_root = bytes([3]) * 32
        wm.force_head(_WARD_ID, 3, live_root, _T0, 2, bytes([2]) * 32)

    def missing(*_):
        raise AssertionError("the records above the recovery target are missing")

    evidence.auth_commit = bytes(32)
    with pytest.raises(exceptions.TrezorFailure, match="not authorised"):
        _rollback(
            session,
            wm,
            store,
            target,
            recovered_counter=1,
            attested_target=evidence,
            link_source=missing,
        )
    evidence.auth_commit = mac
    ack, rec = _rollback(
        session,
        wm,
        store,
        target,
        recovered_counter=1,
        attested_target=evidence,
        link_source=missing,
    )
    assert "UTC" in rec.text
    assert ack.new_root == target
    assert ack.counter == 4
    link = _publish_demotion(wm, store, ack, 3, live_root)
    _adopt_demotion(session, wm, store, ack, link)


@pytest.mark.models("core")
def test_ward_rollback_ends_the_session(session: Session):
    """A REVERT ENDS THE SESSION it was approved in.

    The genuine attestation that backed it cannot back a second revert, with another target, in
    the same round. A new sync is required; the revert itself still lands and is adopted there.
    """
    store = WardTrie()
    key_a = _seed(session, store, b"a", b"one")
    before_root = store.root()
    _seed(session, store, b"b", b"two")

    wm = _wm_for(store)
    _attest(session, wm, store)
    from_counter, from_root = store.counter, store.root()

    ack_sync = _sync_challenge(session, wm)
    fc, fr, tc, tr, ts, sig = wm.open_session(
        ack_sync.ward_id, ack_sync.nonce, ack_sync.session_proof
    )

    def revert_to(counter: int, root):
        with session.test_ctx as ctx:
            ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
            return ward.rollback(
                session,
                fc,
                fr,
                tc,
                tr,
                sig,
                recovered_counter=counter,
                link_source=store.links_ending_at,
                acceptance_source=wm.acceptance_source(_WARD_ID),
                recovered_root=root,
                timestamp=ts,
            )

    ack = revert_to(1, before_root)
    assert ack.new_root == before_root

    # the round is closed: the same attestation cannot back a second revert
    with pytest.raises(exceptions.TrezorFailure, match="no sync round"):
        revert_to(0, None)

    link = _publish_demotion(wm, store, ack, from_counter, from_root)
    _adopt_demotion(session, wm, store, ack, link)

    rewound = _subset(store, [key_a])
    rewound.counter = ack.counter
    _res, rec = _read(
        session, rewound, lambda p: ward.get_entry(session, _APP, b"b", p)
    )
    assert "entry not found" in rec.title


@pytest.mark.models("core")
def test_ward_rollback_requires_the_root_at_the_requested_counter(session: Session):
    """Each historical root is tied to its counter before the confirmation."""
    world = _World(session)
    world.write(b"a", b"one")
    first = world.head
    world.write(b"b", b"two")
    second = world.head
    world.write(b"c", b"three")

    with pytest.raises(exceptions.TrezorFailure, match="target does not match"):
        world.rollback((first[0], second[1]))
    assert ward.sync(session).counter == world.head[0]


@pytest.mark.models("core")
def test_ward_rollback_needs_wm_acceptance_for_older_links(session: Session):
    store = WardTrie()
    _seed(session, store, b"a", b"one")
    _seed(session, store, b"b", b"two")
    wm = _wm_for(store)

    with pytest.raises(
        exceptions.TrezorFailure, match="missing or invalid WM acceptance"
    ):
        _rollback(session, wm, store, None, recovered_counter=0, include_archive=False)

    ack, _ = _rollback(session, wm, store, None, recovered_counter=0)
    assert ack.counter == store.counter + 1
    assert ack.new_root is None


@pytest.mark.models("core")
def test_ward_rollback_count_comes_from_the_attested_counter(session: Session):
    """The number on the screen is authenticated, which is what makes it worth showing.

    A host that wants a deep demotion approved would like the screen to read "1 change" rather
    than "3 changes", since the count is the only thing separating an honest recovery from a
    rewind. The displayed distance is from the device's own head to the exact verified target.
    """
    store = WardTrie()
    key_a = _seed(session, store, b"a", b"one")
    _seed(session, store, b"b", b"two")
    _seed(session, store, b"c", b"three")
    _seed(session, store, b"d", b"four")
    assert store.counter == 4

    wm = _wm_for(store)
    _attest(session, wm, store)

    # Recovery restores state #1 and publishes at #2. Three changes followed the target.
    at_one = _link_into(store, 1)
    _ack, rec = _rollback(
        session,
        wm,
        store,
        _subset(store, [key_a]).root(),
        recovered_counter=1,
        wm_counter=at_one[2],
        wm_root=at_one[3],
    )

    assert "#4" in rec.squashed  # where it is
    assert "#2" in rec.squashed  # where it is going
    assert "3changes" in rec.squashed  # and the distance, from authenticated numbers


@pytest.mark.models("core")
def test_ward_rollback_from_a_regressed_wm_is_the_same_operation(session: Session):
    """The WM's register is lost; the demotion extends the WM's head, not this device's.

    THAT IS THE WHOLE DIFFERENCE between what used to be two messages. A device only ever adopts
    what the WM attested, so normally the two heads are the same and this is an ordinary
    rollback. When they differ, building from the WM's is the only thing its predecessor check will
    accept -- and the handler does not have to know which case it is in.

    The counter it lands on is BELOW this device's floor, so the adoption needs the consent
    recorded at the hold; one hold buys one descent.
    """
    store = WardTrie()
    key_a = _seed(session, store, b"a", b"one")
    wm = _wm_for(store)
    _attest(session, wm, store)
    wm_counter, wm_root = store.counter, store.root()

    res, _rec = _write(
        session,
        store,
        lambda p: ward.set_entry(session, _APP, b"b", b"two", p),
        "ward_set_entry",
    )
    ward.apply(store, res)
    _confirm(session, store)
    _attest(session, wm, store)
    assert store.counter > wm_counter

    serviceable = _subset(store, [key_a])
    ack, _rec = _rollback(
        session,
        wm,
        store,
        serviceable.root(),
        recovered_counter=wm_counter,
        wm_counter=wm_counter,
        wm_root=wm_root,
    )

    assert ack.counter == wm_counter + 1
    assert ack.new_root == serviceable.root()

    # NOTHING ADOPTED YET: the head moves when the WM confirms, like every other write.
    assert ward.sync(session).counter > wm_counter

    link = _publish_demotion(wm, store, ack, wm_counter, wm_root)
    _adopt_demotion(session, wm, store, ack, link)

    serviceable.counter = ack.counter
    _res, rec = _read(
        session, serviceable, lambda p: ward.get_entry(session, _APP, b"a", p)
    )
    assert "one" in rec.text
    assert ward.sync(session).counter == ack.counter

    # AND THE CONSENT IS SPENT. A second attestation below the floor, however genuine, has no
    # approval left to ride on.
    behind = ack.counter - 1
    ack_sync = ward.sync(session)
    sig2 = wm.sign(
        ack_sync.ward_id, ack_sync.nonce, behind - 1, wm_root, behind, wm_root, _T0
    )
    _held_at_floor(
        session,
        ward.verify_chain(
            session, (behind - 1, wm_root, behind, wm_root, _T0, sig2), _serves([])
        ),
        ack.counter,
    )


def _adopt_demotion_quietly(session: Session, wm: MockWM, link) -> m.WardAdoptAck:
    """`_adopt_demotion`, asserting that the walk pulls the one link and shows NO screen."""
    sync = _sync_challenge(session, wm)
    attestation = wm.open_session(_WARD_ID, sync.nonce, sync.session_proof)
    with session.test_ctx as ctx:
        ctx.set_expected_responses([m.WardChainRequest, m.WardAdoptAck])
        return ward.verify_chain(session, attestation, _serves([link]))


@pytest.mark.models("core")
def test_ward_adopting_its_own_approved_revert_shows_no_warning(session: Session):
    """THE DEVICE THAT APPROVED A REVERT does not tell its user that changes were discarded
    elsewhere when it adopts that revert: the user held to confirm it on this device, in this
    session, a moment ago. The ack still counts it, for the host."""
    store = WardTrie()
    _seed(session, store, b"a", b"one")
    before_root = store.root()
    _seed(session, store, b"b", b"two")
    wm = _wm_for(store)
    _attest(session, wm, store)

    from_counter, from_root = store.counter, store.root()
    ack, _rec = _rollback(session, wm, store, before_root, recovered_counter=1)
    # the ordinary walk adopts it: the revert's counter is above this device's head
    assert ack.counter == from_counter + 1
    link = _publish_demotion(wm, store, ack, from_counter, from_root)

    adopted = _adopt_demotion_quietly(session, wm, link)
    assert (adopted.counter, adopted.new_root) == (ack.counter, before_root)
    assert adopted.reverts_crossed == 1


@pytest.mark.models("core")
def test_ward_adopting_its_own_approved_demotion_below_the_floor_shows_no_warning(
    session: Session,
):
    """The same for the EXEMPT case: a demotion below this device's head (the WM regressed),
    adopted by the one link into it on the consent this session recorded."""
    store = WardTrie()
    key_a = _seed(session, store, b"a", b"one")
    wm = _wm_for(store)
    _attest(session, wm, store)
    wm_counter, wm_root = store.counter, store.root()
    _seed(session, store, b"b", b"two")
    _attest(session, wm, store)

    serviceable = _subset(store, [key_a])
    ack, _rec = _rollback(
        session,
        wm,
        store,
        serviceable.root(),
        recovered_counter=wm_counter,
        wm_counter=wm_counter,
        wm_root=wm_root,
    )
    assert ack.counter <= store.counter  # below the floor: only the consent lets it in
    link = _publish_demotion(wm, store, ack, wm_counter, wm_root)

    adopted = _adopt_demotion_quietly(session, wm, link)
    assert (adopted.counter, adopted.new_root) == (ack.counter, serviceable.root())
    assert adopted.reverts_crossed == 1


@pytest.mark.models("core")
def test_ward_a_revert_approved_in_an_earlier_session_still_warns(session: Session):
    """The approval lives in the session cache. Adopted from a LATER session, the revert is one
    this device cannot tell from another device's, so it is reported like one -- in words that do
    not claim which device made it."""
    store = WardTrie()
    _seed(session, store, b"a", b"one")
    before_root = store.root()
    _seed(session, store, b"b", b"two")
    wm = _wm_for(store)
    _attest(session, wm, store)

    from_counter, from_root = store.counter, store.root()
    ack, _rec = _rollback(session, wm, store, before_root, recovered_counter=1)
    link = _publish_demotion(wm, store, ack, from_counter, from_root)

    later = session.test_ctx.get_session()
    sync = _sync_challenge(later, wm)
    attestation = wm.open_session(_WARD_ID, sync.nonce, sync.session_proof)
    rec = _Recorded()
    with later.test_ctx as ctx:
        ctx.set_expected_responses(
            [
                m.WardChainRequest,
                m.ButtonRequest(name="ward_chain_revert"),
                m.WardAdoptAck,
            ]
        )
        ctx.set_input_flow(
            InputFlowConfirmAllWarnings(later, on_page=rec.on_page).get()
        )
        adopted = ward.verify_chain(later, attestation, _serves([link]))
    assert adopted.reverts_crossed == 1
    assert _revert_warning(1) in rec.squashed


@pytest.mark.models("core")
def test_ward_rollback_still_requires_a_genuine_attestation(session: Session):
    """Consent does not replace verification.

    The user's approval covers "go back to this state", not "trust whoever said so": the WM's
    signature over its own head is checked against this round's nonce exactly as on the ordinary
    path, and it fails before any screen -- so no input flow here.
    """
    store = WardTrie()
    _seed(session, store, b"a", b"one")
    wm = _wm_for(store)
    _attest(session, wm, store)
    root = store.root()

    impostor = MockWM(seed=b"NOT THE WARD MANAGER DEBUG KEY!!")
    ack = ward.sync(session)
    step = _step_into(store, store.counter, root)
    sig = impostor.sign(
        ack.ward_id,
        ack.nonce,
        *step,
        store.counter,
        root,
        store.timestamp,
    )
    with pytest.raises(
        exceptions.TrezorFailure, match="attestation verification failed"
    ):
        ward.rollback(
            session,
            *step,
            store.counter,
            root,
            sig,
            recovered_counter=0,
            link_source=store.links_ending_at,
            recovered_root=root,
            timestamp=store.timestamp,
        )


def _branch_sibling_case(session: Session):  # pylint: disable=inconsistent-return-statements
    """A store where deleting one entry collapses a branch whose sibling is a BRANCH.

    That was the hard case: a branch sibling's hash used to go stale the instant it moved
    up a level. It promotes unchanged now, so this is only interesting as a regression
    shape -- but it is the shape two implementations got wrong, so it stays covered.

    Found by writing real entries until one appears, so the keys are whatever the device's
    HMAC produces. Skips rather than passing vacuously if this seed yields none.
    """
    store = WardTrie()
    for i in range(6):
        _seed(session, store, b"addr%d" % i, b"v%d" % i)
        for key in list(store.blobs):
            proof = store.membership_proof(key)
            if not proof:
                continue
            # the collapsing sibling is a branch exactly when removing this leaf leaves
            # more than one key on the other side of the deepest branch
            split0 = proof[0][0]  # one byte: u8(split_bit) || sibling
            others = [
                k
                for k in store.blobs
                if k != key and addr_bit(k, split0) != addr_bit(key, split0)
            ]
            if len(others) > 1:
                return store, key
    pytest.skip("no branch-sibling delete arises for this seed")


# REMOVED: test_ward_delete_refuses_a_sibling_it_cannot_classify. It asserted that a delete
# withholding the sibling's KIND was refused, which was necessary while a node's hash
# committed to its depth: a branch sibling had to arrive decomposed so the device could
# re-derive it, a leaf did not, and the proof could not say which it was. With depth out of
# the preimage both promote unchanged, so there is nothing to withhold and nothing to refuse.
# The canonical outcome is still asserted by the test below and by the differential harness.


@pytest.mark.models("core")
def test_ward_delete_keeps_the_root_canonical_when_a_branch_is_promoted(
    session: Session,
):
    """A branch sibling promotes unchanged, and the device stays on the CANONICAL root.

    There is no way to read the device's root, and no need to: the host store rebuilds its
    tree canonically on every query, so a subsequent read succeeding is exactly the
    statement that the root the device derived equals the one a rebuild produces. Promoting
    the stale sibling hash -- what the old code did when the decomposition was withheld --
    diverges at three entries, and every read below would fail.

    Both a read and a WRITE are exercised: an update has to prove the current leaf against
    the device's root, so it fails on a drifted root even if reads somehow did not.
    """
    store, key = _branch_sibling_case(session)
    names = [b"addr%d" % n for n in range(6)]
    identifier = next(i for i in names if expected_entry_key(_K_PATH, _APP, i) == key)

    res, _rec = _write(
        session,
        store,
        lambda p: ward.delete_entry(session, _APP, identifier, p),
        "ward_delete_entry",
    )
    ward.apply(store, res)
    _confirm(session, store)
    assert key not in store.blobs
    assert len(store) > 1  # a branch sibling survived, which is the case under test

    remaining = next(
        i for i in names if expected_entry_key(_K_PATH, _APP, i) in store.blobs
    )
    _res, rec = _read(
        session, store, lambda p: ward.get_entry(session, _APP, remaining, p)
    )
    assert "entry not found" not in rec.title

    res, _rec = _write(
        session,
        store,
        lambda p: ward.set_entry(session, _APP, remaining, b"still_writable", p),
        "ward_set_entry",
    )
    ward.apply(store, res)
    _confirm(session, store)


@pytest.mark.models("core")
def test_ward_deleting_the_last_entry_keeps_verifying(session: Session):
    """Emptying the tree must not turn verification off.

    An empty tree used to be recorded the same way as "this device has never written",
    which is the one state in which nothing is checked -- so a one-entry wallet deleting its
    only entry silently lost rollback and suppression protection, from a state the user has
    every reason to think is protected. Here the host serves back the leaf it held before
    the delete, with a real proof against the pre-delete root, and the device must refuse
    it.
    """
    store = WardTrie()
    key = _seed(session, store, b"addr1", b"only_entry")
    stale = WardTrie()
    stale.set(key, store.blobs[key])  # the world as it was one delete ago
    assert (
        stale.root() is not None
    )  # the replay it will attempt is a real, provable tree

    res, _rec = _write(
        session,
        store,
        lambda p: ward.delete_entry(session, _APP, b"addr1", p),
        "ward_delete_entry",
    )
    ward.apply(store, res)
    _confirm(session, store)
    assert len(store) == 0

    with pytest.raises(exceptions.TrezorFailure, match="tree is empty"):
        ward.get_entry(session, _APP, b"addr1", ward.store_provider(stale))


@pytest.mark.models("core")
def test_ward_an_emptied_tree_can_be_written_to_again(session: Session):
    """...and the fix must not brick the wallet it protects.

    There is no leaf left to witness, so an insert here takes the no-proof path exactly as
    on a device that has never written. Without this, refusing everything against an empty
    tree would be a denial of service dressed as a fix.
    """
    store = WardTrie()
    _seed(session, store, b"addr1", b"only_entry")
    res, _rec = _write(
        session,
        store,
        lambda p: ward.delete_entry(session, _APP, b"addr1", p),
        "ward_delete_entry",
    )
    ward.apply(store, res)
    _confirm(session, store)
    assert len(store) == 0

    _seed(session, store, b"addr2", b"after_the_purge")
    assert len(store) == 1
    _res, rec = _read(
        session, store, lambda p: ward.get_entry(session, _APP, b"addr2", p)
    )
    assert "after_the_purge" in rec.squashed


# --- asking the device where its head is --------------------------------------------


@pytest.mark.models("core")
def test_ward_sync_reports_the_device_counter(session: Session):
    """The round opener also answers "where are you".

    Weak on its own -- it would pass on a field nothing consumes -- which is why the test
    below is the one that matters. This one pins the value.
    """
    store = WardTrie()
    _seed(session, store, b"addr1", b"v")
    _seed(session, store, b"addr2", b"w")

    ack = ward.sync(session)
    assert ack.counter == store.counter
    assert ack.counter > 0  # two writes happened; a zero here would pass vacuously


@pytest.mark.models("core")
def test_ward_sync_counter_reports_the_confirmed_head(session: Session):
    """WardSyncAck.counter reports the confirmed head, which is now the only head there is.

    The field was added so a host could discover that a write it never saw acknowledged had
    nonetheless landed. Commit-on-confirmation removes that possibility outright: an
    unacknowledged write cannot have landed, because landing IS the round the host drives. So
    the field keeps a smaller job -- telling a host where the device is, after a restart or
    before it starts publishing -- and this test pins that, including that an unconfirmed
    write does not move it.
    """
    store = WardTrie()
    _seed(session, store, b"a", b"one")
    _seed(session, store, b"b", b"two")
    assert ward.sync(session).counter == store.counter

    _res, _rec = _write(
        session,
        store,
        lambda p: ward.set_entry(session, _APP, b"c", b"three", p),
        "ward_set_entry",
    )
    assert ward.sync(session).counter == store.counter


@pytest.mark.models("core")
def test_ward_write_authorises_its_transition_over_mac_heads(session: Session):
    """Every write carries an authorisation over the transition it made.

    WHAT THIS USED TO ASSERT. The ack also carried `auth_sig` -- Ed25519 under K_sig over the
    ROOT transition, nominally for the WM. It was removed: nothing verified it, in firmware or
    in the mock WM, and nothing safely could. The WM checks the predecessor against `(counter, mac)`,
    which a root-naming signature did not bind. The WM-facing authorisation is `wm_sig`, which
    the connect path does not carry yet.

    WHAT REMAINS, AND WHY IT IS NOW THE WHOLE STORY. `auth_commit` under K_auth is what another
    device of this wallet folds when it walks the history, and it covers the ROOT transition
    directly -- K_mac and the mac-head layer are gone. It is also the only thing that can refuse
    a WM naming a state this wallet never reached, since minting one needs the seed.
    """
    store = WardTrie()
    _go_online(session, store)
    res, _rec = _write(
        session,
        store,
        lambda p: ward.set_entry(session, _APP, b"addr1", b"v", p),
        "ward_set_entry",
    )

    assert res.auth_commit is not None
    assert len(res.auth_commit) == 32

    from_root = None  # the first write starts from an empty tree
    ward.apply(store, res)  # so the store can tell us the root the transition landed on

    assert res.auth_commit == auth_commit(
        _K_AUTH, _WARD_ID, res.counter - 1, from_root, res.counter, store.root()
    )

    # ...and it is bound to those endpoints: a different destination does not reproduce it
    assert res.auth_commit != auth_commit(
        _K_AUTH,
        _WARD_ID,
        res.counter - 1,
        from_root,
        res.counter + 1,
        store.root(),
    )

    # the preimage really does name ROOTS, and the empty tree as EMPTY_ROOT
    pre = transition_preimage(
        TAG_COMMIT, _WARD_ID, res.counter - 1, from_root, res.counter, store.root()
    )
    assert pre[1 + len(TAG_COMMIT) :].startswith(_WARD_ID)
    assert pre.endswith(store.root())


# --- the offline store ------------------------------------------------------------
#
# Two hosts drive this. A host that does not speak WARD never sends WardSync, cannot answer
# WardEntryRequest, and must be served from what the device already holds. And Suite, before
# the trie lands, can push entries while the counter is still zero -- so the store has to work
# in exactly the state where the device holds no trusted root.
#
# The rule everything below is really testing: a record may go stale, be superseded, or become
# unreadable, and NONE of that lets the device delete it. Only a user-confirmed erase does.


def _pin(session: Session, store: WardTrie, identifier: bytes, br_name: str) -> tuple:
    """Pin an entry, walking its screen. Returns (result, recorder)."""
    rec = _Recorded()
    with session.test_ctx as ctx:
        ctx.set_expected_responses(_expected(br_name))
        ctx.set_input_flow(
            InputFlowConfirmAllWarnings(session, on_page=rec.on_page).get()
        )
        res = ward.pin_cached_entry(
            session, _APP, identifier, ward.store_provider(store)
        )
    return res, rec


def _offline_read(session: Session, identifier: bytes) -> "_Recorded":
    """EXPORT from the DEVICE'S store, and assert it asks the host NOTHING.

    `WardQueueGetEntry` is a different request from `WardGetEntry` rather than a mode of it, so
    there is no provider to pass and no pull to answer. The absent WardEntryRequest in the
    expected sequence is still the assertion: a local read that pulled would mean this path can
    be reached from a FAILED pull, and a hostile host could then force an old value onto the
    screen by answering badly on purpose.
    """
    rec = _Recorded()

    with session.test_ctx as ctx:
        ctx.set_expected_responses(
            [m.ButtonRequest(name="ward_queue_get_entry"), m.WardQueueGetAck]
        )
        ctx.set_input_flow(
            InputFlowConfirmAllWarnings(session, on_page=rec.on_page).get()
        )
        rec.ack = ward.queue_get_entry(session, _APP, identifier)
    return rec


@pytest.mark.models("core")
def test_ward_offline_read_serves_the_pinned_value(session: Session):
    """The motivating case: a host that never syncs is still served.

    A new session starts offline, so the read below happens in exactly the state a
    WARD-unaware host leaves the device in -- and it is answered from flash, with wording
    that says so rather than borrowing the verified read's.
    """
    store = WardTrie()
    _seed(session, store, b"addr1", b"bc1qkeptoffline")
    _pin(session, store, b"addr1", "ward_pin_cached_entry")

    fresh = session.test_ctx.get_session()
    rec = _offline_read(fresh, b"addr1")

    assert "offline copy" in rec.title
    assert "bc1qkeptoffline" in rec.squashed


@pytest.mark.models("core")
def test_ward_pinned_entry_survives_a_power_cycle(session: Session):
    """Flash, not the session cache. A store that forgot here would serve only the session
    that wrote it, which is the state this feature exists to leave."""
    store = WardTrie()
    _seed(session, store, b"addr1", b"persist_me")
    _pin(session, store, b"addr1", "ward_pin_cached_entry")

    fresh = session.test_ctx.get_session()

    rec = _offline_read(fresh, b"addr1")
    assert "persist_me" in rec.squashed


@pytest.mark.models("core")
def test_ward_offline_read_of_an_unpinned_entry_says_so(session: Session):
    """A miss is reported as a miss -- never as an empty value, and never by pulling."""
    store = WardTrie()
    _seed(session, store, b"addr1", b"v")

    fresh = session.test_ctx.get_session()
    rec = _offline_read(fresh, b"addr1")

    assert "not kept offline" in rec.title


@pytest.mark.models("core")
def test_ward_pin_needs_a_synced_session(session: Session):
    """An unsynced device keeps NOTHING, even a leaf it could authenticate.

    This used to be allowed, on the AEAD alone: only this wallet's devices can seal a leaf, so a
    host cannot forge one. But it can REPLAY one. The leaf below is genuine -- sealed by another
    device of this wallet -- and at counter 0 nothing can say whether it is current. Counter 0 is
    this device's floor, not the wallet's, so a second device of a wallet with history is in
    exactly this state, and the host holds every leaf that wallet ever published. Offline records
    store no counter, so an old value pinned here would read as VALID indefinitely.

    Refused before the device pulls at all, and flash is untouched.
    """
    key = expected_entry_key(_K_PATH, _APP, b"addr1")
    leaf = ward.Leaf(
        seal_identity(_K_IDENT, key, b"addr1", _APP),
        seal_content(_K_DATA, key, b"replayed_value"),
    )
    pulls = []

    def provider(entry_key: bytes) -> ward.Answer:
        pulls.append(entry_key)
        return ward.Answer(leaf=leaf)

    with pytest.raises(exceptions.TrezorFailure, match="sync"):
        ward.pin_cached_entry(session, _APP, b"addr1", provider)
    assert pulls == []

    rec = _offline_read(session.test_ctx.get_session(), b"addr1")
    assert "not kept offline" in rec.title


@pytest.mark.models("core")
def test_ward_pin_rejects_a_forged_leaf(session: Session):
    """A leaf the wallet never sealed fails its tag, and NOTHING is stored.

    The negative half of the bootstrap argument: "the AEAD is the only check" is only
    acceptable while the AEAD actually refuses everything a host can make up.
    """
    store = WardTrie()
    _seed(session, store, b"addr1", b"genuine")

    key = expected_entry_key(_K_PATH, _APP, b"addr1")
    good = store.blobs[key]
    # same scheme, nonce and tag; replaced ciphertext
    forged = good.content[:29] + bytes(len(good.content) - 29)

    def provider(entry_key: bytes) -> ward.Answer:
        answer = ward.store_provider(store)(entry_key)
        return ward.Answer(
            leaf=ward.Leaf(answer.leaf.identity, forged),
            proof=answer.proof,
            witness_entry_key=answer.witness_entry_key,
            witness_commit=answer.witness_commit,
        )

    with pytest.raises(exceptions.TrezorFailure):
        ward.pin_cached_entry(session, _APP, b"addr1", provider)

    rec = _offline_read(session.test_ctx.get_session(), b"addr1")
    assert "not kept offline" in rec.title


@pytest.mark.models("core")
def test_ward_pin_rejects_a_leaf_that_is_not_in_the_trusted_root(session: Session):
    """Once the device holds a root, membership is required -- authenticity is not enough.

    The leaf here is genuine: the device sealed it, and its tag verifies. It simply is not in
    the tree the device trusts, which is exactly the shape of a host replaying an old value.
    """
    store = WardTrie()
    _seed(session, store, b"addr1", b"first")
    stale = {k: v for k, v in store.blobs.items()}
    _seed(session, store, b"addr1", b"second")

    def provider(entry_key: bytes) -> ward.Answer:
        # a real leaf, proved against the tree it belonged to a counter ago
        old = WardTrie()
        for k, v in stale.items():
            old.set(k, v)
        return ward.store_provider(old)(entry_key)

    with pytest.raises(exceptions.TrezorFailure):
        ward.pin_cached_entry(session, _APP, b"addr1", provider)


@pytest.mark.models("core")
def test_ward_pin_of_an_absent_entry_is_refused(session: Session):
    """Nothing proved present, nothing kept: the absence is proved, then refused before a screen."""
    store = WardTrie()
    _seed(session, store, b"addr1", b"v")

    with session.test_ctx as ctx:
        ctx.set_expected_responses([m.WardEntryRequest, m.Failure])
        with pytest.raises(
            exceptions.TrezorFailure, match="WARD: no entry to keep offline"
        ):
            ward.pin_cached_entry(
                session, _APP, b"nothing_here", ward.store_provider(store)
            )

    rec = _offline_read(session.test_ctx.get_session(), b"nothing_here")
    assert rec.ack.missing is True


@pytest.mark.models("core")
def test_ward_pin_of_a_pointer_keeps_the_value_it_resolves_to(session: Session):
    """The offline copy is what a read returns: the TARGET's value, pulled through the pointer
    against the same root, kept under the pointer's own name."""
    store = WardTrie()
    _seed(session, store, b"addr1", b"Petr_label")
    _point(session, store, b"alias", b"addr1")

    rec = _Recorded()
    with session.test_ctx as ctx:
        ctx.set_expected_responses(
            [
                m.WardEntryRequest,
                m.WardEntryRequest,
                m.ButtonRequest(name="ward_pin_cached_entry"),
                m.Success,
            ]
        )
        ctx.set_input_flow(
            InputFlowConfirmAllWarnings(session, on_page=rec.on_page).get()
        )
        res = ward.pin_cached_entry(session, _APP, b"alias", ward.store_provider(store))
    assert res.response.message == "WARD entry kept offline"
    assert "Petr_label" in rec.squashed

    kept = _offline_read(session.test_ctx.get_session(), b"alias").ack
    assert kept.value == b"Petr_label"
    assert kept.identifier == b"alias"


@pytest.mark.models("core")
def test_ward_pin_of_an_oversize_value_is_refused_before_the_screen(session: Session):
    """A value WARD holds but the offline store cannot (over MAX_VALUE_LEN, 1024 bytes) is refused
    after the proved pull and BEFORE the confirmation: a screen for something that cannot then be
    stored would be a promise the device breaks."""
    store = WardTrie()
    _seed(session, store, b"addr1", b"x" * 1025)

    with session.test_ctx as ctx:
        ctx.set_expected_responses([m.WardEntryRequest, m.Failure])
        with pytest.raises(
            exceptions.TrezorFailure, match="WARD: value too large to keep offline"
        ):
            ward.pin_cached_entry(session, _APP, b"addr1", ward.store_provider(store))

    rec = _offline_read(session.test_ctx.get_session(), b"addr1")
    assert rec.ack.missing is True


@pytest.mark.models("core")
def test_ward_a_pinned_entry_survives_the_head_moving(session: Session):
    """Advancing the head leaves a record alone -- it is not rewritten and not removed.

    It used to also change what the record READ as: a stored counter was compared against the
    trusted one and the screen said "may be out of date". No counter is stored now, so a local copy
    always reads as unchecked rather than sometimes as stale. Weaker wording, same record: moving the
    head still never writes to the store, which is what keeps it from acquiring a reason to delete.
    """
    store = WardTrie()
    _seed(session, store, b"addr1", b"pinned_value")
    _pin(session, store, b"addr1", "ward_pin_cached_entry")

    _seed(session, store, b"other", b"moves_the_head")

    rec = _offline_read(session.test_ctx.get_session(), b"addr1")
    assert "pinned_value" in rec.squashed
    assert "not checked against the host" in rec.text.lower()


@pytest.mark.models("core")
def test_ward_repinning_an_identical_value_neither_asks_nor_writes(session: Session):
    """Nothing was replaced, so there is nothing to authorise.

    A confirmation on a no-op is worse than no confirmation: it is a hold that always means
    "nothing happened", which is the kind of screen that gets approved without being read.
    """
    store = WardTrie()
    _seed(session, store, b"addr1", b"same_value")
    _pin(session, store, b"addr1", "ward_pin_cached_entry")

    with session.test_ctx as ctx:
        # No ButtonRequest at all -- the device pulls, sees identical bytes, and stops.
        ctx.set_expected_responses([m.WardEntryRequest, m.Success])
        ward.pin_cached_entry(session, _APP, b"addr1", ward.store_provider(store))


@pytest.mark.models("core")
def test_ward_replacing_a_pinned_value_needs_its_own_confirmation(session: Session):
    """Replacement destroys the previous copy, so it is confirmed like a deletion.

    The screen must show BOTH values: confirming a replacement without naming what is being
    lost tells the user nothing they could act on.
    """
    store = WardTrie()
    _seed(session, store, b"addr1", b"value_one")
    _pin(session, store, b"addr1", "ward_pin_cached_entry")

    _seed(session, store, b"addr1", b"value_two")
    _res, rec = _pin(session, store, b"addr1", "ward_replace_cached_entry")

    assert "replace offline copy" in rec.title
    assert "value_one" in rec.squashed
    assert "value_two" in rec.squashed

    read = _offline_read(session.test_ctx.get_session(), b"addr1")
    assert "value_two" in read.squashed


@pytest.mark.models("core")
def test_ward_cancelling_a_replacement_leaves_the_old_copy(session: Session):
    store = WardTrie()
    _seed(session, store, b"addr1", b"keep_this")
    _pin(session, store, b"addr1", "ward_pin_cached_entry")
    _seed(session, store, b"addr1", b"reject_this")

    with session.test_ctx as ctx:
        ctx.set_input_flow(reject_flow(session))
        with pytest.raises(exceptions.Cancelled):
            ward.pin_cached_entry(session, _APP, b"addr1", ward.store_provider(store))

    rec = _offline_read(session.test_ctx.get_session(), b"addr1")
    assert "keep_this" in rec.squashed
    assert "reject_this" not in rec.squashed


@pytest.mark.models("core")
def test_ward_deleting_an_entry_leaves_the_offline_copy(session: Session):
    """Two different questions, and one confirmation cannot stand for both.

    The user held to remove the ENTRY. They were never asked about the copy they deliberately
    chose to keep on this device, so it stays until they say otherwise.
    """
    store = WardTrie()
    _seed(session, store, b"addr1", b"still_local")
    _pin(session, store, b"addr1", "ward_pin_cached_entry")

    res, _rec = _write(
        session,
        store,
        lambda p: ward.delete_entry(session, _APP, b"addr1", p),
        "ward_delete_entry",
    )
    ward.apply(store, res)
    _confirm(session, store)

    rec = _offline_read(session.test_ctx.get_session(), b"addr1")
    assert "still_local" in rec.squashed


# --- the queue --------------------------------------------------------------------


@pytest.mark.models("core")
def test_ward_offline_write_is_queued_not_applied(session: Session):
    """With no host to pull from there is no current state, so no root and no counter can be
    derived. The device holds the intent and SAYS SO -- an ack that looked like a write would
    make the user's confirmation retroactively untrue.

    It says so by the MESSAGE TYPE: a plain `Success`, so there is no leaf-shaped answer for a host
    to store, and its `message` says it was queued -- a restore says it was restored."""
    rec = _Recorded()

    with session.test_ctx as ctx:
        ctx.set_expected_responses(
            [m.ButtonRequest(name="ward_queue_entry"), m.Success]
        )
        ctx.set_input_flow(
            InputFlowConfirmAllWarnings(session, on_page=rec.on_page).get()
        )
        ack = ward.queue_set_entry(session, _APP, b"addr1", b"queued_value")

    # Not a leaf, not a counter, and not even the path, which nothing needs until the change
    # reaches the tree: only the message, which says what happened.
    assert isinstance(ack, m.Success)
    assert ack.message == "WARD change queued"
    assert "queue" in rec.title
    assert "not applied yet" in rec.text.lower()


@pytest.mark.models("core")
def test_ward_a_queued_write_outlives_the_session_that_made_it(session: Session):
    """Flash, not the session cache -- and the session is the thing that would lose it.

    A queue held in RAM would make the confirmation a lie: the user holds, the session drops,
    the change is gone and nothing said so. A new session is the sharpest available test of
    that, since it is exactly what clears everything except flash.
    """

    with session.test_ctx as ctx:
        ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
        ward.queue_set_entry(session, _APP, b"addr1", b"survives")

    fresh = session.test_ctx.get_session()

    rec = _offline_read(fresh, b"addr1")
    assert "queued change" in rec.title  # the export screen; still the pending record
    assert rec.ack.pending is True
    assert "survives" in rec.squashed


@pytest.mark.models("core")
def test_ward_flush_publishes_the_queued_change_sealed(session: Session):
    """Sealing happens on the way OUT, which is the whole reason records sit in flash in the
    clear: `storage.c` covers them until they leave the device, and not after.

    The change is also RE-DERIVED here. It was formed with no root to derive against, so the
    flush pulls the path's present leaf, proves it, and only then computes a new root.
    """
    store = WardTrie()

    with session.test_ctx as ctx:
        ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
        ward.queue_set_entry(session, _APP, b"addr1", b"published_value")

    _go_online(session, store)

    res = ward.flush_queue(session, ward.store_provider(store))
    # A published queued change is an ordinary leaf, reported by the one ack type that also
    # carries `remaining` -- which a direct write has nothing to count and therefore never has.
    assert isinstance(res.response, m.WardLeafAck)
    assert res.counter is not None
    assert res.auth_commit is not None
    assert res.remaining == 0

    # the content really is sealed, and opens to what was queued
    value = _opened(res)[2]
    assert value == b"published_value"


# --- conflicts between changes queued offline ---------------------------------------


def _queue_offline(session: Session, identifier: bytes, value: bytes) -> None:
    with session.test_ctx as ctx:
        ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
        ward.queue_set_entry(session, _APP, identifier, value)


def _resolving(session: Session, rec: "_Recorded", keep_new: bool, keep_original: bool):
    """Confirm every screen, paging through each, but answer the two conflict questions.

    Delizia only: declining is a different gesture per layout.
    """
    debug = session.test_ctx.debug
    answers = {
        "ward_conflict_keep_new": keep_new,
        "ward_conflict_keep_original": keep_original,
    }

    def flow():
        br = yield
        while True:
            for _ in range((br.pages or 1) - 1):
                rec.on_page(debug.read_layout())
                debug.swipe_up()
            rec.on_page(debug.read_layout())
            if answers.get(br.name, True):
                debug.press_yes()
            else:
                debug.press_no()
            br = yield

    return flow


def _flush_conflict(
    session: Session, store: WardTrie, keep_new: bool, keep_original: bool = True
) -> "tuple":
    """Flush with the conflict answered; return (result, recorder)."""
    rec = _Recorded()
    with session.test_ctx as ctx:
        ctx.set_input_flow(_resolving(session, rec, keep_new, keep_original))
        res = ward.flush_queue(session, ward.store_provider(store))
    return res, rec


@pytest.mark.models("delizia")
def test_ward_conflict_keep_original_discards_the_queued_change(session: Session):
    """Queued offline at #0; another device publishes the same entry at #1. Keeping the published
    value publishes nothing, and the queued record becomes an offline copy of what is published."""
    store = WardTrie()
    _queue_offline(session, b"contact", b"mine_offline")
    _seed(session, store, b"contact", b"theirs_published")

    res, rec = _flush_conflict(session, store, keep_new=False)

    assert "conflicting change" in rec.title
    assert "theirs_published" in rec.squashed and "mine_offline" in rec.squashed
    assert "keep published value" in rec.title
    assert res.leaf.content is None and res.response.remaining == 0
    copy = _offline_read(session.test_ctx.get_session(), b"contact")
    assert copy.ack.pending is not True
    assert copy.ack.value == b"theirs_published"


@pytest.mark.models("delizia")
def test_ward_conflict_keep_new_publishes_over_the_other_device(session: Session):
    store = WardTrie()
    _queue_offline(session, b"contact", b"mine_offline")
    _seed(session, store, b"contact", b"theirs_published")

    res, rec = _flush_conflict(session, store, keep_new=True)

    assert "conflicting change" in rec.title
    assert "keep published value" not in rec.title
    assert _opened(res)[2] == b"mine_offline"
    ward.apply(store, res)
    _confirm(session, store)
    _res, shown = _read(
        session, store, lambda p: ward.get_entry(session, _APP, b"contact", p)
    )
    assert "mine_offline" in shown.text


@pytest.mark.models("delizia")
def test_ward_conflict_declined_twice_stays_pending(session: Session):
    """Neither answer: the flush stops and the change is still queued, unresolved."""
    store = WardTrie()
    _queue_offline(session, b"contact", b"mine_offline")
    _seed(session, store, b"contact", b"theirs_published")

    with pytest.raises(exceptions.Cancelled):
        _flush_conflict(session, store, keep_new=False, keep_original=False)

    copy = _offline_read(session.test_ctx.get_session(), b"contact")
    assert copy.ack.pending is True
    assert copy.ack.value == b"mine_offline"


@pytest.mark.models("core")
def test_ward_conflict_with_the_same_value_settles_without_a_screen(session: Session):
    store = WardTrie()
    _queue_offline(session, b"contact", b"same_name")
    _seed(session, store, b"contact", b"same_name")

    with session.test_ctx as ctx:
        ctx.set_expected_responses([m.WardEntryRequest, m.WardLeafAck])
        res = ward.flush_queue(session, ward.store_provider(store))
    assert res.leaf.content is None
    assert (
        _offline_read(session.test_ctx.get_session(), b"contact").ack.pending
        is not True
    )


@pytest.mark.models("core")
def test_ward_a_change_queued_over_its_own_unconfirmed_change_is_no_conflict(
    session: Session,
):
    """Queued over this device's OWN change while that one was still unconfirmed: once it lands,
    it is not "another device's" value, and the flush must not ask the user to choose."""
    store = WardTrie()
    _go_online(session, store)
    _queue_offline(session, b"contact", b"first")
    first = ward.flush_queue(
        session, ward.store_provider(store)
    )  # offered, claim filed

    _queue_offline(session, b"contact", b"second")  # replaces the offered record
    ward.apply(store, first)
    _confirm(session, store)  # the first one lands

    with session.test_ctx as ctx:
        ctx.set_expected_responses([m.WardEntryRequest, m.WardLeafAck])
        res = ward.flush_queue(session, ward.store_provider(store))
    assert _opened(res)[2] == b"second"


@pytest.mark.models("core")
def test_ward_no_conflict_when_the_entry_was_published_before_queueing(
    session: Session,
):
    """Queued at #1 over a value published at #1: formed in view of it, so no question."""
    store = WardTrie()
    _seed(session, store, b"contact", b"theirs_published")
    _queue_offline(session, b"contact", b"mine_offline")
    _go_online(session, store)

    with session.test_ctx as ctx:
        ctx.set_expected_responses([m.WardEntryRequest, m.WardLeafAck])
        res = ward.flush_queue(session, ward.store_provider(store))
    assert _opened(res)[2] == b"mine_offline"


@pytest.mark.models("core")
def test_ward_flush_needs_a_synced_session(session: Session):
    """With no trusted root there is nothing to derive against and nothing to prove the
    pulled leaf with. Refusing is the honest answer."""
    with pytest.raises(exceptions.TrezorFailure, match="sync"):
        ward.flush_queue(session, lambda _k: ward.Answer())


@pytest.mark.models("core")
def test_ward_a_change_stays_queued_until_the_wm_confirms_it(session: Session):
    """Handing the leaf to the host is not the change taking effect.

    A host that never publishes leaves the change queued and re-sendable -- fail-closed and
    recoverable, rather than a silent loss. This is the same boundary an online write commits
    at, and the reason adoption is where the flag comes off.
    """
    store = WardTrie()

    with session.test_ctx as ctx:
        ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
        ward.queue_set_entry(session, _APP, b"addr1", b"unconfirmed")

    _go_online(session, store)
    ward.flush_queue(session, ward.store_provider(store))
    # The host neither stores the leaf nor publishes the counter -- the response was lost, as
    # far as it is concerned. The next round therefore attests the OLD head, and the device
    # must conclude its change did not land rather than that it did.
    _confirm(session, store)

    rec = _offline_read(session.test_ctx.get_session(), b"addr1")
    assert "queued change" in rec.title
    assert rec.ack.pending is True
    assert "unconfirmed" in rec.squashed


@pytest.mark.models("core")
def test_ward_an_offered_change_settles_in_a_later_session(session: Session):
    """The claim that settles a flush outlives the session that filed it.

    A flush marks the record OFFERED and files a claim saying which change was handed over and
    at which counter; the adoption that follows settles the two against each other. That claim
    used to live in the SESSION CACHE, so it was lost on exactly the events recovery depends
    on -- the channel closing, the cache being evicted, the device losing power. A record left
    PENDING|OFFERED with no claim is then stranded: both `next_unsent` and `count_unsent` skip
    an offered record, so `remaining` reports zero, the host's flush loop exits, and nothing
    ever offers it again. Stored, never sent, and invisible as a problem.

    So the flush and the adoption are deliberately put in DIFFERENT sessions here. Every other
    flush test adopts in the same one, which is why none of them noticed.
    """
    store = WardTrie()

    with session.test_ctx as ctx:
        ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
        ward.queue_set_entry(session, _APP, b"addr1", b"landed_later")

    _go_online(session, store)
    res = ward.flush_queue(session, ward.store_provider(store))
    ward.apply(store, res)
    _publish(_wm_for(store), res, store)

    # A NEW SESSION adopts the head the change is in. It shares the device's flash and nothing
    # of the session that offered the change.
    later = session.test_ctx.get_session()
    _confirm(later, store)

    rec = _offline_read(session.test_ctx.get_session(), b"addr1")
    assert "offline copy" in rec.title
    assert rec.ack.pending is None or rec.ack.pending is False
    assert "landed_later" in rec.squashed


@pytest.mark.models("core")
@pytest.mark.setup_client(passphrase=True)
def test_ward_one_wallet_does_not_settle_anothers_queued_change(
    test_ctx: TrezorTestContext,
):
    """Reconciling one hidden wallet must not touch another wallet's queued records.

    THIS GUARDS AN INVARIANT THE CLAIM JOURNAL PUTS AT RISK RATHER THAN A BUG IT FIXED. While
    claims lived in the session cache, isolation came for free: each passphrase opens its own
    session, so one wallet's adoption simply could not see another's claims. The journal is
    flash and therefore GLOBAL, so the same isolation now has to be stated -- every claim
    carries the full 16-byte wallet_id and `reconcile_pending` filters on it.

    Two wallets share one record pool and one counter space, so without that filter a wallet
    that had advanced further would settle the other's offered change: PENDING cleared on a
    record whose change that wallet never published, whose value then survives as a supposed
    "offline copy" of something never written. Beta's counter is pushed past alpha's precisely
    so a counter comparison alone would say "landed".
    """
    alpha = test_ctx.get_session(passphrase="alpha")
    beta = test_ctx.get_session(passphrase="beta")

    store_a, store_b = WardTrie(), WardTrie()

    # Alpha offers a change and never learns whether it landed.
    with test_ctx as ctx:
        ctx.set_input_flow(InputFlowConfirmAllWarnings(alpha).get())
        ward.queue_set_entry(alpha, _APP, b"addr1", b"alphas_change")
    _go_online(alpha, store_a)
    ward.flush_queue(alpha, ward.store_provider(store_a))

    # Beta then advances its OWN head well past alpha's counter.
    for i in range(3):
        _seed(beta, store_b, b"b%d" % i, b"beta_value")
    assert store_b.counter > store_a.counter

    # Beta's adoption must leave alpha's record exactly as it was.
    _confirm(beta, store_b)

    rec = _offline_read(test_ctx.get_session(passphrase="alpha"), b"addr1")
    assert "queued change" in rec.title
    assert rec.ack.pending is True
    assert "alphas_change" in rec.squashed


@pytest.mark.models("core")
def test_ward_a_confirmed_change_becomes_an_offline_copy(session: Session):
    """Clearing the pending flag is a REWRITE, never a delete: the record stays on as the
    cached copy of the value that was just published."""
    store = WardTrie()

    with session.test_ctx as ctx:
        ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
        ward.queue_set_entry(session, _APP, b"addr1", b"landed")

    _go_online(session, store)
    res = ward.flush_queue(session, ward.store_provider(store))
    ward.apply(store, res)
    _publish(_wm_for(store), res, store)
    _confirm(session, store)

    rec = _offline_read(session.test_ctx.get_session(), b"addr1")
    assert "offline copy" in rec.title
    assert "landed" in rec.squashed


@pytest.mark.models("core")
def test_ward_delete_requires_a_connection(session: Session):
    """A queued delete cannot be made safe yet: `EMPTY_PART` is plaintext, so any host can
    construct a delete leaf for any entry_key, and uploading queued deletes would hand a host
    the power to delete anything. A write can wait in a queue; a delete cannot."""
    with pytest.raises(exceptions.TrezorFailure, match="connect"):
        ward.delete_entry(session, _APP, b"addr1", lambda _k: ward.Answer())


@pytest.mark.models("core")
def test_ward_a_signed_write_ends_freshness_until_the_next_sync(session: Session):
    """Once the device signs a write, the WM may accept it at any moment, and the device learns of
    it only from its next sync. So until then a read is unverified and dated by the last sync, and
    another write needs a sync first. The sync that adopts the write makes reads fresh again."""
    store = WardTrie()
    _seed(session, store, b"a", b"one")
    _go_online(session, store)
    synced_at = _T0 + store.counter

    res, _rec = _write(
        session,
        store,
        lambda p: ward.set_entry(session, _APP, b"a", b"two", p),
        "ward_set_entry",
    )

    # the same session, before any sync: the old head, flagged and dated
    _r, rec = _read(session, store, lambda p: ward.get_entry(session, _APP, b"a", p))
    assert "unverified entry" in rec.title
    assert "one" in rec.text and _signed_date_warning(synced_at) in rec.squashed
    with pytest.raises(exceptions.TrezorFailure, match="WardQueueSetEntry"):
        ward.set_entry(session, _APP, b"b", b"x", ward.store_provider(store))

    ward.apply(store, res)
    _confirm(session, store)
    _r, rec = _read(session, store, lambda p: ward.get_entry(session, _APP, b"a", p))
    assert "unverified entry" not in rec.title and "two" in rec.text


@pytest.mark.models("core")
def test_ward_set_entry_refuses_offline_and_names_the_queue_request(session: Session):
    """The online write no longer falls back to queueing, and the refusal says what to use.

    The fallback made ONE request mean two different things depending on state the host cannot
    see: sometimes a leaf came back, sometimes a receipt. A host could not tell from the request
    it sent whether its change had applied, which is the question the whole protocol exists to
    answer.
    """
    with pytest.raises(exceptions.TrezorFailure, match="WardQueueSetEntry"):
        ward.set_entry(session, _APP, b"addr1", b"v", lambda _k: ward.Answer())


@pytest.mark.models("core")
def test_ward_get_entry_refuses_offline_and_names_the_queue_request(session: Session):
    """Same for a read with NO stored head: nothing to prove against, so it refuses.

    A device that pulled first and used its own copy whenever the pull failed would let a
    hostile host force an old value onto the screen by answering badly on purpose: fail the
    proof, get the cache. The local read is a request the host has to ask for by name; with a
    stored head the read proves against it and warns instead (see
    `test_ward_get_entry_without_the_wm_proves_against_the_stored_head_and_warns`).
    """
    with pytest.raises(exceptions.TrezorFailure, match="WardQueueGetEntry"):
        ward.get_entry(session, _APP, b"addr1", lambda _k: ward.Answer())


@pytest.mark.models("core")
def test_ward_queue_delete_discards_a_queued_change(session: Session):
    """The queue delete removes a change that was never published -- and, without `local_copy`,
    nothing else. Calling that a deletion would suggest WARD ever had it, so the screen says
    DISCARD, and the ack says what went."""
    with session.test_ctx as ctx:
        ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
        ward.queue_set_entry(session, _APP, b"addr1", b"never_published")

    rec = _Recorded()
    with session.test_ctx as ctx:
        ctx.set_expected_responses(
            [m.ButtonRequest(name="ward_queue_delete_entry"), m.WardQueueDeleteAck]
        )
        ctx.set_input_flow(
            InputFlowConfirmAllWarnings(session, on_page=rec.on_page).get()
        )
        ack = ward.queue_delete_entry(session, _APP, b"addr1")

    assert ack.missing is None
    assert ack.removed == m.WardLocalRecord.QUEUED_CHANGE
    assert "discard queued change" in rec.title
    assert "never_published" in rec.squashed
    assert "never published" in rec.text.lower()

    # and it is really gone, which the local read is the only way to see
    after = _offline_read(session.test_ctx.get_session(), b"addr1")
    assert "not kept offline" in after.title
    assert after.ack.missing is True


@pytest.mark.models("core")
def test_ward_declining_a_discard_keeps_the_queued_change(session: Session):
    """The hold guards the erase: refused, the change is still queued and still publishable."""
    with session.test_ctx as ctx:
        ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
        ward.queue_set_entry(session, _APP, b"addr1", b"keep_me_queued")

    with session.test_ctx as ctx:
        ctx.set_expected_responses(
            [m.ButtonRequest(name="ward_queue_delete_entry"), m.Failure]
        )
        ctx.set_input_flow(reject_flow(session))
        with pytest.raises(exceptions.Cancelled):
            ward.queue_delete_entry(session, _APP, b"addr1")

    after = _offline_read(session.test_ctx.get_session(), b"addr1").ack
    assert after.pending is True
    assert after.value == b"keep_me_queued"


@pytest.mark.models("core")
def test_ward_queue_delete_of_nothing_is_reported_not_raised(session: Session):
    """ "Nothing was queued" is an ANSWER. A host reconciling its own view of the queue will ask
    about a change that has already been published, and a Failure would make that ordinary case
    look like a fault. No screen either: a hold that always means "nothing happened" is one that
    gets approved without being read -- the same reasoning as the idempotent delete."""
    store = WardTrie()
    _seed(
        session, store, b"addr1", b"v"
    )  # an entry WARD holds, of which nothing is kept here

    for identifier in (b"never_queued", b"addr1"):
        for local_copy in (False, True):
            with session.test_ctx as ctx:
                ctx.set_expected_responses([m.WardQueueDeleteAck])
                ack = ward.queue_delete_entry(
                    session, _APP, identifier, local_copy=local_copy
                )
            assert ack.missing is True
            assert ack.removed is None


@pytest.mark.models("core")
def test_ward_queue_delete_leaves_a_pinned_copy_without_local_copy(session: Session):
    """A host reconciling its queue names a path that holds a PINNED copy: that is not a queued
    change, so the answer is `missing`, with no screen and no erase -- a destructive question the
    user never asked for must not appear because a host tidied its own view."""
    store = WardTrie()
    _seed(session, store, b"addr1", b"pinned_value")
    _pin(session, store, b"addr1", "ward_pin_cached_entry")

    with session.test_ctx as ctx:
        ctx.set_expected_responses([m.WardQueueDeleteAck])
        ack = ward.queue_delete_entry(session, _APP, b"addr1")
    assert ack.missing is True
    assert ack.removed is None

    kept = _offline_read(session.test_ctx.get_session(), b"addr1")
    assert "offline copy" in kept.title
    assert "pinned_value" in kept.squashed


@pytest.mark.models("core")
def test_ward_queue_delete_leaves_a_settled_copy_without_local_copy(session: Session):
    """The case that made the flag necessary: a change queued, flushed, published and adopted is
    no longer queued -- its record stays on as an offline copy. A host that still lists it as
    queued and asks to discard it gets `missing`, silently; only `local_copy` removes the copy,
    under its own screen, and the ack says it was a copy."""
    store = WardTrie()
    with session.test_ctx as ctx:
        ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
        ward.queue_set_entry(session, _APP, b"addr1", b"settled")

    _go_online(session, store)
    res = ward.flush_queue(session, ward.store_provider(store))
    ward.apply(store, res)
    _publish(_wm_for(store), res, store)
    _confirm(session, store)

    with session.test_ctx as ctx:
        ctx.set_expected_responses([m.WardQueueDeleteAck])
        ack = ward.queue_delete_entry(session, _APP, b"addr1")
    assert ack.missing is True
    assert ack.removed is None

    rec = _Recorded()
    with session.test_ctx as ctx:
        ctx.set_expected_responses(
            [m.ButtonRequest(name="ward_erase_cached_entry"), m.WardQueueDeleteAck]
        )
        ctx.set_input_flow(
            InputFlowConfirmAllWarnings(session, on_page=rec.on_page).get()
        )
        ack = ward.queue_delete_entry(session, _APP, b"addr1", local_copy=True)
    assert ack.missing is None
    assert ack.removed == m.WardLocalRecord.LOCAL_COPY
    assert "remove offline copy" in rec.title
    assert "settled" in rec.squashed

    gone = _offline_read(session.test_ctx.get_session(), b"addr1")
    assert gone.ack.missing is True


@pytest.mark.models("core")
def test_ward_queue_delete_asks_its_own_question_for_a_pinned_copy(session: Session):
    """With `local_copy`: a pinned read and a queued write live in the same store and are NOT the
    same question.

    "Do not publish this change" and "stop keeping this value on the device" cannot share one
    confirmation, so a pinned copy gets its own screen -- and goes only once the user holds it.
    """
    store = WardTrie()
    _seed(session, store, b"addr1", b"pinned_value")
    _pin(session, store, b"addr1", "ward_pin_cached_entry")

    # cancelled: flash untouched
    with session.test_ctx as ctx:
        ctx.set_expected_responses(
            [m.ButtonRequest(name="ward_erase_cached_entry"), m.Failure]
        )
        ctx.set_input_flow(reject_flow(session))
        with pytest.raises(exceptions.Cancelled):
            ward.queue_delete_entry(session, _APP, b"addr1", local_copy=True)

    rec = _Recorded()
    with session.test_ctx as ctx:
        ctx.set_expected_responses(
            [m.ButtonRequest(name="ward_erase_cached_entry"), m.WardQueueDeleteAck]
        )
        ctx.set_input_flow(
            InputFlowConfirmAllWarnings(session, on_page=rec.on_page).get()
        )
        ack = ward.queue_delete_entry(session, _APP, b"addr1", local_copy=True)
    assert ack.missing is None
    assert ack.removed == m.WardLocalRecord.LOCAL_COPY
    assert "remove offline copy" in rec.title
    assert "pinned_value" in rec.squashed  # named what was being lost
    assert "only this device's copy" in rec.text.lower()

    fresh = session.test_ctx.get_session()
    assert "not kept offline" in _offline_read(fresh, b"addr1").title


@pytest.mark.models("core")
def test_ward_queue_delete_with_local_copy_still_discards_a_queued_change(
    session: Session,
):
    """`local_copy` widens what may go; a queued change still gets the DISCARD question."""
    with session.test_ctx as ctx:
        ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
        ward.queue_set_entry(session, _APP, b"addr1", b"never_published")

    with session.test_ctx as ctx:
        ctx.set_expected_responses(
            [m.ButtonRequest(name="ward_queue_delete_entry"), m.WardQueueDeleteAck]
        )
        ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
        ack = ward.queue_delete_entry(session, _APP, b"addr1", local_copy=True)
    assert ack.removed == m.WardLocalRecord.QUEUED_CHANGE


# --- backing the queue up ------------------------------------------------------------------


@pytest.mark.models("core")
def test_ward_a_queued_change_round_trips_through_a_backup(session: Session):
    """Export a queued change, lose it, put it back -- and the device can tell it is its own.

    A queued change lives in ONE device's flash. Without this, a wipe loses a change the user
    confirmed and nothing can bring it back; with it, the host holds a blob it cannot forge.
    """
    with session.test_ctx as ctx:
        ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
        ward.queue_set_entry(session, _APP, b"addr1", b"backed_up")

    backup = _offline_read(session.test_ctx.get_session(), b"addr1").ack
    assert backup.pending is True
    assert backup.value == b"backed_up"
    assert backup.app_id == _APP
    assert backup.identifier == b"addr1"
    assert len(backup.mac) == 32

    # lose it
    with session.test_ctx as ctx:
        ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
        lost = ward.queue_delete_entry(session, _APP, b"addr1")
    assert lost.removed == m.WardLocalRecord.QUEUED_CHANGE
    assert _offline_read(session.test_ctx.get_session(), b"addr1").ack.missing is True

    # and put it back from the backup alone
    rec = _Recorded()
    fresh = session.test_ctx.get_session()
    with fresh.test_ctx as ctx:
        ctx.set_expected_responses(
            [m.ButtonRequest(name="ward_queue_restore_entry"), m.Success]
        )
        ctx.set_input_flow(
            InputFlowConfirmAllWarnings(fresh, on_page=rec.on_page).get()
        )
        restored = ward.restore_queued_entry(fresh, backup)
    # the same message type as a fresh queue; the message tells the two apart
    assert restored.message == "WARD queued change restored"

    # Nothing is being replaced here -- the change was discarded first -- so the screen restores
    # rather than replaces. The replacing case is asserted separately below.
    assert "restore queued change" in rec.title
    assert "backed_up" in rec.squashed

    after = _offline_read(session.test_ctx.get_session(), b"addr1").ack
    assert after.pending is True
    assert after.value == b"backed_up"


@pytest.mark.models("core")
def test_ward_a_restored_change_still_publishes(session: Session):
    """The restore has to produce a record `flush_queue` can actually derive from, not just one
    that reads back. A backup that restores into something unpublishable would look correct on
    screen and lose the change at the only moment it matters."""
    store = WardTrie()

    with session.test_ctx as ctx:
        ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
        ward.queue_set_entry(session, _APP, b"addr1", b"from_backup")

    backup = _offline_read(session.test_ctx.get_session(), b"addr1").ack

    with session.test_ctx as ctx:
        ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
        ward.queue_delete_entry(session, _APP, b"addr1")
    with session.test_ctx as ctx:
        ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
        ward.restore_queued_entry(session, backup)

    _go_online(session, store)
    res = ward.flush_queue(session, ward.store_provider(store))
    assert res.remaining == 0
    value = _opened(res)[2]
    assert value == b"from_backup"


@pytest.mark.models("core")
@pytest.mark.parametrize(
    "corrupt",
    [
        pytest.param(lambda b: {"value": b.value + b"!"}, id="value"),
        pytest.param(lambda b: {"identifier": b"addr2"}, id="identifier"),
        pytest.param(lambda b: {"app_id": "OTHER"}, id="app_id"),
        pytest.param(lambda b: {"mac": bytes(32)}, id="mac"),
    ],
)
def test_ward_a_tampered_backup_is_refused_before_any_screen(session: Session, corrupt):
    """EVERY field the device would write back is inside the MAC.

    A blob travelling in the clear is a blob a host can edit, so a MAC over the path alone would
    authenticate a path while leaving the value free -- protection that looks like protection. Note
    the path and the key space are not editable at all: the device derives both and MACs what it
    derived, so an app_id or identifier edit changes the derived path and fails on that. The
    refusal happens BEFORE the confirmation, which `set_expected_responses` asserts by expecting no
    `ward_queue_entry` ButtonRequest: a screen for material that failed to authenticate teaches the
    user that the screen means nothing.
    """
    with session.test_ctx as ctx:
        ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
        ward.queue_set_entry(session, _APP, b"addr1", b"authentic")

    backup = _offline_read(session.test_ctx.get_session(), b"addr1").ack
    edited = {
        "app_id": backup.app_id,
        "identifier": backup.identifier,
        "value": backup.value,
        "mac": backup.mac,
    }
    edited.update(corrupt(backup))

    fresh = session.test_ctx.get_session()
    with fresh.test_ctx as ctx:
        ctx.set_expected_responses([m.Failure])
        with pytest.raises(exceptions.TrezorFailure, match="authenticated"):
            ward.queue_set_entry(
                fresh,
                edited["app_id"],
                edited["identifier"],
                edited["value"],
                mac=edited["mac"],
            )


@pytest.mark.models("core")
def test_ward_a_pinned_copy_exports_no_intent_mac(session: Session):
    """A pinned read is not an intent: WARD already holds that value and there is nothing to
    re-queue. Returning a MAC for one would invite a restore that means nothing, so the fields come
    back for the host's records and the MAC does not."""
    store = WardTrie()
    _seed(session, store, b"addr1", b"pinned_value")
    _pin(session, store, b"addr1", "ward_pin_cached_entry")

    backup = _offline_read(session.test_ctx.get_session(), b"addr1").ack
    assert backup.pending is None
    assert backup.value == b"pinned_value"
    assert backup.mac is None

    with pytest.raises(ValueError, match="no intent MAC"):
        ward.restore_queued_entry(session, backup)


@pytest.mark.models("core")
def test_ward_restoring_over_a_pending_change_names_both(session: Session):
    """A restore lands on a path that may already hold a later change, and the screen has to say so.

    The record on the device is what the user did LAST; the backup is older material by definition.
    Replacing one with the other silently is the failure the online write and the fresh queue write
    both design against -- both name what they replace -- and this is the path where it matters most,
    because the value arrives from a host rather than from the user.

    Note what the screen does NOT claim: which of the two is newer. No record stores a counter or a
    time, so it labels them by provenance and leaves the decision where it belongs.
    """
    with session.test_ctx as ctx:
        ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
        ward.queue_set_entry(session, _APP, b"addr1", b"OLD_from_backup")

    backup = _offline_read(session.test_ctx.get_session(), b"addr1").ack

    # the user makes a later change at the same path
    with session.test_ctx as ctx:
        ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
        ward.queue_set_entry(session, _APP, b"addr1", b"NEW_on_device")

    rec = _Recorded()
    fresh = session.test_ctx.get_session()
    with fresh.test_ctx as ctx:
        ctx.set_expected_responses(
            [m.ButtonRequest(name="ward_queue_restore_entry"), m.Success]
        )
        ctx.set_input_flow(
            InputFlowConfirmAllWarnings(fresh, on_page=rec.on_page).get()
        )
        ward.restore_queued_entry(fresh, backup)

    assert "replace pending change" in rec.title
    # BOTH values, told apart by where they came from
    assert "existing pending change" in rec.text.lower()
    assert "NEW_on_device" in rec.squashed
    assert "restored pending change" in rec.text.lower()
    assert "OLD_from_backup" in rec.squashed

    # and the backup is what is queued afterwards
    after = _offline_read(session.test_ctx.get_session(), b"addr1").ack
    assert after.value == b"OLD_from_backup"


@pytest.mark.models("core")
def test_ward_restoring_over_a_pinned_copy_says_which_it_is(session: Session):
    """A pinned copy is not a pending change, and the screen must not call it one.

    The two lead to different conclusions about what is being lost: a pinned copy is a value WARD
    already holds, so replacing it costs a local read; a pending change is one nobody has published,
    so replacing it costs the change itself.
    """
    store = WardTrie()

    with session.test_ctx as ctx:
        ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
        ward.queue_set_entry(session, _APP, b"addr1", b"queued_then_backed_up")
    backup = _offline_read(session.test_ctx.get_session(), b"addr1").ack

    # replace what the device holds with a PINNED copy of a real entry at the same path
    with session.test_ctx as ctx:
        ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
        ward.queue_delete_entry(session, _APP, b"addr1")
    _seed(session, store, b"addr1", b"pinned_value")
    _pin(session, store, b"addr1", "ward_pin_cached_entry")

    rec = _Recorded()
    fresh = session.test_ctx.get_session()
    with fresh.test_ctx as ctx:
        ctx.set_input_flow(
            InputFlowConfirmAllWarnings(fresh, on_page=rec.on_page).get()
        )
        ward.restore_queued_entry(fresh, backup)

    assert "replace offline copy" in rec.title
    assert "existing offline copy" in rec.text.lower()
    assert "pinned_value" in rec.squashed


@pytest.mark.models("core")
def test_ward_queueing_a_longer_value_over_a_shorter_one(session: Session):
    """The same (app_id, identifier) again, with a value that no longer fits where the old one did.

    Worth its own test because the record is VARIABLE LENGTH and keyed by identity: the replacement
    reuses the slot, so a longer value means norcow rewriting the entry rather than patching it in
    place, and the byte budget sees the difference rather than the whole record. Values were address
    labels when this store was written; a wallet policy is an order of magnitude bigger, which is the
    case that never used to be exercised.

    The screen still has to name what is being replaced -- being longer is not a reason to skip that.
    """
    short = b"label"
    # policy-shaped: a descriptor template plus a few keys, well under MAX_VALUE_LEN but far past
    # what a label ever was
    long = (
        b"wsh(sortedmulti(3,"
        + b",".join(
            b"[abcd1234/48h/0h/0h/2h]xpub" + bytes(str(i), "ascii") * 60
            for i in range(5)
        )
        + b"/**))"
    )
    assert 400 < len(long) < 1024  # a real 3-of-5, and inside MAX_VALUE_LEN

    with session.test_ctx as ctx:
        ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
        ward.queue_set_entry(session, _APP, b"addr1", short)

    rec = _Recorded()
    with session.test_ctx as ctx:
        ctx.set_expected_responses(
            [m.ButtonRequest(name="ward_queue_entry"), m.Success]
        )
        ctx.set_input_flow(
            InputFlowConfirmAllWarnings(session, on_page=rec.on_page).get()
        )
        ward.queue_set_entry(session, _APP, b"addr1", long)

    # an update, and it says what it replaces
    assert "queue update" in rec.title
    assert short.decode() in rec.squashed

    # ...and the longer value is what the device holds now, whole
    after = _offline_read(session.test_ctx.get_session(), b"addr1").ack
    assert after.pending is True
    assert after.value == long

    # the slot was REUSED, not added to: a second entry still fits, which it would not if the
    # replacement had consumed a fresh slot's worth of budget on every write
    with session.test_ctx as ctx:
        ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
        ward.queue_set_entry(session, _APP, b"addr2", long)
    assert _offline_read(session.test_ctx.get_session(), b"addr2").ack.value == long

    # and the first one is untouched by the second
    assert _offline_read(session.test_ctx.get_session(), b"addr1").ack.value == long


@pytest.mark.models("core")
def test_ward_a_value_past_the_cap_is_refused_and_the_old_one_survives(
    session: Session,
):
    """The other end of the same path: a value too long to store at all.

    A refusal has to leave the record it would have replaced exactly as it was. Failing AFTER
    clobbering the old value would be the worst outcome available here -- the user would have neither
    the change they asked for nor the one they had.
    """
    with session.test_ctx as ctx:
        ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
        ward.queue_set_entry(session, _APP, b"addr1", b"keep_me")

    # MAX_VALUE_LEN is 1024; this is one past it, so it is rejected before any screen is shown
    with session.test_ctx as ctx:
        ctx.set_expected_responses([m.Failure])
        with pytest.raises(exceptions.TrezorFailure, match="too large"):
            ward.queue_set_entry(session, _APP, b"addr1", b"x" * 1025)

    assert (
        _offline_read(session.test_ctx.get_session(), b"addr1").ack.value == b"keep_me"
    )


@pytest.mark.models("core")
def test_ward_replacing_an_entry_keeps_its_place_in_the_queue(session: Session):
    """add(1), add(2a), add(3), get(2a), add(2b) with 2b LONGER, set(2a) from the backup.

    WHAT THE SEQUENCE IS ABOUT. A record is variable length, so 2b cannot be patched over 2a -- on
    the blockwise models `flash_area_write_bytes` only succeeds when the new bytes are IDENTICAL, and
    on the bitwise ones only when every bit goes 1->0 -- so each rewrite appends a fresh norcow entry
    and marks the old one deleted. That is the layer below us reorganising itself, and the assertion
    here is that NONE of it reaches the queue: a record is addressed by its logical slot, so 2 keeps
    its place between 1 and 3 through both rewrites.

    The order is observable where it matters -- `flush_queue` publishes `next_unsent`, which walks
    slots in order -- so this checks the ORDER CHANGES ARE PUBLISHED IN, not just what is stored.
    """
    store = WardTrie()

    for ident, value in (
        (b"addr1", b"one"),
        (b"addr2", b"two_a"),
        (b"addr3", b"three"),
    ):
        with session.test_ctx as ctx:
            ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
            ward.queue_set_entry(session, _APP, ident, value)

    # get(2a): the backup is taken while 2a is still what the device holds
    backup = _offline_read(session.test_ctx.get_session(), b"addr2").ack
    assert backup.value == b"two_a"

    # add(2b): longer than 2a, so nothing can be written over it in place
    two_b = b"two_b" + b"x" * 400
    with session.test_ctx as ctx:
        ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
        ward.queue_set_entry(session, _APP, b"addr2", two_b)
    assert _offline_read(session.test_ctx.get_session(), b"addr2").ack.value == two_b

    # set(2a): the backup goes back, shorter again -- and again not in place
    with session.test_ctx as ctx:
        ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
        ward.restore_queued_entry(session, backup)
    assert _offline_read(session.test_ctx.get_session(), b"addr2").ack.value == b"two_a"

    # the neighbours never moved and never changed
    assert _offline_read(session.test_ctx.get_session(), b"addr1").ack.value == b"one"
    assert _offline_read(session.test_ctx.get_session(), b"addr3").ack.value == b"three"

    # ORDERING: publication order is slot order, and slot order is insertion order. Two rewrites of
    # the middle record did not push it behind the one added after it.
    _go_online(session, store)
    published = []
    remaining = []
    for _ in range(3):
        res = ward.flush_queue(session, ward.store_provider(store))
        published.append(res.entry_key)
        remaining.append(res.remaining)
        # as a host does: store it, have it confirmed, and sync before the next one
        ward.apply(store, res)
        _confirm(session, store)

    assert published == [
        expected_entry_key(_K_PATH, _APP, ident)
        for ident in (b"addr1", b"addr2", b"addr3")
    ]
    assert remaining == [2, 1, 0]


# --- the compact record form ---------------------------------------------------------------


@pytest.mark.models("core")
def test_ward_a_compact_record_reads_and_backs_up_like_any_other(session: Session):
    """`compact` keeps a HASH of the identity instead of the identity, and nothing above notices.

    Every request that touches a record already names the entry, so the device hashes what the caller
    named and finds the record by that. The screens still say which domain and key they are about --
    they read them from the REQUEST, which is where the full path gets them too -- and a backup still
    carries the identity, echoed from the request after the hash has agreed.
    """
    with session.test_ctx as ctx:
        ctx.set_expected_responses(
            [m.ButtonRequest(name="ward_queue_entry"), m.Success]
        )
        ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
        ward.queue_set_entry(session, _APP, b"addr1", b"compact_value", compact=True)

    rec = _offline_read(session.test_ctx.get_session(), b"addr1")
    assert "compact_value" in rec.squashed
    assert _APP.lower() in rec.text.lower()  # the domain, from the request
    ack = rec.ack
    assert ack.pending is True
    assert ack.app_id == _APP
    assert ack.identifier == b"addr1"
    assert ack.value == b"compact_value"
    assert len(ack.mac) == 32

    # a DIFFERENT identity hashes elsewhere and finds nothing
    other = _offline_read(session.test_ctx.get_session(), b"addr2")
    assert other.ack.missing is True

    # the backup restores like any other, and may go back compact
    fresh = session.test_ctx.get_session()
    with fresh.test_ctx as ctx:
        ctx.set_input_flow(InputFlowConfirmAllWarnings(fresh).get())
        ward.queue_delete_entry(fresh, _APP, b"addr1")
    with fresh.test_ctx as ctx:
        ctx.set_input_flow(InputFlowConfirmAllWarnings(fresh).get())
        ward.restore_queued_entry(fresh, ack, compact=True)

    assert (
        _offline_read(session.test_ctx.get_session(), b"addr1").ack.value
        == b"compact_value"
    )


@pytest.mark.models("core")
def test_ward_a_compact_record_is_published_when_it_is_named(session: Session):
    """A compact record cannot be published by "take the next one" -- and it says so.

    The device holds a hash, and a hash does not become a keyed path -- nor can it say whose record it
    is, so an unnamed flush cannot even see it. A named one works, which is the whole contract of the
    compact form: the holder of the backup is the one who knows such a change is outstanding.
    """
    store = WardTrie()

    with session.test_ctx as ctx:
        ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
        ward.queue_set_entry(session, _APP, b"addr1", b"needs_a_name", compact=True)

    _go_online(session, store)

    # UNNAMED, THERE IS NOTHING TO PUBLISH. A compact record is not enumerable -- that is the seven
    # bytes it saves -- so the queue looks empty to a flush that was not told which entry to take.
    empty = ward.flush_queue(session, ward.store_provider(store))
    assert empty.remaining == 0
    assert empty.entry_key == b""

    res = ward.flush_queue(
        session, ward.store_provider(store), app_id=_APP, identifier=b"addr1"
    )
    assert res.remaining == 0
    assert res.entry_key == expected_entry_key(_K_PATH, _APP, b"addr1")
    value = _opened(res)[2]
    assert value == b"needs_a_name"


@pytest.mark.models("core")
def test_ward_naming_an_entry_publishes_that_one_not_the_first(session: Session):
    """The named flush is not only for compact records: it picks the entry, whatever form it is in.

    Worth pinning because the unnamed path publishes in slot order, and a host with several queued
    changes and one backup in hand needs to be able to say which.
    """
    store = WardTrie()

    for ident, value in ((b"addr1", b"first"), (b"addr2", b"second")):
        with session.test_ctx as ctx:
            ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
            ward.queue_set_entry(session, _APP, ident, value)

    _go_online(session, store)

    res = ward.flush_queue(
        session, ward.store_provider(store), app_id=_APP, identifier=b"addr2"
    )
    assert res.entry_key == expected_entry_key(_K_PATH, _APP, b"addr2")
    # the other one is still waiting, and is what an unnamed flush takes
    assert res.remaining == 1
    ward.apply(store, res)
    _confirm(session, store)
    res = ward.flush_queue(session, ward.store_provider(store))
    assert res.entry_key == expected_entry_key(_K_PATH, _APP, b"addr1")
    assert res.remaining == 0


@pytest.mark.models("core")
def test_ward_both_record_forms_share_one_store(session: Session):
    """A full and a compact record of different entries, side by side.

    Both are found by identity, both are counted as pending, and neither shadows the other -- the
    lookup asks for both names at once, so which form an entry happens to be in never has to be known
    by anything above the store.
    """
    store = WardTrie()

    with session.test_ctx as ctx:
        ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
        ward.queue_set_entry(session, _APP, b"addr1", b"stored_full")
    with session.test_ctx as ctx:
        ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
        ward.queue_set_entry(session, _APP, b"addr2", b"stored_compact", compact=True)

    assert (
        _offline_read(session.test_ctx.get_session(), b"addr1").ack.value
        == b"stored_full"
    )
    assert (
        _offline_read(session.test_ctx.get_session(), b"addr2").ack.value
        == b"stored_compact"
    )

    # `remaining` counts what can be published UNPROMPTED, so the compact one is not in it: only its
    # holder knows it is there, and only a named flush can hand it over.
    _go_online(session, store)
    res = ward.flush_queue(session, ward.store_provider(store))
    assert res.entry_key == expected_entry_key(_K_PATH, _APP, b"addr1")
    assert res.remaining == 0
    ward.apply(store, res)
    _confirm(session, store)

    res = ward.flush_queue(
        session, ward.store_provider(store), app_id=_APP, identifier=b"addr2"
    )
    assert res.entry_key == expected_entry_key(_K_PATH, _APP, b"addr2")


@pytest.mark.models("core")
def test_ward_rewriting_an_entry_compactly_replaces_it(session: Session):
    """Changing form must take over the slot, not leave the old form behind.

    Two records for one entry under two names would both be findable, and which one a read returned
    would depend on slot order -- so a value the user replaced could come back later.
    """
    with session.test_ctx as ctx:
        ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
        ward.queue_set_entry(session, _APP, b"addr1", b"was_full")

    with session.test_ctx as ctx:
        ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
        ward.queue_set_entry(session, _APP, b"addr1", b"now_compact", compact=True)

    assert (
        _offline_read(session.test_ctx.get_session(), b"addr1").ack.value
        == b"now_compact"
    )

    # ...and back to the full form, still one record
    with session.test_ctx as ctx:
        ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
        ward.queue_set_entry(session, _APP, b"addr1", b"full_again")
    assert (
        _offline_read(session.test_ctx.get_session(), b"addr1").ack.value
        == b"full_again"
    )

    # one slot used: nineteen more entries still fit
    for i in range(19):
        with session.test_ctx as ctx:
            ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
            ward.queue_set_entry(session, _APP, b"fill%d" % i, b"v", compact=True)
    assert (
        _offline_read(session.test_ctx.get_session(), b"addr1").ack.value
        == b"full_again"
    )


@pytest.mark.models("core")
def test_ward_a_named_flush_may_hand_over_the_same_change_twice(session: Session):
    """A change handed over that never landed is handed over again after the next sync.

    Signing a change ends the session's freshness, so every further flush starts with a sync. That
    sync finds the change not landed and offers it again, so a named flush gets it again, and so does
    the unnamed loop. Refusing to re-offer would strand it; a re-send costs a round trip.
    """
    store = WardTrie()

    with session.test_ctx as ctx:
        ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
        ward.queue_set_entry(session, _APP, b"addr1", b"offered_twice")

    _go_online(session, store)

    first = ward.flush_queue(
        session, ward.store_provider(store), app_id=_APP, identifier=b"addr1"
    )
    _go_online(session, store)  # it never landed
    again = ward.flush_queue(
        session, ward.store_provider(store), app_id=_APP, identifier=b"addr1"
    )

    assert first.entry_key == again.entry_key
    value = _opened(again)[2]
    assert value == b"offered_twice"

    # ...and the unnamed loop offers it again too
    _go_online(session, store)
    unnamed = ward.flush_queue(session, ward.store_provider(store))
    assert unnamed.entry_key == first.entry_key and unnamed.remaining == 0


# --- a WM register that goes back ------------------------------------------------------------
#
# Without a head nonce the device cannot tell a restored register from one that never moved: the
# WM attests a `(counter, root)` step and nothing else. What it still has is the counter floor,
# which refuses any head below its own. See docs/ward/gaps.md.


@pytest.mark.models("core")
def test_ward_takes_a_wm_restored_onto_its_own_head(session: Session):
    """A RESTORE ONTO THE DEVICE'S OWN HEAD is invisible to it, and harmless: the attested step is
    the one it already holds, so it adopts nothing new."""
    store = WardTrie()
    _seed(session, store, b"addr1", b"v")
    wm = _wm_for(store)
    _attest(session, wm, store)

    counter, root = store.counter, store.root()
    wm.restore_backup(
        _WARD_ID,
        counter,
        root,
        _T0 + counter,
        *_step_into(store, counter, root),
    )
    assert wm.head(_WARD_ID)[:2] == (counter, root)

    ack = _sync_challenge(session, wm)
    fc, fr, tc, tr, ts, sig = wm.open_session(ack.ward_id, ack.nonce, ack.session_proof)
    # the attested head IS the device's: no link is asked for
    with session.test_ctx as ctx:
        ctx.set_expected_responses([m.WardAdoptAck])
        adopted = ward.verify_chain(session, (fc, fr, tc, tr, ts, sig), _serves([]))
    assert (adopted.counter, adopted.new_root, adopted.wm_behind) == (
        counter,
        root,
        None,
    )
    assert ward.sync(session).counter == counter


@pytest.mark.models("core")
def test_ward_refuses_a_wm_restored_below_its_head(session: Session):
    """A RESTORE BELOW THE DEVICE'S HEAD is caught by the counter floor, not by any nonce: the
    WM's genuine attestation of its restored head names a counter this device has passed, so the
    ack says `wm_behind` and nothing is adopted."""
    store = WardTrie()
    _seed(session, store, b"a", b"one")
    wm = _wm_for(store)
    _attest(session, wm, store)
    base = store.counter, store.root()
    _seed(session, store, b"b", b"two")
    _attest(session, wm, store)

    wm.restore_backup(_WARD_ID, *base, _T0 + base[0], *_step_into(store, *base))
    ack = _sync_challenge(session, wm)
    fc, fr, tc, tr, ts, sig = wm.open_session(ack.ward_id, ack.nonce, ack.session_proof)
    assert tc < store.counter
    _held_at_floor(
        session,
        ward.verify_chain(session, (fc, fr, tc, tr, ts, sig), _serves([])),
        store.counter,
    )


@pytest.mark.models("core")
def test_ward_takes_an_unmoved_head(session: Session):
    """Re-confirming the same head is an ordinary, frequent thing: a host that syncs twice
    without writing gets the same attestation content back."""
    store = WardTrie()
    _seed(session, store, b"addr1", b"v")
    wm = _wm_for(store)
    _attest(session, wm, store)
    _attest(session, wm, store)  # again, nothing moved
    assert ward.sync(session).counter == store.counter


@pytest.mark.models("core")
def test_ward_enrolment_then_a_write(session: Session):
    """The connect-mode enrolment flow end to end, on a WM that has never seen this wallet.

    `WardSyncAck` carries the device's `head_init_sig`; the WM verifies it and attests genesis.
    Only then is the device online and able to authorise a write -- which is why enrolment cannot
    be folded into the first write.
    """
    store = WardTrie()
    wm = _wm_for(store)

    ack = _sync_challenge(session, wm)
    assert ack.head_init_sig is not None
    assert ack.counter == 0

    fc, fr, tc, tr, ts, sig = wm.attest_head(
        ack.ward_id, ack.nonce, 0, None, ack.head_init_sig
    )
    wm.open_session(ack.ward_id, ack.nonce, ack.session_proof)
    # GENESIS ATTESTS ITSELF
    assert (fc, tc) == (0, 0)

    adopted = ward.verify_chain(session, (fc, fr, tc, tr, ts, sig), _serves([]))
    # genesis: counter 0, the empty tree (no root on the wire), nothing else
    assert adopted == m.WardAdoptAck(counter=0, reverts_crossed=0)

    # and the device can now write
    res, _rec = _write(
        session,
        store,
        lambda p: ward.set_entry(session, _APP, b"addr1", b"v", p),
        "ward_set_entry",
    )
    ward.apply(store, res)
    wm.advance(
        ack.ward_id,
        *_step_into(store, res.counter, store.root()),
        res.counter,
        store.root(),
        res.wm_sig,
        _T0 + res.counter,
    )
    assert wm.head(ack.ward_id)[:2] == (res.counter, store.root())


@pytest.mark.models("core")
def test_ward_demotion_consent_does_not_survive_an_unrelated_adoption(session: Session):
    """CONSENT IS FOR A DESCENT FROM A PARTICULAR HEAD, not for a destination in the abstract.

    The hold screen counts what is being discarded from the device's own head -- "currently at
    #N, restoring at #M, discarding K changes" -- so approving it answers a question about K.
    Let the device move on to #N+j while the authorisation sits unspent and the very same
    endpoints mean discarding K+j changes; re-using the consent there would be answering a
    question nobody was asked.

    WHAT REACHES IT. The exemption is what lets an approved demotion past the anti-rollback
    floor, so it is the floor that has to stop being waived once the device has moved. This is
    the device's own half of the rule, asserted where it lives.

    Two mechanisms back it: `adopt` spends a pending authorisation on every adoption, and the
    record pins the head it was approved at. The first is the rule; the second is what keeps it
    if a future head-moving path ever forgets.
    """
    store = WardTrie()
    key_a = _seed(session, store, b"a", b"one")
    _seed(session, store, b"z", b"two")
    wm = _wm_for(store)
    _attest(session, wm, store)
    wm_counter, wm_root = store.counter, store.root()

    # The user approves coming back to a tree the host can still serve.
    serviceable = _subset(store, [key_a])
    ack, _rec = _rollback(session, wm, store, serviceable.root(), recovered_counter=1)
    assert ack.counter == wm_counter + 1

    # THE HOST NEVER PUBLISHES IT. Instead it carries the device forward with ordinary writes,
    # which is entirely unprivileged. Two of them, so the approved destination ends up strictly
    # below the floor and it is the floor -- not the walk -- being tested.
    # Signing the demotion ended the session's freshness, so the host syncs first.
    _attest(session, wm, store)
    for name, value in ((b"b", b"two"), (b"c", b"three")):
        res, _rec = _write(
            session,
            store,
            lambda p, n=name, v=value: ward.set_entry(session, _APP, n, v, p),
            "ward_set_entry",
        )
        ward.apply(store, res)
        _publish(wm, res, store)
        _attest(session, wm, store)
    assert store.counter > ack.counter

    # NOW the approved transition is offered, attested by the genuine WM. Its endpoints are
    # exactly the ones the user held to confirm; the head they confirmed FROM is two adoptions
    # in the past, so the exemption is gone and the floor refuses it. A fresh hold is the only
    # way down.
    ack_sync = ward.sync(session)
    sig = wm.sign(
        ack_sync.ward_id,
        ack_sync.nonce,
        wm_counter,
        wm_root,
        ack.counter,
        ack.new_root,
        _T0 + ack.counter,
    )
    _held_at_floor(
        session,
        ward.verify_chain(
            session,
            (wm_counter, wm_root, ack.counter, ack.new_root, _T0 + ack.counter, sig),
            _serves([]),
        ),
        store.counter,
    )


@pytest.mark.models("core")
def test_ward_a_demotion_from_a_regressed_wm_records_the_wm_predecessor(
    session: Session,
):
    """The recorded link must name the head the REVERT was minted over, not the store's.

    A demotion is authorised against the WM's head, because that is what the WM
    checks the predecessor against. Normally the two agree -- a device only ever adopts what the WM
    attested -- so a host that read the predecessor off its own store was right by accident.
    When the WM's register has regressed they differ, and reading the store then writes a row
    whose `from` end the `auth_commit` does not cover: authentic bytes describing a transition
    that never happened.

    NOT REPAIRABLE AFTERWARDS. Fixing such a row means re-minting the MAC, which needs K_auth,
    which the host does not have. It is a permanently unwalkable step in the history, so it has
    to be recorded correctly the first time.

    Asserted by FOLDING IT: the device is made to verify the chain across the demotion, which is
    the thing a wrong predecessor makes impossible.
    """
    store = WardTrie()
    key_a = _seed(session, store, b"a", b"one")
    wm = _wm_for(store)
    _attest(session, wm, store)
    wm_counter, wm_root = store.counter, store.root()

    # the device runs ahead of where the WM's register will come back to
    res, _rec = _write(
        session,
        store,
        lambda p: ward.set_entry(session, _APP, b"b", b"two", p),
        "ward_set_entry",
    )
    ward.apply(store, res)
    _publish(wm, res, store)
    _attest(session, wm, store)
    assert store.counter > wm_counter

    serviceable = _subset(store, [key_a])
    ack, _rec = _rollback(
        session,
        wm,
        store,
        serviceable.root(),
        recovered_counter=wm_counter,
        wm_counter=wm_counter,
        wm_root=wm_root,
    )

    link = _publish_demotion(wm, store, ack, wm_counter, wm_root)

    # THE ROW NAMES THE WM'S HEAD. Reading it off the store would have named the device's, two
    # counters ahead, and the MAC covers neither that counter nor that root.
    assert link[0] == wm_counter
    assert link[1] == wm_root
    assert link[5] == "revert"

    # ...and the device folds it, which is what an unverifiable predecessor would prevent.
    _adopt_demotion(session, wm, store, ack, link)
    assert ward.sync(session).counter == ack.counter
