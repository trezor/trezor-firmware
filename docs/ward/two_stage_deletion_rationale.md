# Two-Stage Deletion Rationale (Tombstone and Gated Full Purge)

## Architectural Overview

WARD separates entry deletion into two distinct protocol operations ([F2.5](implementation/f2-merkle-trie.md#f25-implement-two-stage-deletion-tombstone-and-full-purge), [ward_leaf_encryption.md](ward_leaf_encryption.md#canonical-binary-encodings--tombstones)):

1. **Stage 1 — Logical Revocation (`Tombstone`):** A standard leaf update (`F2.4`) that writes an `AES-256-GCM` `sealed_content` payload with `entry_type = "tombstone"`, empty `value` (0 bytes), and `C_leaf: u32be` set to the writing transition's counter. Lookups (`F2.2`) report the entry as `"not found (deleted)"` and listings (`F2.8`) hide it by default while keeping its leaf in the canonical Merkle root.
2. **Stage 2 — Physical Trie Pruning (`Full Purge`):** Structural crit-bit branch collapse (`F2.5`) that removes the leaf node from the Merkle trie. Firmware permits Stage 2 strictly in a live fresh write session (`SYNCED_FRESH`) with explicit on-device user confirmation **only after verifying an `F2.2` membership proof that decrypts an existing `"tombstone"` leaf**.

Collapsing deletion into a single immediate trie-removal step simplifies immediate storage reclamation, but breaks stateless multi-device conflict detection, prevents air-gapped offline queueing and uniform batch folding, weakens policy-revocation semantics, and introduces forward Merkle root cycling.

---

## 1. Architectural Arguments for Two-Stage Deletion

### 1.1 Preserves `C_leaf` for Stateless Multi-Device Conflict Detection (`F8.2`)

Trezor firmware evaluates write conflicts in constant O(1) memory without replaying historical Evolu transitions. When flushing a queued change recorded against `base_counter` (`has_verified_base = true`), firmware determines whether another device modified the entry in the interim solely by comparing `base_counter` against `C_leaf` inside the current trie's verified leaf (`F8.2`).

- **With Stage 1 Tombstones:** Deleting an entry at counter 8 seals a tombstone carrying `C_leaf = 8`. When a second Trezor syncs from counter 5 to 8 and flushes an offline edit queued at `base_counter = 5`, proving the path at root `R_8` opens the tombstone and reveals `C_leaf = 8 > 5`. Firmware deterministically catches the intervening deletion and prompts on the Trezor screen (**Publish Local / Re-create**, **Keep Deleted**, or **Defer**).
- **Why Stage 2 must be gated on Stage 1:** Requiring Stage 2 Full Purge to prove an existing `"tombstone"` leaf prevents an untrusted host or client from bypassing Stage 1 on a live entry and erasing its `C_leaf` conflict marker prematurely.

### 1.2 Full Symmetry for Offline Queueing and `1..8` Batch Folding (`F6` & `F8.2`)

Because a Stage 1 tombstone is an ordinary `sealed_content` ciphertext (`0x05` AEAD domain, `entry_key` bound in AAD), logical deletion requires zero special-case wire framing or trie-proof machinery during everyday operation:

- **Air-gapped offline deletion:** Users can delete labels, contacts, or policy approvals while offline (`queued_tombstone` in [F6.1](implementation/f6-offline-queue.md#f101-unify-mini-ward-v1-and-ward-queue-v2-record-schemas)), and local `APP_WARD` lookups immediately reflect the pending deletion.
- **Homogeneous batch folding:** `F8.2` packs 1 ≤ n ≤ 8 mixed inserts, updates, and tombstone deletes into one atomic `F -> F + n` transition using only `F2.4` leaf-insert/update math.
- **Uniform Evolu transition rows (`H2` / `H5`):** Every replicated commit record carries a homogeneous list of `(entry_key, sealed_content)` leaf writes; `wardd` never needs a hybrid commit schema interleaving ciphertexts with unencrypted structural key-removal instructions.

### 1.3 Cryptographic Proof of Revocation for Pinned Records & Policies (`F1.6`, `F10`)

Migrated BIP-388 multisig/miniscript policy approvals (`F1.6`, [F10](implementation/f10-migration.md)) persist locally on each Trezor as `pinned_copy` records so offline signing flows can bypass repeated registration screens.

- When one Trezor revokes a policy via a **Stage 1 Tombstone** at `C_leaf = 12`, another Trezor inspecting that path verifies positive wallet-authenticated proof (`entry_key` in AAD + Merkle proof) that the policy was **explicitly revoked** at counter 12, distinguishing intentional revocation from an unmigrated local record.

### 1.4 Eliminates Routine Forward Merkle Root Cycling (`F2.1`, `H3`, `H5`)

WARD's crit-bit Merkle trie (`F2.1`) is strictly canonical and insertion-order independent. Structurally inserting a new leaf at 5 → 6 and structurally removing it at 6 → 7 restores the **exact 32-byte Merkle root from counter 5** (`root_7 = root_5`) because all remaining `(entry_key, value_digest)` pairs are unchanged.

- **Stage 1 prevents routine cycling:** Sealing a tombstone generates a fresh 12-byte CSPRNG `AES-256-GCM` nonce and stamps `C_leaf = 7`, producing a unique `value_digest` and ensuring `root_7 ≠ root_5` across normal commit histories.
- **Stage 2 preserves long-term hygiene:** Retaining Stage 2 Full Purge avoids unbounded tombstone accumulation—once devices have converged, purging reclaims Suite Sync Evolu quota (`Quota Manager`) and removes `entry_key` cardinality metadata from the active trie.

---

## 2. Comparison: Two-Stage Deletion vs. One-Step Direct Deletion

| Architectural Dimension | Two-Stage (`Tombstone` → `Gated Purge`) | One-Step Direct Deletion (No Tombstone) | Net Impact of One-Step Only |
| --- | --- | --- | --- |
| **`Edit -> Delete` vs. Offline Edit** | Caught deterministically (`C_leaf > base_counter`) | `C_leaf` destroyed; entry is merely `Absent` (`F2.3`) | Silent resurrection of deleted entries unless extra state is tracked |
| **`Absent -> Create -> Delete` Race** | Caught deterministically (`C_leaf > base_counter`) | Invisible at both base and head (`Absent` → `Absent`) | **Unfixable blind spot** even with local `existed_at_base` flags |
| **Offline Deletions (`F6`)** | Native via `queued_tombstone` leaf | Forbidden offline, or requires structural-delete queue | Degrades air-gapped UX or fragments `F8.2` / Evolu schemas |
| **Mixed `1..8` Batches (`F8.2`)** | Uniform `F2.4` insert/update folding | Must interleave `F2.4` splices with `F2.5` branch collapses | Larger firmware & host trie-verification attack/bug surface |
| **Pinned Policy Revocation (`F10`)** | Explicit cryptographic revocation at `C_leaf` | Indistinguishable from generic key absence | Ambiguous reconciliation for locally pinned records |
| **Merkle Root Uniqueness** | Unique root on every Stage 1 delete | `Insert + Delete` immediately yields `root_k+2 = root_k` | Collisions in any host index keyed by `root` alone |
| **Storage & Path Reclamation** | Reclaimed asynchronously via Stage 2 Purge | Reclaimed immediately on delete | One-step avoids deferred garbage collection |

---

## 3. Concrete Gaps If Deletion Is One-Step Only

```mermaid
sequenceDiagram
    participant A as Trezor A (Offline Queue)
    participant T as Active Merkle Trie (WM Head)
    participant B as Trezor B (Online Writer)

    Note over A,B: Shared starting state at counter M = 5 (Entry X is Absent)
    A->>T: Verify F2.3 non-membership at M = 5
    Note over A: Disconnect#59; queue X = "v_local"<br/>(base_counter = 5, has_verified_base = true)
    B->>T: Commit M = 7: Create X = "v_remote" (C_leaf = 7)
    alt Two-Stage Deletion (Stage 1 Tombstone at M = 8)
        B->>T: Commit M = 8: Seal Tombstone(X, C_leaf = 8) -> root R_8 != R_5
        A->>T: Sync to M = 8, prove X during F8.2 flush
        T-->>A: F2.2 Membership Proof -> Tombstone (C_leaf = 8)
        Note over A: 8 > base_counter (5) -> CONFLICT CAUGHT!<br/>Trezor prompts user before re-creating X
    else One-Step Direct Deletion (Node Removed at M = 8)
        B->>T: Commit M = 8: Collapse trie branch -> root R_8 == R_5 (C_leaf erased)
        A->>T: Sync to M = 8, prove X during F8.2 flush
        T-->>A: F2.3 Non-Membership Proof -> Absent (no C_leaf)
        Note over A: Absent at 5 & Absent at 8 -> CONFLICT MISSED!<br/>Silently publishes X = "v_local" at M = 9
    end
```

### 3.1 Gap 1 — Silent Data Resurrection and the `Absent -> Created -> Deleted` Blind Spot

Suppose Trezor A verifies state at counter 5 (`base_counter = 5`, `has_verified_base = true`), disconnects, and queues `X = "v_local"`. Meanwhile, Trezor B writes `X = "v_remote"` at counter 7 and deletes `X` at counter 8. When Trezor A reconnects, syncs cleanly from 5 to 8 (crossing zero reverts, so `has_verified_base` remains `true`), and flushes its queue:

1. **Silent resurrection of previously existing entries:** If `X` existed at counter 5 and Trezor B deleted it in one step at counter 8, `F2.3` proves `X` is `Absent` at counter 8. Because no leaf (and no `C_leaf`) exists, any conflict check looking only for a differing leaf with `C_leaf > 5` sees an empty slot and **silently publishes `X = "v_local"` at counter 9**, resurrecting an entry the user explicitly deleted on Trezor B.
2. **Why a local `existed_at_base` flag cannot fully fix one-step deletion:** Even if `F6.1` added an `existed_at_base: bool` flag to catch `Present at 5 -> Absent at 8`, one-step deletion **still fails completely on `Absent at 5 -> Created by B at 7 -> Deleted by B at 8`**. Because `X` was absent at counter 5 (`existed_at_base = false`) and is absent again at counter 8, Trezor B's entire lifecycle at 7..8 leaves zero cryptographic trace in `root_8`. Only a Stage 1 tombstone preserving `C_leaf = 8` catches both conflict paths.

### 3.2 Gap 2 — Air-Gapped UX Asymmetry vs. Transition-Schema Fragmentation

Without tombstones, protocol designers face an undesirable trade-off:

- **Option A (Live-only deletes):** Keep `F2.5` restricted to live `SYNCED_FRESH` sessions. Users can create and modify entries offline on their Trezor, but are blocked from deleting entries offline.
- **Option B (Structural-delete queue records):** Extend `F6`, `F8.2`, `H2`, and `H5` so commit batches mix `(entry_key, sealed_content)` updates with plaintext `delete(entry_key)` operations, increasing firmware parser complexity and immediately revealing to Evolu relays and `wardd` that specific transitions were deletions rather than updates.

### 3.3 Gap 3 — Forward Root Collisions in Host History Reconstruction (`H3` / `H5`)

Under one-step deletion, adding a temporary label at 5 → 6 and deleting it at 6 → 7 produces `(7, root_5)`—an ordinary forward commit whose root is byte-identical to an ancestor root without a `revert` tag. Any host trie cache, Evolu index, or fork-point lookup (`H5.5`) that indexes states by `root` rather than `(counter, root)` will alias counter 7 onto counter 5 or misclassify a linear chain as a cycle.

---

## 4. Operational Lifecycle for Stage 1 and Stage 2

To retain all conflict-safety guarantees while bounding long-term storage growth:

- **MVP1 one-step delete:** Before the offline queue exists (MVP2), a delete removes the leaf in one step without a tombstone, as `WardDeleteEntry` does today: no queued edit can exist for a lost `C_leaf` to hide. Stage 1 and the gated Stage 2 apply from MVP2, when the queue arrives.
- **Default user delete (`Stage 1`):** Suite UI, Connect, and external HWI wallets execute all standard user deletions as **Stage 1 Tombstones** (`F2.5`), whether online or queued offline (`F6`).
- **Compaction / permanent erasure (`Stage 2`):** Stage 2 Full Purge is reserved for explicit user-initiated *"Purge deleted entry permanently"* actions or periodic online maintenance in `SYNCED_FRESH` once active devices of the wallet have synchronized past the tombstone's `C_leaf`.
- **Accepted post-purge boundary (`F2.5`):** Once Stage 2 physically collapses the tombstone's trie node, its `C_leaf` is intentionally removed from the current root (an accepted trade-off if a long-dormant Trezor held an unoffered offline edit from before the tombstone was created and purged). Historical encrypted records in Evolu remain unaffected unless separately pruned via owner rotation.

## Related

- [F2 Authenticated Merkle trie](implementation/f2-merkle-trie.md) (`F2.2`, `F2.5`, `F2.8`)
- [Entry privacy and leaf encryption](ward_leaf_encryption.md)
- [F8 Batching, reverts, and branch recovery](implementation/f8-rollback-batching.md) (`F8.2`, `F8.3`)
- [F6 Unified offline queue](implementation/f6-offline-queue.md) and [WARD security gaps](gaps.md)