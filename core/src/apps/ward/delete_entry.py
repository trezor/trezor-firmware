from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from trezor.messages import WardDeleteEntry, WardLeafAck


async def delete_entry(msg: WardDeleteEntry) -> WardLeafAck:
    """WardDeleteEntry handler: confirm removing an entry, naming its value, then remove its leaf.
    Deleting an absent entry is refused: there is nothing to confirm."""
    from trezor.ui.layouts import confirm_properties
    from trezor.wire import DataError

    from .entries import display_bytes, entry_props, pull, require_key, write
    from .keys import entry_key_for
    from .root import head

    app_id, identifier = require_key(msg.app_id, msg.identifier)
    entry_key = await entry_key_for(app_id, identifier)
    root, counter = await head()
    current, old_sealed, material = await pull(entry_key, app_id, root)
    if current is None:
        raise DataError("WARD: no such entry")

    props = entry_props(app_id, identifier)
    props.append(("Value", display_bytes(current[1]), True))
    await confirm_properties("ward_delete_entry", "Delete entry", props)

    return await write(
        entry_key, app_id, identifier, None, old_sealed, material, root, counter
    )
