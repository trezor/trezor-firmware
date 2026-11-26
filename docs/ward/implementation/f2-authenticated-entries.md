# F2 Authenticated entries

An entry has two names. The application knows it by its `leaf_identity`: `device_id`, `app_id`
and an identifier. The host knows it only by its `entry_key`, which the Trezor derives from the
identity under `K_path`. The entry itself is `leaf_content`, sealed under `K_data` as
`sealed_content`. The identity is sealed under `K_ident` as `sealed_identity` and stored beside
the leaf. The layout, keys and sealing follow [entry privacy](../ward_leaf_encryption.md).

The trie itself keeps an entry at its path and current. Authenticating entries without the trie
would give no rollback resistance.

F2.1 derives the keys and the canonical identity that every `entry_key` comes from. F2.2 defines
what the sealed parts authenticate and how the device checks them. F2.3 carries the resulting
records between the device, the wallet application and wardd, and pins shared test vectors.

## F2.1 Implement record identities and derive entry keys

**Responsibility.** Turn the name an application uses into a canonical `leaf_identity` and its
`entry_key`, and derive the keys WARD uses.

**Design.** WARD starts with one global key set, derived with SLIP-21 from the wallet seed, which
includes the passphrase ([keys](../ward_leaf_encryption.md#keys)):

| Key | Lets its holder |
| --- | --- |
| `K_path` | Compute the `entry_key` of an identifier it knows |
| `K_ident` | Read `leaf_identity` |
| `K_data` | Read `leaf_content` |

The three keys stay distinct, so each remains a separate capability. Per-application data keys,
`K_data(app)`, are envisioned; `K_path` stays global. Keys that authorize changes are separate and
never leave the device ([F3.1](f3-confidential-entries.md#f31-derive-offline-cache-encryption-keys)).

`leaf_identity` length-prefixes `device_id`, `app_id` and the identifier
([leaf](../ward_leaf_encryption.md#leaf)). `device_id` is empty for an entry shared by all devices,
otherwise the one-byte ID the firmware assigns. `app_id` is the domain the WARD service assigns to
the caller, never a name the caller picks. It is part of `leaf_identity`, so applications get
separate paths even under the global key set. `entry_key` is HMAC-SHA256 under `K_path` over a
versioned label followed by `leaf_identity`. `entry_type` is not part of the identity, so one
identity has exactly one leaf, whether it holds a value or a pointer.

The device always computes `entry_key` itself. A request names an identifier, never a key, so a
host cannot aim a read or a write at a slot of its own choosing.

**Invariants.** The encoding is injective and canonical: every field is length-prefixed, and a
shared entry has exactly one form, the empty `device_id`. Without `K_path`, an `entry_key` reveals
nothing about its identity. It is stable, so a host can link repeated lookups of one entry, and it
can associate a known or guessed identifier with its key by watching a lookup
([what each party learns](../threat_model.md#what-each-party-learns)). `app_id` separates entries;
the [application role](../ward-channels.md#wallet-channel) decides who may ask.

**Failure handling.** A missing identifier, an oversized `app_id` or identifier, or an out-of-range
`device_id` is rejected before anything is derived, fetched or shown.

**Verification.** Known-answer vectors from a fixed seed pin the SLIP-21 outputs and `entry_key`s,
with and without a `device_id`. Tests check the identity layout, refuse every non-canonical form,
accept identifiers with zero bytes, and show that two passphrases produce disjoint keys and paths.

> **Resolved:** the firmware now uses the identity layout of
> [entry privacy](../ward_leaf_encryption.md#leaf): length-prefixed fields, with an empty device
> field for shared entries. Paths and test vectors changed with it.

## F2.2 Implement identity and content authentication

**Responsibility.** Make every part the host returns either verifiably this wallet's and at the
right path, or rejected. This holds for a modified part, a part moved from another leaf and a part
from another wallet.

**Design.** Each part is sealed independently with AES-256-GCM under its own key and domain, with
`domain || entry_key` as associated data ([sealing](../ward_leaf_encryption.md#sealing)):

- **`sealed_content`.** `leaf_content` under `K_data`, domain 0x02: `entry_type`, `C_leaf` (the
  counter of the transition that wrote the entry) and the value. For a pointer, the value is the
  target's `leaf_identity`.
- **`sealed_identity`.** `leaf_identity` under `K_ident`, domain 0x04. It is not in the trie,
  because `entry_key` already authenticates it. A lookup never needs it; listing and restore do.
- **`entry_key` in the associated data.** A part moved to another leaf fails its tag. The trie
  binds content to its path only where a proof is checked, and re-adding, listing with a released
  key and restoring an export can handle a part outside such a proof.
- **What the tag adds.** It shows only that a holder of the key sealed the part. A
  [released application key](f3-confidential-entries.md#f33-release-application-keys-on-demand)
  can seal too; the trie still rejects such content, because only the device produces the roots it
  trusts.

The device opens `sealed_content` only after its proof verifies against the trusted root
([lookup](../ward_leaf_encryption.md#lookup)). For listing, it opens `sealed_identity` and checks
that the identity derives `entry_key`
([listing and restore](../ward_leaf_encryption.md#listing-and-restore)).

The nonce is random, never derived from the leaf, because a rollback or a second device can write
the same `(entry_key, C_leaf)` again. `C_leaf` drives conflict detection
([competing writers](../ward_transitions.md#competing-writers)). An empty `sealed_content` marks a
deletion; an empty value is still a full ciphertext.

**Invariants.** Parts from another wallet fail at the root and again at the tag. A sealed part is
checked for its scheme byte and length before it is hashed or opened. Sealing gives no freshness;
freshness comes only from a proof against an attested root.

**Failure handling.** A malformed part, an unknown scheme, a tag mismatch or a malformed plaintext
refuses the operation. Nothing is shown and nothing is returned in part.

**Verification.** Known-answer seals use a nonce that only tests can inject. Single-bit flips go
into the scheme, nonce, tag and ciphertext. Further cases open an identity as content, open a part
at another `entry_key`, use another wallet's keys and compare an empty value with a deletion.
Every seal gets a fresh nonce.

> **Resolved:** the firmware now seals with the path in the associated data, and every domain byte
> is distinct, as [entry privacy](../ward_leaf_encryption.md#sealing) specifies. It still
> never opens a sealed identity; listing and restore will.

## F2.3 Add authenticated record messages and test vectors

**Responsibility.** Carry sealed parts between the Trezor, the wallet application and wardd
without trusting any party but the device. Pin byte-exact vectors that the firmware and every host
implementation share.

**Design.** The exchanges are the same on the [wallet and service channels](../ward-channels.md).

- **Read.** The device sends the `entry_key` it derived. The host returns `sealed_content`, or
  nothing for an absence, with the proof. For an absence it adds the witness's key and digest.
  When the device proves against a running batch root, it also names the leaf it has staged.
- **Write.** The device returns `entry_key`, both sealed parts, the new counter, the
  wallet-authenticated tag that other devices verify, the public signature for the manager and a
  wallet-authenticated retry token. A deletion returns both parts empty. A no-op returns no
  authorization, and the host acts on that absence.
- **Storage.** The host keeps the sealed parts as opaque bytes. It computes `value_digest` and
  `leaf_hash`, rebuilds the tree and serves proofs without any key
  ([leaf](../ward_leaf_encryption.md#leaf)). Each transition is replicated as one record together
  with its sealed parts ([data loss in Evolu](../ward-trie.md#recovery-after-data-loss-in-evolu)).
  The manager sees counters, roots and the public identifier, never a sealed part.

Encodings use fixed-width big-endian integers and length prefixes of explicit width, read by a
strict reader that refuses short reads and trailing bytes. A change of meaning takes a new scheme
byte or domain label.

**Invariants.** The device never accepts an `entry_key`, a root or a splice point from the host. A
response of the wrong shape is refused, for example an absence without a witness.

**Failure handling.** An interrupted exchange leaves no device state. The host repeats the request.

**Verification.** A shared fixture set lists the SLIP-21 outputs for a fixed seed, `entry_key`s for
sample identities, the identity and content layouts, fixed-nonce seals with their digests, leaf
hashes, a trie with proofs, canonical geometries and negative cases. Every implementation's tests
consume the same files. Emulator tests also send tampered host replies through the full protocol.

> **Conflict:** Only the trie vectors are shared, and only the firmware and the Python reference
> consume them. Key and sealing vectors are copied into each test suite, and the TypeScript host
> uses its own vector file.

## Related

- [Entry privacy](../ward_leaf_encryption.md): [keys](../ward_leaf_encryption.md#keys),
  [leaf](../ward_leaf_encryption.md#leaf), [sealing](../ward_leaf_encryption.md#sealing),
  [lookup](../ward_leaf_encryption.md#lookup) and
  [listing and restore](../ward_leaf_encryption.md#listing-and-restore)
- [The authenticated tree](../ward-trie.md)
- [Participants and channels](../ward-channels.md)
- [Competing writers](../ward_transitions.md#competing-writers)
- [What each party learns](../threat_model.md#what-each-party-learns)
