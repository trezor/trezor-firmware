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
| masked release (`SLH_MASK_OUTPUT`, [G1](gaps.md#g1-units-released-before-the-final-verification)), on top of the final verification | a faulty signature the final verification rejects, readable in the caller's buffer before it does; an abort counts nothing | forgery (physical and coreapp) | +728 B | +958 B | 0 |
| R derived twice (`SLH_R_TWICE`, [G2](gaps.md#g2-r-derived-once)) | R made known by one fault: valid signatures, messages ground to choose the leaves | forgery (leanSPHINCS-160, Bonsai) | +608 B | +374 B | 0 |
| comparison hardening (`SLH_FAULT_HARDENING`: poison, counts, infection, lockout, copy check) | a second fault that skips the second computation, a unit's comparison or the verdict; the lockout's one branch ([G3](gaps.md#g3-the-lockout-is-one-branch)); a garbled copy after the comparison | forgery; the copy check only a wrong signature | +464 B | +504 B | 0 |
| every refusal counted (`SLH_COUNT_REFUSALS`), on top of the hardening | a detection made to look like a caller change, never counted | forgery (keeps the attempt limit) | −232 B | −458 B | 0 |
| shuffles (`SLH_SHUFFLE_*`) | the same timed fault in both passes | forgery | +1,096 B | +1,552 B | 0 |
| decode-twice (`SLH_DECODE_TWICE`) | a deterministic fault in decoding the digits or positions, repeated by both passes and the verifier | forgery | +784 B | +782 B | 0 |
| memory check (`SLH_MEMORY_CHECK`, [G7](gaps.md#g7-the-ecc-window)) | a double-bit flip in SRAM2 that ECC detects and nothing reported | forgery (a cut chain); a wrong signature for flips in output bytes | +60 B | +160 B | +292 B |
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

A redundant signature with the top tree cached
(`sign-cached-redundant-progress`), interrupts on, the progress bar drawn;
the C signer on the HASH peripheral (`sha2-hw-reseed`) or its Keccak or
BLAKE2 backend, the Rust signer likewise; one run each. Each countermeasure
in its own image, the difference from the reference:

| countermeasure | signer | 128s | SHRINCS | Bonsai | leanSPHINCS-160 | leanSPHINCS-128 |
|---|---|--:|--:|--:|--:|--:|
| redundancy only (reference) | C | 6,363 ms | 4,814 ms | 11,362 ms | 14,635 ms | 54,887 ms |
| | Rust | 5,708 ms | 4,377 ms | 11,935 ms | 14,745 ms | 57,626 ms |
| final verification | C | +7 ms | +2 ms | −28 ms | +119 ms | +37 ms |
| | Rust | +3 ms | −1 ms | +98 ms | +116 ms | −79 ms |
| masked release, over the final verification | C | +59 ms | +50 ms | +49 ms | +61 ms | +380 ms |
| | Rust | +42 ms | +33 ms | +57 ms | +49 ms | +618 ms |
| R derived twice | C | −6 ms | −6 ms | −44 ms | +77 ms | +67 ms |
| | Rust | −5 ms | +1 ms | +29 ms | +78 ms | −68 ms |
| comparison hardening | Rust | +84 ms | +56 ms | +95 ms | +120 ms | +29 ms |

Differences down to −80 ms show what one run varies by: the final
verification and R derived twice cost less than that (one verification:
about 7 ms for 128s on the HASH peripheral; one PRF_msg). The C signer's
hardening row is missing: that image refused signing on the device
(under investigation; the host tests pass with the same switches). The
other countermeasures are not measured one by one yet.

All of them against the reference (all on: the image above with every
countermeasure, random delays and refusal counting included):

| signer | | 128s | SHRINCS | Bonsai | leanSPHINCS-160 | leanSPHINCS-128 |
|---|---|--:|--:|--:|--:|--:|
| C | redundancy only | 6,363 ms | 4,814 ms | 11,362 ms | 14,635 ms | 54,887 ms |
| | all on | 7,605 ms | 6,326 ms | 12,316 ms | 16,458 ms | 59,557 ms |
| | added | +19.5% | +31.4% | +8.4% | +12.5% | +8.5% |
| Rust | redundancy only | 5,708 ms | 4,377 ms | 11,935 ms | 14,745 ms | 57,626 ms |
| | all on | 8,375 ms | 7,832 ms | 12,704 ms | 16,196 ms | not measured |
| | added | +46.7% | +78.9% | +6.4% | +9.8% | |

Redundancy itself doubles the time (128s, C: 3,179 ms in one pass).
Together the four countermeasures measured above add about 0.1 s to 128s
and SHRINCS (0.4 s to leanSPHINCS-160), so most of the all-on cost on 128s
and SHRINCS (1.2-3.5 s) is in the rows not yet measured; random delays,
which pad every hash and weigh most where hashing is fastest, are the
likely part.

## Branch changes without a switch of their own

| fix | switch | time |
|---|---|---|
| G16 idle timeout | `SLH_IDLE_MS` (0: off); 436 B in C | a timer set an operation |
| G6, G8, G9 caller changes | always (inlined) | a message hash at the switch and at the final check; SHA-256 and a keystream pass over the signature (~500 compressions, ~6 ms); with a cache, its hash at begin and before each top unit (8 KB, ~130 compressions each) |
| G11 store | `SLH_FAULT_STORE` (optional; ~550 B with the Optiga; CI's footprint build, with the `test` preset and no Optiga, sees +52 B) | ~115 ms a signature (Optiga: read, write, read back, write) |

The other fixes (G12-G14, G17-G19, G22) are a few instructions each or
none in the signer.
