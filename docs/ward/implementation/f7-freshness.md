# F7 Firmware Freshness and Durable Head Management

## Architectural Overview

Chain history ([F4](f4-chain-history.md)) proves ancestry from a trusted head, while F7 provides
liveness and anti-rollback protection. Firmware stores one durable head (`counter: u32be`,
`root: [u8; 32]`) per wallet, and the WARD Manager (WM) attests—against a fresh 32-byte CSPRNG
nonce minted by the device—the transition reaching its current head. Firmware adopts that head only
when wallet-authorized history connects it to `stored_head` or, for a revert this device
approved in the same session, when the one link into it verifies
([what a verified read means](../threat_model.md#what-a-verified-read-means)).

### Trust Boundary & Invariants

- **Device sovereignty:** Firmware trusts only its seed-derived keys and durable head slot; hosts
  are untrusted transport and storage.
- **Bounded WM trust:** The WM sees only `ward_id`, `u32be` counters, roots, and timing. Because a
  compromised WM could sign an arbitrary root, a WM signature alone never moves `stored_head`.
- **Informational timestamps:** `wm_signed_date: u64be` (Unix seconds at signing) is displayed as
  `"Manager-signed date"` for user context and never checked as a monotonic floor.

```mermaid
sequenceDiagram
    participant T as Trezor (stored head M)
    participant H as Host (wardd)
    participant W as WARD Manager
    H->>W: request challenge
    W-->>H: 32-byte challenge
    H->>T: WardSync (challenge)
    T->>T: mint nonce -> ROUND_OPEN(nonce)
    T-->>H: nonce, counter M, session proof (+ genesis enrolment sig at M = 0)
    H->>W: open write session
    W-->>H: attestation (pred -> N, wm_date) bound to nonce
    H->>T: WardVerifyChain carrying the attestation
    T->>T: verify WM sig, shape, nonce -> ROUND_ATTESTED(att)
    loop until the walk lands on M
        T->>H: WardChainRequest (the link ending where the walk stands)
        H-->>T: WardChainLinkAck (links, newest first)
    end
    T->>T: settle claims -> save N (SYNCED_FRESH), close the round
    T-->>H: WardAdoptAck (counter N)
```

### Session State Machine (Volatile RAM)

| State | Entry Condition | Permitted Operations |
| --- | --- | --- |
| `UNSYNCED` | Boot, disconnect, abort, or post-revert/recovery sign | Stale/local reads (with warning), offline queueing (`F6`), `start_sync`, explicit offline catch-up |
| `ROUND_OPEN(nonce)` | `start_sync` mints CSPRNG `nonce` | Verify live WM attestation matching `nonce`, or sign **one Attested Revert (`F8.4`)** carrying it (`-> UNSYNCED`) |
| `ROUND_ATTESTED(att)` | Live WM attestation verified with `att.succ_counter > stored_counter`, before walk finishes | Complete `F4.2` walk (`-> SYNCED_FRESH`), detect fork (`-> WM_FORKED`), or sign **one Attested Revert (`F8.4`)** (`-> UNSYNCED`) |
| `SYNCED_FRESH` | Live attestation verified + head `N` adopted; the round is closed | **Fresh reads**; **one** commit/batch/purge (`-> POST_SIGN_STALE`). A revert needs a new round. |
| `POST_SIGN_STALE` | Commit/batch/purge signed in `SYNCED_FRESH` | Stale reads (pending write banner); new `start_sync` required before next write |
| `WM_BEHIND(att)` | Live `att.succ_counter < stored_counter`, other than the revert this device approved in the session; the device answers `wm_behind` | Stale reads; **Roll-forward (`F8.5`)** or **one Demoting Revert (`F8.4`)** (`-> UNSYNCED`); a rejoin is refused |
| `WM_FORKED(att)` / `OFFLINE_CAUGHT_UP(head)` | Fork detected (`F4.2`) / explicit cached attestation verified (F4 notes) | `WM_FORKED`: **Rejoin (`F8.5`)**; `OFFLINE_CAUGHT_UP`: dated non-fresh session reads |

## F7.1 Implement durable per-wallet trusted heads

The head slot itself -- counter and root -- arrives with chain history
([F4.2](f4-chain-history.md#f42-verify-the-transition-chain)) and the MVP
([F9.3](f9-no-manager-mvp.md#f93-catch-up-is-the-sync-and-it-persists)), where catch-up adopts and
persists a head. F7 builds on the MVP: F7.1 makes a WARD Manager the default build
(`--ward-without-wm` keeps the MVP) and extends that record with the fields below.

Persist `(counter: u32be, root: [u8; 32], optional wm_signed_date: u64be)`
as one sealed flash record keyed by a device-local wallet ID across a fixed-capacity slot pool:

- **Slot states:** Separate **Unallocated** (treated as genesis `(0, SHA-256(0x02))` until first
  adoption/write), **Initialized empty tree** (`SHA-256(0x02)`), and **Faulted `no_root`**
  (fail-closed `"cannot verify"` on all verified reads and writes).
- **Revert approval, session only:** Not in the head slot. Before releasing an `F8.4` revert
  signature, the device records the exact transition and the stored head it was approved from in
  the session cache. It lets the approving device adopt its own `N_wm -> N_wm + 1` revert in the
  follow-up sync of the same session, both across missing Evolu tail records
  (`N_wm > stored_counter`, e.g., 8 → 11) and below its own counter (`N_wm + 1 ≤ stored_counter`):
  the one link into the attested head is still pulled and verified. Any adoption, or the end of
  the session, drops it.
- **Non-eviction:** Full slot pools never evict another wallet's floor; additional wallets operate
  offline-only.

## F7.2 Implement nonce-bound WM attestation verification

- **Shape before signature:** Genesis attestation is `(0, empty) -> (0, empty)`; all other
  attestations (`"WARD ATTEST v1" || version || nonce || ward_id || pred || succ || wm_date`)
  satisfy `1 ≤ succ_counter - pred_counter ≤ 8`. A WM that holds no register for `ward_id`
  attests nothing; a wallet is enrolled only at genesis (F7.3).
- **Keys:** Verify `Ed25519` against the built-in production WM key (debug key allowed on debug
  builds only); reject all-zero keys/signatures. Cached attestations over host-supplied nonces never
  set freshness.

## F7.3 Sign wallet-authorized transitions for the WM

- Sign session opening (`"WARD SESSION OPEN v1" || ward_id || wm_challenge || device_nonce`).
  Authenticated WM reads (a wallet signature on `attest`) are not implemented.
- Mint the `K_auth` HMAC and the `"WARD WM COMMIT v1"` (a revert: `"WARD WM REVERT v1"`) `Ed25519`
  signature bound to the session nonce atomically (`F4.1`).
- Sign genesis enrolment, `"WARD WM INIT v1"` over the self-step `(0, empty) -> (0, empty)` with no
  session nonce, in every sync at `stored_counter == 0`. Never above genesis: the signature proves
  a head was genuine, not that it is the latest, so enrolling at another counter would let the
  first device to reach an empty WM pin an older head.

## F7.4 Implement synchronized head reconciliation

A sync round is `WardSync` and then one `WardVerifyChain` carrying the round's attestation; the
device pulls the links back to its stored head and answers `WardAdoptAck`.

- **Zero-link (`att.succ == stored_head`):** Needs no `K_auth` tag; updates `wm_signed_date`,
  reclaims superseded claims, enters `SYNCED_FRESH`.
- **One link (`att.pred == stored_head`), or the revert this device approved:** Verifies the
  single `K_auth` tag over `att.pred -> att.succ`.
- **Multi-link walk (`att.succ_counter > stored_counter`):** Enters `ROUND_ATTESTED(att)` and walks
  `F4.2` to `stored_head`. Missing Evolu links leave the session in `ROUND_ATTESTED(att)` at
  `stored_head` so `F8.4` Attested Revert remains available; diverged roots enter `WM_FORKED`.
  A revert needs this open round (`WardSync`, then `WardRollback`): an adoption closes the round.
- **WM behind (`att.succ_counter < stored_counter`):** Adopts nothing and answers `wm_behind`
  (`-> WM_BEHIND`); the round may continue with roll-forward (`F8.5`) or a revert (`F8.4`), and a
  rejoin is refused. The user-approved demotion (`F8.4`) is the exception and is adopted by the one
  link into the attested head.
- **Offline catch-up:** Explicit caller request only (`H5.1`), requiring non-fresh state,
  `offered_counter >= stored_counter`, valid cached WM signature, and `F4.2` walk. Session-only by
  default; persisted (still non-fresh) only if the per-wallet held-confirmation toggle is active.

## F7.5 Reject stale counters, roots, and attestations

Refuse before mutating flash: mismatched/replayed nonces; unattested adoptions (outside MVP);
invalid genesis or Δ ∉ 1..8 (Δ ≠ 1 for `revert`); `att.succ_counter < stored_counter`
or equal-counter root mismatches, other than the revert approved in this session; walks overshooting
`stored_counter`; and counter-based claim settlement.

## F7.6 Verify atomic updates and power-loss recovery

- **Offer order:** Check batch claim capacity -> write claims (`F6.3`) -> flag records `offered` ->
  transmit signature.
- **Two-phase `adoption_intent` commit (closes settle-then-save window) (not implemented; claims
  settle, then the head is saved):**
  1. Persist `adoption_intent = (target_head, wm_date, matched_claim_mask, reclaim_superseded, reset_unoffered_bases)`
     inside the wallet's head slot while keeping `M` intact.
  2. Idempotently settle matched claims, reclaim superseded claims, and reset `has_verified_base` if
     flagged (`F8.3`).
  3. Atomically overwrite the head slot with `N` and `adoption_intent = None`. Any boot/sync finding a non-empty `adoption_intent` replays Steps
     2–3 to completion before opening a new round.
- **Torn flash writes:** Underlying storage should swap sealed slots atomically; if hardware tears a
  write, CRC/AEAD verification surfaces an explicit `no_root` storage fault (accepted hardware risk)
  rather than `(0, empty)`.

## Related

- [Chain history verification](f4-chain-history.md), [rollback and batching](f8-rollback-batching.md),
  and [WARD security gaps](../gaps.md)
