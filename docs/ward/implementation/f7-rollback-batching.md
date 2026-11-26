# F7 Rollback and batching

**Schedule:** 28 working days, 2027-03-22 to 2027-04-28. Back to the [task index](index.md).

Queued edits are published in batches, and an earlier state can be restored or recovered under user
control.

## F7.1 Implement persistent pending edit management

Store pending edits separately from the committed state, and retain them across restarts.

## F7.2 Prepare and validate batch transitions

Group edits into a batch, and validate the resulting state before requesting authorization.

## F7.3 Implement batch confirmation and cancellation

Confirm or cancel prepared batches, preserving the right committed and pending state.

## F7.4 Authorize reverts with monotonic counters

Restore an earlier authorized state through a new transition with an increasing counter.

## F7.5 Implement fork and missing-history recovery

Recover from divergent or unavailable history while preserving the device's trusted anchor.

## F7.6 Protect recovery against authorization replay

Bind recovery authorization to the intended state, and reject reused authorization.

## F7.7 Test interrupted batches, reverts and recovery

Exercise interruption and restart during batches, reverts and recovery, and check the retained
state.

## Related

- Docs: [counter rules](../ward_transitions.md#why-commits-count-changes-and-reverts-count-one),
  [recovering manager history](../ward_roll_forward.md),
  [reverting and rejoining](../ward_roll_forward.md#reverting-and-rejoining),
  [recovery after data loss in Evolu](../ward-trie.md#recovery-after-data-loss-in-evolu)
- Code on `ward-draft`: `core/src/apps/ward/offline_store.py`, `flush_queue.py`, `rollback.py`,
  `rejoin.py`, `roll_forward.py`
