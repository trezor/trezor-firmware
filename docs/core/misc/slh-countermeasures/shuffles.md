# Shuffles and delays

[Overview](index.md) · [Attacks](attacks.md) · [Recomputation](recomputation.md) · [Hardening the comparison](comparison.md) ·
**Shuffles and delays** · [Counting faults](lockout.md) ·
[Around the signer](surroundings.md) · [Hardening](hardening.md) · [Gaps](gaps.md) · [Testing](testing.md)

## In short

[Recomputation](recomputation.md) catches a fault that hits one pass. It
does not catch **the same fault on the same work in both passes**: both
passes then compute the same wrong value and agree. A glitch is timed from
a trigger, so an attacker who can repeat the timing can repeat the fault.

The shuffles take away the "same work": every pass draws a fresh random
order for the work that can run in any order, so the same moment in pass 2
lands on different work than in pass 1, and the passes disagree.

```mermaid
flowchart LR
    subgraph N["Without shuffles"]
        direction TB
        N1["Pass 1: tree 0, 1, 2, ...<br/>glitch at time t hits tree 5"]:::fault --> N2["Pass 2: tree 0, 1, 2, ...<br/>glitch at time t hits tree 5"]:::fault --> N3["Both wrong alike:<br/>they agree, released"]:::fault
    end
    subgraph Y["With shuffles"]
        direction TB
        Y1["Pass 1: tree 9, 2, 13, ...<br/>glitch at time t hits tree 13"]:::fault --> Y2["Pass 2: tree 4, 11, 0, ...<br/>glitch at time t hits tree 0"] --> Y3["Passes disagree:<br/>refused, counted"]:::guard
    end
    classDef fault fill:#fde2e2,stroke:#c0392b,color:#000
    classDef guard fill:#e3f4e1,stroke:#2e7d32,color:#000
```

Five orders are shuffled, each drawn per pass from the hardware RNG:

| shuffled | share of a signature's hashes (128s) | same work hit twice |
|---|--:|---|
| the FORS trees | 7.7% | 1 in 14 |
| the 32 subtrees of each FORS tree | (the same 7.7%) | 1 in 32; with the tree order 1 in 448 |
| the chains of each WOTS signature | 0.3% | 1 in 35 |
| the leaves of each layer tree (two-level order) | 91.8% | 1 in 512 |
| the chains inside each leaf's WOTS key (cyclic order) | (the same 91.8%) | 1 in 35; with the leaf order 1 in 17,920 |

An order hides little where there is little to order: the levels above a
tree's parts have 16, 8, 4, 2 and 1 H calls. Those are hashed twice
instead and compared ([H29](hardening.md#h29-every-level-of-a-shuffled-tree-hashed-twice)): the same wrong node in both passes
then takes two faults a pass.

### Cost

| | C | Rust |
|---|--:|--:|
| flash, all four (T3W1 secmon, small) | 1,160 B | 1,504 B |
| FORS-tree order | 164 B | 388 B |
| WOTS chain order | 104 B | 164 B |
| layer-tree leaf order | 600 B | 654 B |
| chain order in a leaf | 116 B | 150 B |
| FORS subtree order (2026-12-30; benchmark image) | 712 B | 492 B |
| the second hash of each level (2026-12-30; benchmark image) | 932 B | 1,128 B |
| time (Safe 7) | 0.6% (128s redundant 7,406 → 7,451 ms) | similar |
| time, subtree order and second hash (simulated, [cost](cost.md#the-measures-of-2026-12-29-and-30)) | 128s +82 ms (1.2%), Bonsai +135 ms (1.1%), leanSPHINCS-160 +15 ms (0.1%) | 128s +118 ms (1.6%), Bonsai +125 ms (1.0%), leanSPHINCS-160 +15 ms (0.1%) |
| RAM | 14 B of session for the FORS order, up to 64 B of stack for a chain order | |

### What the attacker needs now

Measured with one fault repeated at the same hash call of both passes
(host model of the C signer, SLH-DSA-SHA2-128s, 1,000 fault pairs a build):

| build | the faulty signature gets out |
|---|--:|
| no shuffles | 88.6% of fault pairs |
| the first four orders (until 2026-12-29) | 0.5% (175× harder) |
| all five orders, every level hashed twice (default) | 0 of 1,000 (95%: 0 to 0.4%); 0.03% from the rates per place |

Every miss is a detection: the passes disagree, the unit is refused and
counted, and the [lockout](lockout.md) stops signing after 3. So the
attacker needs a few thousand fault pairs for one success, but gets 3
detected attempts per boot. The 0.5% was nearly all FORS (7.9% of a pass,
1 in 14); FORS is now 1 in 448 (measured in FORS alone: 8 of 3,600), a
layer tree's H nodes none (0 of 600), which leaves 0.02% from FORS and
0.005% from the layer trees' leaves.

### New avenues

- **The RNG.** The orders come from the hardware RNG. An attacker who can
  fault or bias it (a stuck output) gets the plain order back, and with it
  plain redundancy. A draw outside the range is refused, but a valid,
  repeated order is not detectable.
- **Watching the order.** An attacker who sees which work runs (power
  analysis of each leaf's pattern) can aim the fault at the same work in
  each pass. Then the passes agree, the result verifies, and only the
  lockout bounds the misses.
- **Random delays are a pattern.** Their busy loops are themselves
  something to synchronize on; that is why they are off by default.

## In depth

### The five orders

- **FORS trees** (`SLH_SHUFFLE_FORS`): each pass computes the k trees in its
  own order; a tree is compared by its index and released at its place, so
  the output is the same. Another tree with probability 1 - 1/k (13 in 14
  for 128s). A pass keeps the set of trees it has done, a bit per tree (64
  bits where more than 32 trees are allowed: SLH-DSA-128f has 33), so a
  faulted order that repeats a tree or names one outside the signature is
  refused before it computes or writes anything.
- **Subtrees of a FORS tree** (`SLH_SHUFFLE_SUBTREES`,
  [H30](hardening.md#h30-a-fors-trees-subtrees-in-a-random-order)): each FORS tree is built as a layer tree is, cut into 2^5
  subtrees built in a random order, each by the routine that built the
  whole tree before (the backend's FORS walk where it has one), then the
  five levels above them, each level's H calls in a random order. Another
  subtree with probability 31 in 32. Not with secrets drawn in bulk from
  one stream (leanSPHINCS-160): a stream has one order
  ([G32](gaps.md#g32-fors-trees-built-from-one-stream)).
- **WOTS chains** (`SLH_SHUFFLE_WOTS`): each WOTS signature's chains in a
  fresh order (34 in 35 for 128s). Not with secrets drawn in bulk from one
  stream (leanSPHINCS-160), whose chains follow the stream.
- **Layer-tree leaves** (`SLH_SHUFFLE_LEAVES`): each layer tree is built in a
  random two-level order: cut into 2^5 parts built in a random order, each
  cut the same way down to the leaves, then each cut level's H calls in a
  random order. Every slot of the build holds a uniformly random leaf
  (1/512 for 128s), with 2^5 nodes kept per cut level instead of a whole
  level (8 KB). Keygen keeps the plain order. Each cut level is hashed a
  second time in index order and compared (`SLH_TREE_RECHECK`,
  [H29](hardening.md#h29-every-level-of-a-shuffled-tree-hashed-twice)), in the layer trees below the top one and in the FORS
  trees.
- **Chains inside a leaf** (`SLH_SHUFFLE_CHAINS`): each leaf's WOTS key runs
  its chains in a random cyclic order (a uniform start and a stride coprime
  to len), from one RNG word per leaf; a hardware draw per chain would cost
  about 0.25 s a signature. The chain ends still enter T_len in index
  order. Every backend takes the order (`slh_wots_params.start`,
  `stride`).
- **Layers stay in order**: each signs the root of the one below.

The shuffles are guarded, because their indices say where bytes go: a draw
outside the order fails the shuffle before the swap; each FORS tree, WOTS
chain, layer-tree part, FORS subtree and H pair is checked at use (in
range, not yet done in this pass); a leaf's chain order is in range by construction, and a
stride sharing a factor with len repeats chains, which makes that pass's
key wrong and the comparison catches it. A faulted order is refused and
counted; it can neither write outside the signature nor repeat a unit and
leave another unwritten. Skipping the shuffle only returns the signer to
plain redundancy.

In the interleaved mode (`SLH_REDUNDANCY_INTERLEAVED`) every part is computed
twice back to back, so a second glitch at a fixed offset hits the same part
whichever it is: the FORS and WOTS orders do not help there (the layer-tree
orders still do). That mode relies on random delays; the default mode keeps
the passes far apart, each with its own orders.

### What each shuffle buys

Host model (`tests/test_slh_shuffle_fault.c`, `make shuffle_fault`; the C
signer, SLH-DSA-SHA2-128s, 1,000 fault pairs per build, 2026-12-22): the
same fault at the same hash call of both passes, the call drawn uniformly
over a pass. A pass's calls count from its first unit (since 2026-12-30:
pass 2 replays R's search before its units, [H28](hardening.md#h28-r-derived-a-third-time), and counted from the
pass's start the two faults never met: the model saw nothing, which an
attacker who triggers on a step would not share). The fault is a flipped
bit in a hash output, a skipped hash, or a skipped chain step. A leak is a released signature that is invalid,
or in which a WOTS key signs another value than in the fault-free
signature. Without shuffles, 883 of 886 leaked signatures verify.

| the fault lands in | share of a pass | shuffle | without it | with it |
|---|--:|---|--:|--:|
| a FORS tree | 7.7% | FORS-tree order | 1 (154 of 154) | 1/14 (10 of 154) |
| | | subtree order, the tree order on (2026-12-30: draws in FORS only) | 1/14 (36 of 600) | 1/448 (8 of 3,600) |
| a WOTS signature of a root | 0.3% | WOTS chain order | 1 (82 of 82 chain-step skips) | 1/35 (2 of 82) |
| a layer-tree leaf | 91.8% | leaf order, the chain order on | 1/35 (50 of 1,836) | 1/17,920 (0 of 1,836) |
| | | chain order in a leaf, the leaf order on | 1/512 (4 of 1,836) | 1/17,920 (0 of 1,836) |
| | | both | 1 (1,610 of 1,836; the rest are top-layer faults, refused against PK.root) | 1/17,920 |
| a layer tree's H node | 0.3% | every level hashed twice, the leaf order on (2026-12-30: draws in the nodes only) | 4 of 600 | 0 of 600 (each refused in pass 1 already, by the second hash) |

| build (the default per-unit mode unless named) | a hash flipped or skipped | a chain step skipped |
|---|--:|--:|
| no shuffles (reference) | 88.6% | 88.6% |
| all five, every level hashed twice (default, 2026-12-30) | 0 of 1,000 (95%: 0 to 0.4) | 0 of 1,000 |
| the first four (without the subtree order and the second hash; 2026-12-22) | 0.5% (95%: 0.2 to 1.2) | 0.2% |
| without the FORS-tree order | 7.8% | 0.2% |
| without the WOTS chain order | 1.1% | 8.2% |
| without the leaf order | 2.8% | 1.8% |
| without the chain order in a leaf | 0.8% | 0.4% |
| no shuffles, random delays | 0.0% (95%: 0 to 0.4) | 0.2% |
| per-step mode, its shuffles | 8.0% | 8.2% |
| per-step mode, no shuffles | 88.6% | 88.6% |
| per-step mode, no shuffles, random delays | 1.5 to 2.2% | 5.9% |
| signature recomputation with verification, all four | 0.3% | 0.0% |
| signature recomputation with verification, no shuffles | 88.3% | 80.6% |

- Verification does not stop this attack: the leaked signatures verify.
- The places differ in what a hit is worth. A layer-tree fault makes a WOTS
  key of the layer above sign another root; the higher the layer, the more
  messages pass through that key (1 in 512 at the top of 128s). A FORS
  fault makes a bottom-layer WOTS key sign another FORS key, which serves
  only messages that land on the same bottom leaf (1 in 2^63).
- The rows of 2026-12-22 predate the masked release ([H1](hardening.md#h1-masked-release)): a unit both
  passes agreed on reached the caller's buffer at its step, and the model
  counted it. With the mask only the last step releases, after the final
  verification, so a WOTS signature with a cut chain no longer gets out
  (the 0.2% of chain-step skips); the model follows that now.
- Random delays alone did as well as the four shuffles here, but the model
  favors them: it repeats the fault at the same call count. An attacker who
  triggers on a leaf's power pattern re-synchronizes past a delay, not past
  a shuffle.
- Limits: a host model of the C signer with faults at hash calls.

### Random delays

`SLH_RANDOM_DELAYS` (off) runs dummy hash calls before work: up to 2^2 per
leaf (`SLH_JITTER_LEAF_BITS`), 2^8 per unit and 2^15 per pass (about 50
ms), so the distance between the two computations is unpredictable. Off
by default: the busy loops can serve as a synchronization point, and the
shuffles do better against an attacker who triggers on patterns. Flash:
124 B (C), 656 B (Rust).

### Compared with Prest and Thillard

The idea comes from a talk: T. Prest, A. Thillard (PQShield), "Attacking
and Protecting SLH-DSA against Fault Injections", IHP, Paris, 11 October
2024 ([slides](https://tprest.github.io/pdf/slides/fault-ihp-2024.pdf),
video DOI 10.57987/IHP.2024.T3.WS1.015). Their attacker sees which
operation runs and injects the same fault on the same operation in every
computation; plain redundancy then fails every time. With a random order,
a fault slot holds the same operation in two runs with probability 1/N for
a pool of N interchangeable operations.

| | Prest, Thillard | this signer |
|---|---|---|
| shuffled | every level of each FORS and hypertree tree, every step of the WOTS chains; dummies where few operations remain | the k FORS trees and each tree's 32 subtrees; the chains of each WOTS signature; the layer trees' leaves (two-level), their H calls per level, each leaf's chains (cyclic) |
| run in order | the roots | inside a FORS subtree; the steps of a chain; the layers |
| same fault succeeds (128s, two computations) | 5.5e-6 (PRF) to 4.5e-2 (their H0 pool) | layer-tree F and PRF 5.6e-5; T_len 2.0e-3; the H calls above a tree's parts hashed twice (none on one fault a pass); FORS work 2.2e-3; WOTS signing 2.9e-2 |
| checks | assumed secure | hardened: verdict word, infection, copy check, counts, lockout, index guards |

### What remains

- the chain order is cyclic (35 × 24 orders per leaf, not 35!): the same
  1/35 for one fault, but one chain seen fixes the rest;
- inside a FORS subtree (128 leaves for 128s, 32 for Bonsai) the build is
  in index order: 1 in 448 over the k trees for 128s (a leaf order there
  would give 1 in 57,344, at about two draws a leaf);
- the sets that draw a FORS tree's secrets from one stream have no subtree
  order: 1 in k ([G32](gaps.md#g32-fors-trees-built-from-one-stream));
- small trees: a layer tree of 2^h leaves gives 2^-h (leanSPHINCS-160's
  lower layers 1/32, 128f's 1/8), per set in
  [gaps](gaps.md#g30-what-the-hardening-leaves-open);
- the H calls above a tree's parts are hashed twice, not hidden: two
  faults a pass there ([H29](hardening.md#h29-every-level-of-a-shuffled-tree-hashed-twice)); the top layer's are compared with
  PK.root.

### Tests

- `make shuffle_fault` (the tables above; 19 builds, three fault models of
  1,000 signatures each; not part of `make test`).
- Host tests inject each fault in each pass with every shuffle on and off
  (`test_slh_sign fault`); the faulted orders are refused and counted.
