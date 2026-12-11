# Post-MVP gap: a revert hides a conflict with a queued change

## Summary

A Trezor that queued an offline change can publish it over a revert without asking. The flush
decides whether the user formed the change in view of the published value by comparing two
counters: the head the change was queued on (its *base*) and the counter at which the published
leaf was written (its `C_leaf`). A revert brings back an older tree, and with it the older
leaves and their older `C_leaf`. So the published value looks older than the queued change, and
the flush overwrites it with no conflict question. If the revert removed the entry, the flush
re-creates it the same way.

Reverts need the WARD Manager, so the MVP (no Manager) is not affected. Nothing is forged or
lost from the history: the overwrite is a normal, authorised step. What is lost is the user's
decision to revert, for this one entry, without anyone being asked.

```mermaid
flowchart LR
    W3["3: X = v1"] --> W4["4: X = v2"]
    W4 --> Q["5: Trezor A queues X = v3, base 5"]
    Q --> R["6: Trezor B reverts to 3: X = v1 again, C_leaf 3"]
    R --> F["7: A flushes X = v3, no question"]
```

## How it happens

```mermaid
sequenceDiagram
    participant TA as Trezor A
    participant H as Host
    participant TB as Trezor B
    Note over TA,TB: Head 5. X = v2, written at 4 (C_leaf 4)
    Note over TA: Offline: queue X = v3 on base 5, with v2 in view
    TB->>H: Approve a revert to the state at 3
    Note over H: Step 6 carries the root of 3: X = v1, C_leaf 3
    TA->>H: Reconnect and flush
    H->>TA: Head 6, with X's leaf as published
    Note over TA: Adopting 6 crosses a revert: banner "Changes were discarded by 1 revert(s)"
    Note over TA: Flush: X written at 3, base is 5, 3 ≤ 5: "published before it was queued"
    TA->>H: Publish X = v3 at 7, no conflict question
```

The same happens when the revert target predates the entry. Then X is absent at the head, and
an absent entry is treated as "nothing published here, nothing to overwrite": the queued value
is published and the entry the revert removed is back.

## Why the check misses it

- **The conflict rule** (`flush_queue.py`, `_publish_or_settle` and `_in_conflict`): a published
  leaf whose `C_leaf` is at or below the queued change's base was written before the change was
  queued, so the user saw it. The change is published without a question. A missing leaf is
  published without a question too.
- **What a revert does:** it is a new step, with a new counter, that carries an *older root*. The
  tree after the revert is the older tree, leaf for leaf, so every leaf keeps the `C_leaf` of the
  write that first produced it. Nothing in a leaf records that a revert brought it back.
- **What the device does when it crosses a revert:** it shows the banner (unless this device
  approved that revert in the same session) and reports `reverts_crossed` in `WardAdoptAck`. The
  queued records are not touched: their base still says 5.

The rule is sound for ordinary history, where `C_leaf` only ever grows. A revert is the one step
that makes the published `C_leaf` go down. Without reverts, a value written at or below the base
is one the user really had in view.

An ordinary delete has the same blind spot for the absent case, with no revert involved. A
delete removes the leaf: the device signs an empty leaf and the host drops the row
(`delete_entry.py`). An entry another device deleted after the change was queued is absent at
flush time, and the queued value re-creates it without a question. Tombstones that keep a
`C_leaf` are planned ([two-stage deletion](../../two_stage_deletion_rationale.md),
[open gaps](../../gaps.md)) but not implemented.

## Consequences

- The queued change was formed against v2, which the revert discarded. Publishing it silently
  replaces the restored v1 with a value derived from the discarded state, for this entry only,
  while every other entry stays reverted. The wallet ends in a mixed state nobody approved.
- The banner shown on adoption is the only hint, and it comes before the flush, with no link to
  the queued change.
- An attacker cannot cause this alone. A revert needs a device's held approval and the Manager's
  acceptance. This is a gap for honest users, triggered by two devices of the same wallet acting
  on different views.

## The test (REVISIT)

The WARD stack reproduces the gap in its section **GAP: a revert hides a queued conflict**
(`tools/ward_stack_adapter.py`, `revert_hides_a_queued_conflict`; listed in the
[test catalogue](../../../../tests/ward/ward_testing.md)). Every step is tagged **REVISIT**: it
records the gap as it behaves today, and its expectation flips once the gap is fixed. Each step
is a test of its own on a fresh stack, and the stack's report draws each one's messages as a
Mermaid sequence diagram. The flow of the whole section:

```mermaid
sequenceDiagram
    participant T1 as Trezor 1
    participant H1 as Host 1 (wardd)
    participant W as WARD Manager
    participant H2 as Host 2 (wardd)
    participant T2 as Trezor 2
    Note over T1,W: Preparations: revisit_x = v1 at head R (the revert target), then<br/>revisit_x = v2 and revisit_y = y1, head N
    T1->>T1: 1. Queue revisit_x = v3 and revisit_y = y2, base N
    T2->>H2: 2. Sync to N, then revert to R (held confirmation)
    H2->>W: Revert N+1 carries R's root
    W-->>H2: Accepted: head N+1
    H1->>T1: 3. Sync across the revert
    Note over T1: "Changes were discarded by 1 revert(s)": the queued changes stay pending
    T1->>H1: 4. GAP: flush both. revisit_x has C_leaf of R ≤ N, revisit_y is absent:<br/>no conflict question
    H1->>W: N+2 accepted
    H2->>T2: 5. Read revisit_x: v3, the revert no longer holds for it
    H2->>T2: 6. Read revisit_y: y2, the entry the revert removed is back
```

Run it alone: `tools/ward_stack_test.py --session wm --steps 93-98` (the section's numbers in a
full session). When the gap is fixed, steps 4 to 6 change: the flush asks about both changes,
and the reads show what the user chose.

## The fix: choose one

Both fixes make the flush ask the user whenever a revert happened after the change was queued,
including when the entry is now absent. They differ in where the device remembers the revert.
Neither covers an entry removed by an ordinary delete after the change was queued: that needs
the planned tombstones, which give a deleted entry a `C_leaf` the flush can compare.

### Option A: re-base queued records when a revert is crossed

When an adoption (`WardVerifyChain`, `WardCatchUp`, a rejoin, or the device's own rollback)
crosses a revert, mark every queued record of that wallet as queued *before a revert*, the same
way a restored change has no base today. The flush then treats any differing value as a
conflict and, for these records only, an absent entry as one too.

- Every record is rewritten in flash on each adoption across a revert: more flash wear and time
  in that sync, proportional to the queue.
- The decision is made once, at adoption, and the records carry it. A record queued after the
  revert is untouched.
- An interrupted adoption must not leave some records marked and others not, so the marking has
  to be part of the same commit as the new head, or idempotent and repeated on the next sync.

### Option B: compare against the revert's counter

Store, with each wallet's head, the counter of the latest revert the device crossed or applied.
At flush time, a queued change whose base is below that counter skips the `C_leaf` shortcut:
any differing value, and an absent entry, goes to the user.

- One counter per wallet, written with the head it belongs to. Nothing is rewritten in the queue.
- Every path that adopts across a revert (`verify_chain`, `catch_up`, `rejoin`, `rollback`) has
  to update it. The walk already counts the reverts it crosses, so it can also return the
  highest revert counter.
- It needs one more field in the stored head, so a storage format change with a migration
  default (no revert known).
- It is slightly broader: a change queued before *any* later revert asks, even if that revert
  restored a different part of the tree. The question is cheap and correct either way.

### Comparison

| | Option A: re-base records | Option B: revert counter |
|---|---|---|
| Where the fact lives | each queued record | the wallet's head |
| Cost at adoption | rewrite every queued record | write one counter |
| Storage change | record flag | head field |
| Atomicity with the head | must be arranged | written with the head |
| Scope of the question | records queued before the crossed revert | records queued before the latest revert |

Either way, add device tests:
- queue X = v3 on base 5, another device reverts to 3 (X = v1), flush: conflict screen;
- the same where the revert removed X: conflict screen;
- a change queued after the revert: no extra question.

## Related

- [Offline conflict resolution](../offline_conflict_resolution.md): the conflict question this gap
  skips.
- [Dead-branch recovery](../dead_branch_recovery.md): reverts and what they discard.
- [F6 offline queue](../../implementation/f6-offline-queue.md): queued records and their base.
- [Two-stage deletion](../../two_stage_deletion_rationale.md): why a delete should leave a
  tombstone (planned).
- [Open gaps](../../gaps.md)
