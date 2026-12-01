# F7 Batching, Reverts, and Branch Recovery

## Architectural Overview

F7 specifies multi-entry batch publication from the [F10 Unified Offline Queue](f10-offline-queue.md),
monotonic reverts to historical roots, branch rejoins, and WARD Manager (WM) roll-forward atop
[F5](f5-chain-history.md) and [F6](f6-freshness.md).

### Core Invariants

- **Clarified commit & revert counter semantics (`u32be`):**
  - A `commit` advances the counter by its sealed change count ($1 \le n \le 8$).
  - A `revert` advances the **WARD Manager counter by $+1$** ($N_{\text{wm}} \to N_{\text{wm}} + 1$),
    restoring an earlier verified `root_M` ($M < N_{\text{wm}}$). Because $M$ may lie arbitrarily
    far below $N_{\text{wm}}$, the **effective wallet counter jump** from $M$ (or from the approving
    device's `stored_counter`, e.g., $8 \to 11$ carrying `root_8`) is **unbounded**
    ($N_{\text{wm}} + 1 - M \ge 1$).
- **Unified queue & exact tag settlement:** Every live and offline edit (values and Stage 1
  tombstones) queues in `F10`. Claims settle solely by verified `K_auth` tags crossed on adoption;
  no stateless host retry tokens exist.
- **Explicit consent:** Reverts, rejoins, genesis roll-forwards, conflict overwrites, and discards
  always require held confirmation on the Trezor screen.

## F7.1 Implement persistent pending edit management

Keep queued changes on the device, apart from the head, until a verified adoption shows they landed
or the user discards them
([keeping a contact while offline](../user_story.md#keeping-a-contact-while-offline)).

- One record per entry of the active wallet: a queued change or a pinned copy, plus an "offered"
  flag once its authorization went to a host. A queued change holds entry identity, new value and
  base counter; it needs no proof. A compact form keeps only a keyed hash of the identity and is
  published only when the host names the entry.
- A claim journal holds one claim per offer: record slot, claimed counter, released wallet tag and
  record generation.
- Fixed capacity, never evicting; a full store or journal refuses the write or offer. Only
  settlement clears "queued", only a confirmed erase removes a record, and an unreadable record is
  never treated as absent.
- A change restored from a [backup](../user_story.md#backing-up-local-work) has no base, so any
  differing published value is a conflict.

## F7.2 Prepare and validate batch transitions

Turn queued changes into one transition the WM can accept. Publication needs a head adopted in this
session from a live attestation (the stored head in the MVP); signing clears freshness, so each
further publication needs a new sync, or the host asks for a batch on the wallet channel.

- Fold up to eight eligible queued changes in store order into one step F → F + n: verify each
  against the root built so far, derive the next root, seal the value with write counter F + i.
  Stop before exceeding the one-reply byte budget; always take the first change.
- One wallet tag and one WM authorization cover the batch; intermediate counters are never heads. A
  host replaying the changes rebuilds the same root [independently](../ward-trie.md).
- A change conflicts when its entry was published with a different value after its base. Only the
  first change may raise the conflict screen; a later conflict ends the batch before it. A change
  whose published value already matches settles at once as a pinned copy.
- Validate everything, check journal room, file all claims, then release the reply. Any failure
  leaves nothing filed or flagged.

## F7.3 Implement batch confirmation, settlement, and cancellation

Decide each queued change's fate. The user confirms a change when queueing it; publication shows no
further screen unless there is a conflict.

- Before saving an adopted head, settle every claim: landed only if its wallet tag is among the
  transitions verified on the way. Landed changes become pinned copies; others are offered again on
  the new head. A batch that lost a race fails the WM predecessor check whole and returns whole.
- A claim settles only a record of the same generation. If a newer value was queued after the offer
  and the old claim landed, the newer change's base moves up to the claimed counter.
- On conflict: publish the queued value, keep the published one, or defer (stops the flush).
- Discarding needs a held confirmation and erases the record and its claim. It cannot revoke an
  authorization a host already holds; if that lands, the next sync shows it.

Known gaps: deletion and revert can hide an intervening edit from the conflict check
([publication gaps](../gaps.md#publication-and-reads)).

## F7.4 Authorize reverts with monotonic counters

Restore an earlier verified root M: with the WM at N, the revert goes N → N + 1 carrying M's root,
under a revert domain tag. The WM counter stays strictly increasing.

- Verify the target by a walk back from the attested WM head to M (every step except the one the
  live attestation pins backed by a WM record), or by a saved attestation of the target with its
  wallet authorization ([reverting to an attested state](../ward_roll_forward.md#reverting-to-an-attested-state)).
  The device's own head must lie on that history.
- The screen shows device, WM and target counters, the number of discarded changes and, where
  known, the Manager-signed date; approval needs a hold.
- Authorizing a revert ends the write session: the round closes and the session's WM head is
  forgotten. The host submits the revert and a new sync adopts it with a warning
  ([sessions](../ward_transitions.md#sessions)).
- **Demotion.** If the WM is behind the device, N + 1 can be at or below the stored counter. Consent
  for that exact transition, from the current stored counter, is the only exemption from the floor.
  It is session-only and spent by any adoption.

## F7.5 Implement fork and missing-history recovery

Recover from a lost branch, a WM that lost history, or changes missing from Evolu, keeping the
stored head until the way forward is verified and any loss approved.

- **Rejoin** ([reverting and rejoining](../ward_roll_forward.md#reverting-and-rejoining)). The WM is
  on another branch at or above the device. Both branches must share the root at the named fork
  point K and differ one step above it. After a hold the device adopts the WM head; changes offered
  on the lost branch are offered again.
- **Roll-forward** ([recovering manager history](../ward_roll_forward.md)), only in a round that
  found the WM behind. Each step continues the previous one with a valid wallet tag and matching WM
  record and matches the stored head where it reaches it
  ([evidence](../ward_roll_forward.md#evidence-for-each-step)). One approval covers all pages; the
  device re-signs each step for the new session, clears freshness and adopts nothing.
- **Late Evolu data** ([data loss in Evolu](../ward-trie.md#recovery-after-data-loss-in-evolu)).
  The user may revert to an attested state (F7.4). Later arrivals are
  [re-added](../ward_roll_forward.md#changes-that-arrive-after-a-revert) and the branch
  [closed](../ward_roll_forward.md#closing-a-dead-branch); both are proposals.

## F7.6 Protect recovery and queue flows against authorization replay

Every authorization must move the wallet only from the state it was made for to the state the user
approved, at most once. Both authenticators cover kind, wallet identity and both heads; the WM
authorization also covers the session nonce and is accepted only in that
[session](../ward_transitions.md#sessions) from the WM's current head.

| Operation | Binding |
| --- | --- |
| Revert | Starts at the attested WM head; consent names the exact transition; it ends the session, so each revert needs its own sync. |
| Rejoin | Only from an attested round; adoption closes the round. |
| Roll-forward | Only in the round that detected the restore; each page starts at the freshly attested WM head. |
| Lost race | A wallet-authenticated [retry token](../ward_transitions.md#competing-writers); any new authorization is on the current head. |
| Queued change | A claim settles only its exact transition and record generation. |

Attestations, consent and roll-forward state never outlive the connection. A backed-up queued change
has no replay bound; the user confirms the restore.

## Planned Post-MVP Extensions

- **Unbounded revert target bridge (`Option 1A`, `F5.1`):** Bind `target_counter: M` into
  `TAG_REVERT` so secondary devices at $\le M$ walk directly $(N_{\text{wm}} + 1, \text{root}_M) \to (M, \text{root}_M)$
  without missing Evolu links $M + 1 .. N_{\text{wm}}$.
- **Guided dead-branch re-addition, closure records, & emergency force-rejoin:** Three-way per-entry
  recovery after rejoins/reverts and consent-based adoption when local dead-branch links were lost.