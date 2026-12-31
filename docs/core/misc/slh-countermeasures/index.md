# SLH fault countermeasures

How the SLH signer (`rust/trezor-slh`, see
[SLH signing framework](../slh-signing-framework.md)) keeps a fault from
turning into a forged signature. One signer in Rust, four schemes
(SLH-DSA-128s, SHRINCS, Bonsai, leanSPHINCS-160), four countermeasures.

The level defended here is **one fault per signature**: one voltage or
clock glitch, one EM pulse or one laser shot while a signature is made.
The further levels (two or more coordinated faults, a caller that reads its
buffer early or changes it, a count of attempts) are built on the
`slh-hardening` branch and are not here; what that leaves open is on
[limits](limits.md).

| page | what it covers |
|---|---|
| [Attacks](attacks.md) | who the attacker is, what the published fault attacks achieve, what one fault does to this signer |
| [Recomputation](recomputation.md) | every signature computed twice, each unit compared before it is written |
| [Values both passes share](shared-values.md) | digits, positions and FORS indices decoded a second way; R derived three times; the signing leaf computed from the key |
| [Memory check](memory-check.md) | the memory-error flags read over every operation of a signature |
| [Set and hash bound to the key](key-binding.md) | only the build's parameter sets and a hash that names its family, each key recording the ones it was made for |
| [Around the signer](surroundings.md) | the cached top tree, the HASH peripheral, the stack, open sessions, production builds |
| [Limits](limits.md) | what is out by design, and the single-fault items left open |
| [Testing](testing.md) | the host tests and what each shows, the removal check, what is not tested here |

## The attack in one picture

A hash-based signature is a chain of one-time WOTS signatures, each signing
the root of the tree below it. A fault in one hash computation (a voltage
or clock glitch, a skipped instruction) makes a WOTS key sign a wrong root.
The attacker now holds two signatures of different values under one
one-time key, which gives away secret chain values. After enough of them
the attacker can sign a tree of their own under that key ("grafting a
tree") and forge any message. The secret key itself never leaks; the
outcome is forgery (Castelnovi, Martinelli, Prest, PQCrypto 2018; Genêt,
TCHES 2023). BIP 363 makes a countermeasure a MUST wherever faults are a
concern.

```mermaid
flowchart LR
    F["Glitch during signing"]:::fault --> W["A WOTS key signs<br/>a wrong tree root"]:::fault
    W --> L["Faulty signature released:<br/>secret chain values exposed"]:::fault
    L --> R["Repeat on the same key"]:::fault
    R --> G["Graft own tree,<br/>forge any message"]:::fault
    classDef fault fill:#fde2e2,stroke:#c0392b,color:#000
```

## The defense in one picture

```mermaid
flowchart TD
    A["One fault during signing"]:::fault --> B
    subgraph S["Signer"]
        B["Begin: the set and the hash family<br/>are the build's and the key's"]:::guard --> P1["Pass 1: every unit computed,<br/>8-byte digest kept, nothing written;<br/>the top root must be PK.root"]
        P1 --> SW{"Switch: every unit done,<br/>set and family still the key's,<br/>R derived again agrees?"}
        SW -- "no" --> X["Signature and session zeroed,<br/>refused"]:::guard
        SW -- "yes" --> P2["Pass 2: R derived a third time, then written;<br/>every unit computed again"]
        P2 --> C{"Unit's digest equals<br/>pass 1's?"}
        C -- "no" --> X
        C -- "yes" --> W["Unit copied to the caller"]:::guard
        W --> L{"Last step: every unit<br/>released, set and family<br/>the key's?"}
        L -- "no" --> X
    end
    L -- "yes" --> O["Signature released"]:::ok
    classDef fault fill:#fde2e2,stroke:#c0392b,color:#000
    classDef guard fill:#e3f4e1,stroke:#2e7d32,color:#000
    classDef ok fill:#e3ecfa,stroke:#1f5fa8,color:#000
```

Begin and every step are also a window of the memory check: a memory-error
flag raised while one ran refuses the signature as it ends.

## The four countermeasures

| countermeasure | the one fault it stops | where it acts | switch |
|---|---|---|---|
| [Per-root recomputation](recomputation.md) | a wrong result in one computation of a unit: a hash, a chain, a tree | every unit: pass 1 keeps a digest and writes nothing, pass 2 compares and only then copies; the top unit's root against PK.root in both passes | `redundant` (production: `require-redundant`) |
| [Shared values computed a second way](shared-values.md) | a wrong value the two passes would agree on: R and the key in the hash context, computed once; the WOTS digits, leaf positions and FORS indices, read by the same instructions in each pass | every unit (the second decoding); the switch and the second pass's first step (R, written only after); the top unit (the signing leaf computed from the key) | `decode-twice`, `r-twice`, `r-thrice`; the signing leaf: none |
| [Memory check](memory-check.md) | a bit flipped in the signer's RAM, which both passes then read | begin and every step, each a window; a flag at its end refuses | `memory-check` |
| [Set and hash bound to the key](key-binding.md) | the session's reference to the parameter set or to the hash backend changed, so both passes agree on the wrong table; an SK.prf not the key's, which R's three derivations would agree on | key generation; begin, before the first use; every step (the set's reference); the switch and the last step | none |

A refusal is the same everywhere: the caller's signature buffer and the
session are zeroed and the step returns an error. Nothing is counted.

## Not covered

In short; each item is on [limits](limits.md).

- Two or more faults in one signature: a skipped comparison or digest on
  top of a faulty unit, the same fault in both passes, the WOTS+C counter.
- A caller that reads its buffer before the signature is finished, or
  changes it or the message between steps.
- A count of attempts: a refused signature costs the attacker nothing.
- Single-fault items left open: the unchecked copy of a checked unit or
  of R, the raw PK.seed where a backend keeps a midstate, a unit left
  unwritten, key generation.
- Memory errors where the signer's RAM has no ECC (T3T2, T2T1, T2B1).

## Configuration

The switches are cargo features of `rust/trezor-slh` (`Cargo.toml`;
`src/config.rs` lists them with their defaults). A firmware build sets them
with defines in `SLH_DEFINES_SECURE`, which the crate's `build.rs` reads.

| feature | firmware define | default | what |
|---|---|---|---|
| `redundant`, `require-redundant` | `SLH_HAVE_REDUNDANT`, `SLH_REQUIRE_REDUNDANT` | on; required in production | [recomputation](recomputation.md); [production signs redundantly only](surroundings.md#production-builds) |
| | `SLH_UNIT_SHA_LEN` | 8 | bytes kept of each unit's digest (4 to 32; 8 or more in production) |
| `decode-twice` | `SLH_DECODE_TWICE` | on; required in production | digits, positions and FORS indices [decoded a second way](shared-values.md#decoded-a-second-way) |
| `r-twice`, `r-thrice` | `SLH_R_TWICE`, `SLH_R_THRICE` | on with the redundant computation, for every set; required in production | [R derived again](shared-values.md#r-derived-three-times) at the switch and as the second pass starts |
| `memory-check` | `SLH_MEMORY_CHECK` | on; required in production | [memory check](memory-check.md) |
| `verify` | `SLH_HAVE_VERIFY` | on | `verify`; the signer does not verify its own signatures |

A define that names a switch this signer does not have (one of the
`slh-hardening` branch's) stops the build, so no countermeasure is believed
on that is not there.

Flash and time of this branch are measured by CI
(`.github/workflows/core-slh-bench.yml`: the footprint job and the device
benchmark job). No figures are written in these pages.
