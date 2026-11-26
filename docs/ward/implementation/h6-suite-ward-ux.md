# H6 Suite WARD UX

Back to the [task index](index.md).

**Depends on:** [H5](h5-wardd-online-sync.md), [F3](f3-confidential-entries.md),
[F7](f7-rollback-batching.md), [S1](s1-suite-backup-ux.md); H6.7 also on [H2](h2-host-trie.md),
H6.8 also on [F4](f4-merkle-trie.md).

H6 is the Suite surface for the replicated WARD. It lists entries, requests application keys,
edits entries, reviews pending batches, shows sync state, offers recovery, and restores selected
entries into the device's offline queue. Each party keeps its role from
[participants and channels](../ward-channels.md). The Trezor holds the keys and the adopted head,
verifies every proof and asks the user. wardd keeps the replica, serves proofs and coordinates
publication, and Suite treats everything it says as untrusted. The WARD Manager orders changes.
Suite presents state, collects the user's intent and relays the device's exchanges with wardd on
the [wallet channel](../ward-channels.md#wallet-channel). On the paired Trezor Host Protocol, Suite
must hold the WARD application role.

None of H6 is built in Suite. Connect can already read, write, queue, export and restore single
entries, and relay a sync or a queue flush between the device and wardd. Its debug log redacts
WARD values and identifiers. Listing, application key release, revert publication, re-adding and
dead-branch closure are designs on the firmware and wardd side.

**Keys.** WARD starts with one global key set
([keys](../ward_leaf_encryption.md#keys)). Per-application data keys are envisioned. The
Suite-side reading in H6.1, H6.2, H6.6 and H6.7 assumes them. Under the global key set, releasing
the data key would expose every application, so the device releases none, and reading leaves stays
on the device.

**Suite checks, the device decides.** Suite verifies proofs and opens leaves to show the user
something useful and to reject bad material early. The device repeats every check before it shows
or stores anything ([F4.6](f4-merkle-trie.md#f46-restore-verified-leaves-into-the-offline-queue)).
A Suite check that passes grants nothing. A Suite check that fails only saves a device round trip.

**Confidential data.** Identifiers, values, application names of entries, decrypted leaves,
backup contents and application keys follow Suite's rule for account data. None of them may reach
analytics, crash reports, logs, breadcrumbs, request addresses or any remote endpoint. Error
reports carry only the kind of failure and the step.

## H6.1 List WARD entries and applications

**Responsibility.** Show the active wallet's entries grouped by application, with an honest state
for each entry and an honest statement of completeness for each group.

**Design.** The view merges three sources.

- **Offline store.** The device's listing gives every readable record's application, identifier,
  state and size, never its value
  ([F1.3](f1-offline-cache.md#f13-add-listing-and-storage-capacity-handling)).
- **Replica, with an application key.** Suite walks every leaf of the verified trie, as in
  [listing and restore](../ward_leaf_encryption.md#listing-and-restore). It opens each leaf's
  content, skips leaves of other applications, opens the identity stored beside the leaf and checks
  that it derives the leaf's path. A pointer is shown as a pointer and not followed.
- **Replica, without a key.** Suite shows only entries it can name, such as its own address
  labels, read one by one through the device.

| State | Meaning |
| --- | --- |
| Current | Proven against a head the device adopted from a live manager attestation in this session. |
| Not checked as current | Proven against an older or cached head, or read from a pinned copy. |
| Pending | A queued change not yet published, or offered and awaiting adoption. |
| Unreadable | Stored, but the device cannot read it. |

Filters by application, state, device and entry type run in Suite over data it already holds.

**Invariants.** A group from a full walk is complete only if the rebuilt root equals the root the
device reported for this session ([F4.8](f4-merkle-trie.md#f48-listing-of-all-or-filtered-entries)).
Any other group says it may be incomplete. Applications without a key show no count.

**Failure handling.** A missing identity shows the entry as unnamed. An identity that fails to
open or to derive the path shows it as invalid. A root mismatch marks the group incomplete.

**Verification.** Tests omit, duplicate and reorder leaves, swap identities, and mix in another
application's leaves.

**Open questions.** Listing names in Suite needs the application's identity key too, not only its
data key. The path key is global and is never released.

## H6.2 Request application keys

**Responsibility.** Let the user hand Suite the key of one application, after confirming that
application on the device, and keep the key confined to Suite.

**Design.** The user selects an application from the listing and asks for its key. Suite explains
the consequence before it asks the device. The holder can read that application's entries in the
replica, including older versions kept in its history, without the Trezor. The release cannot be
withdrawn, because the key comes from the seed. The device shows the application on a held screen
and releases one application's key on approval
([F3.3](f3-confidential-entries.md#f33-release-application-keys-on-demand)). Suite offers keys
only for applications whose entries it shows. It warns when the application is not Suite's own.

Suite holds the key in memory for the session by default. Remembering it on this computer is an
explicit choice, stored only under the same platform encryption Suite uses for its sync
credentials. Forgetting the key removes Suite's copy and tells the user that the release still
stands.

**Invariants.** The key never enters logs, analytics, crash reports or Suite Sync. It never leaves
the computer. It authorizes nothing: every write, revert and restore still needs the device. Suite
requests no key under the global key set.

**Trust boundaries.** Before a release, a compromise of Suite exposes only names and values Suite
has already shown. After it, the compromise exposes the whole application's replica history, now
and in the future. The [threat model](../threat_model.md#what-each-party-learns) must record this.

**Failure handling.** A locked device, a missing role or a declined screen returns no key, and
Suite names which one occurred. An interrupted request leaves nothing, so the user asks again.

**Verification.** Tests cover approval, decline, cancellation in Suite, a host without the role,
and a check that no key byte appears in any log or report.

**Open questions.** Whether the device should refuse applications that are not the requester's
remains open, since the device cannot verify ownership.

> **Conflict:** Under the global key set the device releases no key, so Suite reads no leaves until
> per-application keys exist. After a release, a compromised Suite can read that application's whole
> history; the threat model does not record this yet.

## H6.3 Manage WARD entries

**Responsibility.** Show an entry's details and let the user add, change or delete it, each
confirmed on the device, with clear feedback about what happened.

**Design.** The detail view shows the application, identifier, value, entry type, device scope and
state from H6.1. It also shows the head the value was proven against. A pointer shows its target's
name. A value is shown only after a proven read in this session, or after Suite opened it with the
application key.

Add, change and delete follow the [write path](../ward_transitions.md#from-approval-to-adoption).
The device verifies the current entry or its absence, shows the edit and asks for confirmation.
wardd stores and publishes the change, and the next sync adopts it. Suite reports each step:
confirmed on the device, published, then adopted. Without a live sync, the edit is queued on the
device ([F1.2](f1-offline-cache.md#f12-implement-offline-add-update-delete-and-lookup)) and appears
in H6.4. A WARD deletion leaves any pinned copy on the device. Suite says so.

**Invariants.** Suite never presents an edit as done before adoption. Suite does not show its own
copy of a value as the device's.

**Failure handling.** A declined screen changes nothing. If another writer won the race, Suite
relays the retry ([competing writers](../ward_transitions.md#competing-writers)). The device then
re-signs silently, finds the edit already applied, or shows both values. A lost reply leaves the
edit marked as unknown until the next sync settles it. A full store, an oversized value and a
missing role each get their own message.

**Known gaps.** A deletion removes the entry's write counter, so a later conflict check can miss an
intervening edit ([publication gaps](../gaps.md#publication-and-reads)).

**Verification.** Tests add, change and delete with approval and decline, lose a race with each of
the three retry outcomes, and drop the reply after publication.

## H6.4 Review pending edits and batches

**Responsibility.** Show the user what waits on the device, let them publish it alone or as a
batch, discard it, and request a revert.

**Design.** The pending list comes from the device's listing and shows names and sizes. A value
appears only if Suite created the change in this session or the user exported it on the device.
The user can publish the selected changes one at a time or as one batch of up to eight
([F7.2](f7-rollback-batching.md#f72-prepare-and-validate-batch-transitions)). Suite tells the user
that a batch lands or fails as a whole. Only its first change can stop for a conflict, and a later
conflicting change ends the batch before it. On a conflict, the device shows both values, and Suite
mirrors the three choices from
[F7.3](f7-rollback-batching.md#f73-implement-batch-confirmation-and-cancellation).

Cancelling before submission sends nothing. Discarding a change needs a hold on the device. Suite
warns that a discard does not revoke an authorization a host already holds.

A revert restores an earlier root under a new counter. The user picks a target M below the current
head N. The device shows both counters and the count of changes after M and asks for a hold
([F7.4](f7-rollback-batching.md#f74-authorize-reverts-with-monotonic-counters)). wardd cannot yet
store or submit a revert
([H5.5](h5-wardd-online-sync.md#h55-expose-pending-edit-batch-and-revert-operations)), so this
action stays hidden until it can.

**Invariants.** A change is shown as landed only after an adoption crossed its own transition.
Another writer reaching the same counter is not enough.

**Failure handling.** A bad proof, a declined screen or a full claim journal stops the whole batch
with nothing offered. After an interruption, changes stay pending and are offered again on the
next sync ([F7.7](f7-rollback-batching.md#f77-test-interrupted-batches-reverts-and-recovery)).

**Verification.** Tests publish a batch of eight, stop on a first-change conflict, end a batch at a
later one, discard an offered change, and decline a revert.

## H6.5 Show synchronization and recovery actions

**Responsibility.** Show where the wallet stands, using only what the device verified. When sync is
blocked, offer the recovery the situation allows, and let the user decide what only the user can.

**Design.** The status combines two sources and labels them. The device's verified state is the
adopted head, whether it came from a live attestation, a cached one with its signed date, or the
manager-free MVP, and any revert crossed. wardd's view is the replica position, the manager
position and whether the replica is behind
([H5.7](h5-wardd-online-sync.md#h57-expose-synchronization-status-and-recovery-actions)). Suite
labels it as reported by the local service. Suite syncs once at the start of a WARD session, and
the user can retry.

| Situation | Action offered |
| --- | --- |
| Manager unreachable | Catch up to a cached attestation for reads in this session ([F5.4](f5-chain-history.md#f54-offline-sync-corner-cases)). |
| Manager behind the device | [Roll forward](../ward_roll_forward.md), approved on the device. |
| Manager still behind after roll-forward | Wait for a host that holds the missing records. |
| Diverged histories | [Rejoin](../ward_roll_forward.md#reverting-and-rejoining), with the discard count on the device. |
| Replica behind the manager at N | Wait, or [revert to an attested state](../ward_roll_forward.md#reverting-to-an-attested-state) M. |
| Late changes on a dead branch | [Re-add](../ward_roll_forward.md#changes-that-arrive-after-a-revert) per entry, then [close the branch](../ward_roll_forward.md#closing-a-dead-branch). |

**Invariants.** Suite never calls the wallet current from wardd's report alone. Waiting is the
default when the replica is behind, because no host can tell a late change from a lost one
([late writers](../gaps.md#recovery-and-availability)). For the revert, Suite repeats the device's
message: N − M changes made after the signed date leave the current state, and they can be
re-added if they arrive.

**Failure handling.** A declined recovery releases nothing, and Suite shows the unchanged state. An
interrupted recovery restarts from a new sync. Today wardd reports a replica that is behind as an
internal error. Suite cannot offer the revert until it gets its own outcome. Revert to an attested
state, re-adding and closure are proposals. Until they exist, Suite says the late changes must be
entered again.

**Verification.** Tests stop the manager, restore it, race two writers, and truncate the replica.
Each case checks the label and the offered action.

> **Conflict:** Suite has no WARD interface today and does not present sync or recovery outcomes.

## H6.6 Decrypt selected WARD leaves

**Responsibility.** Open the leaves the user selects for restore with the released application key,
and show their contents, so the user chooses with full information.

**Design.** The user selects entries from H6.1. For each one, Suite takes the sealed content that
H6.7 proved and opens it with the application's data key, following
[listing and restore](../ward_leaf_encryption.md#listing-and-restore). A content that fails to open
belongs to another application and is skipped. It then opens the identity stored beside the leaf
and checks that it derives the leaf's path. Suite shows the identifier, value, entry type and the
head the leaf was proven against. A pointer is shown as a pointer, because
[lookups](../ward_leaf_encryption.md#lookup) follow pointers but listing does not.

A leaf from an earlier root, such as a deleted entry or a dead-branch value, is shown with that
root's counter and marked as not current.

**Invariants.** Suite opens a leaf only after H6.7 proved it. Plaintext lives in memory for the
session, never in storage, logs or reports. Opening a leaf is a convenience: the device opens it
again before restore. The device restores by its own lookup, so it never depends on Suite's
reading of the identity.

**Trust boundaries.** This step exists only because the user released the key (H6.2). Without
the key, Suite shows names it already knows, and the device reads the leaves itself.

**Failure handling.** A malformed sealed part, an unknown scheme or an identity that does not
derive the path marks the leaf invalid and excludes it from restore. Suite explains that the
replica holds a damaged or foreign entry.

**Verification.** Tests flip bytes in the scheme, nonce, tag and ciphertext. They also swap two
leaves' identities and present another application's leaf, which must be skipped and not reported
as an error.

## H6.7 Verify Merkle proofs before manual restore

**Responsibility.** Check that each selected leaf belongs to a root the device trusts before Suite
opens it or offers it for restore.

**Design.** Suite asks wardd for each leaf's membership proof and checks it with the host trie
([H2](h2-host-trie.md)), which uses the same canonical hashing as the device
([F4.1](f4-merkle-trie.md#f41-implement-canonical-leaf-and-branch-hashing)). The root is the head
the device reported after this session's sync. Suite does not take the root from wardd. A leaf
from an earlier root needs that root tied to the wallet's history. Only the device can establish
this today, so Suite marks such leaves as awaiting device verification.

**Invariants.** Restore stays blocked while the proof fails, the session has no root from the
device, or wardd reports a replica behind the manager. A root from a cached attestation is
allowed, labeled with its signed date. The proof and root are never stored. The device verifies
the same leaf again ([F4.2](f4-merkle-trie.md#f42-implement-membership-proof-verification)) and is
the only party whose result counts.

**Trust boundaries.** The device's report travels over Suite's own session. On the paired protocol
that session is authenticated, so a host process outside Suite cannot alter it. On older
transports it is a hint. Suite's check therefore protects the user's time, not the wallet: a
host that defeats it still fails at the device.

**Failure handling.** A proof against another root, a malformed proof element or an absence claim
for a present entry each blocks that leaf and names the reason. Other selected leaves continue. If
the session ends, Suite drops every result and verifies again after the next sync.

**Verification.** Tests reuse the device's tampering cases from
[F4.7](f4-merkle-trie.md#f47-test-manual-queue-restore-validation-and-interruption). Each must fail
in Suite with the same reason. A leaf that passes in Suite but fails on the device must show the
device's reason.

## H6.8 Manually restore entries into the offline queue

**Responsibility.** Let the user restore selected entries into the device's offline store as pinned
copies or pending changes. Suite starts a restore only after H6.6 and H6.7, and the device confirms
each one.

**Design.** The user selects entries that passed both checks and chooses, per entry, a pinned copy
for offline display or a pending change to publish again. Suite first checks room against the
listing and warns when the selection cannot fit. It then requests one restore per entry. The
device derives the path, verifies the leaf, opens it, checks capacity, shows the identity, value,
kind, freshness and any record it replaces, and writes one record
([F4.6](f4-merkle-trie.md#f46-restore-verified-leaves-into-the-offline-queue)). A pending change is
published later as a new change above the current head, never as a revert.

Suite shows a per-entry outcome: restored, unchanged because the bytes are identical, declined,
refused by the device with its reason, or not stored for lack of room.

**Invariants.** One request restores one entry. Suite never sends a value of its own: the device
reads the leaf from the replica. A restored pending change carries no write authority beyond the
user's confirmation, and any differing published value later asks the user.

**Failure handling.** A full store is refused before the screen. The device never evicts, so Suite
offers to erase a record on the device. If the session breaks, Suite reads the listing on
reconnect and marks entries already restored. Restoring one again is a no-op.

**Open questions.** F4.6 is undecided. Restoring from an earlier root, the base counter of a
restored change, and one confirmation per entry against a batch confirmation are open there.

**Verification.** Tests restore pinned and pending, fill the store, decline in the middle of a
selection, and cut the connection between entries.

## H6.9 Test Suite WARD user flows

**Responsibility.** Show that every H6 flow tells the user the truth about what the device
accepted, and that no failure path leaks confidential data.

**Design.** Tests drive Suite against the emulator, a wardd with an emulated manager and a
scriptable replica that can serve tampered material. Unit tests cover the state labels, filters
and completeness rules without a device.

| Flow | Cases |
| --- | --- |
| Listing | Complete and incomplete groups, invalid and unnamed identities, other applications' leaves, pointers. |
| Key requests | Approval, decline, cancellation, missing role, locked device, global key set. |
| Entry management | Add, change, delete, lost race, lost reply, full store. |
| Pending and batches | Batch of eight, conflicts, discard, revert declined and approved. |
| Sync and recovery | Manager down, restored or behind, diverged histories, replica behind, late changes. |
| Manual restore | Failed decryption, invalid proof, untrusted root, device rejection, full store. |
| Interrupted sessions | Disconnects and power cuts during key release, publication, batch, recovery and restore. |

**Invariants checked.** Suite never shows an entry as current, landed or restored unless the device
said so in this session. After every rejected case, Suite's view matches the device's listing.

**Confidentiality checks.** Each test captures analytics events, crash reports and logs. It fails
if any captured text contains a test identifier, value, application name or key byte.

**Verification.** Results feed [verifying WARD](../ward_testing.md) and
[checking the trust boundaries](../ward_adversarial_testing.md). Cases that cannot run before
the firmware and wardd designs land stay listed as pending.

## Related

- [Participants and channels](../ward-channels.md)
- [Entry privacy](../ward_leaf_encryption.md): [keys](../ward_leaf_encryption.md#keys),
  [lookup](../ward_leaf_encryption.md#lookup) and
  [listing and restore](../ward_leaf_encryption.md#listing-and-restore)
- [The authenticated tree](../ward-trie.md) and
  [recovery after data loss in Evolu](../ward-trie.md#recovery-after-data-loss-in-evolu)
- [Transitions and sessions](../ward_transitions.md) and
  [competing writers](../ward_transitions.md#competing-writers)
- [Recovering manager history](../ward_roll_forward.md)
- [WARD Manager](../ward_manager.md#catching-up-a-second-trezor)
- [User stories](../user_story.md)
- [Threat model](../threat_model.md) and [security gaps](../gaps.md)
- [Verifying WARD](../ward_testing.md) and
  [checking the trust boundaries](../ward_adversarial_testing.md)
