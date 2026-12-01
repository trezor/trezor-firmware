from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from trezor.messages import Success, WardGetEntry


async def get_entry(msg: WardGetEntry) -> Success:
    """WardGetEntry handler: pull the entry, verify it, show it; returns only Success.

    The entry is proved against the stored head and shown as unverified, under the warning: with
    no WARD Manager nothing proves the head is the latest. With no stored head at all there is
    nothing to prove against, and it refuses. The device-local read is
    `WardQueueGetEntry`. The value is on screen before the user acts, which is safe only because
    `app_role` limits who may trigger a read.
    """
    from trezor.messages import Success
    from trezor.ui.layouts import confirm_properties
    from trezor.wire import DataError

    from .common import (
        add_freshness,
        display_bytes,
        entry_props,
        online,
        read_entry,
        require_key,
    )

    app_id, identifier = require_key(msg.app_id, msg.identifier)

    props = entry_props(app_id, identifier)

    if not await online():
        raise DataError("WARD: sync first, or read the local copy with WardQueueGetEntry")

    value, target = await read_entry(app_id, identifier)
    if target is not None:
        props.append(("Points to", display_bytes(target), True))
    # Absent ("no such entry") and empty are different answers on screen.
    if value is None:
        title = "Entry not found"
        props.append(("Result", "The host holds no entry for this key.", False))
    else:
        title = "Unverified entry"
        props.append(("Value", display_bytes(value), True))
    await add_freshness(props)
    await _log_read(value is not None)

    await confirm_properties("ward_get_entry", title, props)

    return Success(message="WARD entry shown")


async def _log_read(found: bool) -> None:
    """Say which head the read was proved against: the stored one, under the warning."""
    from trezor import log

    from .root import get_counter

    log.info(
        __name__,
        "read: %s proved against the stored #%d: warning",
        "entry" if found else "absence",
        await get_counter(),
    )
