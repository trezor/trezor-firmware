# WARD Manager

The WARD Manager (WM) is the service that orders a wallet's changes and vouches that a head is
current. It keeps one register per wallet: the current head and the step that reached it. It holds
no entries, no history and no wallet keys. It checks that each change was authorized by the wallet
and that it starts at the head it holds, and it signs attestations of that head for devices.

The manager is an authority on **freshness and ordering only**. It signs roots in the clear and
could name one the wallet never held; a Trezor turns an attestation into a statement about state
by walking the wallet's own authenticated transitions back to the head it stored. 


## Architecture

```mermaid
flowchart LR
    subgraph Device["Trezor"]
        Trezor["Firmware<br/>K_sig, K_auth, WM_pub"]
    end

    subgraph Host["Trezor Suite"]
        wardd["wardd"]
    end

    subgraph SuiteSync["Suite Sync cloud"]
        WM["WARD Manager"]
        DB[("PostgreSQL<br/>primary + synchronous standby")]
        KMS["KMS / HSM<br/>Manager's Ed25519 key"]
        Relay[("Evolu relay")]
        QM["Quota Manager"]
    end

    Trezor <-->|"wallet channel"| wardd
    wardd -->|"HTTPS: challenge, enrol, open,<br/>attest, advance"| WM
    WM -->|"register, challenge, session"| DB
    QM -->|"limits, challenges, devices, owners"| DB
    WM -->|"sign"| KMS
    wardd <-->|"encrypted records,<br/>signed receipts"| Relay
    QM -.->|"admits funded owner"| Relay
```

| Component | Role |
| --- | --- |
| **Trezor** | Holds the wallet keys. Signs session proofs and advances with `K_sig` (Ed25519, public key = `ward_id`); authenticates transitions for other devices with `K_auth` (HMAC). Verifies every attestation against the manager's public key (`WM_pub`), compiled into the firmware. |
| **`wardd`** | The only manager client. Relays challenges, proofs and authorizations between the device and the manager, stores each signed receipt in Evolu, and feeds receipts back for recovery. |
| **WARD Manager** | Stateless HTTP service: verifies wallet signatures, checks predecessors under a row lock, commits, then signs. Runs beside the Quota Manager in Suite Sync, sharing ingress, metrics and operations. |
| **PostgreSQL** | The registers, challenges and sessions. Commits replicate synchronously to a standby before anything is signed. One instance, shared with the Quota Manager, which keeps its limits, challenges, devices and owners there. |
| **KMS / HSM** | Holds the manager's Ed25519 private key; the manager never sees it. Every attestation and receipt is signed there. |
| **Evolu relay, Quota Manager** | Hold `wardd`'s encrypted records and the receipts it keeps; the manager stores no receipts itself. |

## State

| State | Fields | Lifecycle |
| --- | --- | --- |
| **Register** (key `ward_id`) | `pred = (counter, root)`, `head = (counter, root)` | Created at enrollment as `(0, R) -> (0, R)`; replaced on every accepted advance. Counters only rise within one deployment generation. |
| **Challenge** (key `ward_id`) | 32 random bytes, generation | Single use: consumed by the session it opens, then replaced. |
| **Session** (key `ward_id`) | the device's 32-byte round nonce, generation, closed-by-revert flag | One per wallet. Replaced when a device opens a new one; ended by a revert (not implemented in the reference WM: the device ends its own session); dropped by a restore. |
| **Deployment generation** | monotonic `u64` | Raised on every restore from backup; challenges and sessions of an older generation are void. |

Roots are 32-byte digests; the empty tree is stored as `SHA-256(0x02)`, never as null. Counters are
`u32` big-endian and timestamps `u64` big-endian Unix seconds. The register holds **no time**: the
manager dates each signature by its clock when it signs.

## Keys and signatures

| Signer | Key | What | Preimage |
| --- | --- | --- | --- |
| Wallet | `K_sig` | Session proof | `"WARD SESSION OPEN v1" ‖ ward_id ‖ challenge ‖ nonce` |
| Wallet | `K_sig` | Enrollment (head init) | `step("WARD WM INIT v4", 0, R, 0, R)`, no session nonce |
| Wallet | `K_sig` | Advance, commit | `step("WARD WM COMMIT v5", from, to) ‖ session_nonce` |
| Wallet | `K_sig` | Advance, revert | `step("WARD WM REVERT v5", from, to) ‖ session_nonce` |
| Manager | KMS key | Attestation and receipt | `"WARD ATTEST v1" ‖ 0x07 ‖ nonce ‖ ward_id ‖ u32(from_counter) ‖ from_root ‖ u32(to_counter) ‖ to_root ‖ u64(timestamp)` |

`step(tag, from, to)` is `len8(tag) ‖ tag ‖ ward_id ‖ u32(from_counter) ‖ from_root ‖ u32(to_counter)
‖ to_root`. A wallet signature verifies against `ward_id` alone, which is the Ed25519 public key.
The manager never sees `K_auth` or the wallet's `auth_commit` tags: those are for devices.

An **attestation** signs the step that reached the head, bound to the nonce of the request. A
**receipt** (acceptance) is the attestation signed when an advance is accepted, bound to the
session nonce the advance was authorized under; its timestamp is the acceptance time. `wardd`
keeps receipts, and recovery replays them to a device.

## KMS dependency

The manager's signing key exists only in the KMS. 

```mermaid
sequenceDiagram
    participant H as wardd
    participant W as WARD Manager
    participant D as PostgreSQL
    participant K as KMS
    H->>W: advance (or open, attest)
    W->>D: lock register, verify, update
    D-->>W: committed on primary and standby
    W->>K: sign attestation preimage
    K-->>W: Ed25519 signature
    W-->>H: signed attestation or receipt
```

- **Commit before signing.** A state change is committed, including the synchronous standby,
  before the KMS is asked to sign. A signature never describes a head the database could lose.
- **Sign only what was read under the lock.** Every field of a preimage comes from the
  transaction that checked it.
- **Fail closed.** If the KMS is unreachable or refuses, the request fails with a server error
  (`wardd` reports `wm_unavailable`); the committed change stays and the next attestation signs it.

- **Rotation.** Firmware and `wardd` carry the current and the next public key, so a key can be
  rotated without a firmware update. 
- **Load.** Every open, attest and advance costs one KMS signature; rate limits per IP and per
  `ward_id`.

## HTTP API

All routes are versioned under `/v1`. `{ward}` is the hex `ward_id`. Bodies are JSON; byte fields
are hex. Every request that changes or reveals an entry is authenticated by a
wallet signature.

| Route | Request | Response |
| --- | --- | --- |
| `GET /v1/info` | — | `{pubkey}`: the manager's public key |
| `GET /v1/wards/{ward}/challenge` | — | `{challenge}`: 32 bytes, single use |
| `POST /v1/wards/{ward}/enrol` | `{root, headInitSig}` | `{}` |
| `POST /v1/wards/{ward}/open` | `{nonce, proof}` | attestation of the head, bound to `nonce` |
| `POST /v1/wards/{ward}/attest` | `{nonce}`; production adds the wallet's read signature (not implemented) | attestation of the head, bound to `nonce` |
| `POST /v1/wards/{ward}/advance` | `{fromCounter, fromRoot, toCounter, toRoot, wmSig, session?}` | `{revert, acceptance}`: the receipt |

An attestation is `{fromCounter, fromRoot, toCounter, toRoot, timestamp, signature}`; a receipt
adds the `nonce` it is bound to.

| Status | Meaning | `wardd` reports |
| --- | --- | --- |
| `409 {error: "conflict", headCounter}` | The advance does not start at the manager's head. | `wm_conflict`: sync, then send the write again with its retry token, or flush again |
| other `4xx {error}` | Refused: bad signature, no session, ended session, step out of bounds, not enrolled. | the refusal |
| `5xx`, timeout, unreachable | The manager cannot answer, including when the KMS cannot sign. | `wm_unavailable` |

## Workflows

### Enrollment

A wallet's first sync with a manager that does not know it. The device authorizes its starting
state as a self-step `(0, R) -> (0, R)` under `"WARD WM INIT v4"`. The manager creates the register
if none exists, does nothing if the wallet is already at counter 0, and refuses if the register is
above 0. The device signs it only at counter 0, and `wardd` refuses to enrol a device above it: a
surviving device cannot use enrollment to replace a lost register.

### Opening a session (sync)

Every sync opens a write session bound to a nonce the device picks.

```mermaid
sequenceDiagram
    participant T as Trezor
    participant H as wardd
    participant W as WARD Manager
    H->>W: GET challenge
    W-->>H: challenge
    H->>T: WardSync with the challenge
    T-->>H: round nonce and session proof
    H->>W: POST open (nonce, proof)
    Note over W: verify proof under ward_id,<br/> consume challenge, replace session
    W-->>H: attestation of the head, bound to the nonce
    H->>T: WardVerifyChain carrying the attestation
    loop until the walk reaches its stored head
        T->>H: WardChainRequest: the link ending here
        H-->>T: WardChainLinkAck
    end
    T-->>H: WardAdoptAck: the head adopted
```

The manager verifies the proof, consumes the challenge and replaces the wallet's previous session
in one transaction. The attestation it returns names the step that reached its head; the device
accepts it only under the nonce of its own round, so attestations cannot be stockpiled.

### Freshness check

`attest` signs the current head under a nonce without touching the active write session. A device
or `wardd` uses it to show that a read is current. It needs no challenge, and the response proves
nothing about writes. In production the request would carry a wallet signature over the nonce, so
only the wallet can query its register (not implemented).

### Write (advance)

After the user approves a change at head M, the device authorizes M -> N (N - M from 1 to 8 for a
batch) under the session nonce. `wardd` stores the sealed change, then submits the advance.

```mermaid
sequenceDiagram
    participant T as Trezor at M
    participant H as wardd
    participant W as WARD Manager at M
    T->>H: sealed change, auth_commit, wm_sig for M -> N
    H->>H: store the change in Evolu
    H->>W: POST advance (M -> N, wm_sig)
    Note over W: session current, signature under the session nonce, predecessor is M, 1 to 8 steps
    W-->>H: receipt for M -> N
    H->>H: keep the receipt in Evolu
    Note over T,W: next sync
    H->>T: WardVerifyChain carrying the attestation of N
    T->>H: WardChainRequest: the link ending at N
    H-->>T: WardChainLinkAck: M -> N
    T-->>H: WardAdoptAck: N adopted
```

The manager checks, in order: the session belongs to the current generation and is not closed by a
revert (not implemented in the reference WM); the signature verifies under the session nonce; the step starts at its head (counter and
root); the counter rises by 1 to 8. It then commits, signs and returns the receipt. A delayed
advance still lands if its session and predecessor are current, even after the device
disconnected.

**Lost reply.** If the advance landed and the reply was lost, a retry of the same step finds the
register already at its successor. The production manager answers it with a fresh receipt instead
of a conflict ([H4.6](implementation/h4-ward-manager-service.md)); the device also learns on its
next sync whether its step landed.

### Competing writers

Two devices that both authorized a step from M race. The first advance moves the register; the
second finds its predecessor gone and gets `409 conflict`. Its device syncs to the winning head and
offers its queued change again, now on top of it ([ward_transitions.md](ward_transitions.md#competing-writers)).

### Revert

A revert restores an earlier attested state as a new step `(N, root_N) -> (N + 1, root_M)` under
`"WARD WM REVERT v5"`, exactly one counter. The manager accepts it like a commit; marking the
session closed is not implemented in the reference WM. The device ends its round and forgets the
session's head, so the same attestation cannot back a second revert, and the next sync in the same
session adopts the revert ([ward_roll_forward.md](ward_roll_forward.md#reverting-to-an-attested-state)).

### Catching up a second Trezor

If a second Trezor remembers head M and the manager attests a newer head N, so M < N, the host
supplies the intervening wallet-authorized steps. The device walks back from N until it reaches the
exact counter **and root** it stored at M. A different root at M means the histories diverged.
Switching branches requires a [rejoin](ward_roll_forward.md#reverting-and-rejoining).

When the manager is unreachable, the host can instead offer a head with a cached attestation.
The device shows the date signed by the manager and verifies the same chain back to its own head. By default this gives the device a read position
for the session. Its stored head stays at M for the next live sync. See the
[offline persistence option](threat_model.md#what-a-verified-read-means).

### Restore from backup (roll-forward)

Restoring the database puts registers back to an older head and raises the deployment generation,
which voids every challenge and session. A device ahead of its wallet's restored register (M < N)
detects it on sync. `wardd` offers the steps M -> N with the receipts it kept; the device checks
each step's `auth_commit` and receipt, the user approves, and the device signs each step again for
the current session. They reach the manager as ordinary advances
([ward_roll_forward.md](ward_roll_forward.md)). A wallet that the backup predates is not enrolled,
and enrolment is genesis only: only a device of that wallet still at counter 0 can enrol it again,
after which the others roll forward from 0.

### Manager unavailable

`wardd` reports `wm_unavailable`, and nothing is written: writes need a session. Devices keep
reading at the head they adopted, under the "Manager-signed date" warning, and may catch up to a
head with a cached attestation for the session. Queued changes wait on the device.

## Failure modes

| Failure | Effect | Recovery |
| --- | --- | --- |
| Lost advance reply | The step landed; `wardd` has no receipt. | Retry for a fresh receipt; the next sync adopts. |
| Stale session | `4xx`: the session has ended. | Sync, then write again. |
| Competing writer | `409 conflict`. | Sync to the winner, flush again. |
| Database restored | Registers behind devices; sessions void. | Roll-forward with kept receipts. |
| Wallet lost from the database | Not enrolled. | A device at counter 0 enrols at genesis; the others roll forward. |
| KMS down | `5xx`, `wm_unavailable`; committed changes stay. | Next attestation signs the head. |
| Records lost before replication | Hosts cannot serve the manager's head. | [Attested revert](ward_roll_forward.md#reverting-to-an-attested-state); see [stranded devices](gaps.md#3-recovery-availability-and-stranded-devices). |



## Related

- [Transitions and sessions](ward_transitions.md), [Recovering manager history](ward_roll_forward.md)
- [H4 WARD Manager service](implementation/h4-ward-manager-service.md),
  [F7 Freshness](implementation/f7-freshness.md), [Threat model](threat_model.md),
  [Security gaps](gaps.md)
