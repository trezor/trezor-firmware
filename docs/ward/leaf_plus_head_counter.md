# The head counter and C_leaf

## Summary

WARD has two counters:
- the **head counter** counts the wallet's history: every step raises it;
- **`C_leaf`** is stored in each entry's content: the head counter at which that entry was
  last written.

Every write stamps its leaf with the counter it lands at, so `C_leaf` never exceeds the head
counter. They are not the same number, though. The head counter is stored on its own, not
derived from the leaves. A delete or a revert raises it without stamping any leaf, so afterwards
it stands above every `C_leaf`.

The offline queue reads `C_leaf` as "when this entry last changed", and so does the retry of a
write that lost a race. That reading holds along one branch of ordinary history. It fails in
three places: after a delete (no stamp remains), after a revert (old stamps come back), and
when a device moves to another branch (a counter can name two different states). Those are the
corner cases below.

## The two counters

| | Head counter | `C_leaf` |
|---|---|---|
| What it counts | The wallet's history: each commit adds its number of changes (1 to 8), each revert adds 1 | The head counter at which this entry was last written |
| Where it lives | On the device, with the root (`root.py`), and in every transition: links, attestations, receipts | Inside the leaf content, which only the device opens (`leaf.py`, `pack_content`) |
| Who sees it | The device, the hosts and the WARD Manager | The device only |
| Who checks it | Every verifier: each step advances by 1 to 8; the device on every link it walks | The device, when it opens the entry |

`C_leaf` is part of the leaf content, so the root commits to it, and a host can neither read nor
change it. Hosts and the Manager check only that each step advances the head counter by 1 to 8.
Whether a commit's step equals its number of changes is up to the writing Trezor
([transitions](ward_transitions.md)).

## The invariant

Along one branch of history:

1. **The head counter only rises.** A commit adds its number of changes (1 to 8, `MAX_BATCH`),
   a revert adds 1.
2. **Every write stamps the counter it lands at.**
   - A single write lands at `head + 1` and stamps that (`common.py`).
   - A batch of N changes from head `h` stamps `h + 1`, `h + 2`, … `h + N`, one counter per
     change, and the new head is `h + N` (`flush_queue.py`).
3. **No two live leaves share a `C_leaf`.** Each counter is stamped on at most one leaf.
4. **A leaf keeps its `C_leaf` for as long as it lives.** Only another write to the entry
   changes it, and that write stamps a higher counter. Without reverts, an entry's `C_leaf`
   only rises.
5. **Every live leaf has `C_leaf` ≥ 1, and no live leaf has a `C_leaf` above the head counter.**
   Counter 0 is the empty tree at genesis, and 0 is what the retry token records for an absent
   entry (`seen`).

The highest live `C_leaf` **equals** the head counter only right after a commit whose last
change was a write. After any other step the head counter is higher.

```mermaid
flowchart LR
    S0["head 0<br/>empty tree"] --> S1["head 1<br/>X: C_leaf 1"]
    S1 --> S3["head 3, batch of 2<br/>X: 1, Y: 2, Z: 3"]
    S3 --> S4["head 4, delete Z<br/>highest C_leaf 2"]
    S4 --> S5["head 5, revert to 1<br/>X: C_leaf 1 only"]
```

## What each step does

| Step | Head counter | Leaves | Highest `C_leaf` afterwards |
|---|---|---|---|
| Write (insert or update) | +1 | the leaf is stamped with the new head | = head |
| Batch of N writes | +N (1 to 8) | stamped `h+1` … `h+N` | = head |
| Delete | +1 | the leaf is removed; nothing is stamped | < head |
| Revert to the state at `r` (post-MVP) | previous head + 1 | the tree at `r`, every leaf with its old stamp | ≤ `r`, often far below the head |

Today a batch never deletes: the offline queue holds only writes (`queue_set_entry.py`), and a
delete is always a single online step (`delete_entry.py`).

## Who relies on it

- **The offline queue** (`flush_queue.py`, `_publish_or_settle`). A queued change records its
  **base**, the head counter it was formed on. At flush time:
  - if the published leaf has `C_leaf` ≤ base, it was written before the change was queued, so
    it is published without a question;
  - if its `C_leaf` is above the base, another device changed the entry after the change was
    queued: the user is asked, unless the values are equal;
  - if the entry is absent, nothing is published there, so the change is published without a
    question.

  A device queuing offline cannot read the entry's `C_leaf`, so the base counter stands in for
  "what the user saw".
- **The retry of a write that lost a race** (`common.py`, `WardWriteRetry`). The token records
  the base and the entry's `C_leaf` at that base (`seen`, 0 when absent). The retry is silent
  only if the `C_leaf` is unchanged and the token is still live in this session; otherwise the
  user confirms again or resolves the conflict. This is an equality test, not "≤ base", so a
  restored older stamp counts as a change.
- **The conflict screen** names the published value "change #`C_leaf`".

## Corner cases

### MVP

**1. A delete leaves no stamp.**
- A delete raises the head counter by 1 and removes the leaf, so the entry has no `C_leaf`
  until it is written again.
- The offline queue cannot tell "never written" from "deleted after I queued". A change queued
  before another device deleted the entry re-creates it without a question.
- The retry has the same ambiguity: `seen == 0` before a create and after a delete. That is why
  its silent path also needs the token to be live.
- [Tombstones](two_stage_deletion_rationale.md), which would keep a `C_leaf` for a deleted
  entry, are planned but not implemented.

**2. Writing the same value again gets a new stamp.** The entry's value is unchanged, but its
`C_leaf` rises. A queued change whose base is below that stamp meets a "conflict" with an equal
value, and the flush settles it silently: equal values are never asked about.

**3. Batch stamps are consecutive.**
- Changes in one batch get consecutive counters, and only the last one equals the new head.
- A queued change whose base is inside another device's batch cannot happen, because a base is
  always a head the device adopted, and a batch is adopted as one step.

**4. A base moves up when the device's own change lands.**
- Take two queued changes to the same entry by this device: an earlier one offered and claimed
  at counter `c`, and a later one queued over it with a base below `c`.
- When the earlier change lands, the later one's base is raised to `c` (`offline_store.py`,
  `_set_base`).
- Without that, the flush would ask the user to choose between two of their own values.

**5. A restored queued change has no base.** A change restored from a backup
(`queue_get_entry`, then `queue_set_entry` with its MAC) carries no base. Any published value
that differs from it is a conflict. An absent entry is still published without a question.

**6. Forks in the MVP.**
- Two devices can each extend the same head, so one counter names two different states, and
  the same `C_leaf` can stamp different writes on the two branches.
- A device never crosses branches without a Manager: catch-up adopts only a head that descends
  from the device's own (`catch_up.py`). So its bases and stamps stay on one branch, and the
  invariant holds for everything it compares.

### Post-MVP: reverts and moving between branches

**7. A revert brings back old stamps.**
- The revert's new head is the previous head + 1, but its tree is the older tree, leaf for leaf.
- Example: the head is 10 and the wallet reverts to the state at 5. The new head is 11, and every
  `C_leaf` is at most 5.
- A change queued on base 10 sees leaves stamped at or below 10 and publishes over them without
  a question, although the revert changed or removed them after the change was queued.
- See [a revert hiding a conflict with a queued change](use-cases/issues/revert_hides_a_queued_conflict.md).
- The retry is not affected: a restored older stamp differs from `seen`.

**8. A revert to before the entry existed.** The entry is absent after the revert. The flush
then re-creates it from the queued change, as in case 1.

**9. A revert to a state where the entry has the same stamp.** The leaf is the same write the
user saw, so no question is correct. This is the one revert case the "≤ base" rule handles
exactly.

**10. A revert to the empty tree.** The head is the previous head + 1, with no leaves at all.
Every queued change is then published as a new entry, as in case 8.

**11. A rejoin or an approved demotion moves the device to another branch.**
- After a WARD Manager restore, the device can rejoin the Manager's branch (`rejoin.py`, from
  `fork_counter`), or adopt a revert the user approved while the Manager was behind (a demotion,
  `round.py`).
- Either way the device moves to a branch where the counters above the fork point name other
  states.
- A queued base above the fork point was formed on the discarded branch. On the new branch,
  leaves stamped between the fork point and that base were written by another device and never
  seen here, but they look "older than the base", so the flush publishes over them without a
  question.
- A rejoin settles the device's offered changes as not landed and offers them again, but it
  leaves the bases of queued changes as they are.

**12. The counter is exhausted.** A revert needs one more counter, so a Manager head at
`0xFFFFFFFF` cannot be reverted (`rollback.py`).

## What a fix would have to restore

Cases 1, 7, 8, 10 and 11 share one cause: the flush compares a stamp with a counter, and that
comparison means "changed since" only while stamps rise along one branch.

Two directions keep it true:
- **Re-base queued changes** whenever the head moves in a way stamps do not follow (a revert, a
  rejoin, a demotion): such a change loses its base and is treated like a restored change.
  Deletes still need tombstones.
- **Compare against the base state instead of a counter.** Store the base root with the change.
  At flush time, ask for the entry at that root, verify it, and compare it with the entry now.
  This covers deletes, reverts and branch moves, and it no longer depends on this invariant.

Whether a revert or a delete after a change was queued should count as a conflict at all is a
product decision. The use-case document above sets out the options.

## Related

- [Transitions and sessions](ward_transitions.md)
- [The authenticated tree](ward-trie.md)
- [Resolving offline conflicts](use-cases/offline_conflict_resolution.md)
- [Two-stage deletion](two_stage_deletion_rationale.md)
- [Recovery after a manager restore](ward_roll_forward.md)
