"""What every route into a new head has in common: verifying the WM's attestation against the
round (`attest_round`), and adopting the head.

The route-specific proof (verify_chain's backward walk, rejoin's two, rollback's single link
`verify_inbound_link`) stays with each handler.
"""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from buffer_types import AnyBytes

    from trezor.messages import WardRollback, WardRollForward, WardVerifyChain


async def verify_round_attestation(
    from_counter: "int | None",
    from_root: "AnyBytes | None",
    to_counter: "int | None",
    to_root: "AnyBytes | None",
    timestamp: int,
    signature: "AnyBytes | None",
) -> "tuple[int, AnyBytes, int, AnyBytes]":
    """Check a WM attestation against the OPEN round, and return the transition it names.

    Applies no counter rule (callers want opposite ones) and adopts nothing. Returns both roots in
    preimage form. Latches the WM head `(to_counter, to_root, timestamp)` once the signature
    verifies, even if the caller then refuses the attestation.

    A WM whose register went back (backup restore, lost state) attests its restored head like any
    other; the device's counter floor is what refuses it. See docs/ward/gaps.md.
    """
    from trezor.wire import DataError

    from . import round as sync_round
    from .attest import root_or_empty, same_root, verify_attestation
    from .keys import derive_ward_id
    from .transition import MAX_BATCH

    ctx = sync_round.get()
    if ctx is None:
        raise DataError("no sync round in progress")
    _state, nonce, _fc, _fr, _tc, _tr = ctx

    if to_counter is None or from_counter is None or signature is None:
        raise DataError("both ends of the transition and wm_signature are required")
    for r in (from_root, to_root):
        if r is not None and len(r) != 32:
            raise DataError("attested roots must be 32 bytes")

    # A step advances by 1..MAX_BATCH; genesis attests itself.
    if to_counter == 0:
        if from_counter != 0 or not same_root(from_root, to_root):
            raise DataError("WARD: counter 0 must attest itself")
    elif not 1 <= to_counter - from_counter <= MAX_BATCH:
        raise DataError(
            "WARD: an attested transition advances the counter by 1 to MAX_BATCH"
        )

    if not verify_attestation(
        await derive_ward_id(),
        nonce,
        from_counter,
        from_root,
        to_counter,
        to_root,
        timestamp,
        signature,
    ):
        raise DataError("WM attestation verification failed")

    sync_round.set_wm_head(to_counter, root_or_empty(to_root), nonce, timestamp)
    # The timestamp is signed but not checked here: anti-replay is the counter's job. `adopt`
    # persists it for display.
    return from_counter, root_or_empty(from_root), to_counter, root_or_empty(to_root)


async def verify_attested(
    msg: "WardVerifyChain | WardRollback | WardRollForward",
) -> "tuple[int, AnyBytes, int, AnyBytes]":
    """`verify_round_attestation` over a message carrying the attestation's fields by name."""
    return await verify_round_attestation(
        msg.from_counter,
        msg.from_root or None,
        msg.to_counter,
        msg.to_root or None,
        msg.timestamp or 0,
        msg.wm_signature,
    )


async def attest_round(
    msg: "WardVerifyChain",
) -> "tuple[int, AnyBytes, int, AnyBytes] | None":
    """Verify the attestation an adoption request carries, and attest the round with it.

    Returns the attested step `(from_counter, from_root, to_counter, to_root)`, roots in preimage
    form. None when the WM's head is BELOW this device's and is not the demotion the user approved
    (`round.demotion_matches`): the WM's register went back (a restored backup, a failover onto a
    stale replica). Nothing can be adopted from such a round; it is marked for WardRollForward.
    Establishes freshness only: the route's own proof ties the head to this wallet.
    """
    from trezor import log

    from . import round as sync_round
    from .root import get_counter

    from_counter, from_root, counter, root = await verify_attested(msg)

    # Anti-rollback floor. The one exemption is the exact demotion the user approved, from the
    # head they approved it at.
    stored = await get_counter()
    if counter < stored and not sync_round.demotion_matches(
        stored, from_counter, from_root, counter, root
    ):
        ctx = sync_round.get()
        assert ctx is not None  # verify_attested refused a missing round
        sync_round.set_roll_forward(
            sync_round.ROLL_FORWARD_DETECTED, ctx[1], counter, root
        )
        log.info(
            __name__,
            "freshness: WM signature over #%d -> #%d and this round's nonce verified;"
            " below the stored #%d: the WM is behind, nothing adopted",
            from_counter,
            counter,
            stored,
        )
        return None

    sync_round.set_attested(from_counter, from_root, counter, root)
    log.info(
        __name__,
        "freshness: WM signature over #%d -> #%d and this round's nonce verified;"
        " not below the stored #%d: the round is attested",
        from_counter,
        counter,
        stored,
    )
    return from_counter, from_root, counter, root


def require_attested_round(what: str) -> "tuple[int, bytes, int, bytes]":
    """The transition this round attested, or refuse: only an ATTESTED round may be adopted."""
    from trezor.wire import DataError

    from . import round as sync_round

    attested = sync_round.get_attested()
    if attested is None:
        raise DataError("no attested sync round to " + what)
    return attested


async def verify_inbound_link(
    from_counter: int,
    from_root: "AnyBytes | None",
    to_counter: int,
    to_root: "AnyBytes | None",
    supplied: "AnyBytes | None",
    subject: str = "attested head",
) -> bool:
    """Require that a device of this wallet authorised the attested step; return whether it was
    a REVERT. The host supplies only the MAC -- every operand comes from the attestation. Proves
    the wallet took this step, not that it descends from this device's head (`verify_chain` does).
    Counter 0 has no link, so a supplied one is refused.
    """
    from trezor.wire import DataError

    from .attest import EMPTY_ROOT, root_or_empty
    from .keys import derive_k_auth, derive_ward_id
    from .transition import link_kind

    if to_counter == 0:
        if supplied is not None:
            raise DataError("WARD: counter 0 has no transition into it")
        if root_or_empty(to_root) != EMPTY_ROOT:
            raise DataError("WARD: counter 0 must be the empty tree")
        return False

    if supplied is None:
        raise DataError("WARD: the link into the " + subject + " is required")

    return link_kind(
        await derive_k_auth(),
        await derive_ward_id(),
        (from_counter, from_root, to_counter, to_root, supplied),
        "WARD: the link into the " + subject + " is not authorised",
    )


async def adopt(
    counter: int,
    root: AnyBytes | None,
    landed_commits: "list | None" = None,
    *,
    complete_evidence: bool = True,
) -> None:
    """Take the head: settle queued writes, persist it, latch online, close the round.

    The order is the contract: settle claims before the head moves past them; refuse if the root
    was not persisted (a missing root would read as "nothing written" and disable proof checks);
    only then latch online; finally close the round so the attestation cannot be replayed.
    `landed_commits` lists the transitions the caller proved it crossed -- see
    `offline_store.reconcile_pending`. `complete_evidence` is False when that list is not every
    link out of the stored head (a filtered walk, or a rejoin that walked another branch); the
    session's live retry token is then dropped rather than carried across.
    """
    from trezor.wire import DataError

    from . import round as sync_round
    from .attest import same_root
    from .offline_store import reconcile_pending
    from .root import get_counter, set_root

    before = await get_counter()

    # Before `set_root`: settlement reads the head being replaced.
    await reconcile_pending(counter, root, landed_commits=landed_commits)

    # When the WM vouched for this head: the attestation's timestamp, its clock at signing. Every
    # adoption follows one, so a mismatch is a caller bug; it then stores no timestamp rather than
    # another head's.
    timestamp = None
    seen = sync_round.wm_head()
    if seen is not None and seen[0] == counter and same_root(seen[1], root):
        timestamp = seen[3]

    if not await set_root(root, counter, timestamp):
        raise DataError(
            "WARD: no root slot for this wallet; eight already hold one, so this one can only be used offline"
        )

    sync_round.settle_retry(
        before, counter, (landed_commits or []) if complete_evidence else None
    )
    sync_round.mark_online()
    # an attested head supersedes any head this session caught up to without the WM
    sync_round.clear_provisional()

    # Any adoption spends a pending demotion consent: it was given for a descent from the old head.
    sync_round.clear_demotion()
    sync_round.clear()


async def persist_caught_up(
    counter: int,
    root: AnyBytes | None,
    landed_commits: list,
    timestamp: int | None,
) -> None:
    """Move the STORED head to one `catch_up` reached without a live attestation.

    Only where the deployment or the user allows it (see `catch_up`). Settles queued writes as
    `adopt` does, since the walk crossed their authorisations, and persists the head with the WM's
    timestamp for it when there is one. NOT ONLINE: no WM attested it in this session, so reads
    still carry the freshness warning and writes still need a sync -- unless there is no WM at all.
    """
    from trezor.wire import DataError

    from . import round as sync_round
    from .offline_store import reconcile_pending
    from .root import get_counter, set_root

    before = await get_counter()
    await reconcile_pending(counter, root, landed_commits=landed_commits)
    if not await set_root(root, counter, timestamp):
        raise DataError(
            "WARD: no root slot for this wallet; eight already hold one, so this one can only be used offline"
        )
    sync_round.settle_retry(before, counter, landed_commits)
    sync_round.clear_provisional()
