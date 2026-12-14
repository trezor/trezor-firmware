# F6 Unified Offline Queue and Mini WARD Storage Evolution

## Architectural Overview

F6 evolves the shipped Mini WARD on-device cache ([F1](f1-offline-cache.md), storage namespace
`APP_WARD = 0x05`) into the **unified persistent offline queue** backing full WARD batching,
tombstone deletions, conflict tracking, historical leaf restores, and encrypted local backups
([F8](f8-rollback-batching.md), [F10](f10-migration.md)). Rather than maintaining two competing
on-device key-value stores, full WARD extends `APP_WARD` with a backward-compatible `v2` record
schema alongside a compact claim journal.

### Core Invariants

- **Zero-rewrite firmware upgrade:** Booting upgraded firmware rewrites zero `v1` records in
  `APP_WARD`. On-device readers (`F1.2` BIP-388 policy lookup) transparently read both `v1` and `v2`
  records (`queued_change` and `pinned_copy`), while `v2` `queued_tombstone` records hide the entry
  locally as deleted.
- **Non-evicting capacity bounds:** Record slots and claim-journal slots fail closed when full and
  never evict records across wallets or applications.
- **Single-record flash atomicity:** Updating a slot replaces one protected flash key atomically
  (yielding old record, new record, or explicit corruption fault—never an absent entry).

## F6.1 Unify Mini WARD (`v1`) and WARD queue (`v2`) record schemas

Coexist `v1` (`F1.1`) and `v2` records inside `APP_WARD` (`0x05`), keyed by protected storage slots:

- **Legacy `v1` record (`0x01`, read-compatible):**
  `0x01 || wallet_id_prefix: [u8; 8] || len8(scoped_app_id) || scoped_app_id || len16be(key) || key || value`
  When replication is enabled (`F10`), an untouched `v1` record is interpreted in-memory as an
  unoffered `queued_change` with `base_counter = 0`, `has_verified_base = false`, `generation = 0`.
- **Unified `v2` record (`0x02`):**
  `0x02 || flags: u8 || wallet_id_prefix: [u8; 8] || base_counter: u32be || generation: u32be || identity_part || len16be(value) || value`
  - `flags` bitfield:
    - `bits 0..1` (`kind`): `00 = pinned_copy`, `01 = queued_change`, `10 = queued_tombstone`.
    - `bit 2` (`offered`): `1` once an authorization covering this slot left the device.
    - `bit 3` (`has_verified_base`): `1` iff queued atop a verified read at `base_counter` or an
      existing `pinned_copy`.
    - `bit 4` (`compact_id`): `0` = full `(device_id, scoped_app_id, key)`; `1` = 32-byte keyed
      identity hash (published only when the host supplies the matching plaintext identity).
    - `bit 5` (`migrated`, optional—see architectural options in `F6.2`).

  **Proposal: name a compact record by its `entry_key`.** The code names a compact record by a
  16-byte hash of the wallet and the identity. Naming it by the 32-byte `entry_key` instead lets the
  device check or refresh a compact pinned copy against the trie without the identifier, since
  proofs are looked up by `entry_key`. It costs 16 bytes per record and a `K_path` derivation per
  lookup; both names are keyed, so neither allows offline search. Restoring a verified leaf as a
  compact pinned copy ([F2.6](f2-merkle-trie.md#f26-restore-verified-leaves-into-the-offline-queue),
  [restoring miniscript policies](../use-cases/restore_miniscript.md)) needs this form.

## F6.2 Architectural options: `v1 -> v2` lazy upgrade, `migrated` bit, and `2.5 KiB` sizing

### 1. Lazy `v1 -> v2` Upgrade & Sticky Migration Completion (`F10`)

Because `v1` lacks `flags` (`offered`, `pinned_copy`), offering or settling an `F10` record must
promote that slot to `v2` while preserving passive boot invariance. Two designs can track
per-wallet `F10` migration completion:

| Design | Mechanism | Trade-offs |
| --- | --- | --- |
| **Sticky `migrated` bit** | Set `flags.migrated = 1` when a `v1` (or restored `v1` backup) record settles into `v2 pinned_copy`; preserve `migrated` across flag rewrites and clear it if replaced by a new user edit. | Distinguishes migrated Mini WARD policies from ordinary WARD `pinned_copy` entries; allows UI/device to report exact count of replicated policies even after later offline edits exist. |
| **Derived completion (no `migrated` bit)** | Omit `bit 5`; once per-wallet replication is enabled, report migration complete iff zero `v1` records remain in that wallet's scope. | Saves 1 flag bit and state-preservation rule, because every `v1` slot upgrades to `v2` upon offer/settlement; cannot distinguish migrated pins from newly created WARD pins later. |

### 2. Pool Sizing & `2.5 KiB` BIP-388 Policy Transport Budget (`F1.3` vs `F8.2`)

`F1.3` permits records up to **`2,560` bytes** (`8 KiB` total across `32` slots). To ensure `F10` and
`F8.2` can always publish max-sized BIP-388 policies:

- **Transport framing requirement:** `F8.2`'s single-reply flush payload cap **must be ≥ 3,200
  bytes** (`2,560 B` plaintext + AEAD framing + `sealed_identity` + transition metadata) so the
  mandatory "always fit the first record" invariant holds for `2.5 KiB` policies (packing n = 1
  for large policies and up to n = 8 for short address labels).
- **Pool expansion option:** Consider raising total `APP_WARD` budget from `8 KiB / 32 slots` to
  `16 KiB / 64 slots` on Trezor Safe 3/5/7 flash layouts so BIP-388 policies do not starve address
  label queueing.

## F6.3 Implement durable claim journal

Reserve a dedicated fixed-capacity table in `APP_WARD` (≥ 16 claims, supporting at least two
8-item batches or multi-wallet offers) holding:
`(wallet_id_prefix: [u8; 8], slot_idx: u16be, claimed_write_counter: u32be, wallet_tag: [u8; 32], generation: u32be)`.

- Written **before** setting `record.offered = true` or transmitting signatures (`F7.6`).
- Freed solely during adoption settlement/reclamation (`F7.6`; its `adoption_intent` record is not
  implemented) or a confirmed discard of the queued change (`WardQueueDeleteEntry`, `F8.3`).

## F6.4 Support verified leaf pinning and pending restores

Provide the storage target for `F2.6`: write verified trie leaves as `v2` `pinned_copy` or
`queued_change` records after checking `F1.3`/`F6.2` capacity and user confirmation (setting
`has_verified_base = false` for historical restores).

## F6.5 Implement authenticated queue backup export and restore

Export and restore one record at a time, bound to the wallet
([backing up local work](../user_story.md#backing-up-local-work)):

- **Export:** `WardQueueGetEntry` returns what the device holds for one entry, after an on-device
  confirmation that shows the value, as `WardQueueGetAck`. A queued change comes back with
  `pending` and a `mac`, an intent MAC under `K_auth` over the wallet, the identity and the value;
  an offline copy comes back without one. The value is plaintext by design; an unreadable record
  fails rather than reading as missing.
- **Restore:** `WardQueueSetEntry` with that `mac` verifies it before any screen, shows what it
  replaces, and on confirmation stores a queued change that is not offered and has no base
  counter, so publishing always checks for conflicts against online state. It answers `Success`.
  The MAC has no replay bound: a backup can bring back a discarded or published change.

An encrypted backup file of the whole queue, under a seed-derived backup AEAD key, is not
implemented.

## Related

- [F1 Mini WARD cache](f1-offline-cache.md), [F10 Migration](f10-migration.md), and
  [F8 Batching and reverts](f8-rollback-batching.md)
