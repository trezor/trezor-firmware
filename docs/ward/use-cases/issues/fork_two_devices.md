# MVP fork: two Trezors on two hosts

## Summary

Without a manager, nothing orders writes from different hosts. Two Trezors of the same wallet,
each used with its own host, fork the history when one host cannot exchange steps with the other
through the Evolu relay: each host accepts a write from the same head
([F9.5](../../implementation/f9-no-manager-mvp.md#f95-what-the-mvp-does-not-guarantee)).

```mermaid
flowchart LR
    G["0: genesis"] --> S["5: shared head"]
    S -->|"Trezor A on host 1"| A6["6: change by A"]
    S -->|"Trezor B on host 2"| B6["6′"] --> B7["7′: proposed head"]
```

## How it happens

Both Trezors and both hosts start at head 5. Host 2 loses its relay connection, for example
because it is offline or its storage quota is exhausted
([H7](../../implementation/h7-ward-storage-on-suite-sync.md)):

```mermaid
sequenceDiagram
    participant TA as Trezor A
    participant H1 as Host 1
    participant R as Evolu relay
    participant H2 as Host 2
    participant TB as Trezor B
    Note over TA,TB: Both Trezors and both hosts at head 5
    Note over R,H2: Host 2 loses its relay connection
    TA->>H1: Approve a change: step 5 → 6
    H1->>TA: Catch up: adopt 6
    H1->>R: Upload step 6
    TB->>H2: Approve two changes: steps 5 → 6′ → 7′
    H2->>TB: Catch up: adopt 7′
    Note over R,H2: Connection restored
    H2->>R: Upload steps 6′ and 7′
    R->>H1: Deliver 6′ and 7′
    R->>H2: Deliver 6
    Note over H1,H2: Both hosts hold both branches and propose the highest head, 7′
    H1->>TA: Offer head 7′ and its history
    Note over TA: Walk 7′ → 6′ lands on counter 6 at root 6′, not its head 6: fork
    TA-->>H1: Refuse: the head does not descend from its head
    Note over TA: Proposed recovery: the user asks to adopt 7′
    H1->>TA: Offer the history of 7′ from genesis
    Note over TA: Verify 0 → 7′, hold to confirm, adopt 7′
    Note over TA: Step 6 is now on a dead branch
```

Each host checks only that a write continues its own replica's head, and each Trezor adopts only
history that leads back to its own head. Both rules hold on both sides, so neither notices the
other branch until the relay delivers it.

## Consequences

- Trezor B syncs normally: 7′ is its own head. Trezor A refuses every sync; the proposed recovery
  lets the user decide ([fork recovery](../fork_recovery.md#mvp-detect-then-adopt-the-proposed-head)).
- After Trezor A adopts 7′, A's change at step 6 is no longer in the current state. It must be
  entered again, or re-added once [dead branch recovery](../dead_branch_recovery.md) exists.
- Hosts propose the highest head. The longer branch wins whether or not the user would choose it,
  and two branches of equal height need a tie-break rule.

## Mitigations

- **The WARD Manager** removes this fork: it accepts one successor per head, so the slower write
  loses a race and is offered again on the winning head
  ([competing writers](../../ward_transitions.md#competing-writers)).
- **In the MVP:** keep to one Trezor with one host
  ([operational envelope](../../ward_mvp_proposal.md#31-operational-envelope-1-wardd--1-trezor)).
  wardd can warn before a write when it has not synced with the relay recently. This is advisory
  only: no host can know what another host holds.

## Related

- [MVP fork: one Trezor, interrupted write](fork_single_device.md)
