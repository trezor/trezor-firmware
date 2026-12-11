# MVP gap mitigations

## Summary

Without a WARD Manager, nothing outside the Trezor vouches for which stored records are the
wallet's accepted history. Every host of the wallet writes records to Evolu, and any holder of the
wallet's owner key can add more: a copy of a genuine record, a damaged one, a branch of a fork. It
can also write over a record, mark it deleted, or file it under another wallet. The Trezor still
verifies every record it is given and refuses a bad one, so none of this can change what it adopts.
What it can do is make a host serve the wrong record, and the sync fail.

The MVP mitigates this on the host, in wardd, without changing the protocol:

1. **Read every version of every record** from Evolu's history, so a record written over, marked
   deleted or filed elsewhere still offers what it held.
2. **Choose among several records into one state** by whether their chain reaches genesis, then by
   their content, never by the order they were stored in.
3. **Try again when a Trezor refuses a record** the host served, with another record into the same
   state, remembering the refusal in memory only.
4. **Follow only records that lower the counter**, so every walk back ends.

The WARD Manager replaces the third mitigation once it keeps the accepted history.

## 1. Records written over, deleted or moved

**The gap.** Evolu keeps one value per column of a record, the last one written, and lets any
writer mark a record deleted. A record is written once and never changed by wardd, but any holder
of the owner key can give it another body, mark it deleted, or name another wallet in it, and every
host then loses the genuine record: the head it serves goes back.

**The mitigation.** Evolu keeps every value ever written in its history. wardd reads the records
from there: every body a record ever held is a candidate, a record counts for the wallet if it ever
named it, and the deleted mark is ignored, since wardd never deletes. The choice among the
candidates is the one below.

**What it does not cover.** A record that never reached this host's history, withheld by the
relay or never written, stays missing: a gap of
[availability](gaps.md#3-recovery-availability-and-stranded-devices).

## 2. Several records into one state

**The gap.** A state (a counter and a root) can be reached by several stored records:
- two devices that extended the same head ([fork with two devices](use-cases/issues/fork_two_devices.md));
- two reverts back to the same tree;
- a copy of a genuine record that another host of the wallet stored, by mistake or on purpose.

The host used to keep one record per state, the one loaded last. A copy whose predecessor nobody
holds could then hide every head above it, and two hosts holding the same records could serve
different branches.

**The mitigation.** wardd keeps every record and chooses
([H3.1](implementation/h3-history-reconstruction.md#h31-walk-backward-from-the-authoritative-head)):

- to rebuild the tree, a record whose own chain reaches genesis and reproduces every root on the
  way;
- to serve a Trezor's walk back, a record whose chain reaches genesis before one that does not;
- among the rest, by content: the step, its authorisation and its changes;
- when no head is asked for, the highest whose own history reaches genesis. A revert builds from
  its target alone, so a host that lost the records it discarded can still build a head the WARD
  Manager names; but a revert whose predecessor nobody holds never becomes the head by itself.

The same records give every host the same tree and the same chain. Of two branches of equal height,
every host serves the same one.

**What it does not cover.** A copy that carries a genuine record's changes but a forged
authorisation rebuilds the same tree and reaches genesis like the original. The host cannot tell
them apart: only a Trezor can check the authorisation. That is the next mitigation.

## 3. Trying again when a Trezor refuses a record

**The gap.** Without a Manager, a stored record is accepted only if it carries the Trezor's step
signature. That signature covers the two states of the step, not the record's authorisation or its
changes. So a copy of a genuine record with a forged authorisation passes the host's check, and if
the host chooses it, every Trezor that syncs refuses it.

**The mitigation.** When a Trezor refuses a record that wardd served, and another record leads into
the same state, wardd serves that one and runs the sync again:

```mermaid
sequenceDiagram
    participant T as Trezor
    participant W as wardd
    W->>T: Sync: the chain back from the head, in pages
    T-->>W: Refused (a link is not authorised by this wallet)
    Note over W: Which link? Try again with one link per page
    W->>T: Sync again, one link per page
    T-->>W: Refused, right after the copied link
    Note over W: That link goes last, in memory only
    W->>T: Sync again: the genuine link into that state
    T-->>W: Adopted
```

- **Which record.** A Trezor names no record when it refuses. wardd knows the refused record when
  the last page it sent held one record. Otherwise it runs the sync again with one record per page
  to find it.
- **When it tries again.** Only if another record, not yet refused, leads into the same state, and
  for at most eight more attempts per sync. Otherwise the sync fails as it did before.
- **A rejoin is not tried again,** because the Trezor asks the user before it discards anything,
  and a second attempt would ask again.
- **The refused record goes last, not away.** It stays in the replica and is still served when
  nothing else leads into its state.

**In memory only.** wardd remembers refusals for as long as it runs, for each wallet separately. It
never writes them to Evolu and never replicates them:

- Evolu and its sync are untouched. No record is removed, rewritten or hidden from other hosts.
- One Trezor's refusal cannot take a record away from another host or another Trezor. That matters
  because a refusal is not always about the record: a Trezor on another branch, or one that failed
  for an unrelated reason, refuses too.
- After a restart, wardd learns the same refusal again on the next sync, at the cost of one more
  round trip.

**Costs.** One extra sync per forged record into a state the host chose first, plus the attempt
with one record per page when the refusal came in a longer page. Nothing changes for a wallet
without such records.

**What it does not cover.** A forged record that is the only one into its state still fails the
sync: the genuine record is missing, which is a gap of
[availability](gaps.md#3-recovery-availability-and-stranded-devices), not of choice.

## 4. Records that do not lower the counter

**The gap.** A record that keeps the counter or lowers it, such as a step from a state to itself,
made the host's walk back repeat without end: a request grew until memory ran out, and the search
for a fork point never returned.

**The mitigation.** wardd follows only records that lower the counter, as a Trezor accepts no
other, so every walk ends. Rejecting records that advance by more than eight, or a revert by more
than one, is planned with the validation of stored records.

## With the WARD Manager

The Manager accepts one successor per head and attests the head it holds, so it removes forks. It
does not yet keep the accepted history: records still come from Evolu, and the host still chooses
among them. The first three mitigations therefore apply with a Manager too. Once the Manager keeps
the accepted history, a host serves the records the Manager vouches for, and trying again after a
refusal is no longer needed.

## Related

- [H3 history reconstruction](implementation/h3-history-reconstruction.md)
- [MVP proposal: operational envelope](ward_mvp_proposal.md#31-operational-envelope-1-wardd--1-trezor)
- [Fork with two devices](use-cases/issues/fork_two_devices.md)
- [Security gaps](gaps.md)
