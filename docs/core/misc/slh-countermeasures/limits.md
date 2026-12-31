# Limits

[Overview](index.md) · [Attacks](attacks.md) · [Recomputation](recomputation.md) ·
[Shared values](shared-values.md) · [Memory check](memory-check.md) ·
[Set and hash](key-binding.md) · [Around the signer](surroundings.md) ·
**Limits** · [Testing](testing.md)

## In short

This branch defends against one fault per signature. This page lists what
it does not defend: what is out by design, and the single-fault items that
an independent read of the code found and that are left open. The further
levels are built on the `slh-hardening` branch.

| | what | what the attacker gains |
|---|---|---|
| out by design | [two or more faults in one signature](#two-or-more-faults-in-one-signature) | a faulty unit released: the grafting leak |
| out by design | [a caller that reads early or changes its buffers](#a-caller-that-reads-early-or-changes-its-buffers) | at most what a second fault would give; otherwise a refusal |
| out by design | [no count of attempts](#no-count-of-attempts) | unlimited tries at no cost |
| open, one fault | [the schemes' static message buffer](#the-static-message-buffer) | a valid signature on another message |
| open, one fault | [the copy of a checked unit, or of R](#the-copy-of-a-checked-unit) | from a wrong source: key bytes in the caller's buffer; with a wrong length: public bytes |
| open, one fault | [the raw PK.seed](#the-raw-pkseed) | SHA-2: a signature of another digest; Bonsai custody: a one-time key signing a second digit vector |
| open, one fault | [a unit left unwritten](#a-unit-left-unwritten) | nothing: an invalid signature reported as success |
| open, one fault | [key generation](#key-generation) | no key material: a public key that does not match the seed |

## Out by design

### Two or more faults in one signature

The known routes, each two faults or more:

- **A skipped comparison or digest.** One fault makes a unit of pass 2
  wrong; a second skips the comparison with pass 1's digest, or makes the
  digest of the wrong unit come out as pass 1's. The wrong unit is
  copied to the caller. The comparison is one `memcmp` and one branch.
- **The same fault in both passes.** The passes run the same instructions
  in the same order on the same inputs, so the same fault at the same
  point of each gives the same wrong unit, and the digests agree. On a
  tree node or a root hash, the key above signs a wrong root. Nothing in
  the signer moves the order or the timing between the passes, and each
  step's return (the progress redraw) marks where a unit starts. The
  platform's random-delay interrupt (`sec/random_delays`) is all that
  moves the timing. Only the cheapest targets have a second check: the
  digits, positions and FORS indices
  ([shared values](shared-values.md#decoded-a-second-way)).
- **The WOTS+C counter.** The search signs under the first acceptable
  counter. A fault in each pass that passes over it alike has both passes
  take the same later counter, with other digits: the one-time key signs
  its root under a second digit vector, and the signature verifies. With
  an honest signature through the same key the attacker holds two.
- **R.** The same skip in all three derivations (three faults) leaves an R
  that does not depend on the message.
- **A pointer and its complement.** Both changed alike, and the
  recomputed commitment skipped at the switch and in the last step.

### A caller that reads early or changes its buffers

The second pass writes each unit to the caller's buffer as soon as it was
compared, and the last step's checks (every unit, the length, the set and
family) come after. A caller that reads its buffer before
`slh_sign_finish` returns holds units of a signature that may still be
refused. With one fault those units are right: each was compared, and R
was confirmed before it was written. A caller is expected to use the
signature only after finish returns its length.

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

## Single-fault items left open

### The static message buffer

`slh_bonsai.c` builds the framed message (`0x00 ‖ len(ctx) ‖ ctx ‖ msg`)
in one static buffer, which signing and verification both use. One
skipped copy leaves what the previous call put there, and both passes
then sign it. The previous call may have been a verification, of a
message the attacker supplied.

`slh_shrincs.c` keeps the message's prefix (`0x00 ‖ len(ctx) ‖ ctx ‖`
the stateful key's root) in a static buffer the same way; the message
itself is hashed from the caller's pointer. A skipped copy signs under
the previous call's context or root.

Gain: a valid signature on a message, or under a context, that the caller
did not ask for. No key material. SLH-DSA-128s and leanSPHINCS-160 have no
such buffer.

### The copy of a checked unit

A unit of the second pass is compared in the session's unit buffer and
then copied to the caller with one `memcpy`; R is copied from the session
the same way as the second pass starts. Neither copy is checked.

- **A wrong length** (one fault on the length register) carries the bytes
  after the source out behind it. The session is ordered so that this
  reaches public values only: every secret (the hash context with
  SK.seed, SK.prf and opt_rand for R's replays) lies before R and the
  unit buffer, and after them come the pass under way (its digest, node
  and FORS roots) and the progress counts; `slh_steps.c` asserts the
  order at build time. A copy longer than that reaches past the session
  into whatever memory follows it. What a longer copy writes is not
  overwritten in time: the units are released one a step, so the caller
  can read the overrun before the next step writes there, and an overrun
  past the end of the signature stays after the signature is finished or
  refused (a refusal zeroes the signature's own bytes only).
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

- **SHA-2, in software and on the HASH peripheral.** The raw copy feeds
  H_msg only. Both passes and R's replays then agree on a digest that is
  not the message's. Gain: a signature that does not verify, revealing
  what an honest signature of another message would.
- **Bonsai custody.** The raw copy also feeds the WOTS+C digit hash, and
  the custody set has no pruned level whose derived sibling (which reads
  the raw copy too) would reach the top root. The one-time keys on the
  path sign their roots under digit vectors a verifier would not compute.
  Gain: with an honest signature through the same key, two signatures of
  one WOTS+C key.

Bonsai's regular set (pruned levels in every layer), SHAKE and
leanSPHINCS-160 (no midstate: every hash reads the raw copy) are covered
by the top-root check.

### A unit left unwritten

One fault on the branch that makes a second-pass unit compared and
copied, or on the copy itself, leaves that unit's place as the caller's
buffer had it. The counts still add up, and `slh_sign_finish` returns the
length.

Gain: nothing. The signature is invalid and holds no wrong value of the
signer's. A caller that must know verifies the signature
(`slh_verify`).

### Key generation

Key generation runs once: no second pass, no memory window. A fault in it
gives a PK.root or a cached leaf that does not follow from the seed.

Gain: no key material and no forgery. A wrong root makes every later
signature refuse (the top root is checked against it); a wrong cached
leaf makes the signatures through that leaf refuse. An address already
derived from such a key cannot be signed for, or not after a restore from
the seed.

### Noted on their own pages

- Memory errors where the signer's RAM has no ECC, or that ECC does not
  flag: [memory check](memory-check.md#not-covered).
- Calls through the backend's function pointers between the checks, and
  keys put together from their parts:
  [set and hash](key-binding.md#left-open).
