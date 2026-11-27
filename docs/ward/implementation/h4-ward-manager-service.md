## High-level design

The **WARD Manager** orders wallet-authorized state transitions and attests the latest head per
wallet. It runs as an independent process inside **Suite Sync**—sharing HTTP hygiene, PostgreSQL,
health/metrics, and ingress (clearnet and Tor) with the Quota Manager—while implementing the exact
wire semantics and signed preimages of the reference Python/`wardd` manager (discarding the
uncommitted Suite Sync prototype protocol).

### Core invariants & trust boundary

- **Ordering & freshness only:** Sees `ward_id` (32-byte SLIP-21 Ed25519 public key), counters,
  Merkle roots, signatures, and session timing—never entries, entry keys, or wallet authentication
  tags ([threat model](../threat_model.md#what-each-party-learns)). Full history lives in `wardd`
  via Evolu; the manager persists **only the latest step**.
- **Single-state guarantee & `ownerId` rotation:** Wallet state is keyed exclusively by the
  immutable `ward_id`, completely decoupled from mutable Evolu `ownerId` relay partitions. Rotating
  `ownerId` neither creates a second register nor resets the counter (`INSERT ... ON CONFLICT DO
  NOTHING` at genesis). To prevent split-brain relay views, active `ownerId` rotation is committed
  as a serialized WARD state transition (`N -> N+1`) under the wallet's row lock, and `wardd`
  carries baseline state plus recent manager attestations into the new `ownerId` so devices preserve
  chain and [roll-forward](../ward_roll_forward.md) continuity.
- **Durability before signing:** Transitions commit to the primary database (synchronously
  replicated to failover standbys) *before* any signature is produced ([H4.9](#h49-implement-backup-restore-and-stale-instance-protection)).
  Read-only replicas serve aggregate metrics only; unready or stale-generation instances sign
  nothing ([H4.1](#h41-build-service-routing-configuration-and-health-checks)).
- **Monotonicity & outcome separation:** Within one database history, `head_counter` strictly
  increases (`1..8` per advance). Responses strictly separate **Conflict** (stale predecessor;
  triggers device retry), **Refusal** (invalid auth, retired session, or bad shape), and
  **Unavailable** (DB error, timeout, or HTTP 429 rate-limit—preserving device heads with a
  freshness warning) ([H4.3](#h43-prevent-conflicting-head-updates), [H4.10](#h410-deploy-staging-with-health-metrics-and-limits)).

### State & protocol summary

| State / Table | Key | Persisted Fields | Lifecycle & Rules |
| --- | --- | --- | --- |
| **Register** ([H4.2](#h42-persist-wallet-heads-and-transition-history)) | `ward_id` | `pred_counter`, `pred_root`, `head_counter`, `head_root` | Enrolled at `0 -> 0` (canonical empty-tree hash). **No timestamps or history rows.** |
| **Challenges** ([H4.7](#h47-implement-head-nonce-rotation-and-recovery-generations)) | `ward_id` | 32B random challenge, `generation`, short expiry | Single-use; consumed atomically in one statement or under wallet row lock. |
| **Sessions** ([H4.7](#h47-implement-head-nonce-rotation-and-recovery-generations)) | `ward_id` | `device_nonce`, `generation` | Opening a session replaces prior session, invalidating unlanded writes from other devices. |
| **Generation** ([H4.9](#h49-implement-backup-restore-and-stale-instance-protection)) | Singleton | Monotonic integer (`generation`) | Matched against instance config on readiness and signing; incremented on DB restore. |

- **Verified wallet statements ([H4.4](#h44-verify-wallet-transition-signatures)):** Strict canonical
  Ed25519 verification under `ward_id` for (1) **Enrollment** (`0 -> 0`), (2) **Session opening**
  (`ward_id + challenge + device_nonce`), and (3) **Advance** (commit/revert tag + `pred/succ`
  counters and roots + active `session_nonce`).
- **Attestations & retries ([H4.5](#h45-sign-fresh-challenge-bound-head-attestations), [H4.6](#h46-expose-ordered-history-and-idempotent-retries)):**
  Fixed-width preimages bind `pred -> head` to the caller/session nonce and manager clock time read
  at signing. Challenges, enrollments, read-attestations, and exact-repeat advances within the same
  session are idempotent; consumed session-opening proofs are refused.
- **Keys & recovery ([H4.8](#h48-provision-service-signing-and-firmware-trust-keys), [H4.9](#h49-implement-backup-restore-and-stale-instance-protection)):**
  Production signing keys live in KMS/HSM (never debug or text seeds; fail-closed startup), with
  public keys compiled/pinned in firmware and `wardd`. After a database restore, bumping
  `generation` purges stale sessions so devices at higher counters safely roll the register forward.
  
# H4 WARD manager service

**Depends on:** [H2.4](h2-host-trie.md#h24-match-host-roots-and-proofs-against-firmware)

The WARD Manager orders wallet-authorized changes and attests the head it holds. For each wallet it
keeps one register: the current head and the step that reached it. It accepts a transition only
when the transition starts at that head (the predecessor check) and the wallet signed it for the
active write session. On request it signs the step that reached its head, bound to a nonce the
device has just minted, and dates the signature with its clock. See the
[WARD Manager](../ward_manager.md) and [transitions and sessions](../ward_transitions.md).

The manager is an extension of the Quota Manager in the Suite Sync repository. Both live in one
codebase and share the HTTP server setup, request hygiene, the PostgreSQL database and its
migrations, the health and metrics processes, the container image and the deployment overlays. The
manager runs as its own process and deployment beside the Quota Manager, the Evolu relay and the
metrics service, behind the same public host. It also reuses two Quota Manager patterns. The Quota
Manager issues a short-lived single-use challenge that a Trezor signs to register; the manager
issues a single-use challenge per wallet that a Trezor signs to open a write session. The Quota
Manager keys quota to a device public key; the manager keys its register to the wallet's public
identity. Two things are new. The manager holds a signing key that firmware trusts, and its database
is a security record: a register that goes back is a [restore](../ward_roll_forward.md) that
devices must detect and repair.

The manager is trusted for ordering and freshness only. It sees ward ids, counters, roots,
signatures and session timing, never entries or entry keys
([what each party learns](../threat_model.md#what-each-party-learns)). A compromised manager can
sign a root the wallet never held, refuse or delay service, choose which competing writer wins,
present a restored register, and give a device with no stored head an old head as current. It
cannot forge a wallet authorization, read or change an entry, or move a device's stored head
without wallet-authorized history that descends from it ([F6](f6-freshness.md)).

**What exists.** Two implementations exist, and neither is the production service. The development
manager in the Suite repository speaks the current protocol: enrollment, challenges, session
opening with a device proof, attestation of the step under the device nonce, advance with commit
and revert authorizations, and a head query. It runs inside wardd or as its own process. That
process serializes every request, saves each change to a file and flushes it before it answers, and
rolls its memory back when a save fails. A prototype in the Suite Sync repository is uncommitted
local work. It reuses the Quota Manager's server setup and database and keeps one row per wallet.
It speaks an earlier protocol: it signs the counter and root the host supplies, verifies no wallet
signature, has no enrollment or sessions, stores an update time in each row, reports no health,
and falls back to the published debug key.

**Decision.** The Suite Sync manager reimplements the reference manager: the Python manager the
firmware device tests run against, whose behavior the development manager in wardd mirrors. Its
behavior, wire semantics and signed preimages are the specification, and its test scenarios become
the acceptance tests ([H4.11](#h411-run-concurrency-failure-and-restore-acceptance-tests)). The
prototype's protocol is dropped, not extended. The Quota Manager supplies only the service around
it: server setup, database, health, metrics and deployment.

## H4.1 Build service routing configuration and health checks

**Responsibility.** Run the manager as a separate Suite Sync process, route public traffic to it,
configure it so that a mistake fails closed, and report whether it can serve.

**Design.** The manager has its own composition root, process entry, port and deployment, built
from the Quota Manager's image. It reuses the Quota Manager's server setup: the permissive origin
policy (Suite can be self-hosted), the client-version ban, input sanitizing, schema validation and
the error handler. Routes are versioned and scoped by wallet. They cover the head query, the
challenge, enrollment, session opening, read-only attestation and advance, as the development
manager does today. The ingress adds a path prefix on the existing public host, so Suite reaches the
manager the way it reaches the Quota Manager, over clearnet or Tor. Fields have fixed sizes, so a
small body limit and exact length checks run before storage or signature code.

Configuration is required, not defaulted. The database settings, the signing key reference, the
expected public key and the server environment must be present. A production server refuses to
start without a provisioned key and refuses the debug key
([H4.8](#h48-provision-service-signing-and-firmware-trust-keys)). Today the prototype silently uses
the debug seed when no key is configured.

The health process separates liveness from readiness. An instance is ready when the primary
database answers, migrations are complete, the signing key is loaded and its public key matches the
expected one, and the instance generation matches the database
([H4.9](#h49-implement-backup-restore-and-stale-instance-protection)). The shared health state
today tracks only the relay and the Quota Manager, and the prototype passes a no-op. It needs a
manager entry. A failed save marks the instance unready.

**Invariants.** Registers are read and written only on the primary database, never through the
read-only host the metrics service uses. An instance that is not ready signs nothing.

**Failure handling.** A database outage returns a service-unavailable error. wardd reports that as
"manager unavailable", distinct from a refusal or a conflict. The device keeps its stored head, and
its reads carry a dated or undated warning
([freshness for reads](f6-freshness.md#f64-implement-synchronized-head-reconciliation)).

**Verification.** A production configuration without a key, with the debug key, or with a key
that does not match the expected public key refuses to start. Probe tests cover database loss. A
contract test runs the Suite host client against the service.

## H4.2 Persist wallet heads and transition history

**Responsibility.** Durably keep, for each wallet, what the manager needs to enforce ordering and to
sign attestations: the current head and the step that reached it.

**Scope.** The design keeps only the latest step at the manager ([WARD
Manager](../ward_manager.md)). History lives with wardd: every transition travels through Evolu with
its wallet authentication tag, and wardd keeps each signed manager record it receives. This subtask
therefore persists the latest step. A history table at the manager would add no security, because
devices verify history through what wardd holds, and it would add retention and privacy cost.

**Design.** One row per wallet, keyed by the 32-byte wallet public identity. The row holds the
predecessor counter and root and the head counter and root. Enrollment creates the row with the
genesis self-transition at counter zero. Roots are stored in preimage form, so the empty tree is the
fixed stand-in hash and never a missing value that could mean "no root". The row holds no time. The
manager signs with its clock at signing time, and wardd stores the signed records
([F6.2](f6-freshness.md#f62-implement-nonce-bound-wm-attestation-verification)). The prototype row
today holds a counter, a root and an update time. It lacks the predecessor, and the time must go.

The manager deliberately does not persist earlier steps, acceptance records, wallet tags, entries,
host identities or times. Challenges and sessions live in separate tables. They are not part of the
register and must not survive a restore
([H4.7](#h47-implement-head-nonce-rotation-and-recovery-generations)). Operational logs record each
decision (enrolled, accepted, conflict, refused) for diagnosis. They are never a source of truth and
never served to clients.

**Invariants.** A row changes only by enrollment or an accepted advance. Within one database
history the head counter never decreases. Both ends of the step change in one statement of one
transaction.

**Failure handling.** A failed write rolls the transaction back, so nothing is signed and the
caller sees the manager as unavailable.

**Verification.** Migration tests on an empty and a populated database. Round-trip tests for the
empty tree, genesis and a batch step. A schema check that the register has no time column.

**Open questions.** An append-only acceptance log could help forensics after a restore, but only
if stored apart from the database backups. It would keep ward ids and roots for longer.

> **Conflict:** The plan asks the manager to persist transition history. The design keeps only the
> latest step at the manager, and wardd keeps the history. The Suite Sync prototype also stores an
> update time, which the design rules out.

## H4.3 Prevent conflicting head updates

**Responsibility.** Accept at most one successor per head, so that along the manager's history each
counter names one state ([transitions](../ward_transitions.md)).

**Design.** An advance runs in one database transaction. It locks the wallet's row, verifies the
wallet signature under the session nonce ([H4.4](#h44-verify-wallet-transition-signatures)),
compares the submitted predecessor counter **and root** with the stored head, and checks the shape:
the step advances by one to eight. It then writes the new row with the old head as predecessor,
commits, and only then signs the acceptance record
([H4.5](#h45-sign-fresh-challenge-bound-head-attestations)). The row lock serializes advances for
one wallet across concurrent manager processes. The development manager serializes in one process instead, which
does not hold once the Quota Manager's multi-process deployment pattern applies. The prototype already
locks the row, but compares counters only, expects exactly one step, and needs both roots and the
batch bound.

Three outcomes stay distinct, because wardd and the device act on them differently. A **conflict**
means the predecessor is not the head; the answer names the head counter, and wardd treats it as a
lost race that the device resolves with its retry token
([competing writers](../ward_transitions.md#competing-writers)). A **refusal** means a bad
signature, a retired session or a malformed step. **Unavailable** means the manager could not
decide.

Enrollment inserts a row only if none exists. A second enrollment of the same wallet changes
nothing and succeeds. Ordinary enrollment never replaces a lost register at a later counter.

**Invariants.** One successor per head within one database history. Every acceptance raises the
counter. The register never moves without a verified wallet authorization.

**Failure handling.** A lock timeout or serialization failure is retried once inside the service,
then reported as unavailable. A response lost after commit is covered by
[H4.6](#h46-expose-ordered-history-and-idempotent-retries).

**Verification.** Parallel submissions of different successors from one head, under one session and
spread over two instances: exactly one lands and the others get a conflict. A same-counter step with
a different predecessor root is refused.

**Open questions.** The development manager runs the predecessor check before the session check, so
an unauthorized caller learns the head counter from a conflict. The head query already reveals it.
Verifying the signature first is proposed for uniform refusals.

## H4.4 Verify wallet transition signatures

**Responsibility.** Accept a transition only when a holder of the wallet's seed authorized it for
the current write session, and accept enrollment only at genesis.

**Design.** The ward id is the Ed25519 public key of a SLIP-21 wallet signing key. The manager
therefore verifies every wallet statement with the ward id alone, and no second per-wallet key is
enrolled ([F6.3](f6-freshness.md#f63-sign-wallet-authorized-transitions-for-the-wm)). It checks
three statements.

- **Enrollment** is the genesis self-transition at counter zero under an enrollment domain tag. It
  carries no session nonce and is not secret, so a wiped register can be enrolled again, but only at
  genesis.
- **Session opening** covers a domain string, the ward id, the manager's challenge and the device's
  nonce ([H4.7](#h47-implement-head-nonce-rotation-and-recovery-generations)).
- **Advance** covers a length-prefixed commit or revert domain tag, the ward id, and the predecessor
  and successor counters and roots, followed by the session nonce the manager holds. The manager
  tries the commit tag, then the revert tag, and reports which one matched.

Every operand the manager acts on is inside the bytes it verifies. A host may name the session it
believes is current. That hint only explains a refusal and is never verified against. The verifier
must be strict: exact lengths, canonical encodings, and refusal of the all-zero signature and of
small-order keys. The manager-free MVP signs steps under a separate host-facing tag that the manager
never accepts.

The manager cannot check the wallet authentication tag, which is a keyed hash only seed holders can
verify. It may accept a step whose tag is invalid, and other devices then cannot verify that history
([chain evidence gap](../gaps.md#publication-and-reads), accepted).

**Invariants.** An authorization from a retired session fails even when the head is unchanged. A
commit signature never verifies as a revert, or the reverse.

**Failure handling.** Each failure is a refusal that names its cause without echoing secrets.

**Verification.** Shared vectors with the firmware and the Suite host reference for all three
statements. Negative tests: wrong tag, another ward id, swapped ends, a retired session nonce, the
MVP host tag, a zero signature, enrollment above zero.

**Open questions.** The design says tags let the manager apply a policy to demotions. The
development manager applies the same rules to both. Requiring a revert to advance by exactly one,
as the firmware does
([F7.4](f7-rollback-batching.md#f74-authorize-reverts-with-monotonic-counters)), is proposed.

> **Conflict:** The Suite Sync prototype signs the counter and root the host sends, never checks a
> wallet signature, compares counters only and accepts single steps only. Its signature formats are
> older than the firmware accepts. Resolved by the decision above: the manager reimplements the
> reference manager instead of extending the prototype.

## H4.5 Sign fresh challenge-bound head attestations

**Responsibility.** Sign the step that reached a wallet's head, bound to the device's fresh nonce,
so the device can treat that head as current for its session.

**Design.** The preimage is fixed-width
([F6.2](f6-freshness.md#f62-implement-nonce-bound-wm-attestation-verification)): a domain string, a
version byte, the device nonce, the ward id, the predecessor counter and root, the head counter and
root, and an 8-byte time read from the manager's clock at signing. The manager signs a step, not a
bare head, so the device can pin the first link of a chain walk. The version byte changes with every
change of meaning. The manager signs on three occasions:

- **Session opening.** After the proof verifies and the challenge is consumed, it signs the head
  under the new session nonce.
- **Read-only attestation.** It signs the head under a caller's nonce and leaves the session in
  place.
- **Acceptance record.** After an advance commits, it signs the new step under the session nonce.
  wardd keeps it as the manager record that
  [roll-forward](../ward_roll_forward.md#evidence-for-each-step) and reverts need.

The manager signs only what its register holds, read in the same transaction that locked or
committed it. It never signs a counter or root a host supplied. The prototype does exactly that,
over an earlier preimage that current firmware rejects, so its signing path is replaced.

The manager does not judge nonces. Freshness belongs to the device, which accepts only the nonce of
its open round. An attestation under any other nonce proves historical acceptance only. Time comes
from a synchronized clock and is never stored. A later attestation of the same head therefore
carries a later time.

**Invariants.** Nothing is signed for a wallet without a row. Nothing is signed before the state it
names is durable ([H4.9](#h49-implement-backup-restore-and-stale-instance-protection)).

**Failure handling.** A signer error fails the request after commit. The advance has landed, and
the host learns it on the next sync.

**Verification.** Vectors bit-identical with the firmware verifier and the Suite host reference.
Device tests: an archived attestation fails a live sync, and release firmware rejects debug-key
signatures.

**Open questions.** Read-only attestation and the head query need no proof. Anyone who knows a ward
id can poll the counter and root. Rate limits apply
([H4.10](#h410-deploy-staging-with-health-metrics-and-limits)); requiring a proof is open. Clock changes affect the dates the user sees.

> **Conflict:** The Quota Manager checks and deletes a challenge in two statements, so two
> concurrent requests can both pass. The manager needs a single-step consume.

## H4.6 Expose ordered history and idempotent retries

**Responsibility.** Make every manager answer safe to repeat, and make sure a lost response never
moves a head twice or hides whether a step landed.

**Plan wording.** The manager keeps only the latest step, so it cannot expose an ordered history.
wardd serves ordered history from Evolu: wallet-tagged transitions with the manager's signed
records, matched against firmware roots
([H2.4](h2-host-trie.md#h24-match-host-roots-and-proofs-against-firmware)). The manager exposes its
head and, in every attestation, the step that reached it. This subtask therefore covers idempotent
retries only.

**Design.** Each operation has a defined retry behavior.

| Operation | Repeated |
| --- | --- |
| Challenge | Returns the outstanding challenge until it is consumed. |
| Enrollment | No change; succeeds while the row exists. |
| Session opening | Refused: the challenge was consumed. The host fetches a new challenge, and the device signs again in a new sync. |
| Read-only attestation | Signs again under the given nonce. |
| Advance, same step, same session | Proposed: if the submission equals the stored latest step and verifies under the current session, it succeeds with a fresh acceptance record. Nothing moves. |
| Advance after the head moved on, or in a later session | Conflict or refusal. |

Today the development manager answers a repeated advance with a conflict. The prototype treats an
exact repeat as success. The proposed rule restores the lost acceptance record while the step is
still the latest. Once the head has moved past it, the manager can no longer produce a record of
that step. wardd should therefore keep every attestation it obtains
([H5.2](h5-wardd-online-sync.md#h52-persist-candidates-before-wm-publication-and-finalization)).
An attestation of head N names the step from M to N and serves as its record, dated later
([recovery date gap](../gaps.md#recovery-and-availability)).

A host that lost a response learns the outcome from the next sync. The device reports its counter,
the attestation names the step at the head, and the device settles its claims by wallet tags, never
by counter ([F7.3](f7-rollback-batching.md#f73-implement-batch-confirmation-and-cancellation)).

**Invariants.** A retry never moves a head. Each authorization moves a head at most once, because
every acceptance raises the counter.

**Failure handling.** A lost record for an older step stays lost
([missing data gap](../gaps.md#recovery-and-availability)).

**Verification.** Drop the response after commit and retry: one advance and a valid record. Retry
after another advance: conflict. Retry after a new session: refusal.

> **Conflict:** The plan asks for ordered history, which wardd serves instead. The development
> manager answers a repeated advance with a conflict, while the prototype signs it again.

## H4.7 Implement head nonce rotation and recovery generations

**Responsibility.** Bind write authority to the device's latest sync, end that authority when
another session opens or the register is restored, and keep restored state from accepting old
authorizations.

**Plan wording.** The head nonce was removed from the design. The manager no longer issues a nonce
per head. A write session opens when the Trezor signs the manager's single-use challenge together
with its own fresh nonce, and every write authorization is bound to that nonce
([sessions](../ward_transitions.md#sessions)). "Head nonce rotation" therefore becomes challenge
issuance and session replacement. "Recovery generations" becomes the mechanism that ends sessions on
restore. Neither appears in a signed preimage.

**Design.** A challenge is 32 random bytes per wallet. Opening a session verifies the proof under
the ward id, consumes the challenge, installs the device nonce as the session and returns a live
attestation, all in one transaction under the wallet's row lock. Opening replaces the previous
session, so a new sync by any device of the wallet ends every unlanded authorization from earlier
sessions. A read-only attestation leaves the session in place. One session can carry several
transitions, as roll-forward does.

Today the development manager replaces the challenge on each opening and sets no expiry. The
Quota Manager expires its challenges quickly but checks and deletes them in two separate
statements, so two concurrent requests could both pass. The manager must consume a challenge in one
conditional delete or under the row lock. A short expiry is proposed.

The development manager keeps sessions in memory, so a restart or restore ends them. In a shared
database, session and challenge rows would come back with a backup. Proposed: a **recovery
generation**, a number held in the deployment configuration and in the database. Session and
challenge rows carry the generation they were created under. The restore procedure raises it, rows
from an older generation are refused and purged, and an instance whose configured generation
differs from the database refuses to serve.

**Invariants.** Only the outstanding challenge is answerable, once. After a restore, no
authorization minted before it lands.

**Failure handling.** An expired or consumed challenge is refused. The host fetches a new one, and
the device runs a new sync.

**Verification.** Reuse of a proof is refused. A write authorized in a retired session is refused
even when the head is unchanged ([trust boundaries](../ward_adversarial_testing.md)). A restored
backup taken during an open session refuses that session's authorizations.

**Open questions.** The manager cannot tell a restored register from a current one by itself.
Devices detect it ([H4.9](#h49-implement-backup-restore-and-stale-instance-protection)). Signing the
generation would need a new preimage version, and a device could not know which generation is
current.

> **Conflict:** The plan names head nonce rotation. The head nonce was removed: sessions open with a
> device-signed proof over a single-use challenge. This task becomes challenge issuance and session
> replacement.

## H4.8 Provision service signing and firmware trust keys

**Responsibility.** Generate and guard the manager's signing key, put its public key in firmware
and hosts, keep debug and production keys apart, and plan rotation.

**Design.** The manager signs with one Ed25519 key. Firmware compiles in the public key. Release
builds carry an all-zero placeholder until a production key is provisioned, and reject every
attestation. Debug builds also accept the published debug key, whose seed is public. Firmware
always refuses an all-zero key and an all-zero signature
([F6.2](f6-freshness.md#f62-implement-nonce-bound-wm-attestation-verification)).

- **Generation and custody.** The production key is generated inside a key management service or
  hardware security module that supports Ed25519, and the service asks it to sign. The private key
  never exists in process memory, configuration or backups. The fallback is a sealed secret
  injected at start, as the Quota Manager's database password is today. The prototype reads a
  32-byte text seed. A text seed limits entropy and must not be used in production.
- **Distribution.** The public key enters firmware through a reviewed firmware change. wardd pins
  it rather than fetching it, so wardd can start, and say so, while the manager is down. Today wardd
  defaults to the debug key. The service publishes its public key for operators to compare.
  Clients never trust a fetched key.
- **Environments.** Development, the emulator and staging use the debug key, or a staging key that
  only debug builds trust. Production refuses the debug key at start. The production key never
  leaves production.
- **Rotation.** Firmware trusts one key, so rotation needs a firmware release. Proposed: firmware
  carries the current key and the next one, so the service can switch once enough devices have
  updated. Devices that have not updated reject the new key, and their reads carry a warning.

**Invariants.** The manager holds no wallet key. A debug signature never verifies on release
firmware.

**Failure handling.** A leaked key lets an attacker act as a compromised manager for every wallet.
Wallet authorization and descent still bound the damage. Revocation needs a firmware release.

**Verification.** The debug public key matches the debug seed on both sides. The service refuses to
start with the debug key in production. Staging signatures verify on debug firmware only.

> **Conflict:** When no signing key is configured, the prototype falls back to the published debug
> key, and wardd's client trusts the debug key by default.

## H4.9 Implement backup restore and stale-instance protection

**Responsibility.** Never attest a head that a crash or restore could take back silently, make the
effects of a restore recoverable, and keep a stale copy of the service from signing.

**Design.** **Durability rule:** no head is signed or reported before the change that produced it
is durable. The development manager serializes requests, writes the new state to a temporary file,
flushes it, renames it and flushes the directory before it answers. If the save fails, it returns to
its last saved state, which also ends every session, and answers unavailable. The service commits
the advance first and signs after the commit returns. Database commits must be durable on the
standby that failover promotes. Otherwise a failover loses accepted steps and counts as a restore.

**Restore effects.** A backup taken at M and restored after the register reached N puts that wallet
back at M. A wallet enrolled after the backup has no row. Sessions end
([H4.7](#h47-implement-head-nonce-rotation-and-recovery-generations)). A device at N sees the
manager behind its head, keeps its head, and helps the manager
[roll forward](../ward_roll_forward.md) with fresh authorizations and the manager records wardd
kept. A wallet without a row enrolls again at genesis and rolls forward from zero. If new writes
land on the restored register first, the same counter can name two roots, and devices see a fork
and need a [rejoin](../ward_roll_forward.md#reverting-and-rejoining). A device with no stored head
accepts the older head ([accepted limitations](../threat_model.md#accepted-security-limitations)).

**Restore procedure (proposed).** Stop every instance, restore, raise the recovery generation,
purge sessions and challenges, start, and watch roll-forward rates. wardd coordinates the recovery
([H5.6](h5-wardd-online-sync.md#h56-implement-fork-rejoin-and-recovery-coordination)).

**Stale instances.** A stale instance is one that signs from an old copy: a forgotten clone, a
lagging standby database promoted by mistake, or a second deployment. Protections: only the production
deployment may use the production key; each signing transaction reads the generation from the
primary database and compares it with the instance's configuration; registers are never read from
a standby.

**Invariants.** Every signed head is in the durable register or in an earlier state of it.

**Failure handling.** A failed commit signs nothing. A generation mismatch makes the instance
unready.

**Verification.** Fault injection at each commit point and a failover with an unreplicated commit.
A restore drill is part of [H4.11](#h411-run-concurrency-failure-and-restore-acceptance-tests).

> **Conflict:** The development manager keeps sessions in memory, so a restart ends them. A database
> restore would bring session rows back, which the design forbids. In-process serialization also
> does not hold across the production instances.

## H4.10 Deploy staging with health metrics and limits

**Responsibility.** Run the manager in staging as it will run in production, observe it, and bound
what one client can make it do.

**Design.** A staging overlay mirrors production: the same image, its own database and key, one
instance first and then two, so the row lock is exercised. The existing metrics process reads
aggregates from the read-only database host. It adds the number of enrolled wallets. Each manager
instance counts requests by outcome (accepted, conflict, refused, unavailable), session openings,
commit and signing latency, and failed saves. No metric or log label carries a ward id, root or
nonce. Logs carry at most a shortened ward id and keep it briefly. Alerts fire on failed saves,
unready instances, a generation mismatch and a rising conflict or unavailable rate.

**Limits.** Every request has a small body limit and fixed field sizes. Rate limits apply per client
address and per ward id to challenges, openings, attestations, head queries and advances. A short
challenge expiry bounds stored challenges. Server timeouts stay below the Suite client's timeout.
Today that client gives up after a few seconds, while the ingress allows much longer proxy
timeouts.

**Privacy.** The manager learns ward ids, counters, roots, session timing and client addresses. The
onion address hides addresses for Tor users. Logs must not join ward ids with client addresses
beyond short retention ([what each party learns](../threat_model.md#what-each-party-learns)).

**Invariants.** Staging never holds the production key. The metrics process reads only from the
read-only database host.

**Failure handling.** wardd must report a rate-limited request as unavailable, so the device keeps
its head and warns. Today the Suite host client would report it as a refusal.

**Verification.** A staging smoke test runs the emulator with debug firmware and wardd against the
staging manager: enroll, sync, publish, a lost race, roll-forward. Dashboards and alerts are
checked by triggering each alert once.

> **Conflict:** wardd's client treats any non-conflict client error as a refusal, so a rate-limited
> request would not count as an unavailable manager.

## H4.11 Run concurrency failure and restore acceptance tests

**Responsibility.** Show that the service keeps its invariants under concurrency, faults and
restore before it carries production traffic.

**Design.** The tests drive wardd and the emulator against the service and against the development
manager, and both must give the same outcomes.

| Area | Test | Expected |
| --- | --- | --- |
| Concurrency | Parallel advances from one head across two instances | One lands; the rest get a conflict. |
| Concurrency | An advance races a new session opening | It lands before the opening or is refused. |
| Concurrency | Two hosts consume one challenge | One opening succeeds. |
| Failure | The response is lost after commit | The retry lands nothing new; the next sync shows the step. |
| Failure | The commit fails | Nothing signed; the manager reports unavailable. |
| Failure | The database or signer stops | Unready; the device keeps its head and warns. |
| Restore | Back up at M, advance to N, restore | A device at N reports the manager behind and rolls it forward to N. |
| Restore | An authorization from before the restore | Refused. |
| Restore | A wallet enrolled after the backup | Enrolls again at genesis and rolls forward. |
| Stale instance | An instance with an old generation | Unready; signs nothing. |
| Keys | Debug key in production; release firmware with debug signatures | Refused to start; rejected. |

**Invariants checked after every test.** The head counter never decreased except by restore. No
signed head is missing from the durable register. Every device's stored head is unchanged unless it
adopted a verified successor.

**Verification.** The rows extend [verifying WARD](../ward_testing.md) and
[checking the trust boundaries](../ward_adversarial_testing.md). The restore drill also runs in
staging with the real restore procedure.

## Related

- [WARD Manager](../ward_manager.md) and
  [catching up a second Trezor](../ward_manager.md#catching-up-a-second-trezor)
- [Transitions and sessions](../ward_transitions.md), including
  [sessions](../ward_transitions.md#sessions) and
  [competing writers](../ward_transitions.md#competing-writers)
- [Recovering manager history](../ward_roll_forward.md) and
  [evidence for each step](../ward_roll_forward.md#evidence-for-each-step)
- [Threat model](../threat_model.md), including
  [what each party learns](../threat_model.md#what-each-party-learns) and
  [accepted security limitations](../threat_model.md#accepted-security-limitations)
- [Security gaps](../gaps.md)
- [Participants and channels](../ward-channels.md)
- [Proposed migration from MVP to a WARD Manager](../mvp_to_final_migration.md)
- [F6 Firmware freshness and latest counter](f6-freshness.md) and
  [F7 Rollback and batching](f7-rollback-batching.md)
