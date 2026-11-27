## High-level design

**`wardd`** is the untrusted host-side coordinator (the host half of F5, F6, and F7) that drives
Trezor devices through synchronization, publication, and recovery against the **WARD Manager (WM)**
and **Evolu**. Because the device trusts only its keys and stored head—and trusts the WM strictly
for ordering and freshness—`wardd` never decides what state a device adopts; it reconstructs trees
from append-only rows, sequences proof offers, and retains WM attestations for recovery.

### Core invariants & storage model

- **Append-only, flag-free store:** Per passphrase wallet, `wardd` keeps immutable Evolu transition
  records (keyed deterministically by `transition + wallet_auth_tag`, holding all encrypted entry
  deltas) plus relayed WM signed records. Rows are **never updated, deleted, or marked candidate vs.
  final**—a step is current solely because the WM head points to it ([H5.2](#h52-persist-candidates-before-wm-publication-and-finalization)).
- **Stateless rebuild & operation-level resume:** `wardd` holds no mutable tree or stream cursors,
  serializing one operation per wallet under per-reply and overall deadlines. Every call rebuilds
  the tree by walking rows from target head to genesis, replaying deltas forward, and checking
  intermediate roots (skipping corrupt rows; leaving losing branches unwalked). Disconnections
  discard partial device walks and resume by restarting the operation under a fresh WM nonce round
  ([H5.4](#h54-resume-device-catch-up-after-disconnection)).
- **Store-before-publish:** No transition is submitted to the WM before its full batch record (`1..8`
  changes folded by the device) is durably appended to the local store ([H5.2](#h52-persist-candidates-before-wm-publication-and-finalization), [H5.5](#h55-expose-pending-edit-batch-and-revert-operations)).
- **Advisory vs. verified boundary:** Unsigned WM head queries and local Evolu views only guide host
  tree reconstruction and advisory status; `wardd` never marks reads "current" (only the Trezor
  screen does) and never exposes entries in status ([H5.1](#h51-integrate-authoritative-wm-heads-into-synchronization), [H5.7](#h57-expose-synchronization-status-and-recovery-actions)).

### Protocol routing & recovery summary

Each live sync fetches a single-use WM challenge, collects `(fresh_nonce, device_counter,
session_open_sig)` from the device (plus root and enrollment signature **only** at `counter == 0`),
opens the WM write session, stores the nonce-bound WM attestation (`pred -> succ`), and routes:

| Condition / State | Detection | `wardd` Action & Recovery Flow |
| --- | --- | --- |
| **At or 1 step behind head** ([H5.1](#h51-integrate-authoritative-wm-heads-into-synchronization)) | `device_counter` in `{pred, succ}` | Offers 1-link `wallet_tag` proof into `succ`. |
| **Behind head** ([H5.1](#h51-integrate-authoritative-wm-heads-into-synchronization)) | `device_counter < pred` | Serves newest-first paged chain walk from local Evolu rows. |
| **WM unavailable** ([H5.1](#h51-integrate-authoritative-wm-heads-into-synchronization)) | Network / timeout / 5xx | Preserves device head; caller may run explicit **Catch-up** to newest locally buildable state with a kept WM signature (session-only read). |
| **Lost write race** ([H5.2](#h52-persist-candidates-before-wm-publication-and-finalization), [H5.5](#h55-expose-pending-edit-batch-and-revert-operations)) | WM returns `Conflict` + counter | Candidate stays as unwalked row; caller syncs and retries with device retry token. |
| **Device on fork** ([H5.6](#h56-implement-fork-rejoin-and-recovery-coordination)) | Device rejects link/walk | Locates unique off-WM root at `device_counter`, finds fork `K`, and runs **Rejoin** on request. |
| **WM restored behind device** ([H5.6](#h56-implement-fork-rejoin-and-recovery-coordination)) | `device_counter > succ` | **Roll-forward** (`<= 16` steps/page) using kept WM records chaining through `succ`; stops at `K` if step `K+1` lacks a record (**Partial roll-forward**). |
| **Host behind WM** ([H5.6](#h56-implement-fork-rejoin-and-recovery-coordination), [H5.7](#h57-expose-synchronization-status-and-recovery-actions)) | Local store lacks rows for WM head `N` | Wait for Evolu replication, or user-approved **Attested revert** (`N -> N+1`) restoring root of newest buildable kept record `M`. |
| **Late rows after revert** ([H5.6](#h56-implement-fork-rejoin-and-recovery-coordination)) | Rows `M..N` arrive post-revert | *(Design)* Serves dead-branch proofs for selective entry **Re-add** and stores device **Closure record**. |

  
# H5 wardd online sync

**Depends on:** [H4](h4-ward-manager-service.md), [F6](f6-freshness.md), [H3](h3-history-reconstruction.md)

H5 is the host half of [F5](f5-chain-history.md), [F6](f6-freshness.md) and
[F7](f7-rollback-batching.md). The local service, wardd, keeps one local store per passphrase wallet.
The local store is an append-only set of transition records in Evolu, plus the signed manager records
that wardd relayed. On the [wallet channel](../ward-channels.md#wallet-channel), wardd drives the
Trezor through sync, publication and recovery. The device trusts only its keys and its stored head.
The host is untrusted transport and storage. The manager is trusted for ordering and freshness only.
So wardd never decides what the device adopts. It decides what to offer, in which order, and what
to keep so that the next offer is possible.

The host holds no mutable current tree. Each record is written once, under an identity derived
from its transition and wallet authentication tag, and carries every encrypted entry change of its
step. The tree at a head is rebuilt by walking records back from that head to genesis and replaying
them forward. Every step is checked against the root its record names. A losing branch stays as
rows that no head walks through. After any interruption, the host's state is therefore just the set
of rows and signed records it holds. Every operation derives its plan again from that set, the
manager's head and the device's report. wardd serves one operation per wallet at a time.

Built today: sync to the manager's head, catch-up to a kept attestation, storing before publishing,
keeping the manager's signed records, roll-forward after a manager restore, batch publication,
rejoin on request, publication of an approved revert, and a status query. Design not yet built: re-adding late
changes, closing a dead branch, a distinct report for a host missing records, resubmitting a
stored step, cancelling queued calls, and a multi-host test harness. Each subtask marks which is
which.

## H5.1 Integrate authoritative WM heads into synchronization

**Responsibility.** Make the manager's current head the target of every online sync, and fall back
in a defined way when the manager cannot be reached.

**Design.** A round runs in a fixed order. wardd fetches the manager's single-use challenge and
passes it to the device. The device answers with a fresh nonce, its stored counter and a signed
session-opening statement. At counter zero only, it also gives its root and an enrollment
signature, and wardd enrolls a wallet the manager does not know. wardd forwards the statement. The
manager opens a write session and signs its current step under the device's nonce
([sessions](../ward_transitions.md#sessions)). wardd keeps that record and hands it to the device,
which verifies it
([F6.2](f6-freshness.md#f62-implement-nonce-bound-wm-attestation-verification)). wardd then picks
a route from the attested step and the device's counter:

| Device counter | Route wardd offers |
| --- | --- |
| Equal to the attested successor or predecessor | One link: the wallet tag of the step into the head. |
| Below the predecessor | A chain walk served from the local store, newest first, in pages. |
| Above the successor | Manager behind: roll-forward ([H5.6](#h56-implement-fork-rejoin-and-recovery-coordination)). |
| On another branch | A fork report. Rejoin only when the caller asks. |

wardd also reads the manager's head without a signature to choose which tree to rebuild. That read
only guides the host. It never reaches the device as evidence. Without a manager, a sync is a
catch-up to the highest head the host builds, and the device persists it.

**Invariants.** In a live sync the device sees only heads the manager signed in this round. wardd
never enrolls a wallet above counter zero. The device reports its root only at genesis, so wardd
never treats a missing root as the empty tree.

**Failure handling.** The manager client separates "no answer" (network failure, timeout, server
error) from "answered no" (a failed predecessor check with the manager's counter, or another
refusal). With no answer, the round ends as manager-unavailable and the device keeps its stored
head. The caller can then ask for a catch-up. wardd offers the newest state on the host’s available history
for which it holds a verified signed record, and the device verifies the history. Without such a
record the head is offered bare, which a manager build refuses. When the host cannot build the
manager's head, the round fails today with an internal error. The design reports it as "local store
behind" ([H5.7](#h57-expose-synchronization-status-and-recovery-actions)).

**Verification.** Tests cover enrollment at genesis, a one-link sync above genesis, a chain walk
across a batch, an unreachable manager, and catch-up stopping below the locally built head.

**Open questions.** Catch-up is a separate call today. An automatic fallback would hide from the
caller that the result is a session-only read position.

## H5.2 Persist candidates before WM publication and finalization

**Responsibility.** Never let the manager advance to a head that no host can serve, and keep
what later recovery needs once it does.

**Design.** Publication follows
[from approval to adoption](../ward_transitions.md#from-approval-to-adoption):

1. Check that the device built on the locally built head. The step must start at the host's
   counter. Where the device states its roots, both must match what the host builds. The
   publication signature must verify over exactly this step, under the session wardd opened.
2. Replay the changes to derive the new root.
3. Append one record, durable locally, holding the step, the wallet tag, the publication signature
   and every entry change of the batch. This is the candidate.
4. Submit the step to the manager.
5. On acceptance, keep the manager's signed acceptance record.
6. When the caller relays the device, sync it so that it adopts the step.

There is no "final" flag. A candidate becomes current because the manager's head points at it, and
the local tree is rebuilt at that head on every call. Finalizing means keeping the acceptance record,
which [roll-forward](../ward_roll_forward.md#evidence-for-each-step) needs. wardd keeps one record
per step. A later one replaces an earlier one, to retain the latest signed date for display.

**Invariants.** No submission without a durable local record. Rows are never updated or deleted.
Two hosts storing one step write the same identity. A batch is stored whole.

**Failure handling.**

| Event | State left | Next step |
| --- | --- | --- |
| Local append fails or times out | Nothing submitted. Perhaps a dead row. | Publish again; the change is still queued on the device. |
| Predecessor check fails | Dead row. | Sync, then retry with the device's [retry token](../ward_transitions.md#competing-writers). |
| The session ended | Dead row. | Sync; the change is offered again. Today reported as internal. |
| Manager unavailable, or a crash before submission | Row stored; manager at M. | Next sync ends the session; the change is offered again. |
| Response lost after acceptance | Row stored; manager at N; no record. | Next sync adopts N. A later attestation of the same step serves as the record. |
| Host restart | wardd forgets its session. | Device results are refused until a new sync. |

If another writer moves the manager before any later attestation, a lost acceptance record stays
missing ([recovery gaps](../gaps.md#recovery-and-availability)).

**Verification.** Tests cover a failed append that publishes nothing, a result built on an old head
or another root, and a session ended by a later sync.

**Open questions.** The append is durable locally, not yet replicated. Waiting for the relay before
submission would shrink the [late-writer window](../ward-trie.md#recovery-after-data-loss-in-evolu)
at the cost of availability. A stored step can still land while its session is current. wardd does
not resubmit it today.

> **Conflict:** Nothing marks a record as candidate or final: it becomes current when the manager's
> head points at it. Storing before publishing waits only for the local write, not for replication,
> and nothing resubmits a stored step.

## H5.4 Resume device catch-up after disconnection

**Responsibility.** After an interrupted connection, bring the device to the manager's head again,
without trusting anything from the interrupted attempt.

**Design.** The firmware [restarts the
walk](f5-chain-history.md#f53-add-bounded-history-transfer-and-interruption-handling) instead of
resuming from a cursor, and persists nothing until adoption. The host therefore resumes the
operation, not the stream. The verified starting point that survives is the device's stored head. On
the host only append-only rows and signed records survive, and both stay valid. A new call opens a
new round with a new nonce, and the device walks back from the newly attested head. Within one
session the firmware would accept a restarted walk under the open round. wardd always opens a new
round; it costs one extra manager exchange.

| Interrupted during | What survives | How it continues |
| --- | --- | --- |
| One link or chain walk | Stored head, rows | A new sync repeats the walk. |
| Session-only catch-up | Rows | Catch up again. |
| Batch folding | Nothing released | Publish again. |
| After submission, before adoption | Row; perhaps a moved manager | A new sync adopts, or the change is offered again. |
| Roll-forward after some pages | Manager advanced to K, M < K < N | A new sync finds the manager behind again; continue from K with a new approval. |
| Rejoin before adoption | Nothing | Ask again. |

**Invariants.** No state from an interrupted conversation is reused as evidence. Rerunning an
operation from the start reaches the same result as an uninterrupted run, given the same rows and
the same manager head.

**Failure handling.** Each conversation has a per-reply deadline and an overall deadline. On
expiry, wardd closes the client connection so that a late reply cannot answer a later
conversation, rejects the pending device calls and releases the wallet. A call queued behind a
stalled one is not cancelled when its caller leaves. It rebuilds the local store before it finds out.
Cancellation is not built. Rows that arrive between attempts are picked up because every call
rebuilds.

**Verification.** A test stalls one client past the deadline and shows that another client then
completes a publication. Cuts inside roll-forward and after submission still need tests (H5.8).

> **Conflict:** The plan says resume. The device restarts an interrupted walk, so wardd resumes the
> operation, not the stream. The plan has no H5.3.

## H5.5 Expose pending edit batch and revert operations

**Responsibility.** Give callers host operations to publish queued edits singly or in batches, to
settle lost races and to submit reverts the user authorized.

**Design.** Queued edits live on the device
([F7.1](f7-rollback-batching.md#f71-implement-persistent-pending-edit-management)). Listing and
discarding them are device operations. wardd offers these:

- **Publish the queue.** wardd syncs first. It then asks the device for its next transition, either
  a single change or a batch up to the caller's limit of at most eight. It answers each proof
  request against the running root, including the changes already folded. It stores and submits
  the result (H5.2) and syncs again so that claims settle. It stops when the device reports nothing
  remaining, and a round limit guards against a queue that never shrinks.
- **Publish one write.** A caller that drives the device itself pulls proofs from wardd and hands
  back the result. wardd stores and submits it, and can sync in the same call.
- **Lost race.** wardd reports the manager's counter. The caller syncs and repeats the write with
  the device's [retry token](../ward_transitions.md#competing-writers).
- **Revert.** The caller identifies a buildable target by counter and root. wardd verifies its saved
  manager record, opens a fresh manager session, and asks the Trezor to approve. After approval it
  appends the revert with its target counter, publishes against the live predecessor and syncs.

**Invariants.** The device chooses and folds the batch. wardd never reorders changes. One record
holds one transition. A revert removes no rows.

**Failure handling.** A refused proof stops the batch before anything is filed. A conflict during
publication stops it with the manager's counter. A revert that loses the predecessor check is
refused whole, and the user approves again on a new head.

**Verification.** Built: single and batched publication and the cap of eight. The retry token is
covered by Trezor Connect tests.

## H5.6 Implement fork rejoin and recovery coordination

**Responsibility.** Coordinate host and device when histories diverge or transitions are missing.
The user decides every discard on the Trezor.

**Design.**

| Situation | How wardd learns it | What wardd offers | State |
| --- | --- | --- | --- |
| Device on another branch | The device refuses the link or walk | [Rejoin](../ward_roll_forward.md#reverting-and-rejoining) at fork point K, on request | Built |
| Manager restored to M below device at N | The device reports the manager is behind | Roll-forward of M to N with kept records | Built |
| Records only up to K, M < K < N | First step with no kept record | Partial roll-forward to K | Built |
| Host cannot build the manager's head | Rebuild fails at the manager's head | Wait, or revert to an attested state | Built |
| Late rows after that revert | Rows from M to N arrive | Re-add review of the dead branch | Design |
| Branch already decided | A verified closure record | Nothing | Design |

**Rejoin.** The device names its root only at genesis. wardd therefore finds the device's branch
as the only root at its counter that is off the manager's history. With none or several, it cannot
name K and reports the failure.

**Roll-forward.** The target is the newest kept record above the manager's head whose chain passes
exactly through that head. Otherwise it is a fork and nothing is replayed. Pages hold at most
sixteen steps. Each page is anchored on a fresh attestation in the same round. The device signs each
step again ([F7.5](f7-rollback-batching.md#f75-implement-fork-and-missing-history-recovery)). A
refusal ends the replay there. The result reports the steps, the counter reached and the manager's
time of the last step.

**Attested revert.** wardd reports N and the newest buildable kept state M. On request it
presents M's record with its signed time T. The device authorizes N to N + 1 with M's root, and
wardd stores and submits it (H5.5).

**Re-add and closure (design).** Late rows form a
[dead branch](../ward_roll_forward.md#changes-that-arrive-after-a-revert) from M. wardd reports
the fork point, the branch head and N − M, and serves every transition and entry proof. Re-added
entries are ordinary commits. wardd stores the device's
[closure record](../ward_roll_forward.md#closing-a-dead-branch) beside the transitions.

**Invariants.** wardd deletes no rows. A manager signature alone authorizes nothing.

**Failure handling.** After repeated restores a host can choose among genuine branches
([accepted limitations](../threat_model.md#accepted-security-limitations)).

**Verification.** Tests cover rejoin across a batch, roll-forward, a stop at a missing record, a
branch off the replayed chain, forged records and a restore ending the session.

## H5.7 Expose synchronization status and recovery actions

**Responsibility.** Tell Suite, Trezor Connect and other adapter callers what the device verified,
what the host only observed, and which recovery the user can start or restart.

**Design.** Status has two sources.

- **Host view, no device.** The locally built head, the newest state with a kept record, the manager head
  and whether it answers, whether wardd runs without a manager, whether the host is behind, and
  how many rows were left out because they do not reproduce their root. This is advisory only. It
  comes from untrusted storage and an unsigned read.
- **Device-verified outcome.** The route taken, the head adopted, the number of changes a rejoin
  discarded, the roll-forward summary, and for a catch-up the signed time, whether the head was
  persisted and the reverts crossed. A publication run adds the count published and remaining.

| Outcome | Recovery action |
| --- | --- |
| Manager unavailable | Catch up to a kept record, or retry later. |
| Conflict with the manager's counter | Sync, then retry the write with the retry token. |
| Manager behind after roll-forward | Wait for a host that holds the records. |
| Fork the local store can name | Rejoin, confirmed on the device. |
| Host behind (design) | Wait for Evolu, or revert to an attested state. |
| Dead branch held (design) | Review the branch for re-adding. |
| Device refused | Nothing automatic. Report it. |

Each action derives its plan again from current state. A caller can repeat it after any
interruption.

**Invariants.** wardd never calls a read current. Only the device's screen does that
([showing an address label](../user_story.md#showing-an-address-label)). Status carries counters
and roots, never entries.

**Failure handling.** Today a host missing records and a manager refusal for an ended session
both surface as internal errors. Both need their own outcome. Suite does not yet present these
outcomes. Dead-branch, closure and revert status are design.

**Verification.** Tests check the status with the manager down and the outcomes for a fork and for
a manager behind.

> **Conflict:** A local store that cannot build the manager's head, and a refusal because the session
> ended, both surface as internal errors. While behind, wardd serves entries from an older head,
> which the device refuses.

## H5.8 Test multi-host multi-device and interruption scenarios

**Responsibility.** Show that conflicts, disconnections and restarts across hosts and devices leave
every device on verified history, and that rerunning the operation converges.

**Design.** Today's tests run wardd with a development manager and simulated devices that share
one local store. The design adds two wardd instances replicating through an Evolu relay, an emulator
run over Trezor Connect, and fault injection.

| Scenario | State |
| --- | --- |
| Second device walks up the chain, including across a batch | Built |
| Fork, then rejoin; rejoin refused unless asked | Built |
| Manager restore, full and partial roll-forward, branch mismatch | Built |
| Device result after a later sync ended its session | Built |
| Manager down: status, catch-up, kept record below the locally built head | Built |
| Failed append; stalled client past its deadline | Built |
| Corrupt rows left out; manager and local store survive a restart | Built |
| Two hosts publish at one counter through a real relay | To build |
| Writer offline before replication; host behind; late rows | To build |
| Response lost after acceptance; refusal versus no answer | To build |
| Host restart between append and submission; resubmission | To build |
| Cut between roll-forward pages; deadline during approval | To build |
| Revert, re-add and closure across two hosts | To build, after H5.5 and H5.6 |

**Invariants checked.** The manager never names a head that the submitting host had not stored.
The device's head moves only by verified adoption. No row is deleted. After every cut, rerunning
the operation reaches the uninterrupted result.

**Failure handling.** Scenarios that the device cannot detect are checked against the
[accepted limitations](../threat_model.md#accepted-security-limitations), not as failures.

**Verification.** Results feed [verifying WARD](../ward_testing.md) and
[checking the trust boundaries](../ward_adversarial_testing.md).

## Related

- [Participants and channels](../ward-channels.md)
- [Transitions and sessions](../ward_transitions.md), including
  [from approval to adoption](../ward_transitions.md#from-approval-to-adoption) and
  [competing writers](../ward_transitions.md#competing-writers)
- [WARD Manager](../ward_manager.md) and
  [catching up a second Trezor](../ward_manager.md#catching-up-a-second-trezor)
- [Recovering manager history](../ward_roll_forward.md), including
  [reverting to an attested state](../ward_roll_forward.md#reverting-to-an-attested-state) and
  [closing a dead branch](../ward_roll_forward.md#closing-a-dead-branch)
- [Recovery after data loss in Evolu](../ward-trie.md#recovery-after-data-loss-in-evolu)
- [Threat model](../threat_model.md) and [security gaps](../gaps.md)
- [Address labels, offline changes and backup](../user_story.md)
