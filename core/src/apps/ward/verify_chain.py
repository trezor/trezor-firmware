from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from buffer_types import AnyBytes
    from collections.abc import Awaitable, Callable

    from trezor.messages import (
        WardAdoptAck,
        WardChainLink,
        WardChainLinkAck,
        WardChainRequest,
        WardVerifyChain,
    )

# Sanity bound on a padding host (~77 links fit the 8704-byte buffer); the walk's real bound is
# the counter distance.
_MAX_LINKS_PER_ACK = 128


async def verify_chain(msg: WardVerifyChain) -> WardAdoptAck:
    """Adopt the head this request's attestation names, by proving this device's head is an
    ANCESTOR of it.

    The attestation is verified first (`adopt.attest_round`). A WM head below this device's is not
    adopted: the ack says `wm_behind`. The demotion the user approved is adopted by the one link
    into it, which must verify; every other head by the walk back to this device's own.

    The walk runs BACKWARDS from the attested head, so every link's `to` end is pinned by a state
    already established (ultimately by the WM's signature) and an orphaned link -- one a host kept
    from a write the WM never accepted -- cannot enter. Links are pulled one ack at a time, so the
    distance is unbounded; nothing is persisted until the walk completes.
    """
    from trezor.messages import WardAdoptAck
    from trezor.wire import DataError

    from . import round as sync_round
    from .adopt import adopt, attest_round
    from .attest import same_root
    from .common import require_initialized
    from .keys import derive_k_auth, derive_ward_id
    from .root import get_counter, get_root

    require_initialized()

    if msg.fork_counter is not None:
        from .rejoin import rejoin

        return await rejoin(msg)

    step = await attest_round(msg)
    if step is None:
        return WardAdoptAck(counter=await get_counter(), wm_behind=True)

    ward_id = await derive_ward_id()
    k_auth = await derive_k_auth()

    # Anchored on this round's attestation; the host names nothing.
    anchor_from_counter, anchor_from_root, anchor_counter, anchor_root = attested_step(
        "verify against"
    )

    target_counter = await get_counter()
    target_root = await get_root()

    if sync_round.demotion_matches(target_counter, *step):
        # The demotion the user approved: its predecessor need not be this device's head, so only
        # the link into the attested head is pulled -- and it still has to verify.
        _landed, crossed, reverts, _above = await walk_back(
            k_auth,
            ward_id,
            anchor_counter,
            anchor_root,
            anchor_from_counter,
            expect_from=(anchor_from_counter, anchor_from_root),
        )
        # The one link crossed is the revert the user just approved here: nothing to warn about.
        sync_round.clear_demotion()
        # Not every link out of the stored head, so the retry token is not carried across.
        await adopt(
            anchor_counter, anchor_root, landed_commits=crossed, complete_evidence=False
        )
        return WardAdoptAck(
            counter=anchor_counter, new_root=anchor_root, reverts_crossed=reverts
        )

    if anchor_counter < target_counter:
        raise DataError("WARD: the anchored head is behind this device")

    running_root, crossed, reverts, _above = await walk_back(
        k_auth,
        ward_id,
        anchor_counter,
        anchor_root,
        target_counter,
        expect_from=(anchor_from_counter, anchor_from_root),
    )

    # Same counter but a different root is a fork; a WM that lost history is the rejoin's case.
    if not same_root(running_root, target_root):
        raise DataError(
            "WARD: the chain does not descend from this device's head; if the WM lost history, rejoin (fork_counter)"
        )

    if __debug__:
        from trezor import log

        log.debug(
            __name__,
            "chain: %d links to counter %d, %d of them reverts",
            len(crossed),
            anchor_counter,
            reverts,
        )

    # Before `adopt`, which spends the approval this asks about.
    unapproved = unapproved_reverts(k_auth, ward_id, crossed, reverts)

    # Settled by the transitions actually crossed, not by the counter.
    await adopt(anchor_counter, anchor_root, landed_commits=crossed)

    if unapproved:
        await warn_reached_by_revert(unapproved)

    return WardAdoptAck(
        counter=anchor_counter, new_root=anchor_root, reverts_crossed=reverts
    )


def unapproved_reverts(
    k_auth: bytes, ward_id: bytes, crossed: list, reverts: int
) -> int:
    """How many of the `reverts` crossed the user did NOT approve on this device in this session.

    A walk reports the REVERT links it crossed, not who made them. The revert this session
    approved (`round.approved_revert`) is the only one known to be this user's decision here, and
    `crossed` holds every crossed link's `auth_commit`, so it is recognised by its own MAC.
    """
    from . import round as sync_round
    from .transition import TAG_REVERT, auth_commit

    own = sync_round.approved_revert() if reverts else None
    if own is not None and auth_commit(k_auth, ward_id, *own, TAG_REVERT) in crossed:
        return reverts - 1
    return reverts


async def warn_reached_by_revert(reverts: int) -> None:
    """Tell the user the head just adopted was reached across `reverts` REVERT transitions.

    Informational, not a gate: each revert was approved under a hold -- on another device, or on
    this one in an earlier session -- and declining would only leave this device unable to sync.
    The count is of reverts, not of the changes they discarded: a link does not carry the counter
    its restored root came from, so the device cannot count those. Not shown for the revert the
    user approved here in this session (`unapproved_reverts`).
    """
    from trezor.ui.layouts import show_warning

    # Content only: `subheader` renders as a button label on delizia.
    await show_warning(
        "ward_chain_revert",
        f"Changes were discarded by {reverts} revert(s) since this device last synced. This is now the wallet's state.",
    )


def attested_step(what: str) -> "tuple[int, AnyBytes | None, int, AnyBytes | None]":
    """This round's attested step `(from_counter, from_root, to_counter, to_root)`, roots in app
    form (the empty tree as None)."""
    from .adopt import require_attested_round
    from .attest import app_root

    from_counter, from_root, counter, root = require_attested_round(what)
    return from_counter, app_root(from_root), counter, app_root(root)


async def walk_back(
    k_auth: bytes,
    ward_id: bytes,
    start_counter: int,
    start_root: "AnyBytes | None",
    stop_counter: int,
    expect_from: "tuple | None" = None,
    *,
    collect_commits: bool = True,
    wanted_commits: "set[bytes] | None" = None,
    pull: "Callable[[WardChainRequest], Awaitable[WardChainLinkAck]] | None" = None,
    verify_acceptance: "Callable[[WardChainLink], None] | None" = None,
) -> "tuple[AnyBytes | None, list, int, tuple | None]":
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
        raise DataError(f"WARD: the chain does not land on counter {stop_counter}")
    return root, crossed, reverts, above
