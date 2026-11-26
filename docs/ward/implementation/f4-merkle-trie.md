# F4 Merkle trie

**Schedule:** 29 working days, 2026-11-16 to 2027-01-07. Back to the [task index](index.md).

The Trezor verifies entries against a root it trusts and computes the next root for its own
changes, without storing the trie. The host holds the trie and serves proofs.

## F4.1 Implement canonical leaf and branch hashing

Calculate deterministic leaf and branch hashes, with matching host and device representations.

## F4.2 Implement membership proof verification

Check membership proofs against the trusted root before accepting a record as present.

## F4.3 Implement non-membership proof verification

Check absence proofs against the trusted root before accepting a record as missing.

## F4.4 Implement insert and update root calculation

Calculate the next trie root for authenticated insertions and updates, without storing the complete
trie.

## F4.5 Implement deletion

Calculate roots after a deletion, including branch collapse and the empty trie.

## F4.6 Restore verified leaves into the offline queue

Verify the leaf proof against the trusted root, decrypt and authenticate its contents, and require
device authorization before inserting the leaf into the offline queue. The plan marks this task as
still open to discussion.

## F4.7 Test manual queue restore validation and interruption

Reject invalid proofs, tampered leaves and unauthorized restores. Test queue capacity, duplicates,
and interruption without partial insertion.

## F4.8 Listing of all or filtered entries

Implement listing of all entries, or of entries matching a filter.

## Related

- Docs: [the authenticated tree](../ward-trie.md)
- Code on `ward-draft`: `core/src/apps/ward/trie.py`, `common.py` (`pull_leaf`),
  `delete_entry.py`; host side `python/src/trezorlib/ward_trie.py` and `@trezor/ward-core`
