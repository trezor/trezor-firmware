# F10 Offline queue

**Depends on:** [F2](f2-authenticated-entries.md), [F3](f3-confidential-entries.md) and
[F6](f6-freshness.md); publication is [F7](f7-rollback-batching.md).

The device's own WARD entries, kept beside the [Mini WARD store (F1)](f1-offline-cache.md) in a
namespace of their own (`APP_AUTHDB` = 0x06): changes the user made while no host could publish
them, and pinned copies of values read by a proven lookup
([keeping a contact while offline](../user_story.md#keeping-a-contact-while-offline)). Code:
`apps.ward.offline_store`, `storage.ward`, and the `WardQueue*`, `WardPinCachedEntry` and
`WardEraseCachedEntry` requests.

- Records never leave the device except through a confirmed plaintext export
  ([backing up local work](../user_story.md#backing-up-local-work)).
- Every record is scoped to one passphrase wallet by a secret identifier derived from the seed.
- Every write, replacement or removal is confirmed on the device. The store never evicts.
- Each record is one storage item, so an interrupted write leaves the old or the new record.

## F10.1 Implement queued and pinned records

A record is named by the wallet identifier, a record type, a namespace and an identifier; the name
may be stored in full or as a digest keyed by the wallet identifier, so it cannot be listed without
the secret. The value follows with a flags byte (queued or pinned) and, for a queued change, its
base: the stored head's counter when it was queued.

Use one canonical encoder and a header that stays fixed across format versions, so an unparseable
newer record can still be found and erased. Lookups match version, wallet and full name. A read
returns valid, missing or unreadable, never missing for an unreadable record.

## F10.2 Implement queue, pin, discard, erase and lookup

- **Queue a change:** check size, record the base, show the new value beside any value it
  replaces, and say it is held, not applied. A second change to the entry replaces the first.
- **Pin a copy:** only in a synced session, store a value read by a proven lookup (a pointer as
  its resolved value).
- **Discard a queued change** or **erase a local copy** (including an unreadable one): held
  confirmation showing what is lost. Discarding never touches a pinned copy.
- **Look up:** on-device features read without confirmation and learn the value's source
  ([showing an address label](../user_story.md#showing-an-address-label)). The feature picks the
  source (proven read when synced, else local record) before asking, so a host cannot steer it.

Host requests can name only label records; the namespace separates but grants nothing. Only the
host with the WARD application role may ask on the paired Trezor Host Protocol; on older
transports the device asks before revealing a stored value
([wallet channel](../ward-channels.md#wallet-channel)). A local erase is not a WARD deletion and
vice versa. Queueing over an unreadable record is refused until the user erases it.

## F10.3 Add listing and storage capacity handling

A value may hold up to 1 KiB (a BIP-388 policy fits) and a record has its own cap. The pool has a
slot count and a byte budget. All limits are checked before any confirmation screen; a full pool
answers "erase an entry first", and a replacement pays only the size difference.

Add a host-facing listing of the active wallet's records: type, namespace, identifier, state and
value size (never the value), plus the count of unreadable records and the room left. It follows
the same host checks as a read. Digest-named records do not appear. The room left is pool-wide.
Not built yet: the listing.

## F10.4 Settle queued changes on adoption

A queued change offered for publication files a claim. When the device adopts a head, each claim is
settled by the transitions the adoption proved it crossed, never by a counter: landed changes
become pinned copies, the rest are offered again ([F7.1](f7-rollback-batching.md#f71-implement-persistent-pending-edit-management)).

## F10.5 Implement authenticated queue backup export

After a confirmation that shows the value and says it leaves the device, export one named record in
plaintext. A queued change carries an HMAC-SHA256 tag under a SLIP-21 wallet authentication key
over a domain label, the wallet's public WARD identifier, the operation and the length-prefixed
type, namespace, identifier and value, encoded independently of storage. A pinned copy has no tag.
The tag proves only that this wallet once queued these bytes: no counter, no base, no freshness.
Plaintext is the accepted exception in [what each party learns](../threat_model.md#what-each-party-learns).
An unreadable record fails the export.

## F10.6 Implement backup validation and restore

Verify the tag in constant time before any screen, so no field can be altered or moved to another
name or passphrase wallet. Check capacity, then show what the restore replaces and that the change
comes from a backup and is not applied. A restored change is queued with no base; at publication
any different published value is a [conflict](../user_story.md#keeping-a-contact-while-offline)
for the user, and an equal value settles it without a write. Only the confirmation and the conflict
check limit replay.

## Open questions

- Should restore be bounded against replay, so an old valid backup cannot bring back an outdated
  pending change? [Security gaps](../gaps.md#publication-and-reads) should record the answer.

## Related

- [F1 Offline cache (Mini WARD)](f1-offline-cache.md), [F7 Rollback and batching](f7-rollback-batching.md)
  and [F8 Migration](f8-migration.md)
- [User stories](../user_story.md) and [participants and channels](../ward-channels.md)
