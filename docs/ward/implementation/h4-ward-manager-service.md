# H4 WARD Manager Service

**Depends on:** [H2.4](h2-host-trie.md#h24-match-host-roots-and-proofs-against-firmware),
[F7](f7-freshness.md)

## Architectural Overview

The WARD Manager (WM) orders wallet-authorized transitions and signs challenge-bound head
attestations ([F7.2](f7-freshness.md#f72-implement-nonce-bound-wm-attestation-verification),
[F7.3](f7-freshness.md#f73-sign-wallet-authorized-transitions-for-the-wm)). Deployed as a stateless
Suite Sync microservice alongside the Quota Manager (sharing ingress over clearnet/Tor, metrics,
KMS/HSM signing, and synchronous-standby PostgreSQL), it retains **only the single latest step** per
wallet (`pred -> head`) and zero entry or historical transition logs.

### Core Invariants

- **Keyed solely by `ward_id` (`[u8; 32]` Ed25519 public key):** Independent of Evolu owner
  rotations; all counters are `u32be` and signing timestamps are `u64be` Unix seconds.
- **Signature-first authentication:** Every state-mutating and read
  endpoint verifies a `ward_id` `Ed25519` signature **before** inspecting register state or
  predecessor equality. No unauthenticated public head-query endpoint exists. (Signed reads are not
  implemented: the reference WM's `attest` takes a nonce alone.)
- **Durable before signed:** PostgreSQL transactions commit (including synchronous standby
  replication) strictly before invoking KMS/HSM signing.
- **Minimal retention:** No historical steps, wallet tags, timestamps, or separate
  forensics acceptance logs are persisted on the server (`wardd` retains signed receipts in Evolu).

| Database State | Stored Fields & Lifecycle |
| --- | --- |
| **Register (`ward_id` PK)** | `pred_counter: u32be`, `pred_root: [u8; 32]`, `head_counter: u32be`, `head_root: [u8; 32]`; created at `0 -> 0` (`SHA-256(0x02)`) |
| **Challenge (`ward_id` PK)** | `challenge: [u8; 32]`, `generation: u64`, short expiry TTL; single-use |
| **Session (`ward_id` PK)** | `device_nonce: [u8; 32]`, `generation: u64`, `closed_by_revert: bool` (not implemented in the reference WM); replaced on new session open |
| **Deployment Generation** | Monotonic `u64` incremented on every backup restore (`H4.9`) |

## H4.1–H4.2 Service routing, fail-closed startup, and register persistence

- Expose versioned routes for `challenge`, `enrol`, `open_session`, `read_attestation` (signed), and
  `advance` with strict fixed-size body validation prior to DB/KMS calls.
- Fail closed on startup if DB migrations, KMS key public-key match, or `generation` check fail;
  production builds hard-refuse debug/staging keys.
- Store roots as raw 32-byte digests (`SHA-256(0x02)` for empty, never `NULL`). Counters never
  decrease within one DB generation.

## H4.3–H4.4 Signature-first verification, conflict serialization, and idempotent retries

Verify canonical `Ed25519` signatures under `ward_id` (rejecting small-order keys, non-canonical
scalars, all-zero signatures, and the MVP's host signatures under `"WARD STEP v2"`) **before**
comparing register state. A wallet signature covers the transition preimage
`len8(tag) || tag || ward_id || from_counter || from_root || to_counter || to_root`
([F4.1](f4-chain-history.md#f41-sign-transitions)):

1. **Enrollment:** `"WARD WM INIT v4"` over the self-step `(0, empty) -> (0, empty)`, no session
   nonce. Creates `(0, empty) -> (0, empty)` iff no row exists; idempotent no-op if already at
   `0 -> 0`; refuses if row exists above `0`. Enrollment is genesis only.
2. **Session open:** `"WARD SESSION OPEN v1" || ward_id || challenge || device_nonce`. Under row
   lock, verifies signature, consumes unexpired `challenge` of current `generation`, writes session
   (`closed_by_revert = false`), and returns signed attestation. A wallet with no register row is
   refused as not enrolled.
3. **Authenticated read (not implemented):** a wallet signature over `ward_id || caller_nonce`.
   Verifies signature first, leaves active write session untouched, and signs current register
   step bound to `caller_nonce`.
4. **Advance (`commit` or `revert`):** Under row lock:
   - First verify active session (`generation` match) and the `"WARD WM COMMIT v5"` (or
     `"WARD WM REVERT v5"`) signature over the preimage `|| device_nonce`, plus step bounds
     (1 ≤ Δ ≤ 8; a revert carries `wm_pred -> succ`, i.e., `N_wm → N_wm + 1`).
   - **Idempotent retry check (`H4.6`):** If `req.pred == reg.pred && req.succ == reg.head` (even if
     `session.closed_by_revert == true` from that exact revert), commit nothing and return a freshly
     signed acceptance receipt.
   - **Revert session lock (not implemented in the reference WM):** Otherwise, if
     `session.closed_by_revert == true`, return `refusal` (retired session).
   - **Predecessor check:** If `req.pred != reg.head` (counter or root), return `conflict(reg.head_counter)`.
   - **Commit & sign:** Update register `reg.head -> req.succ` (setting `closed_by_revert = true` if
     `kind == revert`), commit durably to primary + standby, then sign acceptance attestation.

## H4.5–H4.7 Nonce-bound attestations, retry table, and recovery generations

- Sign `"WARD ATTEST v1" || version (7) || nonce || ward_id || pred || head || wm_clock_u64be`
  solely from values read inside the locking transaction.
- **Recovery generation (`H4.7`, `H4.9`):** Restoring PostgreSQL from backup increments `generation`
  in DB and config before re-enabling traffic, purging stale challenges/sessions and forcing any
  mismatched instance unready so split-brain clones never sign. Devices above a restored register
  roll forward (`F8.5`). A wallet dropped by a pre-enrollment backup is not enrolled; enrollment
  is genesis only, so only a device of that wallet still at counter 0 can enroll it again, after
  which the others roll forward.

## H4.8–H4.10 Key custody, staging, privacy, and rate limits

- Keep production `Ed25519` private keys exclusively inside KMS/HSM; compile current + next rotation
  public keys into Trezor firmware and `wardd`.
- Enforce per-IP and per-`ward_id` rate limits (`wardd` maps HTTP 429/5xx to `wm_unavailable`),
  keep server timeouts inside Suite's client budget, and omit `ward_id`/roots/nonces from metric
  labels.

## Related

- [F7 Firmware freshness](f7-freshness.md), [H5 `wardd` online sync](h5-wardd-online-sync.md), and
  [WARD security gaps](../gaps.md)
