from micropython import const
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from trezor.messages import WardChainLink

# The most changes one transition (a batch) may carry; every step rule is
# "1 <= to - from <= MAX_BATCH". Variable steps mean every walk must land EXACTLY.
MAX_BATCH = const(8)

TAG_COMMIT = b"WARD COMMIT v3"
TAG_REVERT = b"WARD REVERT v3"


def transition_preimage(
    tag: bytes,
    ward_id: bytes,
    from_counter: int,
    from_root: "bytes | None",
    to_counter: int,
    to_root: "bytes | None",
) -> bytes:
    """The bytes a transition is authorised over -- ONE builder for both authenticators.

    Both ends are named, so a link cannot be replayed after a different predecessor, and every
    operand the WM acts on is inside the bytes it verifies.
    """
    from trezor.wire import DataError

    from .attest import root_or_empty
    from .codec import step_bytes

    from_root = root_or_empty(from_root)
    to_root = root_or_empty(to_root)
    if len(ward_id) != 32 or len(from_root) != 32 or len(to_root) != 32:
        raise DataError("WARD: transition operands must be 32 bytes")

    # Length-prefixed tag: tags differ in length, so no cross-domain collision.
    return (
        bytes([len(tag)])
        + tag
        + ward_id
        + step_bytes(from_counter, from_root, to_counter, to_root)
    )


def _mac(key: bytes, preimage: bytes) -> bytes:
    from trezor.crypto import hmac

    return hmac(hmac.SHA256, key, preimage).digest()


def auth_commit(
    k_auth: bytes,
    ward_id: bytes,
    from_counter: int,
    from_root: bytes | None,
    to_counter: int,
    to_root: bytes | None,
    tag: bytes = TAG_COMMIT,
) -> bytes:
    """Authorise a transition. Only a device holding the seed can produce this."""
    return _mac(
        k_auth,
        transition_preimage(tag, ward_id, from_counter, from_root, to_counter, to_root),
    )


def verify_auth_commit(
    k_auth: bytes,
    ward_id: bytes,
    from_counter: int,
    from_root: bytes | None,
    to_counter: int,
    to_root: bytes | None,
    mac: bytes,
    tag: bytes = TAG_COMMIT,
) -> bool:
    """Was this exact transition authorised by a holder of this wallet's K_auth?"""
    from trezor.utils import consteq

    # CONSTANT TIME: `mac` comes from the host, and bytes `==` short-circuits.
    return consteq(
        auth_commit(k_auth, ward_id, from_counter, from_root, to_counter, to_root, tag),
        mac,
    )


def link_of(msg: "WardChainLink") -> tuple:
    """A wire link as `(from_counter, from_root, to_counter, to_root, auth_commit)`."""
    return (
        msg.from_counter,
        msg.from_root or None,
        msg.to_counter,
        msg.to_root or None,
        msg.auth_commit,
    )


def link_kind(
    k_auth: bytes, ward_id: bytes, link: tuple, error: str = "WARD: chain link is not authorised"
) -> bool:
    """Is this link a REVERT (True) or a COMMIT (False)? DataError(error) if it is neither.

    Both kinds are real transitions for descent; which one it was is reported, not swallowed.
    """
    from trezor.wire import DataError

    for tag, is_revert in ((TAG_COMMIT, False), (TAG_REVERT, True)):
        if verify_auth_commit(k_auth, ward_id, *link, tag):
            return is_revert
    raise DataError(error)


def verify_chain_step(
    k_auth: bytes,
    ward_id: bytes,
    running_counter: int,
    running_root: bytes | None,
    link: "tuple",
) -> "tuple[int, bytes | None, bool]":
    """Fold one link (from_counter, from_root, to_counter, to_root, auth_commit) FORWARD: its `from`
    must be the running head and it must advance by 1..MAX_BATCH, both checked before the MAC."""
    from trezor.wire import DataError

    from .attest import same_root

    fc, fr, tc, tr, _mac = link
    if fc != running_counter:
        raise DataError("WARD: chain link does not follow the running counter")
    if not same_root(fr, running_root):
        raise DataError("WARD: chain link does not follow the running root")
    if not 1 <= tc - running_counter <= MAX_BATCH:
        raise DataError("WARD: chain link must advance the counter by 1 to MAX_BATCH")
    return tc, tr, link_kind(k_auth, ward_id, link)


def verify_chain_step_back(
    k_auth: bytes,
    ward_id: bytes,
    running_counter: int,
    running_root: "bytes | None",
    link: "tuple",
) -> "tuple[int, bytes | None, bool]":
    """Fold one link BACKWARD off the running head; returns its predecessor and `is_revert`.

    Not a flag on the forward fold: which end is pinned is the whole security of a walk. The `to`
    end is pinned by an established state, so an orphaned link is refused before its MAC is
    computed. The calling walk must land EXACTLY on its stop counter.
    """
    from trezor.wire import DataError

    from .attest import same_root

    fc, fr, tc, tr, _mac = link
    if tc != running_counter:
        raise DataError("WARD: chain link does not end at the running counter")
    if not same_root(tr, running_root):
        raise DataError("WARD: chain link does not end at the running root")
    if not 1 <= running_counter - fc <= MAX_BATCH:
        raise DataError("WARD: chain link must step the counter back by 1 to MAX_BATCH")
    return fc, fr, link_kind(k_auth, ward_id, link)


TAG_INTENT = b"WARD INTENT v1"

OP_SET = 1  # queue a value at a path; there is no delete intent yet


def intent_preimage(
    ward_id: bytes,
    op: int,
    key_type: str,
    app_id: str,
    identifier: bytes,
    value: bytes,
) -> bytes:
    """The bytes a queued intent is authenticated over: wallet, op, identity AND value.

    Length-prefixed fields. A wire contract, deliberately separate from the flash encoding
    in `offline_store.encode_record`.
    """
    from trezor.wire import DataError

    from .codec import lp

    if len(ward_id) != 32:
        raise DataError("WARD: intent operands must be 32 bytes")
    names = "WARD: key_type or app_id too long to authenticate"
    sizes = "WARD: identifier or value too long to authenticate"
    return (
        TAG_INTENT
        + ward_id
        + bytes([op])
        + lp(1, key_type.encode(), names)
        + lp(1, app_id.encode(), names)
        + lp(2, identifier, sizes)
        + lp(2, value, sizes)
    )


def intent_mac(
    k_auth: bytes,
    ward_id: bytes,
    op: int,
    key_type: str,
    app_id: str,
    identifier: bytes,
    value: bytes,
) -> bytes:
    """Authenticate a queued intent. Only a device holding the seed can produce this."""
    return _mac(k_auth, intent_preimage(ward_id, op, key_type, app_id, identifier, value))


def verify_intent_mac(
    k_auth: bytes,
    ward_id: bytes,
    op: int,
    key_type: str,
    app_id: str,
    identifier: bytes,
    value: bytes,
    mac: bytes,
) -> bool:
    """Did a device of this wallet queue EXACTLY this intent? (Not: should it be queued again.)"""
    from trezor.utils import consteq

    return consteq(
        intent_mac(k_auth, ward_id, op, key_type, app_id, identifier, value), mac
    )
