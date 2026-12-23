# SLH fault countermeasures

How the SLH signer (`core/embed/sec/slh`, see
[SLH signing framework](slh-signing-framework.md)) stops a fault from
turning a signature into a forgery, and where each countermeasure lives in
the code.

## The attack

A hash-based signature releases WOTS one-time signatures of tree nodes. A
fault in one hash computation (a glitch, a skipped instruction) makes a
WOTS key sign a wrong node. The attacker then holds two signatures of
different nodes under one WOTS key, and can forge a subtree under it
(Castelnovi, Martinelli, Prest, PQCrypto 2018; Genêt, TCHES 2023). The
faulty signature may even verify, so checking it is not enough. BIP 363
makes a countermeasure a MUST wherever faults are a concern.

## What the signer does

Every signature is computed twice and every piece is compared before it
leaves. On top of that, the comparison itself is hardened against a second
fault that skips it or forces its verdict.

```
 begin ── R, message digest, positions; nonce; shuffled orders; refuse if
   │      the fault count reached the limit
   ▼
 pass 1 ── unit by unit (each FORS tree, each layer), in a fresh order:
   │       SHA-256 of (unit, index, bytes) kept per unit, nothing released
   ▼
 pass 2 ── the digest and positions derived again from R; every unit again,
   │       in another fresh order, into the signer's own buffer:
   │         compare its SHA-256 with pass 1's      → verdict as a word
   │         infect the bytes with any difference    → noise if they differ
   │         verdict read again from memory
   │         copy to the caller's signature, copy checked
   │       a difference: wipe, count a fault, refuse
   ▼
 final check ── every unit done once, the signature's length reached
   │            (the whole-signature modes also verify it against
   │            PK.root; the default per-unit mode does not); sets the token
   ▼
 finish ── releases only with the token, read twice
```

## Countermeasures

| countermeasure | stops | where | switch, default |
|---|---|---|---|
| **Recomputation with per-root comparison**: two passes, each unit compared before release (Genêt; Castelnovi, Martinelli, Prest; BIP 363) | one faulty computation | `slh_steps.c`: `unit`, `final_check` | `SLH_HAVE_REDUNDANT`, `SLH_WHOLE_UNIT_CHECK`: on |
| Digest and positions derived again in pass 2 | a fault on the digest or the positions pass 1 used | `slh_steps.c`: second pass re-derives from R in the signature | with the above |
| **Verdict as a word**: a difference changes the word arithmetically, not by a branch; checked twice, the second check (and the copy check) against `OK_WORD` read from memory | a skipped compare or a flipped flag reading as "agree" | `agree_word`, `run_unit_checked`, `final_check` | `SLH_FAULT_HARDENING`: on |
| **Randomized infective release**: the bytes XORed with K(x) ^ K(y), keyed with SK.seed and a per-signature nonce (Gierlichs, Schmidt, Tunstall; randomized after Lomné, Roche, Thillard and Battistello, Giraud) | a skipped verdict releasing a faulty unit: it releases noise | `infect` | `SLH_FAULT_HARDENING`: on |
| **Poison**: buffers filled with a fixed byte before pass 2 writes | a skipped second computation leaving pass 1's bytes | `POISON` in `slh_steps.c` | always |
| **Unit counts**: each pass counts its units; the final check wants every unit exactly once | skipped or repeated units, a skipped step counter | `units_done`, `final_check` | always |
| Copy check: the unit compared again after copying to the caller | a fault during the copy | `unit` | `SLH_FAULT_HARDENING`: on |
| **Release token**: finish releases only with the token the final check sets, read twice | jumping straight to finish | `slh_sign_finish` | always |
| Mode and parameter pointer kept as words and checked each step; per unit only a session confirmed single-pass (mode and flag read again, the constant from memory) takes the unchecked path, none with `SLH_REQUIRE_REDUNDANT` | a flipped bit or a faulted dispatch switching the session to single-pass mode | `slh_steps.c`: session words, `run_unit`, `single_confirmed` | always |
| **Verify before release** (the whole-signature modes only; the default per-unit mode runs no full verification): the signature verifies against PK.root | a result that does not verify: a WOTS signature's chain cut short in both passes, a wrong cached top tree. Not a tree faulted alike in both passes: that signature verifies | `final_check`, `verify_body` | `SLH_HAVE_VERIFY`: on |
| Top layer's path checked against PK.root | a wrong cached node from keygen's cache | `unit` (top layer) | always |
| **Shuffles**: the FORS trees and each WOTS signature's chains in a fresh order every pass (after Prest, Thillard, IHP talk 2024, at a coarser grain) | the same fault at the same moment hitting the same work in both passes | `shuffle`; `slh_steps.c`, `slh_sign.c` | `SLH_SHUFFLE_FORS`, `SLH_SHUFFLE_WOTS`: on |
| **Lockout**: after `SLH_FAULT_LIMIT` detected faults signing is refused until reset | an attacker calibrating the glitch over many tries | `fault_detected`, begin | `SLH_FAULT_LIMIT=3` |
| HASH guard: while signing, smcalls that use the HASH engine stop the device, the HASH driver stops it on any use, and the signer refuses to re-enter | a second user of the HASH engine changing its state mid-signature | `smcall_dispatch.c`, `hash_processor.c`, `slh_secure_bench.c` busy word | always where the signer drives HASH (secmon, T3B1 kernel) |
| Message changed between the passes: refused, not counted as a fault | a caller who edits the message turning a refusal into a lockout | `msg_unchanged` | always |

## Infective release

A faulty unit leaves only as noise, even when a second fault skips the
comparison. Before release, `infect()` (`slh_steps.c`) XORs the unit's
bytes with a mask from both passes' digests x and y:

```
buf ^= K(x) ^ K(y),  K(d) = HMAC-SHA256(SK.seed, nonce || d || block#), per 32-byte block
```

Equal digests give a zero mask and the bytes are released unchanged;
different digests give a pseudorandom mask that nobody without SK.seed can
remove. It is arithmetic, not a branch, so skipping a check does not bypass
it. The nonce is fresh per signature (hardware RNG), because deterministic
infection was broken (Lomné, Roche, Thillard 2012; Battistello, Giraud
2013); the scheme follows Gierlichs, Schmidt, Tunstall (2012). It costs
276 B of flash (`SLH_HARDEN_INFECT`), 32 B of RAM and two HMACs per 32
bytes of each unit: 1.2-1.4% of a redundant signature on the Safe 7
(128s 7,381 → 7,292 ms without it). Without it the copy check still stops a skipped verdict
in the host tests; infection is what holds when that check is skipped too.

## Shuffles

The attack that defeats redundancy is the same fault on the same work in
both passes, so the two computations agree. A glitch is timed from a
trigger; each pass therefore draws a fresh order of its independent work
(Fisher-Yates on the hardware RNG; after Prest and Thillard, see below),
and the same
delay in pass 2 hits different work:

- FORS trees (`SLH_SHUFFLE_FORS`): each pass computes the k trees in its
  own order; a tree is compared by its index and released at its place, so
  the output is the same. Another tree with probability 1 - 1/k (13 in 14
  for 128s). Needs a mode that releases trees by place (the default
  per-unit check, signature recomputation). A pass keeps the set of trees
  it has done, a bit per tree (64 bits in a build that allows more than 32
  trees: SLH-DSA-128f has 33), so a faulted order that repeats a tree or
  names one outside the signature is refused before it computes or writes
  anything.
- WOTS chains (`SLH_SHUFFLE_WOTS`): every WOTS signature's chains in a fresh
  order (34 in 35 for 128s), in the passes that sign a WOTS signature
  whole (see below); not with secrets drawn in bulk from one stream
  (leanSPHINCS-160), whose chains follow the stream.
- Layer-tree leaves (`SLH_SHUFFLE_LEAVES`): signing builds each layer tree
  in a random two-level order. The tree is cut into 2^5 parts, built in a
  random order, each cut the same way down to the leaves; then each cut
  level's H calls in a random order. Every slot of the build holds a
  uniformly random leaf (1/512 for 128s), for 2^5 nodes per cut level
  instead of a whole level (8 KB). Keygen keeps the plain order.
- Layer-tree chains (`SLH_SHUFFLE_CHAINS`): each leaf's WOTS key runs its
  chains in a random cyclic order, a uniform start and a stride coprime to
  len, from one RNG word per leaf (a hardware draw per chain would cost
  about 0.25 s a signature). The chain ends still enter T_len in index
  order. Every backend takes the order (`slh_wots_params.start`, `stride`).
- Layers stay in order: each signs the root of the one below.

Where the two computations of the same work run back to back, the
order of the work does not help: in the per-step mode
(`SLH_REDUNDANT_PER_STEP`) every part (a WOTS chain value, an auth path, a
FORS tree's secret and path) is computed twice in a row and compared, so a
second glitch at a fixed offset from the first hits the same part
whichever part it is. That mode signs each WOTS chain as a part of its
own, in index order: `SLH_SHUFFLE_WOTS` has no effect there (nor in the
first pass of `SLH_WHOLE_PASS1_HASH`, which signs part by part; its second
pass is shuffled), and `SLH_SHUFFLE_FORS` is off. The layer-tree shuffles
still apply: each computation of an auth path builds its tree in a fresh
order, so the same offset in the second lands on another leaf. Against
the repeated glitch on a WOTS chain the per-step mode relies on time:
random delays (`SLH_RANDOM_DELAYS`, off by default) make the distance
between the two computations unpredictable. The default and CI mode (the
whole signature, checked per unit) has passes far apart, each with its
own orders.

The shuffles themselves are guarded, because their indices say where bytes
go:

- a draw outside the order (a fault skipping the reduction) fails the
  shuffle before the swap;
- each FORS tree is checked at use: in range and not yet computed in this
  pass (a bitmask per pass), before it indexes a digest; its place is
  checked inside the signature and the room counted from there;
- each WOTS chain likewise: in range and not yet done, before it reads a
  digit or writes a chain;
- each layer-tree part and H pair likewise, per cut level;
- a leaf's chain order is in range by construction (start and stride
  reduced mod len); a stride sharing a factor with len repeats chains, the
  key comes out wrong in that pass and the comparison catches it.

A faulted order is refused and counted as a detection; it can neither
write outside the signature nor repeat a unit and leave another
unwritten. Skipping the shuffle only returns the signer to plain
redundancy. An attacker who watches the order (power analysis) can still
aim the fault at the same work in each pass: the passes then agree, the
result verifies, and nothing else stops it; the lockout only bounds the
misses. Host tests (`test_slh_sign fault`) inject each fault in each
pass.

The layer-tree shuffles cost 704 B of flash (T3W1 secmon, fast) and 0.6%
of a signature on the Safe 7 (128s redundant 7,406 → 7,451 ms, SHRINCS
cached redundant 4,887 → 4,919 ms, progress bar on, 3 runs). The FORS and
WOTS-signature shuffles cost 244 B of flash (248 B small), 14 B of session RAM for the FORS
order, up to 64 B of stack for a chain order, and k RNG draws per pass plus
len - 1 per WOTS signature.

### What each shuffle buys

Measured on the host (`tests/test_slh_shuffle_fault.c`, `make
shuffle_fault`; the C signer, SLH-DSA-SHA2-128s, 1,000 fault pairs per
build, 2026-12-22): the same fault at the same hash call of both passes,
the call drawn uniformly over a pass. The fault is a flipped bit in a hash
output, a skipped hash, or a skipped chain step. A leak is a released
signature that is invalid, or in which a WOTS key signs another value than
in the fault-free signature. Without shuffles 883 of 886 leaked signatures
verify: a node faulted alike in both passes enters the authentication path
and the root the next layer signs.

The chance that the second fault lands on the work of the first, by where
it lands (measured as leaks of draws in that place):

| the fault lands in | share of a pass | shuffle | without it | with it |
|---|--:|---|--:|--:|
| a FORS tree | 7.7% | FORS-tree order | 1 (154 of 154) | 1/14 (10 of 154) |
| a WOTS signature of a root | 0.3% | WOTS chain order | 1 (82 of 82 chain-step skips) | 1/35 (2 of 82) |
| a layer-tree leaf | 91.8% | leaf order, the chain order on | 1/35 (50 of 1,836) | 1/17,920 (0 of 1,836) |
| | | chain order in a leaf, the leaf order on | 1/512 (4 of 1,836) | 1/17,920 (0 of 1,836) |
| | | both | 1 (1,610 of 1,836; the rest are top-layer faults, refused against PK.root) | 1/17,920 |

Leaks per fault pair, by build (the default per-unit mode unless named):

| build | a hash flipped or skipped | a chain step skipped |
|---|--:|--:|
| no shuffles (reference) | 88.6% | 88.6% |
| all four (the default) | 0.5% (95%: 0.2 to 1.2) | 0.2% |
| without the FORS-tree order | 7.8% | 0.2% |
| without the WOTS chain order | 1.1% | 8.2% |
| without the leaf order | 2.8% | 1.8% |
| without the chain order in a leaf | 0.8% | 0.4% |
| no shuffles, random delays (`SLH_RANDOM_DELAYS`) | 0.0% (95%: 0 to 0.4) | 0.2% |
| per-step mode, its shuffles (no FORS order; the WOTS order has no effect) | 8.0% | 8.2% |
| per-step mode, no shuffles | 88.6% | 88.6% |
| per-step mode, no shuffles, random delays | 1.5 to 2.2% | 5.9% |
| signature recomputation with verification, all four | 0.3% | 0.0% |
| signature recomputation with verification, no shuffles | 88.3% | 80.6% |
| signature recomputation without verification, no shuffles | 88.6% | 88.6% |

- All four together make the second fault about 175 times harder (88.6%
  to 0.5%; predicted from the places and chances above: 0.57%, the FORS
  trees' 7.7% x 1/14 dominating).
- Verification does not stop the attack: the leaked signatures verify.
  Where it runs (the whole-signature modes) it catches the results that
  do not, the chain steps skipped in a WOTS signature (80.6% against
  88.6%).
- Every miss is a detection: the passes disagree, the unit is refused and
  counted, and `SLH_FAULT_LIMIT` detections refuse signing until a reset.
  The count is in RAM unless `SLH_FAULT_STORE` keeps it, so without the
  store the chances above are all an attacker has to overcome.
- The places differ in what a hit is worth. A layer-tree fault makes a
  WOTS key of the layer above sign another root; the higher the layer,
  the more messages pass through that key (1 in 512 at the top of 128s).
  A FORS fault makes a bottom-layer WOTS key sign another FORS key, which
  serves only messages that land on the same bottom leaf (1 in 2^63).
  The leaf and chain orders guard the first at 1/17,920; the FORS order
  guards the second at 1/14.
- Random delays alone did as well as the four shuffles here, but the
  model favors them: it repeats the fault at the same call count. An
  attacker who triggers on a leaf's power pattern re-synchronizes past a
  delay, not past a shuffle.
- Limits: a host model of the C signer with faults at hash calls; tree-node
  hashes had 4 draws a build (2 of 4 leak without the leaf order, 0 of 4
  with it).

## Shuffling compared with Prest and Thillard

The idea comes from a talk, not a paper: T. Prest, A. Thillard
(PQShield), "Attacking and Protecting SLH-DSA against Fault Injections",
IHP, Paris, 11 October 2024
([slides](https://tprest.github.io/pdf/slides/fault-ihp-2024.pdf),
video DOI 10.57987/IHP.2024.T3.WS1.015).

Their attacker sees which operation runs (not its operands) and injects
the same fault on the same operation in every computation; comparisons
are assumed secure. Plain redundancy then fails every time (their gdb
proof of concept: 100%). With a random order, a fault slot holds the same
operation in two runs with probability 1/N for a pool of N interchangeable
operations: randomizing 168 FORS leaf operations in sloth, they measured
55 successes in 10k for r = 2 (1/168 expected) and 2 in 200k for r = 3.

| | Prest, Thillard | this signer |
|---|---|---|
| shuffled | every level of each FORS and hypertree tree (leaves up), every step of the WOTS chains; dummies where few operations remain | the k FORS trees; the chains of each WOTS signature; the layer trees' leaves (two-level), their H calls per level, each leaf's chains (cyclic) |
| run in order | the roots | inside a FORS tree; the steps of a chain; the layers |
| same fault succeeds (128s, r = 2) | 5.5e-6 (PRF) to 4.5e-2 (their H0 pool) | layer-tree F and PRF 1/(512 * 35) = 5.6e-5; T_len 1/512 = 2.0e-3; H from 1/256 at the leaves to 1 at the root; FORS work 1/14 = 7.1e-2; WOTS signing 1/35 = 2.9e-2 |
| share of the hashes (128s, no cache) | all | layer trees 92% (now shuffled), FORS 8% (tree order only), WOTS signing 0.1% |
| computations | r | 2 |
| checks | assumed secure | hardened: verdict word, infection, copy check, counts, lockout, index guards |

Before the layer-tree shuffles, this shuffle protected little against
their attacker: the same fault in both passes of a layer tree build (92%
of the work) made both passes agree, and the unit was released. A faulty node off the signing leaf's path
enters the authentication path and the root the next layer signs, so the
signature can even verify; the default per-unit mode runs no full
verification anyway. The seconds between the passes do not stop an
attacker who triggers on operation patterns. The lockout bounds detected
attempts, but its count is in RAM and a reset clears it.

The layer-tree leaves and chains are now shuffled (above): a fault on a
chain or leaf of a layer tree hits the same work in both passes with
probability 5.6e-5 or 2.0e-3, not 1. Remaining, against their attacker:

- the chain order is cyclic (35 * 24 orders per leaf, not 35!): the same
  1/35 for one fault, but one chain seen fixes the rest;
- the H calls near each root: 1/2 one level below, 1 at the root (no
  order can change; dummies, or computing those few nodes a third time);
- the same two-level order inside each FORS tree (1/57,344 over the k
  trees for 128s, today 1/14), through the backends' own FORS walk;
- dummy operations near the roots, where the pools are small.

## Hardening parts

`SLH_FAULT_HARDENING` (on) turns on five parts, each with its own switch
(T3W1 secmon flash, fast; time on the Safe 7 with the progress bar,
interrupts on, 3 runs, 128s redundant signature 7,381 ms and SHRINCS
cached 4,880 ms with all parts on):

| part | switch | flash | 128s time | SHRINCS time |
|---|---|--:|--:|--:|
| infective release | `SLH_HARDEN_INFECT` | 276 B | 89.6 ms (1.2%) | 70.2 ms (1.4%) |
| copy check: the released bytes hashed again | `SLH_HARDEN_COPY` | 112 B | noise | noise |
| unit counts and lengths in the verdict word | `SLH_HARDEN_COUNTS` | 52 B | noise | noise |
| lockout after `SLH_FAULT_LIMIT` detections | `SLH_HARDEN_LOCKOUT` | 12 B | noise | noise |
| poison before the second computation (only the signature-recomputation and per-step modes; the default per-unit check releases nothing from pass 1) | `SLH_HARDEN_POISON` | 0 B in the default mode | - | - |
| all of them | `SLH_FAULT_HARDENING` | 476 B | 102.2 ms (1.4%) | 75.0 ms (1.5%) |

Noise: the poison-off firmware is byte-identical to the default one and
timed within 0.1% of it.

The verdict word read twice and the release token are always on.

## Modes

| mode | how | RAM | when |
|---|---|---|---|
| **recomputation with per-root comparison** (default) | pass 1 keeps 8 bytes of a SHA-256 per unit; pass 2 compares each unit before release | 8 B per unit: 168 B for 128s and SHRINCS | ships |
| signature recomputation (`SLH_WHOLE_UNIT_CHECK=0`) | the whole signature twice in the signer's buffer, compared at the end (Genêt; RFC 9814 §5) | a signature buffer (7.9 KB for 128s) | comparison |
| interleaved subtree recomputation (`SLH_REDUNDANT_PER_STEP=1`) | each part twice, back to back (Castelnovi, Martinelli, Prest; BIP 363) | a part buffer | comparison |

The default keeps the two computations a whole pass apart in time, checks
every unit before it leaves and needs no signature buffer.

## The per-unit digest: 8 bytes

Pass 1 keeps the first 8 bytes of each unit's SHA-256
(`SLH_UNIT_SHA_LEN`), not all 32. The table has k + d entries, 55 with
128f's limits, and with every byte kept SLH-DSA-SHA2-128f beside the
20-byte sets did not fit the T3T1 kernel's RAM (116 B over).

| session, C signer (`sizeof`, Cortex-M33) | 32 B kept | 8 B kept |
|---|--:|--:|
| 128s and SHRINCS | 2,080 B | 1,576 B |
| with leanSPHINCS-160 and Bonsai (CI's default) | 3,120 B | 2,520 B |
| with those and 128f | 4,472 B | 3,152 B |
| 128s, SHRINCS and 128f | 3,552 B | 2,232 B |

What the length decides, and what it does not:

- A unit that a fault changed in the second pass only is released if its
  digest agrees with the first pass's in the bytes kept: 2^-64 a try.
- A try is a fault injected into a signature on the device, never a
  computation. The unit worth releasing (a one-time key's second
  signature, another FORS secret) holds values the attacker does not have,
  so its digest cannot be worked out ahead, and no fault or message chosen
  for it. A miss is a refusal, which the lockout counts.
- It is no collision search: the stored digest is one given value, not one
  of a pair to be found.
- A fault in the first pass only releases nothing faulty: what leaves is
  the second pass's unit.
- The same fault in both passes agrees at any length. The shuffles and the
  delays are there for that, not the digest.
- The infection takes the same bytes as the comparison, so its mask is
  nothing exactly where the comparison agrees. The comparison's bound is a
  constant in the code (one mode and one length a build), not a count in a
  register that a fault could shorten.

| bytes kept | a try | a year of nothing but faulted signatures on one device (128f, a second each) | with the persistent count (10 tries a wipe) |
|--:|--:|--:|--:|
| 32 | 2^-256 | none | none |
| **8** | 2^-64 | 2^-39 | 5 × 10^-19 |
| 4 | 2^-32 | 0.7% | 2 × 10^-9 |

4 bytes is possible (`SLH_UNIT_SHA_LEN=4`): a try is still a fault on the
device, one release in about 136 years of them. It is not recommended:
that is near 1% a year against one device from single faults; the lockout
does not close the gap, as it counts a boot's refusals and a reset starts
it again (the persistent count would); and it saves only 4 more bytes an
entry (220 B of the 1,760). A production build does not compile with
fewer than 8. `SLH_UNIT_SHA_LEN=32` keeps every byte, as before the
switch. At 8 bytes the digest is far from the weakest part: the same fault
in both passes succeeds for about 0.5% of effective fault pairs (the
shuffles' section).

An independent review of the change (2026-12-23) found no route on which
8 bytes give more than 2^-64 a try, and set the conditions it follows: one
length a build, a constant in the code; the comparison, the copy check and
the infection on the same bytes; and a digest left uncomputed never equal
to an entry left unwritten (below).

### A digest left uncomputed

A unit's digest is taken in three places: for the table, for the verdict
and for the copy check. Each starts from its own pattern (`0xA5`, `0x5A`,
`0xC3`), and a table entry never written is zero. Before, all four were
zero: with the three calls skipped (and the unit faulted, four faults in
all) everything agreed, the mask was nothing and the faulty unit left
uncounted. Now a skipped call, a skipped last step of the hash or a
skipped store leaves values that agree with none of the others. The host
tests check it (`two_fault_test`, skip 4; `faults.rs`), and fail with the
patterns set to zero. The campaign `call_skips.py` (up to three calls skipped
anywhere in the two passes of the compiled signer, `tests/fisim/README.md`)
finds this route on the code before the patterns (1 of 17,344 subsets) and
none with them (24,858).

### The bytes a digest absorbed

The same three digests can also all be computed and still agree on a
faulty unit: with the update of the unit's bytes skipped in each (three
skipped calls and the fault), each is the digest of the unit's index alone.
Every digest of a unit now also reports how many bytes its hash absorbed
(`unit_digest`'s `miss`: the hash's own byte count against the index's 4 and
the unit's length, 0 when they match), in both signers and in both modes
that take such digests:

- the first pass refuses to keep a digest over fewer bytes, and counts it
  as a fault;
- the second pass adds the count to its verdict word, and the copy check
  to its own; per step, both computations' counts go into the verdict.

`miss` starts at a nonzero value that a skipped call leaves in place, and is
read before the hash's last step, which wipes the context. The host tests
skip the update in every digest of a unit (hook 16, `two_fault_test` and
`release_checks_test`; `faults.rs`): refused and counted; with the count
forced to 0 they release the faulty unit.

| campaign (`call_skips.py`, up to 3 skipped calls) | before | after |
|---|--:|--:|
| C, the image's `unit_digest` (T3W1 secmon) | 1 of 193,026 subsets | 0 of 182,415 |
| Rust (smallft), calls outside the hash library | 1 of 71,288 | 0 of 66,090 |

What remains: the count says how many bytes went in, not which. A fault that
corrupts one block of a unit and skips that block's compression in all
three digests leaves the count right and the digests equal (three skips and
the fault). `call_skips.py --partial 60` (only the unit's first 64-byte block
corrupted) finds it in both signers: 2 of 182,415 subsets (C) and 2 of
135,650 (Rust), the block's copy into the hash's buffer (`memcpy`) or its
compression (`sha256_Transform`) skipped in all three digests.

### The finished signature verified

`SLH_FINAL_VERIFY` (Rust `final-verify`; on by default with the verifier
and the per-root recomputation) answers that route: the last step verifies
the finished signature against PK.root before the session may release it,
reading it from the caller's buffer (trusted: the units are there until the
session ends, and a refusal wipes them). A unit with a corrupted block does
not verify. The verdict is a word (`verify_word`, not inlined: a skipped call
leaves whatever the return register held, never the word) added to the
final check's, and a failure is counted as a fault. It does not catch a
signature that still verifies (a grafted tree: the same fault in both
passes), which the comparisons are for.

Tested by the host tests (hook 32: a released unit changed after every
check of it; refused at the end, counted, nothing released, in both
signers; with the word forced to "verified" they fail). The skipped-calls
campaign cannot judge it: its stubbed units are no signature, so the
verification refuses even the clean runs, and a run without the stubs is
far too slow for its subsets.

Cost: one verification a signature (T3W1, HASH peripheral: about 7 ms for
128s, 16 ms for 128f, C; Rust about 10 and 23 ms; software SHA-2 on T2B1:
about 90 ms for 128s); flash in the CI footprint tables.

The digests that are not per unit (the message's, the signature
recomputation's) stay 32 bytes: 64 B a session, and the message is the
caller's choice, where 8 bytes of a digest can be made to collide (2^32
work).

## Cost

| on a Safe 7, fast build | flash | time |
|---|--:|--:|
| redundant computation with the comparison hardening | 1,560 B | about 2.0× a single pass (128s, top tree cached: 3,174 → 6,469 ms); the hardening alone about 1% |
| shuffles | about 120 B | not measurable |

## Tests

Beyond the host tests and the instruction-level simulation below, three
layers look for what those cannot see, for the C and the Rust signer
(`core/embed/sec/slh/tests/fisim/README.md`, The fault tests in layers; CI
runs all three; layers 1 and 3 gate, layer 2 reports):

1. calls skipped anywhere in the two passes of a signature
   (`call_skips.py`): a check passed by not running what it compares;
2. each model's signer world in emulation on its own stack
   (`stack_scrub_unicorn.py`): a signer that does not fit where it runs;
3. the countermeasures removed one at a time (`mutate.py`): a check no host
   test holds in place.

On the host, against the real signing code with the HASH peripheral mocked
(`core/embed/sec/slh/tests`):

- A wrapper hash backend flips one output bit at hash call N, at points from
  0.1% to 99.9% of a signature; test hooks (`SLH_TEST_HOOKS`) also skip the
  second computation or force the verdict. What reaches the caller is
  classified per unit as the correct bytes, noise, or a leak.
- With the countermeasures no leak reaches the caller in any combination of
  corrupting one computation, skipping the second and skipping the verdict;
  three detections refuse further signing.
- `test_steps_fuzz` drives the steps API with random calls; the
  `profiles` and `switches` targets build every mode and switch.
- `make shuffle_fault` (`test_slh_shuffle_fault.c`) repeats one fault at
  the same hash call of both passes, in builds with each shuffle off, each
  redundancy mode, with and without verification and random delays; the
  results are under "What each shuffle buys". Not part of `make test`
  (19 builds, three fault models of 1,000 signatures each).

Instruction-level faults on the compiled signer in each world that runs it on
the HASH peripheral, T3W1's secmon and T3B1's kernel
(`core/embed/sec/slh/tests/fisim`, CI job `fault_sim` on every push): a fault
simulator (tigger1005/fault_simulator, on Unicorn) starts from a snapshot
just before a pass-2 release step whose unit is corrupted, and tries every
single glitch (1 to 8 instructions skipped), register bit flip, register
flood and instruction bit flip, and every pair of one-instruction skips. The
job fails if one glitch, register bit flip or flood leaves the corrupted unit
in the caller's buffer. It found two places where the compiled code was
weaker than the C:

- the per-unit dispatch sent everything but a redundant session down the
  unchecked path, so one skipped load of `mode_w` released a pass-2 unit
  unchecked;
- the second verdict check and the copy check were compiled against the first
  check's register instead of `OK_WORD`, so with the infection skipped one
  more skip (or one 5-instruction glitch) released the corrupted bytes.

Both are fixed (`single_confirmed`; `ok_word` read from memory): neither one
fault nor two one-instruction skips beyond the corruption leak it. A detected
fault can still go uncounted: one glitch in `msg_unchanged`'s SHA-256 makes a
mismatch look like a changed message (reported by the job, not gated).

The Rust signer (`rust/trezor-slh`; simulated in T3W1 secmon) runs the same campaigns
(`SIGNER=rust`, CI entries `rust` and `rust-small`). Its first run found the
dispatch weakness again in Rust's form. `single_confirmed` re-checked
`black_box(self.mode_w)`, but after run_unit's dispatch had compared
`mode_w`, the optimizer passed in the constant it knew `mode_w` held. The
re-check compared `SINGLE_W` with itself, so two one-instruction skips (or
one instruction bit flip) released the unit unchecked. `black_box(value)`
does not force a re-read after a dominating comparison on that value. Where
the intent is to read memory again (the C's `volatile`), use
`*black_box(&place)`: the pointer is opaque, so the load is real. This is
fixed in `single_confirmed` and in finish's `checked_w` token.

A later run found the second weakness in Rust's form as well: both verdict
checks compared with one loaded `OK_WORD`, so one glitch of three or four
instructions that also skipped the infection released the corrupted unit.
`black_box(OK_WORD)` has the flaw described above; every check after the
first now loads the constant from memory (`ok_word()`).

That leak showed in one simulator run and not in the next. The simulator
mapped secmon's code writable, and a derailed run's write left stale
translated blocks behind for the runs after it. The campaigns now run on a
copy of the ELF with read-only code, and a deterministic sweep
(`fisim/glitch_sweep.py`: every glitch of 1 to 8 instructions at every
address of the attacked step, gated; pairs of single skips, reported) runs
next to the simulator. Neither finds a leak in the Rust or the C signer.

Not covered: faults inside the unit computation and the hash backends
(stubbed in the simulation), and the same fault repeated in both passes (the
shuffles are the answer to that one, measured under "What each shuffle
buys"; the final verification is not: such a signature verifies).

## Configuration

In `inc/sec/slh_config.h`; set per build with `SLH_DEFINES_SECURE`.

- `SLH_HAVE_REDUNDANT`, `SLH_HAVE_VERIFY`: the redundant computation and
  the verification (on).
- `SLH_REQUIRE_REDUNDANT`: refuse single-pass signing. **The rule:
  production builds sign redundantly only** (BIP 363). With the firmware's
  `PRODUCTION=1` (the `production` feature) it defaults to on, and a
  production build that turns it or `SLH_HAVE_REDUNDANT` off does not
  compile (`#error`). The Rust signer follows the same rule: sec's
  `production` feature turns on trezor-slh's `production`, which turns
  `require-redundant` on and stops a build with it or `redundant` off
  (`compile_error!`). Development builds may leave it off; the benchmark
  build does, as it times single passes too. Checked by `make production`
  and `make production_rust` in `tests/`, and switches.sh's `production`.
- `SLH_WHOLE_UNIT_CHECK`, `SLH_REDUNDANT_PER_STEP`, `SLH_WHOLE_PASS1_HASH`:
  the mode.
- `SLH_UNIT_SHA_LEN`: the bytes kept of each unit's SHA-256 (8; 4 to 32,
  production 8 or more), for both signers.
- `SLH_FAULT_HARDENING`, `SLH_FAULT_LIMIT`: the comparison hardening and the
  lockout.
- `SLH_SHUFFLE_FORS`, `SLH_SHUFFLE_WOTS`: the shuffles.
- `SLH_RANDOM_DELAYS`: dummy hash calls before work (off: their busy loops
  can serve an attacker as a synchronization point).

## Not done

- **A persistent lockout: implemented, off by default (`SLH_FAULT_STORE`).**
  Without it the count lives in RAM and a reset clears it. With it, every
  detection is counted in the Optiga's monotonic counter 0xE123 (the PIN
  code uses 0xE120..0xE122) before the refusal returns
  (`slh_fault_store_optiga.c`, through the `slh_fault_detected` hook), and
  `slh_sign_begin` refuses once it holds `SLH_FAULT_LIMIT_PERSISTENT` (10).
  A wipe resets it: `storage_wiped_hook()`, a weak hook at the end of
  `init_wiped_storage()`, runs after `storage_wipe()` and on the first boot
  after a bootloader wipe. It fails closed: an unreadable counter, or a
  detection the Optiga did not count, refuses signing. The per-boot RAM
  limit (`SLH_FAULT_LIMIT`, 3) stays. Built where the signer's world drives
  the Optiga (T3W1 secmon; T3B1 and T3T1 kernels); not on T2T1 or the
  emulator. Before production: the counter's access conditions provisioned
  as the PIN counters' are (change from the secure world only, metadata
  locked); they are not written here, since Optiga metadata writes can be
  irreversible. Host test: `test_slh_sign_store store` (a simulated store;
  10 detections over 10 boots lock signing, a wipe unlocks it). With
  `SLH_COUNT_REFUSALS` off, some faults refuse without a detection (the
  silent refusals below) and never reach the store.
- **Silent refusals (known gap, to decide for production).** A refused
  signature is not always counted toward the lockout: a mismatch is exempt
  when `msg_unchanged()` says the caller changed the message between the
  passes, a wrong top-tree cache is exempt as the caller's, and some early
  refusals in `run_unit` return without counting. One more fault (a glitch
  in `msg_unchanged`'s SHA-256 or `memcmp`, or in `run_unit`'s first
  instructions) turns a detected fault into an uncounted refusal: nothing
  leaks, but the attempt does not move the lockout. Harmless while the
  count is in RAM (a reset clears it anyway); it matters once the lockout
  is persistent.

  Fix implemented behind `SLH_COUNT_REFUSALS` (off by default, the
  production decision; the last variant below), host tests
  (`test_slh_sign_count fault`) and its own CI fault simulation. Measured
  on a scratch build of 2a31b617be, CI's default schemes, fault simulation
  as in CI:

  | variant | flash fast / small | silent: glitch, reg. bit flip, reg. flood, instr. bit flip (T3W1 secmon) |
  |---|--:|---|
  | none (today) | 27,691 / 24,500 B | 596, 5,814, 303, 376 |
  | exempt a changed message, two checks | +304 / +308 B | 61, 66, 3, 47 |
  | the same, checks nested | +344 / +348 B | 41, 51, 1, 34 |
  | **no exemption: every refusal counts** | **+108 / +112 B** | **20, 15, 1, 9** |

  Every variant: each step marks a detection pending, cleared by a step
  that completes; any refusal counts once (`fault_detected` counts at most
  once per step); a refusal whose count a fault skipped is counted by the
  next `slh_sign_begin`; an unfinished redundant session counts at
  `slh_sign_finish`; the top cache is checked against PK.root in
  `slh_sign_begin` (a wrong one refused there, not counted). +8 B RAM. The
  T3B1 kernel gives the same: 704, 5,773, 303, 1,187 without, 20, 15, 1, 9
  with the last variant (+108 B). No variant leaks (leak campaigns 0,
  including 240k-625k two-glitch tests).

  Any exemption is a branch a glitch can jump: the simulator's glitches
  skip up to 8 instructions, enough for both checks and the call between
  them. Without one, the only silent refusals left are in
  `slh_sign_step`'s first two lines (`!s->active`, `session_intact`): the
  step returns before the unit, and the attacker's fault, is computed, so
  no detection is hidden; a silent property that requires the attacked
  unit computed would make the campaigns 0 and gateable.

  Recommended: no exemption. It assumes the callers are trusted: a
  message or top cache the coreapp or the kernel changes during a
  signature then counts as a detection. Both hold the inputs (the
  coreapp's work buffer, between steps), and both are trusted for this.
- **No verification of the finished signature in the default mode.** The
  per-root recomputation compares each unit before it is written to the
  caller's buffer and reads nothing back, so the step that completes the
  second pass checks only that every unit was done once, to the length
  (the signature recomputation verifies as well). A verification at the
  end would have to read the signature from the caller's buffer, which the
  callers' trust allows. It would catch what the per-unit comparison
  cannot: the same step skipped inside every digest of a unit (A digest
  left uncomputed, above). It would not catch a fault whose signature
  verifies, the grafting attack's own. Found by the review of the 8-byte
  digests (2026-12-23); open.
- **Step boundaries are a trigger.** Stepped signing returns to the caller
  after every unit (a FORS tree or all of FORS, a layer) with the progress
  count, and the caller redraws the screen: from outside, each unit's
  start is marked in both passes, with which pass and which layer it is.
  The marks do not help the same fault land on the same work twice: the
  orders inside a unit and of the FORS trees are drawn per pass, and the
  caller sees a FORS tree's place only once it is released. They do help
  with the end of a step: the unit's digest, verdict, copy and copy check
  run a fixed time after its start (a unit's work does not vary), and no
  shuffle moves them. That path must therefore withstand a fault timed
  exactly, which is what the fault simulation's glitches and pairs and the
  patterns of uncomputed digests are for. Not counted on: hiding the
  boundary, since a power trace shows it too. Possible, by cost:
  - one call for the signature (`slh_sign_checked`) and progress drawn by
    the caller from elapsed time (a signature's duration is known): no
    boundary but the call's start; nothing changes in the signer;
  - `SLH_STEPS_FORS_ONCE`: 1 + d marks a pass instead of k + d;
  - a random pause between a unit and its release (the dummy work is a
    pattern of its own: see the random delays).
  Open.
