"""Per-session sync state, kept in the session cache: the in-flight round, the online latch,
the WM head last attested, and the user-approved demotion.

The session cache is the right lifetime for all four: none may outlive the connection that
established it, and module globals do not survive the end of a workflow.

Round layout: state(1B) || nonce(32B) || from_counter(4B BE) || from_root(32B)
                                       || to_counter(4B BE)   || to_root(32B).
"""

from micropython import const
from typing import TYPE_CHECKING

from storage import cache_common as _cc

if TYPE_CHECKING:
    from buffer_types import AnyBytes

_OPEN = const(1)  # nonce minted, nothing attested yet
_ATTESTED = const(2)  # the WM's transition has been verified for this nonce

_NONCE_LEN = const(32)
_ROOT_LEN = const(32)
# Also declared in `storage/cache_codec.py` and `storage/cache_thp.py`; a mismatch is silent.
_RECORD_LEN = const(105)
_DEMOTION_LEN = const(77)


def _get(key: int) -> "bytes | None":
    from trezor.wire import context

    return context.cache_get(key)


def _set(key: int, value: bytes) -> None:
    from trezor.wire import context

    context.cache_set(key, value)


def begin(nonce: bytes) -> None:
    """Open a round, discarding any unfinished one: only the latest nonce may be answered."""
    _set(_cc.APP_WARD_SYNC, bytes([_OPEN]) + nonce + bytes(2 * (4 + _ROOT_LEN)))


def get() -> "tuple[int, bytes, int, bytes, int, bytes] | None":
    """(state, nonce, from_counter, from_root, to_counter, to_root), or None if none is open."""
    from .codec import Reader

    raw = _get(_cc.APP_WARD_SYNC)
    if not raw or raw[0] not in (_OPEN, _ATTESTED):
        return None
    r = Reader(raw, 1)
    return (
        raw[0],
        r.take(_NONCE_LEN),
        r.uint(4),
        r.take(_ROOT_LEN),
        r.uint(4),
        r.take(_ROOT_LEN),
    )


def get_attested() -> "tuple[int, bytes, int, bytes] | None":
    """The attested transition if this round reached ATTESTED, else None."""
    ctx = get()
    if ctx is None or ctx[0] != _ATTESTED:
        return None
    return ctx[2:]


def set_attested(
    from_counter: int, from_root: AnyBytes, to_counter: int, to_root: AnyBytes
) -> None:
    """Record the transition the WM attested, keeping the nonce. Roots in preimage form."""
    from .codec import step_bytes

    ctx = get()
    assert ctx is not None
    _set(
        _cc.APP_WARD_SYNC,
        bytes([_ATTESTED])
        + ctx[1]
        + step_bytes(from_counter, from_root, to_counter, to_root),
    )


def clear() -> None:
    """Close the round once adopted, so an attestation cannot be replayed into a second one."""
    _set(_cc.APP_WARD_SYNC, bytes(_RECORD_LEN))


# --- the online latch ---------------------------------------------------------------
#
# Set only by ADOPTING a WM-attested head (`adopt`); minting a nonce or verifying an attestation
# proves nothing about the tree and must not set it. Dropped again when the device signs a step the
# WM may accept (`transition.authorise`): "online" means current as of the latest adoption, and a
# signed write may already have moved the WM past it. Session lifetime makes every new session
# start offline by construction.
_ONLINE = const(1)


def mark_online() -> None:
    """Record that this session has adopted a WM-attested head."""
    _set(_cc.APP_WARD_ONLINE, bytes([_ONLINE]))


def mark_offline() -> None:
    """Drop the latch once the device signs a step the WM may accept.

    From that moment the device's head may be behind the WM's, and it learns otherwise only from
    the attestation of its next sync; `adopt` sets the latch again.
    """
    _set(_cc.APP_WARD_ONLINE, bytes(1))


def is_online() -> bool:
    """Whether this session has adopted a head. False (the default) routes reads offline."""
    raw = _get(_cc.APP_WARD_ONLINE)
    return bool(raw) and raw[0] == _ONLINE


# --- the provisional head: caught up without the WM -------------------------------------
#
# `WardCatchUp`'s result: a head on this wallet's own chain above the stored one that the WM once
# attested, which reads in THIS SESSION prove against. Never persisted, never "online": only a
# live WM-attested adoption moves the stored head, and `adopt` drops this.
# Layout: flag(1B) || counter(4B BE) || root(32B) || timestamp(8B BE), the timestamp the WM signed.
_PROVISIONAL_LEN = const(1 + 4 + _ROOT_LEN + 8)


def set_provisional(counter: int, root: AnyBytes, timestamp: int) -> None:
    from .codec import u32

    assert len(root) == _ROOT_LEN
    _set(
        _cc.APP_WARD_PROVISIONAL,
        b"\x01" + u32(counter) + root + timestamp.to_bytes(8, "big"),
    )


def provisional() -> "tuple[int, bytes, int] | None":
    """`(counter, root, timestamp)` this session caught up to without the WM, or None."""
    from .codec import Reader

    raw = _get(_cc.APP_WARD_PROVISIONAL)
    if not raw or len(raw) != _PROVISIONAL_LEN or raw[0] != 1:
        return None
    r = Reader(raw, 1)
    return r.uint(4), bytes(r.take(_ROOT_LEN)), r.uint(8)


def clear_provisional() -> None:
    _set(_cc.APP_WARD_PROVISIONAL, bytes(_PROVISIONAL_LEN))


# --- the WM's head, as this device last saw it ----------------------------------------
#
# `(counter, root, session nonce, timestamp)`, overwritten by every verified attestation whether
# or not it is then adopted. The write session is the device nonce from its authenticated sync.
# The WM keeps the nonce of the wallet's latest sync and accepts only authorisations bound to it, so a new sync by any
# device of the wallet ends the session.
#
# Layout: flag(1B) || counter(4B BE) || root(32B, preimage form) || nonce(32B)
#         || timestamp(8B BE). The flag tells "never synced" apart from an all-zero genesis head;
# the timestamp is the one the WM signed, which `adopt` persists beside the head.
_WM_HEAD_LEN = const(1 + 4 + _ROOT_LEN + _NONCE_LEN + 8)


def set_wm_head(counter: int, root: AnyBytes, nonce: bytes, timestamp: int) -> None:
    """Record the WM head an attestation just vouched for, the session nonce it answered, and
    its time."""
    from .codec import u32

    assert len(root) == _ROOT_LEN and len(nonce) == _NONCE_LEN
    _set(
        _cc.APP_WARD_WM_HEAD,
        b"\x01" + u32(counter) + root + nonce + timestamp.to_bytes(8, "big"),
    )


def wm_head() -> "tuple[int, bytes, bytes, int] | None":
    """`(counter, root, session nonce, timestamp)` as this device last saw it, or None."""
    from .codec import Reader

    raw = _get(_cc.APP_WARD_WM_HEAD)
    if not raw or len(raw) != _WM_HEAD_LEN or raw[0] != 1:
        return None
    r = Reader(raw, 1)
    return r.uint(4), bytes(r.take(_ROOT_LEN)), bytes(r.take(_NONCE_LEN)), r.uint(8)


def end_session() -> None:
    """End the write session: forget the WM head this session saw and the nonce it is bound to.

    Nothing more can be authorised until a new sync. A REVERT does this (`rollback`), so one
    attestation backs at most one demotion and nothing else is minted after it.
    """
    _set(_cc.APP_WARD_WM_HEAD, bytes(_WM_HEAD_LEN))


def require_session_nonce() -> bytes:
    """The nonce of this session's latest WM attestation, or refuse: the WM accepts an
    authorisation only when it is bound to the nonce of the wallet's latest sync."""
    from trezor.wire import DataError

    head = wm_head()
    if head is None:
        raise DataError("WARD: no WM session; sync first")
    return head[2]


# --- roll-forward: a restored WM, detected in this round -------------------------------
#
# `adopt.attest_round` records that the WM attested a head below this device's stored head
# (DETECTED). The user approves re-signing the WM's accepted history on the first
# `WardRollForward` page (APPROVED). Every later page of the same round continues from where the
# previous ended.
#
# Layout: state(1B) || round nonce(32B) || cursor counter(4B BE) || cursor root(32B).
ROLL_FORWARD_DETECTED = const(1)
ROLL_FORWARD_APPROVED = const(2)
_ROLL_FORWARD_LEN = const(1 + _NONCE_LEN + 4 + _ROOT_LEN)


def set_roll_forward(state: int, nonce: bytes, counter: int, root: AnyBytes) -> None:
    from .codec import u32

    assert len(nonce) == _NONCE_LEN and len(root) == _ROOT_LEN
    _set(_cc.APP_WARD_ROLL_FORWARD, bytes([state]) + nonce + u32(counter) + root)


def roll_forward() -> "tuple[int, bytes, int, bytes] | None":
    """`(state, round nonce, cursor counter, cursor root)`, or None."""
    from .codec import Reader

    raw = _get(_cc.APP_WARD_ROLL_FORWARD)
    if (
        not raw
        or len(raw) != _ROLL_FORWARD_LEN
        or raw[0]
        not in (
            ROLL_FORWARD_DETECTED,
            ROLL_FORWARD_APPROVED,
        )
    ):
        return None
    r = Reader(raw, 1)
    return raw[0], bytes(r.take(_NONCE_LEN)), r.uint(4), bytes(r.take(_ROOT_LEN))


def clear_roll_forward() -> None:
    _set(_cc.APP_WARD_ROLL_FORWARD, bytes(_ROLL_FORWARD_LEN))


# --- the authorised demotion ----------------------------------------------------------
#
# The exact transition the user held to confirm, plus the stored counter they confirmed it FROM:
# the screen's discard count is relative to that head, so consent does not survive the device
# moving on. When EXEMPT it is the one exemption from the attestation's floor and the walk back to
# this device's head; either way it tells the adoption that crosses it that the user approved it
# here (no "reverted" warning for it). `adopt` spends it on every adoption; the latest approval
# replaces any earlier one.
#
# Layout: flag(1B: 1 exempt, 2 recorded only) || stored_counter(4B BE) || from_counter(4B BE)
#         || from_root(32B) || to_counter(4B BE) || to_root(32B), roots in preimage form --
# normalised, since callers pass the empty tree as None or EMPTY_ROOT and a raw comparison would
# never match.
_EXEMPT = const(1)
_RECORDED = const(2)


def _demotion_record(
    stored_counter: int,
    from_counter: int,
    from_root: "AnyBytes | None",
    to_counter: int,
    to_root: "AnyBytes | None",
    flag: int = _EXEMPT,
) -> bytes:
    from .codec import step_bytes, u32

    return (
        bytes([flag])
        + u32(stored_counter)
        + step_bytes(from_counter, from_root, to_counter, to_root)
    )


def authorise_demotion(
    stored_counter: int,
    from_counter: int,
    from_root: "AnyBytes | None",
    to_counter: int,
    to_root: "AnyBytes | None",
    exempt: bool = True,
) -> None:
    """Record the exact transition the user approved, and the head they approved it from.
    `exempt`: it may also pass the floor and skip the walk (`demotion_matches`)."""
    _set(
        _cc.APP_WARD_DEMOTION,
        _demotion_record(
            stored_counter,
            from_counter,
            from_root,
            to_counter,
            to_root,
            flag=_EXEMPT if exempt else _RECORDED,
        ),
    )


def approved_revert() -> "tuple[int, bytes, int, bytes] | None":
    """The revert the user approved on this device in this session and no adoption has spent yet,
    exempt or not: `(from_counter, from_root, to_counter, to_root)`, roots in preimage form."""
    from .codec import Reader

    raw = _get(_cc.APP_WARD_DEMOTION)
    if not raw or len(raw) != _DEMOTION_LEN or raw[0] not in (_EXEMPT, _RECORDED):
        return None
    r = Reader(raw, 5)
    return r.uint(4), bytes(r.take(_ROOT_LEN)), r.uint(4), bytes(r.take(_ROOT_LEN))


def demotion_matches(
    stored_counter: int,
    from_counter: int,
    from_root: "AnyBytes | None",
    to_counter: int,
    to_root: "AnyBytes | None",
) -> bool:
    """Is this exactly the approved demotion, from the head it was approved at?"""
    raw = _get(_cc.APP_WARD_DEMOTION)
    if not raw or raw[0] != _EXEMPT:
        return False
    return raw == _demotion_record(
        stored_counter, from_counter, from_root, to_counter, to_root
    )


def clear_demotion() -> None:
    """Spend or drop the approval. A no-op when none is recorded."""
    _set(_cc.APP_WARD_DEMOTION, bytes(_DEMOTION_LEN))


# --- the live retry token -------------------------------------------------------------
#
# A retry token lets a write that lost a race be signed again with no screen. Its MAC proves the
# device formed the write; it cannot prove the write did NOT land later, and an absent entry has
# the same `seen` (0) before a create as after a delete. So the silent path needs a second fact
# the token cannot carry: that this write never landed. This session keeps it.
#
# `valid_at` is the stored counter at which the write is known not to have landed: its base when
# issued. An adoption from exactly `valid_at` that crossed every link out of it without crossing
# this write's step proves it lost, and moves `valid_at` to the adopted head. Anything else --
# another session moving the head, an adoption with no full evidence, the step itself crossed --
# drops the slot, and a retry falls back to a confirmation screen. One token at a time; redeeming
# it spends it.
#
# Layout: flag(1B) || mac(32B) || valid_at(4B BE) || step(32B).
_RETRY_LEN = const(1 + 32 + 4 + 32)


def set_retry(mac: bytes, valid_at: int, step: bytes) -> None:
    from .codec import u32

    assert len(mac) == 32 and len(step) == 32
    _set(_cc.APP_WARD_RETRY, b"\x01" + mac + u32(valid_at) + step)


def clear_retry() -> None:
    _set(_cc.APP_WARD_RETRY, bytes(_RETRY_LEN))


def take_retry(mac: AnyBytes, counter: int) -> bool:
    """Spend the live token if it is `mac` and still valid at stored `counter`; else False.

    The slot is cleared either way: a presented token that is not live never becomes live.
    """
    from trezor.utils import consteq

    from .codec import Reader

    raw = _get(_cc.APP_WARD_RETRY)
    clear_retry()
    if not raw or len(raw) != _RETRY_LEN or raw[0] != 1:
        return False
    r = Reader(raw, 1)
    live_mac = bytes(r.take(32))
    valid_at = r.uint(4)
    return valid_at == counter and consteq(live_mac, mac)


def settle_retry(before: int, after: int, landed_commits: "list | None") -> None:
    """Carry the live token across an adoption from stored `before` to `after`, or drop it.

    `landed_commits` None means the caller cannot name every link it crossed out of `before`.
    Kept only when the adoption started at `valid_at` and either stayed there (nothing crossed) or
    crossed links that are all named and do not include the token's step.
    """
    from .codec import Reader, u32

    raw = _get(_cc.APP_WARD_RETRY)
    if not raw or len(raw) != _RETRY_LEN or raw[0] != 1:
        return
    r = Reader(raw, 1)
    mac = bytes(r.take(32))
    valid_at = r.uint(4)
    step = bytes(r.take(32))
    if valid_at != before or landed_commits is None:
        clear_retry()
        return
    if after == before:
        return
    if step in landed_commits:
        clear_retry()
        return
    _set(_cc.APP_WARD_RETRY, b"\x01" + mac + u32(after) + step)
