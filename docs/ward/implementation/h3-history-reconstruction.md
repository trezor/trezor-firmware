# H3 History reconstruction

Back to the [task index](index.md).

**Depends on:** [H2 Host trie reconstruction](h2-host-trie.md) and
[F5 Chain history verification](f5-chain-history.md).

The WARD Manager attests a head, a counter and a root, but holds no entries. Evolu holds the
records, including those on dead branches and records that never reached a head. H3 combines the
two. It turns the authoritative head and the replicated records into a tree that wardd can serve,
and it supplies the chain the device walks in [F5](f5-chain-history.md).

H3.1 walks backward from the head and picks the records that form its history. H3.2 replays them
forward from a trusted anchor and checks every root on the way. The direction mirrors the device.
The device walks backward
([F5.2](f5-chain-history.md#f52-implement-complete-chain-verification-and-adoption)), so that each
record is pinned to a state already established. The host walks backward for the same
reason, and then replays forward, because a tree can only be built from its start. When the
records cannot reach the head, the host reports that it is behind
([recovery after data loss in Evolu](../ward-trie.md#recovery-after-data-loss-in-evolu)).

## H3.1 Walk backward from the authoritative head

**Responsibility.** Starting from the authoritative head, find the chain of records that connects
it to an anchor, or report that none exists.

**Design.** This part is built. Which head is authoritative depends on the deployment:

- **Manager build:** the manager's current head.
- **Manager unreachable:** the newest head on the replica's chain that a kept manager attestation
  vouches for. That is the catch-up target
  ([catching up a second Trezor](../ward_manager.md#catching-up-a-second-trezor)).
- **Manager-free build:** the highest head whose chain reaches the empty tree at counter zero.

The host indexes records by their resulting state. From the head it takes a record ending
exactly there, and that record's starting state becomes the next target. The walk ends at an
anchor: the empty tree at counter zero for a rebuild, or the device's stored counter for a device
walk. The chain goes to the device in pages, newest first, sized to its buffer, and smaller when
manager acceptances travel with it, as in
[roll-forward](../ward_roll_forward.md#evidence-for-each-step).

Today, when several records end at one state, the newest wins. Not built yet: preferring one
whose chain reaches the anchor, and for a device walk, one through the device's stored state.
Above counter zero the device names only its counter on the wallet channel, not its root.

**Invariants.** The walk only selects records, and the device verifies each tag. Counters strictly
decrease along the walk. Each step spans one to eight
([counter rules](../ward_transitions.md#why-commits-count-changes-and-reverts-count-one)), so a walk
is bounded by the counter distance. Not built yet: rejecting records that break these bounds
before indexing. Today a record whose two ends coincide makes the walk loop. Dead branches are
kept for [rejoin](../ward_roll_forward.md#reverting-and-rejoining) and for
[re-adding late changes](../ward_roll_forward.md#changes-that-arrive-after-a-revert).

**Failure handling.** If no record ends at the head, or the chain breaks, the replica is behind.
The host reports that, and a sync fails with that reason. Pulls are still served from the highest
buildable head, and the device refuses them (H2.2). A record forged by
a peer holding the replica credential can misdirect the walk; the device refuses it, which costs
availability only.

**Verification.** Generated histories cover forks, reverts, dead branches, several records ending
at one state, records with coinciding ends, missing middle records and a missing tail.

> **Conflict:** When several records end at the same state, the newest wins. The tree is the same,
> but the chain served may miss the device's stored state.

## H3.2 Replay selected history and check intermediate roots

**Responsibility.** Replay the selected chain forward from its anchor, verify every intermediate
root, and produce the tree at the head.

**Design.** This part is built. The anchor is always the empty tree at counter zero, and every
request replays the full chain. For each record the host applies its puts and deletions (H2.3) and
compares the rebuilt root with the record's resulting root. A mismatching record is left out, the
rebuild restarts without it, the head falls back to the next one that builds, and the dropped
count is reported.

Not built yet:

- **Local checkpoints.** A trusted anchor above zero is a snapshot of a tree that this host itself
  replayed and verified, saved locally and never replicated. Before using a snapshot, the host
  recomputes its root from the snapshot's leaves. A root fixes every committed content, but not
  the sealed identities stored beside the leaves. A snapshot from a peer is therefore never an
  anchor.
- **Reverts.** A revert record restores the tree at an earlier head M. Replay continues from the
  tree at M, so the record carries no changes and the tree at N is never needed (H2.3). Its
  counter advances by one
  ([reverting to an attested state](../ward_roll_forward.md#reverting-to-an-attested-state)).

**Invariants.** Replay is deterministic. The tree at the head depends only on the records on its
chain. Every intermediate root is checked, not only the last one, so a bad record is located
exactly. The host replays a fixed snapshot of the record set, and records that arrive during a
replay wait for the next request.

**Failure handling.** Replay runs in memory, and an interruption leaves at most a checkpoint
written whole. A large replay holds the wallet's lock
for its duration ([recovery and availability](../gaps.md#recovery-and-availability)). Missing
records make the host report that it is behind, and the user can then wait for them or
[revert to an attested state](../ward_roll_forward.md#reverting-to-an-attested-state).

**Verification.** Each replayed head must equal the root the manager attested for it. Proofs
served from the replayed tree must verify on the emulator after the device adopts that head
([F5.5](f5-chain-history.md#f55-test-missing-reordered-and-forged-transitions)). Fault injection
corrupts a middle record, reorders records and duplicates them, and the resulting head and dropped
count must match the injected fault.

## Related

- [Transitions and sessions](../ward_transitions.md)
- [Catching up a second Trezor](../ward_manager.md#catching-up-a-second-trezor)
- [Recovering manager history](../ward_roll_forward.md)
- [Recovery after data loss in Evolu](../ward-trie.md#recovery-after-data-loss-in-evolu)
- [Threat model](../threat_model.md#what-a-verified-read-means) and
  [security gaps](../gaps.md#recovery-and-availability)
