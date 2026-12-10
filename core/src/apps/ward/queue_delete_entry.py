from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from trezor.messages import WardQueueDeleteAck, WardQueueDeleteEntry


async def queue_delete_entry(msg: WardQueueDeleteEntry) -> WardQueueDeleteAck:
    """WardQueueDeleteEntry handler: remove this device's local record, on a held confirmation.

    A queued change, a pinned copy, or one this build cannot read -- each with its own screen,
    saying what is lost. The only way a record leaves flash. Not a WARD deletion. Nothing held is
    reported as `missing`, with no screen and no erase.
    """
    from trezor.messages import WardQueueDeleteAck
    from trezor.ui.layouts import confirm_properties

    from . import offline_store
    from .common import display_bytes, entry_props

    app_id, identifier, key_type, status, entry = await offline_store.lookup(msg)

    if status == offline_store.MISS:
        return WardQueueDeleteAck(missing=True)

    unreadable = status == offline_store.CORRUPT or entry is None
    shown = (offline_store.UNREADABLE, False) if unreadable else (display_bytes(entry.value), True)
    # CORRUPT also covers a miss beside some OTHER unreadable record: say so, and erase that one
    by_name = not unreadable or await offline_store.named(key_type, app_id, identifier)

    if not by_name:
        title, label, tail = "Remove unreadable record?", "Removing", []
        shown = (offline_store.FOREIGN, False)
    elif unreadable:
        title, label, tail = "Remove unreadable copy?", "Removing", []
    elif entry.pending:
        title, label = "Discard queued change?", "Discarding"
        tail = [("Warning", "This change was never published. It will be lost.", False)]
    else:
        title, label = "Remove offline copy?", "Removing"
        tail = [("Note", "The entry itself is not deleted, only this device's copy.", False)]
    props = entry_props(app_id, identifier) + [(label,) + shown] + tail

    # the screen's name says which question it asks: a queued change, or a local copy
    queued = by_name and not unreadable and entry.pending
    name = "ward_queue_delete_entry" if queued else "ward_erase_cached_entry"
    await confirm_properties(name, title, props, hold=True)

    if not by_name:
        # cannot be named, so it goes by slot
        if not await offline_store.erase_unreadable():
            return WardQueueDeleteAck(missing=True)
    else:
        await offline_store.erase(key_type, app_id, identifier)

    return WardQueueDeleteAck()
