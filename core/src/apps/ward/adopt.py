"""Moving the stored head: settle the queued writes it lands, then persist it."""


async def persist_caught_up(
    counter: int,
    root: bytes | None,
    landed_commits: list,
) -> None:
    """Move the STORED head to one `catch_up` reached along this wallet's own chain.

    Settles queued writes first, since the walk crossed their authorisations, then persists the
    head and carries the session's live retry token across.
    """
    from trezor.wire import DataError

    from . import round as sync_round
    from .offline_store import reconcile_pending
    from .root import get_counter, set_root

    before = await get_counter()
    await reconcile_pending(counter, root, landed_commits=landed_commits)
    if not await set_root(root, counter):
        raise DataError(
            "WARD: no root slot for this wallet; eight already hold one, so this one can only be used offline"
        )
    sync_round.settle_retry(before, counter, landed_commits)
