# WARD Architecture

## Architectural Overview

WARD is a Trezor-centered authenticated, encrypted key-value store for wallet metadata such as
address labels and BIP-388 policy approvals. Untrusted hosts persist encrypted entries and
replicate them through an Evolu relay, while a cloud WARD Manager (WM) orders state transitions
across devices and attests liveness. Trezor firmware retains zero entry values in the main
tree—storing only seed-derived keys, a bounded local offline queue/cache ([F10](f10-offline-queue.md)),
and one durable **head** (`counter: u32be`, `root: [u8; 32]`, and Manager-signed date) per
passphrase wallet. Every read, write, deletion, and history transition is cryptographically
verified against that head on the device before decryption or state adoption.

Read this architectural overview before the individual task specifications. The protocol design
documents in [`docs/ward`](../index.md) remain authoritative.

## Components and Trust

```mermaid
flowchart LR
    ThirdPartyConnect["Connect-integrated wallets<br/>(Web / third-party apps)"]
    subgraph External["HWI-based external wallets"]
        Other["External wallets<br/>(HWI, Liana, Jade)"]
        Adapter["WARD adapter<br/>(handles WARD protobufs<br/>& calls wardd)"]
    end

    subgraph Suite["Trezor Suite"]
        UI["Suite UI<br/>WARD views, approvals,<br/>sync & recovery status"]
        Connect["Connect<br/>device session &<br/>native wardd integration"]
        wardd["wardd<br/>Suite WARD service:<br/>WARD Evolu store, trie rebuild,<br/>sync & recovery"]
        SyncClient["Suite Sync client<br/>delegated key &<br/>quota allocation"]
    end

    Trezor["Trezor<br/>keys, durable head, offline queue,<br/>proof checks, trusted screen"]

    subgraph Cloud["Suite Sync service"]
        WM["WARD Manager"]
        Relay[("Evolu relay")]
        QM["Quota Manager"]
    end

    UI -->|"1 request"| Connect
    ThirdPartyConnect --> Connect
    Connect <-->|"2 wallet channel"| Trezor
    Connect <-->|"3 internal call"| wardd
    wardd <-->|"4 order & attest"| WM
    wardd <-->|"5 replicate WARD records"| Relay
    SyncClient -->|"6 fund WARD owner"| QM
    QM -.->|"admits funded owners"| Relay
    SyncClient -.->|"Suite's own data"| Relay

    Other <-->|"device session"| Trezor
    Other <-->|"lends session"| Adapter
    Adapter <-->|"loopback IPC + WARD protobufs"| wardd
    Trezor -.->|"service channel (optional)"| wardd

    linkStyle 0,2,3,4,5,6 stroke-width:3px
```

| Component | Trust Boundary | Architectural Role |
| --- | --- | --- |
| **Trezor** | **Trusted** | Derives wallet keys and `entry_key`s, seals and opens leaves, verifies Merkle proofs ([F4](f4-merkle-trie.md)), `K_auth` transition chains ([F5](f5-chain-history.md)), and WM attestations ([F6](f6-freshness.md)), maintains durable per-wallet heads and the unified offline queue ([F7](f7-rollback-batching.md), [F10](f10-offline-queue.md)), and renders every security-critical decision on its trusted screen. |
| **Suite UI** | Untrusted | Initiates WARD operations, renders device-verified outcomes, and surfaces pending edits, synchronization freshness, and recovery workflows ([H6](h6-suite-ward-ux.md), [S1](s1-suite-backup-ux.md)). |
| **Connect (in Suite)** | Untrusted | Owns the Trezor device session (PIN, passphrase, on-device prompts) for Trezor Suite and Connect-integrated wallets, invoking `wardd` **directly and internally** without an adapter and relaying WARD protocol messages over its active wallet channel. |
| **`wardd` (in Suite)** | Untrusted | Local WARD service bundled inside Trezor Suite ([H5](h5-wardd-online-sync.md)). Persists sealed leaves, transition records, and historical WM attestations in an Evolu store under a dedicated WARD owner isolated from Suite's application data; reconstructs the keyless Merkle trie to serve proofs; orchestrates publication, sync, and recovery; exposes a local loopback interface for external HWI-based wallets. Never decides what head the device adopts. |
| **Suite Sync client (in Suite)** | Untrusted | Suite's native Evolu client. Holds the device's delegated Suite Sync key, provisions the wallet's Evolu node from which `wardd`'s WARD owner is derived, and funds relay storage quota for that WARD owner ([H7](h7-ward-storage-on-suite-sync.md)). |
| **HWI-based external wallets** | Untrusted | Standalone wallets (HWI, Liana, Jade integrations) outside Connect. They own the direct USB/HID session to the Trezor and lend that session to the WARD adapter during WARD operations. |
| **WARD adapter** | Untrusted | Lightweight client-side integration library strictly for external HWI-based wallets ([H1](h1-wardd-host-adapter.md)). Communicates with Suite's `wardd` over local loopback, marshals allow-listed WARD protobuf requests/responses across the wallet's lent Trezor session, and interprets zero plaintext metadata. |
| **Evolu relay** | Untrusted | Replicates encrypted WARD records across the user's hosts; admits writes only for owners funded via the Quota Manager. |
| **Quota Manager** | Untrusted | Allocates relay storage from the device's quota upon requests signed by the delegated Suite Sync key; observes only owner existence and byte volume. |
| **WARD Manager (WM)** | **Ordering & freshness only** | Maintains a single register per wallet (`pred_head -> current_head`), enforces single-successor monotonic transitions within active write sessions, and signs challenge-bound attestations with its wall clock ([H4](h4-ward-manager-service.md)). Observes `ward_id`, `u32be` counters, roots, and session timing—never entries or `entry_key`s. |

### Primary Execution Paths

1. **Native Suite & Connect Flow (bold arrows `1–6`):**
   - **Suite UI** (or a Connect-integrated app) requests a WARD lookup, write, sync, or flush from **Connect**.
   - **Connect** manages the authenticated **wallet channel** session with the **Trezor** and invokes **`wardd`** internally inside Suite without an adapter.
   - **`wardd`** fetches challenges and signed attestations from the **WARD Manager**, serves proofs and history walks to the Trezor, writes encrypted records to its local WARD Evolu store, and replicates them through the **Evolu relay** funded via **Suite Sync client** at the **Quota Manager**.
2. **External HWI Wallet Flow:**
   - External wallets using **HWI** own their Trezor transport session and lend it to the **WARD adapter**, which calls Suite's local **`wardd`** over loopback IPC and forwards allow-listed WARD protobuf messages between `wardd` and the Trezor.

## Core System Invariants

1. **The Trezor is the sole arbiter of state.** Neither a host message nor a standalone WM signature can move a wallet's head. Every durable head adoption requires verified `K_auth` wallet history descending from `(stored_counter, stored_root)` (or matching a locally approved `pending_revert_tag` per [F6](f6-freshness.md) and [F7](f7-rollback-batching.md)).
2. **Keyed, AEAD-sealed leaves.** Entry positions are blinded via `entry_key = HMAC-SHA256(K_path, "WARD PATH v1" || leaf_identity)`. Leaves store `sealed_content` (encoding `entry_type`, `C_leaf: u32be`, and `value`) alongside `sealed_identity`, both encrypted under `AES-256-GCM` with `entry_key` bound in AAD ([ward_leaf_encryption.md](../ward_leaf_encryption.md)).
3. **Proof before decryption or mutation.** Inclusion (`F4.2`) or non-inclusion (`F4.3`) is proven against a trusted root prior to opening any ciphertext or deriving a successor root (`F4.4`). Candidate roots are computed deterministically on the Trezor, never accepted from hosts.
4. **Monotonic `u32be` counters & clarified revert delta.** All counters (`C_leaf`, transition heads) are unsigned 32-bit big-endian integers (`u32be`). Commits advance the counter by the exact number of sealed entry changes ($1 \le n \le 8$). A **revert** advances the **WARD Manager counter by exactly $+1$** ($N_{\text{wm}} \to N_{\text{wm}} + 1$, carrying historical `root_M` and closing the active write session), whereas the **effective counter jump** from the restored target $M$ (or from the approving device's `stored_counter`, e.g., $8 \to 11$) is unbounded ($N_{\text{wm}} + 1 - M \ge 1$). Logical deletions write conflict-preserving **tombstone** leaves (`Stage 1`), while physical trie-node removal (`Stage 2` purge) requires proving an existing tombstone in a live fresh session (`F4.5`).
5. **Single successor per head.** The WM verifies the wallet's `Ed25519` signature first and accepts a transition iff its predecessor matches the WM's current head within the active write session (`H4.3`, `H4.4`). All WM reads require `ward_id` signature authentication.
6. **Store before publish & two-phase device commit.** `wardd` commits every transition and its sealed leaves to its local Evolu store before submitting to the WM (`H5.2`). On the Trezor, head adoption and local claim settlement execute via an idempotent `adoption_intent` write-ahead record in the wallet's head slot (`F6.6`).
7. **Stateless WM history.** The WM stores only the latest step (`pred -> succ`) per wallet and zero historical logs (`H4.2`). Append-only transition chains and cached WM receipts live in `wardd` and Evolu.
8. **User-mediated loss & recovery.** Reverts, branch rejoins, genesis roll-forwards, conflict overwrites, and local discards require explicit confirmation on the Trezor screen (`F7`).

## Core Operational Flows

### Lookup & Listing

Firmware derives `entry_key` internally and verifies `wardd`'s Merkle proof (`F4.2`/`F4.3`). Proven leaves decrypt under `K_data` (reporting `"tombstone"` leaves as deleted); same-application pointers resolve one hop against the identical root. Application-filtered listings (`F4.8`) strictly skip any leaf whose `sealed_identity` is missing or fails verification so stripped identities never leak cross-application values under the global `K_data` key. Results are badged as **current/fresh** (`SYNCED_FRESH`), **stale/dated** (displaying the Manager-signed date), or **pending local**.

### Unified Queueing, Batching, & Competing Writers

Both live and offline writes (values and Stage 1 tombstones) enter the unified persistent offline queue ([F10](f10-offline-queue.md), [F7.1](f7-rollback-batching.md)). In `SYNCED_FRESH`, firmware folds $1..8$ queued changes into `F -> F + n` (`F7.2`), stamps each `C_leaf = F + i`, files durable claims, and emits one `K_auth` HMAC plus one session-bound WM `Ed25519` signature while remaining at head `M` (`POST_SIGN_STALE`). On the next sync, crossed `K_auth` tags settle claims into `pinned_copy` records, while uncrossed claims from superseded write sessions are reclaimed and re-evaluated against the winning head (`F7.3`). Adopting across a revert (where `adopted_root != prior_stored_root`) or a rejoin resets `has_verified_base = false` on unoffered queued edits so reverted `C_leaf` counters cannot mask conflicts.

### Synchronization & Explicit Offline Catch-Up

Sync mints a fresh CSPRNG nonce on the Trezor and signs the WM's single-use challenge (`F6.2`, `F6.3`). For $N > M$, `wardd` streams `K_auth` transitions newest-first (`F5.2`). If the WM is unreachable, sync reports `wm_unreachable` without silent fallback (`H5.1`); the caller/UI may explicitly request an offline catch-up using a cached WM attestation (`OFFLINE_CAUGHT_UP`).

### Recovery Workflows

- **Attested & walk-based reverts (`F7.4`):** Whether `N_wm` is walkable (`SYNCED_FRESH`), behind (`WM_BEHIND`), or ahead of Evolu data (`ROUND_ATTESTED`, e.g., device at $M = 8$, WM at $N_{\text{wm}} = 10$ with records $9..10$ lost), the user can hold-approve `N_wm -> N_wm + 1` carrying `root_M` ($10 \to 11$ with `root_8`). Durable `pending_revert_tag` in the approving Trezor's head slot lets that device adopt `(11, root_8)` directly from `(8, root_8)` on the next sync. *(Secondary devices across missing Evolu links are tracked in [gaps.md](../gaps.md#3-recovery-availability-and-stranded-devices).)*
- **Branch rejoin (`F7.5`):** Verifies `K_auth` chains on both branches down to their exact lowest common ancestor $K$ (`WM_FORKED`) before hold-confirmed adoption.
- **Two-pass WM roll-forward (`F7.5`):** In `WM_BEHIND` (including full WM register loss from genesis `0`), verifies historical WM receipts + `K_auth` ancestry in O(1) RAM before re-signing steps without persisting intermediate heads.

## Task Map

| Subsystem | Specification Files |
| --- | --- |
| **Mini WARD cache, unified offline queue & migration** | [F1 Mini WARD cache](f1-offline-cache.md), [F10 Unified offline queue](f10-offline-queue.md), [F8 Migration from Mini WARD](f8-migration.md) |
| **Entry identity, key hierarchy & AEAD sealing** | [Entry privacy & leaf encryption](../ward_leaf_encryption.md) (`F2`, `F3`) |
| **On-device Merkle trie & two-stage deletion** | [F4 Authenticated Merkle trie](f4-merkle-trie.md) |
| **Transition authentication, liveness & durable heads** | [F5 Chain history verification](f5-chain-history.md), [F6 Firmware freshness and durable heads](f6-freshness.md) |
| **Queue batching, reverts & branch recovery** | [F7 Batching, reverts, and branch recovery](f7-rollback-batching.md) |
| **Dedicated background service channel** | [F9 Service channel](f9-service-channel.md) |
| **Suite `wardd` daemon & external HWI WARD adapter** | [H1 `wardd` and HWI host adapter](h1-wardd-host-adapter.md) |
| **Host trie & chain history reconstruction** | [H2 Host trie reconstruction](h2-host-trie.md), [H3 History reconstruction](h3-history-reconstruction.md) |
| **WARD Manager cloud service** | [H4 WARD Manager service](h4-ward-manager-service.md) |
| **`wardd` sync, batch publication & recovery** | [H5 `wardd` online sync](h5-wardd-online-sync.md) |
| **Suite UI, backup UX & Suite Sync quota** | [H6 Suite WARD UX](h6-suite-ward-ux.md), [S1 Suite backup UX](s1-suite-backup-ux.md), [H7 WARD storage on Suite Sync](h7-ward-storage-on-suite-sync.md) |
| **Residual limitations & security analysis** | [WARD security gaps](../gaps.md), [Threat model](../threat_model.md) |

## Planned Post-MVP Extensions

- **Unbounded revert target bridge in `TAG_REVERT` (`F5.1`, `F7.4`, `gaps.md`):** Binding `target_counter: u32be` ($M$) into `TAG_REVERT` so secondary devices at $\le M$ walk directly from $(N_{\text{wm}} + 1, \text{root}_M)$ to $(M, \text{root}_M)$ across permanently lost Evolu records.
- **Per-application encryption keys (`F3`):** Transitioning from the global `K_data` key to application-scoped `K_data(app)` keys with on-demand key release (`WARDExportKeys`).
- **Guided dead-branch re-addition, closure records, & emergency force-rejoin (`F7`):** Three-way on-device review after reverts/rejoins and consent-based recovery for devices stranded on un-replicated dead branches.
- **Relay-coordinated publication (`H4`, `H5`):** Exploring Suite Sync server-side relay/WM coordination to eliminate the late-writer Evolu replication window.