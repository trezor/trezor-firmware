# F3 Authenticated entries

The application names an entry by its `leaf_identity`; the host sees only its `entry_key`, which
the Trezor derives under `K_path`. The trie leaf commits to the entry's content; its identity is
stored beside it ([entry privacy](../ward_leaf_encryption.md)). [F5](f5-confidential-entries.md)
later seals both parts without changing what the trie commits to.

- The device always derives `entry_key` itself; a host never picks the path of a read or write.
- Every returned part is verifiably this wallet's and at the right path, or refused.
- Authentication gives no freshness; that comes from proofs against an attested root
  ([F2](f2-merkle-trie.md), [F4](f4-chain-history.md)).

## F3.1 Implement record identities and derive entry keys

Derive the global SLIP-21 key `K_path` from the seed (with passphrase)
([keys](../ward_leaf_encryption.md#key-hierarchy-slip-21)). Then:

```
leaf_identity = len8(device_id) || device_id || len8(app_id) || app_id
                || len16(identifier) || identifier
entry_key     = HMAC-SHA256(K_path, "WARD PATH v1" || leaf_identity)
```

An empty `device_id` means an entry shared by all devices
([device ID](../ward_leaf_encryption.md#canonical-binary-encodings--tombstones)). `app_id` is assigned by the WARD service, never
chosen by the caller. `entry_type` lives in `leaf_content`, so one identity has one leaf. Missing
or oversized fields are refused before anything is derived. An `entry_key` is stable, so a host
can link lookups ([what each party learns](../threat_model.md#what-each-party-learns)).

Derive the change-authorizing keys as well: the wallet authentication key `K_auth` (transitions,
queued intents, retry tokens) and the Ed25519 key whose public key, `ward_id`, identifies the
wallet to the manager; only that public key is exported.

Derive the keys [F5](f5-confidential-entries.md) seals with here too, so every WARD key comes from
one place:

```
K_x         = SLIP21(seed, ["ward", "K_x"])          for K_x in K_path, K_ident
K_data(app) = SLIP21(seed, ["ward", "app", app_id, "K_data"])
```

`K_path` and `K_ident` never leave the device and stay global: `app_id` already separates paths,
and the identity names the application, so its key cannot depend on `app_id`
([keys](../ward_leaf_encryption.md#key-hierarchy-slip-21)). Content is sealed under the writing
application's `K_data(app)` from MVP1, so a key released in MVP2
([F5.3](f5-confidential-entries.md#f53-release-application-keys-on-demand-mvp2)) opens that
application's values and nothing else; the global `["ward", "K_data"]` is retired and never reused.
A released application key reveals nothing about its parent or siblings. Never reuse a label.

## F3.2 Implement identity and content authentication

Fix the leaf's content and what the trie commits to:

```
leaf_content = len8(entry_type) || entry_type || C_leaf(4B BE) || value
value_digest = sha256(0x03 || stored content)
leaf         = sha256(0x00 || entry_key || value_digest)
```

- The identity is authenticated by its path: only the device derives `entry_key` from it.
- The content is authenticated by a proof against a trusted root ([F2](f2-merkle-trie.md)). The
  trie commits to the stored content only, so the digest is keyless and a host can serve proofs.
- An empty stored content is a deletion.
- `C_leaf` (counter of the writing transition) drives
  [conflict detection](../ward_transitions.md#competing-writers).

Parse both layouts strictly: fields that overrun, trailing bytes and non-canonical encodings are
refused. Any malformed part refuses the whole operation and is never reported as absence.

## F3.3 Add authenticated record messages and test vectors

Define the exchanges on the [wallet channel](../ward-channels.md#wallet-channel). Every WARD message
is experimental: the device answers it only with experimental features enabled.

- **Read:** device sends `entry_key`; host returns `sealed_content` and proof, or a witness key,
  digest and proof for absence. In a batch, proofs are against the root after prior staged edits.
- **Write:** device returns `entry_key`, both sealed parts (empty for a deletion), the new
  counter, the wallet authentication tag, the public signature for the manager and a retry token.
  A no-op returns no authorization. A flush of the offline queue answers with the same write ack.
- **Storage:** hosts keep sealed parts verbatim, compute digests and serve proofs without keys;
  each transition is replicated with its sealed parts
  ([data loss in Evolu](../ward-trie.md#recovery-after-data-loss-in-evolu)). The manager never sees
  a sealed part.

Use fixed-width big-endian integers, explicit-width length prefixes and a strict reader. The device
never accepts an `entry_key`, root or splice point from a host and refuses a reply of the wrong
shape. One shared fixture set (keys, `entry_key`s, layouts, fixed-nonce seals, leaf hashes, a trie
with proofs, negative cases) is consumed by every implementation.

