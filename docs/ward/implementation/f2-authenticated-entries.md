# F2 Authenticated entries

Back to the [task index](index.md).

An entry has two names. The application knows it by its identity: a namespace, an identifier and
a device scope. The host knows it only by a 32-byte lookup key that the Trezor derives from the
identity under a wallet key. The entry's contents are sealed under other wallet keys. Together
with the [trie](f4-merkle-trie.md), this ensures that a host cannot read an entry, forge one, move
one to another path or carry one into another wallet without the device detecting it. Entry
privacy is described in [entry privacy](../ward_leaf_encryption.md).

The trie itself keeps an entry at its path and current. Authenticating entries without the trie,
as originally planned, would give no rollback resistance. The plan now delivers both together.

F2.1 derives the wallet-scoped keys and the canonical identity that every lookup key comes from.
F2.2 defines what the sealed parts authenticate and how the device checks them. F2.3 carries the
resulting records between the device, the wallet application and wardd. It also pins shared test
vectors, so that the firmware and every host implementation agree byte for byte.

## F2.1 Implement record identities and derive entry keys

**Responsibility.** Turn the name an application uses into a canonical identity and a private
lookup key, and derive every per-wallet key that WARD uses.

**Design.** All WARD keys are derived with SLIP-21 from the wallet seed, which includes the
passphrase. Each purpose has its own node under a WARD-specific label:

| Key | Purpose |
| --- | --- |
| Path key | Computes lookup keys. |
| Identity key | Seals the identity stored beside the tree. |
| Content key | Seals the entry's type, write counter and value. |
| Authentication key | Authenticates transitions, retry tokens and queued intents between wallet devices. |
| Signing key | Its Ed25519 public key is the wallet's public identifier towards the manager. |
| Local wallet identifier | 16 bytes that name the wallet's state in device storage. It never leaves the device. |

Devices with the same seed and passphrase derive the same keys. A different passphrase yields
unrelated keys. One key set serves all of a wallet's namespaces. A retired derivation label is
never reused.

The identity encoding is one byte of device scope (0 for an entry shared by every device of the
wallet, 1 to 255 for one device's slot), then a length-prefixed namespace of at most 255 bytes,
then the identifier, which runs to the end. Both the lookup key and the sealed identity are
computed from this one encoding. The lookup key is HMAC-SHA256 under the path key, over a
versioned domain label followed by the identity. The entry type is not part of the identity, so
one identity has exactly one leaf, whether it holds a value or a pointer.

The device always computes the lookup key itself. A request names a namespace and an identifier,
never a key, so a host cannot aim a read or a write at a slot of its own choosing. Offline records
are tagged with the local wallet identifier, so records stored under one passphrase are invisible
under another.

**Invariants.** The encoding is injective: the namespace is length-prefixed and the identifier
comes last. Without the path key, a lookup key reveals nothing about its identity. A lookup key is
stable, however, so a host can link repeated lookups of one entry. It can also associate a known
or guessed identifier with its key by watching a lookup
([what each party learns](../threat_model.md#what-each-party-learns),
[access and display](../gaps.md#access-and-display)). The namespace is supplied by the requesting
application. It separates entries but does not by itself authorize access.
The [application role](../ward-channels.md#wallet-channel) does that.

**Failure handling.** A missing namespace or identifier, an oversized namespace or an
out-of-range scope is rejected before anything is derived, fetched or shown.

**Verification.** Known-answer vectors from a fixed seed pin the SLIP-21 outputs and lookup keys,
with and without a device scope. Tests also check the identity layout, show that identifiers may
contain zero bytes, and show that two passphrases produce disjoint keys and paths.

> **Conflict:** [Entry privacy](../ward_leaf_encryption.md#leaf) length-prefixes the device ID,
> application ID and identifier, with an empty device ID for shared entries. Today's firmware uses a
> one-byte device ID, with zero for shared entries, and lets the identifier run to the end. The
> layout feeds the path, so changing it changes every entry's path and the test vectors.

## F2.2 Implement identity and content authentication

**Responsibility.** Make every record the host returns either verifiably this wallet's and in the
right place, or rejected. This holds for a modified record, a misplaced record and a record from
another wallet.

**Design.** An entry has two independently sealed parts. Each is AES-256-GCM: a scheme byte, a
fresh random 12-byte nonce, a 16-byte tag and the ciphertext. The associated data is a one-byte
domain, which separates content seals from identity seals, followed by the lookup key.

- **Sealed content.** It holds the entry type, the 4-byte counter the entry was written at, and
  the value, all under the content key. The lookup key is part of the associated data, so content
  moved to another path fails its tag even where no proof is checked, as when re-adding or
  listing. Under the trusted root, the trie also binds the lookup key to the content's digest.
- **What the tag adds.** The tag shows only that a holder of the content key sealed the content.
  A [released application key](f3-confidential-entries.md#f33-release-application-keys-on-demand)
  can seal too; the trie still rejects such content.
- **Sealed identity.** It holds the identity under the identity key and sits beside the tree,
  uncommitted. After opening it, the device recomputes the lookup key from the identity and
  requires that key to match the one the identity is stored beside. A host can withhold
  identities, which loses only names. Lookup by a known identifier does not need them. A swapped
  identity fails the recomputation.

The nonce is random, never derived from the leaf. In a lost race two devices seal the same entry
at the same counter and the host keeps both, so a derived nonce could repeat under different
plaintexts. The authenticated write counter drives conflict detection
([competing writers](../ward_transitions.md#competing-writers)). Empty content marks a deletion.
A stored empty value is still a full ciphertext.

**Invariants.** Records from another wallet fail at the root and again at the tag. Their lookup
keys also differ, and each wallet keeps its own trusted root. A sealed part is checked for its
format before it is hashed or opened. Sealing gives no freshness. Freshness comes only from a
proof against an attested root.

**Failure handling.** A malformed part, an unknown scheme, a tag mismatch or a malformed plaintext
refuses the operation. Nothing is shown and nothing is returned in part.

**Verification.** A known-answer seal uses a nonce that only tests can inject. Single-bit flips go
into the scheme, nonce, tag and ciphertext. Further cases present an identity as content, use
another wallet's keys and compare an empty value with a deletion. Every seal must get a fresh
nonce. Swapping identities between two leaves must be detected, and changing an identity must
leave the root unchanged.

> **Conflict:** [Entry privacy](../ward_leaf_encryption.md#sealing) binds the path into the
> associated data and seals identities under domain 0x03. Today's firmware uses the domain byte
> alone, and domain 0x04 for identities because 0x03 is the value digest's prefix. Today's firmware
> also never opens a sealed identity.

## F2.3 Add authenticated record messages and test vectors

**Responsibility.** Carry sealed records between the Trezor, the wallet application and wardd
without trusting any party but the device. Pin byte-exact vectors that the firmware and every
host implementation share.

**Design.** The exchanges are the same on the
[wallet and service channels](../ward-channels.md).

- **Read.** The device sends the lookup key it derived. The host returns the sealed content, or
  nothing for an absence, with the proof. For an absence it adds the witness's key and digest.
  When the device proves against a running batch root, it also names the leaf it has staged.
- **Write.** The device returns the lookup key, both sealed parts, the new counter, the
  wallet-authenticated tag that other devices verify, the public signature for the manager and
  a wallet-authenticated retry token. A deletion returns both parts empty. A no-op returns no
  authorization, and the host acts on that absence.
- **Storage.** The host keeps the sealed parts as opaque bytes. It computes digests, rebuilds the
  tree and serves proofs without any key. Each transition is replicated as one record together
  with its sealed entries ([data loss in Evolu](../ward-trie.md#recovery-after-data-loss-in-evolu)).
  The manager sees counters, roots and the public identifier, never a sealed part.

Encodings use fixed-width big-endian integers and length prefixes of explicit width. They are read
by a strict reader that refuses short reads and trailing bytes. A change of meaning takes a new
scheme byte or domain label.

**Invariants.** The device never accepts a lookup key, a root or a splice point from the host.
A response of the wrong shape is refused, for example an absence without a witness or content
where a deletion is expected.

**Failure handling.** An interrupted exchange leaves no device state. The host repeats the
request.

**Verification.** A shared fixture set lists the SLIP-21 outputs for a fixed seed, lookup keys for
sample identities, the identity and content layouts, fixed-nonce seals with their digests, leaf
hashes, a trie with proofs, canonical geometries and negative cases. Every implementation's
tests consume the same files. Today only the trie vectors are shared. The key and sealing vectors
are pinned separately in each suite, and they move into the shared set.
Emulator tests also send tampered host replies through the full protocol.

> **Conflict:** Only the trie vectors are shared, and only the firmware and the Python reference
> consume them. Key and sealing vectors are copied into each test suite, and the TypeScript host
> uses its own vector file.

## Related

- [Entry privacy](../ward_leaf_encryption.md),
  [lookup](../ward_leaf_encryption.md#lookup) and
  [listing and restore](../ward_leaf_encryption.md#listing-and-restore)
- [The authenticated tree](../ward-trie.md)
- [Participants and channels](../ward-channels.md)
- [Competing writers](../ward_transitions.md#competing-writers)
- [What each party learns](../threat_model.md#what-each-party-learns) and
  [security gaps](../gaps.md#access-and-display)
