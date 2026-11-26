# F1 Offline cache in miniscript

Back to the [task index](index.md).

The offline cache is the part of WARD that works with no host service, no replica and no manager.
The Trezor keeps a small set of records for each passphrase wallet in its own protected storage.
In the miniscript release these records hold wallet policy approvals, so a policy the user has
registered can be reused later without asking the host for proof. Later releases use the same
records as pinned copies of proven labels and as the queue of local changes that WARD publishes
from, as described in
[keeping a contact while offline](../user_story.md#keeping-a-contact-while-offline).

The subtasks build the store from the bottom up. F1.1 defines how records are named, encoded and
kept across restarts. F1.2 adds the operations that create, change, remove and read them, each
behind a confirmation on the device. F1.3 lets a host see what is stored and explains when the
store is full. F1.4 and F1.5 give unpublished work a way to survive the loss of the device, as in
[backing up local work](../user_story.md#backing-up-local-work). F1.6 connects the store to policy
registration, the first feature that relies on it.

## F1.1 Implement persistent offline record storage

**Design.** Records live in the device's protected storage, in a range of slots reserved for them
and separate from the ranges that hold wallet heads, host pairings and settings, so no item can be
read as another kind. The slots form one pool shared by every passphrase wallet. Each record
belongs to one wallet through a 16-byte wallet identifier that the device derives from the seed
and passphrase with SLIP-21. The wallet identifier never leaves the device.

A record names its entry in one of two forms. The full form carries a format version, a 7-byte tag
taken from the wallet identifier, and the length-prefixed record type, namespace and identifier.
The compact form replaces all of that with a 16-byte SHA-256 digest of the wallet identifier, the
namespace and type, and the identifier. Without the secret wallet identifier the compact name
cannot be searched or listed. After the name come a flags byte, the length-prefixed value and, for
a queued change, the counter of the wallet's stored head when the change was made, or zero when it
has none. One encoder produces every record, so rewriting an unchanged record writes identical
bytes.

**Invariants.** A lookup matches the format version, the wallet and the full name, never the name
alone, so the same identifier under another passphrase is another wallet's record. The leading
header stays fixed across format versions, so a firmware that cannot parse a newer record can still
find it for the user to erase. A read reports a record as valid, missing or unreadable, and never
reports an unreadable record as missing.

**Trust boundaries.** The device's storage encrypts every private item under a key protected by the
PIN and binds it to its storage location. The wallet tag grants nothing on its own. Encryption of
records under wallet-scoped keys follows in
[F3](f3-confidential-entries.md#f32-encrypt-and-decrypt-offline-cache-entries).

**Failure handling.** Each record is a single storage item, so an interrupted write leaves either
the old record or the new one. Flag changes rewrite a record in place at the same length. A record
that changes form takes over the slot of its other form, so it is never stored twice.

**Verification.** Unit tests check that a record survives a restart byte for byte, that wallets
cannot see each other's records, that both forms share the pool, and that a record of an unknown
version is found by its slot but never by identity.

## F1.2 Implement offline add, update, delete and lookup

**Design.** The device offers one operation per intent, and each asks the user before anything is
written or lost.

- **Queue a change.** The device checks the record's size limits, records the counter of the
  wallet's stored head as the change's base, and shows the new value beside any local value it
  replaces. The screen says the change is held, not applied. A second change to the same entry
  replaces the first and takes the current base.
- **Pin a copy.** Only in a synced session, the device reads the value through the same proven
  lookup a read uses, against the root it adopted, and keeps it. A pointer is kept as the value it
  resolves to. An identical value is a no-op. Replacing a different value needs a held
  confirmation. Pinning therefore needs the [authenticated tree](../ward-trie.md) and is not part
  of the miniscript release.
- **Discard a queued change.** This needs a held confirmation and never touches a pinned copy.
  When nothing is queued, the device says so without a screen.
- **Erase a local copy.** This removes any record, pinned or queued, after a held confirmation
  that shows what is lost. It is the only way an unreadable record leaves the store.
- **Look up.** An on-device feature reads a record without a confirmation and gets a note that
  says where the value came from, as described in
  [showing an address label](../user_story.md#showing-an-address-label). The feature chooses the
  source before asking: a proven read when the session is synced, otherwise the local record. A
  host cannot steer the choice by answering badly.

**Trust boundaries.** For requests from a host, the device fixes the record type itself, so a host
can name only label records. The namespace still comes from the host, so it separates entries but
grants no permission. On the paired Trezor Host Protocol only the host holding the WARD
application role may send these requests. On older transports the device asks before a stored
value reaches the screen. See the [wallet channel](../ward-channels.md#wallet-channel) and
[access and display gaps](../gaps.md#access-and-display). None of these operations is a WARD
deletion, and a WARD deletion leaves the local copy alone.

**Failure handling.** A declined confirmation writes nothing. An interrupted write leaves the
old record or the new one. A lookup of an unreadable record says a value is stored but cannot be
read.

**Verification.** Device tests cover each screen, held confirmations for destructive steps,
persistence across a power cycle, refusal to pin without a synced session or from a forged proof,
and that discarding a queued change leaves a pinned copy alone.

> **Conflict:** Queueing a value over a record this build cannot read shows a plain "queue new
> entry" screen and stores a second record beside the unreadable one, instead of refusing.

## F1.3 Add listing and storage capacity handling

**Design.** Capacity has two levels. A single value may hold up to 1 KiB, enough for a BIP-388
wallet policy and not just a label, and the whole record, including its name, has its own cap. The
pool has a fixed number of slots and a total byte budget, because it shares a flash sector with
the rest of the device's storage. Either pool limit produces the same answer: the store is full,
and the user should erase an entry first. The store never evicts. Only a confirmed erase or a
replacement removes a record. A replacement pays only the difference in size, so a full store
still accepts a value no larger than the one it replaces.

Today the device checks the per-record limits before any screen, so it never asks about a value it
could not store. It checks the pool limits only when it writes, after the user has confirmed. The
design moves the pool check ahead of the confirmation as well.

Inside the firmware, the device can already enumerate the readable full-form records of the active
wallet in slot order. Publication uses this to find the next queued change. The design adds a
host-facing listing built on that enumeration. For each record it returns the type, namespace,
identifier, state (queued or pinned) and value size, but never the value. It also returns how many
records of this wallet cannot be read, and the room left in the pool. A host uses the listing to
name records for export in F1.4 and to show the user why a write failed.

**Trust boundaries.** The listing reveals identifiers, including those of entries that an
on-device feature created and the host never saw. It therefore follows the same host checks as a
read. Compact records carry no wallet tag and cannot appear in it, so their identities stay with
the host that created them. The room left is pool-wide and reveals that other wallets use the
store. A full store reveals the same thing.

**Failure handling.** A refused write changes nothing. The listing counts unreadable records
instead of hiding them, and never deletes them.

**Verification.** Unit tests fill the pool by slots and by bytes, check that the byte budget can
bind first, that a full store refuses and keeps every record, and that a replacement fits only
when the difference fits. They also check that enumeration is scoped to one wallet. Device tests
of the listing check that it omits values and compact records.

> **Conflict:** Today the device checks the store-wide limits only when it writes, after the user
> approved the change. The design checks them before the screen.

## F1.4 Implement authenticated queue backup export

**Design.** A queued change lives in the flash of one device and nowhere else. Export lets the user
hand one named record to the host after confirming it on the device. The screen shows the value
and says it leaves the device. For a queued change, the export adds a 32-byte authentication tag,
an HMAC-SHA256 under a wallet authentication key that the device derives with SLIP-21 from the
seed and passphrase. The tag covers a domain label, the wallet's public WARD identifier, the
operation, and the length-prefixed type, namespace, identifier and value. Its encoding is separate
from the record's storage encoding, so the storage format can change without breaking older
backups. A pinned copy is exported without a tag, because it records what was read and does not
authorize a write.

**Trust boundaries.** The backup is plaintext by design. The host can hold, inspect and restore it
without any device key. This is the accepted exception recorded in
[what each party learns](../threat_model.md#what-each-party-learns). The tag does not hide
anything. It lets a device of the same wallet tell a genuine backup from one the host altered or
invented. The tag contains no counter and no freshness, so it proves only that this wallet queued
these exact bytes at some point.

**Edge cases.** A compact record is exported with the identity the host named. The device has
already confirmed that it matches the stored digest, so the backup has the same shape in both
forms. The export carries no base counter, because a restored change cannot honestly claim one.
A host can export only what it can name. The listing from F1.3 supplies the names for full-form
records.

**Failure handling.** An unreadable record makes the export fail instead of reporting it as
missing. A declined confirmation releases nothing.

**Verification.** Device tests round-trip a queued change through a backup and check that a pinned
copy exports no tag. Shared vectors for the tagged bytes do not exist yet. They are needed so that
host tools and later firmware, including the migration in F8, agree on the encoding.

## F1.5 Implement backup validation and restore

**Design.** A restore hands back a backup produced by F1.4. The device verifies the tag before it
shows anything, recomputing it from the request's fields and its own keys in constant time. Every
field written back is covered by the tag, so the host cannot swap the value, move the record to
another identifier or namespace, or restore it into another passphrase wallet. The device then
checks that the record fits and asks the user. The screen names what the restore replaces: an
unreadable record, a queued change, a pinned copy, or nothing. It also says that the change comes
from a backup and is still not applied.

**Invariants.** A restored change is queued and has never been offered to a host. Nobody knows
whether an earlier publication of it landed, so it must be offered again. It has no base counter.
When it is later published, any different published value at its entry counts as a
[conflict](../user_story.md#keeping-a-contact-while-offline) that the user resolves. A matching
value settles it without another write. A host may ask to store the restored change in compact
form.

**Trust boundaries.** The tag shows that this wallet queued these bytes. It does not show that
they should be queued now. A host can offer a change the user discarded or one that was already
published. The user's confirmation and the conflict check at publication are the controls. The
design does not add a replay bound in the miniscript release.

**Failure handling.** A wrong tag is rejected before any screen, and nothing is written. A declined
confirmation leaves the existing record as it was. The restore is a single record write, so an
interruption leaves either the old record or the restored one. Restoring a WARD leaf from the
replica into the queue is a separate, still open item in
[F4.6](f4-merkle-trie.md#f46-restore-verified-leaves-into-the-offline-queue).

**Verification.** Device tests restore a change and publish it, restore over a queued change and
over a pinned copy, and check that a backup with any altered field is refused before a screen
appears. A further test should restore a backup under another passphrase and expect a refusal.

> **Conflict:** A valid backup can be restored again later, bringing back an outdated pending
> change. The security gaps page does not list this.

## F1.6 Connect policy registration and offline reuse

This subtask is a design. Policy registration is not connected to the offline store yet.

**Design.** When the user registers a wallet policy, the device validates it, shows the template,
keys and name, and on confirmation stores an approval in the active passphrase wallet's store. The
approval is a queued record of a policy type that only the registration feature uses. It is named
by a digest of the canonical encoding of the policy's template and keys, and its value is that
encoding together with the name. Looking an approval up therefore needs only the policy the host
already presents, and two different policies never share a record. The device checks capacity
before it shows the policy. Registering a policy that is already approved with identical bytes
neither asks nor writes. To keep approvals distinguishable on screen, registration refuses a
policy whose name another approval of the same wallet already uses.

When an operation presents a policy, the device computes the same digest, reads the approval and
compares the stored bytes with the presented policy. An exact match lets the operation skip the
registration screen. The confirmations of the operation itself, such as the address or the
amounts, still appear. Any difference, a missing approval or an unreadable one counts as not
approved and leads back to registration. The device needs no host-held proof of registration
and no network, because the authority is its own record.

**Trust boundaries.** A host cannot create an approval. Host requests to queue or pin are limited
to the label type. The design lets a restore from F1.5 carry the record type, which the tag
covers, so restoring an approval needs this wallet's tag over the policy type and a confirmation
that shows the policy again. Approvals made under one passphrase are invisible under another.
Removing an approval goes through the policy feature and needs a held confirmation.

**Failure handling.** A lost or wiped device loses its approvals unless they were backed up. The
policy itself stays with the host, so a loss costs a new registration, not funds. Because
approvals are queued records, the migration in [F8](f8-migration.md) can publish them to WARD.

**Verification.** Device tests register a policy, reuse it after a power cycle without the
registration screen, present a policy that differs in one byte, switch passphrase, restore an
approval from a backup, and fill the store before registering.

## Related

- [Keeping a contact while offline](../user_story.md#keeping-a-contact-while-offline) and
  [backing up local work](../user_story.md#backing-up-local-work)
- [Showing an address label](../user_story.md#showing-an-address-label)
- [What a verified read means](../threat_model.md#what-a-verified-read-means) and
  [what each party learns](../threat_model.md#what-each-party-learns)
- [Participants and channels](../ward-channels.md) and
  [access and display gaps](../gaps.md#access-and-display)
- [Conflict detection limits](../gaps.md#publication-and-reads)
- [Mini-WARD to MVP](../miniscript_to_mvp.md)
