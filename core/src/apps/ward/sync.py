from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from trezor.messages import WardSync, WardSyncAck


async def sync(msg: WardSync) -> WardSyncAck:
    """Which wallet this is, and its stored counter: the lookup a host opens the wallet's store
    with. The counter also tells a host that lost a write's response whether it landed. There is
    no round to open without a WARD Manager; the device moves only by `WardCatchUp`."""
    from trezor.messages import WardSyncAck

    from .common import require_initialized
    from .keys import derive_ward_id
    from .root import get_counter

    require_initialized()
    return WardSyncAck(ward_id=await derive_ward_id(), counter=await get_counter())
