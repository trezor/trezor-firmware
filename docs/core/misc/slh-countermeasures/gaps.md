# Gaps

[Overview](index.md) · [Attacks](attacks.md) · [Recomputation](recomputation.md) · [Hardening the comparison](comparison.md) ·
[Shuffles and delays](shuffles.md) · [Counting faults](lockout.md) ·
[Around the signer](surroundings.md) · [Hardening](hardening.md) · **Gaps** · [Testing](testing.md)

What is still open: every way found to tamper with a signature in progress
that no countermeasure stops yet, or stops only in part, from the reviews
of the signer and its surroundings (December 2026). Each entry: where, who
can use it, how, why the countermeasures miss it, and what would close it.
What the reviews changed is on [Hardening](hardening.md).

## Attackers

| | who | reaches the signer through |
|---|---|---|
| **physical** | holds the device during a signature: glitch, EM, laser | the signer's own execution; nothing else |
| **coreapp** | code execution in the coreapp (a MicroPython or UI exploit) | syscalls; on T3W1 the kernel passes the coreapp's own buffer to secmon (`syscall_verifiers.c`, only probed) |
| **host** | a malicious USB host | messages to the coreapp; it does not reach the buffers |
| **kernel** | code execution in the kernel | smcalls, non-secure interrupts, the non-secure hardware configuration |

The trust model: the kernel's buffers are trusted for correctness ("the
caller buffer can be trusted, it's kernel"), the coreapp's too where the
kernel signs. Isolating the key from the non-secure world is still the
point of signing in secmon, so a leak of secret material to the kernel is in
scope. Most gaps below need **physical + coreapp**: a fault for the faulty
value, code in the coreapp to collect it or to keep the signer from
counting it.

## Summary

| id | gap | attacker | severity | what would close it | status |
|---|---|---|---|---|---|
| [G4](#g4-the-fors-public-key-compression) | FORS public key compression: the root-hash route at layer 0 | physical, 3 faults | low | none yet (with the root-hash route) | open |
| [G5](#g5-fors-indices-decoded-once) | FORS indices decoded once | physical, 3 faults | low | none: three faults and a 1/k alignment for what another digest's signature reveals | documented |
| [G15](#g15-the-benchmark-interface-is-not-a-production-interface) | the benchmark takes the key, PK.root and the cache from the caller | coreapp | high, if it shipped | a production interface | requirement (a production build with it no longer compiles, H22) |
| [G21](#g21-minor-platform-items) | CRS non-secure; MPCBB, flash SECBB, GPDMA attribution not locked | kernel | low | defence in depth | open |
| [G23](#g23-known-open-routes) | the root-hash route (3 faults), step boundaries, side channels | physical | - | - | open (known) |
| [G24](#g24-the-final-verification-compares-32-bits) | the final verification compares the root through a 32-bit fold, not all n bytes | physical | low | the n bytes compared as a word | documented |
| [G26](#g26-wotsc-counter-choice) | WOTS+C: the first acceptable counter is not checked, the verifier accepts any; a fault on counter c0 in both passes makes a key sign one root twice | physical, 2 faults (Bonsai, leanSPHINCS) | high (those sets) | none yet: a design decision | open |
| [G27](#g27-open-items-of-the-review) | interleaved mode never reads the memory check; `SLH_DEFINES` reaches the C signer only; Rust ignores `SLH_FAULT_LIMIT` and an explicit `SLH_R_TWICE`; production requires neither the final verification nor the mask; secmon SysTick against the I2C driver's same-priority exclusion | various | medium to low | listed | open |
| [G29](#g29-open-items-of-the-second-review) | keygen computed once (route D); decode-twice checks the decoded positions, not the copies used (E); R grinding trusts pass 1's candidate (F); the RAMCFG interrupt routed non-secure; the stack scrub test blind to the entry's frame; the HASH guard one way | various | medium to low | listed | open |
| [G30](#g30-what-the-hardening-leaves-open) | what the hardening measures leave open (interleaved mode, a skipped count, the memory check's reach, the store's provisioning, RNG recovery, TAMPPRIV, public defines) | various | low to medium | listed per item | open |

### G4: the FORS public key compression

**Where.** `slh_steps.c` (the last FORS unit's `slh_t_*`) and the verifier
(`slh_sign.c`), the same loop, always at the end of the pass's FORS units:
the FORS shuffle does not move it.

**The issue.** Three deterministic faults (pass 1, pass 2, the verifier)
make the bottom layer's WOTS key sign a wrong FORS public key: the
root-hash route at layer 0. It needs an honest signature through the same
bottom leaf: about 2^63 for 128s, 2^20-2^23 for leanSPHINCS-160 and Bonsai,
and with [H2](hardening.md#h2-r-derived-twice) open, grinding offline.

**Status.** Open, with the root-hash route; [H2](hardening.md#h2-r-derived-twice)'s fix removes the cheap
variant.

### G5: FORS indices decoded once

**Where.** `slh_steps.c` (the FORS unit) and `slh_sign.c` (the verifier)
decode the FORS leaf indices with `bits()`, once; the digits and positions
have a second decoding (`SLH_DECODE_TWICE`), the FORS indices do not.

**The issue.** Three faults, and the two passes' independent FORS orders
lining up (about 1/k), reveal one FORS secret at an index the digest did
not choose: about what a signature on another digest reveals.

**Status.** Documented, no countermeasure: three faults, an alignment of
the two passes' orders (about 1/k) and the result is about what a signature
on another digest reveals anyway.

### G15: the benchmark interface is not a production interface

`slh_secure_bench.c` takes SK.seed, SK.prf, PK.seed and PK.root from the
caller's work buffer (`key_load`) and writes keys back (`key_store`), and
checks the caller's top cache against the caller's PK.root. A production
interface that only moved SK into secmon would let a caller pass a fake
PK.root' with a cache of its own: the check is circular, every check passes
against PK.root', and since H_msg takes PK.root', grinding it chooses the
FORS instance and leaves a signature opens (a FORS budget broken by
fresh signatures of one message). The stepped interface also signs the raw
message for the SHRINCS, Bonsai and leanSPHINCS sets, without the scheme's
framing.

Requirements: secmon holds SK and PK.root; the cache is checked against
secmon's PK.root (or kept in secmon); only the schemes' entry points (with
their framing) are exposed; the message is given once and hashed into the
session.

A production build that includes the benchmark interface no longer compiles: [H22](hardening.md#h22-the-benchmark-interface-refused-in-production).

### G21: minor platform items

CRS is non-secure (it trims HSI48, the RNG's kernel clock; the RNG's clock
error detection covers gross errors). The MPCBB, flash SECBB and GPDMA
attributions are not locked (secure-write-only: defence in depth). Open.

### G23: known open routes

The root-hash route (three faults on a layer root's hash, both passes and
the verifier: [Attacks](attacks.md)), the step boundaries as a trigger
([Around the signer](surroundings.md#step-boundaries-are-a-trigger)), and
side channels (no evaluation yet).

### G24: the final verification compares 32 bits

**Where.** `slh_steps.c` `verify_word` returns `~fold_root(root)` and
`final_check` compares it with `~fold_root(pk_root)` (FNV-1a over the n
bytes, 32 bits); Rust `core.rs` `verify_fold` the same.

**The issue.** The fold was chosen so that one skipped comparison cannot
release (the verdict is data-dependent and enters the token), but it
compares 32 bits: a faulty signature whose root differs from PK.root in
any of the n bytes passes with probability 2^-32 instead of 2^-8n. Under
the lockout that is nothing in practice; it is still less than the
verification claims. Found by Codex.

**Status.** Documented, no countermeasure: a faulty signature slips through
with probability 2^-32, against an attack that already needs a fault per
attempt and is bounded by the lockout.

The release token's own fold, which could cancel, is fixed: [H19](hardening.md#h19-the-release-tokens-parts-ored-then-encoded-positively).

### G26: WOTS+C counter choice

**Where.** `slh_sign.c` (the grind: the first counter whose digits sum to
the target; the verifier recomputes the encoding at the signed counter
only), Rust `core.rs` the same; Bonsai, leanSPHINCS-128 and -160.

**The issue.** Nothing checks that the signed counter is the first
acceptable one, and the verifier accepts any acceptable counter. The grind
runs unshuffled at the start of each layer unit. A fault that spoils
iteration c0 (its hash, its sum or its compare) in both passes makes both
pick c1: the unit digests agree, the final verification passes, nothing
is counted, and one WOTS+C key has signed the same root with two digit
vectors. Two faults with a window of a whole hash, against three
one-cycle faults for the root-hash route. With R deterministic for these
sets the attacker learns c0 from an honest signature of the same message.
An estimate (review, not checked): grafting after one success about 2^56
hashes (leanSPHINCS-160) to 2^62 (Bonsai); with a third counter (four
faults) about 2^37-2^42.

**Status.** Open: a design decision (for example the signer checking
again, a second way, that no counter below the signed one is acceptable;
or the counter search shuffled or delayed).

### G27: open items of the review

- **Interleaved mode and the memory check.** The windows open and close,
  but only the whole-signature final check reads them: in
  `SLH_REDUNDANCY_INTERLEAVED` an ECC flag neither refuses nor counts (C
  and Rust).
- **`SLH_DEFINES` reaches only the C signer.** The Rust build reads
  `SLH_DEFINES_SECURE`; one image can hold a C signer with the store and a
  Rust one without, or two redundancy modes. A name without `=value` is
  defined for C and dropped by Rust.
- **Rust switch derivation.** `FAULT_LIMIT`, `FAULT_LIMIT_PERSISTENT` and
  the jitter bits are constants; an explicit `SLH_R_TWICE=1` for 128s and
  SHRINCS is ignored; `SLH_FINAL_VERIFY` or `SLH_MASK_OUTPUT` set where
  they cannot apply are dropped where the C stops with `#error`.
- **Production rule.** Production requires redundancy but neither the
  final verification nor the mask; `SLH_HAVE_VERIFY=0` drops both
  silently. `SLH_TEST_HOOKS` passes the `SLH_` filter and has no production
  `#error`.
- **Secmon SysTick and the I2C driver.** SysTick now runs above the secure
  I2C handlers it shares queue state with (the driver's comments assume
  the same priority): a timeout may preempt the Optiga's handler mid-update.
  Not traced to the end.
- **Benchmark only:** the glue's variant ids for Rust SHAKE and BLAKE2s
  differ from the header's (predates the branch).

### G29: open items of the second review

- **Route D: keygen once.** One fault in a leaf, a node or a surrogate at
  key generation gives a self-consistent wrong key and cache: nothing leaks,
  but signatures through the faulty node fail and count (lockout), and
  restoring from the seed gives another PK.root. Fix: build the top tree
  twice at keygen, the second time in a shuffled order, and compare.
- **Route E: decode-twice checks `pos`, not the copies used.** `pass_pos`
  copies tree and leaf out and then checks only the decoded positions; a
  fault on the copies (the same in all three computations) needs three
  faults, not the six the docs claim. Depends on the compiled code. Fix:
  re-derive (tree, leaf) after the unit and compare with what it used.
- **Route F: R grinding trusts pass 1's candidate.** One fault rejecting
  candidate c0 in pass 1 gives a valid signature under the next candidate,
  uncounted: no one-time key reused, weak steering for leanSPHINCS-160.
  Fix: `r_again` checks that no candidate below the used one is acceptable
  (about one more grind).
- **The RAMCFG interrupt is routed to the non-secure world** (`tz_init.c`
  targets every IRQ non-secure and takes back only GTZC, GPDMA1 channel 12,
  TAMP and the Optiga I2C): a kernel that enables it learns when an ECC
  error happens during a window (an oracle for a laser), and the line stays
  asserted (the kernel cannot clear RAMCFG). Fix: `NVIC_ClearTargetState
  (RAMCFG_IRQn)` (HASH and RNG for hygiene).
- **The stack scrub test is blind to the entry's frame**
  (`stack_scrub_unicorn.py` checks below `slh_bench_local`'s frame); the
  static helpers inlined into it keep keys in that frame. Fix: noinline the
  helpers or scrub from the caller's SP.
- **The HASH guard works one way:** the signer refuses other HASH users
  while it runs, but nothing refuses the signer while secmon's boot-image
  hash is mid-way (the kernel can only spoil its own check).
- **[H18](hardening.md#h18-integration)'s wording:** the display syscall is in every build, not only with
  `USE_SLH_BENCH` (harmless).

### G30: what the hardening leaves open

The measures on [Hardening](hardening.md) leave these parts open, each
named in its entry:

- **Masked release and R derived twice in the interleaved mode** ([H1](hardening.md#h1-masked-release), [H2](hardening.md#h2-r-derived-twice)): that
  mode has no final verification to gate a release or fold a difference
  into (see also G27).
- **SK.prf faulted where the caller loads the key** ([H2](hardening.md#h2-r-derived-twice)): both
  derivations of R read it; a check value over the key at load is a
  production interface requirement (G15).
- **A skipped count itself** ([H3](hardening.md#h3-the-lockout-read-throughout)): the increment of `g_faults`, or the
  call that counts, leaves nothing for a later read to see; the Optiga's
  replies need response protection (a shielded connection) against someone
  on the I2C bus who answers 0.
- **The memory check's reach** ([H5](hardening.md#h5-memory-check-windows)): T3T2's secmon runs from SRAM3 (ECC
  off); three or more flipped bits in one word and registers are not
  covered; the check has not been seen working on a device (it rests on
  ST's errata text); SRAM2 ECC on rests on the option-byte polarity, to be
  confirmed in RM0456; the RAMCFG interrupt's target (G29).
- **The persistent store's provisioning** ([H9](hardening.md#h9-the-persistent-stores-pending-marker)): the access conditions of
  0xE123 and 0xF1E0 (production provisioning, as for the PIN counters) and
  response protection; cancels count where `SLH_COUNT_REFUSALS` is on.
- **RNG recovery** ([H16](hardening.md#h16-the-rng-read-under-the-irq-lock)): a seed or clock error is waited out with a
  bound; recovery (CONDRST) is upstream work.
- **TAMPPRIV** ([H14](hardening.md#h14-tamper-configuration-secure)): not set yet, and the tamper setting is skipped if
  the tamper clock does not start (secmon ignores that result).
- **SLH defines public** ([H18](hardening.md#h18-integration)): only `SLH_*` names are accepted, but the
  defines still reach every downstream library.

## Cost

The measured cost of each countermeasure (flash, time, the attack it
closes): [cost](cost.md).
