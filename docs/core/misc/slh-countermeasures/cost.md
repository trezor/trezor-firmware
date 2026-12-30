# Cost of each countermeasure

Measured on the Safe 7 (T3W1, secmon, `--benchmark -p test`, every scheme
built: 128s, SHRINCS, Bonsai, leanSPHINCS-160 and -128), 2026-12-27/28.
The reference is redundancy alone, the mandatory countermeasure: two
passes with per-unit comparison and every other countermeasure off. Each
row adds one countermeasure to it (the masked release on top of the final
verification it needs, refusal counting on top of the hardening whose
lockout it feeds).

**Prevents**: a released faulty signature gives a forgery when it shows a
value no correct signature shows (a WOTS chain cut short, a FORS secret of
a wrong index, a WOTS key that signed a foreign root): such values collect
until a tree can be grafted ([attacks](attacks.md)). A random flip only
garbles values a correct signature shows: a wrong signature, worthless to
the attacker.

## Flash

Each signer's own code from a common base, from the linker map of each
image: the C signer is its `slh_*` objects, the Rust signer its LTO object
and `slh_rust_prims.o` (the secmon has no other Rust), and the C code the
Rust signer calls (the Keccak permutation, the memory-check hooks, the
fault counters; found from the disassembly) is shared and counted apart.
The benchmark harness and the rest of the firmware are byte-identical in
every image.

| countermeasure | attack it closes | prevents | C signer | Rust signer | shared |
|---|---|---|--:|--:|--:|
| redundancy only (reference) | one fault in one pass | forgery | 28,501 B | 34,346 B | 3,976 B |
| final verification (`SLH_FINAL_VERIFY`) | a fault both passes repeat; the block route (a block corrupted, its digest updates skipped three times) | forgery; a wrong signature for a random flip | +296 B | +522 B | 0 |
| masked release (`SLH_MASK_OUTPUT`, [H1](hardening.md#h1-masked-release)), on top of the final verification | a faulty signature the final verification rejects, readable in the caller's buffer before it does; an abort counts nothing | forgery (physical and coreapp) | +728 B | +958 B | 0 |
| R derived twice (`SLH_R_TWICE`, [H2](hardening.md#h2-r-derived-twice)) | R made known by one fault: valid signatures, messages ground to choose the leaves | forgery (leanSPHINCS-160, Bonsai) | +608 B | +374 B | 0 |
| comparison hardening (`SLH_FAULT_HARDENING`: poison, counts, infection, lockout, copy check) | a second fault that skips the second computation, a unit's comparison or the verdict; the lockout's one branch ([H3](hardening.md#h3-the-lockout-read-throughout)); a garbled copy after the comparison | forgery (the copy check too: without it one glitch that skips the second pass's digest writes a unit corrupted as it was computed, `fisim/demo_glitch_release.py`) | +464 B | +504 B | 0 |
| every refusal counted (`SLH_COUNT_REFUSALS`), on top of the hardening | a detection made to look like a caller change, never counted | forgery (keeps the attempt limit) | −232 B | −458 B | 0 |
| shuffles (`SLH_SHUFFLE_*`) | the same timed fault in both passes | forgery | +1,096 B | +1,552 B | 0 |
| decode-twice (`SLH_DECODE_TWICE`) | a deterministic fault in decoding the digits or positions, repeated by both passes and the verifier | forgery | +784 B | +782 B | 0 |
| memory check (`SLH_MEMORY_CHECK`, [H5](hardening.md#h5-memory-check-windows)) | a double-bit flip in SRAM2 that ECC detects and nothing reported | forgery (a cut chain); a wrong signature for flips in output bytes | +60 B | +160 B | +292 B |
| random delays (`SLH_RANDOM_DELAYS`) | faults timed to an operation the request fixes | forgery (raises the cost of the timed routes) | +172 B | +624 B | 0 |
| **all of them** | | | **+4,100 B (+14.4%)** | **+4,994 B (+14.5%)** | **+292 B** |

The rows add up to the last within 130 B: the countermeasures combine
almost independently. Counting every refusal saves flash: the message
checks that keep a caller's change uncounted (`msg_unchanged`) are
compiled out with it.

CI's footprint jobs (`slh_footprint.py`, `slh_rust_footprint.py`) measure
the other way round: each switch left out of the default build (128s and
SHRINCS, everything else on). Their numbers differ where countermeasures
share code: turning the hardening off saves 288 B (C) and 36 B (Rust)
there, against the 464 B and 504 B it adds to redundancy alone, because
its infection and token build on what the default already has.

## Time

Simulated: each image's secmon run in Unicorn (`tests/cost_unicorn.py`,
the machine of `stack_scrub_unicorn.py`: the HASH peripheral's engine model,
an RNG stand-in), one redundant signature in steps with the top tree cached
after keygen, counting instructions and the SHA-256 blocks the HASH
peripheral compresses. A countermeasure's time is the difference from the
reference, at 160 MHz:

time = (instructions × 1.45 + HASH blocks × 66) / 160 MHz

1.45 cycles per instruction is what the device takes on the sets that hash
in software (Bonsai, leanSPHINCS-160: 1.37 to 1.54); 66 cycles is one
SHA-256 block on the STM32U5's HASH peripheral. The reference row and the
check below are measured on the Safe 7. Random delays depend on the RNG
(a few draws a unit): their rows are the mean of five signatures, each with
its own RNG seed, with the fewest and most in brackets. The stand-in answers
the RNG at once, so random delays come out low (the Rust signer's all-on
128s and SHRINCS about 16% under the device).

| countermeasure | flash C / Rust | 128s, C | 128s, Rust | SHRINCS, C | SHRINCS, Rust | Bonsai, C | Bonsai, Rust | leanSPHINCS-160, C | leanSPHINCS-160, Rust |
|---|--:|--:|--:|--:|--:|--:|--:|--:|--:|
| redundancy only (reference, measured) | 28,501 / 34,346 B | 6,363 ms | 5,708 ms | 4,814 ms | 4,377 ms | 11,362 ms | 11,935 ms | 14,635 ms | 14,745 ms |
| final verification | +296 / +522 B | +7 ms | +9 ms | +5 ms | +6 ms | +26 ms | +25 ms | +73 ms | +73 ms |
| masked release, over the final verification | +728 / +958 B | +53 ms | +52 ms | +40 ms | +38 ms | +53 ms | +53 ms | +46 ms | +46 ms |
| R derived twice | +608 / +374 B | < 1 ms | < 1 ms | < 1 ms | < 1 ms | < 1 ms | < 1 ms | < 1 ms | < 1 ms |
| comparison hardening | +464 / +504 B | +100 ms | +98 ms | +71 ms | +70 ms | +98 ms | +96 ms | +85 ms | +84 ms |
| every refusal counted, over the hardening | −232 / −458 B | −3 ms | 0 ms | −1 ms | +1 ms | +13 ms | +14 ms | +77 ms | +78 ms |
| shuffles | +1,096 / +1,552 B | +27 ms | +21 ms | +19 ms | +15 ms | +7 ms | +6 ms | +5 ms | +2 ms |
| decode-twice | +784 / +782 B | +1 ms | −2 ms | 0 ms | −4 ms | 0 ms | +5 ms | 0 ms | +4 ms |
| memory check | +60 (+292 shared) / +160 B | < 1 ms | < 1 ms | < 1 ms | < 1 ms | < 1 ms | < 1 ms | < 1 ms | < 1 ms |
| random delays (off by default) | +172 / +624 B | +899 ms (865-930) | +2,085 ms (2,019-2,184) | +1,179 ms (1,124-1,217) | +2,810 ms (2,745-2,899) | +750 ms (377-1,219) | +725 ms (380-1,107) | +2,034 ms (1,288-2,950) | +1,530 ms (896-2,696) |
| **all on** | **+4,100 / +4,994 B** | **+1,138 ms** | **+2,248 ms** | **+1,347 ms** | **+2,927 ms** | **+980 ms** | **+958 ms** | **+2,905 ms** | **+2,244 ms** |

What the countermeasures on by default add (all but random delays and
refusal counting): 0.12 to 0.21 s, 1.4% (leanSPHINCS-160) to 3.1% (128s)
of a redundant signature; random delays, off by default, are most of the
all-on cost. Every refusal counted
costs leanSPHINCS-160 77 ms: with it, `slh_sign_begin` rebuilds the root of
the cached top tree and compares it with PK.root (a wrong cache refused
there, uncounted), and leanSPHINCS-160's top layer is hashed in software.
R derived twice is one PRF_msg; the memory check, a few register writes an
operation; decode-twice, within a few ms (the negative ones: code layout).
The simulation covers the C signer's hardening too, whose image refused
signing on the device (the cause is under investigation: in Unicorn, as in
the host tests, it signs). leanSPHINCS-128 (about four times longer) is not
simulated.

### Checked against the device

The countermeasures measured on the device one by one (one run each:
differences of up to ±80 ms are what a run varies by):

| countermeasure | set, signer | simulated | device |
|---|---|--:|--:|
| final verification | 128s, C | +7 ms | +7 ms |
| masked release, over the final verification | 128s, C | +53 ms | +59 ms |
| masked release, over the final verification | Bonsai, C | +53 ms | +49 ms |
| masked release, over the final verification | leanSPHINCS-160, C | +46 ms | +61 ms |
| comparison hardening | 128s, Rust | +98 ms | +84 ms |
| comparison hardening | SHRINCS, Rust | +70 ms | +56 ms |
| comparison hardening | leanSPHINCS-160, Rust | +84 ms | +120 ms |
| all on | 128s, C / Rust | +1,138 / +2,248 ms | +1,242 / +2,667 ms |
| all on | SHRINCS, C / Rust | +1,347 / +2,927 ms | +1,512 / +3,455 ms |
| all on | Bonsai, C / Rust | +980 / +958 ms | +954 / +769 ms |
| all on | leanSPHINCS-160, C / Rust | +2,905 / +2,244 ms | +1,823 / +1,451 ms |

The all-on rows include random delays: leanSPHINCS-160's device signature
lies below the simulated range of five (one signature, few draws).

### All on, measured on the device

| signer | | 128s | SHRINCS | Bonsai | leanSPHINCS-160 | leanSPHINCS-128 |
|---|---|--:|--:|--:|--:|--:|
| C | redundancy only | 6,363 ms | 4,814 ms | 11,362 ms | 14,635 ms | 54,887 ms |
| | all on | 7,605 ms | 6,326 ms | 12,316 ms | 16,458 ms | 59,557 ms |
| | added | +19.5% | +31.4% | +8.4% | +12.5% | +8.5% |
| Rust | redundancy only | 5,708 ms | 4,377 ms | 11,935 ms | 14,745 ms | 57,626 ms |
| | all on | 8,375 ms | 7,832 ms | 12,704 ms | 16,196 ms | not measured |
| | added | +46.7% | +78.9% | +6.4% | +9.8% | |

Flash of both images (secmon, both signers): 179,205 B redundancy only,
188,637 B all on. Redundancy itself doubles the time (128s, C: 3,179 ms in
one pass).

## The measures of 2026-12-29 and 30

[H28](hardening.md#h28-r-derived-a-third-time) to [H32](hardening.md#h32-the-wotsc-encoding-hashed-again), measured the way CI's footprint jobs do: each switch left
out of an image that has everything else on (secmon, `--benchmark -p
test`, Bonsai and leanSPHINCS-160 built beside 128s and SHRINCS, every
refusal counted), flash from the linker map, time simulated as above. The
rows without a switch of their own compare two commits; the last compares
with the image of the commit before these measures (`b1a02e7a6d`).

| countermeasure | attack it closes | flash C / Rust | 128s, C | 128s, Rust | SHRINCS, C | SHRINCS, Rust | Bonsai, C | Bonsai, Rust | leanSPHINCS-160, C | leanSPHINCS-160, Rust |
|---|---|--:|--:|--:|--:|--:|--:|--:|--:|--:|
| R derived a third time (`SLH_R_THRICE`, [H28](hardening.md#h28-r-derived-a-third-time)) | the same skip in both derivations of R: an R without the message (two faults; three now) | +16 / +22 B | < 1 ms | < 1 ms | < 1 ms | < 1 ms | +14 ms | +10 ms | +64 ms | +66 ms |
| every level hashed twice (`SLH_TREE_RECHECK`, [H29](hardening.md#h29-every-level-of-a-shuffled-tree-hashed-twice)) | the same wrong node near a tree's root in both passes (two faults, 1/4 to 15/256 an attempt in the four levels below the root; four now); the root-hash route (three faults; five now) | +932 / +1,128 B | +70 ms | +99 ms | +48 ms | +67 ms | +66 ms | +67 ms | +15 ms | +15 ms |
| FORS subtrees in a random order (`SLH_SHUFFLE_SUBTREES`, [H30](hardening.md#h30-a-fors-trees-subtrees-in-a-random-order)) | the same fault inside a FORS tree in both passes (two faults, 1/k an attempt; 1/(32k) now) | +712 / +492 B | +12 ms | +19 ms | +2 ms | +6 ms | +69 ms | +58 ms | 0 ms | 0 ms |
| the three together | | +1,508 / +1,568 B | +74 ms | +106 ms | +43 ms | +65 ms | +105 ms | +91 ms | +78 ms | +81 ms |
| without a switch ([H31](hardening.md#h31-review-of-2026-12-30); pass 2's derivation of R a replay of the search) | a later candidate for R (one fault; three now), and the review's other findings | +148 / +442 B | +1 ms | 0 ms | +1 ms | 0 ms | +14 ms | +10 ms | +63 ms | +66 ms |
| the WOTS+C encoding hashed again (in `SLH_DECODE_TWICE`, [H32](hardening.md#h32-the-wotsc-encoding-hashed-again)) | the value's copy into the encoding's input skipped in both passes and the verifier (three faults; six now) | +276 / +304 B | 0 ms | 0 ms | 0 ms | 0 ms | +5 ms | +1 ms | −2 ms | +2 ms |
| **all of it, since the commit before** | | **+1,932 / +2,314 B** | **+75 ms (1.1%)** | **+106 ms (1.4%)** | **+44 ms (0.9%)** | **+65 ms (1.2%)** | **+124 ms (1.0%)** | **+101 ms (0.8%)** | **+140 ms (0.9%)** | **+149 ms (1.0%)** |

The image the percentages refer to (every countermeasure on but random
delays, every refusal counted) signs in 6,608 / 7,431 ms (128s, C / Rust),
4,960 / 5,474 ms (SHRINCS), 12,715 / 12,791 ms (Bonsai) and 14,889 /
15,113 ms (leanSPHINCS-160), simulated. In the default image (128s and
SHRINCS only, where R is derived once and no set has WOTS+C) the measures
add 1,336 B to the C signer and 1,550 B to the Rust signer (the two tree
switches 1,028 B and 1,110 B of it), the same in the small variant.

Where the time goes: the second hashes are 2^height - 1 H calls a layer
and pass (128s: 511 in each of 6 layers, twice); R's search replayed is
about 512 candidates for Bonsai and 1,024 for leanSPHINCS-160, twice. The
subtree order is 31 more H calls a FORS tree and 57 draws; leanSPHINCS-160
builds its FORS trees from one stream and has none ([G32](gaps.md#g32-fors-trees-built-from-one-stream)). Most of the
flash is the tree build's checks (a second address, the parts counted,
the poison, both loop ends): 302 B in `tree_shuffled` and 242 B in the FORS
unit (C), 484 B in the Rust signer's tree build. H32 is one encoding hash
a WOTS+C signature and verification, within the layout's noise of a few
ms; its flash is the one-counter encoder (`wotsc_enc`: 224 B in C, 170 B
in Rust), which the verifier now shares.

Not measured on the device: these are simulated figures; the method's
agreement with the device is in the check above.

## Branch changes without a switch of their own

| fix | switch | time |
|---|---|---|
| G16 idle timeout | `SLH_IDLE_MS` (0: off); 436 B in C | a timer set an operation |
| G6, G8, G9 caller changes | always (inlined) | a message hash at the switch and at the final check; SHA-256 and a keystream pass over the signature (~500 compressions, ~6 ms); with a cache, its hash at begin and before each top unit (8 KB, ~130 compressions each) |
| G11 store | `SLH_FAULT_STORE` (optional; ~550 B with the Optiga; CI's footprint build, with the `test` preset and no Optiga, sees +52 B) | ~115 ms a signature (Optiga: read, write, read back, write) |

The other fixes (G12-G14, G17-G19, G22) are a few instructions each or
none in the signer.
