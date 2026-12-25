# SLH fault countermeasures

How the SLH signer (`core/embed/sec/slh`, C, and `rust/trezor-slh`, Rust; see
[SLH signing framework](../slh-signing-framework.md)) keeps a fault from
turning into a forged signature. This page is the summary; each family of
countermeasures has its own page, easy part first, details after.

| page | what it covers |
|---|---|
| [Attacks and their cost](attacks.md) | who the attacker is, what the published fault attacks achieve, what they cost against an unprotected signer and against ours, what they still ask of us |
| [Recomputation](recomputation.md) | every signature computed twice, each piece compared before it leaves, the finished signature verified |
| [Hardening the comparison](comparison.md) | the comparison itself withstanding a skipped instruction: verdict words, infective release, copy check, counts, release token |
| [Shuffles and delays](shuffles.md) | the same fault in both computations: random orders, random delays |
| [Counting faults](lockout.md) | the lockout after detected faults, counting every refusal, the persistent count |
| [Around the signer](surroundings.md) | the cached top tree, the HASH peripheral, the message, the stack, the step boundaries |
| [Testing](testing.md) | how each countermeasure is checked: host tests, fault simulation, removal check |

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

Every layer below assumes the ones above it can be faulted too.

```mermaid
flowchart TD
    A["Glitch during signing"]:::fault --> P1
    subgraph S["Signer"]
        P1["Pass 1: every piece computed,<br/>8-byte digest kept"] --> P2["Pass 2: every piece computed again<br/>in a new random order"]
        P2 --> C{"Digests equal?"}
        C -- "no" --> X["Wipe, count a fault, refuse"]:::guard
        C -- "yes" --> I["Infective release:<br/>any difference turns the bytes to noise"]:::guard
        I --> K["Copy checked in the caller's buffer"]:::guard
        K --> V{"Finished signature<br/>verifies?"}
        V -- "no" --> X
        V -- "yes" --> T["Release token set, read twice"]:::guard
    end
    T --> O["Signature released"]:::ok
    X --> Lk["After 3 detected faults:<br/>signing locked"]:::guard
    classDef fault fill:#fde2e2,stroke:#c0392b,color:#000
    classDef guard fill:#e3f4e1,stroke:#2e7d32,color:#000
    classDef ok fill:#e3ecfa,stroke:#1f5fa8,color:#000
```

## All countermeasures

Flash: T3W1 secmon, small build, SLH-DSA-SHA2-128s and SHRINCS, C / Rust,
CI footprint job (2026-12-23). Time: Safe 7 (T3W1), interrupts on. "Extra
attacker work" is what an attacker needs beyond the countermeasures above
it in the table.

| countermeasure | stops | status | flash C / Rust | time | extra attacker work | new avenue for the attacker |
|---|---|---|--:|--:|---|---|
| [Recomputation, per-unit comparison](recomputation.md) | one faulty computation | on | 2,148 / 2,768 B | ×2 (128s cached: 3,174 → 6,469 ms) | the same fault in both passes, or defeat the comparison | two computations: two chances to glitch, twice as long |
| [Digests that cannot be skipped](recomputation.md#digests-that-cannot-be-skipped) | three digest calls skipped so all agree | on | 60 / 78 B | none | a corrupted block plus three precise skips (the block route) | none |
| [Final verification](recomputation.md#the-finished-signature-verified) | the block route | on | 140 / 214 B | 7 ms (0.1%) | additionally a fault inside the verification | the signature read back from the caller's buffer (trusted) |
| [Verdict words, copy check, counts, release token, dispatch words](comparison.md) | a skipped or forced comparison | on | copy check 160 / 154 B, counts 32 / 20 B; the rest always on | under 0.2% | more than one fault: no single glitch of 1-8 instructions, register flip or flood, and no pair of one-instruction skips releases a faulty piece (simulated) | none |
| [Infective release](comparison.md#infective-release) | a skipped verdict: releases noise | on | 272 / 238 B | 1.2% | a fault that also skips the infection | more keyed HMACs on SK.seed (a power side channel target) |
| [Shuffles](shuffles.md) (FORS trees, WOTS chains, tree leaves, leaf chains) | the same fault in both passes | on | 1,160 / 1,504 B | 0.6% | same fault on the same work: succeeds for 0.5% of fault pairs instead of 88.6% (175× harder); every miss is detected | relies on the RNG: a stuck RNG gives plain redundancy back; a power trace can reveal the order |
| [Random delays](shuffles.md#random-delays) | timing the second fault | off | 124 / 656 B | up to 50 ms a pass | a trigger on the power pattern, not the time | the delay loops are a sync pattern |
| [Lockout](lockout.md) | calibrating the glitch over many tries | on (3 per boot) | 52 / 110 B | none | a reset after every 3 detected faults | denial of service: 3 faults lock signing until reset |
| [Count every refusal](lockout.md#count-every-refusal) | a second fault hiding a detection | built, off by default; on in CI | 36 / 84 B | none | no uncounted refusal left to hide in | a caller that edits its inputs mid-signature counts as an attacker |
| [Persistent lockout](lockout.md#persistent-lockout) (Optiga counter) | resets clearing the count | built, off; needs provisioning | 48 B (C) | one counter write a detection | 10 detected faults per device wipe | denial of service until a wipe; counter wear |
| [Production signs redundantly](comparison.md#production-signs-redundantly) | a single-pass build or session | on in production | saves 120 / 322 B | none | cannot pick a single pass | none |
| [Cached top tree checked](surroundings.md#the-cached-top-tree) | a corrupted cache | on | small | none | none | none |
| [HASH peripheral guard](surroundings.md#the-hash-peripheral) | another user of the engine mid-signature | on | small | none | none | a misuse stops the device |
| [Stack scrub](surroundings.md#the-stack-scrub) | secrets left on the stack | on | small | small | none | none |

## Pending

| item | why it matters | state |
|---|---|---|
| [Step boundaries as a trigger](surroundings.md#step-boundaries-are-a-trigger) | stepped signing marks each piece's start for the attacker | open; options listed |
| [Deterministic faults at the roots](attacks.md#deterministic-faults-in-every-computation) | the same skip in pass 1, pass 2 and the verifier on a layer's root hash releases a WOTS key signing a wrong root (the digits and positions: closed to six faults) | open; options listed |
| [Counting attempts](attacks.md#what-the-papers-ask-of-us) | cutting the power before a comparison keeps a missed shot uncounted | open; with the persistent lockout |
| [SRAM ECC on T3T2](attacks.md#laser-bit-flips-in-stored-values) | its secmon RAM is SRAM3, ECC off | open |
| [Persistent lockout provisioning](lockout.md#persistent-lockout) | the Optiga counter's access conditions must be locked before production | open |
| [Count every refusal in production](lockout.md#count-every-refusal) | without it a second fault can hide a detection from the lockout | recommended, production decision |
| [Shuffling inside FORS trees, dummies near roots](shuffles.md#what-remains) | the few hashes near each root run in a fixed order | open |

## Configuration

In `core/embed/sec/slh/inc/sec/slh_config.h`, set per build with
`SLH_DEFINES_SECURE`; the Rust signer reads the same defines (or its cargo
features, in `rust/trezor-slh/Cargo.toml`).

| switch | default | what |
|---|---|---|
| `SLH_HAVE_REDUNDANT`, `SLH_REQUIRE_REDUNDANT` | on; required in production | [recomputation](recomputation.md); [production signs redundantly](comparison.md#production-signs-redundantly) |
| `SLH_REDUNDANCY` | `SLH_REDUNDANCY_PER_ROOT` | the [mode](recomputation.md#modes) |
| `SLH_UNIT_SHA_LEN` | 8 | bytes kept of each unit's digest (4 to 32; 8 or more in production) |
| `SLH_HAVE_VERIFY`, `SLH_FINAL_VERIFY` | on | the verifier; [final verification](recomputation.md#the-finished-signature-verified) |
| `SLH_FAULT_HARDENING` (`SLH_HARDEN_INFECT`, `_COPY`, `_COUNTS`, `_POISON`, `_LOCKOUT`) | on | [hardening the comparison](comparison.md#switches) |
| `SLH_FAULT_LIMIT` | 3 | [lockout](lockout.md) per boot |
| `SLH_COUNT_REFUSALS` | off (on in CI) | [count every refusal](lockout.md#count-every-refusal) |
| `SLH_FAULT_STORE`, `SLH_FAULT_LIMIT_PERSISTENT` | off, 10 | [persistent lockout](lockout.md#persistent-lockout) |
| `SLH_SHUFFLE_FORS`, `_WOTS`, `_LEAVES`, `_CHAINS` | on | [shuffles](shuffles.md) |
| `SLH_RANDOM_DELAYS` (`SLH_JITTER_*_BITS`) | off | [random delays](shuffles.md#random-delays) |
| `SLH_DECODE_TWICE` | on | the WOTS digits and leaf positions decoded a second way ([attacks](attacks.md#deterministic-faults-in-every-computation)) |
| `SLH_MEMORY_CHECK` | on | SRAM2's ECC flags read over each signature ([memory errors](surroundings.md#memory-errors)) |
