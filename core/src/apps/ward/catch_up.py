from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from trezor.messages import WardCatchUp, WardCatchUpAck


async def catch_up(msg: WardCatchUp) -> WardCatchUpAck:
    """Follow this wallet's own chain to a head the host names, and persist it.

    The walk runs back from the named head and must land exactly on the stored head, every link
    authorised by a device of this wallet, so the head is genuine and descends from what this
    device holds. With no WARD Manager there is nothing else to attest a head, so the chain alone
    decides and the head is always persisted: it is how the stored head moves at all, writes
    included. Neither the walk nor anything else says the head is the latest.

    A head below the stored counter is an attempt to serve this device an older tree, and is
    refused before anything else is checked.
    """
    from trezor import log
    from trezor.messages import WardCatchUpAck
    from trezor.wire import DataError

    from .adopt import persist_caught_up
    from .attest import same_root
    from .common import require_initialized
    from .keys import derive_k_auth, derive_ward_id
    from .root import get_counter, get_root
    from .verify_chain import walk_back

    require_initialized()

    stored_counter = await get_counter()
    stored_root = await get_root()
    to_counter = msg.to_counter
    to_root = msg.to_root or None
    ward_id = await derive_ward_id()

    if to_counter < stored_counter:
        log.info(
            __name__,
            "catch-up REFUSED: the host offered head #%d, older than the stored #%d",
            to_counter,
            stored_counter,
        )
        raise DataError(
            "WARD: the host offered head #%d, older than this device's #%d"
            % (to_counter, stored_counter)
        )
    if stored_root is None and stored_counter != 0:
        raise DataError("WARD: no trusted root to catch up from")

    reverts = 0
    crossed = []
    if to_counter == stored_counter:
        if not same_root(to_root, stored_root):
            log.info(
                __name__,
                "catch-up REFUSED: another root at the stored counter #%d",
                stored_counter,
            )
            raise DataError("WARD: the host offered another tree at this device's own counter")
    else:
        # Never adopted anything: the only state at counter 0 is the empty tree.
        landed, crossed, reverts, _above = await walk_back(
            await derive_k_auth(),
            ward_id,
            to_counter,
            to_root,
            stored_counter,
        )
        if not same_root(landed, stored_root):
            log.info(
                __name__,
                "catch-up REFUSED: head #%d does not descend from the stored #%d",
                to_counter,
                stored_counter,
            )
            raise DataError("WARD: that head does not descend from this device's head")

    await persist_caught_up(to_counter, to_root, crossed)
    log.info(
        __name__,
        "caught up: #%d -> #%d (%d revert(s) crossed), persisted",
        stored_counter,
        to_counter,
        reverts,
    )
    return WardCatchUpAck(counter=to_counter, reverts_crossed=reverts or None, persisted=True)
