# H2 Host trie reconstruction

**Depends on:** [F4 Merkle trie](f4-merkle-trie.md) and
[H1 wardd and host adapter](h1-wardd-host-adapter.md).

The Trezor keeps only a root per wallet. It verifies every proof the host serves against that root
([F4](f4-merkle-trie.md)), and it never takes a root from the host. wardd keeps the whole tree,
rebuilds it from replicated records and serves the proofs. A host error therefore cannot corrupt
the device's state. It can only make entries unavailable: a wrong proof is refused, and a missing
entry cannot be proven. What the host must get right is availability. It must build exactly the
root that devices derived, from records it cannot open.

H2.1 rebuilds the canonical tree. H2.2 serves proofs from it. H2.3 applies new and replicated
transitions. H2.4 shows that the host and the firmware agree byte for byte. The Python host library
holds the reference implementation, and wardd runs a TypeScript port of it. A trie in the shared
Rust library is planned but empty in this branch. The host treats each leaf as the
[entry privacy design](../ward_leaf_encryption.md#leaf) defines it: a keyed path in the clear, the
sealed content the tree commits to, and the sealed identity stored beside the leaf. The host holds
none of the [keys](../ward_leaf_encryption.md#keys).

## H2.1 Build the canonical host trie from records

**Responsibility.** From a wallet's transition records, build the tree at a chosen head, with the
root that every device derived for that head.

**Design.** This part is built. A record names its starting and resulting states, the wallet
authentication tag, the step's kind and any kept publication signature. It lists the step's
changes: a path with its sealed content and sealed identity, or a deletion. The host computes each
content digest from sealed bytes, with no key. The canonical shape follows
[F4.1](f4-merkle-trie.md#f41-implement-canonical-leaf-and-branch-hashing):

- paths are sorted, and each branch splits at the first bit on which its paths differ,
- children are positional, and a branch hash covers its split bit,
- a single leaf is the root, and the empty tree is a fixed constant.

The tree is cached until a change, with a from-scratch rebuild as its oracle. Sealed identities
are kept for [listing and restore](../ward_leaf_encryption.md#listing-and-restore) and never
hashed.

**Trust boundary.** Without keys, the host cannot check the wallet tag. It checks that each record
reproduces its own root and that kept manager acceptances carry the manager's signature. In the
manager-free build the publication signature verifies under the wallet's public identifier, but
the host checks it only on its own writes (H2.3). Not built yet: checking it on replicated records.
The device remains the judge.

**Invariants.** The root depends only on the set of path and digest pairs. The same records give
the same root on every host. On the wire, an absent root means the empty tree, and "no root" never
does. Operands are exactly 32 bytes. Two leaves at one path are refused.

**Failure handling.** A record that does not reproduce its root is left out and counted. Today a
record that cannot be parsed aborts the whole load
([recovery and availability](../gaps.md#recovery-and-availability)); it should be skipped the same
way. Records are keyed by their transition, so a peer holding the WARD store credential can overwrite a
record's body. The rebuild then drops it, costing availability, never integrity.

**Verification.** The rebuild must reproduce the shared fixtures. The cached tree must equal the
rebuild after every change. Random insertion orders must give one root.

**Status.** Done on `jjanku/ward/trie` for the trie layer: the prover builds the canonical tree from
entries. Rebuilding it from WARD records remains wardd's.

> **Conflict:** wardd checks the publication signature only on its own writes, never on records from
> peers. Records are written as upserts, so a peer can overwrite one, and a record whose start and
> end are the same state makes the backward walk loop.

## H2.2 Generate membership and non-membership proofs

**Responsibility.** Serve the evidence the device needs to accept an entry as present or absent:
[F4.2](f4-merkle-trie.md#f42-implement-membership-proof-verification) and
[F4.3](f4-merkle-trie.md#f43-implement-non-membership-proof-verification).

**Design.** This part is built. For a present path, the host returns the sealed content and a proof
ordered from leaf to root. Each element is a split bit and a sibling hash. For an absent path, the
host descends by the target's bits to the one leaf on its route. It returns that witness path, the
witness's content digest and the witness's membership proof. The witness's ciphertext is never
returned. An empty tree needs no witness. A read never serves the sealed identity.

Wallet-channel pulls are served at the manager's head, or without a manager at the highest head
the records build. On the dedicated service channel the device names its counter and root, and a
host at another head asks it to sync first. Within a batch
([F7.2](f7-rollback-batching.md#f72-prepare-and-validate-batch-transitions)), each pull after the
first carries the change the device just folded. The host serves from a scratch copy of the tree
with all staged changes applied, so each proof matches the device's running root.

**Invariants.** All proofs within one device request come from one tree. A device's queue holds one
record per entry, so a path appears at most once in a batch. The scratch copy never changes the
stored tree. A host that lacks data cannot produce a false absence, because the witness has to fold
to the trusted root.

**Failure handling.** If the host is behind the manager, the host reports it. Today it still
serves pulls from the highest head it can build. The device refuses those proofs and shows the
entry as unavailable. Answering "behind" instead is not built yet. A
[lookup](../ward_leaf_encryption.md#lookup) that follows a pointer pulls twice. Through Connect each
pull is a separate local request, so a write landing between them moves the head and the second
proof is refused. Not built yet: pinning the head for all pulls of one device call.

**Verification.** Every served proof verifies under the host's own checker, for every present and
absent key in random trees. Batch proofs match the fixtures' running roots. Not built yet: the
path-ordered stream of every leaf that
[listing](f4-merkle-trie.md#f48-listing-of-all-or-filtered-entries) needs.

**Status.** Done on `jjanku/ward/trie`: the prover answers present and absent keys with one proof
format, and serves the proofs a walk needs.

## H2.3 Apply stored insert, update and delete transitions

**Responsibility.** Turn the device's own results and the records that peers replicate into tree
changes, and calculate each resulting root.

**Design.** Own writes are built. The device returns:

- the path and the sealed parts,
- the new counter and the wallet tag,
- the publication signature,
- for a batch, the starting counter and up to eight leaves.

Empty sealed content is a deletion. The host checks that the result was made on its current head,
applies the changes and computes the root
([F4.4](f4-merkle-trie.md#f44-implement-insert-and-update-root-calculation),
[F4.5](f4-merkle-trie.md#f45-implement-deletion)). The publication signature must verify over its
head and that root, bound to the current session in the manager build. This catches any
disagreement between the host's and the device's root before anything is stored. The host stores
the step as one record, then submits it to the manager. Deleting an absent path makes no
transition. Replicated records replay the same way (H3.2).

A revert record carries the target counter and no entry
changes. The host builds the tree at N + 1 as a copy of its tree at M, whose root the revert names.
It never needs the tree at N, which may be missing when the revert follows
[late changes in Evolu](../ward-trie.md#recovery-after-data-loss-in-evolu).

**Invariants.** Records are append-only and are never updated in place. A lost race leaves a record
that no head walks through, and the record is kept for a later rejoin. The counter advances by the
device's count
([counter rules](../ward_transitions.md#why-commits-count-changes-and-reverts-count-one)).

**Failure handling.** An append that fails or times out fails the request. A write that landed
anyway is harmless. A manager conflict sends the caller to the
[retry path](../ward_transitions.md#competing-writers). If the host crashes between the append and
the submission, the record stays without a head. The device stays at M, and its queued change is
offered again.

**Verification.** The tests cover single writes, batches, the deletion of the last entry and an
add followed by a delete that restores the earlier root. A result made on another head is refused.

**Status.** Partly done on `jjanku/ward/trie`: the prover applies sets and removals one at a time.
Replaying records, batches and reverts remains wardd's.

## H2.4 Match host roots and proofs against firmware

**Responsibility.** Show that every host implementation computes the firmware's roots and that the
device accepts exactly the proofs it should.

**Design.** Partly built. The firmware tests and the Python reference pin shared fixture files. The
TypeScript port pins its own vector file, generated from the Python reference, and does not replay
the shared files that [F4.1](f4-merkle-trie.md#f41-implement-canonical-leaf-and-branch-hashing)
names. The firmware also has an independent rebuilder, transcribed from the specification, for
differential tests of its root derivation. The development stack shows that an add followed by a
delete restores the root on the device and on both hosts.

Not built yet: one corpus of seeded operation sequences that every implementation consumes. The
corpus covers insert, update, delete and batches of up to eight over several key geometries:
random keys, long shared prefixes and a ladder. It lists the root after each step and the proofs
served. One generator writes it, and the firmware repository holds it. The Suite repository copies
the corpus and checks its hash. A device run drives the emulator through wardd. After each step,
the root the device adopts must equal the host's rebuilt root, and the device's verdict on each
served proof must match the expected one.

**Invariants.** No implementation shares code with the rebuilder it is checked against. The corpus
changes only through the generator.

**Failure handling.** A mismatch fails the build. It names the first step and the geometry, and the
seed reproduces it.

**Verification.** Tampered proofs from the corpus, such as a relabelled split bit or a witness off
the route, must be refused on the device and by every host checker.

**Status.** Partly done on `jjanku/ward/trie`: differential tests compare the verifier, the
incremental prover and a rebuild after every change, alongside exhaustive tests over tiny keys,
hostile proofs and a WebAssembly run. Agreement with the firmware, Python and TypeScript tries is
not in its tests; a spot check of insert, update and remove gave identical roots.

> **Conflict:** The Rust trie on this branch is an empty stub, and the TypeScript trie is checked
> against its own vectors rather than the shared fixtures.

## Related

- [The authenticated tree](../ward-trie.md)
- [Entry privacy](../ward_leaf_encryption.md): [leaf](../ward_leaf_encryption.md#leaf),
  [sealing](../ward_leaf_encryption.md#sealing), [lookup](../ward_leaf_encryption.md#lookup) and
  [listing and restore](../ward_leaf_encryption.md#listing-and-restore)
- [From approval to adoption](../ward_transitions.md#from-approval-to-adoption)
- [Publication and reads](../gaps.md#publication-and-reads) and
  [recovery and availability](../gaps.md#recovery-and-availability)
- [Verification coverage](../ward_testing.md) and
  [adversarial checks](../ward_adversarial_testing.md)
