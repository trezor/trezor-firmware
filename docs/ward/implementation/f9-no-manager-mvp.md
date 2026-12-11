# F9 No-Manager deployment (MVP)

**Depends on:** [F3](f3-authenticated-entries.md), [F5](f5-confidential-entries.md),
[F2](f2-merkle-trie.md), [F4](f4-chain-history.md), [F6](f6-offline-queue.md); host side
[H1](h1-wardd-host-adapter.md), [H3](h3-history-reconstruction.md). The manager tasks
([F7](f7-freshness.md), [F8](f8-rollback-batching.md)) build on it.

WARD can ship before the [WARD Manager](h4-ward-manager-service.md) exists. Without it nothing
orders changes across devices or attests a head: the device authenticates every change against its
own history, and the host stores and serves that history. The firmware is built with
`--ward-without-wm` (cargo feature `ward_without_wm`, `utils.USE_WARD_WM` false) and wardd runs
with `--without-wm`. Everything else, entry format, trie, chain links and offline queue, is the
same as with a manager, so the MVP's history stays valid when a manager is added.

What a read proves in the MVP is the "Manager-free MVP" row of
[what a verified read means](../threat_model.md#what-a-verified-read-means): the device verified a
chain from its own head; the host may omit a later change or a competing branch.

## F9.1 Build option and gating

`--ward-without-wm` selects the deployment at build time; a device never switches at run time.
It needs WARD, so it is refused for bitcoin-only firmware. `has_wm()` is the one switch the
firmware reads.

Without a manager `WardSync` opens no round: its ack is only the lookup a host opens the wallet's
store with -- the `ward_id` and the stored counter, with no nonce, session proof or enrolment. So
`wardd` names the wallet the same way in both builds, and every manager route (the chain walk,
rejoin, rollback, roll-forward) still refuses, as none has a round to stand on.

## F9.2 Sign each step for the host

With no manager session there is no session nonce to bind an authorisation to. Every transition
the device authorises (a write or a batch; there are no reverts without a manager) carries, beside
its `auth_commit`, an Ed25519 signature under `K_sig` over the step under `TAG_STEP`
(`"WARD STEP v2"`), checkable with the public `ward_id` alone.
Signing does not end the session's write position: the next write derives from the stored head.

## F9.3 Catch-up is the sync, and it persists

`WardCatchUp` is how the stored head moves at all. The host names a head; the device walks
authorised links back from it and must land exactly on its stored head (genesis included on first
use), so the head is genuine and descends from what the device holds. No attestation is asked for,
and the head is always persisted, settling queued changes by the links crossed
([F6.3](f6-offline-queue.md#f63-implement-durable-claim-journal)). A head below the stored
counter, or another root at the stored counter, is refused before anything is read.
`WardSetPersistWithoutWm` is refused: it only matters when a manager exists.

A write needs a stored head: "online" means "there is a stored root to write on".

## F9.4 wardd without a manager

wardd keeps no manager client. A sync or flush ends in a catch-up to the replica's head. Before it
stores a write result, wardd checks the step continues the replica's head and that its `TAG_STEP`
signature verifies over exactly that step. When it rebuilds the replica it keeps only rows whose
signature verifies, so a row nobody's device signed cannot become the head. The head is the highest
chain those rows build. Operations that need a manager are refused with that reason: a revert to
an attested state and roll-forward after a manager restore.

## F9.5 What the MVP does not guarantee

- **No ordering between writers.** One wardd refuses a second write from the same head, but two
  hosts that each accept one store both; the histories fork and nothing decides between them. A
  device keeps its own branch: catch-up only follows a chain that descends from its stored head.
- **No freshness.** A host can withhold later changes or a competing branch; reads show the stored
  head's state, not the latest.
- **No reverts.** Recovering an older state needs a manager's signed record of it, so the MVP has
  no revert; a lost record makes the states above it unbuildable until it is found.

These are the gaps the manager closes ([F7](f7-freshness.md), [H4](h4-ward-manager-service.md),
[H5](h5-wardd-online-sync.md)).

## Related

- [Competing writers](../ward_transitions.md#competing-writers) and
  [participants and channels](../ward-channels.md)
- [F4 offline sync corner cases](f4-chain-history.md#offline-and-transport-corner-cases)
