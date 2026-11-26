# F6 Firmware freshness and latest counter

**Schedule:** 19 working days, 2027-02-23 to 2027-03-19. Back to the [task index](index.md).

The Trezor persists a trusted head for each wallet and learns from the WARD Manager whether that
head is current.

## F6.1 Implement durable per-wallet trusted heads

Persist each wallet's trusted root and counter across device restarts.

## F6.2 Implement nonce-bound WM attestation verification

Validate WARD Manager signatures, and bind returned heads to the device's fresh challenge.

## F6.3 Sign wallet-authorized transitions for the WM

Sign proposed state transitions, so the WARD Manager can verify the wallet's authorization.

## F6.4 Implement synchronized head reconciliation

Reconcile the local trusted state with the verified manager head before synchronized operations.

## F6.5 Reject stale counters, roots and attestations

Reject outdated state and reused attestations without changing the trusted wallet head.

## F6.6 Verify atomic updates and power-loss recovery

Interrupt state writes and restart the device, then verify that the root and counter stay
consistent.

## Related

- Docs: [WARD Manager](../ward_manager.md), [what a verified read means](../threat_model.md#what-a-verified-read-means)
- Code on `ward-draft`: `core/src/apps/ward/root.py`, `core/src/storage/ward.py`, `attest.py`,
  `sync.py`, `round.py`, `reconcile.py`, `transition.py`
