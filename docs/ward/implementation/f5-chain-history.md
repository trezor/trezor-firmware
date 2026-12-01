# F5 Chain History Verification

## Architectural Overview

F5 defines the cryptographic transition format (`u32be` counters) and constant-memory backwards
chain verifier that proves a candidate `(counter, root)` descends strictly through wallet-authorized
transitions from the device's trusted head. Hosts store append-only transition records, while the
WARD Manager (WM) orders steps, retains only the latest step per wallet, and attests the current
head; only a wallet device holding the seed can authorize a valid transition.

### Core Invariants

- **Clarified counter & revert semantics (`u32be`):** All counters are unsigned 32-bit big-endian
  integers (`u32be`, checked against `u32::MAX` overflow).
  - A `commit` advances the counter by its exact change count ($1 \le \Delta \le 8$).
  - A `revert` advances the **WARD Manager counter by exactly $+1$** ($N_{\text{wm}} \to N_{\text{wm}} + 1$,
    so `to_counter - from_counter == 1` in the MVP transition wire format), while restoring an
    earlier verified `root_M` ($M < N_{\text{wm}}$). Consequently, the **effective counter jump**
    between the restored historical state $M$ (or an approving device's `stored_counter`) and the
    new head $N_{\text{wm}} + 1$ is **unbounded** ($N_{\text{wm}} + 1 - M \ge 1$; e.g., reverting to
    $M = 8$ when the WM is at $N_{\text{wm}} = 10$ advances the WM $10 \to 11$ and moves the
    approving device $8 \to 11$ carrying `root_8`)
    ([counter rules](../ward_transitions.md#why-commits-count-changes-and-reverts-count-one)).
  - *(Note: Because `AES-256-GCM` leaf sealing uses fresh 12-byte random nonces, applying identical
    changes one-by-one versus batched yields the identical final counter, though distinct ciphertext
    digests and roots.)*
- **All-or-nothing adoption:** The durable head moves only after a complete, verified walk (or
  verified `pending_revert_tag` match). Refused, timed-out, or interrupted walks mutate zero
  persistent state.

---

## F5.1 Implement authenticated transition records

A transition covers the wallet's public identifier, the from and to (counter, root), and a commit
or revert kind; the empty tree uses its fixed constant. The device produces over the same bytes a
**wallet authentication tag** (HMAC-SHA256, device-only key, the sole authority on state) and a
**publication signature** (Ed25519, bound to the current WM write session; in the MVP wardd checks
it) ([sessions](../ward_transitions.md#sessions)). Verifiers try both kinds in constant time.

Signing does not adopt: the device stays at the old head and clears freshness. Authorizing a revert
ends the write session; a new sync is required before anything else is authorized.

## F5.2 Implement complete chain verification and adoption

From the anchor (with a WM, the transition attested in this round, bound to the device's nonce),
walk backwards: request the record ending exactly at the running state, check the step size, verify
the tag, continue from its start. The first record must start at the attested predecessor; the walk
must land exactly on the stored counter and root. A one-step anchor needs only the tag.

Records of unaccepted writes cannot enter. A lower anchor is never adopted; the same counter with
another root is a fork needing a [rejoin](../ward_roll_forward.md#reverting-and-rejoining). Crossed
reverts are reported, not gated.

Adopt in order: settle queued changes against crossed tags, persist head and time, set freshness,
drop any session-only head, close the round. A cut between settling and persisting is a known gap
([settle, then save](../gaps.md#publication-and-reads)).

## F5.3 Add bounded history transfer and interruption handling

Each request names the exact state the next record must end at; replies may carry several records,
newest first, up to a fixed cap. The device keeps only the running state, revert count and crossed
tags matching open claims, so memory is constant. Nothing persists until the walk completes; the
round lives in the session, so a disconnect or power loss discards it, and a new sync replaces the
round and nonce. An interrupted walk restarts, never resumes from a saved cursor. Reply deadlines
bound a stalled host.

## F5.4 Offline and transport sync corner cases

| Situation | Device behaviour |
| --- | --- |
| WM unreachable, cached attestation of N | Verify the signature, then walk to M from the attested predecessor. By default N is a session-only read position shown with its signed date. |
| Same, persistence option on | Persist N without freshness; a missed revert can leave it on a discarded branch ([verified read](../threat_model.md#what-a-verified-read-means)). |
| Cached attestation in a live session | Refused. |
| MVP without WM | Chain alone decides; head always persisted. |
| Host behind the WM | Walk fails; stay at M ([data loss](../ward-trie.md#recovery-after-data-loss-in-evolu)). |
| Head below the stored one | Refused before any record. |
| WM attests below the device | Not adopted; report the WM is behind ([roll-forward](../ward_roll_forward.md#evidence-for-each-step)). |
| Same counter, other root | Fork; only a rejoin switches. |
| Revert between M and N | Accepted; reverts reported. |
| Publication reply lost | Stay at M; a queued change settles only when its own tag is crossed; lost races use the [retry path](../ward_transitions.md#competing-writers). |
| New write session after an unlanded write | The old authorization can no longer land; a read-only attestation leaves it valid. |

A head reached without a live attestation never sets freshness and never bases a write.

## Planned Post-MVP Extensions

- **Unbounded target jump in `TAG_REVERT` (`Option 1A`, [gaps.md](../gaps.md#3-recovery-availability-and-stranded-devices)):**
  Extend the `revert` wire format to bind `target_counter: u32be` ($M$, where `to_root == root_M`)
  into `T_body` and `K_auth`, allowing any secondary Trezor at `stored_counter <= M` to step its
  backwards walk directly from $(N_{\text{wm}} + 1, \text{root}_M)$ to $(M, \text{root}_M)$
  (verified with $M$'s cached WM receipt and `K_auth` link) without needing permanently lost Evolu
  records $M + 1 .. N_{\text{wm}}$.

## Related

- [WARD transitions and sessions](../ward_transitions.md)
- [Firmware freshness and durable heads](f6-freshness.md),
  [rollback and batching](f7-rollback-batching.md), and
  [WARD security gaps](../gaps.md)