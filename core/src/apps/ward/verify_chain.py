from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from trezor.messages import (
        WardChainLink,
        WardChainLinkAck,
        WardChainRequest,
    )

# Sanity bound on a padding host (~77 links fit the 8704-byte buffer); the walk's real bound is
# the counter distance.
_MAX_LINKS_PER_ACK = 128


async def walk_back(
    k_auth: bytes,
    ward_id: bytes,
    start_counter: int,
    start_root: "bytes | None",
    stop_counter: int,
    expect_from: "tuple | None" = None,
    *,
    collect_commits: bool = True,
    wanted_commits: "set[bytes] | None" = None,
    pull: "Callable[[WardChainRequest], Awaitable[WardChainLinkAck]] | None" = None,
    verify_acceptance: "Callable[[WardChainLink], None] | None" = None,
) -> "tuple[bytes | None, list, int, tuple | None]":
    """Walk authorised links BACK from `(start_counter, start_root)` down to `stop_counter`,
    pulling them from the host one ack at a time.

    Returns `(root_at_stop, crossed, reverts, above)`: the root reached (the caller compares it),
    every crossed `auth_commit` newest first, the REVERT count, and the `(counter, root)` one
    step above the stop (None if no step was taken). `expect_from` pins the first link's
    predecessor. Each request names the exact `(counter, root)` wanted and
    `verify_chain_step_back` refuses a link ending elsewhere, so batching has no security content.
    Callers that only need ancestry can disable `collect_commits` to keep `crossed` empty.
    Callers can limit settlement evidence to `wanted_commits` or supply another transport.
    The walk must land EXACTLY on `stop_counter`: roots repeat, so a batch link jumping over the
    stop could otherwise "arrive" at a state the walk never passed through.
    """
    from trezor.messages import WardChainLinkAck, WardChainRequest
    from trezor.wire import DataError, context

    from .attest import same_root
    from .transition import link_of, verify_chain_step_back

    counter, root = start_counter, start_root
    crossed = []
    reverts = 0
    above = None
    while counter > stop_counter:
        request = WardChainRequest(to_counter=counter, to_root=root)
        if pull is None:
            ack = await context.call(request, expected_type=WardChainLinkAck)
        else:
            ack = await pull(request)
        if not ack.links:
            raise DataError("WARD: the host cannot continue the chain")
        if len(ack.links) > _MAX_LINKS_PER_ACK:
            raise DataError("WARD: too many links in one ack")
        for link in ack.links:
            above = (counter, root)
            counter, root, reverted = verify_chain_step_back(
                k_auth, ward_id, counter, root, link_of(link)
            )
            # AFTER the MAC verified, never before: an unverified commitment is a host's claim.
            if expect_from is not None:
                if counter != expect_from[0] or not same_root(root, expect_from[1]):
                    raise DataError(
                        "WARD: the first link does not begin at the attested predecessor"
                    )
                expect_from = None
            if verify_acceptance is not None:
                verify_acceptance(link)
            if collect_commits and (
                wanted_commits is None or link.auth_commit in wanted_commits
            ):
                crossed.append(link.auth_commit)
            if reverted:
                reverts += 1
            # Never fold below the stop; overshooting is refused below.
            if counter <= stop_counter:
                break
        del ack
    if counter != stop_counter:
        raise DataError("WARD: the chain does not land on counter %d" % stop_counter)
    return root, crossed, reverts, above
