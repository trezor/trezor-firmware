from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from trezor.messages import Success, WardGetEntry


async def get_entry(msg: WardGetEntry) -> Success:
    """WardGetEntry handler: pull the entry, verify it, show it; returns only Success. With `pin`,
    keep it on the device instead (`pin_cached_entry`).

    FRESH when this session adopted a WM-attested head: the screen then carries no warning. With no
    WM to attest (a failed or skipped sync) the entry is still proved, against the head this
    device last adopted, and shown as unverified with the warning -- a host that fails the sync
    on purpose gets an old value onto the screen only under that warning. With no stored head at
    all there is nothing to prove against, and it refuses. The device-local read is
    `WardQueueGetEntry`. The value is on screen before the user acts, which is safe only because
    `app_role` limits who may trigger a read.
    """
    if msg.pin:
        from .pin_cached_entry import pin_cached_entry

        return await pin_cached_entry(msg)

    from trezor.messages import Success
    from trezor.ui.layouts import confirm_properties
    from trezor.wire import DataError

    from .common import (
        add_freshness,
        display_bytes,
        entry_props,
        is_fresh,
        read_entry,
        require_key,
    )
    from .root import read_root

    app_id, identifier = require_key(msg.app_id, msg.identifier)

    props = entry_props(app_id, identifier)

    # Not online, the read falls back to the read root, under the warning; with no head at all there
    # is nothing to prove against.
    if not is_fresh() and await read_root() is None:
        raise DataError(
            "WARD: sync first, or read the local copy with WardQueueGetEntry"
        )

    value, target = await read_entry(app_id, identifier)
    if target is not None:
        props.append(("Points to", display_bytes(target), True))
    # Absent ("no such entry") and empty are different answers on screen.
    if value is None:
        title = "Entry not found"
        props.append(("Result", "The host holds no entry for this key.", False))
    else:
        title = "Entry" if is_fresh() else "Unverified entry"
        props.append(("Value", display_bytes(value), True))
    await add_freshness(props)
    await _log_read(value is not None)

    await confirm_properties("ward_get_entry", title, props)

    return Success(message="WARD entry shown")


async def _log_read(found: bool) -> None:
    """Say which head the read was proved against, and whether it is fresh: the head the WM
    attested this session, the head this session caught up to without the WM, or the stored
    one -- the last two under the warning."""
    from trezor import log

    from . import round as sync_round
    from .common import is_fresh
    from .root import get_counter, read_timestamp

    what = "entry" if found else "absence"
    if is_fresh():
        log.info(
            __name__,
            "read: %s proved against #%d, the head the WM attested this session: fresh",
            what,
            await get_counter(),
        )
        return
    caught_up = sync_round.provisional()
    if caught_up is not None:
        log.info(
            __name__,
            "read: %s proved against #%d, caught up without the WM this session: warning,"
            " Manager-signed date %s",
            what,
            caught_up[0],
            caught_up[2],
        )
        return
    log.info(
        __name__,
        "read: %s proved against the stored #%d, not attested this session: warning,"
        " Manager-signed date %s",
        what,
        await get_counter(),
        await read_timestamp(),
    )
