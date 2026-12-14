"""The device's own entries: pinned copies of leaves, and writes it could not publish.

One record type; `FLAG_PENDING` says which, and only `reconcile_pending` clears it. Records are
named by identity (full form) or by `keys.wallet_entry` (compact form, no wallet tag, never
enumerable); both names are tried. `get` never collapses "cannot read" into "absent", and only
`erase`/`erase_unreadable` delete, their callers holding the user's confirmation.
"""

from micropython import const
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from buffer_types import AnyBytes

    from trezor.messages import (
        WardQueueDeleteEntry,
        WardQueueGetEntry,
    )

MISS = const(0)
VALID = const(1)
CORRUPT = const(2)


class StoredEntry:
    """One record, opened. `slot`/`raw` let flag flips rewrite in place without an identity."""

    def __init__(
        self,
        key_type: str,
        app_id: str,
        identifier: AnyBytes,
        value: bytes,
        pending: bool,
        offered: bool,
        compact: bool = False,
        slot: "int | None" = None,
        raw: bytes = b"",
        base: "int | None" = None,
    ) -> None:
        self.key_type = key_type
        self.app_id = app_id
        self.identifier = identifier
        self.value = value
        self.pending = pending
        self.offered = offered
        # a compact record's identity fields came from the caller, not the record
        self.compact = compact
        self.slot = slot
        self.raw = raw
        # the stored counter this change was queued at: a published leaf written after it was
        # written without this change in view (`flush_queue` resolves the conflict). None for a
        # pinned copy, a restored change, and a record from before the field existed.
        self.base = base


def _flags(pending: bool, offered: bool) -> int:
    from storage.ward import FLAG_OFFERED, FLAG_PENDING

    return (FLAG_PENDING if pending else 0) | (FLAG_OFFERED if offered else 0)


def _le16(data: AnyBytes, error: str) -> bytes:
    """`len(data)` in two little-endian bytes, then `data`: the Mini WARD cache's key framing."""
    from trezor.wire import DataError

    if len(data) > 0xFFFF:
        raise DataError(error)
    return len(data).to_bytes(2, "little") + data


def _known(record: bytes) -> bool:
    from storage.ward import STORE_VERSION, STORE_VERSION_COMPACT

    return record[0] in (STORE_VERSION, STORE_VERSION_COMPACT)


def identity_block(key_type: str, app_id: str, identifier: AnyBytes) -> bytes:
    """The canonical bytes a record is found by, framed as the Mini WARD cache frames its app and
    key -- the app being the WARD app with the key type as its subscope:

    len8(app) || app || len16le(identifier) || identifier
        where app = len8(app_id) || app_id || len8(key_type) || key_type
    """
    from .codec import lp

    too_long = "WARD: key_type or app_id too long to store"
    app = lp(1, app_id.encode(), too_long) + lp(1, key_type.encode(), too_long)
    return lp(1, app, too_long) + _le16(
        identifier, "WARD: identifier too long to store"
    )


async def _candidates(
    key_type: str, app_id: str, identifier: AnyBytes
) -> "list[tuple[int, bytes]]":
    """Both names an entry can be stored under, full form first."""
    from storage.ward import STORE_VERSION, STORE_VERSION_COMPACT

    from .keys import derive_store_wallet_id, wallet_entry

    return [
        (STORE_VERSION, identity_block(key_type, app_id, identifier)),
        (
            STORE_VERSION_COMPACT,
            wallet_entry(await derive_store_wallet_id(), app_id, identifier, key_type),
        ),
    ]


def encode_record(
    wallet_id: bytes,
    key_type: str,
    app_id: str,
    identifier: AnyBytes,
    value: AnyBytes,
    pending: bool,
    offered: bool = False,
    compact: bool = False,
    base: "int | None" = None,
) -> bytes:
    """The canonical bytes of one record -- the only encoder, so an unchanged refresh is a no-op.

    prefix || (identity_block | wallet_entry(16)) || flags(1) [|| base(4B BE)] || value

    The value is the rest of the record, as in the Mini WARD cache. A queued change's base counter
    comes before it, present when `FLAG_BASE` is set.
    """
    from storage.ward import (
        FLAG_BASE,
        STORE_VERSION,
        STORE_VERSION_COMPACT,
        store_prefix,
    )
    from trezor.wire import DataError

    from .codec import u32
    from .keys import wallet_entry

    # the value is checked before the name, as it always was
    if len(value) > 0xFFFF:
        raise DataError("WARD: value too long to store")
    if compact:
        version = STORE_VERSION_COMPACT
        name = wallet_entry(wallet_id, app_id, identifier, key_type)
    else:
        version = STORE_VERSION
        name = identity_block(key_type, app_id, identifier)

    flags = _flags(pending, offered) | (0 if base is None else FLAG_BASE)
    return (
        store_prefix(wallet_id, version)
        + name
        + bytes([flags])
        + (b"" if base is None else u32(base))
        + value
    )


def _read_name(record: bytes) -> tuple:
    """A Reader positioned at the flags byte, and the record's identity (None when compact)."""
    from storage.ward import STORE_VERSION_COMPACT, store_key_off
    from trezor.wire import DataError

    from .codec import Reader
    from .keys import WALLET_ENTRY_LEN

    r = Reader(record, store_key_off(record[0]))
    if record[0] == STORE_VERSION_COMPACT:
        r.take(WALLET_ENTRY_LEN)
        return r, None
    app = Reader(r.lp(1))
    app_id, key_type = app.lp(1).decode(), app.lp(1).decode()
    if not app.done():
        raise DataError("WARD: trailing bytes in record app")
    identifier = r.take(int.from_bytes(r.take(2), "little"))
    return r, (key_type, app_id, identifier)


def _parse(
    record: bytes,
    key_type: str | None = None,
    app_id: str | None = None,
    identifier: AnyBytes | None = None,
    slot: "int | None" = None,
) -> StoredEntry:
    """Bytes back to a StoredEntry, or raise. A compact record takes the caller's identity (empty
    when enumerating)."""
    from storage.ward import FLAG_BASE, FLAG_OFFERED, FLAG_PENDING

    r, name = _read_name(record)
    if name is not None:
        key_type, app_id, identifier = name
    flags = r.uint(1)
    base = r.uint(4) if flags & FLAG_BASE else None
    value = record[r.off :]

    return StoredEntry(
        key_type=key_type if key_type is not None else "",
        app_id=app_id if app_id is not None else "",
        identifier=identifier if identifier is not None else b"",
        value=value,
        pending=bool(flags & FLAG_PENDING),
        offered=bool(flags & FLAG_OFFERED),
        compact=name is None,
        slot=slot,
        raw=record,
        base=base,
    )


def _flags_off(record: bytes) -> int:
    """Where the flags byte sits, whichever form the record is in."""
    return _read_name(record)[0].off


def record_commit(record: bytes) -> bytes:
    """A fingerprint of a record GENERATION, flags normalised out (they move while a claim is open).

    Lets a claim refuse to settle a slot that was reused or replaced after the offer.
    """
    from trezor.crypto.hashlib import sha256

    off = _flags_off(record)
    h = sha256(b"WARD RECORD v1")
    h.update(record[:off])
    h.update(b"\x00")
    h.update(record[off + 1 :])
    return h.digest()


def _set_base(entry: StoredEntry, base: int) -> None:
    """Rewrite a queued record's base counter in place: the tail, so the length is unchanged."""
    from storage import ward as ward_store

    from .codec import u32

    if entry.slot is None or entry.base is None:
        raise ValueError  # only a listed record that carries a base can have it moved
    off = _flags_off(entry.raw) + 1  # the base follows the flags
    ward_store.store_write_slot(
        entry.slot, entry.raw[:off] + u32(base) + entry.raw[off + 4 :]
    )


async def _set_flags(entry: StoredEntry, pending: bool, offered: bool) -> None:
    """Rewrite one record's flags in place, in whatever form it is stored."""
    from storage import ward as ward_store

    if entry.slot is None:
        raise ValueError  # only a record that came from `list_entries` can be flipped

    off = _flags_off(entry.raw)
    # FLAG_BASE says what follows the flags, so it is kept
    kept = entry.raw[off] & ward_store.FLAG_BASE
    ward_store.store_write_slot(
        entry.slot,
        entry.raw[:off]
        + bytes([kept | _flags(pending, offered)])
        + entry.raw[off + 1 :],
    )


async def get(
    key_type: str, app_id: str, identifier: AnyBytes
) -> "tuple[int, StoredEntry | None]":
    """(status, entry). CORRUPT never degrades to MISS, and nothing here ever deletes."""
    from storage import ward as ward_store

    from .keys import derive_store_wallet_id

    wallet_id = await derive_store_wallet_id()
    slot = ward_store.store_find(
        wallet_id, await _candidates(key_type, app_id, identifier)
    )
    record = None if slot is None else ward_store.store_read_slot(slot)

    if record is None:
        # an unreadable record may be this entry from a newer build: refuse rather than invite
        # an overwrite
        if ward_store.store_find_unreadable(wallet_id) is not None:
            return CORRUPT, None
        return MISS, None

    if not _known(record):
        return CORRUPT, None

    try:
        return VALID, _parse(record, key_type, app_id, identifier, slot)
    except Exception:
        return CORRUPT, None


def ensure_storable(
    key_type: str,
    app_id: str,
    identifier: AnyBytes,
    value: AnyBytes,
    pending: bool = False,
    offered: bool = False,
    compact: bool = False,
    wallet_id: bytes = bytes(32),
    base: "int | None" = None,
) -> bytes:
    """The record, or raise if it would not fit -- called before a screen, so one is never shown
    for something that cannot then be stored."""
    from storage import ward as ward_store
    from trezor.wire import DataError

    if len(value) > ward_store.MAX_VALUE_LEN:
        raise DataError("WARD: value too large to keep offline")
    record = encode_record(
        wallet_id, key_type, app_id, identifier, value, pending, offered, compact, base
    )
    # the identity framing counts too
    if len(record) > ward_store.MAX_RECORD_LEN:
        raise DataError("WARD: entry too large to keep offline")
    return record


async def put(
    key_type: str,
    app_id: str,
    identifier: AnyBytes,
    value: AnyBytes,
    pending: bool,
    offered: bool = False,
    compact: bool = False,
    base: "int | None" = None,
) -> None:
    """Write a record, taking over the slot of the same entry in the other form. Raises when the
    store is full -- it never makes room."""
    from storage import ward as ward_store
    from trezor.wire import DataError

    from .keys import derive_store_wallet_id

    wallet_id = await derive_store_wallet_id()
    record = ensure_storable(
        key_type, app_id, identifier, value, pending, offered, compact, wallet_id, base
    )
    full, short = await _candidates(key_type, app_id, identifier)
    version, name = short if compact else full
    other = full[1] if compact else short[1]
    if not ward_store.store_put(wallet_id, version, name, record, replaces=other):
        raise DataError("WARD: offline store is full; erase an entry first")


async def named(key_type: str, app_id: str, identifier: bytes) -> bool:
    """Whether a record is stored under this entry's own name, readable or not. Tells a CORRUPT
    entry apart from a miss that `get` reports CORRUPT because ANOTHER record is unreadable."""
    from storage import ward as ward_store

    from .keys import derive_store_wallet_id

    return (
        ward_store.store_find(
            await derive_store_wallet_id(),
            await _candidates(key_type, app_id, identifier),
        )
        is not None
    )


async def erase(key_type: str, app_id: str, identifier: bytes) -> None:
    """Remove a record. THE CALLER MUST ALREADY HOLD THE USER'S CONFIRMATION."""
    from storage import ward as ward_store

    from .keys import derive_store_wallet_id

    ward_store.store_delete(
        await derive_store_wallet_id(), await _candidates(key_type, app_id, identifier)
    )


async def erase_unreadable() -> bool:
    """Remove one record this build cannot parse, if any. True if something went. The caller must
    already hold the user's confirmation."""
    from storage import ward as ward_store

    from .keys import derive_store_wallet_id

    index = ward_store.store_find_unreadable(await derive_store_wallet_id())
    if index is None:
        return False
    ward_store.store_delete_slot(index)
    return True


async def list_entries() -> "list[StoredEntry]":
    """Every readable full-form record of the ACTIVE wallet, in slot order; unreadable ones are
    skipped, never deleted."""
    from storage import ward as ward_store

    from .keys import derive_store_wallet_id

    out = []
    for slot, record in ward_store.store_list(await derive_store_wallet_id()):
        if not _known(record):
            continue
        try:
            out.append(_parse(record, slot=slot))
        except Exception:
            continue
    return out


# Pending records are queued (what `flush_queue` takes) or offered (awaiting the next adoption).
# Compact records are publishable only by name, so neither function below sees them.


async def _unsent() -> "list[StoredEntry]":
    return [e for e in await list_entries() if e.pending and not e.offered]


async def next_unsent() -> "StoredEntry | None":
    """The oldest queued write not yet handed over, publishable unprompted."""
    unsent = await _unsent()
    return unsent[0] if unsent else None


async def count_unsent() -> int:
    """How many queued writes are waiting and publishable unprompted -- the `remaining` figure."""
    return len(await _unsent())


async def mark_offered(entry: StoredEntry, counter: int, auth_commit: bytes) -> None:
    """Record that this queued change was handed to a host, keeping it PENDING.

    CLAIM FIRST, THEN THE FLAG: a power cut between them leaves a harmless unused claim, never an
    OFFERED record with no claim (invisible to every flush, stranded forever). A full journal
    refuses the offer for the same reason.
    """
    from storage import ward as ward_store
    from trezor.wire import DataError

    from .keys import derive_wallet_id

    if entry.slot is None:
        raise ValueError
    claim = ward_store.claim_encode(
        await derive_wallet_id(),
        entry.slot,
        counter,
        auth_commit,
        record_commit(entry.raw),
    )
    if not ward_store.claim_put(claim):
        raise DataError("WARD: cannot record this change; settle the pending one first")

    await _set_flags(entry, True, True)


async def _claim_produced(
    claimed: int, adopted: int, adopted_root: AnyBytes | None, auth_commit: bytes
) -> bool:
    """Did THIS claim's single-step transition produce the adopted head?

    True only if the adopted counter is the claimed one, our head is still the claim's from-state,
    and the authorisation re-derives over (from-state -> adopted head). Anything else -- including
    any batch claim -- is "cannot tell", which settles as not landed and is offered again.
    """
    if adopted_root is None or claimed != adopted:
        return False

    from .keys import derive_k_auth, derive_ward_id
    from .root import get_counter, get_root
    from .transition import verify_auth_commit

    if await get_counter() != claimed - 1:
        return False

    return verify_auth_commit(
        await derive_k_auth(),
        await derive_ward_id(),
        claimed - 1,
        await get_root(),
        claimed,
        adopted_root,
        auth_commit,
    )


async def reconcile_pending(
    adopted: int, adopted_root: AnyBytes | None, landed_commits: "list | None" = None
) -> None:
    """Settle every claim of this wallet against the head just adopted, then retire it.

    Landed means its `auth_commit` is in `landed_commits` (transitions the caller verified), else
    `_claim_produced` -- never a counter comparison, which another device's change can satisfy.
    Landed: both flags cleared (a cached copy). Not landed: OFFERED cleared, offered again.
    Record erased since: untouched (erasing drops the claim too).

    REPLACED SINCE by a newer queued change of the same entry: its flags stay, but if the claim
    LANDED, the newer change's base moves up to the claimed counter. It was queued over this
    device's own unconfirmed change, so that leaf is no conflict -- without this, `flush_queue`
    would ask the user to choose between two of their own values.
    """
    from storage import ward as ward_store

    from .keys import derive_wallet_id

    # Parsed before anything moves: an unreadable record is skipped only once the user has seen
    # the warning, and declining it aborts the adoption with every claim and flag untouched.
    claims, unreadable = [], 0
    for index, claim in ward_store.claim_list(await derive_wallet_id()):
        _w, slot, claimed, auth_commit, commit = ward_store.claim_parse(claim)
        record = ward_store.store_read_slot(slot)
        entry = None
        if record is not None and _known(record):
            try:
                entry = _parse(record, slot=slot)
            except Exception:
                unreadable += 1
        claims.append((index, entry, claimed, auth_commit, commit))

    if unreadable:
        from trezor.ui.layouts import show_warning

        await show_warning(
            "ward_unreadable_claim",
            f"{unreadable} queued change(s) cannot be read and will stay unsettled. Erase the offline copy to remove it.",
        )

    for index, entry, claimed, auth_commit, commit in claims:
        if entry is not None and entry.pending:
            if landed_commits is not None:
                landed = auth_commit in landed_commits
            else:
                landed = await _claim_produced(
                    claimed, adopted, adopted_root, auth_commit
                )
            if entry.offered and record_commit(entry.raw) == commit:
                await _set_flags(entry, not landed, False)
            elif (
                landed
                and not entry.offered
                and entry.base is not None
                and entry.base < claimed
            ):
                _set_base(entry, claimed)
        ward_store.claim_delete(index)


# --- shared by the offline-store handlers ------------------------------------------------

UNREADABLE = "An offline copy that cannot be read."
FOREIGN = "Not this entry: a record from newer firmware, which this one cannot read."


def existing_value(
    status: int, entry: "StoredEntry | None"
) -> "tuple[str, bool] | None":
    """How an existing record shows on a screen: `(text, is_data)`, or None when there is none."""
    from .common import display_bytes

    if status == VALID and entry is not None:
        return display_bytes(entry.value), True
    if status == CORRUPT:
        return UNREADABLE, False
    return None


async def lookup(
    msg: "WardQueueGetEntry | WardQueueDeleteEntry",
) -> tuple:
    """`(app_id, identifier, key_type, status, entry)` for a request naming an entry. The key_type
    is the device's own, so a host cannot aim at another key space."""
    from .common import require_key
    from .keys import ENTRY_TYPE_ADDRESS

    app_id, identifier = require_key(msg.app_id, msg.identifier)
    status, entry = await get(ENTRY_TYPE_ADDRESS, app_id, identifier)
    return app_id, identifier, ENTRY_TYPE_ADDRESS, status, entry
