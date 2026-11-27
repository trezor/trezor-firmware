# F4 Merkle trie

The Trezor never stores the wallet's entries. It keeps one 32-byte root per passphrase wallet,
next to the change counter, and treats everything the host serves as untrusted until it folds to
that root. The local service keeps the whole tree, computes every hash without any wallet key and
serves proofs. The device uses those proofs in three ways: to accept an entry as present, to
accept it as absent, and to derive the next root for its own change. The host can rebuild that
root independently, but the device never takes it from the host. The design is summarized in
[the authenticated tree](../ward-trie.md).

F4.1 fixes the byte-exact hashing that every implementation shares. F4.2 and F4.3 verify reads,
and F4.4 and F4.5 reuse the same evidence to derive roots for insertions, updates and deletions.
F4.6 and F4.7 move a proven leaf into the device's offline store and test that path. F4.8
designs listing over a tree whose keys reveal nothing. The trie treats the lookup key and the
sealed content as opaque inputs. [F2](f2-authenticated-entries.md) defines how they are derived
and sealed.

**Status.** `jjanku/ward/trie` implements the trie as a Rust crate for both sides: a `no_std`
verifier that allocates nothing, a prover, a walk, and differential, exhaustive and hostile tests.
Its roots are byte-identical to the firmware draft's trie and the Python reference. The firmware
still runs its own MicroPython trie, so the remaining F4.1 to F4.5 work is to adopt the crate in
firmware, or keep both in step, and to map its single proof blob onto the wire, which carries the
absence witness as separate fields.

## F4.1 Implement canonical leaf and branch hashing

**Responsibility.** Define one byte-exact hash for every node, so that the Trezor, every host
implementation and every local store compute the same root from the same entries.

**Design.** The tree is a path-compressed binary trie over 256-bit lookup keys, read from the
most significant bit. Each hash form has its own one-byte domain tag:

| Node | Hash |
| --- | --- |
| Content digest | SHA-256(0x03 ‖ sealed content) |
| Leaf | SHA-256(0x00 ‖ lookup key ‖ content digest), both operands exactly 32 bytes |
| Branch | SHA-256(0x01 ‖ split bit ‖ left ‖ right), with the split bit in one byte |
| Empty tree | SHA-256(0x02), a fixed constant |

Children are positional: the left child holds the keys with a 0 at the split bit. A tree with one
entry has that leaf's hash as its root. In the canonical shape, every branch has two non-empty
children and splits at the first bit on which the keys below it diverge. The root is therefore a
function of the set of (lookup key, content digest) pairs alone. Insertion order does not matter,
and adding then deleting an entry restores the earlier root.

A branch hash covers its split bit, not its depth. A subtree that moves up or down keeps its hash,
which F4.4 and F4.5 rely on. The split bit in the hash also prevents relabelling attacks
(F4.3).

The content digest is keyless, so wardd computes it without wallet keys. Only the sealed content
is committed. The sealed identity is stored beside the tree and is authenticated through the
lookup key ([F2.2](f2-authenticated-entries.md#f22-implement-identity-and-content-authentication)).
Every seal uses a fresh nonce, so rewriting an unchanged value still produces a new root.

**Invariants.** Preimages concatenate operands without separators. Fixed widths alone make every
split unambiguous, so a wrong-width operand is rejected, never hashed. Distinct tags keep a leaf
from being read as a branch, and no node can equal the empty-tree constant.

**Failure handling.** A wrong-width operand is a malformed request and aborts the operation. It
never yields a plain "not equal" that a caller could misread as absence.

**Verification.** A shared fixture holds a set of leaves, their root, one membership proof, one
absence proof and the empty-tree constant. A second fixture holds operation sequences over several
key geometries, with the root expected after each step. The firmware tests and the Python host
library check the fixtures byte for byte. Any other implementation, such as the TypeScript host,
replays the same files. Unit tests pin the bit order, positional children and the root of a
one-leaf tree.

**Status.** Done on `jjanku/ward/trie`: the leaf, branch, empty-tree and value encodings, with a
one-byte crit bit for 32-byte keys. They are the same bytes as the firmware draft's trie.

## F4.2 Implement membership proof verification

**Responsibility.** Decide whether a given sealed content sits at a lookup key under a root the
device already trusts. Every value that reaches a screen, a pinned copy or a write passes this
check first.

**Design.** The host returns the sealed content and a proof: a list of 33-byte elements, each a
split bit and a sibling hash, ordered from leaf to root. The device:

1. checks that the sealed content is well formed (scheme byte, nonce and tag) before hashing it,
2. checks the proof's shape: each element is exactly 33 bytes, and read from the root down, the
   split bits strictly increase and stay below 256, which caps a proof at 256 elements whatever
   the host sends,
3. hashes the leaf from the lookup key it derived itself, never one supplied by the host,
4. folds upwards, placing the running node left or right by the lookup key's bit at each split
   bit,
5. compares the candidate root with the trusted root, and only then decrypts.

Reads prove against the stored head or, in a session without a live attestation, against the read
position the device [caught up to](../ward_manager.md#catching-up-a-second-trezor). Writes always
prove against the stored head. A pointer's second lookup proves against the same root as the
pointer ([pointer lookup](../ward_leaf_encryption.md#lookup)).

**Invariants.** Nothing is decrypted, shown or stored before the proof matches. The empty tree
admits no membership. A missing root at a non-zero counter means "cannot verify", never
"verified". A proof establishes authenticity and position, not freshness. Freshness comes from the
attestation ([what a verified read means](../threat_model.md#what-a-verified-read-means)).

**Failure handling.** A malformed proof is rejected before any hashing. A proof that folds to
another root refuses the read, and the debug log records only a short prefix of the lookup key.
The device keeps no state from a failed read. One refusal covers a host missing records, one
that is partial and one that has lost data, because a host cannot prove its own completeness
([recovery after data loss](../ward-trie.md#recovery-after-data-loss-in-evolu)).

**Verification.** Frozen vectors verify. A wrong root, a single flipped byte in the content, a
relabelled split bit, a short element, non-increasing split bits and an over-long proof all fail.
The [adversarial checks](../ward_adversarial_testing.md) cover a proof from a different root end
to end.

**Status.** Done on `jjanku/ward/trie`: a proof held against a trusted root yields an occupied
entry, and a value the host supplies is accepted only if it hashes to the committed digest.

## F4.3 Implement non-membership proof verification

**Responsibility.** Accept an entry as absent only when the trusted root proves it. On the screen,
a proven absence, a stored empty value and an unavailable entry give three different results
([lookup](../ward_leaf_encryption.md#lookup)).

**Design.** Absence is proven by the leaf that occupies the target's route. The host supplies a
witness: another lookup key, its content digest and the witness's membership proof. It never needs
to reveal the witness's ciphertext. The device accepts absence only when all of these hold:

1. the target key, the witness key and the witness digest are each exactly 32 bytes,
2. the witness key differs from the target,
3. the proof is well formed under the F4.2 rules,
4. at every split bit in the proof, the target's bit equals the witness's bit,
5. the witness leaf folds to the trusted root.

In a canonical trie, a descent from the root that follows the target's bits at each branch ends at
exactly one leaf. Conditions 4 and 5 say that this route is real and ends at the witness. The
witness has a different key, so the target cannot be anywhere in the tree. An empty tree proves
absence with no witness at all.

**Invariants.** The split bit in the branch hash stops a host from relabelling the bits a genuine
proof branches on to steer the target onto another leaf's route. Any relabelling changes every hash
above it. The fixed widths stop a boundary shift. Without them, a witness formed from the target
key plus the first byte of its digest, paired with the remaining 31 bytes, would hash to the
target's own leaf and pass a membership proof off as absence.

Canonicity cannot be checked from one route. Absence is sound because every root a device trusts
was derived by a genuine device under F4.4 and F4.5, starting from the empty tree. In a root that
no device derived, a genuine leaf on the wrong side of a branch would prove absent. A host still
could not forge membership, and its own rebuild of such a root fails closed.

**Failure handling.** A width violation is malformed input and aborts. The other checks refuse
with a reason. An absence claim on a non-empty tree without a witness is refused. Data the host
lacks therefore surfaces as a refusal, never as a proven absence.

**Verification.** Frozen vectors verify. A witness equal to the target, a witness off the route,
the boundary shift, relabelled split bits and a witness from another root all fail. A property
test builds random trees: every absent key receives a host-served proof that verifies, and no
absence proof is accepted for a present key.

**Status.** Done on `jjanku/ward/trie`: absence is derived from the proof's terminal leaf after
checking that the path is well formed, is the key's own path and folds to the root. Hostile-proof
tests cover it.

## F4.4 Implement insert and update root calculation

**Responsibility.** Derive the root after the device's own change from proven state, while the
device holds nothing but the root and counter. The host never supplies the new root. It reproduces
the root by rebuilding.

**Design.** A write starts with the same verified read as F4.2 or F4.3, against the stored head.
That evidence then drives the derivation:

- **Update.** The proof that verified the old content folds the new leaf instead. The route and
  the siblings are unchanged.
- **Insert into a non-empty tree.** The device computes the splice bit itself, as the first bit on
  which the new key and the witness key differ. The witness proof's elements below the splice
  fold the witness leaf into one subtree, which moves up with its hash unchanged. A new branch at
  the splice bit joins that subtree with the new leaf on the new key's side. The remaining
  elements fold as before. Above the splice, both keys agree on every split bit. The splice can
  fall inside a compressed run above existing branches, or below the witness's deepest branch.
- **Insert into an empty tree.** The new root is the new leaf's hash, with no witness. This is
  allowed only when the trusted root equals the empty-tree constant.

The new content is sealed with the counter it lands at. The device then authorizes the step from
(M, old root) to (N, new root). Deriving does not move the head. Adoption happens on a later sync
([from approval to adoption](../ward_transitions.md#from-approval-to-adoption)). In a batch, each
entry proves against the root the preceding edit produced. The host serves those proofs from a
scratch copy of its tree with the staged leaves applied.

**Invariants.** The splice bit is derived, never accepted. The derivation checks the witness
itself instead of trusting an earlier read. A missing root is never treated as empty: otherwise a
host could get a witness-less insert accepted that replaces the whole tree. A canonical old root
yields a canonical new root. Memory is bounded by the 256-element proof cap.

**Failure handling.** A failed proof aborts before the confirmation screen. A derivation failure
after confirmation releases no authorization. Nothing is persisted while a root is derived, so a
power loss leaves the head at M. A sealed change the host already holds is inert until it is
adopted. A write that loses a race is resolved
[with the retry token](../ward_transitions.md#competing-writers).

**Verification.** A differential test compares each derived root with a slow canonical rebuild.
That rebuild is written from the specification and shares no code with the host tree. The
tests cover random keys, keys with long shared prefixes, a ladder in which every level is a
compressed run, and a mix. Seeded operation sequences make every failure reproducible. Named
cases cover a first insert, a splice above or below existing branches, an insert into an emptied
tree and a witness from another root.

**Status.** Done on `jjanku/ward/trie`: insert and replace advance the root from the proof alone. A
second change proven against the same root is refused, so a batch needs proofs against each
intermediate root.

## F4.5 Implement deletion

**Responsibility.** Derive the root after removing an entry, including the collapse of its parent
branch and the transition to the empty tree.

**Design.** The device first proves the current leaf by membership. If the proof is empty, that
leaf was the only one. The new root is then the empty-tree constant, never "no root", so the
emptied tree states its emptiness and later accepts a first insert without a witness. Otherwise,
the deleted leaf's parent branch collapses. The sibling at the lowest proof element takes the
branch's place unchanged, whether it is a single leaf or a whole subtree. The remaining elements
fold up along the deleted key's route. The sibling's own split bits all lie below the collapsed
branch, and nothing above it changes. The result therefore equals a rebuild without the leaf.

A deletion produces empty sealed parts, and empty content is the deletion marker. A stored empty
value is a non-empty ciphertext, so the two cannot be confused. Deleting an entry that is proven
absent is a no-op: no screen, no counter change and no authorization. Deletion requires a live
connection. A queued delete would need a sealed marker and a wallet-authenticated intent, and
neither exists yet. Deleting a pointer leaves its target intact. Deleting a target leaves its
pointers, and their next lookup reports absence
([pointer lookup](../ward_leaf_encryption.md#lookup)).

**Invariants.** Deletion changes the current tree, not the synchronized history: the entry can survive
on earlier roots ([the authenticated tree](../ward-trie.md)). Deletion also discards the entry's
last write counter. A later insert can then hide an intervening edit from conflict detection. The
[security gaps](../gaps.md#publication-and-reads) record this, and deletion is due to be redefined.

**Failure handling.** A proof against any other root is refused before the confirmation screen.
Interruption behaves as in F4.4: nothing changes until adoption.

**Verification.** The tests delete the last leaf, a leaf whose sibling is a leaf, and a leaf whose
sibling is a branch. The ladder geometry makes almost every sibling a branch, a shape that once
caused re-parenting bugs. Deleting and then re-inserting identical sealed content restores the
original root. The tests also show that a delete needs nothing but its own proof, and the host
implementations run the same vectors.

**Status.** Done on `jjanku/ward/trie`: remove advances the root, including branch collapse and the
empty tree.

## F4.6 Restore verified leaves into the offline queue

**Responsibility.** Let the user move a value that is proven to be in the wallet's tree into the
device's offline store, so that no unproven byte reaches flash. The record is either a pinned copy
for offline display or a pending change to publish again. The design below is a proposal,
followed by its open questions.

**Design.** The flow is verify, then ask, then write.

1. The device derives the lookup key from the namespace and identifier in the request. To
   restore an entry the user selects without naming it, the device instead opens the sealed
   identity and recomputes the lookup key from it
   ([F2.2](f2-authenticated-entries.md#f22-implement-identity-and-content-authentication)).
2. It verifies the leaf against a trusted root (F4.2) and opens the content. A pointer is kept as
   the value it resolves to, with both lookups proven against the same root.
3. It checks that the record fits before showing a screen. The store refuses when full and never
   evicts.
4. It shows the identity, the value, the kind of record, how fresh the root is, and any record
   being replaced. Replacing a different value requires a hold.
5. It writes exactly one record.

Today a pinned copy is restored this way against the current head. A pinned copy carries no write
authority. Restoring a value as pending turns a proven value into a new intent. The intent is
published later as a new change above the current head, never as a revert, in line with
[re-adding changes](../ward_roll_forward.md#changes-that-arrive-after-a-revert).

**Invariants.** Every stored value was proven and opened in this session. The record holds the
value only. The proof and the root are never kept.

**Failure handling.** The confirmation precedes a single record write. A power loss before the
write leaves nothing. A power loss after it leaves the complete record, because a record is
replaced in one storage write. Repeating a completed restore with identical bytes is a no-op.

**Open questions.**

- **Which roots qualify.** Restoring from the current head is simple. Restoring a deleted entry or
  a dead-branch value from an earlier root needs [F5](f5-chain-history.md) chain verification that
  ties that root to the wallet's history.
- **Conflict base.** A pending record proven at the current head can carry that head's counter, so
  the flush treats only later writes as conflicts. A record from an earlier root would carry none,
  like a [restored backup](../user_story.md#backing-up-local-work). Any differing published value
  then asks the user.
- **Provenance.** Should a record remember the root's counter or attestation time? Then later
  offline screens could say how old the value is.
- **Replay.** A proven leaf shows that this wallet once published the value. A backup's intent
  authentication shows that it queued the value. Neither proves the value should be queued now,
  so only the user's confirmation bounds replay.
- **Several leaves.** Restoring several leaves needs either one confirmation per entry or a batch
  confirmation whose interruption leaves a known prefix. On-device selection from snapshots is
  still a proposal.

**Status.** Not addressed on `jjanku/ward/trie`.

> **Conflict:** The plan marks this task as undecided. The host plan calls it F4_7 in its
> cross-chart milestone, while F4.7 is the test task here.

## F4.7 Test manual queue restore validation and interruption

**Responsibility.** Show that a restore stores a record only when a genuine leaf is proven and
the user approves it, and that no failure or interruption leaves a partial record.

**Design.** The tests run the real firmware against a scriptable host that serves both genuine and
tampered material from its own local store. Each case starts and ends with a snapshot of the offline
store and the stored head, so it can assert what changed.

- **Invalid proofs.** These are the F4.2 and F4.3 failures, applied to the restore path: a proof
  against another root, a relabelled split bit, malformed elements, and an absence claim for an
  entry that is present.
- **Tampered leaves.** A flipped ciphertext byte changes the digest, and the proof fails. Content
  sealed under another passphrase's keys fails at the root and again at the tag. A sealed
  identity moved from another entry fails the lookup key recomputation.
- **Unauthorized restores.** The user declines the restore. On the paired protocol, the request
  comes from a host that does not hold the WARD application role. On older transports, the user
  declines the prompt to reveal the value
  ([participants and channels](../ward-channels.md#wallet-channel)).
- **Capacity.** A full store refuses before any screen. An oversized value is refused before any
  screen. Replacing an existing record of the same entry succeeds in a full store.
- **Duplicates.** Identical bytes are a no-op. A pending change already stored for the entry
  appears on the replacement screen and needs a hold.

**Invariants.** After every rejected case, the offline store and the stored head are unchanged
byte for byte. After every accepted case, exactly one record changed.

**Failure handling.** Interruption tests cut power in the emulator at each await point. Cuts fall
before the proof, after the proof but before the screen, after the confirmation but before the
write, and immediately after the write. After restart, the store holds either the old state or
the complete new record, and no settlement entry is left for a restored change. A second restore
of the same leaf then behaves as a duplicate.

**Verification.** Unit tests cover parsing and the verification steps. Emulator device tests cover
the screens, the user's choices and power cuts. Seeded random tampering of proof and leaf bytes
runs in CI.

**Status.** Not addressed on `jjanku/ward/trie`. Its hostile tests cover malformed proofs, not the
restore flow.

## F4.8 Listing of all or filtered entries

**Responsibility.** List the entries of one application, or those matching a filter, and state
whether the list is complete. No listing exists yet. The rules are those of
[listing and restore](../ward_leaf_encryption.md#listing-and-restore).

**Design.** Lookup keys are keyed digests with no order by application, so a listing walks every
leaf of the verified trie. The key holder lists. Under the global key set that is the device; with
a [released application key](f3-confidential-entries.md#f33-release-application-keys-on-demand)
it can be the host. For each leaf the holder opens the content, which decides whose leaf it is,
then opens the identity stored beside the leaf and checks that it derives the leaf's lookup key. It
skips leaves of other applications and shows a pointer as a pointer without following it.

To show that the walk saw every leaf, the device streams all leaves in lookup-key order and
rebuilds the root with a stack of pending branches, at most one node per bit position. It accepts
the list only if keys strictly increase and the rebuilt root equals its trusted root. A listing of
entries proven one by one is cheaper, but the screen must say it may be incomplete.

**Invariants.** Under the global key set, a content tag failure is an error. Under per-application
keys, it marks another application's leaf, which is skipped. The device shows its listing only on
its own screen unless the user confirms an export
([what each party learns](../threat_model.md#what-each-party-learns)).

**Failure handling.** A missing identity is counted and the entry is shown as unnamed. An identity
that fails its tag or the key check is shown as invalid. A rebuilt root that does not match marks
the list incomplete. An interrupted stream keeps no state, so the next listing starts over.

**Verification.** A streamed rebuild matches the shared fixtures. Tests omit, duplicate or reorder
a leaf, swap identities, mix in another application's leaves under per-application keys and inject
a leaf from another root. Each case gives an incomplete or invalid result, never a silently short
list.

**Status.** Partly done on `jjanku/ward/trie`: a walk enumerates every entry under one root in key
order, so the host cannot hide, repeat or reorder one, with truncated proofs and no allocation.
Integration on the device, opening contents and identities, filtering and the screens remain.

## Related

- [The authenticated tree](../ward-trie.md) and
  [recovery after data loss in Evolu](../ward-trie.md#recovery-after-data-loss-in-evolu)
- [Entry privacy](../ward_leaf_encryption.md),
  [lookup](../ward_leaf_encryption.md#lookup) and
  [listing and restore](../ward_leaf_encryption.md#listing-and-restore)
- [From approval to adoption](../ward_transitions.md#from-approval-to-adoption) and
  [competing writers](../ward_transitions.md#competing-writers)
- [Threat model](../threat_model.md) and [security gaps](../gaps.md#publication-and-reads)
- [Offline changes and backup](../user_story.md#keeping-a-contact-while-offline)
- [Changes that arrive after a revert](../ward_roll_forward.md#changes-that-arrive-after-a-revert)
- [Verification coverage](../ward_testing.md) and
  [adversarial checks](../ward_adversarial_testing.md)
