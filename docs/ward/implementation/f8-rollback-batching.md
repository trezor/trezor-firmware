# F8 Batching, Reverts, and Branch Recovery

## Architectural Overview

F8 specifies multi-entry batch publication from the [F6 Unified Offline Queue](f6-offline-queue.md),
monotonic reverts to historical roots, branch rejoins, and WARD Manager (WM) roll-forward atop
[F4](f4-chain-history.md) and [F7](f7-freshness.md).

### Core Invariants

- **Clarified commit & revert counter semantics (`u32be`):**
  - A `commit` advances the counter by its sealed change count (1 ≤ n ≤ 8).
  - A `revert` advances the **WARD Manager counter by +1** (`N_wm → N_wm + 1`),
    restoring an earlier verified `root_M` (`M < N_wm`). Because M may lie arbitrarily
    far below `N_wm`, the **effective wallet counter jump** from M (or from the approving
    device's `stored_counter`, e.g., 8 → 11 carrying `root_8`) is **unbounded**
    (`N_wm + 1 - M ≥ 1`).
- **Offline queue & exact tag settlement:** Offline edits queue in `F6` (Stage 1 tombstones are
  planned). Live writes (`WardSetEntry`, `WardDeleteEntry`) need a synced session; one that loses
  a race is presented again after a sync with its retry token (`WardWriteRetry`), and the device
  signs it again without a screen while the entry is unchanged. Claims settle solely by verified
  `K_auth` tags crossed on adoption.
- **Explicit consent:** Reverts, rejoins and discards require held confirmation on the Trezor
  screen; roll-forwards and conflict overwrites require a confirmation, not a hold.

## F8.1 Implement persistent pending edit management

Delegate physical slot storage, `v1`/`v2` record encoding, and claim-journal persistence to
[F6.1–F6.3](f6-offline-queue.md):

- Maintain at most one active record (`pinned_copy`, `queued_change`, or `queued_tombstone`) per
  entry of the unlocked wallet, tracking `base_counter: u32be`, `has_verified_base: bool`,
  `generation: u32`, and `offered: bool`.
- Set `has_verified_base = true` only when queued directly from a verified current-head proof or
  `pinned_copy`; blind offline edits, backup restores (`F6.5`), and historical restores (`F2.6`)
  set `has_verified_base = false` so any differing online state raises conflict UI.

## F8.2 Prepare and validate batch transitions

In `SYNCED_FRESH` (or against `stored_head` in MVP mode), pack eligible queued records in store
order into `F -> F + n` (1 ≤ n ≤ 8) within the single-reply byte budget (sized ≥ 3 KiB
to fit at least one `2.5 KiB` BIP-388 policy record from `F1.3`/`F10` plus proof and AEAD framing):

1. Verify `F2.2`/`F2.3` proof against running root `R_i` (`R_0 = root_F`).
2. **No-op:** Matching active values settle to `pinned_copy`, and absent/already-tombstoned targets
   clear `queued_tombstone`, without incrementing i.
3. **Conflict:** If `R_i` holds a non-matching state and either `C_leaf > base_counter` or
   `has_verified_base == false`, raise conflict UI only when i == 0; if i ≥ 1, stop packing
   before the conflicting item and emit items 1..i.
4. **Fold:** Increment i (1 ≤ i ≤ n), seal with `C_leaf = F + i` (`u32be`), and derive `R_i`
   (`F2.4`).

If n == 0, apply local no-op settlements and stay `SYNCED_FRESH`. For n ≥ 1, pre-check claim
capacity, write all n claims (`F6.3`) sharing the batch `K_auth` tag, mark `offered = true`,
enter `POST_SIGN_STALE`, and emit the `K_auth` tag + WM signature.

## F8.3 Implement batch confirmation, settlement, and cancellation

- **Adoption settlement (`F7.6`; its `adoption_intent` write-ahead record is not implemented):**
  1. Matched `wallet_tag` claims with `claim.generation == record.generation` convert
     `queued_change -> pinned_copy` (or erase a landed `queued_tombstone`) and free the claim; if a
     newer local generation exists, update `base_counter = claimed_write_counter`, set
     `has_verified_base = true`, and free the old claim.
  2. When adopting in a live WM write session, reclaim all uncrossed claims (`offered = false`, free
     claim slot) so displaced writes/batches re-evaluate cleanly against the new head.
  3. Whenever an adoption crosses a revert (`revert_count > 0`, or the approved revert with
     `to_root != prior_stored_root`) or completes a `Rejoin`, clear `has_verified_base = false` on
     all unoffered queued records so restored older `C_leaf` counters cannot mask conflicts (not
     implemented).
- **Conflict UI:** **Publish Queued**, **Keep Published** (save online value as `pinned_copy` or
  erase if online is a tombstone), or **Defer**.
- **Discard:** `WardQueueDeleteEntry` discards a queued change on a held confirmation, erasing the
  record and its claim (in-flight host signatures cannot be revoked if their session is still
  current). It touches nothing else: a record that is not a queued change answers `missing`, with
  no screen. With `local_copy` set it removes any local record instead (a pinned or settled copy,
  or an unreadable record) under its own screen. The ack says what was removed.

## F8.4 Authorize reverts with monotonic counters

Permitted only in an open round: `ROUND_OPEN` (`WardSync`, then `WardRollback` carrying the
attestation), `ROUND_ATTESTED` (when Evolu lacks tail records up to `N_wm`, e.g., device at M = 8,
WM at `N_wm = 10`), or `WM_BEHIND` (`N_wm < stored_counter`). Not after an adoption
(`SYNCED_FRESH`): an adoption closes the round.

- **Target verification (`M < N_wm`):**
  1. **Walk:** Backwards `F4.2` `K_auth` walk from live `N_wm` to `(M, root_M)` (passing exact
     `stored_head` if `M ≤ stored_counter ≤ N_wm`; needs no intermediate WM
     receipts).
  2. **Attested target:** Verify cached WM receipt for `(M, root_M)` (`F7.2`) plus `M`'s `K_auth`
     tag (for `M > 0`). Walk `M -> stored_head` if `M ≥ stored_counter`; warn of
     unwalkable discarded local progress if `M < stored_counter`.
- **Session-held approval & session closure:** Show `stored_counter`, `N_wm`, `M`, `N_wm + 1`,
  and, for an attested target, `M`'s Manager-signed date; require hold-to-confirm. Record the
  approved transition and the stored head it was approved from in the session cache (`F7.1`), not
  in flash, before releasing `N_wm -> N_wm + 1` (`root_M`); close the round and forget the
  session's WM head (`-> UNSYNCED`); and adopt `(N_wm + 1, root_M)` in the follow-up sync of the
  same session by the one verified link into it (e.g., 8 → 11).

## F8.5 Implement fork and missing-history recovery

- **Rejoin (`WM_FORKED`, fail-closed LCA):** Verify `K_auth` chains on both `N_wm -> K` and
  `stored_head -> K` down to `(K, root_K)` (`K < stored_counter`) where each branch's
  immediate step out of `(K, root_K)` differs in `(to_counter, to_root)`. Fail closed if
  `stored_head -> K` records are unavailable, and while the WM is behind the device (`wm_behind`).
  After hold-to-confirm, adopt `N_wm` via `F7.6`, reclaim claims, and reset unoffered
  `has_verified_base = false` (not implemented).
- **WM roll-forward (`WM_BEHIND`), one pass:** In the same round that found the WM behind, the
  host feeds the steps from the WM's attested head `N_wm`, oldest first, in pages of up to 16
  (`WardRollForward`), each page anchored on a fresh attestation under the same round nonce. For
  each step the device verifies its `K_auth` tag, the historical WM receipt for exactly that step,
  and that a step reaching or crossing `stored_counter` agrees with `stored_head`; it then signs
  the step again under the session nonce, keeping its kind (a revert stays a revert). The user
  confirms once, on the first page (a confirmation, not a hold); later pages must continue where
  the previous one ended, and the `final` page shows the head reached and the WM's date for its
  last step. Nothing is persisted: the host submits the signatures as ordinary advances and
  verifies again. A wallet the WM does not know is enrolled only at genesis.

## F8.6 Protect recovery and queue flows against authorization replay

Every transition signature binds `kind`, `ward_id`, `from_head`, `to_head`, and `session_nonce`:
reverts close the session, and the next adoption spends their approval; rejoins consume the
`WM_FORKED` round; roll-forwards sign only steps with a WM receipt, on the device's own history, in
the round that found the WM behind; Stage 2 purges (`F2.5`) require
`SYNCED_FRESH` + verified tombstone proof; and claims settle strictly by `wallet_tag` +
`generation`.

## Planned Post-MVP Extensions

- **Unbounded revert target bridge (`F4.1`):** Bind `target_counter: M` into
  `TAG_REVERT` so secondary devices at ≤ M walk directly `(N_wm + 1, root_M) → (M, root_M)`
  without missing Evolu links `M + 1 .. N_wm`.
- **Guided dead-branch re-addition, closure records, & emergency force-rejoin:** Three-way per-entry
  recovery after rejoins/reverts and consent-based adoption when local dead-branch links were lost.
