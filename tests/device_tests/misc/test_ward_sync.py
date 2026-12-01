"""WARD's sync round with a WARD Manager: the device mints a nonce, the WM attests the step into
its head over that nonce, and the device checks the signature before anything else may use it.
It adopts the attested head only once a walk back from it, along links a device of this wallet
authorised, lands on the head it holds.

The WM is `MockWM`, signing with the debug key the firmware accepts on debug builds; the host's
tree is a local `WardTrie`.
"""

from __future__ import annotations

import pytest

from trezorlib import exceptions, ward
from trezorlib.debuglink import DebugSession as Session
from trezorlib.ward_trie import WardTrie

from ...ward_keys import EMPTY_ROOT, TAG_WM_HEAD, verify_head_init_sig, verify_wm_sig
from ...ward_wm import MockWM
from .test_ward_entries import APP, _get, _run

pytestmark = [pytest.mark.models("core"), pytest.mark.altcoin, pytest.mark.ward]


def _ward_id(session: Session) -> bytes:
    return ward.sync(session).ward_id


def _attestation(session: Session, wm: MockWM) -> tuple:
    """Open a round and have the WM answer it: enrolment at genesis, a session otherwise."""
    ward_id = _ward_id(session)
    if wm.head(ward_id) is None:
        ack = ward.sync(session)
        return wm.attest_head(
            ward_id, ack.nonce, ack.counter, ack.root, ack.head_init_sig
        )
    ack = ward.sync(session, wm.challenge(ward_id))
    return wm.open_session(ward_id, ack.nonce, ack.session_proof)


def _ingest(session: Session, attestation: tuple):
    fc, fr, tc, tr, timestamp, signature = attestation
    return ward.ingest_attestation(session, fc, fr, tc, tr, signature, timestamp)


def test_ward_each_round_has_a_fresh_nonce(session: Session) -> None:
    """The nonce is the device's, minted per round, so a signed answer cannot be stockpiled."""
    first, second = ward.sync(session), ward.sync(session)
    assert len(first.nonce) == len(second.nonce) == 32
    assert first.nonce != second.nonce


def test_ward_genesis_is_enrolled_by_the_device(session: Session) -> None:
    """At counter 0 the device signs its opening head, the one head a WM may learn from it."""
    ack = ward.sync(session)
    assert ack.counter == 0
    assert verify_head_init_sig(ack.ward_id, 0, ack.root, ack.head_init_sig)

    wm = MockWM()
    assert _ingest(session, _attestation(session, wm)).counter == 0


def test_ward_a_session_is_opened_by_proving_the_wallet(session: Session) -> None:
    """Once enrolled, the WM opens a session only for a device answering its challenge."""
    wm = MockWM()
    _ingest(session, _attestation(session, wm))
    ward_id = _ward_id(session)
    ack = ward.sync(session, wm.challenge(ward_id))
    wm.open_session(ward_id, ack.nonce, ack.session_proof)
    assert wm.session(ward_id) == ack.nonce


def test_ward_refuses_another_signer(session: Session) -> None:
    wm = MockWM()
    ward_id = _ward_id(session)
    ack = ward.sync(session)
    wm.attest_head(ward_id, ack.nonce, ack.counter, ack.root, ack.head_init_sig)
    forger = MockWM(seed=b"\x42" * 32)
    fc, fr, tc, tr = wm.step(ward_id)
    signature = forger.sign(ward_id, ack.nonce, fc, fr, tc, tr, 0)
    with pytest.raises(exceptions.TrezorFailure, match="verification failed"):
        ward.ingest_attestation(session, fc, fr, tc, tr, signature, 0)


def test_ward_refuses_an_answer_to_an_earlier_round(session: Session) -> None:
    """Only the latest nonce may be answered: a new round discards the one before."""
    wm = MockWM()
    stale = _attestation(session, wm)
    ward.sync(session)
    with pytest.raises(exceptions.TrezorFailure, match="verification failed"):
        _ingest(session, stale)


def test_ward_refuses_a_wm_head_below_its_own(session: Session) -> None:
    """The stored counter is the floor: a WM whose register went back attests a head the
    device has already passed, and the round stays unattested."""
    store, wm = WardTrie(), MockWM()
    _online(session, wm, store)
    _publish(session, wm, _write(session, store, b"addr1", b"one"), store, 100)
    assert _adopt(session, wm, store).counter == 1

    wm.force_head(_ward_id(session), 0, EMPTY_ROOT, 0)
    with pytest.raises(exceptions.TrezorFailure, match="below this device's"):
        _ingest(session, _attestation(session, wm))


@pytest.mark.ward_wm("without")
def test_ward_without_a_manager_a_sync_opens_no_round(session: Session) -> None:
    """The MVP's sync is only the lookup; every WM route then has no round to stand on."""
    ack = ward.sync(session)
    assert ack.nonce is None and ack.head_init_sig is None
    with pytest.raises(exceptions.TrezorFailure, match="no sync round"):
        ward.ingest_attestation(session, 0, None, 0, None, bytes(64), 0)


def _adopt(session: Session, wm: MockWM, store: WardTrie):
    _ingest(session, _attestation(session, wm))
    return ward.verify_chain(session, store.links_ending_at)


def _online(session: Session, wm: MockWM, store: WardTrie) -> None:
    """Adopt the WM's head in a session the WM has opened, enrolling first at genesis: writes
    are signed for that session."""
    _adopt(session, wm, store)
    if wm.session(_ward_id(session)) is None:
        _adopt(session, wm, store)


def _write(
    session: Session, store: WardTrie, identifier: bytes, value: bytes
) -> ward.WardResult:
    result, _shown = _run(
        session,
        lambda: ward.set_entry(
            session, APP, identifier, value, ward.store_provider(store)
        ),
    )
    ward.apply(store, result)
    return result


def _publish(
    session: Session, wm: MockWM, result: ward.WardResult, store: WardTrie, now: int
) -> None:
    """Hand the WM the step the write made, with the device's signature for it."""
    fc, fr, tc, tr = store.links[-1][:4]
    wm.advance(_ward_id(session), fc, fr, tc, tr, result.wm_sig, now)


def test_ward_adopts_the_genesis_head(session: Session) -> None:
    """Enrolment and adoption at counter 0 give the device a head to write against."""
    store = WardTrie()
    assert _adopt(session, MockWM(), store).counter == 0
    _write(session, store, b"addr1", b"one")
    assert store.counter == 1


def test_ward_adopts_the_attested_head_by_walking_back(session: Session) -> None:
    store, wm = WardTrie(), MockWM()
    _online(session, wm, store)

    _publish(session, wm, _write(session, store, b"addr1", b"one"), store, 100)
    assert _adopt(session, wm, store).counter == 1

    _publish(session, wm, _write(session, store, b"addr2", b"two"), store, 200)
    ack = _adopt(session, wm, store)
    assert ack.counter == 2 and not ack.reverts_crossed
    assert ward.sync(session).counter == 2
    assert "two" in _get(session, store, b"addr2")


def test_ward_refuses_a_head_no_device_of_the_wallet_reached(session: Session) -> None:
    """The WM signs roots in the clear and could name one the wallet never held: with no link
    into it the walk cannot start, and the stored head stays."""
    store, wm = WardTrie(), MockWM()
    _adopt(session, wm, store)
    wm.force_head(_ward_id(session), 1, b"\x77" * 32, 100, 0, EMPTY_ROOT)
    with pytest.raises(exceptions.TrezorFailure, match="cannot continue the chain"):
        _adopt(session, wm, store)
    assert ward.sync(session).counter == 0


def test_ward_refuses_a_walk_from_another_predecessor(session: Session) -> None:
    """The first link must begin where the attested step begins."""
    store, wm = WardTrie(), MockWM()
    _adopt(session, wm, store)
    _write(session, store, b"addr1", b"one")
    fc, _fr, tc, tr = store.links[-1][:4]
    wm.force_head(_ward_id(session), tc, tr, 100, fc, b"\x55" * 32)
    with pytest.raises(exceptions.TrezorFailure, match="attested predecessor"):
        _adopt(session, wm, store)


@pytest.mark.ward_wm("with", "without")
def test_ward_adoption_needs_an_attested_round(session: Session) -> None:
    """Without one -- no round, or one the WM has not answered -- there is nothing to adopt."""
    ward.sync(session)
    with pytest.raises(exceptions.TrezorFailure, match="no attested sync round"):
        ward.verify_chain(session, WardTrie().links_ending_at)


def test_ward_a_write_is_signed_for_the_wm_session(session: Session) -> None:
    """The step is signed under the WM's tag and bound to the session nonce, so only the WM
    holding that session takes it."""
    store, wm = WardTrie(), MockWM()
    _online(session, wm, store)
    result = _write(session, store, b"addr1", b"one")
    ward_id = _ward_id(session)
    fc, fr, tc, tr = store.links[-1][:4]
    assert verify_wm_sig(
        ward_id, fc, fr, tc, tr, result.wm_sig, TAG_WM_HEAD, wm.session(ward_id)
    )
    assert not wm.advance(ward_id, fc, fr, tc, tr, result.wm_sig, 100)


def test_ward_a_signed_write_ends_the_online_session(session: Session) -> None:
    """The WM may take the step at any moment, so the device's head may already be behind:
    the next write needs a new round."""
    store, wm = WardTrie(), MockWM()
    _online(session, wm, store)
    _write(session, store, b"addr1", b"one")
    with pytest.raises(exceptions.TrezorFailure, match="sync first"):
        _write(session, store, b"addr2", b"two")


def test_ward_a_write_needs_a_session_with_the_wm(session: Session) -> None:
    """A head stored by catch-up is not a session: nothing binds a write to the WM."""
    store = WardTrie()
    ward.catch_up(session, store.counter, store.root(), store.links_ending_at)
    with pytest.raises(exceptions.TrezorFailure, match="sync first"):
        _write(session, store, b"addr1", b"one")
