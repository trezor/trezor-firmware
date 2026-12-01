# F7 Batching, Reverts, and Branch Recovery

## Architectural Overview

F7 specifies multi-entry batch publication from the [F10 Unified Offline Queue](f10-offline-queue.md),
monotonic reverts to historical roots, branch rejoins, and WARD Manager (WM) roll-forward atop
[F5](f5-chain-history.md) and [F6](f6-freshness.md).

### Core Invariants

- **Clarified commit & revert counter semantics (`u32be`):**
  - A `commit` advances the counter by its sealed change count (1 ≤ n ≤ 8).
  - A `revert` advances the **WARD Manager counter by +1** (`N_wm → N_wm + 1`),
    restoring an earlier verified `root_M` (`M < N_wm`). Because M may lie arbitrarily
    far below `N_wm`, the **effective wallet counter jump** from M (or from the approving
    device's `stored_counter`, e.g., 8 → 11 carrying `root_8`) is **unbounded**
    (`N_wm + 1 - M ≥ 1`).
- **Unified queue & exact tag settlement:** Every live and offline edit (values and Stage 1
  tombstones) queues in `F10`. Claims settle solely by verified `K_auth` tags crossed on adoption;
  no stateless host retry tokens exist.
- **Explicit consent:** Reverts, rejoins, genesis roll-forwards, conflict overwrites, and discards
  always require held confirmation on the Trezor screen.

## F7.1 Implement persistent pending edit management

Delegate physical slot storage, `v1`/`v2` record encoding, and claim-journal persistence to
[F10.1–F10.3](f10-offline-queue.md):

- Maintain at most one active record (`pinned_copy`, `queued_change`, or `queued_tombstone`) per
  entry of the unlocked wallet, tracking `base_counter: u32be`, `has_verified_base: bool`,
  `generation: u32`, and `offered: bool`.
- Set `has_verified_base = true` only when queued directly from a verified current-head proof or
  `pinned_copy`; blind offline edits, backup restores (`F10.5`), and historical restores (`F4.6`)
  set `has_verified_base = false` so any differing online state raises conflict UI.

## F7.2 Prepare and validate batch transitions

In `SYNCED_FRESH` (or against `stored_head` in MVP mode), pack eligible queued records in store
order into `F -> F + n` (1 ≤ n ≤ 8) within the single-reply byte budget (sized ≥ 3 KiB
to fit at least one `2.5 KiB` BIP-388 policy record from `F1.3`/`F8` plus proof and AEAD framing):

1. Verify `F4.2`/`F4.3` proof against running root `R_i` (`R_0 = root_F`).
2. **No-op:** Matching active values settle to `pinned_copy`, and absent/already-tombstoned targets
   clear `queued_tombstone`, without incrementing i.
3. **Conflict:** If `R_i` holds a non-matching state and either `C_leaf > base_counter` or
   `has_verified_base == false`, raise conflict UI only when i == 0; if i ≥ 1, stop packing
   before the conflicting item and emit items 1..i.
4. **Fold:** Increment i (1 ≤ i ≤ n), seal with `C_leaf = F + i` (`u32be`), and derive `R_i`
   (`F4.4`).

If n == 0, apply local no-op settlements and stay `SYNCED_FRESH`. For n ≥ 1, pre-check claim
capacity, write all n claims (`F10.3`) sharing the batch `K_auth` tag, mark `offered = true`,
enter `POST_SIGN_STALE`, and emit the `K_auth` tag + WM signature.

## F7.3 Implement batch confirmation, settlement, and cancellation

- **Adoption settlement (`F6.6` `adoption_intent`):**
  1. Matched `wallet_tag` claims with `claim.generation == record.generation` convert
     `queued_change -> pinned_copy` (or erase a landed `queued_tombstone`) and free the claim; if a
     newer local generation exists, update `base_counter = claimed_write_counter`, set
     `has_verified_base = true`, and free the old claim.
  2. When adopting in a live WM write session, reclaim all uncrossed claims (`offered = false`, free
     claim slot) so displaced writes/batches re-evaluate cleanly against the new head.
  3. Whenever an adoption crosses a revert (`revert_count > 0` or `pending_revert_tag` with
     `to_root != prior_stored_root`) or completes a `Rejoin`, clear `has_verified_base = false` on
     all unoffered queued records so restored older `C_leaf` counters cannot mask conflicts.
- **Conflict UI:** **Publish Queued**, **Keep Published** (save online value as `pinned_copy` or
  erase if online is a tombstone), or **Defer**.
- **Discard:** Hold-to-confirm erases the local record and claim (in-flight host signatures cannot
  be revoked if their session is still current).

## F7.4 Authorize reverts with monotonic counters

Permitted in `SYNCED_FRESH`, `ROUND_ATTESTED` (when Evolu lacks tail records up to `N_wm`, e.g.,
device at M = 8, WM at `N_wm = 10`), or `WM_BEHIND` (`N_wm < stored_counter`):

- **Target verification (`M < N_wm`):**
  1. **Walk:** Backwards `F5.2` `K_auth` walk from live `N_wm` to `(M, root_M)` (passing exact
     `stored_head` if `M ≤ stored_counter ≤ N_wm`; needs no intermediate WM
     receipts).
  2. **Attested target:** Verify cached WM receipt for `(M, root_M)` (`F6.2`) plus `M`'s `K_auth`
     tag (for `M > 0`). Walk `M -> stored_head` if `M ≥ stored_counter`; warn of
     unwalkable discarded local progress if `M < stored_counter`.
- **Durable `pending_revert_tag` & session closure:** Show `stored_counter`, `N_wm`, `M`,
  `N_wm + 1`, and `M`'s Manager-signed date; require hold-to-confirm. Persist `pending_revert_tag`
  in the head slot (`F6.1`) before releasing `N_wm -> N_wm + 1` (`root_M`), close the round
  (`-> UNSYNCED`), and adopt `(N_wm + 1, root_M)` directly on the follow-up sync (e.g., 8 → 11).

## F7.5 Implement fork and missing-history recovery

- **Rejoin (`WM_FORKED`, fail-closed LCA):** Verify `K_auth` chains on both `N_wm -> K` and
  `stored_head -> K` down to `(K, root_K)` (`K < stored_counter`) where each branch's
  immediate step out of `(K, root_K)` differs in `(to_counter, to_root)`. Fail closed if
  `stored_head -> K` records are unavailable. After hold-to-confirm, adopt `N_wm` via `F6.6`,
  reclaim claims, and reset unoffered `has_verified_base = false`.
- **Two-pass WM roll-forward (`WM_BEHIND`):**
  1. *Pass 1 (O(1) RAM):* Stream forward from `N_wm`—or from genesis `(0, SHA-256(0x02))` in
     `WM_BEHIND(unregistered)`—to `K`, verifying every step's `K_auth` tag + historical WM receipt
     and computing a rolling `SHA-256` digest. If `K ≥ stored_counter`, match exact
     `stored_head`; if `K < stored_counter`, stream `K_auth` links `K -> stored_head` to
     prove `K` lies on this device's branch.
  2. *Pass 2 (non-persisting):* Show `N_wm` (or explicit `"Manager lost wallet registration;
     recovering from genesis"` notice), `stored_counter`, `K`, and `K`'s WM date; after one hold,
     re-stream `start -> K`, verify the rolling digest, emit fresh session `Ed25519` signatures
     (prefixed by genesis enrollment when `unregistered`), transition to `UNSYNCED`, and **persist
     nothing** so the device never strands on an unaccepted branch.

## F7.6 Protect recovery and queue flows against authorization replay

Every transition signature binds `kind`, `ward_id`, `from_head`, `to_head`, and `session_nonce`:
reverts close the session and consume `pending_revert_tag` once; rejoins consume the `WM_FORKED`
round; two-pass roll-forwards verify full ancestry before signing; Stage 2 purges (`F4.5`) require
`SYNCED_FRESH` + verified tombstone proof; and claims settle strictly by `wallet_tag` +
`generation`.

## Planned Post-MVP Extensions

- **Unbounded revert target bridge (`F5.1`):** Bind `target_counter: M` into
  `TAG_REVERT` so secondary devices at ≤ M walk directly `(N_wm + 1, root_M) → (M, root_M)`
  without missing Evolu links `M + 1 .. N_wm`.
- **Guided dead-branch re-addition, closure records, & emergency force-rejoin:** Three-way per-entry
  recovery after rejoins/reverts and consent-based adoption when local dead-branch links were lost.