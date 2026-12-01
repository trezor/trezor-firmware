"""What every route into a new head has in common: verifying the WM's attestation against the
round, verifying the link into the attested head, and adopting it.

The route-specific proof (reconcile's single link, verify_chain's backward walk) stays with each
handler; `verify_inbound_link` and `adopt` are separate because reconcile checks between them.
"""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from trezor.messages import WardIngestAttestation, WardRollback, WardRollForward


async def verify_round_attestation(
    from_counter: "int | None",
    from_root: "bytes | None",
    to_counter: "int | None",
    to_root: "bytes | None",
    timestamp: int,
    signature: "bytes | None",
    *,
    write_session: "bytes | None" = None,
) -> "tuple[int, bytes, int, bytes]":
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
    from .transition import MAX_BATCH
    from .keys import derive_ward_id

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
        raise DataError("WARD: an attested transition advances the counter by 1 to MAX_BATCH")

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

    sync_round.set_wm_head(
        to_counter, root_or_empty(to_root), write_session or nonce, timestamp
    )
    # The timestamp is signed but not checked here: anti-replay is the counter's job. `adopt`
    # persists it for display.
    return from_counter, root_or_empty(from_root), to_counter, root_or_empty(to_root)


async def verify_attested(
    msg: "WardIngestAttestation | WardRollback | WardRollForward",
) -> "tuple[int, bytes, int, bytes]":
    """`verify_round_attestation` over a message carrying the attestation's fields by name."""
    return await verify_round_attestation(
        msg.from_counter,
        msg.from_root or None,
        msg.to_counter,
        msg.to_root or None,
        msg.timestamp or 0,
        msg.wm_signature,
    )


def require_attested_round(what: str) -> "tuple[int, bytes, int, bytes]":
    """The transition this round attested, or refuse: only an ATTESTED round may be adopted."""
    from trezor.wire import DataError

    from . import round as sync_round

    attested = sync_round.get_attested()
    if attested is None:
        raise DataError("no attested sync round to " + what)
    return attested
