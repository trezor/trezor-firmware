from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from trezor.messages import WardQueueDeleteAck, WardQueueDeleteEntry


async def queue_delete_entry(msg: WardQueueDeleteEntry) -> WardQueueDeleteAck:
    """WardQueueDeleteEntry handler: remove this device's local record, on a held confirmation.

    Without `local_copy` only a QUEUED change is discarded; anything else held at the path (a
    copy of a published entry, an unreadable record) answers `missing` like nothing held, with no
    screen and no erase -- so a host reconciling its queue never raises a destructive prompt.

    With `local_copy` any local record goes: a queued change, a copy of a published entry, this
    entry's unreadable record, or, when the path holds nothing, another unreadable record by slot.
    Each kind has its own screen saying what is lost, and the ack's `removed` names it. The only
    way a record leaves flash. Not a WARD deletion.
    """
    from trezor.enums import WardLocalRecord
    from trezor.messages import WardQueueDeleteAck
    from trezor.ui.layouts import confirm_properties

    from . import offline_store
    from .common import display_bytes, entry_props

    app_id, identifier, key_type, status, entry = await offline_store.lookup(msg)

    if status == offline_store.MISS:
        return WardQueueDeleteAck(missing=True)

    unreadable = status == offline_store.CORRUPT or entry is None
    queued = not unreadable and entry is not None and entry.pending
    if not queued and not msg.local_copy:
        return WardQueueDeleteAck(missing=True)

    shown = (
        (offline_store.UNREADABLE, False)
        if unreadable or entry is None
        else (display_bytes(entry.value), True)
    )
    # CORRUPT also covers a miss beside some OTHER unreadable record: say so, and erase that one
    by_name = not unreadable or await offline_store.named(key_type, app_id, identifier)

    if not by_name:
        title, label, tail = "Remove unreadable record?", "Removing", []
        shown = (offline_store.FOREIGN, False)
        removed = WardLocalRecord.UNREADABLE_RECORD
    elif unreadable:
        title, label, tail = "Remove unreadable copy?", "Removing", []
        removed = WardLocalRecord.UNREADABLE_COPY
    elif queued:
        title, label = "Discard queued change?", "Discarding"
        tail = [("Warning", "This change was never published. It will be lost.", False)]
        removed = WardLocalRecord.QUEUED_CHANGE
    else:
        title, label = "Remove offline copy?", "Removing"
        tail = [
            ("Note", "The entry itself is not deleted, only this device's copy.", False)
        ]
        removed = WardLocalRecord.LOCAL_COPY
    props = entry_props(app_id, identifier) + [(label,) + shown] + tail

    # the screen's name says which question it asks: a queued change, or a local copy
    name = "ward_queue_delete_entry" if queued else "ward_erase_cached_entry"
    await confirm_properties(name, title, props, hold=True)

    if not by_name:
        # cannot be named, so it goes by slot
        if not await offline_store.erase_unreadable():
            return WardQueueDeleteAck(missing=True)
    else:
        await offline_store.erase(key_type, app_id, identifier)

    return WardQueueDeleteAck(removed=removed)
