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

Define the canonical fixed-width transition preimage and dual authenticators
([sessions](../ward_transitions.md#sessions)):

- **Canonical transition payload (`T_body`, 105 bytes):**
  `kind: u8 || ward_id: [u8; 32] || from_counter: u32be || from_root: [u8; 32] || to_counter: u32be || to_root: [u8; 32]`
  where `kind` is `0x01` (`commit`) or `0x02` (`revert`), and empty trees use the fixed constant
  `SHA-256(0x02)`.
- **Dual authenticators (minted atomically when authorizing a step):**
  1. **Wallet authentication tag (`HMAC-SHA256`):** Computed under the seed-derived, device-only
     key `K_auth` over `"WARD TRANSITION TAG v1" || T_body`. Session-independent so every device of
     the wallet can verify historical chains without knowing ephemeral WM session nonces.
  2. **Publication signature (`Ed25519`):** Computed under the wallet signing key (`ward_id`) over
     `"WARD WM STEP v1" || T_body || session_nonce`, binding the step to the active WM write session
     (`F6.3`). *(In manager-free MVP builds without a WM session, sign under a distinct domain tag
     `"WARD MVP STEP v1" || T_body` verified locally by `wardd`.)*
- **Step-size, overflow, & constant-time verification:**
  - Reject any transition where `to_counter <= from_counter` (preventing `u32` wraparound).
  - Compute candidate `commit` and `revert` HMAC digests using constant-time comparison
    (`ct_memcmp`).
  - Accept a `commit` tag iff $1 \le \text{to\_counter} - \text{from\_counter} \le 8$.
  - Accept a `revert` tag iff **`to_counter - from_counter == 1`** (rejecting any MVP `revert` tag
    with $\Delta \ne 1$).
- **Signing side effects:** Minting authenticators never advances `stored_head` and immediately
  clears session freshness (`SYNCED_FRESH -> POST_SIGN_STALE`). Authorizing a `revert` persists its
  `pending_revert_tag` in the wallet head slot (`F6.1`), closes the sync round, and terminates the
  write session (`-> UNSYNCED`), requiring a fresh sync before any subsequent authorization.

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

Bound memory usage and host stalls across arbitrarily long chains:

- **Chunked pull framing:** Each device request names the exact `cursor = (counter: u32be, root)`
  the next record must end at; host replies may bundle multiple contiguous transitions ordered
  newest-first up to a fixed record/byte cap.
- **Constant O(1) RAM:** Retain only `cursor`, `revert_count: u32`, and a compact bitmask of open
  local claim slots matched so far.
- **Volatile round lifecycle & timeouts:** Keep walk state strictly in volatile session memory
  bound to the active sync round. Disconnect, power loss, opening a new sync round, or exceeding
  per-request monotonic elapsed-time deadlines discards the walk with nothing persisted. Interrupted
  walks always restart cleanly from a new sync anchor, never from a saved cursor.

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