# F5 Chain history verification

Back to the [task index](index.md).

The Trezor stores one head per wallet: a counter, a root and, when a manager vouched for it, the
manager's signed time. A newer head is adopted only after the device has verified every transition
between it and the stored head. The host keeps the transitions, the manager attests which head is
current, and only a device of the wallet can say that a step was taken. Chain history is what turns
a manager's signed root, or a head a host names in the MVP, into a statement about the wallet's own
state.

F5.1 defines the authenticated transition record. F5.2 walks a chain of records back from a
proposed head to the stored head and adopts it. F5.3 moves that history across the wire in bounded
pieces and keeps the device safe when a walk is cut off. F5.4 covers what happens when the device,
the replica or the manager was offline. F5.5 tests the walk against missing, reordered and forged
links. All five follow the wallet's
[counter rules](../ward_transitions.md#why-commits-count-changes-and-reverts-count-one).

## F5.1 Implement authenticated transition records

**Responsibility.** Bind each step of a wallet's history to the wallet, to both of its ends and to
its kind, so that only a seed holder can produce it.

**Design.** A transition names the wallet's public identifier, the starting counter and root, and
the resulting counter and root. The empty tree uses a fixed stand-in root, so every operand has a
fixed width. A length-prefixed kind tag says whether the step is a commit or a revert. The device
authenticates these bytes twice in one operation, so the two results always name the same step:

- **The wallet authentication tag** is HMAC-SHA256 under the device-only transition key. Every
  device of the wallet can verify it, and nobody else can make one. It is the sole authority on
  state.
- **The publication signature** is Ed25519 under the wallet's signing key over the same bytes. In
  the manager build it carries its own tag and the current session nonce, so the manager can check
  the writer and the [predecessor](../ward_transitions.md#sessions). In the MVP it carries a host
  step tag and no nonce, so wardd can refuse a write that no device of the wallet made.

A commit advances the counter by the number of changes it carries, one to eight. A revert advances
it by one. Verifiers enforce only the one-to-eight bound.

**Invariants.** Both ends are inside the authenticated bytes, so a record cannot be replayed after
a different predecessor. A verifier tries both kind tags and reports which one matched. A record
valid under neither is refused. Tags are compared in constant time. The device never adopts its own
record when it signs it. It stays at the old head and drops its freshness latch until a later sync
proves where the manager is.

**Failure handling.** Records live only on the host, which keeps each one with its encrypted
entries. Losing one loses that step for every device, as described in
[recovery after data loss in Evolu](../ward-trie.md#recovery-after-data-loss-in-evolu).

**Verification.** Shared vectors fix the authenticated bytes and both tags against the host
reference.

## F5.2 Implement complete chain verification and adoption

**Responsibility.** Adopt a proposed head only when an unbroken chain of wallet-authenticated
records leads from it to the stored head.

**Design.** The anchor is the head to be adopted. In the manager build it is the transition the
manager attested in this sync round, bound to the device's fresh nonce. The walk runs backwards. It
asks the host for the record ending at the anchor, checks that the record ends exactly there, checks
the step size, and only then verifies the tag. The record's starting state becomes the new running
state, and the walk repeats. The first record must start at the predecessor the manager signed. The
walk must land exactly on the stored counter, and the root it reaches must equal the stored root.

Walking backwards pins each record's end to a state that is already established, ultimately by the
manager's signature. A record kept from a write the manager never accepted, such as the losing side
of a race, ends at a state off the path and cannot enter. When the anchor is a single step from the
stored head, the host supplies only that step's tag, and the operands come from the attestation.

Adoption follows a fixed order. First, queued changes are settled against the tags actually
crossed, never against a counter. Then the head is persisted with the manager's time, the
freshness latch is set and any head caught up to without the manager is dropped. Last, the round
is closed so its attestation cannot be replayed.

**Invariants.** An anchor below the stored counter is never adopted through this path. Landing on
the stored counter with a different root is a fork. Switching branches requires the user's
[rejoin](../ward_roll_forward.md#reverting-and-rejoining). Reverts crossed are counted, and the
user is told afterwards. That warning informs and does not gate, because the revert was already
approved on another device.

**Failure handling.** Any refused record aborts the walk and leaves the stored head unchanged. If
the device has no free head slot for the wallet, adoption fails rather than leave the wallet
without a root. Power loss between settling and persisting the head is a known gap, listed under
[queued changes](../gaps.md#publication-and-reads).

**Verification.** Positive walks of one record, many records, batches and reverts. Negative walks
appear in F5.5.

> **Conflict:** Queued changes are settled before the adopted head is saved. A power cut in between
> leaves them inconsistent ([queued changes](../gaps.md#publication-and-reads)).

## F5.3 Add bounded history transfer and interruption handling

**Responsibility.** Carry a history of any length to the device with bounded memory per exchange,
and keep the stored state safe when the exchange stops partway.

**Design.** Each request from the device names the exact counter and root the next record must end
at. The host may answer with several records, ordered from newest down. The device verifies them
one at a time, refuses a reply with no records, and refuses a reply above a fixed cap set
comfortably above what fits in one message buffer. Batching carries no security content, because
every record is pinned to the running state. The device keeps only the running state, the revert
count and the crossed tags it needs. On the dedicated service channel it keeps only the tags that
match its open claims, so memory stays constant. The wallet channel currently keeps every crossed
tag, which grows with distance. Filtering by open claims there too keeps memory bounded. The
total distance is limited only by the counter gap.

**Interruption.** Nothing is persisted until the walk completes and adoption starts. The sync
round lives in the session cache, so a disconnect or power loss discards it together with the
partial walk. The stored head, its time, the cached entries and the claim journal are unchanged. If
the host fails partway within the same session, the attested round stays open, and the host can
start the walk again from the anchor. A new sync replaces the round and its nonce, so a stale
attestation cannot be finished later.

Recovery restarts the walk rather than resuming from a saved cursor. A saved midpoint would only be
trustworthy together with its anchor's attestation, and checking a record costs one HMAC, so a
restart is cheap and leaves no partially trusted state in flash.

**Failure handling.** A stalled host is bounded by the device's reply deadlines. A walk that cannot
continue reports that the host cannot supply the chain, and the device stays at its stored head.

**Verification.** Walks are cut after every exchange, by disconnect and by power loss, and the
stored head and claims are then compared byte for byte with their earlier values.

> **Conflict:** The plan says resume. The device keeps nothing between sessions mid-walk, so an
> interrupted walk restarts from the stored head under a new sync.

## F5.4 Offline sync corner cases

**Responsibility.** Define what the device does when it, the replica or the manager was out of
touch, so that no path moves the stored head without the evidence the deployment requires.

**Design.** Three routes move a head. A live sync adopts a head the manager attested for this
round (F5.2). Catch-up follows the wallet's own chain to a head that the host names. In the
manager build, catch-up requires a cached manager attestation of that head. In the MVP it requires
none. Recovery after a manager restore is covered by [roll-forward](../ward_roll_forward.md).

| Situation | What the device does |
| --- | --- |
| Manager unreachable, cached attestation of head N | Verifies the signature over the cached nonce before asking for any record. Refuses a signed time earlier than the stored head's. Walks back exactly to its stored head M. By default N becomes a read position for this session only, shown with the signed date. The stored head stays at M and writes still need a live sync. |
| Same, with the user's per-wallet persistence option on | Persists N with its signed time but stays offline. A device that missed a revert can advance along the discarded branch and later needs a revert once the manager is back. See [what a verified read means](../threat_model.md#what-a-verified-read-means). |
| Cached attestation offered during a live session | Refused. A live head already supersedes it. |
| A stored head without a signed time | Has no time floor, because the head was adopted before times were kept. |
| MVP without a manager | The chain alone decides and the head is always persisted. This is how the stored head moves at all, including after the device's own writes. A host can still withhold a later change or a competing branch. |
| Replica behind the manager | The host cannot supply records up to N, so the walk fails and the device stays at M. See [recovery after data loss in Evolu](../ward-trie.md#recovery-after-data-loss-in-evolu). |
| Host offers a head below the stored one | Refused before any record is checked. |
| Manager attests a head below the device's | Not adopted. The device reports that the manager is behind, and [roll-forward](../ward_roll_forward.md#evidence-for-each-step) may follow. |
| Same counter, different root | Refused as a fork. Only a rejoin can switch branches. |
| A revert lies between M and N | Accepted as descent. The device counts and reports the reverts. Counter differences across it no longer equal change counts. |
| Publication reply lost | The device stays at M. The next sync reports its counter, so the host can tell whether the write landed. The queued change settles only when its own tag is crossed. Another writer reaching the same counter leaves it pending and offered again. A lost race goes through the [retry path](../ward_transitions.md#competing-writers). |
| Write authorized, then a new sync | The new sync ends the manager session, and the unlanded authorization can no longer be accepted. |
| No free head slot for a new wallet | Adoption fails, and the wallet can be used only from its offline cache. |

**Invariants.** A head caught up to without a live attestation never sets the freshness latch and
never serves as the base of a write. Any attested adoption drops it. The time floor holds because
every head on a branch removed by a revert was attested before that revert.

**Failure handling.** A session-only head disappears at the end of the session. The next live sync
walks from the stored head again.

**Verification.** Each row is an emulator scenario on both builds, with the manager stopped,
restored or racing, and the replica truncated.

> **Conflict:** A live walk checks that its first link starts at the predecessor the manager
> attested. Catch-up to a cached attestation verifies the signature but does not compare the first
> link with the signed predecessor.

## F5.5 Test missing, reordered and forged transitions

**Responsibility.** Show that no manipulation of the history moves the stored head, and that every
refusal leaves the trusted state exactly as it was.

**Design.** A host-side generator builds valid histories with single commits, batches up to eight
changes, reverts, forks and lost races, using the host reference's derivations. A mutator then
damages each history and drives the device through the wallet channel and the service channel.

**Coverage.**

- **Missing:** a gap in the middle, a truncated tail, an empty reply and a replica behind the
  manager.
- **Reordered:** records out of order within a reply or across replies, and a record that does not
  end at the requested state.
- **Forged:** a changed counter or root, a commit relabelled as a revert or the reverse, a tag from
  another passphrase wallet, and a step of zero or more than eight.
- **Misplaced:** a first record that does not start at the attested predecessor, a batch that jumps
  over the stored counter, an orphaned record from a lost race, and a fork at the stored counter.
- **Stale evidence:** a cached attestation below the time floor, an attestation replayed into a
  later round, and an anchor below the stored head.
- **Excess:** a reply above the record cap.

**Invariants checked.** After every refused case, the stored counter, root and time, the cached
entries and the claim journal are byte-identical to their earlier values, and no freshness latch is
set. After every accepted case, the reported revert count and settled claims match the generator's
history.

**Verification.** Results join the [adversarial checks](../ward_adversarial_testing.md) and the
[verification coverage](../ward_testing.md).

## Related

- [Transitions and sessions](../ward_transitions.md)
- [Catching up a second Trezor](../ward_manager.md#catching-up-a-second-trezor)
- [Recovering manager history](../ward_roll_forward.md)
- [Recovery after data loss in Evolu](../ward-trie.md#recovery-after-data-loss-in-evolu)
- [Threat model](../threat_model.md)
- [Security gaps](../gaps.md)
