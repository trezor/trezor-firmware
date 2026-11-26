# WARD firmware implementation plan

The firmware work is split into nine tasks. Each task page describes its subtasks and points at the
related design docs and the existing code on the `ward-draft` branch. The order follows the chart:
the offline cache first, then the trie, entry authentication and confidentiality, chain history,
freshness, and finally rollback and batching. Migration and the service channel follow the
miniscript release.

## Tasks

Days are working days. Start and end dates are computed from the chart, skipping weekends and
2026-12-21 to 2027-01-01.

| Task | Days | Start | End |
| --- | --: | --- | --- |
| **[F1 Offline cache in miniscript](f1-offline-cache.md)** | 16 | 2026-10-23 | 2026-11-13 |
| [F1.1 Implement persistent offline record storage](f1-offline-cache.md#f11-implement-persistent-offline-record-storage) | 4 | 2026-10-23 | 2026-10-28 |
| [F1.2 Implement offline add, update, delete and lookup](f1-offline-cache.md#f12-implement-offline-add-update-delete-and-lookup) | 3 | 2026-10-29 | 2026-11-02 |
| [F1.3 Add listing and storage capacity handling](f1-offline-cache.md#f13-add-listing-and-storage-capacity-handling) | 1 | 2026-11-03 | 2026-11-03 |
| [F1.4 Implement authenticated queue backup export](f1-offline-cache.md#f14-implement-authenticated-queue-backup-export) | 2 | 2026-11-04 | 2026-11-05 |
| [F1.5 Implement backup validation and restore](f1-offline-cache.md#f15-implement-backup-validation-and-restore) | 3 | 2026-11-06 | 2026-11-10 |
| [F1.6 Connect policy registration and offline reuse](f1-offline-cache.md#f16-connect-policy-registration-and-offline-reuse) | 3 | 2026-11-11 | 2026-11-13 |
| **[F4 Merkle trie](f4-merkle-trie.md)** | 29 | 2026-11-16 | 2027-01-07 |
| [F4.1 Implement canonical leaf and branch hashing](f4-merkle-trie.md#f41-implement-canonical-leaf-and-branch-hashing) | 2 | 2026-11-16 | 2026-11-17 |
| [F4.2 Implement membership proof verification](f4-merkle-trie.md#f42-implement-membership-proof-verification) | 3 | 2026-11-18 | 2026-11-20 |
| [F4.3 Implement non-membership proof verification](f4-merkle-trie.md#f43-implement-non-membership-proof-verification) | 4 | 2026-11-23 | 2026-11-26 |
| [F4.4 Implement insert and update root calculation](f4-merkle-trie.md#f44-implement-insert-and-update-root-calculation) | 5 | 2026-11-27 | 2026-12-03 |
| [F4.5 Implement deletion](f4-merkle-trie.md#f45-implement-deletion) | 5 | 2026-12-04 | 2026-12-10 |
| [F4.6 Restore verified leaves into the offline queue](f4-merkle-trie.md#f46-restore-verified-leaves-into-the-offline-queue) | 4 | 2026-12-11 | 2026-12-16 |
| [F4.7 Test manual queue restore validation and interruption](f4-merkle-trie.md#f47-test-manual-queue-restore-validation-and-interruption) | 2 | 2026-12-17 | 2026-12-18 |
| [F4.8 Listing of all or filtered entries](f4-merkle-trie.md#f48-listing-of-all-or-filtered-entries) | 2 | 2027-01-04 | 2027-01-05 |
| **[F2 Authenticated entries](f2-authenticated-entries.md)** | 9 | 2027-01-08 | 2027-01-20 |
| [F2.1 Implement record identities and derive entry keys](f2-authenticated-entries.md#f21-implement-record-identities-and-derive-entry-keys) | 2 | 2027-01-08 | 2027-01-11 |
| [F2.2 Implement identity and content authentication](f2-authenticated-entries.md#f22-implement-identity-and-content-authentication) | 4 | 2027-01-12 | 2027-01-15 |
| [F2.3 Add authenticated record messages and test vectors](f2-authenticated-entries.md#f23-add-authenticated-record-messages-and-test-vectors) | 3 | 2027-01-18 | 2027-01-20 |
| **[F3 Confidential entries](f3-confidential-entries.md)** | 10 | 2027-01-21 | 2027-02-03 |
| [F3.1 Derive offline cache encryption keys](f3-confidential-entries.md#f31-derive-offline-cache-encryption-keys) | 2 | 2027-01-21 | 2027-01-22 |
| [F3.2 Encrypt and decrypt offline cache entries](f3-confidential-entries.md#f32-encrypt-and-decrypt-offline-cache-entries) | 3 | 2027-01-25 | 2027-01-27 |
| [F3.3 Release application keys on demand](f3-confidential-entries.md#f33-release-application-keys-on-demand) | 3 | 2027-01-28 | 2027-02-01 |
| [F3.4 Test encrypted cache persistence and restore](f3-confidential-entries.md#f34-test-encrypted-cache-persistence-and-restore) | 2 | 2027-02-02 | 2027-02-03 |
| **[F5 Chain history verification](f5-chain-history.md)** | 13 | 2027-02-04 | 2027-02-22 |
| [F5.1 Implement authenticated transition records](f5-chain-history.md#f51-implement-authenticated-transition-records) | 2 | 2027-02-04 | 2027-02-05 |
| [F5.2 Implement complete chain verification and adoption](f5-chain-history.md#f52-implement-complete-chain-verification-and-adoption) | 4 | 2027-02-08 | 2027-02-11 |
| [F5.3 Add bounded history transfer and interruption handling](f5-chain-history.md#f53-add-bounded-history-transfer-and-interruption-handling) | 4 | 2027-02-12 | 2027-02-17 |
| [F5.4 Offline sync corner cases](f5-chain-history.md#f54-offline-sync-corner-cases) | 6 | 2027-02-18 | 2027-02-25 |
| [F5.5 Test missing, reordered and forged transitions](f5-chain-history.md#f55-test-missing-reordered-and-forged-transitions) | 3 | 2027-02-26 | 2027-03-02 |
| **[F6 Firmware freshness and latest counter](f6-freshness.md)** | 19 | 2027-02-23 | 2027-03-19 |
| [F6.1 Implement durable per-wallet trusted heads](f6-freshness.md#f61-implement-durable-per-wallet-trusted-heads) | 4 | 2027-02-23 | 2027-02-26 |
| [F6.2 Implement nonce-bound WM attestation verification](f6-freshness.md#f62-implement-nonce-bound-wm-attestation-verification) | 3 | 2027-03-01 | 2027-03-03 |
| [F6.3 Sign wallet-authorized transitions for the WM](f6-freshness.md#f63-sign-wallet-authorized-transitions-for-the-wm) | 2 | 2027-03-04 | 2027-03-05 |
| [F6.4 Implement synchronized head reconciliation](f6-freshness.md#f64-implement-synchronized-head-reconciliation) | 3 | 2027-03-08 | 2027-03-10 |
| [F6.5 Reject stale counters, roots and attestations](f6-freshness.md#f65-reject-stale-counters-roots-and-attestations) | 2 | 2027-03-11 | 2027-03-12 |
| [F6.6 Verify atomic updates and power-loss recovery](f6-freshness.md#f66-verify-atomic-updates-and-power-loss-recovery) | 5 | 2027-03-15 | 2027-03-19 |
| **[F7 Rollback and batching](f7-rollback-batching.md)** | 28 | 2027-03-22 | 2027-04-28 |
| [F7.1 Implement persistent pending edit management](f7-rollback-batching.md#f71-implement-persistent-pending-edit-management) | 3 | 2027-03-22 | 2027-03-24 |
| [F7.2 Prepare and validate batch transitions](f7-rollback-batching.md#f72-prepare-and-validate-batch-transitions) | 5 | 2027-03-25 | 2027-03-31 |
| [F7.3 Implement batch confirmation and cancellation](f7-rollback-batching.md#f73-implement-batch-confirmation-and-cancellation) | 3 | 2027-04-01 | 2027-04-05 |
| [F7.4 Authorize reverts with monotonic counters](f7-rollback-batching.md#f74-authorize-reverts-with-monotonic-counters) | 3 | 2027-04-06 | 2027-04-08 |
| [F7.5 Implement fork and missing-history recovery](f7-rollback-batching.md#f75-implement-fork-and-missing-history-recovery) | 5 | 2027-04-09 | 2027-04-15 |
| [F7.6 Protect recovery against authorization replay](f7-rollback-batching.md#f76-protect-recovery-against-authorization-replay) | 4 | 2027-04-16 | 2027-04-21 |
| [F7.7 Test interrupted batches, reverts and recovery](f7-rollback-batching.md#f77-test-interrupted-batches-reverts-and-recovery) | 5 | 2027-04-22 | 2027-04-28 |
| **[F8 Migration from the miniscript store](f8-migration.md)** | 7 | 2027-05-18 | 2027-05-26 |
| **[F9 Service channel](f9-service-channel.md)** | 28 | 2027-05-25 | 2027-07-01 |

## Miniscript milestones

| Milestone | Date |
| --- | --- |
| Rust client THP host communication | 2026-12-08 |
| v0 policy store | 2027-01-20 |
| v1 host integration | 2027-02-17 |
| v2 WARD policy backup | 2027-03-17 |
| v3 release | 2027-05-17 |

## Inconsistencies in the plan

- **F4:** the subtasks add up to 27 days against the task's 29. They end on 2027-01-05, two working
  days before F2 starts.
- **F5:** the subtasks add up to 19 days against the task's 13. F6 starts after the F5 bar, so F5.4
  and F5.5 overlap F6.1 and F6.2 until 2027-03-02.
- **F8 and F9:** F8 runs to 2027-05-26 while F9 starts on 2027-05-25.
- **Open items:** F4.6 is marked as undecided, F5.4 has no description yet, and F8 and F9 have no
  subtasks.

## Chart

```mermaid
gantt
    title WARD firmware implementation
    dateFormat YYYY-MM-DD
    axisFormat %b %Y
    excludes weekends, 2026-12-21, 2026-12-22, 2026-12-23, 2026-12-24, 2026-12-25, 2026-12-28, 2026-12-29, 2026-12-30, 2026-12-31, 2027-01-01
    todayMarker off

    section Firmware
    F1 Offline cache in miniscript                                   :f1, 2026-10-23, 16d
    %% F1.1: Store offline policy records durably so they remain available after device restart.
    F1.1 Implement persistent offline record storage                 :f1_1, 2026-10-23, 4d
    %% F1.2: Add device operations to create, change, remove and retrieve offline records.
    F1.2 Implement offline add update delete and lookup              :f1_2, after f1_1, 3d
    %% F1.3: Return stored record summaries and report when storage cannot accept more data.
    F1.3 Add listing and storage capacity handling                   :f1_3, after f1_2, 1d
    %% F1.4: Export queued records with authentication data so backups can be checked before restoration.
    F1.4 Implement authenticated queue backup export                 :f1_4, after f1_3, 2d
    %% F1.5: Validate backup authenticity and contents before restoring records to device storage.
    F1.5 Implement backup validation and restore                     :f1_5, after f1_4, 3d
    %% F1.6: Use locally stored policy approvals during registration and later offline wallet operations.
    F1.6 Connect policy registration and offline reuse               :f1_6, after f1_5, 3d
    %%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%
    %%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%
    F4 Merkle trie                                                   :f4, after f1, 29d
    %% F4.1: Calculate deterministic leaf and branch hashes with matching host and device representations.
    F4.1 Implement canonical leaf and branch hashing                 :f4_1, after f1, 2d
    %% F4.2: Check membership proofs against the trusted root before accepting a record as present.
    F4.2 Implement membership proof verification                     :f4_2, after f4_1, 3d
    %% F4.3: Check absence proofs against the trusted root before accepting a record as missing.
    F4.3 Implement non-membership proof verification                 :f4_3, after f4_2, 4d
    %% F4.4: Calculate the next trie root for authenticated insertions and updates without storing the complete trie.
    F4.4 Implement insert and update root calculation                :f4_4, after f4_3, 5d
    %% F4.5: Calculate roots after deletion, including branch collapse and empty-trie handling.
    F4.5 Implement deletion                                          :f4_5, after f4_4, 5d
    %% F4.6: Verify the leaf proof against the trusted root, decrypt and authenticate its contents, and require device authorization before inserting it into the offline queue.
    F4.6 Restore verified leaves into the offline queue ?            :f4_6, after f4_5, 4d
    %% F4.7: Reject invalid proofs, tampered leaves and unauthorized restores; test queue capacity, duplicates and interruption without partial insertion.
    F4.7 Test manual queue restore validation and interruption       :f4_7, after f4_6, 2d
    %% F4.8: Implement listing
    F4.8 Listing of all/filtered entries                             :f4_8, after f4_7, 2d
    %%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%
    %%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%
    F2 Authenticated entries                                         :f2, after f4, 9d
    %% F2.1: Derive wallet-scoped record identifiers and keys so records remain isolated between wallets.
    F2.1 Implement record identities and derive entry keys           :f2_1, after f4, 2d
    %% F2.2: Authenticate record identity and contents, rejecting modified records or records from another wallet.
    F2.2 Implement identity and content authentication               :f2_2, after f2_1, 4d
    %% F2.3: Carry authenticated records through the protocol and add shared vectors for encoding and authentication.
    F2.3 Add authenticated record messages and test vectors          :f2_3, after f2_2, 3d
    %%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%
    %%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%
    F3 Confidential entries                                          :f3, after f2, 10d
    %% F3.1: Derive separate wallet-scoped application keys for cache encryption while keeping the wallet root key on the device.
    F3.1 Derive offline cache encryption keys                        :f3_1, after f2, 2d
    %% F3.2: Use authenticated encryption with fresh nonces for stored entries and reject modified ciphertext before returning plaintext.
    F3.2 Encrypt and decrypt offline cache entries                   :f3_2, after f3_1, 3d
    %% F3.3: Release only the requested application’s encryption key after device authorization, without exposing keys for other applications or the wallet root key.
    F3.3 Release application keys on demand                          :f3_3, after f3_2, 3d
    %% F3.4: Verify encrypted cache persistence and restore, authorized key release, and rejection of unauthorized or cross-application key requests.
    F3.4 Test encrypted cache persistence and restore                :f3_4, after f3_3, 2d
    %%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%
    %%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%
    F5 Chain history verification                                    :f5, after f3, 13d
    %% F5.1: Encode and authenticate transitions linking the previous trusted state to the next state.
    F5.1 Implement authenticated transition records                  :f5_1, after f3, 2d
    %% F5.2: Verify every transition from the trusted anchor before adopting the proposed head.
    F5.2 Implement complete chain verification and adoption          :f5_2, after f5_1, 4d
    %% F5.3: Transfer history in bounded chunks and resume safely after interrupted device sessions.
    F5.3 Add bounded history transfer and interruption handling      :f5_3, after f5_2, 4d
    %% F5.4: Offline synch corner cases
    F5.4 Offline synch corner                                        :f5_4, after f5_3, 6d
    %% F5.5: Exercise incomplete, reordered and forged history and verify that trusted state remains unchanged.
    F5.5 Test missing reordered and forged transitions               :f5_5, after f5_4, 3d
    %%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%
    %%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%
    F6 Firmware freshness and latest_counter                         :f6, after f5, 19d
    %% F6.1: Persist each wallet’s trusted root and counter across device restarts.
    F6.1 Implement durable per-wallet trusted heads                  :f6_1, after f5, 4d
    %% F6.2: Validate WM signatures and bind returned heads to the device’s fresh challenge.
    F6.2 Implement nonce-bound WM attestation verification           :f6_2, after f6_1, 3d
    %% F6.3: Sign proposed state transitions so WM can verify the wallet’s authorization.
    F6.3 Sign wallet-authorized transitions for WM                   :f6_3, after f6_2, 2d
    %% F6.4: Reconcile local trusted state with the verified WM head before synchronized operations.
    F6.4 Implement synchronized head reconciliation                  :f6_4, after f6_3, 3d
    %% F6.5: Reject outdated state and reused attestations without changing the trusted wallet head.
    F6.5 Reject stale counters roots and attestations                :f6_5, after f6_4, 2d
    %% F6.6: Interrupt state writes and restart the device to verify root and counter consistency.
    F6.6 Verify atomic updates and power-loss recovery               :f6_6, after f6_5, 5d
    %%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%
    %%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%
    F7 Rollback and batching                                         :f7, after f6, 28d
    %% F7.1: Store pending edits separately from committed state and retain them across restarts.
    F7.1 Implement persistent pending edit management                :f7_1, after f6, 3d
    %% F7.2: Group edits into a batch and validate its resulting state before requesting authorization.
    F7.2 Prepare and validate batch transitions                      :f7_2, after f7_1, 5d
    %% F7.3: Confirm or cancel prepared batches while preserving the appropriate committed and pending state.
    F7.3 Implement batch confirmation and cancellation               :f7_3, after f7_2, 3d
    %% F7.4: Restore an earlier authorized state through a new transition with an increasing counter.
    F7.4 Authorize reverts with monotonic counters                   :f7_4, after f7_3, 3d
    %% F7.5: Recover from divergent or unavailable history while preserving the device’s trusted anchor.
    F7.5 Implement fork and missing-history recovery                 :f7_5, after f7_4, 5d
    %% F7.6: Bind recovery authorization to the intended state and reject reused authorization.
    F7.6 Protect recovery against authorization replay               :f7_6, after f7_5, 4d
    %% F7.7: Exercise interruption and restart during batches, reverts and recovery and check retained state.
    F7.7 Test interrupted batches reverts and recovery               :f7_7, after f7_6, 5d
    F8 Migration from miniscript store                               :f8, 2027-05-18, 7d
    F9 Service channel                                               :f9, 2027-05-25, 28d

    section Miniscript source targets
    Rust client THP host communication                               :milestone, ms1, 2026-12-08, 0d
    v0 policy store                                                  :milestone, ms2, 2027-01-20, 0d
    v1 host integration                                              :milestone, ms3, 2027-02-17, 0d
    v2 WARD policy backup                                            :milestone, ms4, 2027-03-17, 0d
    v3 release                                                       :milestone, ms5, 2027-05-17, 0d
```
