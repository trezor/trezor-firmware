# F1 Offline Cache in Miniscript (Mini WARD)

## Architectural Overview

Mini WARD (`F1`) is the standalone, host-independent on-device record store already shipped on
`main` (`apps.ward.store`, native `trezorward` module, protected storage namespace
`APP_WARD = 0x05`). Operating with zero host service, zero Evolu replication, and zero WARD Manager
dependency, it persists PIN-protected per-wallet, per-application approvals—most notably BIP-388
wallet policy registrations.

Full WARD builds directly upon this foundation: [F10 Unified Offline Queue](f10-offline-queue.md)
evolves Mini WARD storage to hold pending changes, tombstones, pinned copies, and authenticated
backups for [F7](f7-rollback-batching.md), while [F8 Migration](f8-migration.md) replicates legacy
`F1` records into the wallet's authenticated Merkle trie once enabled by the user.

### Core Invariants

- **Strict cryptographic scoping:** Every record is isolated to a single passphrase wallet via an
  unexported seed-derived SLIP-21 wallet identifier prefix, and further isolated by `app_id` (plus
  optional length-prefixed subscope).
- **Explicit on-device user consent:** Every write, overwrite, or deletion requires prior user
  approval on the Trezor screen. Capacity exhaustion fails closed and **never evicts**.
- **Single-item storage atomicity:** Each logical record maps to one protected flash item, ensuring
  power loss during a write yields either the intact prior record or the intact new record.

---

## F1.1 Implement persistent offline record storage

Allocate a shared fixed-size pool of protected storage keys within `APP_WARD` (`0x05`) serving all
passphrase wallets and on-device applications:

- **Canonical `v1` record layout:**
  `version: u8 || wallet_id_prefix: [u8; 8] || len8(scoped_app_id) || scoped_app_id || len16be(key) || key || value`
  - `wallet_id_prefix`: First 8 bytes of the seed-derived SLIP-21 wallet identifier (never exported
    off-device). *(TODO: Lock down and document the exact SLIP-21 derivation label path alongside
    `K_auth` and `ward_id` in [ward_leaf_encryption.md](../ward_leaf_encryption.md) with shared test
    vectors.)*
  - `scoped_app_id`: Persistent application identifier with any optional subscope (coin/network)
    length-prefixed onto it so parent applications and subscopes never collide or read each other's
    records. Never renumber or reuse assigned `app_id` constants.
- **Isolation & forward compatibility:** Records belonging to another `wallet_id_prefix`, another
  `scoped_app_id`, an unrecognized `version`, or failing structural parsing are never returned,
  modified, or deleted by `F1` callers; they count solely toward global pool capacity (`F1.3`).
  *(Compatibility with `v2` queue/migrated records is specified in
  [F10.1](f10-offline-queue.md#f101-unify-mini-ward-v1-and-ward-queue-v2-record-schemas).)*

## F1.2 Implement offline add, update, delete, and lookup

Expose an internal firmware-only CRUD API (`get`, `set`, `delete`, `iter_scope`) to on-device
applications:

- **Authorization model:** Lookups and scoped iterations require no screen prompt; callers **must**
  obtain explicit on-device user confirmation before invoking `set` or `delete`.
- **Concurrency:** Storage mutations (`set`, `delete`) must serialize exclusively and never overlap
  active iterations or reads on `APP_WARD`.
- **No direct host protocol:** Hosts cannot query, write, or enumerate `F1` records directly; host
  interaction occurs solely through owning application flows such as BIP-388 policy registration
  (`F1.6`) or user-enabled WARD replication (`F8`).

## F1.3 Storage capacity handling

Enforce deterministic pre-write resource bounds across the shared `APP_WARD` pool:

| Limit | Mini WARD (`F1`) Budget | Purpose |
| --- | --- | --- |
| **Max slot count** | `32` records | Bounds flash directory entries across wallets/apps |
| **Total payload budget** | `8 KiB` (`8,192` bytes) | Caps aggregate `APP_WARD` flash footprint |
| **Max single record** | `2.5 KiB` (`2,560` bytes) | Accommodates full BIP-388 multisig/miniscript descriptors |

Check all three limits prior to mutating flash (accounting for replacement byte deltas on `set`).
Refuse writes cleanly when any limit would be exceeded; never evict existing records.

## F1.6 Connect policy registration and offline reuse

Integrate BIP-388 wallet policy registration and silent verification atop `F1.2`:

- **Registration:** Validate policy syntax and key expressions, render the policy name, template,
  and participating keys on the Trezor screen for user approval, and store a dedicated policy-type
  record keyed by `SHA-256(canonical_template_and_keys)` containing the canonical encoding and
  policy name.
  - Re-registering byte-identical policy content under the same name is an idempotent silent no-op.
  - Registering a distinct policy under an already-registered policy name within the same scope is
    refused.
- **Offline verification & reuse:** When signing or displaying an address for a presented policy,
  look up its digest in `F1.2`. An exact byte match bypasses repeated policy-registration prompts
  (preserving normal transaction/address confirmations) with zero host proof or network dependency;
  any mismatch routes back to explicit registration.
- **Removal & replication:** Deleting a registered policy requires a held on-device confirmation.
  Once [F8](f8-migration.md) and [F10](f10-offline-queue.md) are active, policy records remain
  usable offline in both `queued` and `pinned` states and can be included in authenticated queue
  backups (`F10.5`).

## Related

- [F10 Unified offline queue](f10-offline-queue.md) and
  [F8 Migration from the miniscript store](f8-migration.md)
- [Entry privacy and leaf encryption](../ward_leaf_encryption.md)