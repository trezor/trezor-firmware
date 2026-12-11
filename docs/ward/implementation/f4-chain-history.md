# F4 Chain History Verification

## Summary

Every change to a wallet's WARD data moves its head `(counter, root)` from one state to the next.
Each move is a **transition record** that only a device holding the seed can authorize. The host
keeps every record in an append-only store. F4 defines the record format and the firmware verifier
that walks these records backwards, in constant memory, from a candidate head to the device's own
stored head. The device adopts the candidate only when that walk proves the head descends strictly
through wallet-authorized transitions; otherwise nothing changes.

The MVP has one device per wallet, so this walk alone decides and no WARD Manager (WM) is needed.
Post-MVP, with several devices, the WM orders their writes and attests the current head
([F7](f7-freshness.md)); the walk stays the same.

## How a transition is stored

### What a transition is

A transition moves a wallet from `from_head = (from_counter, from_root)` to
`to_head = (to_counter, to_root)`, where `root` is the WARD Merkle trie root ([F2](f2-merkle-trie.md))
and the counter is an unsigned 32-bit big-endian integer (`u32be`). There are two kinds
([counter rules](../ward_transitions.md#why-commits-count-changes-and-reverts-count-one)):

- **`commit`** applies a change to one leaf (or to more, up to 8, in future batch updates) and
  advances the counter by the number of changed leaves.
- **`revert`** restores an earlier verified root `root_M` and advances the counter by exactly
  **one** from the current head `N`. The resulting head is `(N + 1, root_M)`.

> **Note:** Reverts may come after the MVP. The MVP can ship with commits only; the record format
> keeps the `revert` kind so reverts can be added without changing it.

Each record names its predecessor exactly, so records link into a chain: a record's `from_head` is
the `to_head` of the record before it.

```mermaid
flowchart RL
    G["(0, empty)"]
    A["(1, root_1)"]
    B["(2, root_2)"]
    C["(3, root_3)"]
    D["(4, root_1)"]
    A -- "commit" --> G
    B -- "commit" --> A
    C -- "commit" --> B
    D -- "revert to 1" --> C
```

Arrows point from each record to the state it starts from, the direction the device walks.

### What a record contains

| Part | Purpose |
| --- | --- |
| **Transition preimage** | `len8(tag) ‖ tag ‖ ward_id ‖ from_head ‖ to_head`; the tag names the kind and whom the authenticator is for ([F4.1](#f41-sign-transitions)). Both authenticators cover these bytes. |
| **Wallet tag `auth_commit`** (HMAC-SHA256 under `K_auth`) | Seed-derived, device-only key. Any device of the wallet can check the step later, independent of any session. |
| **Publication signature** (Ed25519 under the wallet signing key `K_sig`) | Lets the host check that the wallet wrote the step, with the public `ward_id` alone. Post-MVP it also binds the step to the WM write session. |
| **Leaf change** (commits only; one leaf, more in future batch updates) | The new leaf content, or its removal, that the host needs to rebuild the trie at `to_root` ([H2](h2-host-trie.md)). |

### Where records live

| Holder | What it keeps | Trusted for |
| --- | --- | --- |
| **Host (`wardd`, Evolu)** | Every transition row, keyed by transition digest, append-only and replicated, including dead branches; post-MVP also WM attestation receipts. | Nothing. It only selects and transports records ([H3](h3-history-reconstruction.md), [H5](h5-wardd-online-sync.md)). |
| **WARD Manager** (post-MVP) | Only the latest step per wallet and the current head; no entries, no history. | Attesting the current head ([F7](f7-freshness.md)). A WM signature alone never moves the device head. |
| **Trezor** | One durable head per wallet (`stored_counter`, `stored_root`). A revert it approved but has not adopted yet is remembered for the session only ([below](#reverts-the-device-approved-itself)). | Everything it adopts: it verifies every wallet tag itself. |

### Reverts the device approved itself

*Needed only once reverts are supported (possibly post-MVP).*

A revert record starts from the WM's current head, not from the approving device's head, so the
device often cannot walk from it back to its own stored head:

- **History is missing:** the device is at 8, the WM at 10, and the host lost records 9 and 10.
  The user reverts to state 8: the record goes `(10, root_10) → (11, root_8)`, and the walk from
  11 breaks at 10.
- **The WM is behind:** the device is at 12, the WM at 10. Reverting gives `(11, …)`, which is
  below the device's counter and would otherwise be refused.

So when the user approves a revert on the Trezor, the device records that exact transition, and
the stored head it was approved from, in the session cache, not in flash. It is a note to itself:
"I authorized exactly this step". The revert ends the round, so the host publishes it and syncs
again in the same session. If the WM then attests exactly that transition, the device still pulls
the one link into the attested head and verifies its wallet tag, but needs no walk back to its own
head, and adopts it whatever its counter. Any adoption clears the note, and so does the end of the
session: a revert not adopted in the session that approved it has to be approved again
([F7.4](f7-freshness.md#f74-implement-synchronized-head-reconciliation),
[F8.4](f8-rollback-batching.md#f84-authorize-reverts-with-monotonic-counters)).

Only the approving device, and only in that session, holds the note. Other devices of the wallet
must still walk and may stay stuck until the history is available (see the post-MVP extension
below).

## How the device verifies a head

On sync, the host offers the newest head `N` it can build (post-MVP, the head the WM attests). The
device must check that `N` grew out of its stored head `M` through steps the wallet authorized. It
does so by walking **backwards**: start at `N`, take the record that ends there, move to the state
that record starts from, and repeat until it reaches `M`.

```mermaid
flowchart RL
    N["(7, root_7)<br/>newest head N"]
    S6["(6, root_6)"]
    S5["(5, root_5)"]
    S4["(4, root_4)"]
    M["(3, root_3)<br/>stored head M"]
    X["(5, root_5')<br/>dead branch"]
    N -- "6 → 7" --> S6
    S6 -- "5 → 6" --> S5
    S5 -- "4 → 5" --> S4
    S4 -- "3 → 4" --> M
    X -.->|"4 → 5'"| S4
```

Each arrow is one record, pointing back to the state it starts from. The host also stores dead
branches, like the dashed one.

Why backwards:

- **The device always knows what to ask for:** the record ending at its current position. Walking
  forward from `M`, it would meet branches and could not tell which one leads to `N`.
- **Constant memory:** the device keeps only its current position, not the records behind it.

Rules:

- **Strict descent:** every step must lower the counter by 1 to 8, so a walk always terminates. A
  revert is minted one counter up, but the walk checks the same bound for both kinds.
- **Exact landing:** the walk must reach exactly `M`. A step that skips over `M`'s counter, or
  reaches it with a different root, means `N` is on another branch.
- **All-or-nothing adoption:** the stored head moves only after a complete, verified walk (or,
  post-MVP, the verified link into the revert this device approved). A refused, timed-out or
  interrupted walk changes nothing.

The rest of this document specifies the implementation.

---

## F4.1 Sign transitions

Encode each transition as one preimage, built by one function for every authenticator:

```
len8(tag) || tag || ward_id: [u8; 32] || from_counter: u32be || from_root: [u8; 32] || to_counter: u32be || to_root: [u8; 32]
```

The tag names the kind, and the length prefix keeps tags of different lengths apart; the empty tree
is the constant `SHA-256(0x02)`. When the user authorizes a step, mint both authenticators together
([sessions](../ward_transitions.md#sessions)):

- **Wallet tag `auth_commit`:** HMAC-SHA256 under `K_auth`, with the tag `"WARD COMMIT v3"` for a
  commit and `"WARD REVERT v3"` for a revert. It does not depend on a session, so any device of
  the wallet can verify it later, and it tells which kind the step was.
- **Publication signature:** Ed25519 under `K_sig`. The MVP signs the preimage under
  `"WARD STEP v2"`, which the host checks with the public `ward_id`
  ([F9.2](f9-no-manager-mvp.md#f92-sign-each-step-for-the-host)). Post-MVP, with a WM, it signs the
  preimage under `"WARD WM COMMIT v5"` (a revert: `"WARD WM REVERT v5"`) followed by the session
  nonce, tying the step to the WM write session
  ([F7.3](f7-freshness.md#f73-sign-wallet-authorized-transitions-for-the-wm)).

The [MVP proposal](../ward_mvp_proposal.md) specifies a 105-byte `T_body` with a `kind` byte and
other tags instead (not implemented; see [code changes for the MVP](mvp-code-plan.md)).

Accept a tag only if the counter strictly increases without overflow, by 1 to 8; a revert is
minted exactly one counter up, but a verifier does not check that. Compare tags in constant
time.

Signing never moves the stored head; the head moves only when a later sync adopts the step.
Post-MVP, signing also clears freshness, and a revert records its approval in the session
([above](#reverts-the-device-approved-itself)) and ends the sync round and write session, so the
next authorization needs a fresh sync.

Test with shared vectors for `T_body`, tags and signatures, and with steps out of range.

## F4.2 Verify the transition chain

### MVP: verify and adopt

The MVP has one device per wallet, so no WM attestation is needed: the verified chain alone
decides. The device stores one head `(counter, root)` per wallet, the empty tree at counter 0 for a
new wallet ([F9.3](f9-no-manager-mvp.md#f93-catch-up-is-the-sync-and-it-persists)):

1. The host names a new head (`WardCatchUp`); the device pulls the transitions leading to it.
2. The device walks back from the new head, checking each record's tag and step (F4.1), until it
   lands exactly on its stored head. A head equal to the stored head needs no records.
3. If the walk lands, the device stores the new counter and root; otherwise nothing changes.

A head below the stored counter, or another root at the stored counter, cannot descend from the
stored head and is refused before any record is read.

Adoption also confirms the device's own writes: a write the device signed stays in its local queue
until the adopted history contains it. The new head and the queue are updated as one
power-loss-safe step ([F7.6](f7-freshness.md#f76-verify-atomic-updates-and-power-loss-recovery),
[F6.3](f6-offline-queue.md#f63-implement-durable-claim-journal)).

### Post-MVP: with the WARD Manager

The walk stays the same. What changes is whether the device keeps the adopted head:

- **For the current WARD session only:** without a fresh confirmation from the WM, for example a
  cached attestation while the WM is unreachable, the device holds the head in RAM. It serves
  reads, shown with the Manager-signed date, but is not stored, not marked fresh and never the base
  for a write.
- **Persistently:** when the WM confirms in the current session that this is its fresh head (an
  attestation bound to the device's nonce,
  [F7.2](f7-freshness.md#f72-implement-nonce-bound-wm-attestation-verification)), the device stores
  the head and marks it fresh.

With a WM, a head below the stored counter means the WM is behind (roll-forward,
[F8.5](f8-rollback-batching.md#f85-implement-fork-and-missing-history-recovery)), and another root
at the stored counter is a fork that only a
[rejoin](../ward_roll_forward.md#reverting-and-rejoining) resolves.

### Post-MVP: with reverts

- If the WM attests exactly the revert this device approved in this session, verify the one link
  into it and adopt it, without a walk back to the stored head and whatever its counter
  ([above](#reverts-the-device-approved-itself)).
- When the adopted links include reverts, show "Changes were discarded by R revert(s) since this
  device last synced. This is now the wallet's state.", where R counts the reverts crossed other
  than the one the user approved on this device in this session (recognized by its wallet tag). A
  device adopting only its own approved revert shows nothing; one approved in an earlier session
  counts. The ack's `reverts_crossed` counts every revert crossed.
- If the adopted history includes a revert that changes the root, mark the wallet's unsent queued
  edits for re-verification ([F8.3](f8-rollback-batching.md#f83-implement-batch-confirmation-settlement-and-cancellation)),
  since a revert can restore older entry versions (not implemented).

### Bounded history transfer

A chain can be arbitrarily long, while the device has little RAM and the host can be slow or
disappear. The walk therefore pulls history in small pieces and never depends on finishing:

- **The device asks, the host answers.** Each request names the head the next record must end at.
  The host may return several consecutive older records in one reply, up to a fixed size; each must
  continue exactly where the previous one started.
- **Constant memory.** The device keeps only its position in the walk and a few counters, never
  the records it has already checked.
- **No resuming.** The walk lives in RAM for the current sync only. A disconnect, timeout, power
  loss or new sync discards it and leaves the stored head unchanged; the next sync starts over.

For the chain above, with two records per reply:

```mermaid
sequenceDiagram
    participant T as Trezor (stored head 3)
    participant H as Host
    participant W as WARD Manager
    alt MVP
        H->>T: WardCatchUp: newest head 7
    else Post-MVP: one sync round
        H->>T: WardSync
        T-->>H: round nonce
        H->>W: open the session with the nonce
        W-->>H: attestation of the step into 7, bound to the nonce
        H->>T: WardVerifyChain carrying the attestation
    end
    T->>H: WardChainRequest: the record ending at 7?
    H->>T: WardChainLinkAck: 6 → 7, 5 → 6
    Note over T: check both, now at 5
    T->>H: WardChainRequest: the record ending at 5?
    H->>T: WardChainLinkAck: 4 → 5, 3 → 4
    Note over T: check both, now at 3 = stored head
    T-->>H: WardAdoptAck: adopted 7
```

Post-MVP the attestation travels inside `WardVerifyChain`, and the WM's head replaces the head the
host names; the device pulls the records the same way in both.

### Offline and transport corner cases

#### MVP

| Situation | Behavior |
| --- | --- |
| **Host lacks records between `M` and the newest head** | The walk breaks; keep `M` until the records are available. |
| **Head below `M`, or another root at `M`** | Refused before any record is read. |
| **Write reply lost** | Stay at `M`; the queued write settles once a walk crosses its tag, otherwise it is offered again. |

#### Post-MVP: with the WARD Manager

| Situation | Behavior |
| --- | --- |
| **WM unreachable, cached attestation of `N` offered** | Verify it and walk to `M`. Hold `N` for the session only, showing its Manager-signed date. With per-wallet offline persistence, store `N`, warning that missed reverts can strand the device ([verified read](../threat_model.md#what-a-verified-read-means)). |
| **Cached attestation in a live round** | Refused. |
| **Host lacks records between `M` and the WM head** | Keep `M`; the user waits or authorizes an [attested revert](f8-rollback-batching.md#f84-authorize-reverts-with-monotonic-counters). |
| **Head below `M`** | Not adopted. A cached one is refused outright; a live WM behind `M` allows [roll-forward](../ward_roll_forward.md#evidence-for-each-step) or a revert. |
| **Same counter, different root** | Fork; only a rejoin switches branches. |
| **Write session replaced before the write landed** | The old signature can no longer land; the write is offered again after the next adoption ([F8.3](f8-rollback-batching.md#f83-implement-batch-confirmation-settlement-and-cancellation)). |

A head without a live WM attestation from the current round is never marked fresh and never used
as the base for a write.

### Tests

Feed the walk missing, reordered, duplicated and forged records, replies over the size limit, and a
disconnect at every step. Each must leave the stored head unchanged, and the same chain delivered
correctly afterwards must still be adopted.

## Planned Post-MVP Extensions

- **Reverts:** if they are left out of the MVP, enable the `revert` kind together with the
  session-held revert approval and the revert cases in F4.2.
- **Revert target in the record:** bind the revert's target counter `M` into `T_body`, so a device
  at or below `M` can step from `(N_wm + 1, root_M)` straight to `(M, root_M)` and catch up even
  when the records between `M` and `N_wm` are lost
  ([gaps](../gaps.md#3-recovery-availability-and-stranded-devices)).

## Related

- [WARD transitions and sessions](../ward_transitions.md)
- [Firmware freshness and durable heads](f7-freshness.md),
  [rollback and batching](f8-rollback-batching.md), and
  [WARD security gaps](../gaps.md)
- [Host history reconstruction](h3-history-reconstruction.md) and
  [wardd online sync](h5-wardd-online-sync.md)
