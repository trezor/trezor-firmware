# F8 Migration from the Miniscript Store

## Architectural Overview

Mini WARD ([F1](f1-offline-cache.md)) stores BIP-388 policy approvals and scoped records solely in
each Trezor's local `APP_WARD` flash. F8 replicates those records into the wallet's authenticated
WARD Merkle trie so they survive device loss and synchronize across all Trezors sharing the seed and
passphrase. Migration introduces zero special-case wire transitions: once enabled by the user, each
`F1` record flows through the [F10 Unified Offline Queue](f10-offline-queue.md) and publishes via
standard [F7](f7-rollback-batching.md) transitions (with or without a WARD Manager).

### Core Invariants

- **Passive firmware upgrade:** Installing new firmware rewrites zero bytes in `APP_WARD`, and
  preserves identical SLIP-21 derivations (`wallet_id_prefix`, `K_auth`, `ward_id`) fixed by shared
  test vectors so existing local approvals and pre-upgrade backups remain valid.
- **Explicit per-wallet opt-in:** Nothing leaves the device until the user confirms replication on
  the Trezor screen for the currently unlocked passphrase wallet; locked wallets remain untouched.
- **Continuous local availability:** Policy records are never deleted by migration; `F1.6` offline
  policy reuse reads `v1`, `v2 queued_change`, and `v2 pinned_copy` records identically throughout.

## Enabling Replication & Head Bootstrap

- Enabling replication displays the eligible record count for the active wallet and informs the user
  that encrypted entries (exposing record count, ciphertext sizes, and update timing per
  [threat model](../threat_model.md#what-each-party-learns)) will be stored on their hosts.
- Migration requires a durable head slot (`F6.1`). An unallocated wallet first initializes/syncs
  from `(0, SHA-256(0x02))`; if the `F6.1` head-slot pool is full, migration aborts with an explicit
  slot-exhaustion notice and the wallet continues offline-only.

## Lazy `v1 -> v2` Promotion, Mapping, and Publication

1. **Identity mapping:** Each `F1.1` `v1` record retains its `scoped_app_id` (including length-prefixed
   coin/network subscope) and `key` (`identifier`); its record type maps to `leaf_content.entry_type`,
   and firmware derives `entry_key` via `K_path` ([entry privacy](../ward_leaf_encryption.md)).
   Unrecognized/corrupted records are reported without deletion; `v2` compact-ID records publish
   only when named by the host.
2. **Proof & conflict resolution (`has_verified_base = false`):** Untouched `v1` records carry
   implicit `base_counter = 0, has_verified_base = false`. Against the trusted root (`F4.2`/`F4.3`):
   - **Absent (or tombstone):** Pack into `F7.2` transition (`2.5 KiB` policies pack as n = 1
     within the ≥ 3.2 KiB flush budget; smaller records batch up to 8).
   - **Matching active type & value:** Settle immediately to `v2 pinned_copy` without a write.
   - **Differing active value:** Prompt on Trezor to **Publish Local**, **Keep Published**, or
     **Defer** (ensuring two devices with identical BIP-388 policies converge silently, while
     diverging edits require user choice).
3. **Lazy slot upgrade & migration completion (`F10.2`):** When a `v1` record is first **offered**
   (`F7.2`) or **settled** (`F7.3`), firmware atomically promotes that single `APP_WARD` slot from
   `v1` to `v2` (`F10.1`). Migration completion tracking follows the `F10.2` design: a sticky
   `flags.migrated` bit set on settlement, or completion derived from zero remaining `v1` records
   in wallet scope.

## Pre-Migration Backups & Power-Loss Safety

- Pre-migration backups verify under unchanged keys and import via `F10.5` as `v2 queued_change`
  (`has_verified_base = false`), entering normal conflict-checked replication.
- Aside from the per-wallet replication toggle, migration keeps zero cursor state: every slot is
  self-describing (`v1`, `v2 offered`, or `v2 pinned_copy`), and `F6.6` `adoption_intent` closes the
  settle-then-save power-loss window.

## Related

- [F1 Mini WARD cache](f1-offline-cache.md), [F10 Unified offline queue](f10-offline-queue.md), and
  [F7 Batching and reverts](f7-rollback-batching.md)