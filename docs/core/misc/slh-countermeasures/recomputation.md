# Recomputation

[Overview](index.md) · [Attacks](attacks.md) · **Recomputation** ·
[Shared values](shared-values.md) · [Memory check](memory-check.md) ·
[Set and hash](key-binding.md) · [Around the signer](surroundings.md) ·
[Limits](limits.md) · [Testing](testing.md)

## In short

The signer computes every signature twice. A signature is made of
**units**: each FORS tree, and each layer (its WOTS signature and
authentication path). Pass 1 computes every unit and keeps only an 8-byte
digest of each; it writes nothing to the caller. Pass 2 computes every
unit again, compares its digest with pass 1's, and copies the unit to the
caller's buffer only if they agree.

A single fault in a unit's computation therefore cannot get a faulty unit
out: it changes one pass, and the two passes disagree.

```mermaid
flowchart TD
    subgraph A["Fault in pass 1"]
        A1["Glitch corrupts<br/>a unit in pass 1"]:::fault --> A2["Pass 1 writes nothing;<br/>the unit's digest is wrong"] --> A3["Pass 2's unit differs:<br/>refused, zeroed"]:::guard
    end
    subgraph B["Fault in pass 2"]
        B1["Glitch corrupts<br/>a unit in pass 2"]:::fault --> B2["Its digest differs<br/>from pass 1's"] --> B3["Not copied:<br/>refused, zeroed"]:::guard
    end
    classDef fault fill:#fde2e2,stroke:#c0392b,color:#000
    classDef guard fill:#e3f4e1,stroke:#2e7d32,color:#000
```

What recomputation does not stop on its own is a wrong value that both
passes agree on: one computed once and used by both, or one that a repeated
fault makes wrong in both. The values where one fault is enough for that
have their own checks: [shared values](shared-values.md),
[the set and the hash](key-binding.md), [the memory check](memory-check.md).
The same fault placed in both passes elsewhere is two faults and is not
covered ([limits](limits.md#two-or-more-faults-in-one-signature)).

The design is Genêt's two passes (TCHES 2023) with the per-root comparison
of Castelnovi, Martinelli, Prest (PQCrypto 2018) that BIP 363 names.

### Cost

Two passes: about twice the hash work of a single-pass signature, plus R's
search twice more and, with a cached top tree, one WOTS key more a pass
([shared values](shared-values.md)). RAM: 8 bytes per unit for the
digests and one unit buffer in the session. The measured flash and time
come from CI's footprint and device benchmark jobs.

## In depth

The code is `rust/trezor-slh/src/steps.rs`: `SignSession` (`begin`,
`step`, `finish`), its `run_unit` and `switch_pass`, and `sign_unit`.

### Units

| unit | contents | written at |
|---|---|---|
| FORS tree i (i < k) | the tree's revealed secret and its authentication path | after R and the trees before it |
| layer j (j < d) | the WOTS signature of the node below (with its counter for WOTS+C) and the layer's authentication path | after the units before it |

A unit's place in the signature is a function of its index alone
(`unit_span`).

A step is one unit, or all k FORS trees in one step (`Steps::FORS_ONCE`):
k + d or 1 + d steps a pass. Each pass keeps its own count of units, and
that count, not the session's step number, says which unit is computed
next. A fault on the step number therefore cannot make both passes repeat
or skip a unit alike; a pass asked for a unit past its last one refuses.

### Pass 1

Each unit is computed into the session's unit buffer. The first 8 bytes of
SHA-256(unit index ‖ unit bytes) go into the session's table
(`unit_digest`), and the buffer is zeroed. Nothing of pass 1 reaches the
caller's buffer, R included
([shared values](shared-values.md#r-derived-three-times)).

The top layer's unit ends with a check: the root it computed must equal
PK.root, or the signature is refused there. A fault that changes any root
below (they chain upward) or a wrong leaf in the
[cached top tree](surroundings.md#the-cached-top-tree) ends here, before
the second pass.

### The switch

As pass 1's last step ends (`switch_pass`):

1. pass 1 must have done every unit;
2. the set and the backend's family are checked against the key's record
   ([set and hash](key-binding.md));
3. the pass's state (message digest, FORS roots, the node to sign, its
   count) is zeroed: only the unit digests carry over;
4. the message digest and the positions are derived again from R, the
   message and PK.root, so a fault on the ones pass 1 used shows as a
   difference between the passes;
5. R is derived again and must agree
   ([shared values](shared-values.md#r-derived-three-times)).

Any of them failing refuses. Nothing has been written to the caller yet.

### Pass 2

Its first step derives R a third time, and only then writes R to the
caller. Then each unit is computed again into the unit buffer and its
digest compared with pass 1's (a plain comparison of the 8 bytes). Equal:
the unit is copied to its place in the caller's buffer and counted as
released. Different: the signature is refused.

### The last step and finish

The step that completes pass 2 also checks that pass 2 computed every unit
and counted each as released, and once more that the set and the backend's
family are the key's. It is not a step of its own, so a caller cannot
leave it out.

`finish` returns the length only for a session that is active, whose
reference to the set still agrees with its complement, and that has done
every step and released every unit; it zeroes the session either way. A
`finish` that ends a session before its last step also zeroes the caller's
buffer; without a session it leaves the buffer alone.

### A refusal

The caller's signature buffer and the session are zeroed and the step
returns an error (`Error::Fault`; `Error::RootMismatch` for a top root
that is not PK.root, `Error::Grinding` when a WOTS+C search gave up). One
difference: when the session's reference to the set no longer agrees with
its complement, the signature's size would come from the reference that
changed, so the whole of the buffer the caller passed is zeroed instead.

### The per-unit digest: 8 bytes

Pass 1 keeps the first 8 bytes of each unit's SHA-256 (`UNIT_SHA_LEN`,
the firmware's `SLH_UNIT_SHA_LEN`), not all 32: the table has k + d
entries.

A unit that a fault changed in pass 2 only is released if its digest
happens to agree with pass 1's in those bytes: 2^-64 a try. A try is a
fault injected into a signature on the device, never a computation: the
unit worth releasing (a one-time key's second signature, another FORS
secret) holds values the attacker does not have, so its digest cannot be
worked out ahead; and a miss is a refusal. It is no collision search
either: the stored digest is one given value, not one of a pair to be
found. The range is 4 to 32 bytes; a production build does not compile
with fewer than 8.

### One call, and single-pass signing

`sign_checked(..., SignMode::Redundant, ...)` runs the same steps in one
call. `sign` and `SignMode::Fast` sign in one pass straight into the
caller's buffer, with no comparison: they are for benchmarks, and a
[production build](surroundings.md#production-builds) refuses them at
begin.

### What one fault does

| the fault | what happens |
|---|---|
| a wrong hash, chain value or tree node in pass 1 | pass 2's unit differs: refused when pass 2 reaches it; or the top root differs from PK.root: refused at the end of pass 1 |
| the same in pass 2 | the unit's digest differs: refused, not copied |
| pass 1's digest of a unit computed or stored wrong | pass 2's differs: refused |
| the comparison skipped | nothing else was faulted: the unit is the right one |
| the step number changed | the pass's own count decides the unit; a pass run past its last unit refuses |
| a pass's unit count changed | a unit is computed again or left out: its digest does not match the other pass's, or the pass does not end with every unit done: refused |
| the "second pass" decision wrong for one unit of pass 2 | the unit is not written and not counted as released: refused in the last step |
| the copy of a compared unit skipped | the unit's place is left as it was: [a unit left unwritten](limits.md#a-unit-left-unwritten) |

### Tests

`rust/trezor-slh/tests/faults.rs`: `one_fault`, `unit_not_computed`,
`state_and_control_faults` ([testing](testing.md#the-fault-tests)).
