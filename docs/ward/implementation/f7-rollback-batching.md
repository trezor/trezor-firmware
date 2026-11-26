# F7 Rollback and batching

Back to the [task index](index.md).

F7 covers every way the Trezor's head moves other than one live write. Changes the user queued
while offline wait on the device and are later published, one at a time or folded into a single
batch transition. When histories diverge or go missing, the device can revert to an earlier
verified root, rejoin the manager's branch, or help a restored manager recover its accepted steps.
All of these build on the trusted head and the backward chain walk. None of them moves the stored
head without verified history and, where something is discarded, the user's approval.

The subtasks follow the life of a change. F7.1 keeps queued changes and a journal of what was
offered. F7.2 turns them into one validated transition. F7.3 decides each change's fate once an
adoption shows whether it landed. F7.4 adds the revert as a second kind of transition. F7.5 uses
it, with rejoin and roll-forward, to recover from divergent or missing history. F7.6 states what
binds each recovery authorization to its intended state. F7.7 exercises interruption and restart
across all of them.

## F7.1 Implement persistent pending edit management

**Responsibility.** Hold queued changes on the device, apart from the trusted head, until a
verified adoption shows they landed or the user discards them. The user-facing flow is
[keeping a contact while offline](../user_story.md#keeping-a-contact-while-offline).

**Design.** The offline store keeps at most one record per entry of the active wallet. One flag
marks a queued change rather than a pinned copy. A second flag marks it as offered: an
authorization for it was handed to a host. A queued change is an intent, not a leaf. It holds the
entry's identity, the new value and its base counter, the head it was formed on. It needs no
proof, since there may be no host. A compact form stores a keyed hash of the identity instead; it
cannot be listed and is published only when the host names the entry. The store has a fixed
number of slots and a byte budget, and never evicts.

Beside the records, a claim journal records each offer: the wallet, the record slot, the counter
claimed, the authorization tag released, and a fingerprint of the record's generation without
its flags.

**Invariants.** Only settlement clears the queued flag. Only a confirmed erase removes a record.
An unreadable record is never treated as absent or deleted silently, so a host cannot invite an
overwrite. Freeing a slot drops its claims, so a surviving claim names the record it was filed
for.

**Failure handling.** An oversized record is refused before the confirmation screen; a full store
refuses the write. An offer writes the claim first and the flag second. A power loss between them
leaves an unused claim that the next adoption retires, never an offered record without a claim.
A full journal refuses the offer.

**Edge cases.** Queueing over an offered change replaces the record, so the old claim no longer
matches its generation (F7.3). A change restored from a
[wallet-authenticated backup](../user_story.md#backing-up-local-work) has no base counter, so any
differing published value counts as a conflict.

**Verification.** Unit tests round-trip records and claims, scope them to one wallet, keep them
across a restart and refuse malformed widths. Capacity tests check that a full store refuses a
new record, keeps what it holds and still accepts a replacement that fits.

## F7.2 Prepare and validate batch transitions

**Responsibility.** Turn queued changes into one transition the manager can accept, re-deriving
each change against current proven state.

**Design.** Publication needs a head adopted in this session from a live manager attestation, or
a stored head when there is no manager. With a manager, signing clears that state, so a second
single publication needs a new sync. On the wallet channel the host can ask for a batch instead.
The device folds up to eight queued changes, in store order and neither offered nor compact, into
one transition from F to F + n. For each change it asks for the entry and its proof against the
root built so far, and tells the host the path and content commitment of the change folded just
before, so the host can serve that proof. The device verifies membership or absence, derives the
next root and seals the value with its own write counter, F + i. Batched or not, the same changes
end at the same counter and root
([counter rule](../ward_transitions.md#why-commits-count-changes-and-reverts-count-one)). A batch
stops before a change that would exceed a byte budget sized to one reply; the first change is
always taken. The dedicated service channel publishes one change at a time.

**Invariants.** A host replaying the changes in order rebuilds the final root
[independently](../ward-trie.md). One wallet tag and one manager authorization cover the whole
step; counters inside a batch are never heads. All validation finishes first. The device then
checks that the journal has room for every claim, files one per change, all naming the batch's
authorization, and only then releases the reply.

**Conflicts.** A queued change conflicts when its entry was published with a different value after
its base counter. Only the first change of a batch may raise the conflict screen (F7.3). A later
conflicting change ends the batch before it. A change whose published value already equals the
queued one settles at once as a pinned copy; it publishes nothing.

**Failure handling.** A bad proof, a declined screen or a full journal stops the batch before
anything is filed or flagged.

**Verification.** Device tests publish several changes as one transition, check the cap of eight
and abort a whole batch when one proof is wrong. A host tree model must reproduce the batch root.
The byte budget still needs a dedicated test.

## F7.3 Implement batch confirmation and cancellation

**Responsibility.** Decide the fate of every queued change: settled because it landed, offered
again because it did not, kept over a competing value, or discarded.

**Design.** The user confirms each change when queueing it. Publication shows no further screen
unless there is a conflict. Only adoption confirms that a change landed. Before saving a newly
adopted head, the device settles every claim of the wallet. A claim landed only if its
authorization tag is among the transitions the device verified on the way: the link it
reconciled, or every link a chain walk crossed. Another writer reaching the same counter is never
enough. A landed change becomes a pinned copy. Any other loses its offered flag and is offered
again, rebuilt on the new head. A batch that lost a race is refused whole by the manager's
predecessor check and comes back whole.

**Cancellation.** On a conflict the device shows both values. The user can publish the queued
value over the published one, or keep the published value with a hold, which turns the record
into a copy of it. Declining both leaves the change queued and stops the flush. Discarding a
queued change needs a hold, warns that it was never published, and erases the record with its
claim. It never touches a pinned copy.

**Invariants.** A claim settles only a record of the same generation. If the user queued a newer
value after the offer and the old claim landed, the newer change's base moves up to the claimed
counter, so the user is not asked to choose between two of their own values.

**Failure handling.** If a claimed record cannot be read, the device warns before settling;
declining aborts the adoption with nothing changed. Discarding does not revoke an authorization a
host already holds. If it lands within its session, the next sync shows the published value.

**Known gaps.** A deletion removes an entry's write counter and a revert can restore an older one,
so either can hide an intervening edit from the conflict check
([publication gaps](../gaps.md#publication-and-reads)). Settling claims and saving the head are
separate writes (F7.7).

**Verification.** Tests settle a batch by its exact transition, refuse settlement by a competing
state at the same counter, re-offer a batch that lost a race, and cover each conflict choice.

> **Conflict:** Claims and offered marks are written entry by entry after the authorization is
> released, and a queued change whose value already matches settles at once. Discarding an offered
> change does not revoke an authorization the host already holds.

## F7.4 Authorize reverts with monotonic counters

**Responsibility.** Restore an earlier verified root under a new, higher counter, with the user's
approval on the Trezor.

**Design.** With the manager at N and a target M < N, the revert goes from N to N + 1 and carries
the root of M. It advances by one however many changes it discards
([why](../ward_transitions.md#why-commits-count-changes-and-reverts-count-one)). Its wallet tag
and manager authorization use a revert domain tag, so verifiers can tell it from a commit. Today
the device walks the wallet-authenticated transitions back from the manager's attested head to
M. Every step but the first, which the live attestation pins, needs the manager's signed record
that it accepted the step. The walk must land exactly on M with the root the host named, and the
device's own head must lie on that history. If a restored manager is behind, the walk starts at
the device's head, needs a record for every step, must reach the manager's head by the step the
attestation names, and may target the device's own head. Nothing is adopted here. The host submits
the revert, and a later sync adopts it with a warning that changes were discarded.

**Screen.** The device shows both change numbers, the target, the new head and the number of
changes after the target, and asks for a hold. The count is exact unless a revert lies between.

**Demotion consent.** When the manager is behind, N + 1 can be at or below the stored counter.
Only then does the device record consent for the exact transition and the stored counter it was
approved from. It is the one exemption from the floor on attested heads and from the one-step
adoption rule. Any adoption spends it; a later approval replaces it.

**Proposal.**
[Reverting to an attested state](../ward_roll_forward.md#reverting-to-an-attested-state) replaces
the walk with a kept, dated manager attestation of M. Today a revert cannot pass a step whose
record is missing, and wardd cannot publish one.

**Failure handling.** Consent lives only for the session. If the manager accepts a lowering revert
and the session ends before adoption, the device sees a manager behind its head. No current
operation adopts that revert until the manager moves above the device's counter.

**Verification.** Tests revert the last write, refuse a wrong target root or a missing manager
record, and revert from a regressed manager.

> **Conflict:** The title says monotonic counters, but a revert approved while the manager is behind
> can lower the stored counter. Consent for such a revert lives only in session memory: if the
> session ends before adoption, nothing adopts the revert until the manager moves above the device.

## F7.5 Implement fork and missing-history recovery

**Responsibility.** Recover from a manager that lost history, a lost branch or changes missing
from Evolu. The device keeps its stored head until it has verified the way forward and the user
has approved any loss.

**Rejoin.** The manager is at or above the device's counter, on another branch. The host names a
fork point K below both heads. The device walks both branches back to K under the wallet key:
the manager's from this round's attested head, its own from its stored head. They must share the
root at K and differ one step above it, so K is the latest common state and the discard count is
real. Walks land exactly, so K cannot fall inside a batch. After a hold the device adopts the
manager's head. Claims settle by the manager branch's links, so changes offered on the lost
branch are offered again. Re-adding discarded changes is a proposal
([reverting and rejoining](../ward_roll_forward.md#reverting-and-rejoining)); today's screen says
they cannot be recovered.

**Roll-forward.** [Recovering manager history](../ward_roll_forward.md) runs only in a round that
found the manager below the device's head. Each step must continue the previous one, carry a
valid wallet tag and a matching manager record, and agree with the stored head where it reaches
it, never jumping over it ([evidence](../ward_roll_forward.md#evidence-for-each-step)). The user
approves on the first page; later pages continue from where the last ended. The device signs each
step again for the new session, keeping its kind, and adopts nothing. A partial path advances the
manager only as far as its records go
([what the user approves](../ward_roll_forward.md#what-the-user-approves)).

**Late Evolu data.** Missing changes leave the replica unable to serve the manager's head
([data loss in Evolu](../ward-trie.md#recovery-after-data-loss-in-evolu)). The user may revert to
an attested state (F7.4). Changes that arrive later sit on a dead branch and are
[re-added](../ward_roll_forward.md#changes-that-arrive-after-a-revert) as new commits:
authenticated from the fork point, accounting for all N − M changes, decided per entry by
comparing values. A wallet-authenticated
[closure record](../ward_roll_forward.md#closing-a-dead-branch) stops the branch being offered
again. All three are proposals.

**Failure handling.** A declined rejoin leaves the device where it was. A declined roll-forward
releases no signatures. Other limits are under
[recovery and availability](../gaps.md#recovery-and-availability).

**Verification.** Tests rejoin across a batch, refuse a fork point that is not the latest, roll
forward in pages with one approval, and refuse a branch off the device's history.

> **Conflict:** Today's rejoin screen says discarded changes cannot be recovered. The design re-adds
> them later. Reverting to an attested state, re-adding and closing a branch are not built.

## F7.6 Protect recovery against authorization replay

**Responsibility.** Ensure every authorization the device releases moves the wallet only from the
state it was made for, to the state the user approved, at most once.

**Design.** Both authenticators of a transition cover a commit or revert domain tag, the wallet
identity, and both ends with counters and roots. The wallet tag has no session, so it stays
evidence of history. The manager authorization also covers the nonce of the wallet's latest sync.
The manager accepts it only in that [session](../ward_transitions.md#sessions) and only from its
current head. Each acceptance raises the counter, so an authorization moves the head at most once.
A new sync by any device of the wallet ends the session.

| Operation | What binds it |
| --- | --- |
| Revert | Starts at the manager's attested head, so the predecessor check admits it once. The consent names the exact transition and the stored counter it was approved from, and any adoption spends it. The revert ends the session, so each revert needs its own sync, which also ends the previous revert's session; only the latest has consent. |
| Rejoin | Adopts only from an attested round, and adoption closes the round, so the attestation cannot serve twice. |
| Roll-forward | Only in the round that detected a restore. Each page starts at the manager's freshly attested head, which must equal where the previous page ended. Signatures are bound to the new session; kept ones died with the restore. |
| Lost race | A wallet-authenticated [retry token](../ward_transitions.md#competing-writers) covers the write, its base counter and the entry's write counter there. Unchanged: signed again silently. Already applied: nothing signed. Otherwise both values are shown. Any authorization is fresh, on the current head. |
| Queued change | A claim settles only for the exact transition and record generation it names. |

**Invariants.** Only the latest round nonce can be answered. Attestations, consent and
roll-forward state never outlive the connection.

**Known gap.** A backed-up queued change has no replay bound. A host can offer a discarded or
already published change again; the user still confirms the restore.

**Proposal.** A dead-branch closure names the fork point and branch head with their roots. It
only prevents repeated questions; withholding it cannot cause a wrong state.

**Verification.** Adversarial tests land the first of two approved demotions, forge a retry token,
start a roll-forward away from the attested head, and reuse consent after an unrelated adoption.

> **Resolved:** a revert used not to close the sync round, so two reverts could be approved in
> one session. A revert now ends the session: the device closes the round and forgets the session's
> manager head, so a new sync is required ([sessions](../ward_transitions.md#sessions)).

## F7.7 Test interrupted batches, reverts and recovery

**Responsibility.** Show that power loss or disconnection at any point leaves the head, the queued
changes and the claim journal in a state the next session can continue from.

**Design.** Tests run the device against an emulated manager and replica and cut power or the
connection at each durable write:

| Interrupted at | Expected state after restart |
| --- | --- |
| Queueing a change | The old record or the new one, never a mixture. |
| Between a claim and its flag | An unused claim; the change is still queued. The next adoption retires the claim. |
| Partway through filing a batch | Nothing was released, so nothing can land. Offered changes settle as not landed and are offered again. |
| After the reply, before submission | The authorization may still land in its session. The next sync settles by the exact transition. |
| Between settling claims and saving the head | Claims retired, head unchanged. The next sync adopts again. |
| In a revert, rejoin or roll-forward, before adoption | Nothing persisted. Consent and roll-forward state are gone; recovery restarts from a new sync. |

**Invariants.** The stored head moves only by a verified link or a completed walk. A queued change
is never lost without the user's confirmation. A claim settles only the record it was filed for.

**Known gaps.** Interruption between settling claims and saving the head can leave a change
settled as landed under a head that does not yet hold it. A lowering revert that is accepted but
not adopted within its session stays out of reach (F7.4). Both are open.

**Verification.** Today unit tests keep records and claims across a restart, and device tests
cover declined screens and a lost reply. Injecting a restart at each row, then checking records,
claims and head, is still to be built. Each interrupted batch, revert or roll-forward should then
be repeated and compared with an uninterrupted run. Existing coverage is summarized in
[verifying WARD](../ward_testing.md) and
[checking the trust boundaries](../ward_adversarial_testing.md).

## Related

- [Transitions and sessions](../ward_transitions.md), including
  [counter rules](../ward_transitions.md#why-commits-count-changes-and-reverts-count-one) and
  [competing writers](../ward_transitions.md#competing-writers)
- [Recovering manager history](../ward_roll_forward.md) and
  [reverting and rejoining](../ward_roll_forward.md#reverting-and-rejoining)
- [Recovery after data loss in Evolu](../ward-trie.md#recovery-after-data-loss-in-evolu)
- [Keeping a contact while offline](../user_story.md#keeping-a-contact-while-offline)
- [Catching up a second Trezor](../ward_manager.md#catching-up-a-second-trezor)
- [Security gaps](../gaps.md) and [threat model](../threat_model.md#accepted-security-limitations)
