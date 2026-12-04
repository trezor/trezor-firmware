from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from trezor.messages import WardLeafAck, WardSetEntry


async def set_entry(msg: WardSetEntry) -> WardLeafAck:
    """WardSetEntry handler: confirm creating or replacing an entry, then build its leaf.

    Pulls the current value first, so an overwrite names what it replaces.
    """
    from trezor.ui.layouts import confirm_properties
    from trezor.wire import DataError

    from .entries import display_bytes, entry_props, pull, require_key, write
    from .keys import entry_key_for
    from .root import head

    app_id, identifier = require_key(msg.app_id, msg.identifier)
    # Empty is a legitimate value; absent is not -- it would silently blank the entry.
    value = msg.value
    if value is None:
        raise DataError("value is required")

    entry_key = await entry_key_for(app_id, identifier)
    root, counter = await head()
    old, old_sealed, material = await pull(entry_key, app_id, root)

    props = entry_props(app_id, identifier)
    if old is None:
        title = "Add entry"
    else:
        title = "Update entry"
        props.append(("Replaces", display_bytes(old[1]), True))
    props.append(("New value", display_bytes(value), True))
    await confirm_properties("ward_set_entry", title, props)

    return await write(
        entry_key, app_id, identifier, value, old_sealed, material, root, counter
    )
