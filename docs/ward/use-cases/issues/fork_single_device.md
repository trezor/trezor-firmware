# MVP fork: one Trezor, interrupted write

## Summary

One Trezor with two hosts can fork its own history. The device adopts a step only when it catches
up ([F9.3](../../implementation/f9-no-manager-mvp.md#f93-catch-up-is-the-sync-and-it-persists)).
A queued change it flushed but never saw land stays queued and is offered again. Every offer
seals the content afresh, so the retry has a different root even with the same value. (A live
write is not kept on the device: its host presents it again with its retry token.)

```mermaid
flowchart LR
    G["0: genesis"] --> S["5: shared head"]
    S -->|"host 1, interrupted"| A6["6: first offer"]
    S -->|"host 2"| B6["6″: retry, adopted"]
```

## How it happens

```mermaid
sequenceDiagram
    participant H1 as Host 1
    participant T as Trezor
    participant H2 as Host 2
    Note over H1,H2: Trezor and both hosts at head 5
    T->>H1: Flush a queued change: step 5 → 6
    Note over T: Unplugged before catching up, still at 5
    Note over H1: Goes offline before uploading step 6
    T->>H2: Offer the queued change again: step 5 → 6″
    H2->>T: Catch up: adopt 6″
    Note over H1,H2: Host 1 uploads step 6 later: two roots at counter 6
```

A single host never forks this way: it refuses a second write from the same head, and it already
holds step 6, so the next sync catches the device up to it.

## Consequences

- The Trezor is at 6″. When a host offers 6, the device sees another root at its own counter and
  refuses ([fork recovery](../fork_recovery.md#mvp-detect-then-adopt-the-proposed-head)). Which of
  the two a host proposes depends on its tie-break rule, since both are at counter 6.
- The dead step carries the same value as the adopted one, so nothing is lost. If the retry also
  carried newer edits, the dead step holds only the first change, which the adopted step contains
  too.
- The queued change settles when the device adopts 6″; the claim for step 6 is never crossed and
  is dropped ([F6.3](../../implementation/f6-offline-queue.md#f63-implement-durable-claim-journal)).

## Mitigations

- **Proposed device rule:** while a sent change has not settled, the device does not authorize a
  new write from the same head. It asks the host for the step with that change's tag. If the host
  lacks it, the device tells the user to finish syncing on the computer where they approved the
  change. Discarding the change stays possible, with a warning that the first host may still
  upload it and fork the history.
- **The WARD Manager** accepts only one of the two steps; the other is refused before any host
  stores it.

## Related

- [MVP fork: two Trezors on two hosts](fork_two_devices.md)
- [Resolving offline conflicts](../offline_conflict_resolution.md)
