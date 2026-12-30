# Attacks

[Overview](index.md) · **Attacks** · [Recomputation](recomputation.md) ·
[Shared values](shared-values.md) · [Memory check](memory-check.md) ·
[Set and hash](key-binding.md) · [Around the signer](surroundings.md) ·
[Limits](limits.md) · [Testing](testing.md)

## In short

The attacker has the device and as much time as they want, can open the
package, and owns lab equipment from a $50 waveform generator up to a
$100,000+ double-laser station. What they want is a forged signature. The
secret key itself does not leak from the classic SLH fault: what leaks is
a WOTS key that signed two different roots, and that is enough to graft a
tree and forge (see [the overview](index.md#the-attack-in-one-picture)).

This branch defends against **one fault per signature**. An attacker who
places two or more faults in one signature is out of its scope
([limits](limits.md)).

What the published attacks can do, on chips like ours:

| technique | equipment | what it does | measured | source |
|---|---|---|---|---|
| voltage glitch | board rework + glitcher | a corrupted subtree, GPIO trigger | a few dozen glitches to the first faulty SPHINCS signature; 85 exploitable from 10,000 (SAM3X, Cortex-M3) | Genêt et al. 2018 |
| clock glitch | ChipWhisperer (~$300-4,000) | a corrupted computation, blind timing | about 1/3 of outputs faulty (STM32F4, 180 MHz) | Genêt 2023 |
| clock glitch | ChipWhisperer (~$300-4,000) | a corrupted computation, blind timing | 16.2% of glitches give an exploitable faulty SPHINCS+ signature (STM32F3) | Li et al. 2026 |
| voltage glitch, shaped | $50 waveform generator + amplifier | instruction skips; evades brown-out and supply monitors | 5% (STM32F103), ~4% (STM32F373) per glitch; parameter search 30 min-10 h | Bozzato et al. 2019 |
| voltage glitch, several per trigger | FPGA + crowbar (μ-Glitch) | 2-4 skips, each at its own time, in one run | 2 skips: 21.2%; STM32L5 (Cortex-M33, the U5's sibling): 3 skips 0.34%, found in 47 h; 4 skips (NXP): 3 × 10⁻⁷ | Saß et al. 2023 |
| EM pulse | ChipSHOUTER + XYZ table (~$4,000-10,000) | a skipped instruction: a loop that never runs, a Keccak permutation not run | 89.5% (STM32F103); every Cortex-M tested, the M33 LPC55S69 included; 25-45 ns window | Wang et al. 2024 |
| EM pulse | pulse generator + 1 mm coil | flash-to-core bus transfers: an instruction replaced, a loaded word pulled toward the bus precharge | many outcomes; SRAM transfers not faulted on that chip | Moro et al. 2013 |
| laser | Alphanov double-laser station (~$100,000), opened die | one chosen bit in one chosen SRAM word | 50-80% (STM32F401); no precise SRAM bit faults on STM32L4 | Wagner et al. 2024 |
| Rowhammer | software on a PC | bit flips in DRAM under OpenSSL's SLH-DSA | 37 faulty of 1,503 signatures in 8 h | Boy et al. 2026 (not applicable: no DRAM here) |

No published fault attack on SLH-DSA on a secure element or a hardware
wallet was found, nor a peer-reviewed glitch result on the STM32U5
itself; the STM32L5 and the LPC55S69 (both Cortex-M33 with TrustZone-M)
are the closest. None of the figures above was measured on this signer.

Two things matter more than the rates.

- **Timing.** EM and voltage faults hit one instruction (a window of
  about one cycle). A laser bit flip in a stored value works whenever the
  value sits in memory: Wagner et al. had a window of 2.5 s.
- **Determinism.** A skipped loop or a skipped permutation gives the same
  wrong value every time for the same inputs (Wang et al.). So does a bit
  flipped at a fixed address. Recomputation catches a fault only when the
  two computations come out different.

### The attack on an unprotected signer

Li et al.'s three phases, for SLH-DSA-SHA2-128s:

1. **Injection**: glitch the signer until one signature has a WOTS key
   signing a wrong root. At 16.2% a glitch, blind, that is about 6 glitches.
2. **Acquisition**: collect honest signatures until one goes through the
   same WOTS key: about 2⁹ signing requests.
3. **Forgery, offline**: a WOTS+ key used twice keeps about 18.4 bits of
   security (w = 16, n = 16); graft a tree and forge any message. In
   hashes (Genêt 2023, 128s), by the number M of distinct signatures
   from the same WOTS key:

   | M | 2 | 4 | 8 | 16 | 32 |
   |---|--:|--:|--:|--:|--:|
   | grafting cost | 2^35.3 | 2^26.6 | 2^21.5 | 2^18.8 | 2^17.6 |

   One faulty signature is enough (Castelnovi et al.: universal forgery
   from one).

Every published fault defense for SPHINCS+ (Castelnovi et al. 2018, Genêt
2023, Li et al. 2026) targets phase 1, and the standards say so:

- RFC 9814, section 5: verifying before release "is not effective for
  SLH-DSA"; redundancy "MAY be used as an effective fault-attack
  countermeasure".
- BIP 363 (Usage Risks, Computation Faults): "Implementations on hardware
  where faults are a concern MUST use fault countermeasures, such as
  computing intermediate XMSS roots twice and comparing the results, or
  comparing them against cached copies."
- Genêt 2023 and Genêt et al. 2018: redundancy is the best known
  countermeasure, at 2× the signing time.
- Prest and Thillard (PQShield, 2024): plain redundancy loses to the same
  fault repeated in both computations. That is two faults a signature,
  and not covered here ([limits](limits.md#two-or-more-faults-in-one-signature)).

### What one fault does to this signer

| the one fault | what meets it | outcome |
|---|---|---|
| a wrong result in a hash, a chain or a tree of one pass (Li et al.'s blind glitch) | [recomputation](recomputation.md): the unit's digests differ | refused; the unit is never written |
| R made a constant, or SK.prf left in R (a skipped PRF_msg, a skipped permutation, a copy cut short) | [R derived again](shared-values.md#r-derived-three-times), and written only after | refused at the switch; no byte of R reached the caller |
| the first acceptable R passed over in the search (pruned sets) | the replays repeat the search | refused |
| the hash context set up with a wrong SK.seed | [the signing leaf computed from the key](shared-values.md#the-signing-leaf), the top root against PK.root | refused in the first pass |
| a wrong cached leaf of the top tree | the top root against PK.root | refused in the first pass |
| the session's reference to the set changed, or the set or the hash not the key's | [the set and hash bound to the key](key-binding.md) | refused at begin, at the next step, at the switch or in the last step |
| a bit flipped in a value in RAM (a laser) | [the memory check](memory-check.md), where the RAM has ECC | a single flip is corrected and still refuses; a double flip refuses |
| a wrong digit, position or FORS index from one skipped instruction | [the second decoding](shared-values.md#decoded-a-second-way) | refused |

A fault that changes only one pass's copy of a digit, a position or an
index is already a difference between the passes. The second decoding is
for the fault that repeats: see
[shared values](shared-values.md#decoded-a-second-way).

## In depth

### Laser bit flips in stored values

Wagner et al. flipped one bit of the WOTS chain-length array on the stack
of an XMSS verifier, and the forged signature verified. In a signer, the
same flip in a WOTS digit cuts a chain short and releases a chain value
below the signed one: the same leak as a wrong root.

Each pass computes its digits again, so a flip made during one pass shows
as a difference. A value that sits in the session for both passes (the
hash context, PK.root, the first pass's digests, the reference to the set)
is read by both, and a laser does not care when it was written. The signer's session
and stack are in SRAM2 on T3W1 and D002 (secmon) and in the T3B1, T3T1 and
D003 kernels, where ECC corrects a single flipped bit and flags a double
one; the signer reads those flags over every operation
([memory check](memory-check.md)). Not covered: T3T2 (its secmon RAM is
SRAM3, ECC off), T2T1 and T2B1 (the STM32F4 has no SRAM ECC), three or
more bits in one word, and registers.

### Evaluated, not adopted

- **Subtree root children caching, SRCC** (Li et al.): the signer keeps
  the roots of the layer below the cached top tree (8 KB for 128s), so a
  faulty root is found by lookup. We cache the top tree and check its path
  against PK.root ([cached top tree](surroundings.md#the-cached-top-tree));
  SRCC's extra 8 KB does not fit the secmon RAM next to the session.
- **WOTS+ with checksum segmentation, WOTS+CS** (Li et al.): changes the
  WOTS encoding. Signatures would no longer be FIPS 205 / BIP 363
  signatures, so not applicable.
- **Verifying the signature before release**: RFC 9814 and Genêt 2023 say
  it does not stop the grafting attack on its own (a faulty signature
  still verifies). As one more layer behind the recomputation it is on
  the `slh-hardening` branch; here the signer does not verify its own
  signatures.

### Sources

- Li, Yan, Liu, Yao, He, Wen, Xue. *Fault Attack Countermeasures for
  SPHINCS+: WOTS+ with Checksum Segmentation and Subtree Root Children
  Caching.* TCHES 2026(3), 1-23. doi:10.46586/tches.v2026.i3.1-23.
- Wagner, Schink, Streit, Klein, Freud. *Laser Fault Injection Attack on
  the eXtended Merkle Signature Scheme (XMSS).* BSI, 2024; IACR ePrint
  2025/2096.
- Bozzato, Focardi, Palmarini. *Shaping the Glitch: Optimizing Voltage
  Fault Injection Attacks.* TCHES 2019(2), 199-224.
- Saß, Mitev, Sadeghi. *Oops..! I Glitched It Again! How to Multi-Glitch
  the Glitching-Protections on ARM TrustZone-M.* USENIX Security 2023;
  arXiv 2302.06932.
- Moro, Dehbaoui, Heydemann, Robisson, Encrenaz. *Electromagnetic Fault
  Injection: Towards a Fault Model on a 32-bit Microcontroller.* FDTC
  2013; arXiv 1402.6421.
- Wang, Yu, Qu, Zhang, Li, Zhang, Gu. *Mind the Faulty Keccak: A Practical
  Fault Injection Attack Scheme Apply to All Phases of ML-KEM and ML-DSA.*
  IEEE TIFS; IACR ePrint 2024/1522.
- Castelnovi, Martinelli, Prest. *Grafting Trees: a Fault Attack against
  the SPHINCS framework.* PQCrypto 2018, LNCS 10786, 165-184; ePrint
  2018/102.
- Genêt, Kannwischer, Pelletier, McLauchlan. *Practical Fault Injection
  Attacks on SPHINCS.* IACR ePrint 2018/674.
- Genêt. *On Protecting SPHINCS+ Against Fault Attacks.* TCHES 2023(2),
  80-114; ePrint 2023/042.
- Prest, Thillard. Fault attacks on SPHINCS+ and countermeasures, slides,
  IHP, 11 October 2024.
- Boy, Purnal, Pätschke, Wilke, Eisenbarth. *SLasH-DSA.* arXiv 2509.13048.
- RFC 9814, *Use of the SLH-DSA Signature Algorithm in CMS*, July 2025,
  section 5.
- BIP 363 (SHRINCS) v0.2.0, Usage Risks: Computation Faults.
