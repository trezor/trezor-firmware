# WARD System Architecture & Detailed Design

**Status:** Unified Architecture Specification (Host, Firmware, and WARD Manager)  
**Related Specifications:** `docs/core/misc/ward-trie.md`, `common/protob/messages-ward.proto`

---

## Part I: Core System Architecture

### 1. Executive Summary

**WARD** is a Trezor-centered authenticated dictionary system for storing and synchronizing encrypted wallet-associated metadata (e.g., address labels, notes) across multiple hardware devices through untrusted hosts and relays.

Because hardware wallets have constrained storage, **the Trezor stores zero WARD entry values**. Instead, device-sealed ciphertexts and append-only state transitions reside on the host and replicate via an **Evolu Relay**, while a separate **WARD Manager (WM)** acts strictly as the ordering and freshness authority. Each Trezor holds only seed-derived cryptographic keys and a compact per-wallet persistent anchor (`wallet_id`, `counter`, `root`, `timestamp`) sufficient to verify every lookup, absence proof, batch update, and cross-device transition on its trusted display.

### 2. End-to-End Topology

```mermaid
flowchart LR
    App["<b>Wallet Apps</b><br/>Suite / Liana / Jade / 3rd Party"]

    subgraph HostAdapter["Host Session & Adapter Layer (H1)"]
        Session["<b>Session Owner</b><br/>Connect / HWI / Native Lib"]
        Adapter["<b>Shared Rust Adapter</b><br/>I/O-free Core + Allow-list<br/>(Native / Py / WASM)"]
    end

    Trezor["<b>Trezor Firmware (F5–F7)</b><br/>Root of Trust<br/>SLIP-21 Keys, Trie Verifier,<br/>Pending Queue, Trusted Screen"]

    subgraph WardHost["Local Host Service (H5)"]
        wardd["<b>wardd</b><br/>Conversation Router, Sync/Recovery<br/>Coordinator & Stateless Trie Builder"]
        EvoluLocal[("<b>Evolu Local</b><br/>Append-only Transitions<br/>& Kept WM Records")]
    end

    subgraph Cloud["Suite Sync Infrastructure (H4)"]
        WM["<b>WARD Manager (WM)</b><br/>Ordering & Freshness Authority<br/>Primary PG + KMS Ed25519"]
        Relay[("<b>Evolu Relay</b><br/>Untrusted Encrypted<br/>Blob Replication")]
    end

    App --> Session
    Session <-->|"Protobuf / THP"| Trezor
    Session <-->|"Borrowed Session Pipe"| Adapter
    Adapter <-->|"Loopback IPC / WS"| wardd
    wardd <--> EvoluLocal
    EvoluLocal <-.-> Relay
    wardd <-->|"HTTP (Clearnet / Tor)"| WM
    Trezor <-.->|"Optional Service Channel"| wardd
```

### 3. Trust Model, Responsibilities & Global Invariants

| Component | Trust Level | Core Role & Security Boundary |
| :--- | :--- | :--- |
| **Trezor Device** | **Root of Trust** | Sole holder of seed-derived secrets. Derives opaque `entry_key`s, seals/opens leaves, verifies Merkle proofs, computes roots and authorizations, verifies WM signatures, and confirms state changes/discards on its trusted screen. |
| **WARD Manager (WM)** | **Ordering & Freshness Only** | Orders wallet-authorized transitions and signs nonce-bound head attestations. Sees `ward_id`, counters, roots/MACs, signatures, and session timing—**never** entries, `entry_key`s, or wallet auth tags (`K_auth`). |
| **`wardd` (Daemon)** | **Untrusted Coordinator** | Holds local append-only Evolu store and kept WM records; rebuilds the canonical trie on demand to serve proofs; sequences sync, batch publish, and recovery offers without deciding what the device adopts. |
| **Adapter & Host App** | **Untrusted Transport** | Owns the active Trezor session (handling PIN/passphrase/buttons) and forwards allow-listed WARD frames between the device and `wardd`. Evolu node secrets never leave the host process. |
| **Evolu Relay** | **Untrusted Storage** | Replicates opaque encrypted leaf deltas and transition lineage across hosts. Omissions, corruption, or delays are caught by deterministic root replay and recovery flows. |

#### Six System-Wide Invariants
1. **Zero Plaintext or Trust on Host:** Only the Trezor derives `entry_key`s, seals production leaves, and labels a read "current" (via its screen). Hosts store blobs verbatim indexed strictly by `entry_key`.
2. **Single Canonical State per Wallet:** Wallet identity is anchored to the immutable SLIP-21 `ward_id`, decoupled from mutable Evolu `ownerId` relay partitions. One `(ward_id, counter)` identifies at most one canonical root across the wallet's lifetime.
3. **Proof-Derived Monotonicity:** Every state change—including rollbacks/reverts—increments `counter` (`1..8` for batches; `1` for reverts). Roots are computed incrementally from verified membership or witness non-membership proofs against `EMPTY_ROOT` or a verified head, never accepted bare from the host.
4. **Store-Before-Publish & Durability-Before-Signing:** `wardd` durably appends transition batches locally before submitting to the WM, and the WM commits transitions to its replicated primary database before producing any signature.
5. **Dual-Anchored Catch-Up:** A second device adopts cross-device history only when a `K_auth`-verified transition chain descends continuously from its stored head **and** terminates at a WM head attestation bound to the device's fresh session nonce.
6. **User-Mediated Recovery:** Neither `wardd` nor WM signatures can silently roll back a device or discard unpublished edits; fork rejoins, local rollbacks, and disaster counter recoveries require explicit user confirmation on the Trezor.

> **Protocol Convergence Note (Draft vs. Production H4/H5):** Early firmware drafts (`petrsusil/ward-draft`) sent `(counter, mac)` to a history-storing WM and persisted writes on the device before WM publication. The converged H4/H5 production architecture keeps **only the latest step (`pred -> head`)** at the WM (storing full history in `wardd`/Evolu), verifies wallet Ed25519 transition signatures (`ward_id`) under challenge-bound write sessions at the WM, and finalizes batch publication (`1..8` edits) via store-before-publish. Both models preserve the same trust boundaries and trie specification; detailed mechanics for each subsystem follow in Part II.

---

## Part II: Detailed Subsystem Designs

### 4. Cryptography, Leaf Format & Canonical Trie (Firmware Core)

#### 4.1 SLIP-21 Key Hierarchy
All keys derive from the active passphrase-qualified seed, giving every hidden wallet an unlinked namespace:

```text
wallet_id         = first16(SLIP21(seed, ["ward", "wallet_id"]))       # Local Trezor slot key; never transmitted
ward_id           = SLIP21(seed, ["ward", "ward_id"])                  # 32B wallet handle / Ed25519 identity at WM
K_path            = SLIP21(seed, ["ward", "K_path"])                   # HMAC key for opaque 256-bit entry_key
K_ident(key_type) = SLIP21(seed, ["ward", "K_ident", key_type])        # AEAD key for WardLeafIdentity
K_data(key_type)  = SLIP21(seed, ["ward", "K_data", key_type])         # AEAD key for WardLeafContent
K_mac             = SLIP21(seed, ["ward", "K_mac"])                    # Root MAC key (draft protocol)
K_auth            = SLIP21(seed, ["ward", "K_auth"])                   # Cross-device transition chain HMAC tag
```

#### 4.2 Opaque Path & Sealed Leaf Encoding
- **Entry Key:** Derived exclusively on-device so hosts cannot probe arbitrary identifiers:
  `entry_key = HMAC-SHA256(K_path, app_id || 0x00 || key_type || 0x00 || device_id(1B) || identifier)`
  *(Limits: `identifier <= 65535B`, `app_id <= 255B`, `device_id <= 255`; NUL bytes disallowed in `app_id`/`key_type`).*
- **Two-Part AEAD Leaf:** Cleartext `key_type` selects keys; `WardLeafIdentity` (`len16(id) || id || len8(app_id) || app_id || device_id`) and `WardLeafContent` (`C_leaf(u32be) || len32(val) || val`) are independently sealed with **ChaCha20-Poly1305** using fresh 12-byte nonces and coarse bucket padding (`64, 256, 1024, 4096...` bytes).
- **Path-Bound AAD:** `part_domain || entry_key || key_type` prevents moving valid ciphertexts across trie paths.
- **Empty Value vs. Deletion:** `value = b""` produces a valid sealed `WardLeafContent` (`C_leaf || 0`). **Deletion** removes the trie leaf entirely (signaled by an empty leaf body; deleting an already-absent key is an idempotent no-op with no counter advance).

#### 4.3 Canonical Binary Trie & Proofs
Defined over the 256 bits of `entry_key` (`docs/core/misc/ward-trie.md`, `trie_canonicity.json`):
- **Hashes:** `commit = SHA256(0x02 || key_type || enc_identity || enc_content)` and `leaf = SHA256(0x00 || entry_key || commit)`.
- **Empty Tree:** Represented by a fixed constant `EMPTY_ROOT` (distinct from `no root`, which means uninitialized and refuses proof checks).
- **Proofs:** Membership supplies `(identity, content, proof[])` (`34B` elements: `u16be(split_bit) || sibling_hash(32B)` leaf-to-root), verified *before* decryption. Non-membership supplies `(proof[], witness_entry_key, witness_commit)` proving a witness leaf occupies the diverging path.

---

### 5. Host Adapter & Conversation Router (H1)

Because only the wallet application holds the Trezor session—and the Trezor only answers on the wallet channel—every `wardd <-> Trezor` exchange routes through the host application via a **single shared Rust forwarding adapter** (replacing drifting bespoke clients in Connect, Python, and standalone Rust).

#### 5.1 `wardd` Loopback Router (`H1.1`)
- **Admission & Isolation:** Listens on loopback, checking browser origin, pairing token, protocol version, and a store credential derived from the host's Evolu node (the Evolu node secret never leaves the host process).
- **Request Classes:**
  1. *Local requests* (no device needed): status, single-entry proof pulls, store-and-publish write results.
  2. *Conversations* (`sync`, `catch-up`, `flush`): serialized one operation per wallet, pairing each client-chosen request number with at most one in-flight device request.
- **Lifecycle Safety:** Enforces per-reply and overall conversation deadlines. Unexpected replies, wrong message kinds, reused active request numbers, or timeouts fail the request, close the socket (preventing late replies from answering subsequent calls), and release the wallet lock.

#### 5.2 I/O-Free Shared Rust Core & Host Bindings (`H1.2–H1.5`)
- **State Machine:** Accepts frames from `wardd` and emits one action at a time (`send_to_device`, `send_to_wardd`, or `finish`), holding only the next request ID, active request, and a **unified message allow-list** (including `catch-up` and `roll-forward`).
- **Borrowed Session Contract:** Never opens or closes device sessions. Borrows the caller's session pipe (which handles PIN/passphrase/buttons locally and returns WARD pulls unanswered). A `sync` and its `flush` share the same session. If `wardd` or native/WASM bindings are unavailable, non-WARD wallet operations continue unaffected.

| Target Host | Binding & Integration Glue |
| :--- | :--- |
| **Python & Jade (`H1.3`)** | Native Rust extension (releases Python GIL while awaiting `wardd`) + single RPC-mapping pipe function in Jade (`open -> sync -> flush`). |
| **TypeScript & Connect (`H1.4`)** | WASM core + platform socket driver (browser, extension, Node, mobile) + Connect null/empty field normalizer; enforces allow-list and permissions. |
| **Rust & Liana (`H1.5`)** | Contributes Trezor backend to Liana's hardware-wallet library, then attaches native async adapter driver, pull-provider hook, and `open/sync/flush`. |

---

### 6. WARD Manager Service (H4)

The **WARD Manager** runs as an independent **Suite Sync** process alongside the Quota Manager and Evolu Relay (behind clearnet and Tor ingress), sharing HTTP hygiene, PostgreSQL, metrics, and deployment overlays while implementing the exact protocol semantics of the reference manager.

#### 6.1 Storage Schema & Single-State Guarantee (`H4.1–H4.3`, `H4.7`)
All register reads and writes execute exclusively against the **primary PostgreSQL instance** (read-only replicas serve aggregate metrics only). Startup fails closed if required config or signing keys are missing, or if a debug key is configured in production.

| Table / State | Primary Key | Persisted Columns | Invariants & Rules |
| :--- | :--- | :--- | :--- |
| **Wallet Register** | `ward_id` (32B) | `pred_counter`, `pred_root`, `head_counter`, `head_root` | Enrolled at `0 -> 0` (`EMPTY_ROOT`) via `ON CONFLICT DO NOTHING`. **No history rows or timestamps.** |
| **Challenges** | `ward_id` | `challenge` (32B), `generation`, `expires_at` | Single-use; consumed atomically in one conditional delete or under wallet row lock. |
| **Write Sessions** | `ward_id` | `device_nonce`, `generation` | Opening a session replaces prior `device_nonce`, retiring unlanded writes from other devices. |
| **Recovery Generation** | Singleton | `generation` (monotonic integer) | Verified on readiness and every signing tx; incremented on DB restore to purge restored sessions. |

- **`ownerId` Rotation Guarantee:** State is keyed solely by `ward_id`, never by Evolu `ownerId`. Rotating `ownerId` is serialized as an ordinary WARD transition (`N -> N+1`) under the wallet's `SELECT ... FOR UPDATE` row lock (preventing split-brain relay partitions) while `wardd` carries baseline state and recent WM attestations into the new `ownerId`.

#### 6.2 Verification, Attestation & Idempotent Retries (`H4.4–H4.6`)
- **Strict Ed25519 Wallet Checks (`ward_id`):** Enforces canonical encodings, exact lengths, and rejects small-order keys, zero signatures, and MVP host tags across three statements:
  1. *Enrollment:* Genesis self-step (`0 -> 0`) under enrollment tag (no session nonce).
  2. *Session Open:* `domain || ward_id || challenge || device_nonce`.
  3. *Advance:* Commit or revert tag + `ward_id` + `pred/succ` counters & roots (`1 <= succ - pred <= 8`) + active `session_nonce`.
- **Nonce-Bound Step Attestation:** Signs fixed-width `domain || version || nonce || ward_id || pred_counter || pred_root || head_counter || head_root || manager_clock_time` **only after** the database transaction commits (and replicates to failover standbys). Issued on session open, read-only attestation, and advance acceptance.
- **Outcome Separation & Retries:** Strictly separates **Conflict** (stale predecessor; returns head counter for device retry), **Refusal** (bad signature/session/shape), and **Unavailable** (DB outage, lock timeout, or HTTP 429 rate-limit—mapped so devices keep their head with a freshness warning). Repeated challenges, enrollments, read-attestations, and same-session exact-repeat advances are idempotent; consumed session-opening proofs are refused.

#### 6.3 Key Custody, Backup Restore & Privacy (`H4.8–H4.10`)
- **Keys:** Production Ed25519 private key stays in KMS/HSM (fallback: sealed startup secret; never text seeds). Public keys are compiled into firmware and pinned in `wardd` (rotation uses dual-key firmware rollout). Release firmware rejects debug keys.
- **Restore Procedure:** Stop instances -> restore DB -> increment `generation` in DB and config -> purge sessions/challenges -> restart. Stale clones or lagging standbys fail generation checks and sign nothing; devices ahead of the restored DB roll it forward.
- **Observability & Privacy:** Rate-limited per IP and `ward_id`. Metrics/logs never join IPs with `ward_id`s or emit roots/nonces in labels.

---

### 7. `wardd` Online Sync, Trie Reconstruction & Recovery (H5)

#### 7.1 Append-Only Store & Stateless Trie Reconstruction (`H5.2`)
`wardd` holds no mutable tree or mid-stream cursors. Each transition record is written once to Evolu (keyed deterministically by `transition + wallet_auth_tag`) holding `prevRoot`, `targetRoot`, `auth_commit`, publication signature, and all encrypted `leaves[]` deltas, alongside kept WM signed records (retaining the latest timestamp per step).

On every operation, `wardd` materializes the live proof-serving trie from `headRoot`:
1. **Backward Walk (`headRoot -> EMPTY_ROOT`):** Index local rows by `targetRoot` and follow `prevRoot` links back to genesis, aborting on cycles or missing links (`local-store-behind`) while leaving losing/forked branches unwalked.
2. **Forward Replay (`EMPTY_ROOT -> headRoot`):** Reverse the chain; apply each step's `leaves[]` (inserting/updating ciphertexts, removing keys with empty ciphertexts); recompute the canonical trie root after **every** step and assert `replayedRoot == targetRoot` (filtering corrupt rows).

#### 7.2 Live Sync, Catch-Up & Disconnection (`H5.1`, `H5.4`)

```mermaid
sequenceDiagram
    autonumber
    participant T as Trezor
    participant W as wardd
    participant WM as WARD Manager

    W->>WM: Fetch single-use challenge(ward_id)
    WM-->>W: challenge (32B)
    W->>T: Start Sync (challenge)
    T-->>W: fresh_nonce, device_counter, session_open_sig (+ root & enroll_sig if counter == 0)
    opt Wallet at counter 0 & unknown to WM
        W->>WM: Enroll(0 -> 0, enroll_sig)
    end
    W->>WM: Open Session(session_open_sig)
    WM-->>W: Signed Step Attestation (pred -> succ, timestamp) under fresh_nonce
    W->>W: Store kept WM record; pass attestation to Trezor
    alt device_counter in {pred, succ}
        W->>T: 1-Link Proof (wallet_tag into succ)
    else device_counter < pred
        W->>T: Paged Chain Walk (newest-first from local Evolu rows)
    else device_counter > succ
        W->>T: Trigger Roll-Forward (WM behind device)
    else Root mismatch / off-chain branch
        W-->>T: Report Fork (Rejoin only on explicit caller request)
    end
```

- **Offline Catch-Up:** When WM is unreachable (`manager-unavailable`), callers can invoke explicit **Catch-Up** to walk the device to the newest locally buildable state backed by a kept WM signature (establishing a session-only read position).
- **Operation-Level Resume:** Firmware discards partial walks on disconnect. `wardd` resumes by restarting the operation in a fresh WM nonce round from the device's persisted head and surviving Evolu rows.

#### 7.3 Batch Publication & Settlement (`H5.2`, `H5.5`)
Queued edits reside on the Trezor (`F7.1`), which selects and folds batches (`1..8` changes; `wardd` never reorders):
1. `wardd` syncs first, then answers interactive `WardEntryRequest` pulls against the running folded root.
2. Once the device signs the step, `wardd` verifies predecessor counter/roots and session signature, replays deltas to confirm `targetRoot`, and **durably appends one candidate batch row to Evolu**.
3. `wardd` submits the step to WM, saves the returned WM acceptance record, and syncs the device to adopt `succ` and clear settled queue items (repeating up to a round cap until the queue empties; conflicts return WM's counter for retry via the device's retry token).

#### 7.4 Divergence, Roll-Forward & Revert Matrix (`H5.6`, `H5.7`)

| Divergence Scenario | How Detected | Coordinated Recovery Action |
| :--- | :--- | :--- |
| **Device on Losing Branch (Fork)** | Device rejects link/walk | **Rejoin:** `wardd` locates the unique off-WM root at `device_counter` in Evolu, identifies fork point `K`, and walks device onto main history upon user confirmation. |
| **WM Restored Behind Device (`M < N`)** | `device_counter > succ` | **Roll-Forward:** Replays kept WM records (`<= 16` steps/page) chaining cleanly through `M`; Trezor re-signs each step. Stops at `K` if step `K+1` lacks a kept record (**Partial Roll-Forward**). |
| **Host Behind WM (Missing Evolu Rows)** | Local rebuild fails at WM head `N` | **Wait or Attested Revert:** Wait for Evolu replication, or present newest buildable kept record `M` (with timestamp `T`) for Trezor user approval to publish monotonic revert `N -> N+1` restoring `M`'s root. |
| **Late Rows Arrive Post-Revert (`M..N`)** | Dead branch appears off `M` | **Re-Add & Closure *(Design)*:** Serve branch entry proofs so user can re-commit chosen entries, then store a device-signed **closure record**. |
| **Unpublished Local Device Step** | Device ahead without WM/Evolu record | **One-Step Rollback (`WardRollback`) / Disaster Recovery (`WardRecoverCounter`):** User hold-to-confirm advances counter `N -> N+1` with `R_{N-1}` (or confirms counter regression after catastrophic loss). |

---

### 8. Implementation Status, Codebase Map & Open Decisions

#### 8.1 Firmware & Host Reference Layout
- **Specs & Vectors:** `common/protob/messages-ward.proto`, `docs/core/misc/ward-trie.md`, `common/tests/fixtures/ward/trie_canonicity.json`
- **Firmware (`core/src/apps/ward/` & `storage/ward.py`):** `keys.py`, `leaf.py`, `trie.py`, `root.py`, `attest.py`, `cas.py`, `round.py`, `{get,set,delete}_entry.py`, `{sync,ingest,reconcile,verify_chain}.py`, `{rollback,recover}.py`
- **Host & Services:** `wardd` (router H1.1, sync/publish/recovery H5), shared Rust adapter (`H1.2` + Python/WASM/Liana bindings `H1.3–H1.5`), Suite Sync WARD Manager (`H4.1–H4.11`), `python/src/trezorlib/ward.py`

#### 8.2 Built vs. Remaining Work Across H1, H4 & H5
- **Built:** Firmware trie/AEAD/sync primitives; `wardd` loopback router, live sync, genesis enrollment, catch-up, store-before-publish, batching (`<= 8`), full/partial roll-forward, rejoin, attested revert, and dual-source status (advisory host view vs. device-verified outcome); reference/dev WM.
- **To Build:**
  - *H1:* Extract I/O-free Rust adapter core + unified allow-list, shared conversation corpus, Python/WASM bindings, Liana Trezor backend, and router protocol-fault tests.
  - *H4:* Production Suite Sync WM service (replacing uncommitted prototype), KMS key provisioning, atomic challenge consume, recovery generation checks, staging deployment/metrics, and concurrency/restore drills.
  - *H5:* Distinct error outcomes for `local-store-behind` and retired sessions (currently surfaced as internal errors), HTTP 429 -> `unavailable` client mapping, candidate resubmission before session expiry, dead-branch re-add/closure records, queued-call cancellation on client disconnect, and the two-`wardd` Evolu relay test harness.

#### 8.3 Open Architectural Decisions
1. **WM Advance Check Ordering & Revert Bounds (`H4.3`, `H4.4`):** Verify session/signature *before* predecessor check for uniform refusals, and restrict revert steps to delta `1` (matching firmware) vs. `1..8` for commits.
2. **Local Append vs. Relay ACK Before WM Submit (`H5.2`):** Decide whether `wardd` submits to WM immediately after local Evolu write (high availability) or waits for Evolu relay replication (shrinking the `host-behind` window if the writer goes offline).
3. **Store Access & Adapter Packaging (`H1.1–H1.4`):** Decide whether pairing tokens alone allow accessing an already-opened wallet store in `wardd`, whether to retain pure-Python fallback bindings, and whether WASM fits Connect's CSP/bundle budget.
4. **Device Slot Exhaustion & Leaf Framing (`Firmware`):** Prevent silent LRU eviction of bounded `wallet_id` slots on Trezor (must fail closed or prompt user), finalize `WardLeafIdentity` sealing across multi-app threat models, and migrate NUL-delimited `scope` encoding to length-prefixed framing.
