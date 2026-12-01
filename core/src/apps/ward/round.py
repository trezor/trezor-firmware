"""Per-session WARD state, kept in the session cache: the live retry token.

The session cache is the right lifetime: the token must not outlive the connection that issued it,
and module globals do not survive the end of a workflow.
"""

from micropython import const

from storage import cache_common as _cc


def _get(key: int) -> "bytes | None":
    from trezor.wire import context

    return context.cache_get(key)


def _set(key: int, value: bytes) -> None:
    from trezor.wire import context

    context.cache_set(key, value)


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


def take_retry(mac: bytes, counter: int) -> bool:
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
