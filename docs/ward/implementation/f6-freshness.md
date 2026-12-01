# F6 Firmware Freshness and Durable Head Management

## Architectural Overview

Chain history ([F5](f5-chain-history.md)) proves ancestry from a trusted head, while F6 provides
liveness and anti-rollback protection. Firmware stores one durable head (`counter: u32be`,
`root: [u8; 32]`) per wallet, and the WARD Manager (WM) attests—against a fresh 32-byte CSPRNG
nonce minted by the device—the transition reaching its current head. Firmware adopts that head only
when wallet-authorized history (or a locally approved `pending_revert_tag`) connects it to
`stored_head` ([what a verified read means](../threat_model.md#what-a-verified-read-means)).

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
    H->>T: start sync (challenge)
    T->>T: finish any adoption_intent, mint nonce -> ROUND_OPEN(nonce)
    T-->>H: nonce, counter M, session sig (+ genesis enroll sig at M=0)
    H->>W: open write session
    W-->>H: attestation (pred -> N, wm_date) bound to nonce
    H->>T: attestation + wallet-authorized history (N -> M)
    T->>T: verify WM sig, shape, nonce -> ROUND_ATTESTED(att)
    T->>T: verify F5 chain to M (or match pending_revert_tag)
    T->>T: write adoption_intent -> settle claims -> save N (SYNCED_FRESH)
```

### Session State Machine (Volatile RAM)

| State | Entry Condition | Permitted Operations |
| --- | --- | --- |
| `UNSYNCED` | Boot, disconnect, abort, or post-revert/recovery sign | Stale/local reads (with warning), offline queueing (`F10`), `start_sync`, explicit offline catch-up |
| `ROUND_OPEN(nonce)` | `start_sync` mints CSPRNG `nonce` | Verify live WM attestation matching `nonce` |
| `ROUND_ATTESTED(att)` | Live WM attestation verified with `att.succ_counter > stored_counter`, before walk finishes | Complete `F5.2` walk (`-> SYNCED_FRESH`), detect fork (`-> WM_FORKED`), or sign **one Attested Revert (`F7.4`)** (`-> UNSYNCED`) |
| `SYNCED_FRESH` | Live attestation verified + head `N` adopted | **Fresh reads**; **one** commit/batch/purge (`-> POST_SIGN_STALE`) or **one** revert (`-> UNSYNCED`) |
| `POST_SIGN_STALE` | Commit/batch/purge signed in `SYNCED_FRESH` | Stale reads (pending write banner); new `start_sync` required before next write |
| `WM_BEHIND(att)` | Live `att.succ_counter < stored_counter` or `unregistered` (no matching `pending_revert_tag`) | Stale reads; **Roll-forward (`F7.5`)** or **one Demoting Revert (`F7.4`)** (`-> UNSYNCED`) |
| `WM_FORKED(att)` / `OFFLINE_CAUGHT_UP(head)` | Fork detected (`F5.2`) / explicit cached attestation verified (`F5.4`) | `WM_FORKED`: **Rejoin (`F7.5`)**; `OFFLINE_CAUGHT_UP`: dated non-fresh session reads |

## F6.1 Implement durable per-wallet trusted heads

Persist `(counter: u32be, root: [u8; 32], optional wm_signed_date: u64be, optional pending_revert_tag: [u8; 32], optional adoption_intent)`
as one sealed flash record keyed by a device-local wallet ID across a fixed-capacity slot pool:

- **Slot states:** Separate **Unallocated** (treated as genesis `(0, SHA-256(0x02))` until first
  adoption/write), **Initialized empty tree** (`SHA-256(0x02)`), and **Faulted `no_root`**
  (fail-closed `"cannot verify"` on all verified reads and writes).
- **Durable `pending_revert_tag`:** Saved into the head slot before releasing **any** `F7.4` revert
  signature, enabling the approving device to adopt its own `N_wm -> N_wm + 1` revert both across
  missing Evolu tail records ($N_{\text{wm}} > \text{stored\_counter}$, e.g., $8 \to 11$) and across
  post-disconnect counter demotions ($N_{\text{wm}} + 1 \le \text{stored\_counter}$). Cleared
  atomically upon the next head adoption.
- **Non-eviction:** Full slot pools never evict another wallet's floor; additional wallets operate
  offline-only.

## F6.2 Implement nonce-bound WM attestation verification

- **Shape before signature:** Genesis attestation is `(0, empty) -> (0, empty)`; all other standard
  attestations (`"WARD WM ATTEST v1" || nonce || ward_id || pred || succ || wm_date`) satisfy
  $1 \le \text{succ\_counter} - \text{pred\_counter} \le 8$. `"WARD WM UNREGISTERED v1"` is valid
  only when the WM holds no register for `ward_id` (`-> WM_BEHIND(unregistered)`).
- **Keys:** Verify `Ed25519` against the built-in production WM key (debug key allowed on debug
  builds only); reject all-zero keys/signatures. Cached attestations over host-supplied nonces never
  set freshness.

## F6.3 Sign wallet-authorized transitions for the WM

- Sign session opening (`"WARD WM SESSION v1" || ward_id || wm_challenge || device_nonce`) and
  authenticated WM reads (`"WARD WM READ v1" || ward_id || caller_nonce`).
- Mint `K_auth` HMAC and `"WARD WM STEP v1"` `Ed25519` signatures atomically (`F5.1`).
- Sign genesis enrollment (`"WARD WM ENROLL v1" || ward_id || SHA-256(0x02)`) automatically at
  `stored_counter == 0`, or at `stored_counter > 0` solely in `F7.5` `WM_BEHIND(unregistered)`
  roll-forward after Pass 1 verifies full `0 -> stored_head` history and the user hold-approves the
  on-screen unregistered-WM notice.

## F6.4 Implement synchronized head reconciliation

- **Zero-link (`att.succ == stored_head`):** Needs no `K_auth` tag; updates `wm_signed_date`,
  reclaims superseded claims, enters `SYNCED_FRESH`.
- **Direct `pending_revert_tag` or One-link (`att.pred == stored_head`):** Verifies the single
  `K_auth` tag over `att.pred -> att.succ`.
- **Multi-link walk (`att.succ_counter > stored_counter`):** Enters `ROUND_ATTESTED(att)` and walks
  `F5.2` to `stored_head`. Missing Evolu links leave the session in `ROUND_ATTESTED(att)` at
  `stored_head` so `F7.4` Attested Revert remains available; diverged roots enter `WM_FORKED`.
- **Offline catch-up:** Explicit caller request only (`H5.1`), requiring non-fresh state,
  `offered_counter >= stored_counter`, valid cached WM signature, and `F5.2` walk. Session-only by
  default; persisted (still non-fresh) only if the per-wallet held-confirmation toggle is active.

## F6.5 Reject stale counters, roots, and attestations

Keep stale state, replayed attestations and orphaned links from moving the head. Every refusal
happens before any persistent write.

| Check | Refuses |
| --- | --- |
| A live attestation answers the open round's nonce; a new round discards the old; adoption closes the round. | Archived attestations, earlier rounds, reuse in a second adoption. |
| Adoption requires an attested round. | Links, walks or rejoins without fresh attestation. |
| Genesis is the empty tree attesting itself; other steps advance one to eight. | Malformed genesis, zero-length or oversized steps. |
| An attested head below the stored counter is not adopted, except the exact approved demotion. | A regressed WM or older head. |
| Equal counters need equal roots. | Another tree at the device's counter. |
| Links chain exactly from the stored head (one link) or attested predecessor (walk) and land on the stored counter. | Orphaned links and batch links that jump the stop. |
| Each link's wallet tag verifies as commit or revert, in constant time. | Forged or relabeled history. |
| Claims settle by verified wallet tags of crossed links, never by counter. | Another device's change counted as this device's write. |
| Service channel: the publication attestation names the device's own step under that publication's nonce; a WM below the device fails the sync. | Attestations of other steps; adoption from a regressed WM. |

Accepted limits ([threat model](../threat_model.md#accepted-security-limitations)): a restored WM
can repeat a head, a host can withhold accepted changes, and a device without a stored head accepts
any genuine head.

## F6.6 Verify atomic updates and power-loss recovery

Show that an interruption never mixes root and counter from different heads, lowers the floor, or
strands a queued change.

Persisted: the head (on adoption and persisted catch-up only), one claim per offered change, the
persistence setting and host pins. Session state is never persisted. Required ordering:

- A claim is written before its record is flagged offered and before anything leaves the device;
  a batch checks room for all claims first. A cut in between leaves a harmless unused claim.
- Settlement runs before the head write; a cut between them is the known
  [settle-then-save gap](../gaps.md#publication-and-reads).
- A cut during the head write must yield the old head, the new head or a detected storage fault,
  never a missing slot read as "counter zero, no root".
- Walks write nothing until complete. An unreadable claim warns first; declining aborts adoption.

After restart: root and counter belong to one adoption; the counter is not lower unless an approved
demotion completed; every offered record has a claim; after a sync each queued change has landed
once or is offerable again.

## Related

- [Chain history verification](f5-chain-history.md), [rollback and batching](f7-rollback-batching.md),
  and [WARD security gaps](../gaps.md)