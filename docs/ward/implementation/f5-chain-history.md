# F5 Chain History Verification

## Summary

Every change to a wallet's WARD data moves its head `(counter, root)` from one state to the next.
Each move is a **transition record** that only a device holding the seed can authorize. The host
keeps every record in an append-only store. F5 defines the record format and the firmware verifier
that walks these records backwards, in constant memory, from a candidate head to the device's own
stored head. The device adopts the candidate only when that walk proves the head descends strictly
through wallet-authorized transitions; otherwise nothing changes.

The MVP has one device per wallet, so this walk alone decides and no WARD Manager (WM) is needed.
Post-MVP, with several devices, the WM orders their writes and attests the current head
([F6](f6-freshness.md)); the walk stays the same.

## How a transition is stored

### What a transition is

A transition moves a wallet from `from_head = (from_counter, from_root)` to
`to_head = (to_counter, to_root)`, where `root` is the WARD Merkle trie root ([F4](f4-merkle-trie.md))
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
| **Transition body `T_body`** (105 bytes) | `kind`, `ward_id`, `from_head`, `to_head`; the fixed-width preimage both authenticators sign. |
| **Wallet tag** (HMAC-SHA256 under `K_auth`) | Seed-derived, device-only key. Any device of the wallet can check the step later, independent of any session. |
| **Publication signature** (Ed25519 under the wallet signing key) | Lets the host check that the wallet wrote the step, with the public `ward_id` alone. Post-MVP it also binds the step to the WM write session. |
| **Leaf change** (commits only; one leaf, more in future batch updates) | The new leaf content, or its removal, that the host needs to rebuild the trie at `to_root` ([H2](h2-host-trie.md)). |

### Where records live

| Holder | What it keeps | Trusted for |
| --- | --- | --- |
| **Host (`wardd`, Evolu)** | Every transition row, keyed by transition digest, append-only and replicated, including dead branches; post-MVP also WM attestation receipts. | Nothing. It only selects and transports records ([H3](h3-history-reconstruction.md), [H5](h5-wardd-online-sync.md)). |
| **WARD Manager** (post-MVP) | Only the latest step per wallet and the current head; no entries, no history. | Attesting the current head ([F6](f6-freshness.md)). A WM signature alone never moves the device head. |
| **Trezor** | One durable head per wallet (`stored_counter`, `stored_root`), plus the tag of a revert it approved but has not adopted yet (`pending_revert_tag`, [below](#reverts-the-device-approved-itself)). | Everything it adopts: it verifies every wallet tag itself. |

### Reverts the device approved itself

*Needed only once reverts are supported (possibly post-MVP).*

A revert record starts from the WM's current head, not from the approving device's head, so the
device often cannot walk from it back to its own stored head:

- **History is missing:** the device is at 8, the WM at 10, and the host lost records 9 and 10.
  The user reverts to state 8: the record goes `(10, root_10) → (11, root_8)`, and the walk from
  11 breaks at 10.
- **The WM is behind:** the device is at 12, the WM at 10. Reverting gives `(11, …)`, which is
  below the device's counter and would otherwise be refused.

So when the user approves a revert on the Trezor, the device saves that revert's wallet tag in its
head slot as `pending_revert_tag`, before releasing the signature. It is a note to itself: "I
authorized exactly this step". On the next sync, if the record reaching the attested head carries
this tag, the device adopts that head directly, with no walk and whatever its counter. The tag is
cleared on the next adoption ([F6.1](f6-freshness.md), [F7.4](f7-rollback-batching.md)).

Only the approving device holds the tag. Other devices of the wallet must still walk and may stay
stuck until the history is available (see the post-MVP extension below).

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

- **Strict descent:** every step must lower the counter, by 1 to 8 for a commit or by exactly 1 for
  a revert, so a walk always terminates.
- **Exact landing:** the walk must reach exactly `M`. A step that skips over `M`'s counter, or
  reaches it with a different root, means `N` is on another branch.
- **All-or-nothing adoption:** the stored head moves only after a complete, verified walk (or,
  post-MVP, a verified `pending_revert_tag` match). A refused, timed-out or interrupted walk
  changes nothing.

The rest of this document specifies the implementation.

---

## F5.1 Sign transitions

Encode each transition as a fixed 105-byte body `T_body`:

```
kind: u8 || ward_id: [u8; 32] || from_counter: u32be || from_root: [u8; 32] || to_counter: u32be || to_root: [u8; 32]
```

`kind` is `0x01` for a commit and `0x02` for a revert; the empty tree is the constant
`SHA-256(0x02)`. When the user authorizes a step, mint both authenticators together
([sessions](../ward_transitions.md#sessions)):

- **Wallet tag:** HMAC-SHA256 under `K_auth` over `"WARD TRANSITION TAG v1" || T_body`. It does not
  depend on a session, so any device of the wallet can verify it later.
- **Publication signature:** Ed25519 under the wallet signing key. The MVP signs
  `"WARD MVP STEP v1" || T_body`, which the host checks with the public `ward_id`
  ([F11.2](f11-no-manager-mvp.md#f112-sign-each-step-for-the-host)). Post-MVP, with a WM, it signs
  `"WARD WM STEP v1" || T_body || session_nonce`, tying the step to the WM write session
  ([F6.3](f6-freshness.md#f63-sign-wallet-authorized-transitions-for-the-wm)).

Accept a tag only if the counter strictly increases without overflow, by 1 to 8 for a commit and
by exactly 1 for a revert. Compare tags in constant time.

Signing never moves the stored head; the head moves only when a later sync adopts the step.
Post-MVP, signing also clears freshness, and a revert stores its tag as `pending_revert_tag`
([F6.1](f6-freshness.md)) and ends the sync round and write session, so the next authorization
needs a fresh sync.

Test with shared vectors for `T_body`, tags and signatures, and with steps out of range.

## F5.2 Verify the transition chain

### MVP: verify and adopt

The MVP has one device per wallet, so no WM attestation is needed: the verified chain alone
decides. The device stores one head `(counter, root)` per wallet, the empty tree at counter 0 for a
new wallet ([F11.3](f11-no-manager-mvp.md#f113-catch-up-is-the-sync-and-it-persists)):

1. The host names a new head and supplies the transitions leading to it.
2. The device walks back from the new head, checking each record's tag and step (F5.1), until it
   lands exactly on its stored head. A head equal to the stored head needs no records.
3. If the walk lands, the device stores the new counter and root; otherwise nothing changes.

A head below the stored counter, or another root at the stored counter, cannot descend from the
stored head and is refused before any record is read.

Adoption also confirms the device's own writes: a write the device signed stays in its local queue
until the adopted history contains it. The new head and the queue are updated as one
power-loss-safe step ([F6.6](f6-freshness.md#f66-verify-atomic-updates-and-power-loss-recovery),
[F10.3](f10-offline-queue.md#f103-implement-durable-claim-journal)).

### Post-MVP: with the WARD Manager

The walk stays the same. What changes is whether the device keeps the adopted head:

- **For the current WARD session only:** without a fresh confirmation from the WM, for example a
  cached attestation while the WM is unreachable, the device holds the head in RAM. It serves
  reads, shown with the Manager-signed date, but is not stored, not marked fresh and never the base
  for a write.
- **Persistently:** when the WM confirms in the current session that this is its fresh head (an
  attestation bound to the device's nonce,
  [F6.2](f6-freshness.md#f62-implement-nonce-bound-wm-attestation-verification)), the device stores
  the head and marks it fresh.

With a WM, a head below the stored counter means the WM is behind (roll-forward,
[F7.5](f7-rollback-batching.md#f75-implement-fork-and-missing-history-recovery)), and another root
at the stored counter is a fork that only a
[rejoin](../ward_roll_forward.md#reverting-and-rejoining) resolves.

### Post-MVP: with reverts

- If the record reaching the head carries the device's `pending_revert_tag`, adopt it directly,
  without a walk and whatever its counter ([above](#reverts-the-device-approved-itself)).
- Show "Revert applied" for the device's own revert, or "History crossed R revert(s)" when the walk
  crossed others.
- If the adopted history includes a revert that changes the root, mark the wallet's unsent queued
  edits for re-verification ([F7.3](f7-rollback-batching.md#f73-implement-batch-confirmation-settlement-and-cancellation)),
  since a revert can restore older entry versions.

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
    opt Post-MVP, relayed by the host
        W-->>T: session
        T-->>W: nonce, signed session
        W-->>T: fresh head 7
    end
    H->>T: newest head 7 (MVP)
    T->>H: records ending at 7?
    H->>T: 6 → 7, 5 → 6
    Note over T: check both, now at 5
    T->>H: records ending at 5?
    H->>T: 4 → 5, 3 → 4
    Note over T: check both, now at 3 = stored head
    T->>T: adopt 7
```

Dashed messages are post-MVP: the host relays them between the Trezor and the WM, and the WM's
fresh head replaces the head the host offers.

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
| **Host lacks records between `M` and the WM head** | Keep `M`; the user waits or authorizes an [attested revert](f7-rollback-batching.md#f74-authorize-reverts-with-monotonic-counters). |
| **Head below `M`** | Not adopted. A cached one is refused outright; a live WM behind `M` allows [roll-forward](../ward_roll_forward.md#evidence-for-each-step) or a revert. |
| **Same counter, different root** | Fork; only a rejoin switches branches. |
| **Write session replaced before the write landed** | The old signature can no longer land; the write is offered again after the next adoption ([F7.3](f7-rollback-batching.md#f73-implement-batch-confirmation-settlement-and-cancellation)). |

A head without a live WM attestation from the current round is never marked fresh and never used
as the base for a write.

### Tests

Feed the walk missing, reordered, duplicated and forged records, replies over the size limit, and a
disconnect at every step. Each must leave the stored head unchanged, and the same chain delivered
correctly afterwards must still be adopted.

## Planned Post-MVP Extensions

- **Reverts:** if they are left out of the MVP, enable the reserved `revert` kind together with
  `pending_revert_tag` and the revert cases in F5.2.
- **Revert target in the record:** bind the revert's target counter `M` into `T_body`, so a device
  at or below `M` can step from `(N_wm + 1, root_M)` straight to `(M, root_M)` and catch up even
  when the records between `M` and `N_wm` are lost
  ([gaps](../gaps.md#3-recovery-availability-and-stranded-devices)).

## Related

- [WARD transitions and sessions](../ward_transitions.md)
- [Firmware freshness and durable heads](f6-freshness.md),
  [rollback and batching](f7-rollback-batching.md), and
  [WARD security gaps](../gaps.md)
- [Host history reconstruction](h3-history-reconstruction.md) and
  [wardd online sync](h5-wardd-online-sync.md)
