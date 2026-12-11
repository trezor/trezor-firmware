# WARD Security Gaps and Residual Limitations

Complementing the [threat model](threat_model.md#accepted-security-limitations), this document
tracks resolved architectural hazards alongside accepted MVP limitations and planned post-MVP
mitigations.

## 1. Access, IPC, and On-Device Display

- **Local `wardd` socket access (MVP boundary):** Inside Trezor Suite, Connect invokes `wardd`
  in-process, while `wardd` exposes a unix domain socket for external HWI-based wallets via the
  [WARD adapter](implementation/h1-wardd-host-adapter.md). The socket sits in a directory only
  the user can enter (a named pipe on Windows), so web pages and other users cannot reach it. A
  process of the same user that holds the pairing token and a known `ward_id` could still query
  encrypted Evolu metadata or initiate unapproved sync attempts, though every plaintext
  disclosure, key release, revert, and write remains gated by the Trezor screen and active device
  session.
- **On-device disclosure without host authentication (Accepted):** Standalone address display can
  request a label outside the WARD application role, and on transports lacking cryptographic host
  identity any connected application can make the device display a stored entry, or a queue
  conflict prompt (`F8.3`) with an existing value, on the Trezor screen. The value stays on the
  device's screen and never reaches the host.
- **Confidentiality at rest vs. in motion (Accepted):** Because hosts relay lookup requests to
  `wardd`, an observing host can correlate a requested identifier with its `entry_key` access
  pattern. WARD guarantees entry confidentiality **at rest** in Evolu/relays, not oblivious access
  in motion. Each application's values are sealed under its own `K_data(app)`, so another
  application's value does not open; application-filtered listings (`F2.8`) also skip
  stripped/invalid `sealed_identity` leaves.

## 2. Publication, Queue Conflict, and Crash Consistency

- **Unverified `K_auth` on WM (`Chain evidence` — Accepted):** The WM verifies `ward_id`'s
  `Ed25519` signature (`H4.4`) and cannot verify seed-private `K_auth` HMAC tags. Faulty firmware
  emitting a valid `Ed25519` signature alongside a corrupted `K_auth` tag could advance the WM to a
  step other Trezors refuse to walk.
- **Deletion & revert conflict masking — planned in `F2.5`, `F4.2`, `F8.3` (not implemented: a
  delete removes the leaf, and adoption does not reset queued edits):**
  - *Deletions:* Stage 1 deletions write `"tombstone"` leaves (`F2.5`) preserving `C_leaf: u32be`
    (only explicit Stage 2 tombstone purges remove trie nodes).
  - *Reverts:* Adopting across any revert (with `to_root != prior_stored_root` or `revert_count > 0`)
    or rejoin resets `has_verified_base = false` on unoffered queued edits (`F4.2`, `F8.3`), forcing
    value-level conflict checks even when `C_leaf` moved backwards. The gap and the two ways to
    close it: [a revert hides a queued conflict](use-cases/issues/revert_hides_a_queued_conflict.md).
  - *Revert banner:* `F4.2` shows `"Changes were discarded by R revert(s) since this device last
    synced. This is now the wallet's state."` whenever an adoption or a rejoin crosses reverts the
    user did not approve on this device in this session; R counts those reverts, not the changes
    they discarded. A revert approved here, in an earlier session, still counts.
- **Settle-then-save power-cut window — planned in `F7.6` (not implemented):** Two-phase
  `adoption_intent` persisted inside the wallet's head slot would replay interrupted claim
  settlements idempotently on next boot/sync before opening a new round. Today claims settle, then
  the head is saved.
- **Asynchronous Evolu replication & interrupted rows (Accepted MVP Gap, `H5`):** Because Evolu
  replicates asynchronously and auto-resubmitting interrupted steps without a fresh device sync is
  not viable in MVP, a writer host going offline between `WM advance` and relay sync leaves other
  hosts behind until the writer reconnects or the user executes an attested revert (`F8.4`).
  Server-side relay/WM coordination is noted for future exploration.

## 3. Recovery, Availability, and Stranded Devices

- **Missing payload data & receipt dates (Accepted):** Roll-forward (`F8.5`) re-authorizes steps
  from transition headers/receipts even if Evolu leaf ciphertexts were lost, and re-signed receipts
  carry the WM's latest confirmation timestamp (`H4.6`).
- **Stranded secondary devices across lost Evolu records (accepted for the MVP):**
  - **Approving device — SOLVED (`F7.4`, `F8.4`):** A device at M = 8 facing live WM head
    `N_wm = 10` with missing Evolu links 9..10 enters `ROUND_ATTESTED`, authorizes WM
    step 10 → 11 carrying `root_8` (transitioning wallet state 8 → 11) in the same round, keeps
    that approval in the session cache, and adopts `(11, root_8)` in the next sync of the same
    session by the one verified link into it. `wardd` (`H5`) refuses a sync to a head it cannot
    build before asking the device to adopt (`internal: this replica does not hold the link into
    the WM head`) rather than sending a doomed adoption.
  - **Secondary devices — Accepted MVP Gap (bridge walk & `Force-Rejoin` Post-MVP):** Because the
    MVP `T_body` wire format records `from_head = (10, root_10) -> to_head = (11, root_8)` (Δ = 1
    on WM), **other Trezors** of the wallet (at ≤ 8, or on the discarded 9..10 branch, or on a
    lost pre-rejoin local branch) do not hold Trezor A's approval and still hit missing
    Evolu links 9..10 when walking backwards from 11.
  - **Planned Post-MVP Fixes:** (1) **Bridge walk (`F4.1`):** Bind `target_counter: M`
    into `TAG_REVERT` so secondary devices at ≤ M step directly `(11, root_8) → (8, root_8)`
    verified by M's cached WM receipt + `K_auth` link; (2) **Consent-based Force-Rejoin (`F8.5`):**
    Allow devices stranded *above* M (9..10) or on lost local branches to adopt a live-attested,
    genesis-verified WM head after held confirmation.

- **Lost unsynced tail in the MVP (Accepted MVP Gap, `F8.4`):** The MVP implements no reverts:
  `F8.4` belongs to WARD3, and its simplified manual tail reset is optional in the MVP and left out
  by default. If the host dies before Evolu uploaded transitions M+1..N that the Trezor already
  adopted (`M_evolu < N_trezor`), the Trezor's head stays at N while every other host can rebuild
  only M. Syncs and writes fail until the original host returns; the entries of the lost tail are
  gone either way. The optional simplified `F8.4` (MVP Scenario 3) closes it with a held, local
  reset to M at counter N + 1; otherwise it stays open until WARD3.

## 4. Emulator Tooling

- **UDP service-channel port bound:** Closed. The service channel and its extra emulator port
  were removed, and `emu.py` refuses a base port whose block would pass 65535.

## 5. WARD Manager Service

- **Suite Sync's WARD Manager does not match the protocol (`H4`):** `trezor-suite-sync`
  (`src/wardManager`, at `495c02b`) serves `POST /ward/attest` and `POST /ward/commit`, while `wardd`
  and the [specification](ward_manager.md#http-api) use `/v1/wards/{ward}/challenge`, `enrol`,
  `open`, `attest` and `advance`. Its protocol predates the current firmware: it keeps a counter
  and a root MAC per wallet (`ward_state`), signs attestation version 1 over them and
  `"WARD FINAL v1"` candidates, and has no challenges, sessions or predecessor step, so the
  firmware (attestation version 7) rejects its signatures. It signs with an Ed25519 seed from
  `WARD_MANAGER_SIGNING_SEED`, which defaults to the debug seed; there is no KMS. Until it is
  rebuilt on the specification, `wardd` works only with the development manager (`wmCli`).
