from typing import TYPE_CHECKING

from trezor import utils

if TYPE_CHECKING:
    from trezor.messages import WardDeleteEntry, WardLeafAck, WardMutationApplied


async def delete_entry(msg: WardDeleteEntry) -> "WardLeafAck | WardMutationApplied":
    """WardDeleteEntry handler: hold to confirm removing an entry; returns a leaf with BOTH
    PARTS EMPTY, the host's signal to delete the row.

    IDEMPOTENT ON A PROVED ABSENCE: `pull_leaf` has already checked a non-membership witness, so
    an already-absent entry succeeds with no screen, no counter change and no authorisation.

    REQUIRES A CONNECTION. A delete is an empty sealed_content, which any host can build; a
    queued delete would need a sealed tombstone and an intent MAC, which do not exist yet.

    A pointer is deleted as itself; its target is untouched.

    NEVER TOUCHES THE OFFLINE COPY: that is `WardEraseCachedEntry`, a separate consent.
    """
    from trezor.messages import WardLeafAck
    from trezor.ui.layouts import confirm_properties
    from trezor.wire import DataError

    from .common import (
        add_freshness,
        commit_change,
        display_content,
        entry_props,
        online,
        pull_leaf,
        require_key,
    )
    from .keys import entry_key_for
    from .leaf import EMPTY
    from .root import get_counter

    app_id, identifier = require_key(msg.app_id, msg.identifier)

    if not await online():
        raise DataError("WARD: connect to delete an entry")

    entry_key = await entry_key_for(app_id, identifier)
    current, old_leaf, material = await pull_leaf(entry_key, app_id)
    if msg.retry is not None:
        from .common import retry_write

        return await retry_write(
            msg.retry, entry_key, app_id, identifier, None, current, old_leaf, material
        )
    if current is None:
        # No transition, so no authorisation of either kind: a host branches on the missing
        # `auth_commit`. A service build must not drop the online latch or file a claim either.
        counter = await get_counter()
        if utils.USE_WARD_SERVICE_CHANNEL:
            from trezor.messages import WardMutationApplied

            return WardMutationApplied(entry_key=entry_key, counter=counter)

        return WardLeafAck(
            entry_key=entry_key,
            sealed_identity=EMPTY,
            sealed_content=EMPTY,
            counter=counter,
        )

    props = entry_props(app_id, identifier)
    props.append(("Deleting value", display_content(current), True))
    await add_freshness(props)

    await confirm_properties("ward_delete_entry", "Delete entry", props, hold=True)

    return await commit_change(entry_key, app_id, identifier, None, old_leaf, material)
