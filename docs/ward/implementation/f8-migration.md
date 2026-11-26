# F8 Migration from the miniscript store

Back to the [task index](index.md).

The miniscript release keeps policy approvals and other records only in each Trezor's offline
store, scoped to a passphrase wallet and an application. A later firmware that carries WARD can
replicate the same records through the wallet's authenticated tree, so they survive the loss of a
device and reach other devices of the wallet. Migration is the step between the two. It follows the
proposal in [mini-WARD to MVP](../miniscript_to_mvp.md): after unlock, the device reads the active
wallet's records in their original application and subscope. Once the user enables replication,
it checks each eligible destination against its trusted root and seals the value. The records stay
local and are marked with a sticky flag.

Migration adds no new path into the tree. Every migrated record becomes an ordinary wallet write,
built and published the way a queued change is, so it works with or without a WARD Manager. It
needs no handover of the kind proposed in [MVP to a manager](../mvp_to_final_migration.md),
because it starts from local records, not from a head. No migration code exists yet, so this page
is a design. The plan has no subtasks either. The sections below follow the order in which the
work breaks down.

## Starting state

**Design.** After the upgrade, each record sits in the shared pool as F1 wrote it. A record is a
queued change of its wallet, has never been offered to a host, and carries a base counter of zero
because the wallet had no head when the change was made. A record restored from a backup carries no
base. The upgrade rewrites nothing. The new firmware reads the same record format, so migration
cannot lose data before the user acts.

**Invariants.** The new firmware derives the wallet identifier, the wallet authentication key and
the public WARD identifier exactly as the miniscript release did. Otherwise its records could not
be found and its backups would fail to verify. Test vectors shared by both releases fix all three
derivations.

**Edge cases.** Migration needs a stored head to write on. A wallet without one first gets it
from the host's ordinary catch-up, starting at the empty tree. The device keeps heads for a fixed
number of wallets, and a wallet that gets no head slot can be used only offline. Migration then
stops with that reason, and the records remain usable as local approvals.

## Enabling replication

**Design.** Replication is a per-wallet choice that the user confirms on the device. It is kept
beside the wallet's other settings. Until the user enables it, the device refuses to publish the
wallet's queued records, even if a host has caught the wallet up to a head. A host therefore cannot
move local-only data into the replica by syncing the device. The confirmation shows how many
records will be published and says that their values will be stored encrypted on the user's hosts.

**Trust boundaries.** Enabling replication changes what each party learns. Hosts with replica
access learn that the entries exist, their sizes and their history, but not their contents. See
[what each party learns](../threat_model.md#what-each-party-learns). Passphrase wallets that are
not unlocked are untouched. Their records migrate only when the user opens that wallet and enables
replication there.

## Mapping records to entries

**Design.** Each record keeps its namespace, identifier and subscope. Its type becomes the entry
type sealed inside the content. The device derives the entry's lookup key from the namespace,
identifier and subscope with the wallet's path key, as for any entry, so a host cannot redirect a
record to another path. See [entry privacy](../ward_leaf_encryption.md).

**Edge cases.** Only queued records of a type that WARD knows are eligible. An unreadable record is
not eligible. Migration reports it and never deletes it. A compact record keeps only a digest of
its identity, so the device cannot enumerate it. The host must name it, as for any compact queued
change.

## Checking each destination

**Design.** For each eligible record the device asks the host for the current entry at its lookup
key, with a proof against the wallet's trusted root. It accepts either a membership proof or a
proof of absence. See [the authenticated tree](../ward-trie.md).

| What the device finds | What happens to the record |
| --- | --- |
| The entry is absent. | The record is published. |
| The entry holds the same type and value. | The record settles without a write. |
| The entry holds a different value. | The device shows both values. The user keeps the published one, publishes the local one or defers. |

A base of zero means that every published value postdates the record. Any difference is therefore
a [conflict](../user_story.md#keeping-a-contact-while-offline) for the user to resolve. Two
devices that approved the same policy before migration converge: the first publishes it, and the
second finds the same value and settles.

**Trust boundaries.** The host can withhold the proof or serve one against an older root. The
device then refuses the read, and the record stays queued. A host cannot make an absent entry look
present or the reverse.

## Sealing and publishing

**Design.** The device seals the identity and the content separately with AES-256-GCM, each under
a fresh random nonce. The content carries the entry's new write counter. The device computes the
next root from the proven neighbor and authorizes the transition from its stored head M to head
N, with M < N. Several records can go out as one batch of up to eight. Each record is proven
against the root produced by the record before it, and the batch is all or nothing. See
[from approval to adoption](../ward_transitions.md#from-approval-to-adoption) and the
[counter rules](../ward_transitions.md#why-commits-count-changes-and-reverts-count-one).

**Invariants.** Before anything leaves the device, it records in flash which records it offered
and under which authorization. A record stays queued until the device adopts a head and verifies
that its own transition produced that head. A higher counter reached by another writer does not
count.

## Marking migrated records

**Design.** When an adopted head settles a migrated record, the record becomes a pinned copy of
the published value and stays on the device. Offline reuse of a policy approval keeps working
unchanged, because reuse reads the record whether it is queued or pinned. The design adds a sticky
migration mark in a spare bit of the record's flags. It is set when the record settles, whether by
publication, by a matching value or by the user keeping the published value.

**Invariants.** The mark records that the value now also lives in the replica. The device uses it
to report when a wallet's migration is complete, and keeps the record for offline use instead of
treating it as redundant. Later rewrites of the record's flags keep the mark. Today such rewrites
rebuild the flags from the queued and offered states alone, so this needs a change. A new change
queued over the record replaces it with an ordinary queued change, which needs no mark. The mark
sits in the existing flags byte, so setting it needs no extra room in the store.

> **Conflict:** The proposal names a sticky flag in one line. This page reads it as a mark set when
> a record settles. Today every flag rewrite clears all bits except queued and offered.

## Backups made before migration

**Design.** Backups exported by the miniscript release remain valid, because the tag and its keys
are unchanged. A restored record arrives queued, with no base, and migrates like any other. If its
value is already published, it settles without a write. If the user had discarded it, or another
value has since been published, the restore screen and the conflict check put the decision before
the user. The backup itself carries no replay bound. See
[backing up local work](../user_story.md#backing-up-local-work).

## Interruption and power loss

**Failure handling.** Apart from the user's choice to replicate, migration keeps no progress
state. Each record is queued, offered or migrated, so migration can stop and resume at any point.
The device records an offer before it releases the authorization. A power loss before release
leaves an offer that never landed. The next adoption finds that and offers the record again. If
the reply is lost after release, the next sync shows whether the transition landed. If it did,
the records settle. If not, they are offered again. Choosing to keep the published value replaces
the record with that value. A full store can refuse a longer value, and the record then stays
queued. An interruption between settling records and saving the adopted head can leave the two
inconsistent. This is the gap recorded under
[publication and reads](../gaps.md#publication-and-reads).

## Verification

**Verification.** Fixtures produced by the miniscript release seed an emulator with records and
backups for several passphrase wallets. Tests then upgrade the firmware and check that every
record is found byte for byte and that old backups verify. They check that nothing publishes
before the user enables replication, and they cover the three destination outcomes, batches that
lose a race and stay queued whole, and a power cut at each step of an offer. Further tests check
that the migration mark survives every flag rewrite, that a locked passphrase wallet is untouched,
and that a wallet without a head slot stops with a clear reason.

## Related

- [Mini-WARD to MVP](../miniscript_to_mvp.md) and [MVP to a manager](../mvp_to_final_migration.md)
- [Keeping a contact while offline](../user_story.md#keeping-a-contact-while-offline) and
  [backing up local work](../user_story.md#backing-up-local-work)
- [The authenticated tree](../ward-trie.md) and [entry privacy](../ward_leaf_encryption.md)
- [From approval to adoption](../ward_transitions.md#from-approval-to-adoption) and
  [competing writers](../ward_transitions.md#competing-writers)
- [What each party learns](../threat_model.md#what-each-party-learns)
- [Publication and reads gaps](../gaps.md#publication-and-reads)
