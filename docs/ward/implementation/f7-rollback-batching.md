# F7 Batching, Reverts, and Branch Recovery

## Architectural Overview

F7 specifies multi-entry batch publication from the [F10 Unified Offline Queue](f10-offline-queue.md),
monotonic reverts to historical roots, branch rejoins, and WARD Manager (WM) roll-forward atop
[F5](f5-chain-history.md) and [F6](f6-freshness.md).

### Core Invariants

- **Clarified commit & revert counter semantics (`u32be`):**
  - A `commit` advances the counter by its sealed change count ($1 \le n \le 8$).
  - A `revert` advances the **WARD Manager counter by $+1$** ($N_{\text{wm}} \to N_{\text{wm}} + 1$),
    restoring an earlier verified `root_M` ($M < N_{\text{wm}}$). Because $M$ may lie arbitrarily
    far below $N_{\text{wm}}$, the **effective wallet counter jump** from $M$ (or from the approving
    device's `stored_counter`, e.g., $8 \to 11$ carrying `root_8`) is **unbounded**
    ($N_{\text{wm}} + 1 - M \ge 1$).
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
order into `F -> F + n` ($1 \le n \le 8$) within the single-reply byte budget (sized $\ge 3\text{ KiB}$
to fit at least one `2.5 KiB` BIP-388 policy record from `F1.3`/`F8` plus proof and AEAD framing):

1. Verify `F4.2`/`F4.3` proof against running root $R_i$ ($R_0 = \text{root}_F$).
2. **No-op:** Matching active values settle to `pinned_copy`, and absent/already-tombstoned targets
   clear `queued_tombstone`, without incrementing $i$.
3. **Conflict:** If $R_i$ holds a non-matching state and either `C_leaf > base_counter` or
   `has_verified_base == false`, raise conflict UI only when $i == 0$; if $i \ge 1$, stop packing
   before the conflicting item and emit items $1..i$.
4. **Fold:** Increment $i$ ($1 \le i \le n$), seal with `C_leaf = F + i` (`u32be`), and derive $R_i$
   (`F4.4`).

If $n == 0$, apply local no-op settlements and stay `SYNCED_FRESH`. For $n \ge 1$, pre-check claim
capacity, write all $n$ claims (`F10.3`) sharing the batch `K_auth` tag, mark `offered = true`,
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
device at $M = 8$, WM at $N_{\text{wm}} = 10$), or `WM_BEHIND` ($N_{\text{wm}} < \text{stored\_counter}$):

- **Target verification ($M < N_{\text{wm}}$):**
  1. **Walk:** Backwards `F5.2` `K_auth` walk from live `N_wm` to `(M, root_M)` (passing exact
     `stored_head` if $M \le \text{stored\_counter} \le N_{\text{wm}}$; needs no intermediate WM
     receipts).
  2. **Attested target:** Verify cached WM receipt for `(M, root_M)` (`F6.2`) plus `M`'s `K_auth`
     tag (for $M > 0$). Walk `M -> stored_head` if $M \ge \text{stored\_counter}$; warn of
     unwalkable discarded local progress if $M < \text{stored\_counter}$.
- **Durable `pending_revert_tag` & session closure:** Show `stored_counter`, `N_wm`, `M`,
  `N_wm + 1`, and `M`'s Manager-signed date; require hold-to-confirm. Persist `pending_revert_tag`
  in the head slot (`F6.1`) before releasing `N_wm -> N_wm + 1` (`root_M`), close the round
  (`-> UNSYNCED`), and adopt `(N_wm + 1, root_M)` directly on the follow-up sync (e.g., $8 \to 11$).

## F7.5 Implement fork and missing-history recovery

- **Rejoin (`WM_FORKED`, fail-closed LCA):** Verify `K_auth` chains on both `N_wm -> K` and
  `stored_head -> K` down to `(K, root_K)` ($K < \text{stored\_counter}$) where each branch's
  immediate step out of `(K, root_K)` differs in `(to_counter, to_root)`. Fail closed if
  `stored_head -> K` records are unavailable. After hold-to-confirm, adopt `N_wm` via `F6.6`,
  reclaim claims, and reset unoffered `has_verified_base = false`.
- **Two-pass WM roll-forward (`WM_BEHIND`):**
  1. *Pass 1 (O(1) RAM):* Stream forward from `N_wm`—or from genesis `(0, SHA-256(0x02))` in
     `WM_BEHIND(unregistered)`—to `K`, verifying every step's `K_auth` tag + historical WM receipt
     and computing a rolling `SHA-256` digest. If $K \ge \text{stored\_counter}$, match exact
     `stored_head`; if $K < \text{stored\_counter}$, stream `K_auth` links `K -> stored_head` to
     prove `K` lies on this device's branch.
  2. *Pass 2 (non-persisting):* Show `N_wm` (or explicit `"Manager lost wallet registration;
     recovering from genesis"` notice), `stored_counter`, `K`, and `K`'s WM date; after one hold,
     re-stream `start -> K`, verify the rolling digest, emit fresh session `Ed25519` signatures
     (prefixed by genesis enrollment when `unregistered`), transition to `UNSYNCED`, and **persist
     nothing** so the device never strands on an unaccepted branch.

## F7.6 Protect recovery and queue flows against authorization replay

Every authorization must move the wallet only from the state it was made for to the state the user
approved, at most once. Both authenticators cover kind, wallet identity and both heads; the WM
authorization also covers the session nonce and is accepted only in that
[session](../ward_transitions.md#sessions) from the WM's current head.

| Operation | Binding |
| --- | --- |
| Revert | Starts at the attested WM head; consent names the exact transition; it ends the session, so each revert needs its own sync. |
| Rejoin | Only from an attested round; adoption closes the round. |
| Roll-forward | Only in the round that detected the restore; each page starts at the freshly attested WM head. |
| Lost race | A wallet-authenticated [retry token](../ward_transitions.md#competing-writers); any new authorization is on the current head. |
| Queued change | A claim settles only its exact transition and record generation. |

Attestations, consent and roll-forward state never outlive the connection. A backed-up queued change
has no replay bound; the user confirms the restore.

## Planned Post-MVP Extensions

- **Unbounded revert target bridge (`Option 1A`, `F5.1`):** Bind `target_counter: M` into
  `TAG_REVERT` so secondary devices at $\le M$ walk directly $(N_{\text{wm}} + 1, \text{root}_M) \to (M, \text{root}_M)$
  without missing Evolu links $M + 1 .. N_{\text{wm}}$.
- **Guided dead-branch re-addition, closure records, & emergency force-rejoin:** Three-way per-entry
  recovery after rejoins/reverts and consent-based adoption when local dead-branch links were lost.