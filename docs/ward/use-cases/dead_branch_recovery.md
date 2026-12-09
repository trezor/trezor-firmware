# Recovering changes from a dead branch (Post-MVP)

## Summary

A revert goes from the manager's head N back to a revert point M. The changes M + 1 … N stay in the
history but leave the current state: they form a **dead branch**. On the user's request, Suite
offers each lost entry for **re-adding** as a new change, the user confirms each on the Trezor, and
an **abandon** transition finally closes the branch.

In the example, steps 6–8 changed entries a, b and c, and the revert 8 → 9 restored the root of 5.
The wallet continued with x and y. Later the user re-added a and c but not b. An abandon
transition from 8, the head of the dead branch, closes it at counter 13, a state that holds a and c
but not b:

```mermaid
flowchart LR
    subgraph dead["dead branch"]
        D6["6: a"] --> D7["7: b, not re-added"] --> D8["8: c"]
    end
    D8 --> X["abandon at counter 13"]
    M["5: revert point"] --> D6
    D8 --> R["9: revert, root of 5"]
    M -. "same root" .- R
    subgraph canonical["canonical chain"]
        R --> W10["10: x"] --> W11["11: y"] --> A12["12: a re-added"] --> A13["13: c re-added"]
    end
    style canonical fill:#2ea04326,stroke:#2ea043
```

Status: design proposal. Today the user enters lost changes again by hand.

## How a dead branch arises

The user reverts to M when the newest state cannot be used: the host lacks the records up to the
manager's head ([reverting to an attested state](../ward_roll_forward.md#reverting-to-an-attested-state)),
or the user wants an earlier state back
([F8.4](../implementation/f8-rollback-batching.md#f84-authorize-reverts-with-monotonic-counters)).
The revert restores M's root under the new counter N + 1, and the wallet continues from there.
Records of M + 1 … N may also arrive only after the revert, from a host that was offline. Either
way the changes they hold are genuine but no longer current.

## Detecting lost entries in Suite

wardd rebuilds the trie for every step it holds ([H3](../implementation/h3-history-reconstruction.md)).
When it meets a revert N → N + 1 with M's root, it:

1. **Counts the loss.** Up to N − M changes left the current state. A revert between M and N
   advances the counter without a change, so the exact count comes from the commit steps alone
   ([transitions](../ward_transitions.md#why-commits-count-changes-and-reverts-count-one)).
2. **Lists the lost entries.** Every entry written by the steps M + 1 … N, keeping the last value
   of an entry written more than once. Each step's records name the entries it wrote.
3. **Checks completeness.** The writes of M + 1 … N must add up to that count. If records are
   missing, for example because they have not arrived yet, Suite shows how many changes it cannot
   list and waits.
4. **Drops what needs no decision.** An entry whose current value already equals its lost value
   has been re-added or written again.

Suite then shows "*n* changes were lost by the revert on *date*". On the user's request, it lists
them and offers each remaining entry for re-adding. This may happen long after the revert, once
late records arrive; hosts must keep the records of an open dead branch.

## How recovery works

**Verification on the Trezor.** The device walks back from its head to M in bounded chunks
([F4.2](../implementation/f4-chain-history.md#f42-verify-the-transition-chain)). The walk
authenticates the revert and the roots of M and N, and the device counts the changes of the commit
steps itself. For each offered entry it proves the value at M, the lost value at N and the current
value, and shows them. Re-adding the lost value queues a new change based on the current head; if
the current value differs from both others, overwriting it needs confirmation. A re-added entry is
published as an ordinary write, never as a second revert, which would discard everything written
after the revert.

**Abandon.** Once every entry is decided, or the user gives up on the rest, the Trezor shows the
revert, its date and the counted lost changes, and on a hold signs an abandon transition. It starts
at the dead head (N, root of N) and records the head (C, root of C) at which the branch was
abandoned. It changes no entry and leaves the canonical counter alone; hosts store it with the dead
branch, and the manager can countersign it. An honest Suite then stops offering the branch, and a
Trezor shown the abandon tells the user the branch was closed. A malicious Suite can withhold the
abandon or offer the branch again, but every re-add still needs confirmation on the Trezor.

**A later revert behind C.** Recording (C, root of C) shows in which state the decision was made.
If a later revert goes below C, re-adds made before C fall into the new revert's own dead branch
and are offered there, while entries the user left stay left, so the abandon remains final.

## Open questions

- **Reopening.** Whether the user can reopen an abandoned branch.

### Several abandons on one dead branch

Two Trezors, or one after reopening, can sign abandons from the same dead head at different heads
C, or from different points of the dead branch. The manager does not order them. In the example,
Trezor A's host held the dead branch only up to 7; A gave up at counter 11 without re-adding
anything, so its abandon starts at 7. Trezor B, not yet shown A's abandon, later saw the whole
branch, re-added a and c and abandoned from 8 at counter 13:

```mermaid
flowchart LR
    subgraph dead["dead branch"]
        D6["6: a"] --> D7["7: b"] --> D8["8: c"]
    end
    D7 --> XA["abandon at counter 11 (Trezor A)"]
    D8 --> XB["abandon at counter 13 (Trezor B)"]
    M["5: revert point"] --> D6
    D8 --> R["9: revert, root of 5"]
    M -. "same root" .- R
    subgraph canonical["canonical chain"]
        R --> W10["10: x"] --> W11["11: y"] --> A12["12: a re-added"] --> A13["13: c re-added"]
    end
    style canonical fill:#2ea04326,stroke:#2ea043
```

An abandon from 7 can cover only the changes up to 7; c at 8 stays open either way. For the rest,
either any one abandon closes the branch, or the one at the highest C on the device's chain records
the latest decision and the others are ignored.

## Related

- [Reverting and rejoining](../ward_roll_forward.md#reverting-and-rejoining)
- [Recovering from a fork](fork_recovery.md) and
  [resolving offline conflicts](offline_conflict_resolution.md)
