# S1 Suite backup UX

Back to the [task index](index.md).

**Depends on:** [F3](f3-confidential-entries.md) (and
[F3.2](f3-confidential-entries.md#f32-encrypt-and-decrypt-offline-cache-entries) for S1.2).

S1 is the Suite side of the offline cache. It covers two things a user can do before any replica or
manager exists. The user can register wallet policies whose approvals the Trezor keeps. The user
can also back up local work so that it survives the loss of the device, as described in
[backing up local work](../user_story.md#backing-up-local-work). Both rest on records in the
device's offline store ([F1](f1-offline-cache.md)).

Suite is never the authority over these records. The device decides whether a policy is approved
and whether a backup is genuine. Suite explains the choice, collects the user's intent and carries
bytes between the device and a file. Every status Suite shows is a hint that the next device
operation can contradict.

None of S1 is built. Suite has no policy registration screens and no WARD views. On the device,
export and restore of one named queued change work today, with a plaintext export
([F1.4](f1-offline-cache.md#f14-implement-authenticated-queue-backup-export),
[F1.5](f1-offline-cache.md#f15-implement-backup-validation-and-restore)). The host-facing listing,
policy approvals, sealed exports and application key release are designs.

Policies, identifiers, values and backup contents are confidential under Suite's rule for account
data. A policy carries extended public keys and a user-chosen name. None of this may reach
analytics, crash reports, logs, breadcrumbs or any remote endpoint. Error reports carry only the
kind of failure.

## S1.1 Build Suite policy registration and offline views

**Responsibility.** Let the user register a wallet policy on the Trezor from Suite. Show, for each
policy, whether the connected Trezor can reuse it without a host service or a network.

**Design.** The user creates or imports a policy in Suite and chooses to register it. Suite checks
what it can before it asks the device: the policy parses, it fits the per-value limit, and its
name differs from every approved policy Suite saw in this wallet. The device then validates the
policy, checks capacity, shows the template, keys and name, and stores the approval on
confirmation ([F1.6](f1-offline-cache.md#f16-connect-policy-registration-and-offline-reuse)).
Suite reports one outcome: registered, already registered with identical bytes and no screen,
name already taken, store full, or declined.

The offline view lists Suite's policies for the active passphrase wallet with their status on the
connected Trezor. Suite reads the device's listing
([F1.3](f1-offline-cache.md#f13-add-listing-and-storage-capacity-handling)) and matches each policy
by the digest that names its approval. The view also shows the room left in the store and how many
records cannot be read. An approval lives on one Trezor. Another device of the same wallet lacks it
until the user restores a backup (S1.2) or the [migration](f8-migration.md) publishes it.

**Invariants.** The device decides at use time by comparing the stored bytes with the presented
policy. A status not read from the device in this session is shown as not checked. Suite never
creates, edits or removes an approval itself. Removal goes through the device with a hold.

**Failure handling.** A full store is refused before any screen. Suite explains that the device
never evicts and lets the user erase a record on the device
([F1.2](f1-offline-cache.md#f12-implement-offline-add-update-delete-and-lookup)). A passphrase
switch reloads the view, and the other wallet's approvals disappear from it.

**Verification.** Emulator tests register a policy, register it again, collide on a name, fill the
store, decline, switch passphrase, and present a policy that differs in one byte.

**Open questions.** Suite can match approvals only if the listing includes policy records and the
digest encoding has shared vectors. Where Suite keeps the policies themselves is not decided.

## S1.2 Build Suite backup and restore actions

**Responsibility.** Let the user back up selected offline records to a file and restore them onto
any Trezor of the same wallet. The device is the only judge of whether a backup is genuine.

**Design.** Export starts from the listing. The user selects queued changes and policy approvals.
For each record, the device shows the value and says that it leaves the device. Under
[F3.2](f3-confidential-entries.md#f32-encrypt-and-decrypt-offline-cache-entries) the export is
sealed under the application's cache key, and a queued change or approval keeps its wallet
authentication. Suite offers backup only once exports are sealed, so it never writes a plaintext
file. Suite gathers the records into a file that the user saves. Suite keeps no copy and
sends nothing to Suite Sync or any server. Pinned copies are not offered, because they carry no
write authority and cannot be restored as intents. The replica serves them again
([H6.8](h6-suite-ward-ux.md#h68-manually-restore-entries-into-the-offline-queue)).

Restore reads the file and sends one record at a time. The device verifies the authentication
before any screen, checks capacity, names what the restore replaces, and says the change comes
from a backup and is not applied
([F1.5](f1-offline-cache.md#f15-implement-backup-validation-and-restore)).
Restoring an approval shows the policy again. Suite reports each record as restored, declined,
refused or not stored for lack of room.

**Invariants.** Suite never alters a record. A restored change is queued without a base counter, so
any differing published value later asks the user
([keeping a contact while offline](../user_story.md#keeping-a-contact-while-offline)). A restore
never moves the stored head.

**Trust boundaries.** A backup can bring back a change the user discarded or one already published
([F7.6](f7-rollback-batching.md#f76-protect-recovery-against-authorization-replay)). Suite warns
before restoring. The device's confirmation and the conflict check at publication are the controls.

**Failure handling.** Suite rejects a malformed file before it contacts the device. A refused record
came from another wallet or was altered, and Suite says it cannot tell which. After an interruption
Suite reads the listing again and marks records already restored. A second restore replaces a
record with the same bytes.

**Verification.** Emulator tests round-trip a queued change and an approval, restore under another
passphrase, flip one byte, fill the store and cut the connection between records.

> **Conflict:** Export is plaintext today. This page offers backup in Suite only once exports are
> sealed.

## Related

- [Backing up local work](../user_story.md#backing-up-local-work) and
  [keeping a contact while offline](../user_story.md#keeping-a-contact-while-offline)
- [What each party learns](../threat_model.md#what-each-party-learns)
- [Entry privacy](../ward_leaf_encryption.md) and its [keys](../ward_leaf_encryption.md#keys)
- [Participants and channels](../ward-channels.md#wallet-channel)
- [Access and display gaps](../gaps.md#access-and-display)
- [Mini-WARD to MVP](../miniscript_to_mvp.md)
