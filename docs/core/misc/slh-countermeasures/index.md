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
| [Cost](cost.md) | each countermeasure on top of redundancy: the attack it closes, whether it prevents a forgery or only a wrong signature, flash of each signer, time on the Safe 7 |
| [Hardening](hardening.md) | what the reviews of December 2026 changed: each measure, what the code did before, the attack it answers, cost, tests |
| [Gaps](gaps.md) | what is still open: each way found to tamper with a signature that no countermeasure stops yet, or stops only in part |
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

The measured cost of each countermeasure as built now (on top of
redundancy, every scheme, flash of each signer from a common base, time on
the Safe 7) is on its own page: [cost](cost.md). The flash and time below
are earlier measurements, before the masked release, R derived twice and
the other measures on [hardening](hardening.md).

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
| [Shuffles](shuffles.md) (FORS trees and their subtrees, WOTS chains, tree leaves, leaf chains; every level above a tree's parts hashed twice) | the same fault in both passes | on | 1,160 / 1,504 B | 0.6% | same fault on the same work: succeeds for about 0.03% of fault pairs instead of 88.6% (0 of 1,000 measured); every miss is detected | relies on the RNG: a stuck RNG gives plain redundancy back; a power trace can reveal the order |
| [Random delays](shuffles.md#random-delays) | timing the second fault | off | 124 / 656 B | up to 50 ms a pass | a trigger on the power pattern, not the time | the delay loops are a sync pattern |
| [Lockout](lockout.md) | calibrating the glitch over many tries | on (3 per boot) | 52 / 110 B | none | a reset after every 3 detected faults | denial of service: 3 faults lock signing until reset |
| [Count every refusal](lockout.md#count-every-refusal) | a second fault hiding a detection | built, off by default; on in CI | 36 / 84 B | none | no uncounted refusal left to hide in | a caller that edits its inputs mid-signature counts as an attacker |
| [Persistent lockout](lockout.md#persistent-lockout) (Optiga counter) | resets clearing the count | built, off; needs provisioning | 48 B (C) | one counter write a detection | 10 detected faults per device wipe | denial of service until a wipe; counter wear |
| [Production signs redundantly](comparison.md#production-signs-redundantly) | a single-pass build or session | on in production | saves 120 / 322 B | none | cannot pick a single pass | none |
| [Cached top tree checked](surroundings.md#the-cached-top-tree) | a corrupted cache | on | small | none | none | none |
| [HASH peripheral guard](surroundings.md#the-hash-peripheral) | another user of the engine mid-signature | on | small | none | none | a misuse stops the device |
| [Stack scrub](surroundings.md#the-stack-scrub) | secrets left on the stack | on | small | small | none | none |

## Evidence and cost per countermeasure

Who recommends each countermeasure, what shows it is needed, and what it
costs. Time: Safe 7 (T3W1), interrupts on, 128s, both passes; flash: T3W1
secmon images built with each switch changed alone (2026-12-26,
`slh_rust_footprint.py --map`: the C framework parts and the Rust signer
with its glue, primitives and builtins).

| countermeasure | recommended by | evidence that it is needed | time | flash C / Rust | switch (default) |
|---|---|---|--:|--:|---|
| redundancy (two passes, per-root comparison) | BIP 363 (MUST), RFC 9814 (MAY), Genêt 2018 and 2023, Castelnovi et al. 2018 | without: 16.2% of blind glitches give an exploitable signature, about 2^9 signing requests then a forgery (Li et al. 2026); with: no single faulty computation is released (host tests, fault simulation) | ×2 (128s C: 3.2 → 6.5 s) | 2,148 / 2,768 | `SLH_REDUNDANCY` (per-root) |
| digests that cannot be skipped (bytes absorbed) | this work | without: three skipped `sha256_Update` calls release the unit (`call_skips.py --real-digest`) | ~0 | 60 / 78 | always on |
| copy check | this work (fault simulation) | without: 7 single glitches release the unit, the only single-fault route found ([testing](testing.md#without-a-countermeasure)) | < 0.2% | 124 / 112 | `SLH_HARDEN_COPY` (on) |
| verdict words, reads from memory, release token | this work (fault simulation) | the simulation found three single-skip holes while they were built, all fixed | < 0.2% | base | always on |
| final verification (the verdict as folds) | RFC 9814 and Genêt 2023: verification alone is not enough for SLH-DSA (here it is a further layer) | closes the block route (three skipped digests and a corrupted block reach the caller's buffer, refused only at the end); the fold verdict leaves no route of one or two skips ([recomputation](recomputation.md#the-finished-signature-verified)) | ≤ 0.7% (measured 47 ms C, 4 ms Rust: at the noise) | 292 / 562 | `SLH_FINAL_VERIFY` (on) |
| infective release | Gierlichs, Schmidt, Tunstall 2012 | without: 2 pairs of single skips and 1 double glitch release the unit | 1.2% | 276 / 258 | `SLH_HARDEN_INFECT` (on) |
| unit counts in the verdict | this work | no route found without them | ~0 | 88 / 60 | `SLH_HARDEN_COUNTS` (on): a candidate to drop |
| poison | this work | acts in the signature-recomputation modes only | 0 | 0 (default mode) | `SLH_HARDEN_POISON` |
| shuffles: FORS order, WOTS order, leaf order, chain order | Prest and Thillard 2024 | the same fault in both passes: 88.6% → 0.5% of fault pairs with these four (without each one: 7.8%, 1.1%, 2.8%, 0.8%); with the FORS subtree order and every level hashed twice 0 of 1,000 ([shuffles](shuffles.md)) | 0.6% (all four) | 176/278, 96/168, 588/654, 116/156 | `SLH_SHUFFLE_*` (on) |
| random delays | Saß, Mitev, Sadeghi 2023 (random delays: two-fault success 100× lower); smartcard practice (Coron, Kizhvatov 2009/2010; Tunstall, Benoit 2007) | the platform's RDI already randomises distant timing (below); the shuffles cover the same fault twice | up to ~50 ms a pass (estimate) | +104 / +494 | `SLH_RANDOM_DELAYS` (off) |
| WOTS digits and positions decoded twice | this work (independent review) | without: the same fault in both passes and the verifier is released and not counted (host tests, C and Rust); with: six faults instead of three ([attacks](attacks.md#deterministic-faults-in-every-computation)); for WOTS+C the accepted encoding is hashed again as well ([H32](hardening.md#h32-the-wotsc-encoding-hashed-again): +276 / +304 B where a WOTS+C set is built) | ~0.1 ms (estimate) | 812 / 768 | `SLH_DECODE_TWICE` (on) |
| SRAM2 ECC flags read | Wagner et al. 2024 (laser bit flips, 50-80% a shot) | before: a two-bit flip went unnoticed; now refused and counted ([memory errors](surroundings.md#memory-errors)) | ~0 | 24 + 168 (STM32U5 file) / 96 | `SLH_MEMORY_CHECK` (on) |
| lockout per boot (3) | Li et al. (the attacks repeat glitches) | bounds the tries of one boot; a reset clears it | 0 | 52 / 110 | `SLH_HARDEN_LOCKOUT` (on) |
| count every refusal | this work (fault simulation) | without: 1,405 of 7,864 glitches end in a refusal that is not counted (T3B1 kernel); with it: 20 of 4,992 (T3W1 secmon; not the same world) | 0 | 36 / 84 | `SLH_COUNT_REFUSALS` (off; recommended for production) |
| persistent lockout (10 a wipe) | this work; the review | the only bound across resets; without counting attempts an attacker still succeeds before it locks 72-89% of the time at 12-20% a shot ([attacks](attacks.md#deterministic-faults-in-every-computation)) | one counter write a detection | 48 / not wired in Rust | `SLH_FAULT_STORE` (off; needs the Optiga) |
| stack scrub | this work (Unicorn) | without: 729 B of the signer's frames were left below the scrub | 0.2 ms | 92 | always on |
| cached top tree checked, HASH guard, message checked | this work | a wrong cache never leaves; no other HASH user mid-signature; a changed message is refused | ~0 | small | always on |

### Random delays and the platform's RDI

Neither FIPS 205, RFC 9814 nor BIP 363 asks for random delays; BIP 363
asks for redundancy ("MUST use fault countermeasures, such as computing
intermediate XMSS roots twice"), RFC 9814 allows it. Saß, Mitev and Sadeghi
(USENIX Security 2023) measured random delays of 0-9 cycles before
security-critical assignments making a two-fault voltage attack 100×
less likely; in smartcards random delays are a standard countermeasure,
mostly against side channels.

Trezor already has them below the signer: RDI (`sec/random_delays`, on by
default in secmon and the kernel, so also while secmon signs, and in every
benchmark here) waits 30 + s + r cycles in an interrupt every 1 ms, s
drawn per session (0-255), r per tick (0-255); `wait_random()` is a
self-checking random delay (the USB code). What that leaves for the
signer's own delays (analysis of the code, not measured):

| attacker | RDI alone | with `SLH_RANDOM_DELAYS` |
|---|---|---|
| shot timed from a step boundary, target 0.1-0.6 s later (a layer's root hash) | 100-600 ticks: spread σ ≈ 74·√N cycles (about 4.6 µs at N = 100) against a window of about one cycle (6 ns): roughly 1 in 2,000 a shot | up to 2^15 dummy hashes a pass more |
| shot timed from a step boundary, target a few µs later (the WOTS digits) | a tick falls in between under 1% of the time: the timing is fixed | up to 2^8 dummy hashes before the unit: about 1 in 256 |
| triggered on the power or EM pattern of the target | no help | no help (the dummy-hash burst is a pattern of its own) |

The shuffle model agrees for the same fault in both passes: no shuffles
88.6%, the first four shuffles 0.5%, no shuffles with random delays 0.0% (95%:
0 to 0.4). With RDI against distant triggers, the shuffles against the
same fault twice, and decode-twice for the digits and positions (the
targets with fixed timing), leaving `SLH_RANDOM_DELAYS` off is defensible;
the case rests on this analysis, not on a measurement.

## Pending

| item | why it matters | state |
|---|---|---|
| [Step boundaries as a trigger](surroundings.md#step-boundaries-are-a-trigger) | stepped signing marks each piece's start for the attacker | open; options listed |
| [Deterministic faults at the roots](attacks.md#deterministic-faults-in-every-computation) | the same skip in pass 1, pass 2 and the verifier on a layer's root hash releases a WOTS key signing a wrong root (the digits and positions: closed to six faults; the root hashes: five since each pass makes them twice) | reduced; five faults left |
| [Counting attempts](attacks.md#what-the-papers-ask-of-us) | cutting the power before a comparison keeps a missed shot uncounted | open; with the persistent lockout |
| [SRAM ECC on T3T2](attacks.md#laser-bit-flips-in-stored-values) | its secmon RAM is SRAM3, ECC off | open |
| [Persistent lockout provisioning](lockout.md#persistent-lockout) | the Optiga counter's access conditions must be locked before production | open |
| [Count every refusal in production](lockout.md#count-every-refusal) | without it a second fault can hide a detection from the lockout | recommended, production decision |
| [Second review's open items](gaps.md#g29-open-items-of-the-second-review) | keygen once, decode-twice on the copies, the RAMCFG interrupt's target, the stack scrub test | open; fixes listed |
| [FORS trees built from one stream](gaps.md#g32-fors-trees-built-from-one-stream) | leanSPHINCS-160's FORS trees keep the sequential build: the same fault in the same tree in both passes, 1 in 17 | open; options and costs listed |
| [Review of 2026-12-30, what is left](gaps.md#g41-the-stores-marker-cleared-however-a-session-ends) | the store's marker cleared after an uncounted refusal ([G41](gaps.md#g41-the-stores-marker-cleared-however-a-session-ends)); a memory window whose ECC enables were not set reads no flags ([G42](gaps.md#g42-memory-windows-fail-open), needs the device); a count from the idle timer's interrupt ([G43](gaps.md#g43-a-count-from-the-idle-timers-interrupt)) | open; fixes listed |
| [The orders' limit](gaps.md#g30-what-the-hardening-leaves-open) | two blind faults meet on the same leaf or subtree 1 in 448 to 1 in 8 by set; counted misses are cleared by a reset | open; with the persistent lockout |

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
| `SLH_SHUFFLE_FORS`, `_WOTS`, `_LEAVES`, `_CHAINS`, `_SUBTREES` | on | [shuffles](shuffles.md) |
| `SLH_TREE_RECHECK` | on | every level of a shuffled tree hashed twice ([H29](hardening.md#h29-every-level-of-a-shuffled-tree-hashed-twice)) |
| `SLH_R_TWICE`, `SLH_R_THRICE` | on where Bonsai or leanSPHINCS is built | R derived again in pass 2 and in the final check ([H2](hardening.md#h2-r-derived-twice), [H28](hardening.md#h28-r-derived-a-third-time)) |
| `SLH_RANDOM_DELAYS` (`SLH_JITTER_*_BITS`) | off | [random delays](shuffles.md#random-delays) |
| `SLH_DECODE_TWICE` | on | the WOTS digits and leaf positions decoded a second way ([attacks](attacks.md#deterministic-faults-in-every-computation)) |
| `SLH_MEMORY_CHECK` | on | SRAM2's ECC flags read over each signature ([memory errors](surroundings.md#memory-errors)) |
