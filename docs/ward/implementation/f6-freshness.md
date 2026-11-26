# F6 Firmware freshness and latest counter

Back to the [task index](index.md).

Chain history ([F5](f5-chain-history.md)) proves that a head descends from one the Trezor already
trusts. It does not prove that the head is current: a host can serve an older, genuine tree. F6
adds the second half. The device persists a trusted head for each passphrase wallet, and the WARD
Manager states, against a nonce the device has just minted, which transition reached its current
head. The device adopts that head only after wallet-authorized history connects it to the stored
one. Reads in the same session are then proven against the manager's current head, not merely
against a head that once existed. See
[what a verified read means](../threat_model.md#what-a-verified-read-means).

The subtasks build this up in layers. F6.1 stores the head. F6.2 verifies the manager's
attestation. F6.3 produces the device's own signature, which lets the manager accept a write. F6.4
combines an attestation with wallet history into an adoption and defines the freshness that reads
may claim. F6.5 lists the refusals that keep stale or replayed evidence out. F6.6 checks that the
storage writes and their order survive interruption. Throughout, the device trusts only its keys
and its stored head. The host is untrusted transport and storage. The manager is trusted for
ordering and freshness only: it sees counters and roots, never entries, and it could sign a root
the wallet never held.

## F6.1 Implement durable per-wallet trusted heads

**Responsibility.** For each passphrase wallet, keep the head the device last adopted: the change
counter, the root of the authenticated tree, and the manager's timestamp for that head when one is
known. Every proof, every chain walk and the anti-rollback floor start from this record.

**Design.** The device names a wallet locally by a 16-byte identifier derived with SLIP-21 from the
seed. Because the derivation depends on the passphrase, each hidden wallet gets its own record. The
identifier never leaves the device. A head record holds the identifier, the 32-byte root, a 4-byte
counter and an optional 8-byte manager timestamp. It is written as one storage value, and the
storage layer seals each value under the PIN-derived key. A fixed number of slots (eight) serves
all wallets. A record written before timestamps were kept reads as "no timestamp".

The empty tree and "no root" are different states. The empty tree is stored as a fixed stand-in
hash that is domain-separated from leaf and branch hashes. An all-zero root means "no root". "No
root" means "cannot verify", never "verified": a read with nothing to prove against is refused
instead of being reported as verified. A write is refused at every counter, zero included. An empty
tree accepts an insert without a witness, so treating "no root" as empty would let a host replace
the whole tree.

The head moves only by adoption ([F6.4](#f64-implement-synchronized-head-reconciliation)). With the
user's persistence option, or in the manager-free MVP, catch-up can also move it. A host never
supplies the stored value directly. Signing a write does not move it either: the device stays at M
until it adopts N. Everything else about synchronization lives in the session cache: the open
round, the attested step, the freshness indication, the manager head last seen, a provisional head
and pending user approvals. These end with the connection.

**Invariants.** Root and counter always come from the same adoption, because they share one value.
A record is matched on the full wallet identifier, so one wallet's head is never read under
another. The counter is the anti-rollback floor. It comes down only through a revert the user
approved for that exact transition, from the stored counter at the time of approval
([F7.4](f7-rollback-batching.md#f74-authorize-reverts-with-monotonic-counters)).

**Failure handling.** When every slot belongs to another wallet, adoption is refused and the wallet
can be used only offline. The device never evicts a head. Eviction would reset another wallet's
floor to zero and let a host serve it any older tree.

**Verification.** Unit tests cover the record layout, slot reuse, a full table, a legacy record
without a timestamp and two passphrases on one seed. Device tests adopt a head, restart, and check
that reads still prove against the same root and that no host message can set the head.

> **Conflict:** A revert the user approves while the manager is behind can lower the stored counter.
> The exception is bound to that exact transition. F7.4's title still says monotonic counters.

## F6.2 Implement nonce-bound WM attestation verification

**Responsibility.** Decide whether a statement is the manager's attestation of one specific
transition, for this wallet, answering the challenge this device just issued.

**Design.** When the host opens a sync round, the device mints a 32-byte random nonce and keeps it
in the session. Opening a round discards any unfinished one, so only the latest nonce can be
answered. The nonce exists before the host contacts the manager, so the manager must sign a value
it could not know in advance, and stockpiled attestations cannot be replayed. The device's reply
also reports its counter, so a host that lost a write's response can tell whether the write
landed. The root and the enrollment signature are included only at counter zero
([F6.3](#f63-sign-wallet-authorized-transitions-for-the-wm)).

The attestation is an Ed25519 signature over a fixed-width preimage: a domain string, a version
byte, the device nonce, the wallet's 32-byte public identity, the predecessor counter and root, the
successor counter and root, and an 8-byte manager timestamp. The wallet identity is the public key
of a SLIP-21 wallet signing key, so an attestation cannot be moved to another wallet. The manager
signs a transition, not a bare head: naming the predecessor lets the device fold the exact link
into the head and pin the first link of a chain walk. The version byte changes with every change of
meaning, even when the layout stays the same. The timestamp is the manager's clock at signing. The
manager keeps no time of its own records, so the timestamp of a later attestation of the same head
is later.

Before the signature is checked, the step must have a valid shape. A successor at counter zero must
be the genesis self-transition. Any other step advances by one to eight, which is the batch bound.
See
[why commits count changes](../ward_transitions.md#why-commits-count-changes-and-reverts-count-one).

**Keys.** The manager's public key is compiled into the firmware. Until a production key is
provisioned, release builds carry an all-zero placeholder and reject every attestation. Debug
builds also accept a published debug key, which the test manager uses. An all-zero key and an
all-zero signature are always refused: against the identity point, a signature whose R and S are
zero verifies any message.

**What it proves.** A verified live attestation says that the manager held this step as its head
when it answered this nonce. It does not say that the root belongs to the wallet: the manager signs
roots in the clear and could name one the wallet never held. Descent through wallet-authorized
links ([F6.4](#f64-implement-synchronized-head-reconciliation)) closes that gap. An attestation
checked against a stored nonce that the host supplies proves only historical acceptance. Catch-up
and recovery use it that way, never as freshness.

Once the signature verifies, the device records in the session the manager head it names, the
nonce it answered and the timestamp, even if a counter rule then refuses adoption. The timestamp is
signed but not checked against a clock, because the device has none. Replay protection is the job
of the nonce and the counter.

**Failure handling.** No open round, a missing field, a wrong length or a bad signature fails the
request. Nothing is persisted and the stored head is untouched.

**Verification.** Shared vectors with the host reference and the mock manager. Negative tests cover
an archived attestation during a live sync, another wallet's identity, another round's nonce, a
zero signature, a malformed genesis step, release-build rejection under the placeholder key, and
debug-key acceptance on debug builds only.

## F6.3 Sign wallet-authorized transitions for the WM

**Responsibility.** Let the manager accept a write only from a holder of this wallet's seed, only
inside the current write session, and only on top of its current head.

**Design.** One preimage describes a transition: a length-prefixed tag, the wallet identity, and the
predecessor and successor counters and roots. Both ends are named, so a link cannot be replayed
after a different predecessor, and every operand the manager acts on is inside the bytes it
verifies. Two authenticators cover the same bytes. A single path mints both, so they cannot name
different steps.

- The **wallet authentication tag** is an HMAC-SHA256 under a SLIP-21 key that only seed holders
  have. Other devices of the wallet use it to verify history ([F5](f5-chain-history.md)).
- The **public signature** is an Ed25519 signature under the wallet signing key over the preimage
  followed by the session nonce. The manager verifies it with the wallet identity alone, so no
  second per-wallet key has to be enrolled.

Tags separate a commit from a revert, which lets the manager apply a policy to demotions. The
predecessor check, not the tag, stops a replay. Enrollment has its own tag and carries no session
nonce. The manager-free MVP signs the same step under a host-facing tag that is never a manager
authorization.

**Sessions.** The session nonce is the device's nonce from its latest sync, the one the manager's
attestation answered. The manager never picks one. To open a write session, the host obtains the
manager's single-use challenge. The device signs a session-opening statement over the wallet
identity, that challenge and its own nonce. The manager verifies it under the wallet identity,
consumes the challenge and replaces the wallet's previous session. A read-only attestation leaves
the session in place ([sessions](../ward_transitions.md#sessions)). The device refuses to sign a
manager authorization until the session has seen a verified attestation.

The manager accepts a step only when its predecessor equals the manager's head (the predecessor
check), the step advances by one to eight, and the signature verifies under the session nonce it
holds. Every accepted step raises the counter, so one authorization moves the head at most once. A
new sync by any device of the wallet ends the session, together with every authorization minted in
it that has not landed. A restored manager has no session, so authorizations that a host held back
are refused. What the manager had accepted comes back by
[roll-forward](../ward_roll_forward.md#evidence-for-each-step).

**Enrollment.** The device signs enrollment only at counter zero. An enrollment signature proves a
head genuine, not latest. One issued at a later counter would let the first device to reach an
empty manager pin an older head, which is a cross-device rollback. The signature is not secret: a
wiped register can be enrolled again, but only at genesis.

**Freshness.** As soon as the device signs a step the manager may accept, it clears the session's
freshness indication. The manager may accept the step at any moment, and the device learns the
outcome only from its next sync. Until then, reads carry the dated warning and the next write needs
a sync ([from approval to adoption](../ward_transitions.md#from-approval-to-adoption)). Signing
persists nothing about the head. A lost race is handled separately, by the wallet-authenticated
retry token described under [competing writers](../ward_transitions.md#competing-writers).

**Verification.** Vectors for both authenticators and for the session-opening statement. Manager
tests: an authorization from a retired session is refused even if the head is unchanged, a wrong
predecessor is refused, a repeated authorization lands once, and enrollment above zero is refused.
Device tests: freshness is cleared after signing, and signing is refused without an attested
session.

## F6.4 Implement synchronized head reconciliation

**Responsibility.** Turn a verified attestation into an adopted head only when wallet history
connects it to the stored head, and define which freshness claim reads may make.

**Design.** After a round is attested, the host picks a route, and the device proves it.

- **One link.** The host supplies only the wallet authentication tag. Every operand comes from the
  attestation. The device accepts three outcomes: the same counter and root (nothing moves, but the
  session becomes fresh), exactly one link from the stored head (a write or a batch of up to
  eight), or the exact demotion the user approved. Anything else is refused, and the host must use
  the chain walk.
- **Chain walk.** Back from the attested head to the stored head
  ([F5.2](f5-chain-history.md#f52-implement-complete-chain-verification-and-adoption)). The first
  link must begin at the attested predecessor. If the histories diverged, the host needs a
  [rejoin](../ward_roll_forward.md#reverting-and-rejoining).
- **Manager behind.** An attested head below the stored counter is not adopted. The round records
  that the manager is behind, which enables roll-forward.

A head reached across a revert triggers an informational warning on the device.

**Adoption order.** Adoption is a fixed sequence:

1. Settle the wallet's pending claims against the transitions actually crossed, identified by their
   wallet tags.
2. Persist the head. The manager timestamp is stored only when the manager head seen in this
   session names the same counter and root.
3. Refuse if no slot is available.
4. Mark the session fresh.
5. Drop any provisional head and spend any demotion approval.
6. Close the round, so the attestation cannot be replayed into a second adoption.

**Freshness for reads.** A read is fresh only when this session adopted a manager-attested head and
has not signed a step since. The indication lives in the session, so every new session starts out
not fresh. Any other read carries a warning. When the manager's timestamp for the head is known,
the warning is dated: the read reflects no change since that time, and no revert. Otherwise it is
undated. Writes require freshness. On the wallet channel the host must sync first. On the
[service channel](f9-service-channel.md) the device drives one sync itself.

**Without a live manager.** The host can offer a head with a cached attestation
([catching up a second Trezor](../ward_manager.md#catching-up-a-second-trezor)). The device
requires all of the following:

- The session is not already fresh.
- The offered head is not below the stored counter.
- The signature verifies over the stored nonce the host supplies.
- The signed time is not earlier than the stored head's time, when the stored head has one.
- The walk lands on the stored head.
- At the stored counter, the root is the same.

Every head on a branch that a revert removed was attested before that revert. The timestamp floor
therefore keeps a device that adopted the revert, or anything after it, from ever reading on that
branch again. By default, the result is a provisional read position for this session only. It is
never fresh, and writes still derive from the stored head. A per-wallet option, enabled on a held
confirmation that names its cost and withdrawn without one, persists the head with its timestamp
and settles claims. Even then the session is not fresh. In the MVP without a manager, the chain
alone decides and the head is always persisted.

**Invariants.** A manager signature alone never moves the head. An adopted head descends through
wallet-authorized links from the stored head, or it is an exact transition the user approved.

**Failure handling.** Nothing is persisted until the whole proof checks out. An interrupted walk
leaves the stored head as it was. A disconnect drops the round, and the next session starts over.

**Verification.** The M < N catch-up, a fork at the same counter, a single link with the wrong
predecessor, demotion consent bound to the stored counter, the warning wording with and without a
timestamp, the persistence option on and off, and the MVP build.

> **Conflict:** Opening a sync round on the wallet channel does not clear the freshness indication,
> and roll-forward re-signs steps without clearing it, although the manager's head may move.

## F6.5 Reject stale counters, roots and attestations

**Responsibility.** Keep outdated state, replayed attestations and orphaned links from moving the
trusted head, and leave that head byte-for-byte unchanged when they are refused.

**Design.** The firmware makes these checks:

| Check | Refused |
| --- | --- |
| A live attestation verifies over the open round's nonce. A new round discards the previous one, and adoption closes the round. | An archived attestation, an answer to an earlier round, or reuse in a second adoption. |
| Adoption requires an attested round. | A single link, chain walk or rejoin without a fresh attestation. |
| Counter zero is the empty tree attesting itself, with no link into it. Other steps advance by one to eight. | Malformed genesis, zero-length steps and oversized steps. |
| An attested successor below the stored counter is not adopted. The only exemption is the exact demotion the user approved, from the counter it was approved at. | A manager register that went back, or an older head. The round reports that the manager is behind. |
| At the stored counter, the root must match. | Another tree at the device's own counter, in a single link or a catch-up. A walk that lands on another root is a fork. |
| A single link starts at the stored head. A walk's first link starts at the attested predecessor. Every link ends at the running counter and root before its tag is checked, and the walk lands exactly on the stored counter. | Orphaned links from writes the manager never accepted, and batch links that jump over the stop. |
| Each link's wallet tag verifies as a commit or a revert, compared in constant time. | Forged or relabeled history. |
| A cached attestation is not below the stored counter, verifies, and is not older than the stored head's time. It is refused in a fresh session. | Heads on a branch a revert removed, and walking a device back. |
| Claims settle by the verified wallet tags of crossed links, never by counter. | Treating another device's change as this device's write having landed. |
| On the service channel, the publication attestation names exactly the device's own step under a nonce minted for that publication. | An attestation of another step or of an earlier publication. |
| On the service channel, a manager head below the device's head fails the sync. | Adoption from a regressed manager. That channel has no roll-forward ([F9](f9-service-channel.md)). |

On the manager's side, a write authorization is bound to the session nonce and checked against the
predecessor. A new sync ends the session, so a delayed or held-back authorization lands at most
once and never after its session ends.

**Invariants.** Every refusal fails the request before any persistent write: before claims settle
and before the head is stored. A refusal changes only session state: the record of the manager head
last seen, after its signature verified, or the note that the manager is behind.

**Limits.** Within one manager history, every accepted step raises the counter, so a counter and
root pair names one occurrence. A restored manager can repeat a pair. A host can withhold accepted
changes after a restore. A device with no stored head accepts any genuine head. These are
[accepted limitations](../threat_model.md#accepted-security-limitations) and
[recovery gaps](../gaps.md#recovery-and-availability). Live attestation timestamps are not checked
against a clock.

**Verification.** A hostile host combined with a mock manager that signs arbitrary values. Every
row gets a negative test that asserts the refusal, a stored counter, root and timestamp that are
unchanged, and a session that is not fresh. See
[checking the trust boundaries](../ward_adversarial_testing.md).

## F6.6 Verify atomic updates and power-loss recovery

**Responsibility.** An interruption must never leave root and counter from different heads, lower
the floor, or strand a queued change. This subtask establishes that by design review and by fault
injection.

**What is persisted, and when.**

- **The head.** It is written on adoption and on a persisted catch-up, as one storage value with
  the wallet identifier, root, counter and timestamp. It is never written when a write is signed.
- **Offer claims.** When a queued change is handed to a host, the device files a claim. The claim
  names the record slot, the counter, the step's wallet tag and a commitment to the record's
  generation. A slot reused later is therefore never settled by mistake. The claim goes to flash
  before the record is flagged as offered and before anything leaves the device. A full claim
  journal refuses the offer. A batch checks that there is room for every claim before it files
  any. A failure while folding the batch raises before any claim exists
  ([F7.1](f7-rollback-batching.md#f71-implement-persistent-pending-edit-management)).
- **Settlement.** At adoption, before the head is written, each claim updates its record's flags
  and is then deleted. Freeing a record slot also drops that slot's claims.
- **Settings and pins.** The persistence option and the host pins are single values each.
- **Session-only state.** Rounds, freshness, the provisional head, the manager head seen, approvals
  and roll-forward progress are never persisted.

**Interruption points.**

- **Between filing a claim and flagging the record.** This leaves an unused claim, which is
  harmless. The reverse order could leave an offered record without a claim, which no later flush
  would ever see.
- **During settlement, before the head is written.** The old head remains, and the next session
  syncs and adopts again. A landed claim has already turned its record into a cached copy of a value
  that the next adoption includes. A claim that did not land has made its change offerable again.
  The window between settling and saving is a known gap: if the next adoption takes another branch,
  the two can disagree ([publication and reads](../gaps.md#publication-and-reads)).
- **During the head write.** The storage layer replaces a value by retiring the old item and
  appending a newly sealed one. A torn value fails the storage layer's authentication and is
  reported as a storage fault, not read as an older head. F6.6 must confirm that every cut point
  yields the old head, the new head or a detected fault. It must never yield a missing slot read
  silently as counter zero with no root, which would drop the floor.
- **After the head write.** The head is stored, and the session latches are lost anyway. The next
  sync finds the same counter and root and adopts trivially.
- **During a chain walk or a persisted catch-up walk.** Nothing is written until the walk is
  complete.
- **Disconnect or restart.** Session state is gone, so freshness never outlives the connection that
  established it.

Before anything moves, an unreadable claim record shows a warning. If the user declines, the
adoption aborts with every claim and flag untouched.

**Invariants after restart.**

- Root and counter belong to one adoption.
- The counter is not below its value before the cut, unless an approved demotion completed.
- Every offered record has a claim, and every claim names the record generation it was filed for.
- After a sync, each queued change has either landed once or become offerable again.

**Verification.** Emulator fault injection cuts power at each storage write of an adoption, an
offer, a batch flush, a persisted catch-up and a setting change. After a restart, a check confirms
the invariants, then a live sync converges with the manager. A storage-level test interrupts the
replacement of a sealed value at each flash write. Unit tests confirm that settlement precedes the
head write and that a claim precedes its offered flag.

> **Conflict:** Storage replaces a value by deleting it and appending a new one. A power cut in
> between probably ends in a storage fault rather than a clean old head. This needs confirming.

## Related

- [WARD Manager](../ward_manager.md) and
  [catching up a second Trezor](../ward_manager.md#catching-up-a-second-trezor)
- [Transitions and sessions](../ward_transitions.md#sessions) and
  [from approval to adoption](../ward_transitions.md#from-approval-to-adoption)
- [Recovering manager history](../ward_roll_forward.md)
- [What a verified read means](../threat_model.md#what-a-verified-read-means) and
  [accepted security limitations](../threat_model.md#accepted-security-limitations)
- [Security gaps](../gaps.md)
- [Checking the trust boundaries](../ward_adversarial_testing.md)
