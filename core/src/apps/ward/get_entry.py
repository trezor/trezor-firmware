from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from trezor.messages import Success, WardGetEntry


async def get_entry(msg: WardGetEntry) -> Success:
    """WardGetEntry handler: pull the entry, prove it against this device's head, show it."""
    from trezor.messages import Success
    from trezor.ui.layouts import confirm_properties

    from .entries import display_bytes, entry_props, pull, require_key
    from .keys import entry_key_for
    from .root import head

    app_id, identifier = require_key(msg.app_id, msg.identifier)
    root, _counter = await head()
    content, _sealed, _material = await pull(
        await entry_key_for(app_id, identifier), app_id, root
    )

    props = entry_props(app_id, identifier)
    # Absent ("no such entry") and empty are different answers on screen.
    if content is None:
        title = "Entry not found"
        props.append(("Result", "The host holds no entry for this key.", False))
    else:
        title = "Entry"
        props.append(("Value", display_bytes(content[1]), True))
    await confirm_properties("ward_get_entry", title, props)
    return Success()
