from micropython import const
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from trezor.messages import WardCatchUp, WardCatchUpAck

# Links one WardChainLinkAck may carry: a bound on what one host message makes the device check.
_MAX_LINKS_PER_ACK = const(64)


async def catch_up(msg: WardCatchUp) -> WardCatchUpAck:
    """Follow this wallet's own chain to a head the host names, and keep it.

    The walk runs BACK from the named head, one authorised link at a time, and must land exactly
    on the stored head (genesis, the empty tree, for a device that never stored one): every link
    is a transition a device of this wallet authorised with K_auth, so the head is genuine and
    descends from what this device holds. This is how a device adopts changes another device of
    the wallet made. Nothing says the head is the latest -- a host can withhold later changes --
    which is what the WARD Manager's attestations (F6) add.

    A head below the stored counter is an attempt to serve this device an older tree, and is
    refused before anything else is checked.
    """
    from trezor import log
    from trezor.messages import WardCatchUpAck, WardChainLinkAck, WardChainRequest
    from trezor.wire import DataError, context

    from apps.common.seed import raise_if_not_initialized

    from .attest import same_root
    from .entries import head
    from .keys import derive_k_auth, derive_ward_id
    from .root import set_root
    from .transition import link_of, verify_chain_step_back

    raise_if_not_initialized()
    stored_root, stored_counter = await head()
    to_counter, to_root = msg.to_counter, msg.to_root or None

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
    if to_counter == stored_counter:
        if not same_root(to_root, stored_root):
            raise DataError(
                "WARD: the host offered another tree at this device's own counter"
            )
        return WardCatchUpAck(counter=to_counter)

    k_auth, ward_id = await derive_k_auth(), await derive_ward_id()
    counter, root = to_counter, to_root
    while counter > stored_counter:
        ack = await context.call(
            WardChainRequest(to_counter=counter, to_root=root), WardChainLinkAck
        )
        if not ack.links:
            raise DataError("WARD: the host cannot continue the chain")
        if len(ack.links) > _MAX_LINKS_PER_ACK:
            raise DataError("WARD: too many links in one ack")
        for link in ack.links:
            if counter <= stored_counter:
                raise DataError("WARD: links past the stored head")
            counter, root, _revert = verify_chain_step_back(
                k_auth, ward_id, counter, root, link_of(link)
            )
    # EXACTLY on the stored head: roots repeat, so a batch link jumping over it could otherwise
    # "arrive" at a state the walk never passed through
    if counter != stored_counter or not same_root(root, stored_root):
        log.info(
            __name__,
            "catch-up REFUSED: head #%d does not descend from the stored #%d",
            to_counter,
            stored_counter,
        )
        raise DataError("WARD: that head does not descend from this device's head")
    if not await set_root(to_root, to_counter):
        raise DataError("WARD: no slot left for this wallet's head")
    log.info(
        __name__, "caught up along the chain: #%d -> #%d", stored_counter, to_counter
    )
    return WardCatchUpAck(counter=to_counter)
