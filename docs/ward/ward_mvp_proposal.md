# WARD Minimum Viable Product (Manager-Free MVP)

## 1. Architectural Scope and Objectives

The WARD MVP (**Manager-Free Evolu Vault + Offline Queue + Policy Backup**) delivers
end-to-end encrypted, Merkle-verified backup and offline queueing for Trezor Suite metadata (such
as address and account labels) and Mini WARD BIP-388 multisig/miniscript policy approvals, backed
by Suite Sync's **Evolu Relay** without deploying the cloud **WARD Manager (`H4`)**.

By constraining the MVP operational envelope to **one Trezor device and one `wardd` instance inside
Trezor Suite (`1 wardd + 1 Trezor`)**, the initial release eliminates distributed lockstep
coordination, challenge-response write sessions, competing-writer races, and multi-branch fork
recovery—cutting roughly half of total system complexity while locking in the production `v1`
cryptographic primitives, leaf formats, and Evolu schemas from Day 1.

```mermaid
flowchart LR
    subgraph Suite["Trezor Suite"]
        UI["Suite UI"]
        Connect["Connect"]
        wardd["wardd"]
        SyncClient["Suite Sync client"]
    end

    Trezor["Trezor"]

    subgraph Cloud["Suite Sync cloud"]
        Relay[("Evolu relay")]
        QM["Quota Manager"]
    end

    UI -->|"1 operation"| Connect
    Connect <-->|"2 wallet channel"| Trezor
    Connect <-->|"3 internal call"| wardd
    wardd <-->|"4 replicate encrypted rows"| Relay
    SyncClient -->|"5 allocate WARD quota"| QM
    QM -.->|"admits funded WARD owner"| Relay

    linkStyle 0,1,2,3,4 stroke-width:3px

```

### Components

| Component | Tasks | Role in the MVP |
| ----- | ----- | ----- |
| **Suite UI** | `H6` | Labels, policy backup opt-in, queue flush and manual recovery. |
| **Connect** | `H1` (internal) | The device session, and native calls into `wardd`. |
| **`wardd`** | `H2`, `H3`, `H5` | The WARD Evolu store, the keyless trie and linear chain proofs. Runs inside Suite, on the single active host. |
| **Suite Sync client** | `H7` | The delegated key, and funding of the WARD owner. |
| **Trezor** | `F2`–`F10` | Keys (`F3`, `F5`), Merkle proofs (`F2`), the `K_auth` chain (`F4`), the durable head (`F7.1`), the offline queue and `F10` migration (`F8`, `F10`, `F6`). The single active device. |
| **Evolu relay** | — | Encrypted off-site backup; an existing Suite Sync service. |
| **Quota Manager** | — | Admits the WARD owner once it is funded; an existing Suite Sync service. Suite Sync runs without a WARD Manager. |

### Core Capabilities Included in MVP

1. **Authenticated Merkle Trie & AEAD Privacy (`F3`, `F5`, `F2`):** Full SLIP-21 key separation
   (`K_path`, `K_ident`, and a content key per application, `K_data(app)`), the release of one
   application's key to its host (`F5.3`, MVP2), `AES-256-GCM` leaf/identity sealing (`0x04` /
   `0x05` domains with `entry_key` AAD), inclusion/non-inclusion proofs, and `"tombstone"`
   deletions.

2. **Unified On-Device Offline Queue (`F6`, `F8.1`, `F8.3`, `F7.6`):** Air-gapped edits/deletions
   queue in `APP_WARD` (connected edits are live writes, `WardSetEntry`, which need a synced
   session), flush one change per transition, and settle crash-safely via durable claims and
   `adoption_intent` write-ahead logging (not implemented).

3. **BIP-388 Policy Backup via Migration (`F1`** → **`F10`):** User-confirmed per-wallet migration
   lazily promotes local Mini WARD policy approvals into `v2` records and backs them up to Evolu.

4. **Encrypted Off-Site Cloud Backup (`H7`, `H2`, `H3`, `H5`):** Suite Sync funds a dedicated WARD
   Evolu owner via the Quota Manager and replicates append-only transition rows to the Evolu Relay.

5. **Host & Device Disaster Recovery (`F4.2`, `F2.8`, `F2.6`):** Full recovery when either the host
   computer is lost (rehydrated via `F2.8` full-wallet restore stream) or the Trezor is lost/wiped
   (restored from seed + linear `F4.2` `K_auth` chain walk from Evolu).

## 2. Implementation Task Split (`Mini-WARD`, `MVP1`, `MVP2`, `WARD2`, `WARD3`, `WARD4`)

Features by the **Phase** of the tasks below:

**Mini-WARD**:

* Offline address labels and BIP-388 policies kept on the Trezor (`F1`).

**MVP1**, without the WARD Manager:

* Encrypted entries: keyed entry paths and encrypted identities and values, each application's
  values under its own key `K_data(app)` (`F3`, `F5.2`).
* Merkle-verified storage: membership and absence proofs, insert and update roots on the Trezor,
  and the host's trie and proofs; pointers are not supported (`F2.1`–`F2.4`, `H2`).
* Chain verification and sync along a single history, no fork handling (`F4.1`–`F4.2`, `F9`,
  `F7.1`, `F7.4`–`F7.5`, `H3`, `H5.1`–`H5.3`).
* Suite integration over Connect, and backup to the Evolu relay of Suite Sync (`H1` internal,
  `H7`).
* Deletion in one step: the entry is removed from the tree (`F2.5` one-step).
* Suite screens for labels (`H6` labels).

**MVP2**, offline use and recovery:

* Offline queue for edits and deletions, with crash-safe head updates (`F8.1`, `F6.1`–`F6.4`,
  `F7.6`).
* Deletion as tombstones, online and queued, and the full purge of a tombstone (`F2.5` tombstones).
* One change per transition, with a basic conflict screen and the queue flush (`F8.3`, `H5.4`).
* Restore and export of all entries from the current head only (`F2.6`, `F2.8`).
* Release of one application's key to its host, on the user's confirmation, with per-application
  listings (`F5.3`).
* Offline and transport corner cases of the chain sync (`F4.2` corner cases).
* Migration of Mini-WARD policies into WARD (`F10`).
* Sync status in `wardd`, and Suite screens for the queue, policy backup and restore (`H5.6`,
  `H6` offline & recovery).
* **Unsupported:** reverts, so a lost unsynced tail cannot be reset. An optional simplified manual
  tail reset (`F8.4`, optional) can be added; left out, it is an [accepted gap](gaps.md#3-recovery-availability-and-stranded-devices).

**WARD2**:

* History transfer in constant memory (`F4.2` chunked transfer).
* Verification of nonce-bound WARD Manager attestations (`F7.2`).

**WARD3**:

* Pointer entries (`F2.2` pointers) and restores from historical roots (`F2.6` historical roots).
* Batches of 1–8 changes in one transition (`F8.2`).
* Manual reset after unsynced changes are lost, and reverts (`F8.4`).
* The WARD Manager: sessions, freshness, rejoin, roll-forward and replay protection (`F4.2` WM corner cases,
  `F7.3`, `F7.4` WM, `F8.5`–`F8.6`, `H4`, `H5.1`–`H5.3` WM, `H5.5`, `H6` WM).
* The external adapter for HWI and Liana (`H1` external).

**WARD4**:

* Dropped: the service channel (`F11`); the wallet channel's application role covers its use.
* File backup of the offline queue, and its Suite screens (`F6.5`, `S1`).

### 2.1 Firmware Tasks (`F1` – `F11`)

| Task ID | Component / Sub-Task | Phase | MVP Developer Guidance & Scope Delta | 
| ----- | ----- | ----- | ----- | 
| **`F1.1`–`F1.6`** | Mini WARD offline cache & BIP-388 policy reuse | **Mini-WARD** | Extend `F1.2` reader to accept `v2` records transparently (`F6.1`). | 
| **`F3`** | Keyed `entry_key`, `leaf_identity` encoding & key set (global `K_path`, `K_ident`; per-application `K_data(app)`) | **MVP1** | Implement exact `HMAC-SHA256(K_path, "WARD PATH v1" \|\| leaf_identity)` and big-endian lengths. |
| **`F5.2`** | `AES-256-GCM` sealing (keys from `F3.1`) | **MVP1** | Implement `0x04` (`sealed_identity`) and `0x05` (`sealed_content`) with `entry_key` AAD and 12 B CSPRNG nonces. Content is sealed under `K_data(app)` from the first release, so no value is ever sealed under a global content key that could not be released per application. | 
| **`F2.1`** | Canonical crit-bit leaf, branch, empty & value hashing | **MVP1** | Full MSB-first (`bit 0..255`) `0x00`–`0x03` hashing. | 
| **`F2.2`** | Membership proof verification | **MVP1** | Verify inclusion proofs; a `"pointer"` entry is refused. Follow-up: [`F2.2` (pointers)](#task-f2-2-pointers). |
| **`F2.3`** | Non-membership witness proof verification | **MVP1** | Full 32-byte width checks and crit-bit witness path verification. | 
| **`F2.4`** | Insert & update root calculation | **MVP1** | Full empty-insert, leaf-update, and witness-splice root math. | 
| **`F2.5` (one-step)** | One-step deletion | **MVP1** | Delete by removing the leaf through its proof, without a tombstone, as `WardDeleteEntry` does today. Follow-up: [`F2.5` (tombstones)](#task-f2-5-tombstones). |
| **`F4.1`** | Sign transitions | **MVP1** | Emit `K_auth` HMAC (`"WARD COMMIT v3"`) + `"WARD STEP v2"` `Ed25519` sig (`u32be` counters). Follow-up: [`F7.3`](#task-f7-3). |
| **`F4.2`** | Verify the transition chain & adopt | **MVP1** | Linear backwards `K_auth` walk N → M (or N → 0 on unallocated slot). Follow-up: [`F8.5`](#task-f8-5). |
| **`F7.1`** | Durable per-wallet trusted heads | **MVP1** | Persist `(counter, root)` per wallet with fail-closed `no_root` and non-eviction. Follow-up: [`F7.4` (WM)](#task-f7-4-wm). |
| **`F7.4`** | Synchronized head reconciliation | **MVP1** | Adopt and store the host's head once its chain checks out, however far it is: already there, one transition ahead, or several (the `F4.2` walk). Follow-up: [`F7.4` (WM)](#task-f7-4-wm). |
| **`F7.5`** | Anti-rollback counter & root guards | **MVP1** | Enforce `stored_counter` floor, equal-counter root match, Δ = 1, and tag-based claim settlement. Follow-up: [`F7.2`](#task-f7-2), [`F8.2`](#task-f8-2). |
| <a id="task-f2-5-tombstones"></a>**`F2.5` (tombstones)** | Tombstones and the gated purge | **MVP2** | Extends `F2.5` (one-step) and `F2.2` with tombstones, once edits can be queued: a delete writes a tombstone (`F2.4` update keeping `C_leaf`), online and queued (`queued_tombstone`, `F6`); lookups report it as deleted; the full purge removes only a tombstone. Its condition without the WARD Manager, in place of `SYNCED_FRESH`, is open. |
| **`F2.6`** | Restore verified leaves into offline queue | **MVP2** | Pin verified leaves from the current `stored_head` (for `F10` policy restore onto a new Trezor). Follow-up: [`F2.6` (historical roots)](#task-f2-6-historical-roots). |
| **`F2.8`** | Trie leaf enumeration / listing | **MVP2** | Implement root-verified full-wallet streaming + user-approved host export (rehydrates wiped Suite). Follow-up: [`F5.3`](#task-f5-3). |
| <a id="task-f5-3"></a>**`F5.3`** | Release of per-application keys (`WardExportKeys`) | **MVP2** | The key-release ceremony for `K_data(app)`, derived since `F3.1`: the calling application's key only, after a held screen, to the host holding the WARD application role. Extends `F2.8` with per-application and released-key listings. |
| **`F4.2` (corner cases)** | Offline & transport sync corner cases | **MVP2** | Implement the manager-free chain persistence rules. Follow-up: [`F4.2` (WM corner cases)](#task-f4-2-wm). |
| **`F7.6`** | Atomic updates & `adoption_intent` WAL | **MVP2** | Extends `F7.1` with `adoption_intent`: claim-before-offer ordering and idempotent `adoption_intent` boot replay (not implemented). |
| **`F8.1`** | Persistent pending edit & tombstone queue | **MVP2** | Backed by `F6` (`queued_change`, `queued_tombstone`, `pinned_copy`). | 
| **`F8.3`** | Claim settlement, conflict UI, & discard | **MVP2** | Tag-matched settlement + basic conflict screen (for `F10` convergence) + held-confirm discard. Follow-up: [`F7.3`](#task-f7-3). |
| **`F8.4` (optional)** | Simplified manual local tail reset | **MVP2** | Extends `F4.1`–`F4.2`, `F7.1`, `H3`, `H5.4` and `H6` with a held reset `(N, root_N) -> (N + 1, root_M)` to the last state Evolu holds (`M_evolu < N_trezor`) (not implemented): the approval kept on the Trezor, the `base_state = M` anchor in `H3`, its driver in `wardd` and its warning in Suite. Left out, a lost unsynced tail is an [accepted gap](gaps.md#3-recovery-availability-and-stranded-devices). Follow-up: [`F8.4`](#task-f8-4). |
| **`F10`** | Migration from Mini WARD (`F1`) store | **MVP2** | Per-wallet on-device opt-in, lazy `v1 -> v2` slot upgrade, and policy replication into Evolu. | 
| **`F6.1`–`F6.4`** | Unified `v1`/`v2` `APP_WARD` queue & claim journal | **MVP2** | Coexist `v1`/`v2` schemas, ≥ 16-slot claim journal, and `stored_head` leaf pinning. | 
| **`F4.2` (chunked transfer)** | Paged history transfer & O(1) RAM bounds | **WARD2** | Constant-memory chunked pull and clean restart on disconnect/timeout. | 
| <a id="task-f7-2"></a>**`F7.2`** | Nonce-bound WM attestation verification | **WARD2** | Extends `F7.5` with WARD Manager attestations: verify round nonces, WM public keys, and WM signatures. |
| <a id="task-f2-2-pointers"></a>**`F2.2` (pointers)** | Pointer entries | **WARD3** | Extends `F2.2` with `"pointer"` entries and their single-hop resolution. |
| <a id="task-f2-6-historical-roots"></a>**`F2.6` (historical roots)** | Restores from historical roots | **WARD3** | Extends `F2.6` with restores from historical roots. |
| <a id="task-f4-2-wm"></a>**`F4.2` (WM corner cases)** | Offline sync with the WARD Manager | **WARD3** | Extends `F4.2` (corner cases) with cached WM attestations (`OFFLINE_CAUGHT_UP`) and the WM race cases. |
| <a id="task-f7-3"></a>**`F7.3`** | WM session, read, & enrollment signatures | **WARD3** | Extends `F4.1` with signatures bound to the WARD Manager's session (`"WARD WM COMMIT v5"`, `"WARD WM REVERT v5"`), the session proof (`"WARD SESSION OPEN v1"`) and genesis enrolment (`"WARD WM INIT v4"`); signed reads are not implemented, and `F8.3` with reclaiming the claims of superseded sessions. |
| <a id="task-f7-4-wm"></a>**`F7.4` (WM)** | Freshness with the WARD Manager | **WARD3** | Extends `F7.1` and `F7.4` with the WARD Manager: the Manager-signed date stored with each head (`wm_signed_date`), its freshness states, and the setting to keep a head while the Manager is unreachable. |
| <a id="task-f8-2"></a>**`F8.2`** | `1..8` batch folding & proof validation | **WARD3** | Extends the queue flush (`F8.1`, `H5.4`) and the Δ = 1 check of `F7.5` with batches: fold 1..8 items into one transition (≥ 3.2 KiB reply cap for `2.5 KiB` `F10` policies). |
| <a id="task-f8-4"></a>**`F8.4`** | Monotonic reverts | **WARD3** | Extends the optional `F8.4` with WM-attested and `WM_BEHIND` reverts, and includes the manual local tail reset (`N -> N + 1` carrying `root_M` when `M_evolu < N_trezor`) if the MVP left it out. |
| <a id="task-f8-5"></a>**`F8.5`** | Branch `Rejoin`, `Roll-forward`, & `Re-add` | **WARD3** | Extends `F4.2` with branch recovery: LCA rejoin and one-pass, paged WM roll-forward; force-rejoin, and dead-branch re-add and closure (not implemented). |
| **`F8.6`** | WM session & recovery replay protection | **WARD3** | Extends the replay protection of `K_auth` and the monotonic counter (`F4.1`, `F7.5`) with WM session-nonce replay tracking. |
| **`F11`** | Dedicated background service channel | **Dropped** | Built as a secondary USB/UDP service channel, then removed: the wallet channel's application role covers its use. |
| **`F6.5`** | Encrypted standalone queue backup export/import | **WARD4** | Extends the offline queue (`F6.1`–`F6.4`) with an encrypted standalone backup export and import. |

### 2.2 Host, Cloud, and UI Tasks (`H1` – `H7`, `S1`)

| Task ID | Component / Sub-Task | Phase | MVP Developer Guidance & Scope Delta | 
| ----- | ----- | ----- | ----- | 
| **`H1` (Internal)** | Suite `Connect` ↔ `wardd` in-process binding | **MVP1** | Direct internal Suite integration carrying WARD messages over Connect's lent wallet session. | 
| **`H2.1`–`H2.4`** | Keyless host Merkle trie & proof generation | **MVP1** | Full crit-bit trie builder, membership/witness proofs, and firmware test-vector parity. | 
| **`H3`** | Host history chain reconstruction | **MVP1** | Reconstruct linear `0 -> N` chains and verify `"WARD STEP v2"` sigs. Follow-up: [`H5.5`](#task-h5-5). |
| **`H5.1`–`H5.3`** | `wardd` manager-free sync & Evolu persistence | **MVP1** | Sync Trezor against local Evolu head, verify `"WARD STEP v2"` + replayed `to_root`, write Evolu row, then run 1-step device adoption. Follow-up: [`H5.1`–`H5.3` (WM)](#task-h5-1-h5-3-wm). |
| **`H6` (labels)** | Trezor Suite WARD UX: labels | **MVP1** | Screens to add, edit and delete labels. |
| **`H7`** | Suite Sync Evolu owner & Quota Manager funding | **MVP1** | Derive isolated WARD Evolu owner via delegated Suite Sync key, fund via Quota Manager, and replicate encrypted records to Evolu Relay. | 
| **`H5.4`** | Queue flush driver | **MVP2** | Drive the queue flush loop, one change per transition. |
| **`H5.6`** | Sync status & recovery action API | **MVP2** | Report Evolu relay sync status, local counter, device counter, queued edit count, `tail_records_missing`, and `history_diverged`. | 
| **`H6` (offline & recovery)** | Trezor Suite WARD UX: queue, backup and restore | **MVP2** | A badge counting queued changes, with a button to flush them; opting in to policy backup (`F10`); restoring a wiped host (`F2.8`). Follow-up: [`H6` (WM)](#task-h6-wm). |
| **`H1` (External)** | Standalone `WARD Adapter` & unix-socket IPC server | **WARD3** | Extends `H1` (internal) with a unix-domain daemon socket and the external adapter for HWI, Liana, and Jade. |
| **`H4.1`–`H4.10`** | WARD Manager Cloud Service (DB, KMS, routes) | **WARD3** | The WARD Manager cloud service: its database, KMS signing and routes, run beside the Suite Sync Evolu relay and Quota Manager. |
| <a id="task-h5-1-h5-3-wm"></a>**`H5.1`–`H5.3` (WM)** | Sync with the WARD Manager | **WARD3** | Extends `H5.1`–`H5.3` with the WARD Manager in each sync: attestations, advances and receipts. |
| <a id="task-h5-5"></a>**`H5.5`** | Fork rejoin, roll-forward, & dead-branch driver | **WARD3** | Extends `H3` and `H5.1`–`H5.3` with fork trees, WM receipt stores, and the drivers for fork rejoin, roll-forward and dead branches. |
| <a id="task-h6-wm"></a>**`H6` (WM)** | Trezor Suite WARD UX: the WARD Manager | **WARD3** | Extends `H6` with WM freshness dates and the fork and roll-forward wizards. |
| **`S1`** | Suite standalone local queue backup UX | **WARD4** | Extends `H6` (offline & recovery) with the Suite screens for the queue file backup (`F6.5`). |

## 3. Operational Constraints and Unavailable Features

### 3.1 Operational Envelope (`1 wardd + 1 Trezor`)

* **Single writer topology:** Each passphrase wallet is operated by **one Trezor device** paired
  with **one active Trezor Suite installation** at a time (a second Suite installation may pull
  from Evolu exclusively to replace a dead/migrated computer, not for concurrent parallel editing).

* **Trezor Suite native scope only:** WARD operations are available exclusively inside Trezor Suite
  (and Connect-integrated flows using Suite's internal `wardd`) over the primary wallet channel.

### 3.2 Features Unavailable in MVP

| Deferred Capability | MVP Substitute / Behavior | Target Phase | 
| ----- | ----- | ----- | 
| **WARD Manager Cloud Service (`H4`)** | Manager-free operation; `wardd` validates `"WARD STEP v2"` signatures and chains transitions locally in Evolu. | WARD3 | 
| **External HWI / Liana Support (`H1` Adapter)** | No unix-socket IPC server or external `WARD Adapter`; external wallets continue using local `F1` Mini WARD policy registration offline. | WARD3 | 
| **Background Service Channel (`F11`)** | All proofs, sync walks, and queue flushes run interactively over Connect's primary wallet channel. | Dropped | 
| **Application Key Release (`F5.3` `WardExportKeys`)** | MVP1 seals content under `K_data(app)` but never releases a key; `WardExportKeys` is refused. (As built, the release is not WM-gated: the MVP build releases keys too.) | MVP2 | 
| **Pointer / Symlink Entries (`F2.2` Pointers)** | Only direct value and tombstone leaves are supported; `"pointer"` `entry_type` is rejected. | WARD3 | 
| **Filtered Per-App Listings (`F2.8` Filtered)** | Only device-confirmed full-wallet enumeration (`F2.8` unfiltered restore stream) is exposed for host rehydration. | MVP2 (with `F5.3`) | 
| **Historical-Root Leaf Restores (`F2.6` Historical)** | `F2.6` pins/restores verified leaves strictly from the device's current `stored_head`. | WARD3 | 
| **Standalone Queue Backup Files (`F6.5`, `S1`)** | Committed state is backed up via Evolu (`H7`); uncommitted offline queue items exist solely in `Trezor` flash until flushed. | WARD4 | 

## 4. Reduced Security and Freshness Guarantees

Removing the WARD Manager (`H4`) preserves **confidentiality**, **authenticity**, and **monotonic
rollback protection on an initialized Trezor**, while explicitly relaxing **liveness/freshness**
and **multi-device fork resolution**:

| Security Property | Full Architecture (With WM) | MVP (Manager-Free) | Practical Impact & Mitigation | 
| ----- | ----- | ----- | ----- | 
| **Data Confidentiality & Integrity** | `AES-256-GCM` (`K_data(app)`, `K_ident`) + `F2` Merkle proof + `K_auth` HMAC | **Identical** (`100%` preserved) | Untrusted hosts and Evolu relays never learn identifiers or plaintext values and cannot forge entries or transitions. | 
| **Read Freshness (Active Trezor)** | Live nonce-bound WM attestation proves global recency (`SYNCED_FRESH`). | Trezor verifies read against its own durable `stored_head` (`MVP_VERIFIED`); no external witness exists. | Under `1 wardd + 1 Trezor`, the single Trezor's `stored_head` **is** the latest state once flushed; on-device UI omits `"Manager-signed date"` and shows verified local/replicated status. | 
| **Freshness on Wiped / Replacement Trezor** | Live WM attestation prevents a host from serving a truncated chain. | **Reduced:** A replacement Trezor at counter 0 verifies `K_auth` ancestry 0 → K, so a withholding host or lagging relay could omit tail steps K+1..N. | User must ensure Evolu sync finishes before restoring on a replacement Trezor; Suite UI displays last Evolu relay sync status (`H5.6`). | 
| **Anti-Rollback Floor** | Enforced by both `Trezor` `stored_counter` and `WM` monotonic register. | Enforced solely by `Trezor` durable `stored_counter` (`F7.1`). | Intact Trezor refuses any Evolu state below `stored_counter`. | 
| **Multi-Device / Multi-Host Concurrency** | Ordered by WM single-successor check + seamless queue re-offer (`F8.3`). | **Unsupported:** Concurrent writes on two hosts/Trezors create diverging `K_auth` branches at overlapping counters. | `F4.2` / `F7.5` **fails closed** (refuses adoption on root mismatch at `stored_counter`), preventing silent data corruption. | 

## 5. Simplified and Less-Automated Recovery Scenarios

MVP replaces automated multi-branch recovery (`F8.5` LCA Rejoin, WM Roll-forward, and 3-way
dead-branch re-addition) with four deterministic, user-driven recovery flows:

### Scenario 1: Host Computer Lost or Wiped (`Trezor` Intact at Counter N)

1. User installs Trezor Suite on a new computer and signs in to Suite Sync (`H7`).

2. `wardd` pulls encrypted transition rows 0 → N from the Evolu Relay and reconstructs
   `(N, root_N)` (`H2`, `H3`).

3. On connect, Trezor checks `offered_head == stored_head` (`Zero-link` match in `F7.4`).

4. Suite triggers a user-confirmed **`F2.8` full-wallet restore stream** on the Trezor to decrypt
   and re-index display labels locally if needed; migrated `F10` BIP-388 policies on the Trezor
   never stopped working offline.

### Scenario 2: Trezor Lost, Damaged, or Wiped (`Suite / Evolu` Intact at Counter N)

1. User restores BIP-39 seed + passphrase onto a replacement Trezor (`stored_head` unallocated ≡ (0, SHA-256(0x02))).

2. `wardd` streams the `K_auth`-authenticated transition chain N → 0 (`F4.2`).

3. Replacement Trezor verifies every step's `K_auth` HMAC back to `(0, SHA-256(0x02))` and
   persists `(N, root_N)` into its durable head slot (`F7.1`).

4. To repopulate local offline BIP-388 policy approvals (`F1.6`), Suite walks policy leaves via
   `F2.8` / `F2.6` (`stored_head` provenance) so the user confirms pinning them into `APP_WARD`.

### Scenario 3: Unsynced Tail Loss (Host Dies Before Evolu Upload: `M_evolu < N_trezor`)

Suppose Laptop 1 committed transitions M+1..N locally (`Trezor` adopted N), and Laptop 1's disk
died permanently before Evolu uploaded M+1..N to the relay. On Laptop 2, Evolu holds only 0..M:

1. **Detection (`H5.6`):** Trezor reports `stored_head = (N, root_N)`; `wardd` rebuilds highest
   available Evolu state `(M, root_M)` with `M < N` and surfaces `tail_records_missing(M, N)` in
   Suite UI (asking the user to reconnect Laptop 1 first if it still exists).

2. **Without the optional simplified `F8.4`, this is unsupported:** the Trezor stays at N, and
   sync and writes fail until Laptop 1 returns ([accepted MVP gap](gaps.md#3-recovery-availability-and-stranded-devices)).

3. **Manual Local Tail Reset (optional simplified `F8.4`) (not implemented):** If the MVP includes it and Laptop 1 is
   permanently gone, the user initiates **Reset to Last Backed-Up State** in Suite:

   * Trezor verifies the `K_auth` chain from `(M, root_M)` back to genesis `(0, SHA-256(0x02))` to
     prove `(M, root_M)` is authentic wallet history.

   * Trezor displays a held-confirmation warning: *"Cloud backup only reaches counter M; device is
     at N (up to N - M unsynced changes were lost). Reset state to backup M at counter N + 1?"*

   * On hold-approval, Trezor keeps the approval (`F7.1`) and emits a `revert`
     transition `(N, root_N) -> (N + 1, root_M)` (`"WARD MVP STEP v1"` + `K_auth`), resetting
     `has_verified_base = false` on any unoffered local queue items (`F8.3`).

   * `wardd` stores the `revert` row alongside an explicit local anchor annotation `base_state = M`
     (verifying `replay(0..M) == root_M` so `H3` can reconstruct `N + 1` without rows M+1..N),
     and runs a 1-step sync where Trezor adopts `(N + 1, root_M)` by its approval.

   * User manually re-enters any lost tail labels. *(Note: As tracked in [gaps.md](gaps.md#3-recovery-availability-and-stranded-devices),
     a subsequent seed-wipe walk across missing links M+1..N requires the post-MVP bridge walk
     (`target_counter` bound into `TAG_REVERT`) or an Evolu snapshot compaction step.)*

### Scenario 4: Accidental Out-of-Policy Fork (User Violated `1 wardd + 1 Trezor`)

* **Behavior:** `F4.2` / `F7.5` detects `root_evolu != stored_root` at `stored_counter` (or fails to
  land on `stored_head`) and refuses sync with an explicit `history_diverged` error in Suite (`H5.6`),
  keeping the Trezor's local state and offline queue safe.

* **Manual Resolution:** Automated `F8.5` LCA Rejoin and 3-way dead-branch re-add are deferred to
  WARD3. In MVP, the user either reconnects the Trezor to its original host until WARD3 ships
  or performs an explicit manual wallet-metadata re-initialization.

## 6. Forward-Compatibility Invariants (Zero-Migration Path to WARD3)

To guarantee that every Evolu store and Trezor head created in MVP upgrades seamlessly when the
**WARD Manager (`H4`)** and multi-device support launch in WARD3, MVP implementations **MUST**
enforce the following wire and storage rules without shortcuts:

1. **Production cryptography & encodings:** Use final SLIP-21 paths, `u32be` counters, `F2.1` hash
   domains (`0x00`–`0x03`), `AES-256-GCM` leaf/identity domains (`0x04` / `0x05`),
   `"tombstone"` encoding, and `105`-byte `F4.1` `T_body` preimages (not implemented: the code
   uses the length-prefixed transition preimage of [F4.1](implementation/f4-chain-history.md#f41-sign-transitions);
   see [code changes for the MVP](implementation/mvp-code-plan.md)).

2. **Always emit `K_auth` alongside `"WARD MVP STEP v1"` (the code: `"WARD COMMIT v3"` and
   `"WARD STEP v2"`):** Every MVP transition row stored in Evolu
   must include both the `K_auth` HMAC (`"WARD TRANSITION TAG v1" || T_body`) and the `"WARD MVP STEP v1"`
   `Ed25519` signature so WARD3 devices can walk MVP history via `K_auth`.

3. **WARD3 WM Onboarding Rule for Pre-Existing MVP Wallets (`N > 0`) (not implemented: enrolment
   is genesis only, and the WM sends no "unregistered" answer):** When `H4` launches in
   WARD3, existing MVP wallets will be at `stored_counter = N > 0` while the WM returns
   `"WARD WM UNREGISTERED v1"` and `wardd` holds zero historical WM receipts for steps 0 → N.
   WARD3 `F8.5` / `H5.5` MUST support **Initial MVP-to-WM Onboarding**: when `unregistered`, if
   Pass 1 verifies a contiguous genesis-anchored chain 0 → N landing on exact `stored_head`
   via `K_auth` tags (without requiring historical WM receipts for pre-enrollment MVP steps), the
   Trezor prompts the user to confirm onboarding existing wallet history (N changes) to the WARD
   Manager, emits `0 -> 0` enrollment, and re-signs steps 0 → N (or a future WM checkpoint
   enrollment) into the WM.

## Related

* [WARD Architecture](implementation/architecture.md)

* [F8 Batching, reverts, and branch recovery](implementation/f8-rollback-batching.md), [F10 Migration](implementation/f10-migration.md), and [F6 Unified offline queue](implementation/f6-offline-queue.md)

* [WARD Security Gaps](gaps.md)