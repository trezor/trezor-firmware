from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from trezor.messages import WardIngestAttestation, WardIngestAttestationAck


async def ingest(msg: WardIngestAttestation) -> WardIngestAttestationAck:
    """Verify the WM's attestation of the transition that reached the current head.

    Establishes freshness only and adopts nothing: the WM signs roots in the clear, so only a
    link or chain folded later (`reconcile`, `verify_chain`) ties the head to this wallet.

    A HEAD BELOW THIS DEVICE'S is refused: the stored counter is the anti-rollback floor. The
    one exemption is the exact demotion the user approved (`WardRollback`).
    """
    from trezor import log
    from trezor.messages import WardIngestAttestationAck
    from trezor.wire import DataError

    from . import round as sync_round
    from .adopt import verify_attested
    from .common import require_initialized
    from .root import get_counter

    require_initialized()

    from_counter, from_root, counter, root = await verify_attested(msg)

    # Anti-rollback floor. The one exemption is the exact demotion the user approved, from the
    # head they approved it at (`round.demotion_matches`).
    stored = await get_counter()
    if counter < stored and not sync_round.demotion_matches(
        stored, from_counter, from_root, counter, root
    ):
        log.info(
            __name__,
            "freshness: WM signature over #%d -> #%d and this round's nonce verified;"
            " below the stored #%d: refused",
            from_counter,
            counter,
            stored,
        )
        raise DataError(
            "WARD: the WM's head #%d is below this device's #%d" % (counter, stored)
        )

    sync_round.set_attested(from_counter, from_root, counter, root)
    log.info(
        __name__,
        "freshness: WM signature over #%d -> #%d and this round's nonce verified;"
        " not below the stored #%d: the round is attested",
        from_counter,
        counter,
        stored,
    )
    return WardIngestAttestationAck(counter=counter)
