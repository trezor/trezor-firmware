# Limits

[Overview](index.md) · [Attacks](attacks.md) · [Recomputation](recomputation.md) ·
[Shared values](shared-values.md) · [Memory check](memory-check.md) ·
[Set and hash](key-binding.md) · [Around the signer](surroundings.md) ·
**Limits** · [Testing](testing.md)

## In short

This branch defends against one fault per signature. This page lists what
it does not defend: what is out by design, and the single-fault items that
are left open. The further levels are built on the `slh-hardening` branch.

Where the open items come from: an independent single-fault read was made
of the C signer (branch `slh-suite-c`), which has the same four
countermeasures. Its findings were then checked against this code by its
author, item by item, and are listed here as they apply to the Rust
signer. An earlier independent read of this signer was made before the set
and hash binding was restored and before R was kept back until the second
pass. No second independent read of the Rust signer as it is now was made.

| | what | what the attacker gains |
|---|---|---|
| out by design | [two or more faults in one signature](#two-or-more-faults-in-one-signature) | a faulty unit released: the grafting leak |
| out by design | [a caller that reads early or changes its buffers](#a-caller-that-reads-early-or-changes-its-buffers) | at most what a second fault would give; otherwise a refusal |
| out by design | [no count of attempts](#no-count-of-attempts) | unlimited tries at no cost |
| does not apply | [the schemes' static message buffer](#the-static-message-buffer) | (the C signer's item; the Rust wrappers frame per call) |
| open, one fault | [the copy of a checked unit, or of R](#the-copy-of-a-checked-unit) | from a wrong source: key bytes in the caller's buffer; with a wrong length: public bytes |
| open, one fault | [the raw PK.seed](#the-raw-pkseed) | SHA-2 in software: a signature of another digest; Bonsai custody: a one-time key signing a second digit vector |
| open, one fault | [a unit left unwritten](#a-unit-left-unwritten) | nothing: an invalid signature reported as success |
| open, one fault | [key generation](#key-generation) | no key material: a public key that does not match the seed |

## Out by design

### Two or more faults in one signature

The known routes, each two faults or more:

- **A skipped comparison or digest.** One fault makes a unit of pass 2
  wrong; a second skips the comparison with pass 1's digest, or makes the
  digest of the wrong unit come out as pass 1's. The wrong unit is
  copied to the caller. The comparison is one comparison of 8 bytes and
  one branch.
- **The same fault in the same computation of both passes.** The passes
  run the same instructions in the same order on the same inputs, so the
  same fault at the same point of each gives the same wrong unit, and the
  digests agree. On a tree node or a root hash, the key above signs a
  wrong root; on a chain, a step skipped in both releases a chain value
  below the signed one. Nothing in the signer moves the order or the
  timing between the passes, the signer draws no randomness, and each
  step's return (the progress redraw) marks where a unit starts. The
  platform's random-delay interrupt (`sec/random_delays`) is all that
  moves the timing. The signer does not verify its own signature, so
  nothing after the passes sees it. Only the cheapest targets have a
  second check: the digits, positions and FORS indices
  ([shared values](shared-values.md#decoded-a-second-way)).
- **The WOTS+C counter.** The search signs under the first acceptable
  counter. A fault in each pass that passes over it alike has both passes
  take the same later counter, with other digits: the one-time key signs
  its root under a second digit vector, and the signature verifies. With
  an honest signature through the same key the attacker holds two.
- **R.** The same skip in all three derivations (three faults) leaves an R
  that does not depend on the message.
- **The set's reference and its complement.** Both changed alike, and the
  recomputed commitment skipped at the switch and in the last step.

### A caller that reads early or changes its buffers

The second pass writes each unit to the caller's buffer as soon as it was
compared, and the last step's checks (every unit released, the set and
family) come after. A caller that reads its buffer before `finish` returns
holds units of a signature that may still be refused. With one fault those
units are right: each was compared, and R was confirmed before it was
written. A caller is expected to use the signature only after finish
returns its length.

A caller that changes the message, the top cache or the signature buffer
between steps gets a refusal (the second pass derives the digest from the
message as it then is; the top root is checked in both passes) or its own
bytes back. The signer does not tell such a change from a fault.

The benchmark interface takes the key itself from its caller; see
[production builds](surroundings.md#production-builds).

### No count of attempts

A refusal zeroes the buffers and returns. Nothing is counted and nothing
locks: the next signature starts at once, after a reset too. Every
"refused" on these pages is therefore a statement about one attempt. An
attacker can calibrate a fault on the device for as long as they like, and
the two-fault routes above are bounded only by how hard they are to hit.

## Single-fault items

### The static message buffer

Does not apply here. The C signer's scheme wrappers build the framed
message (Bonsai) or its prefix (SHRINCS) in a static buffer that signing
and verification share, so one skipped copy signs what the previous call
left there.

The Rust wrappers have no static buffer. `bonsai::sign` frames
(`0x00 ‖ len(ctx) ‖ ctx ‖ msg`) into a buffer of its own call, zeroed as
it is made. `shrincs::sign_stateless` builds the prefix
(`0x00 ‖ len(ctx) ‖ ctx ‖` the stateful key's root) in a buffer of its own
call and hashes the message from the caller's slice.
`leansphincs160::sign` passes the message as given. A skipped copy there
signs what that buffer holds in the message's place: zeros as the source
makes it, or what the stack held if the compiler dropped the zeroing (the
entry zeroes the stack after every operation). Not another call's message:
a signature the caller did not ask for, of no message an attacker chose.
The firmware's glue calls these wrappers only for the official-vector
checks of the benchmark.

### The copy of a checked unit

A unit of the second pass is compared in the session's unit buffer and
then copied to the caller with one `copy_from_slice`; R is copied from the
session the same way as the second pass starts. Rust checks that the two
slices have the same length before each copy; the copy itself is not
checked.

- **A wrong length** (one fault on the length register of the copy)
  carries the bytes after the source out behind it. `SessionData` is
  ordered (`repr(C)`, asserted at build time) so that this reaches public
  values only: every secret (the hash context `hc` with SK.seed, and
  `r_sk_prf`, `r_opt`) lies before R and the unit buffer, and after them
  come the pass under way (its digest, node and FORS roots) and the
  progress counts. A copy longer than that reaches past the session into
  whatever memory follows it. What a longer copy writes is not overwritten
  in time: the units are released one a step, so the caller can read the
  overrun before the next step writes there, and an overrun past the end
  of the signature stays after the signature is finished or refused (a
  refusal zeroes the signature's own bytes only).
- **A wrong source** (one fault on the address) puts other bytes of the
  session in the unit's or R's place, the hash context with SK.seed among
  them.

Gain: from a wrong source, bytes of SK.seed or SK.prf in the caller's
buffer, in a signature that does not verify. With a wrong length, public
bytes, unless the length reaches past the session. The `slh-hardening`
branch masks the released bytes and checks the copy; this branch does
not.

### The raw PK.seed

The hash context holds PK.seed twice where a backend keeps a midstate
over it: the raw bytes and the midstate. The trees are hashed from the
midstate, so the top-root check covers the midstate; it does not cover
the raw copy. A fault on the copy into the context changes both and is
caught. A change to the raw bytes after the midstate was made (a bit
flipped in RAM that the [memory check](memory-check.md) does not see, or
a stray write) is not.

Two backends keep a midstate: SHA-2 in software (`Sha2`) and BLAKE2
(`Blake2`).

- **SHA-2 in software** (the coreapp signers, and a build with
  `SLH_HASH_SHA2_HW=0`). The raw copy feeds H_msg only. Both passes and
  R's replays then agree on a digest that is not the message's. Gain: a
  signature that does not verify, revealing what an honest signature of
  another message would.
- **Bonsai custody.** The raw copy feeds the message digest, R, the
  WOTS+C digit hash and the derived siblings of pruned levels, and the
  custody set has no pruned level whose derived sibling would reach the
  top root. The one-time keys on the path sign their roots under digit
  vectors a verifier would not compute. Gain: with an honest signature
  through the same key, two signatures of one WOTS+C key.

Covered by the top-root check: Bonsai's regular set (pruned levels in
every layer, their siblings derived from the raw copy), and the backends
that keep no midstate, where every hash reads the raw copy: the HASH
peripheral (`Stm32Hash` sends the seed block from it for every digest),
SHAKE and leanSPHINCS-160's Keccak.

### A unit left unwritten

A second-pass unit that passed its comparison is copied to the caller and
then counted as released. One fault that skips the copy alone leaves the
unit's place as the caller's buffer had it (begin does not zero the
buffer). The counts still add up, and `finish` returns the length.

A fault on the decision before it (the unit taken for a first-pass one)
leaves the unit unwritten too, but also uncounted, and the last step
refuses.

Gain: nothing. The signature is invalid and holds no wrong value of the
signer's. A caller that must know verifies the signature (`verify`).

### Key generation

Key generation runs once: no second pass, no memory window. A fault in it
gives a PK.root or a cached leaf that does not follow from the seed.

Gain: no key material and no forgery. A wrong root makes every later
signature refuse (the top root is checked against it); a wrong cached
leaf makes the signatures that read it, or that sign with the leaf it
stands for, refuse. An address already derived from such a key cannot be
signed for, or not after a restore from the seed.

### Noted on their own pages

- Memory errors where the signer's RAM has no ECC, or that ECC does not
  flag: [memory check](memory-check.md#not-covered).
- Calls through the backend's trait object between the checks, its
  reference without a complement, and keys put together from their parts:
  [set and hash](key-binding.md#left-open).
