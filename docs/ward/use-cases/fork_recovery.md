# Recovering from a fork

## Summary

A fork is two histories of the same wallet that share a state K and then diverge: each holds a
different change at some counter after K. The Trezor never silently follows another branch: on a
sync it adopts a head only if that head's history leads back exactly to the head it stored
([F4.2](../implementation/f4-chain-history.md#f42-verify-the-transition-chain)).

- **MVP (no manager):** the device detects a fork and refuses to sync, and today stays refused. The
  proposed recovery: the user confirms adopting the host's proposed head, which the device verifies
  from genesis.
- **Post-MVP (with the WARD Manager):** neither MVP scenario can fork. The manager accepts one
  successor per head, and a device writes only on the head the manager attests. Only a manager
  restored from a backup can fork.

```mermaid
flowchart LR
    K["K: last common state"] --> A1["K+1 (this Trezor)"] --> A2["N: this Trezor's head"]
    K --> B1["K+1' (other writer)"] --> B2["N': other head"]
```

## How a fork happens

| Cause | MVP | With the manager |
| --- | --- | --- |
| Two hosts each accept a write from the same head | Fork, even with one Trezor ([single device](issues/fork_single_device.md)) | Lost race, not a fork: the manager accepts one successor and the loser offers its change again ([competing writers](../ward_transitions.md#competing-writers)) |
| Two Trezors write at the same time on different hosts | Fork ([two devices](issues/fork_two_devices.md)) | Lost race, as above |

## MVP: detect, then adopt the proposed head

A fork needs two writers that cannot see each other's steps:
[two Trezors on unsynchronized hosts](issues/fork_two_devices.md), or
[one Trezor whose interrupted write is offered again on another host](issues/fork_single_device.md).
Below, Trezor A holds head 6 and its host proposes 7′:

```mermaid
flowchart LR
    G["0: genesis"] --> S["5: shared head"]
    S -->|"Trezor A on host 1"| A6["6: change by A"]
    S -->|"Trezor B on host 2"| B6["6′"] --> B7["7′: proposed head"]
```

**Detection.** Walking back along the transitions from the offered head reaches the stored counter
with another root: 7′ → 6′ lands on counter 6 at root 6′, not on A's head 6
([corner cases](../implementation/f4-chain-history.md#offline-and-transport-corner-cases)). The
device refuses the sync ("that head does not descend from this device's head") and keeps its
state. With the manager, wardd reports the divergence to Suite
([H5](../implementation/h5-wardd-online-sync.md)); without one, Suite sees only the refusal.

**Recovery (proposed).** The user asks to adopt the proposed head 7′:

1. The device verifies every step from genesis to 7′, each authorized by this wallet. Without a
   manager it knows no state both branches share, so it cannot start from 5.
2. It shows both heads and adopts 7′ after a hold.
3. Step 6 is left on a dead branch. It is entered again, or
   [re-added](dead_branch_recovery.md) once that exists. Unpublished queued changes stay queued
   and are checked value by value against 7′
   ([offline conflict resolution](offline_conflict_resolution.md)).

The walk from genesis proves that 7′ is genuine history of this wallet, not that it is the latest.
Without a manager, the user decides which branch to keep.

## Post-MVP: with the WARD Manager

Every write lands only when the manager accepts it, and the manager accepts one successor per head
([competing writers](../ward_transitions.md#competing-writers)). A device writes only on a head the
manager attested in a live session, never on a head a host merely stores. Neither MVP scenario can
fork.

### Two Trezors on unsynchronized hosts: cannot fork

Trezor A's step 5 → 6 reaches the manager first. When host 2 submits 5 → 6′, the manager refuses
it because its head is no longer 5; if host 2 cannot reach the manager at all, nothing is
published. Either way B's change stays queued on B. On the next sync the manager attests head 6.
Once host 2 has the record of step 6, B adopts it, checks its queued change against 6 and publishes
it as 7 ([offline conflict resolution](offline_conflict_resolution.md)). Until then B waits, or the
user reverts to an attested state
([F8.4](../implementation/f8-rollback-batching.md#f84-authorize-reverts-with-monotonic-counters)).

### One Trezor, interrupted write: cannot fork

The manager decides which step lands, not the host that stored it:

- **Host 1 submitted step 6 before going offline.** The manager is at 6. On host 2 the device syncs
  first and may write only on 6, so it cannot offer 5 → 6″. It adopts 6 once host 2 has the
  record, which settles the queued change.
- **Host 1 went offline before submitting.** The manager is still at 5. On host 2 a new session
  replaces the old one and the retry 5 → 6″ lands. Step 6, uploaded later by host 1, can no longer
  land: its session is gone and 5 is no longer the head
  ([sessions](../ward_transitions.md#sessions)). It stays a row outside the history.

### Manager restored from a backup: can fork

Histories can still diverge when the manager itself loses state. A manager restored from an older
backup is back at an older head, while some Trezor holds a later one. If another device writes on
the old head before the missing steps are rolled forward, the manager accepts it
([manager restore](issues/fork_manager_restore.md)). Before such a write, the device with the later
head helps the manager [roll forward](../ward_roll_forward.md); after it, the user
[rejoins](../ward_roll_forward.md#reverting-and-rejoining) the manager's branch
([F8.5](../implementation/f8-rollback-batching.md#f85-implement-fork-and-missing-history-recovery))
once its head reaches the device's counter. While it is below, the device answers `wm_behind`
and refuses a rejoin.

## Related

- [Competing writers](../ward_transitions.md#competing-writers) and
  [sessions](../ward_transitions.md#sessions)
- [Recovery gaps](../gaps.md#3-recovery-availability-and-stranded-devices)
