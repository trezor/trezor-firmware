# Attacks and their cost

[Overview](index.md) · **Attacks** · [Recomputation](recomputation.md) · [Hardening the comparison](comparison.md) ·
[Shuffles and delays](shuffles.md) · [Counting faults](lockout.md) ·
[Around the signer](surroundings.md) · [Hardening](hardening.md) · [Gaps](gaps.md) · [Testing](testing.md)

## In short

The attacker we defend against is dedicated. They have the device and as
much time as they want, they can open the package, and they own lab
equipment from a $50 waveform generator up to a $100,000+ double-laser
station. What they want is a forged signature. The secret key itself does not
leak from an SLH fault: what leaks is a WOTS key that signed two different
roots, and that is enough to graft a tree and forge (see
[the overview](index.md#the-attack-in-one-picture)).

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
are the closest.

Two things matter more than the rates.

- **Timing.** EM and voltage faults hit one instruction (a window of
  about one cycle). A laser bit flip in a stored value works whenever the
  value sits in memory: Wagner et al. had a window of 2.5 s.
- **Determinism.** A skipped loop or a skipped permutation gives the same
  wrong value every time for the same inputs (Wang et al.). So does a bit
  flipped at a fixed address. Recomputation catches a fault only when the
  two computations come out different. A deterministic fault, fired at the
  same point in both passes, does not.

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

   2^35 hashes is minutes on one GPU. One faulty signature is enough
   (Castelnovi et al.: universal forgery from one; 74.5 for the whole
   WOTS key).

An afternoon in the lab for the first phase, a few hundred signatures for
the second. Every published fault defense for SPHINCS+ (Castelnovi et al.
2018, Genêt 2023, Li et al. 2026) targets phase 1, and the standards say
so:

- RFC 9814, section 5: verifying before release "is not effective for
  SLH-DSA"; redundancy "MAY be used as an effective fault-attack
  countermeasure".
- BIP 363 (Usage Risks, Computation Faults): "Implementations on hardware
  where faults are a concern MUST use fault countermeasures, such as
  computing intermediate XMSS roots twice and comparing the results, or
  comparing them against cached copies."
- Genêt 2023 and Genêt et al. 2018: redundancy is the best known
  countermeasure, at 2× the signing time; Genêt et al. suggest computing
  the two copies on different hardware.
- Prest and Thillard (PQShield, 2024): plain redundancy loses to the same
  fault repeated (100% in their proof of concept); with shuffles, a 128s
  signer's best target falls to 4.5% at 2 computations and 0.2% at 3. Our
  [shuffles](shuffles.md) follow them.

### Our signer against the same attacker

| attack | what it has to beat | what it costs | state |
|---|---|---|---|
| one blind glitch (Li et al.) | [recomputation](recomputation.md) | nothing gets out: a single faulty computation never matches its recomputation | closed |
| skip the comparison (Bozzato, μ-Glitch) | [verdict words, infective release, copy check, release token](comparison.md) | no single glitch of 1-8 instructions and no pair of one-instruction skips releases (simulated); a third skip still has to beat the [final verification](recomputation.md#the-finished-signature-verified) | closed for 1-2 skips; 3 skips: [3 skips plus a corrupted block](#three-faults-and-a-corrupted-block) |
| the same random fault in both passes | [shuffles](shuffles.md), the levels above a tree's parts hashed twice | about 0.03% of fault pairs land on the same work instead of 88.6% (0 of 1,000 measured); misses are counted | reduced about 3,000× |
| skip the final verification | [the verification's verdict as two folds](recomputation.md#the-finished-signature-verified) | was **one** skipped instruction (found by the final step's simulation, now fixed): now no glitch of 1-8 instructions and no pair of one-instruction skips sets the release token on a signature that does not verify (simulated) | closed for 1-2 skips |
| the same deterministic fault in pass 1, pass 2 and the verifier on the WOTS digits or the leaf positions | [both decoded a second way](#deterministic-faults-in-every-computation), a difference counted | six coordinated faults (the fault and a skipped check, in each of the three) | reduced: 3 → 6 faults |
| **the same deterministic fault in pass 1, pass 2 and the verifier on a root hash** | the lockout, and timing jitter | three one-instruction faults at fixed offsets; see [below](#deterministic-faults-in-every-computation) | **open** |
| a laser bit flip in a WOTS digit, both passes and the verifier (Wagner) | [SRAM2 ECC, its flags read over the signature](surroundings.md#memory-errors) | a single flip is corrected, a double one refuses the signature and counts a fault; three or more bits in one word, or registers | closed on T3W1, T3B1, T3T1; **open** on T3T2 (its secmon RAM is SRAM3) and T2T1/T2B1 (no SRAM ECC) |
| calibrate on the device | [lockout](lockout.md): 3 detected faults a boot; persistent 10 a wipe (off) | without the persistent count: a reset every 3 detections, unlimited tries; a missed shot is not even detected if the attacker cuts the power before the comparison | **open in production** until the persistent count is provisioned and an attempt is counted when it starts |
| skip the message digest (Wang Attack 3) | nothing needed | it signs a different digest: random or fixed, as if another message had been signed; a stateless scheme allows that | harmless |

### What the papers ask of us

In order of value (each needs its security evaluation first):

1. **Persistent lockout on in production, counting attempts.** Every row
   above that is open becomes a bounded number of tries per device. It
   needs the Optiga counter provisioned ([Pending](index.md#pending)), and
   an attempt recorded when a signature begins and cleared when it ends
   cleanly (as the PIN counter does), or cutting the power before a
   comparison keeps a missed shot uncounted.
2. **A verifier that a deterministic fault cannot follow.** The final
   verification runs the same hash code on the same inputs as the signer,
   so the same skip gives the same wrong node. Ways to break that, cheapest
   first: verify in another implementation (HASH peripheral against software
   SHA-256, or the other Keccak build); check that every hash ran
   completely (Wang et al.'s loop counter: the permutation returns its
   round count and the caller checks it); refuse outputs that only a
   skipped permutation can give (the padded input, the empty state).
3. **Root nodes computed a third time, at a random moment** (listed under
   [what remains](shuffles.md#what-remains)), or a random delay before each
   root and before the verification. μ-Glitch measured that a random delay of
   0-9 cycles makes a two-fault attack 100× harder. Our
   [random delays](shuffles.md#random-delays) are off. They were turned
   off against an attacker who triggers on patterns, so the decision
   needs another look against attackers who fire several faults at fixed
   offsets.

Done: the [verification's verdict](recomputation.md#the-finished-signature-verified)
no longer falls to one skipped instruction; the signer reads
[SRAM2's ECC flags](surroundings.md#memory-errors) over every signature; the
WOTS digits and the leaf positions are decoded a second, different way in
the signer and in the verifier ([below](#deterministic-faults-in-every-computation)).

## In depth

### Deterministic faults in every computation

Three computations of a layer run unshuffled at a fixed point of its unit
in both passes, and the final verification repeats each of them with the
same code on the same inputs (found by an independent review of the code):

- **The WOTS digits** (`wots_digits`, C `slh_sign.c`, Rust `core.rs`): pure
  arithmetic on the root below, at the start of the unit, before any
  shuffle or random draw. One skipped shift of the checksum (for 128s
  `csum <<= 4`) moves a checksum digit down: a chain value below the
  honest one is released, the leak one signature suffices for. One early
  exit from a digit loop lowers a message digit.
- **The leaf positions** (`pass_pos`, the verifier's `parse_positions`):
  one skipped store leaves a position 0 and the key signs a foreign root.
- **The root hash**: the last hash of each layer's tree, at the end of the
  unit; shuffling changes the order of the leaves, not that hash, and the
  unit takes the same time in any order.

The digits and positions are now decoded a second, different way in both
signers and the verifier, and a difference is counted as a fault and
refuses (`digits_diff`, `positions_diff`): one bit at a time from the
message or the encoding, the checksum digits straight from the sum without
the shift (WOTS) or the sum checked (WOTS+C), the whole index read again
and walked layer by layer. A repeated fault there now needs a second fault
in each of the three computations, six in all. (WOTS+C, Bonsai and
leanSPHINCS, copied the value once into its encoding's input: three faults
until [H32](hardening.md#h32-the-wotsc-encoding-hashed-again) hashed the accepted encoding again.) Cost: about 0.15 ms per
signature (estimate), about 300-400 B per signer. The route through the
root hash took three faults; since [H29](hardening.md#h29-every-level-of-a-shuffled-tree-hashed-twice) each pass makes a root's last
hash twice and compares (a layer's root below the top, the FORS public
key, a pruned level's hash), so steps 1 and 3 below each take two faults
that agree: five in all. The route as it was found:

1. Skip the permutation, or the loop that absorbs the children, in the
   root hash of layer L in pass 1. The root comes out wrong but
   predictable (Wang et al., Attacks 1-3).
2. Layer L + 1's WOTS key signs that wrong root.
3. The same skip in pass 2 gives the same wrong root and the same WOTS
   signature, so the unit digests agree.
4. The same skip in the verifier, on layer L's root, gives the same wrong
   root. Layer L + 1's signature checks out against it, and the rest of
   the path reaches PK.root. The signature is released.

What it costs the attacker:

- **Faults**: three one-instruction faults per attempt then, five now. Per shot, the
  papers measured 12-89% (Wang et al., per Keccak attack and chip) and
  45% (μ-Glitch, a single skip). Per attempt that is 0.2% to 70%.
- **Timing**: each shot sits a fixed time after a step boundary. The step
  boundaries are visible from outside: the progress redraw, and a power
  trace ([step boundaries](surroundings.md#step-boundaries-are-a-trigger)).
  What remains is interrupt jitter across the unit's 0.1-0.6 s, against a
  window of about one cycle (6 ns at 160 MHz). An attacker who triggers on
  the power pattern of the root hash itself does not see that jitter.
- **Detections**: a hit in one pass and not the other is detected and
  counted, and so is a hit in both passes that the verifier misses. A shot
  with no effect is free.
- **What one success gives**: phase 1 is done. A WOTS key of layer L + 1
  has signed two roots. Phase 2 needs honest signatures until one goes
  through the same key (about 2⁹ for the top layer of 128s), phase 3
  about 2^35 hashes; neither needs another fault.

With the persistent count off, three detections cost a reset and the
attacker keeps going. With it on, after 10 detections the device must be
wiped, and the wipe destroys the key under attack. Whether 10 is enough
depends on the per-shot rate p. Roughly half of the attacker's terminal
outcomes are detections at p = 0.5, and nearly all at p = 0.2. The
attacker likely succeeds before 10 detections at p ≥ 0.5, and has about a
20% chance at p = 0.2.

The routes through the digits and positions cost the same three faults
with less jitter. Abort before detection lowers the count further: a digit
fault changes the number of chain steps, which a power trace shows, so an
attacker who sees that the pass-2 shot missed cuts the power before the
comparison, and no detection is counted (the count goes up only when a
comparison fails). Only misses in the verifier are then likely to be
counted: with the persistent count of 10, the chance of success before it
locks is 1 - (1 - p)^10, about 72% at p = 0.12 and 89% at p = 0.2.

An independent review of the code confirmed these routes; the
[fault simulation](testing.md) does not cover them yet: its campaigns start
from one corrupted unit in pass 2 or from the final step, not from the
same fault in every pass. A 2026
paper on matched-fault replay in SHAKE-based SPHINCS+ (Internet of
Things, doi:10.1016/j.iot.2026.102099) is likely on this topic; not yet read.

### Three faults and a corrupted block

The route the final verification closes (see
[recomputation](recomputation.md#the-finished-signature-verified)): a block
corrupted as it is written plus three skipped digest updates. The
verification refuses it, because the corruption is random and the
verifier recomputes the true value. Beating the verification as well takes a
fourth fault that makes the verifier accept. μ-Glitch measured four
coordinated faults at 3 × 10⁻⁷ an attempt on NXP parts.

### Laser bit flips in stored values

Wagner et al. flipped one bit of the WOTS chain-length array on the stack
of an XMSS verifier, and the forged signature verified. In a signer, the
same flip in a WOTS digit cuts a chain short and releases a chain value
below the signed one: the same leak as a wrong root. Against our signer:

- the passes recompute the digits into their own array, but at the same
  stack address, and a laser does not care when the value was written:
  one shot per pass;
- the verifier computes its own digits: a third shot;
- shuffles do not move the array.

The signer's session and stack are in SRAM2 on T3W1 and D002 (secmon,
`0x300C0000`) and in the T3B1, T3T1 and D003 kernels. The option bytes
(`option_bytes.c`) set only `FLASH_OPTR_SRAM3_ECC`, and these bits disable
ECC when set (the U5 HAL: `OB_SRAM2_ECC_ENABLE` is 0), so SRAM2's ECC is on;
the boardloader checks the option bytes on every boot. ECC corrects a
single flipped bit; a double flip it only flags, and nothing read the flag
until the signer did ([memory errors](surroundings.md#memory-errors)).
Not covered: T3T2 (its secmon RAM, `0x300A8000`, is SRAM3, ECC off),
T2T1 and T2B1 (the STM32F4 has no SRAM ECC), three or more bits in one
word, and registers (a laser cannot place a flip in a register file as
easily as in an SRAM array).

### Bus faults on constants

Moro et al. found that an EM pulse corrupts words as they come over the
flash bus, pulling them toward the bus's precharge value, often all ones.
Our verdict and mode words (`0x5AC3A53C` and the rest) have balanced bit
patterns and are compared with computed words, so a literal pulled to
all ones or all zeros matches nothing the signer computes.

### Evaluated, not adopted

- **Subtree root children caching, SRCC** (Li et al.): the signer keeps
  the roots of the layer below the cached top tree (8 KB for 128s), so a
  faulty root is found by lookup. We cache the top tree and check its path
  against PK.root ([cached top tree](surroundings.md#the-cached-top-tree));
  SRCC's extra 8 KB does not fit the secmon RAM next to the session.
- **WOTS+ with checksum segmentation, WOTS+CS** (Li et al.): changes the
  WOTS encoding. Signatures would no longer be FIPS 205 / BIP 363
  signatures, so not applicable.
- **Loop unrolling, blacklists, time checks** (Wang et al.): see item 2
  of [what the papers ask of us](#what-the-papers-ask-of-us).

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
