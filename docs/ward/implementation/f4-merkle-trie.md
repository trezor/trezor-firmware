# F4 Authenticated Merkle Trie

## Architectural Overview

Trezor firmware maintains zero entry payloads in the authenticated tree, persisting only a single
32-byte Merkle root alongside the wallet's `u32be` counter. The untrusted local service (`wardd`)
stores the encrypted trie, computes keyless structural hashes, and serves inclusion and
non-inclusion proofs ([the authenticated tree](../ward-trie.md)). Firmware verifies proofs to
authenticate entry presence or absence and deterministically derives successor roots for every
authorized mutation, never accepting candidate roots from a host.

### Core Invariants

- **Order-independent canonicality:** A trie root is uniquely determined by the set of
  `(entry_key, value_digest)` pairs, independent of insertion order. Because every accepted root
  descends via device-verified transitions from the empty-tree constant, all trusted roots are
  structurally canonical.
- **Proof before decryption or mutation:** Ciphertext is never decrypted (`AES-256-GCM`) and state
  transitions are never signed until the proof folds exactly to the trusted root.
- **Spatial authenticity without liveness:** Trie proofs attest membership or absence within a
  specific root, never whether that root is current
  ([what a verified read means](../threat_model.md#what-a-verified-read-means)).

---

## F4.1 Implement canonical leaf and branch hashing

Implement domain-separated `SHA-256` hashing for a path-compressed binary crit-bit trie indexed by
256-bit `entry_key` values ([leaf](../ward_leaf_encryption.md#canonical-binary-encodings--tombstones)). Bit indexing is MSB-first:
`bit 0` is the most significant bit of `entry_key[0]`, `bit 255` is the least significant bit of
`entry_key[31]`, bit value `0` routes `left`, and bit value `1` routes `right`.

| Node Type | Canonical Preimage & Digest | Width & Structural Rules |
| --- | --- | --- |
| **Value digest** | `SHA-256(0x03 \|\| sealed_content)` | Variable-length authenticated ciphertext |
| **Leaf** | `SHA-256(0x00 \|\| entry_key \|\| value_digest)` | `entry_key` = 32 B, `value_digest` = 32 B |
| **Branch** | `SHA-256(0x01 \|\| split_bit \|\| left \|\| right)` | `split_bit` = 1 B (`0..255`), `left` = 32 B, `right` = 32 B |
| **Empty tree** | `SHA-256(0x02)` | Fixed 32 B empty-trie constant |

- **Structural canonicality:** Children are positional. A single-entry trie's root is its leaf hash.
  Every branch splits at the lowest bit index (`0..255`) where its left and right key sets diverge.
  Hashing `split_bit` rather than tree depth preserves subtree hashes when subtrees move and
  invalidates every ancestor hash under path relabeling.
- **Validation:** Abort immediately as malformed if any fixed-width operand deviates from its
  required byte length.

## F4.2 Implement membership proof verification

Verify inclusion of an encrypted entry against a trusted root before opening its payload
([lookup](../ward_leaf_encryption.md#lookup-filtered-listing-and-post-revert-provenance)).

- **Proof layout & validation:** A proof is a leaf-to-root array of
  `(split_bit: u8, sibling_hash: [u8; 32])` elements (0..256 elements). Before decrypting:
  1. Validate `sealed_content` framing (`0x01` scheme byte, 12 B nonce, 16 B tag) and byte bounds.
  2. Verify `split_bit` values **strictly decrease** along the leaf-to-root array
     (`proof[0].split_bit > proof[1].split_bit > … > proof[k-1].split_bit`,
     each in 0..255, inherently capping length at 256 elements).
  3. Derive `entry_key` internally on the device, compute the leaf hash (`F4.1`), fold upward
     placing the running hash on `left` (`0`) or `right` (`1`) according to `entry_key[split_bit]`,
     and compare against the trusted root in constant time. Decrypt only upon an exact match.
- **Tombstone semantics:** A verified leaf whose decrypted `entry_type` is `"tombstone"` (`F4.5`,
  [leaf](../ward_leaf_encryption.md#canonical-binary-encodings--tombstones)) represents a logically deleted entry while preserving its
  `C_leaf: u32be` write counter for conflict detection (`F7.2`); lookups report
  `"not found (deleted)"`.
- **Verification context:** Reads verify against the durable head or a session-only
  [caught-up](../ward_manager.md#catching-up-a-second-trezor) head; writes verify strictly against
  the durable head. Single-hop, same-application pointer entries resolve their target against the
  **identical** root.
- **Failure semantics:** An unrecoverable/faulted root (`no_root`, e.g., torn flash at any counter)
  returns `"cannot verify"`. Any proof failure retains zero state and uniformly covers host omission
  or [data loss in Evolu](../ward-trie.md#recovery-after-data-loss-in-evolu).

## F4.3 Implement non-membership proof verification

Authenticate key absence while preserving strict semantic distinction between **proven trie
absence**, a **tombstone leaf (`F4.5`)**, a **present empty value**, and **unavailable/unverifiable
data**.

- **Empty trie:** Proven absent immediately without a witness iff the trusted root equals the empty
  constant `SHA-256(0x02)`.
- **Non-empty trie:** Require a host-supplied witness tuple
  `(witness_key: [u8; 32], witness_value_digest: [u8; 32], proof)`. Refuse absence if a non-empty
  trie omits a witness or if any of the three fixed-width 32-byte fields (`target_key`,
  `witness_key`, `witness_value_digest`) deviates from 32 bytes (preventing byte-boundary shift
  collisions).
- **Verification rules:** Accept absence iff:
  1. `witness_key != target_key`,
  2. `proof` is well-formed per `F4.2` (0..255 elements; 0 elements valid for a single-leaf
     trie),
  3. `target_key[b] == witness_key[b]` at every `split_bit b` in `proof`, and
  4. `Leaf(witness_key, witness_value_digest)` folds via `proof` to the trusted root.
- **Canonicality assumption:** Soundness rests on canonical roots, guaranteed inductively because
  every trusted root was derived by a wallet device starting from `SHA-256(0x02)`.

## F4.4 Implement insert and update root calculation

Derive successor roots deterministically on the device from a verified `F4.2`/`F4.3` read against
the durable head (for an unallocated wallet slot at counter `0`, initialize the base root to
`SHA-256(0x02)` per `F6.1`):

- **First insert (trusted root == `SHA-256(0x02)`):** Successor root is
  `Leaf(new_key, new_digest)`.
- **Update (membership proven via `F4.2`, including overwriting an active value or a tombstone):**
  Fold `Leaf(new_key, new_digest)` upward along the identical `proof` path.
- **Insert into non-empty trie (absence proven via `F4.3` witness):**
  1. Compute `splice_bit = first_diff_bit(new_key, witness_key)` (0..255).
  2. Fold all lower witness proof elements with `split_bit > splice_bit` (deeper
     toward the witness leaf) into a single witness subtree hash.
  3. Join `Leaf(new_key, new_digest)` and that witness subtree into a new branch at `splice_bit`,
     ordered by `new_key[splice_bit]`.
  4. Fold all remaining upper witness proof elements (`split_bit < splice_bit`)
     upward to obtain the successor root.
- **Transition lifecycle:** All edits (including queued tombstone deletes) enter the unified
  offline queue ([F10](f10-offline-queue.md), [F7.1](f7-rollback-batching.md)) and are sealed with
  write counter `C_leaf: u32be` during flush (`F7.2`). Authorize `(M, old_root) -> (N, new_root)`
  without advancing the durable head; adoption occurs only on a subsequent verified sync
  ([from approval to adoption](../ward_transitions.md#from-approval-to-adoption)). In batched
  writes, each entry proves against and transforms the preceding entry's derived root. Abort before
  rendering any screen on proof failure; handle lost publication races uniformly by reclaiming
  superseded claims and re-offering queued edits against the newly adopted head (`F7.3`).

## F4.5 Implement two-stage deletion (tombstone and full purge)

Support conflict-safe logical deletion alongside explicit trie-node removal so intervening edits
remain visible to `C_leaf` conflict checks (`F7.2`) until intentionally purged.

**MVP1: one-step delete.** Before the offline queue exists (it comes with MVP2, `F10`), a delete
removes the leaf through its proof in one step, without a tombstone, as `WardDeleteEntry` does
today. No queued edit can exist yet whose conflict a lost `C_leaf` would hide. From MVP2 deletes
follow the two stages below; the purge's condition without the WARD Manager, in place of
`SYNCED_FRESH`, is open.

The two stages:

1. **Stage 1 — Tombstone delete (logical delete, offline-queueable):**
   - Replaces an active entry with a sealed `leaf_content` carrying `entry_type = "tombstone"`,
     `C_leaf: u32be`, and empty `value` ([leaf](../ward_leaf_encryption.md#canonical-binary-encodings--tombstones)) via standard `F4.4`
     leaf update.
   - Queueable offline in `F10`/`F7.1` (`queued_tombstone`) and packable into `F7.2` batches
     alongside value edits. If proven already absent (`F4.3`) or already `"tombstone"` at flush
     time, settles locally as a no-op without emitting a transition.
2. **Stage 2 — Full delete (trie node purge, tombstone-gated):**
   - Requires a live fresh write session (`SYNCED_FRESH`), explicit on-device user confirmation, and
     a verified `F4.2` membership proof opening an existing **`"tombstone"` leaf** (refusing direct
     full purge of a non-tombstone active entry; proven-absent targets are a no-op emitting no
     authorization).
   - **Root derivation:** If `proof` has zero elements, the successor root is the empty-tree
     constant `SHA-256(0x02)` (never `no_root`); otherwise, collapse `proof[0]`'s parent branch by
     promoting `proof[0].sibling_hash` unchanged and folding `proof[1..k-1]` upward.
   - *Residual caveat:* Once a tombstone is physically purged, `C_leaf` history for that key is
     removed from the current root; historical roots in Evolu still contain prior states. Pointer
     entries and target entries are tombstoned and purged independently.

## F4.6 Restore verified leaves into the offline queue

Import a trie-verified entry into the unified offline queue ([F10](f10-offline-queue.md),
[F7.1](f7-rollback-batching.md)) as either a **pinned copy** or a **pending change**, ensuring no
unproven byte reaches flash
([re-adding changes](../ward_roll_forward.md#changes-that-arrive-after-a-revert)):

- **Current vs. historical root provenance:**
  - **Current head restore:** Verify `F4.2` directly against `stored_head` (or session-only
    caught-up head).
  - **Historical root restore:** Authenticate `(M_hist, root_hist)` first via an `F5.2` chain walk
    from `stored_head` or a verified cached WM attestation receipt (`F6.2`) plus its `K_auth`
    transition tag.
- **Entry verification & pointer safety:** Derive `entry_key` from the supplied plaintext identity
  (or decrypt `sealed_identity` and verify it derives `entry_key`), verify `F4.2` membership and
  open `sealed_content` (refusing `"tombstone"` leaves as value restores), and check `F10` slot
  capacity. If the leaf is a `"pointer"`, resolve its single-hop same-application target against the
  **same** root for a `pinned_copy`, and refuse importing a followed target as a literal
  `queued_change` under the pointer's identity unless the user explicitly confirms replacing the
  pointer with a direct value.
- **Individual per-entry user approval & persistence:** Every restored entry is individually
  confirmed on the Trezor screen showing entry identity, plaintext value, target record kind, root
  provenance (freshness status, historical counter `M_hist`, and the **historical Manager-signed
  attestation date** when restoring from a historical root), and any existing local value being
  replaced (hold-to-confirm on differing values). Persist a compact value-only record (`base_counter
  = stored_counter, has_verified_base = true` when restored from `stored_head`; `has_verified_base =
  false` when restored from an earlier historical root so any differing current value triggers
  conflict review on publish). Pending restores always publish as new forward writes above the
  current head, never as reverts.

## F4.8 Listing of all or filtered entries

*(Note: `F4.7` is reserved/unassigned to preserve cross-document task numbering.)*

Enable full wallet enumeration and planned application-filtered enumeration by an authorized key
holder—either Trezor firmware directly or a host holding a
[released application key](f3-confidential-entries.md#f33-release-application-keys-on-demand-mvp2)
([listing and restore](../ward_leaf_encryption.md#lookup-filtered-listing-and-post-revert-provenance)).

- **Streaming root reconstruction:** Stream all trie leaves (including `"tombstone"` leaves so the
  Merkle root reconstructs identically) in strictly ascending lexicographical `entry_key` order,
  rebuilding the root incrementally via a bounded per-bit stack. Mark a listing **complete** iff
  keys strictly increase throughout and the reconstructed root matches the trusted root; mark all
  truncated, out-of-order, or root-mismatched streams **incomplete**.
- **Unfiltered vs. application-filtered security isolation:**
  1. Decrypt `sealed_content` (`K_data(app)` of the leaf's application), hiding `"tombstone"` leaves by default
     (unless inspecting tombstones eligible for `F4.5` Stage 2 purge) and displaying `"pointer"`
     entries unfollowed.
  2. Decrypt `sealed_identity` (`K_ident`) and verify
     `HMAC-SHA256(K_path, "WARD PATH v1" || leaf_identity) == entry_key`.
  3. **Application-filtered listing (MVP2, with `F3.3`):** Content is sealed under each
     application's own `K_data(app)`, so another application's value does not open under the
     requested key; as defence in depth, and because the listing names leaves by identity,
     **strictly skip** any leaf whose
     `sealed_identity` is missing, fails AEAD verification, fails the `entry_key` HMAC check, or has
     `leaf_identity.app_id != requested_app_id`. Never emit `"unnamed"` or `"invalid"` entries in an
     application-filtered listing or export, preventing a malicious host from stripping
     `sealed_identity` to leak another application's plaintext value.
  4. **Unfiltered wallet-wide inspection (device screen only):** Missing identities render as
     `unnamed` and HMAC-mismatched identities as `invalid`. Firmware renders listings exclusively on
     the Trezor screen unless the user explicitly confirms plaintext export to the host.

## Related

- [The authenticated tree](../ward-trie.md) and
  [entry privacy & leaf encryption](../ward_leaf_encryption.md)
- [Chain history verification](f5-chain-history.md),
  [rollback and batching](f7-rollback-batching.md), and
  [unified offline queue](f10-offline-queue.md)