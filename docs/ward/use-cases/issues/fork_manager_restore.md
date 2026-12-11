# Post-MVP fork: WARD Manager restored from a backup

## Summary

With a manager, ordinary writers cannot fork a wallet's history
([fork recovery](../fork_recovery.md#post-mvp-with-the-ward-manager)). The manager itself can: a
restore from backup puts its register back to an older head M while some Trezor holds N > M. If
another device writes on M before the missing steps are rolled forward, the manager accepts it and
the histories diverge.

```mermaid
flowchart LR
    G["0: genesis"] --> S["5: head in the backup"]
    S -->|"before the restore"| A6["6"] --> A7["7: Trezor A"]
    S -->|"Trezor B, after the restore"| B6["6′: manager head"]
```

## How it happens

Trezor A and the manager are at 7. The manager's backup holds 5. Trezor B last synced at 5, and its
host has records only up to 5 because host 1 has not uploaded 6 and 7 yet.

```mermaid
sequenceDiagram
    participant TA as Trezor A
    participant H1 as Host 1
    participant W as WARD Manager
    participant H2 as Host 2
    participant TB as Trezor B
    Note over TA,W: Trezor A and the manager at 7
    Note over W: Restored from a backup taken at 5
    TB->>H2: Sync
    H2->>W: Open a session
    W-->>TB: Attest head 5 (via host 2)
    Note over TB: Head 5 is its own: nothing looks wrong
    TB->>H2: Approve a change: step 5 → 6′
    H2->>W: Submit 5 → 6′
    W-->>H2: Accept, head 6′
    TA->>H1: Sync
    W-->>TA: Attest head 6′ (via host 1)
    Note over TA: 6′ is below its head 7: wm_behind, nothing adopted
```

A restore voids every session and, in the [manager design](../../ward_manager.md), raises the
deployment generation, but attestations do not carry the generation. Trezor B and a replacement Trezor therefore cannot tell a restored head
from a current one ([accepted limitation](../../threat_model.md#accepted-security-limitations)).
Whether the fork happens is a race between the first new write and the roll-forward of 6 and 7.

A device that persisted a cached attestation of 7 while offline is in the same position as
Trezor A ([verified read](../../threat_model.md#what-a-verified-read-means)).

## What the devices present today

| Device and situation | The device shows | The user can |
| --- | --- | --- |
| Trezor A at 7, manager at 5 | "Restore WARD history": the manager's head 5, the device's 7, the changes to sign again, and that the manager was restored to an earlier state | Confirm to roll forward; the host resubmits 6 and 7 ([recovering manager history](../../ward_roll_forward.md)), then "WARD history restored" shows the date the manager last confirmed |
| Trezor B at 5, or a replacement Trezor, manager at 5 | A normal sync | Write: this is the step that forks |
| Trezor A at 7, manager at 6′ | Nothing: the manager's head is below its own, so the sync answers `wm_behind`; 6′ is not on its history, so there is nothing to roll forward, and a rejoin is refused while the manager is behind | Wait until the manager's head reaches 7 or more (another write on 6′). Then the sync reports diverged histories, and "Rejoin shared history" shows the manager's head, the device's 7, the last common state 5 and how many local changes are discarded: hold to rejoin ([F8.5](../../implementation/f8-rollback-batching.md#f85-implement-fork-and-missing-history-recovery)); 6 and 7 move to a dead branch |

A wallet missing from the restored backup is not enrolled, and enrolment is genesis only: only a
device of that wallet still at counter 0 can enrol it again, after which the others roll forward
from 0. Enrolling at a later counter is not planned: it would let the first device to reach the
manager pin an older head.

## How this would be resolved

The goal is to roll the manager forward before anyone writes, and to warn the user when that
cannot happen yet.

1. **wardd rolls forward first (proposal).** Today wardd rolls forward only after a device reports
   the manager behind, which Trezor B at 5 never does. Instead, on every sync, wardd compares its
   replica with the manager's head. If it holds accepted steps above that head, it runs the roll-forward before it flushes any
   queued change. Any connected Trezor can do it, Trezor B included: it verifies the steps forward
   from its own head 5 and signs them again for the current session
   ([F8.5](../../implementation/f8-rollback-batching.md#f85-implement-fork-and-missing-history-recovery)).
   The fork remains possible only when no host the user connects holds the missing steps.

2. **Attestations say the manager was restored (proposal).** On restore, the manager marks every
   register as restored. The mark clears once a roll-forward lands, or once the user chooses to
   continue. Every attestation of a marked register says so, which needs a new attestation format.
   Trezor B, and a replacement Trezor too, then presents:

   > The WARD Manager was restored from a backup. Changes made after *date* may be missing until
   > the Trezor or computer you used most recently syncs.
   >
   > **Wait** (default) · **Continue** (hold)

   While the mark stands, the device authorizes no write. **Wait** keeps queued changes on the
   device and checks again on the next sync. **Continue** clears the mark and accepts that later
   changes from elsewhere will need a rejoin.

3. **If the fork happens anyway**, Trezor A rejoins the manager's branch once the manager's head
   reaches its counter, as in the last row of the table. [Dead branch recovery](../dead_branch_recovery.md) then offers each change from 6 and 7
   for re-adding on top of 6′ and closes the branch.

## Related

- [Recovering from a fork](../fork_recovery.md) and
  [MVP forks](fork_two_devices.md)
- [WARD Manager: restore from backup](../../ward_manager.md#restore-from-backup-roll-forward)
