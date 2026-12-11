# H3 History reconstruction

**Depends on:** [H2 Host trie reconstruction](h2-host-trie.md) and
[F4 Chain history verification](f4-chain-history.md).

The WARD Manager attests a head but keeps only the latest step, with no entries or history. Evolu
holds the records, including dead branches. From the authoritative head and those records, wardd
builds a tree it can serve and supplies the chain the device walks in [F4](f4-chain-history.md).
Like the device, the host walks backward from the head so each record is pinned to an established
state (H3.1), then replays forward from a trusted anchor (H3.2). Record selection is untrusted: the
device verifies every wallet tag. When the records cannot reach the head, the host reports that it
is behind ([recovery after data loss in Evolu](../ward-trie.md#recovery-after-data-loss-in-evolu)).

```mermaid
flowchart LR
    Head["WM head N"]
    Rows[("Evolu records")]
    subgraph wardd["wardd"]
        Back["Walk backward"] --> Fwd["Replay forward"] --> Tree["Tree at N"]
    end
    Head --> Back
    Rows --> Back
```

- **Walk backward (H3.1):** from N, follow each record's predecessor to an anchor.
- **Replay forward (H3.2):** apply each step's changes and check every intermediate root.
- **Several records into one state:** the host keeps them all and picks one whose chain reaches the
  anchor, by content, so every host picks the same one. A record a device refuses is served last
  for the rest of that wardd's run, and never removed.
- **Edge cases:** a record that does not reproduce its root is left out and another path is tried;
  a missing record means no path reaches N, and the host reports that it is behind.

## H3.1 Walk backward from the authoritative head

The authoritative head is the manager's current head; if the manager is unreachable, the newest
buildable head a kept manager attestation vouches for
([catching up a second Trezor](../ward_manager.md#catching-up-a-second-trezor)); in the
manager-free build, the highest head whose chain reaches the empty tree at counter zero.

Index records by resulting state. From the head, take a record ending exactly there and continue
from its starting state, until an anchor: counter zero or a local checkpoint for a rebuild, the
device's stored counter for a device walk. Send the chain newest first, in pages sized to the
device's buffer ([evidence for each step](../ward_roll_forward.md#evidence-for-each-step)).

A record that does not lower the counter is never followed, so every walk ends. Rejecting records
that do not advance by one to eight, or by exactly one for a revert
([counter rules](../ward_transitions.md#why-commits-count-changes-and-reverts-count-one)), is
planned with the validation of stored records; it is not implemented yet. Keep dead branches for
[rejoin](../ward_roll_forward.md#reverting-and-rejoining) and
[late changes](../ward_roll_forward.md#changes-that-arrive-after-a-revert). A broken chain makes
the sync fail as "behind"; a forged record only costs availability.

**Several records into one state.** Forks, two reverts to one tree, a damaged write and a copy of a
genuine record stored by any holder of the wallet's owner key all end at a state another record
already reaches. The host keeps every one of them and chooses:

- **For the rebuild:** a record whose own chain reaches the anchor and replays, found in one pass up
  the counters. A record whose predecessor nobody holds never hides a genuine path.
- **For a device walk:** a record whose chain reaches the anchor, before one that does not.
- **For the head, when none is asked for:** the highest that builds and whose own history reaches
  genesis. A revert builds from its target alone, so a head the manager names still builds after
  the records it discarded are lost, but a revert whose predecessor nobody holds never becomes the
  head by itself.
- **Among the rest:** by the record's content (its step, its authorisation and its changes), never
  by the order records were stored or loaded in. The same records give every host the same tree and
  the same chain.

**Records a device refuses.** Only a device can check a record's authorisation, so a copy with a
forged one looks as good as the genuine record to the host, until the device refuses it. Then the
host serves that record last, wherever another record leads into the same state, and tries the
sync again. To know which record was refused it serves one per page for the retry. A refusal with no
other record to offer fails the sync as before. The host remembers refusals in memory only, for as
long as it runs: it never stores or replicates them, so one device's verdict cannot hide a record
from Evolu or from any other host. A rejoin is not retried, because the device asks the user before
it discards anything. A WARD Manager that keeps the accepted history will make this unnecessary
([MVP gap mitigations](../mvp_gap_mitigation.md)).

## H3.2 Replay selected history and check intermediate roots

Replay the chain forward from its anchor, applying each record
([H2.3](h2-host-trie.md#h23-apply-stored-insert-update-and-delete-transitions)) and checking the
rebuilt root against the record's resulting root. A revert restores the tree at its target and
advances the counter by one. A mismatching record, or one whose changes cannot be applied at all,
is dropped and counted; another record into the same state is tried, and only if none builds does
the head fall back to the next one that builds. Replay is deterministic, runs in memory over a fixed snapshot of the
record set, and checks every intermediate root, so a bad record is located exactly. Missing records
leave the user to wait or [revert to an attested state](../ward_roll_forward.md#reverting-to-an-attested-state).

**Local checkpoints.** The host may save a verified tree it replayed itself as an anchor above
zero. Checkpoints are written whole, never replicated, and their root is recomputed before use. A
peer's snapshot is never an anchor: a root does not cover the sealed identities beside the leaves.

## Open questions

- **Long replays.** A large replay holds the wallet
  ([recovery and availability](../gaps.md#3-recovery-availability-and-stranded-devices)). Are checkpoints enough, or
  should replay run in the background while requests report "behind"?

## Related

- [Transitions and sessions](../ward_transitions.md)
- [Recovering manager history](../ward_roll_forward.md)
- [What a verified read means](../threat_model.md#what-a-verified-read-means)
