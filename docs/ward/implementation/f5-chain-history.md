# F5 Chain History Verification

## Architectural Overview

F5 defines the cryptographic transition format (`u32be` counters) and constant-memory backwards
chain verifier that proves a candidate `(counter, root)` descends strictly through wallet-authorized
transitions from the device's trusted head. Hosts store append-only transition records, while the
WARD Manager (WM) orders steps, retains only the latest step per wallet, and attests the current
head; only a wallet device holding the seed can authorize a valid transition.

### Core Invariants

- **Clarified counter & revert semantics (`u32be`):** All counters are unsigned 32-bit big-endian
  integers (`u32be`, checked against `u32::MAX` overflow).
  - A `commit` advances the counter by its exact change count (1 ≤ Δ ≤ 8).
  - A `revert` advances the **WARD Manager counter by exactly +1** (`N_wm → N_wm + 1`,
    so `to_counter - from_counter == 1` in the MVP transition wire format), while restoring an
    earlier verified `root_M` (`M < N_wm`). Consequently, the **effective counter jump**
    between the restored historical state M (or an approving device's `stored_counter`) and the
    new head `N_wm + 1` is **unbounded** (`N_wm + 1 - M ≥ 1`; e.g., reverting to
    M = 8 when the WM is at `N_wm = 10` advances the WM 10 → 11 and moves the
    approving device 8 → 11 carrying `root_8`)
    ([counter rules](../ward_transitions.md#why-commits-count-changes-and-reverts-count-one)).
  - *(Note: Because `AES-256-GCM` leaf sealing uses fresh 12-byte random nonces, applying identical
    changes one-by-one versus batched yields the identical final counter, though distinct ciphertext
    digests and roots.)*
- **All-or-nothing adoption:** The durable head moves only after a complete, verified walk (or
  verified `pending_revert_tag` match). Refused, timed-out, or interrupted walks mutate zero
  persistent state.

---

## F5.1 Implement authenticated transition records

Define the canonical fixed-width transition preimage and dual authenticators
([sessions](../ward_transitions.md#sessions)):

- **Canonical transition payload (`T_body`, 105 bytes):**
  `kind: u8 || ward_id: [u8; 32] || from_counter: u32be || from_root: [u8; 32] || to_counter: u32be || to_root: [u8; 32]`
  where `kind` is `0x01` (`commit`) or `0x02` (`revert`), and empty trees use the fixed constant
  `SHA-256(0x02)`.
- **Dual authenticators (minted atomically when authorizing a step):**
  1. **Wallet authentication tag (`HMAC-SHA256`):** Computed under the seed-derived, device-only
     key `K_auth` over `"WARD TRANSITION TAG v1" || T_body`. Session-independent so every device of
     the wallet can verify historical chains without knowing ephemeral WM session nonces.
  2. **Publication signature (`Ed25519`):** Computed under the wallet signing key (`ward_id`) over
     `"WARD WM STEP v1" || T_body || session_nonce`, binding the step to the active WM write session
     (`F6.3`). *(In manager-free MVP builds without a WM session, sign under a distinct domain tag
     `"WARD MVP STEP v1" || T_body` verified locally by `wardd`.)*
- **Step-size, overflow, & constant-time verification:**
  - Reject any transition where `to_counter <= from_counter` (preventing `u32` wraparound).
  - Compute candidate `commit` and `revert` HMAC digests using constant-time comparison
    (`ct_memcmp`).
  - Accept a `commit` tag iff `1 ≤ to_counter - from_counter ≤ 8`.
  - Accept a `revert` tag iff **`to_counter - from_counter == 1`** (rejecting any MVP `revert` tag
    with Δ ≠ 1).
- **Signing side effects:** Minting authenticators never advances `stored_head` and immediately
  clears session freshness (`SYNCED_FRESH -> POST_SIGN_STALE`). Authorizing a `revert` persists its
  `pending_revert_tag` in the wallet head slot (`F6.1`), closes the sync round, and terminates the
  write session (`-> UNSYNCED`), requiring a fresh sync before any subsequent authorization.

## F5.2 Implement complete chain verification and adoption

Verify an unbroken `K_auth`-authenticated ancestry path from a verified anchor transition back to
the device's exact durable `(stored_counter, stored_root)` (for an unallocated wallet slot, walk
back to genesis `(0, SHA-256(0x02))` per `F6.1`):

- **Anchor & walk rules:**
  - **Zero-step anchor (`anchor.to_head == stored_head`):** Requires no history records and no
    `K_auth` tag (supporting genesis `(0, empty) -> (0, empty)` and idle refreshes per `F6.4`).
  - **Direct `pending_revert_tag` match (approving device across unbounded jump or demotion):** If
    the anchor's verified `revert` `K_auth` tag matches the wallet slot's durable
    `pending_revert_tag` (`F6.1`, `F7.4`), adopt `anchor.to_head` directly in one step—whether
    `anchor.to_counter` jumps forward across missing Evolu records (e.g., `stored_counter = 8`
    adopting `10 -> 11` carrying `root_8`), equals `stored_counter`, or demotes below
    `stored_counter`.
  - **One-step anchor (`anchor.from_head == stored_head`):** Verify only the anchor's `K_auth` tag
    and step bounds (`F5.1`).
  - **Multi-step backwards walk:** Verify the anchor's `K_auth` tag, initialize `revert_count` (`1`
    if `anchor.kind == revert`, else `0`), set `cursor = anchor.from_head`, and iteratively request
    the transition record whose `to_head == cursor`. Validate step bounds and `K_auth` tag (`F5.1`),
    increment `revert_count` if `kind == revert`, mark any open local claim (`F7.1`) matching the
    transition's `K_auth` tag, and update `cursor = record.from_head`.
  - **Exact landing:** The walk must land **exactly** on `(stored_counter, stored_root)`. Any batch
    transition that jumps across `stored_counter`
    (`from_counter < stored_counter < to_counter`) or lands on
    `stored_counter` with a differing root aborts normal verification. Unaccepted draft writes
    cannot enter because every link is cryptographically pinned by its successor's `from_head`.
- **Boundary, fork, & revert-banner rules:**
  - **Below floor (`anchor.to_counter < stored_counter`):** Never adopted in normal sync
    (transitions live rounds to `WM_BEHIND` per `F6.4`), **except** when matching
    `pending_revert_tag`.
  - **Equal counter (`anchor.to_counter == stored_counter`, `anchor.to_root != stored_root`):**
    Treated as a branch fork requiring [rejoin](../ward_roll_forward.md#reverting-and-rejoining),
    **except** when matching `pending_revert_tag`.
  - **Accurate revert notifications & queue base reset:**
    - If adopted via `pending_revert_tag`, display `"Revert applied"` (never misattributing the
      device's own revert to `"Another device"`).
    - Otherwise, if `revert_count > 0`, display `"History crossed R revert(s)"` (reporting the
      revert count R accurately rather than calling R a change count).
    - Whenever an adoption crosses a walk with `revert_count > 0`, or adopts a single-step /
      `pending_revert_tag` revert where `anchor.to_root != prior_stored_root`, clear
      `has_verified_base = false` on all unoffered queued records of the wallet (`F7.3`) so restored
      older `C_leaf` counters cannot mask conflicts at flush.
- **Crash-safe adoption execution (`F6.4`, `F6.6`):** Write durable `adoption_intent` in the head
  slot -> settle matched claims, reclaim superseded claims, and apply `has_verified_base` resets
  (`F7.3`) -> finalize head slot to `(anchor.to_head, wm_signed_date, pending_revert_tag = None,
  adoption_intent = None)` -> set session freshness (if live-attested), drop any session-only
  provisional head, and close the round.

## F5.3 Add bounded history transfer and interruption handling

Bound memory usage and host stalls across arbitrarily long chains:

- **Chunked pull framing:** Each device request names the exact `cursor = (counter: u32be, root)`
  the next record must end at; host replies may bundle multiple contiguous transitions ordered
  newest-first up to a fixed record/byte cap.
- **Constant O(1) RAM:** Retain only `cursor`, `revert_count: u32`, and a compact bitmask of open
  local claim slots matched so far.
- **Volatile round lifecycle & timeouts:** Keep walk state strictly in volatile session memory
  bound to the active sync round. Disconnect, power loss, opening a new sync round, or exceeding
  per-request monotonic elapsed-time deadlines discards the walk with nothing persisted. Interrupted
  walks always restart cleanly from a new sync anchor, never from a saved cursor.

## F5.4 Offline and transport sync corner cases

| Situation | Required Firmware Behavior |
| --- | --- |
| **WM unreachable; explicit cached attestation of `N`** | Verify WM signature over host-supplied historical nonce, then walk `N -> M`. Default: hold `N` as a session-only read head (`OFFLINE_CAUGHT_UP`) displaying its Manager-signed date (`H5.1`). |
| **Same, per-wallet offline persistence on** | Persist `N` and settle crossed claims via `adoption_intent` (`F6.6`) without setting freshness; warn that missed reverts can strand the device on a discarded branch ([verified read](../threat_model.md#what-a-verified-read-means)). |
| **Cached attestation supplied in a live round** | Refused (nonce mismatch against `ROUND_OPEN(nonce)`). |
| **Manager-free MVP build** | Verified `K_auth` chain `N -> M` alone decides; persist `N` without WM freshness. |
| **Host behind live WM (`N_wm > M`, missing Evolu records)** | Walk cannot run; retain `stored_head = M` and record `ROUND_ATTESTED(att)` so the user can wait for Evolu or authorize an attested revert `N_wm → N_wm + 1` (`F7.4`). *(Secondary devices after an attested revert over permanently lost records are an accepted MVP gap; see below.)* |
| **Offered cached head below `M`** | Refused before requesting any transition records. |
| **Live WM attests below `M` (`N_wm < M` or `unregistered`)** | Not adopted (unless matching `pending_revert_tag`); record `WM_BEHIND` to enable [roll-forward](../ward_roll_forward.md#evidence-for-each-step) or demoting revert (`F7.4`). |
| **Equal counter, differing root** | Fork (`WM_FORKED`); only a rejoin switches branches (unless matching `pending_revert_tag`). |
| **Revert(s) crossed between `M` and `N`** | Adopted; report `"History crossed R revert(s)"` and reset `has_verified_base = false` on unoffered queued edits. |
| **Publication reply lost** | Stay at `M`; queued claim settles on next sync iff its exact `K_auth` tag is crossed; displaced claims are reclaimed on live sync adoption and re-offered from the queue (`F7.3`). |
| **New WM write session after unlanded write** | Old WM session signature can no longer land (superseded claim freed upon live sync adoption); read-only WM attestations leave active write sessions valid. |

**Invariant:** A head reached without a live, nonce-bound WM attestation in the current round never
sets `SYNCED_FRESH` and never bases a write.

## Planned Post-MVP Extensions

- **Unbounded target jump in `TAG_REVERT` (bridge walk, [gaps.md](../gaps.md#3-recovery-availability-and-stranded-devices)):**
  Extend the `revert` wire format to bind `target_counter: u32be` (M, where `to_root == root_M`)
  into `T_body` and `K_auth`, allowing any secondary Trezor at `stored_counter <= M` to step its
  backwards walk directly from `(N_wm + 1, root_M)` to `(M, root_M)`
  (verified with M's cached WM receipt and `K_auth` link) without needing permanently lost Evolu
  records `M + 1 .. N_wm`.

## Related

- [WARD transitions and sessions](../ward_transitions.md)
- [Firmware freshness and durable heads](f6-freshness.md),
  [rollback and batching](f7-rollback-batching.md), and
  [WARD security gaps](../gaps.md)