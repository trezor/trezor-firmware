# Gaps

[Overview](index.md) · [Attacks](attacks.md) · [Recomputation](recomputation.md) · [Hardening the comparison](comparison.md) ·
[Shuffles and delays](shuffles.md) · [Counting faults](lockout.md) ·
[Around the signer](surroundings.md) · **Gaps** · [Testing](testing.md)

Every way found to tamper with a signature in progress, from three reviews
of the signer and its surroundings (December 2026): the signer's side
effects on the firmware and the firmware's on the signer, then a deep dive
along four lines (the interface and sessions, TrustZone and the hardware,
fault injection, the Rust signer and its glue). Each gap: where it is, who
can use it, how, why the existing countermeasures miss it, the fix and its
cost. The fixes are on the branch `slh-hardening`, each a switch where it is
a countermeasure, so its cost can be measured and the countermeasure left
out of a build that does not want it.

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

| id | gap | attacker | severity | fix (switch) | status |
|---|---|---|---|---|---|
| [G1](#g1-units-released-before-the-final-verification) | units released to the caller before the final verification; abort counts nothing | physical + coreapp | high | masked release (`SLH_MASK_OUTPUT`) | fixed on the branch |
| [G2](#g2-r-derived-once) | R derived once: one fault gives a valid signature with a predictable R | physical (+ chosen messages) | high (leanSPHINCS, Bonsai), low (FIPS sets, SHRINCS) | R derived again in pass 2 (`SLH_R_TWICE`), on where leanSPHINCS or Bonsai is built | fixed on the branch |
| [G3](#g3-the-lockout-is-one-branch) | the lockout is one branch at begin | physical | medium-high | lockout read at every step and folded into the token (`SLH_HARDEN_LOCKOUT`) | fixed on the branch |
| [G4](#g4-the-fors-public-key-compression) | FORS public key compression: the root-hash route at layer 0 | physical, 3 faults | low | none yet (with the root-hash route) | open |
| [G5](#g5-fors-indices-decoded-once) | FORS indices decoded once | physical, 3 faults | low | none: three faults and a 1/k alignment for what another digest's signature reveals | documented |
| [G6](#g6-a-message-changed-at-every-step) | a message changed at every pass-2 step keeps mismatches uncounted | physical + coreapp | medium | the message checked at every step | fixed on the branch |
| [G7](#g7-the-ecc-window) | **the ECC flags are never set on the STM32U5 without their interrupt enables (erratum)**: the memory check sees nothing; the flags also cover all of SRAM2 for the whole session, others clear them, any corrected bit counts | physical; any code; natural | high | SEIE/DEIE set during each operation's window (vector off), what it saw kept by the session | fixed on the branch |
| [G8](#g8-caller-changes-counted-as-faults) | a caller who changes the message or the released units is counted as an attacker | coreapp (denial of service) | medium | changes told apart from faults, refused uncounted | fixed on the branch |
| [G9](#g9-a-swapped-top-cache-is-counted) | a top cache swapped between the passes is counted | coreapp (denial of service) | medium | the cache's path checked again before counting | fixed on the branch |
| [G10](#g10-the-rust-signer-and-the-fault-counts) | the Rust signer neither persists nor shares the fault count | physical | medium | the glue's platform calls the C counters | fixed on the branch |
| [G11](#g11-the-persistent-fault-store) | the persistent store: a power cut evades it, a failed reset is ignored, its counter is not protected, cancels count | physical + coreapp | medium | counted before the signature, cleared after (two counters); reset checked; access conditions set | fixed on the branch (optional hardening) |
| [G12](#g12-waits-without-a-timeout) | HASH and RNG waits without a timeout | physical, kernel | low (hang) | bounded waits, an uncounted refusal | fixed on the branch (HASH); RNG upstream |
| [G13](#g13-rust-whole-signature-modes-write-to-the-caller) | the Rust signer's whole-signature modes write unchecked output to the caller | physical + coreapp | medium (non-default modes) | refused in a production build | fixed on the branch |
| [G14](#g14-r-left-after-a-refused-begin) | a refused C begin leaves R in the caller's buffer | - | informational | wiped | fixed on the branch |
| [G15](#g15-the-benchmark-interface-is-not-a-production-interface) | the benchmark takes the key, PK.root and the cache from the caller | coreapp | high, if it shipped | a production interface | requirement |
| [G16](#g16-abandoned-sessions) | an abandoned session keeps SK.seed in RAM | physical, kernel | medium | ended on lock, wipe, suspend, 5 s idle | fixed on slh-suite |
| [G17](#g17-tamp-is-non-secure) | TAMP left non-secure: the kernel can switch tamper detection off | kernel + physical | medium | TAMPSEC, TAMPPRIV | fixed on the branch (upstream code) |
| [G18](#g18-secure-systick-can-be-masked) | the kernel can mask secure SysTick: no random delays, no idle timeout during a step | kernel + physical | medium | secure SysTick above every non-secure priority | fixed on the branch (upstream code) |
| [G19](#g19-the-rng-under-non-secure-re-entry) | a non-secure interrupt can drain the RNG under the signer | kernel | low-medium | RNG smcalls refused during an operation | fixed on the branch |
| [G20](#g20-secure-fp-registers) | secure FP registers visible to a non-secure interrupt (FPCCR.TS = 0) | kernel | low | checked: only the public tree index passes through d8; FPCCR.TS = 1 is the platform's fix | checked |
| [G21](#g21-minor-platform-items) | CRS non-secure; MPCBB, flash SECBB, GPDMA attribution not locked | kernel | low | defence in depth | open |
| [G22](#g22-integration-items) | syscall numbers moved in every build; SLH defines leak to every library; benchmark-only items | - | low | appended; private defines | fixed on the branch |
| [G24](#g24-the-final-verification-compares-32-bits) | the final verification compares the root through a 32-bit fold, not all n bytes | physical | low | none: 2^-32 a faulty signature, against the attack's cost | documented |
| [G23](#g23-known-open-routes) | the root-hash route (3 faults), step boundaries, side channels | physical | - | - | open (known) |

## Release and faults

### G1: units released before the final verification

**Where.** `slh_steps.c` `run_unit_checked` writes every unit of the second
pass to `s->sig + place` once it matches its first-pass digest;
`final_check` gates only the length `slh_sign_finish` returns;
`slh_sign_abort`, a finish before the last step and the idle timeout count
nothing (without `SLH_COUNT_REFUSALS`) and do not wipe a caller's buffer.
Rust: `steps.rs` `run_unit_checked` (`dst.copy_from_slice`), `finish_inner`,
`abort`. The glue and the benchmark pass the coreapp's buffer: on T3W1 the
kernel forwards it to secmon.

**The issue.** In the per-root mode (the default: per-unit digests of pass 1,
no signature in RAM) a unit that agrees with its first-pass digest is
released at once. The final verification (`SLH_FINAL_VERIFY`) is the only
countermeasure against a fault both passes repeat (a deterministic fault on
their common inputs) and against the block route (a corrupted block and
three skipped digest updates): it is what [Counting faults](lockout.md)
counts and what makes those routes "closed". But it runs at the last step,
after every unit is in the caller's memory. A coreapp under the attacker's
control reads the faulty unit when its step returns and then aborts (or
begins another signature, or lets the idle timeout end it): the final
verification never runs, nothing is counted, and the attacker retries
without a limit. Li et al. needed about 2^9 queries for a forgery at a
16.2 % glitch rate ([Attacks](attacks.md)); the lockout (3 a boot, 10
persistent) is what keeps that out of reach, and this gap bypasses it.

**Which redundancy mode helps.** None without the signature in RAM:

| mode | what reaches the caller before the final check |
|---|---|
| signature (`SLH_REDUNDANCY_SIGNATURE`) | pass 1 whole, unchecked (the C benchmark stages it in `g_checked_sig`: a signature of RAM; Rust writes it to the caller, [G13](#g13-rust-whole-signature-modes-write-to-the-caller)) |
| signature-hashed | pass 2 whole, before the comparison of the two passes' hashes |
| per-root (default) | every unit, checked against its pass-1 digest, before the final verification |
| interleaved (per step) | every unit, checked against its in-step twin, before the final verification |

Counting every refusal (`SLH_COUNT_REFUSALS`, abort and an early finish
included) with the persistent store bounds the attacker to the limit (10
faulty units before a wipe), but counts a user's cancel as an attack and
still hands out the first faulty units.

**Fix: masked release (`SLH_MASK_OUTPUT`, Rust `mask-output`; on by
default in the per-root mode).**

- **The mask.** Every byte the signer writes to the caller's buffer, R and
  each unit, is XORed with a keystream: block b of a key is SHA-256(key ‖
  b), b the block of the byte's offset in the signature (not its address
  or the order of writing: the FORS units are shuffled and the caller may
  move its buffer between steps). The key K_m = SHA-256(K ‖ PK.root), and
  K = SHA-256(32 RNG bytes ‖ a count of sessions since boot ‖ SK.prf): never
  a value the caller knows (a skipped draw still leaves SK.prf and the
  count; the seed buffer starts as poison, not zeros) and never the same
  twice in a boot. Each offset is written once per session, so the buffer
  is a one-time pad: nothing of a unit, nor of the difference between a
  faulty and a correct one, shows.
- **The copy check** (`SLH_HARDEN_COPY`) unmasks what it wrote back into the
  unit buffer, generating the keystream again with another poison, and
  hashes that: a skipped generation on either side does not agree with
  the other.
- **The final verification** reads the buffer through the keystream: each
  part (R, a FORS tree's secret and path, a layer's WOTS signature, its
  path) unmasked into the session's unit buffer just before the verifier
  uses it (`verify_root`'s `slh_unmask`, Rust `SigReader`); it keeps the
  root it computed.
- **The release**, in the last step (finish is a call the caller times):
  the buffer unmasked with SHA-256(K ‖ the root the verification
  computed). That key equals K_m only if the root is PK.root, so a skipped
  check (the root stays at ~PK.root) or a signature that does not verify
  comes out as keystream noise, not as a faulty signature: the release is
  gated by value, not by a branch. K is wiped with it.
- An abort, a refusal, the idle timeout or a crash leave the caller a
  one-time pad and wipe K with the session.
- **Not covered:** the interleaved mode has no final verification, so the
  mask would gate nothing (`SLH_MASK_OUTPUT` needs the per-root mode); the
  whole-signature modes stage the signature in RAM in the C benchmark and
  are refused on a device by the Rust glue (G13).
- **Tests:** the buffer between steps and after an abort is a pad (no more
  bytes agree with the signature than chance), a faulty signature past a
  skipped refusal comes out as noise, a good one whole
  (`test_slh_sign` `mask_test`, `tests/faults.rs` `masked_release`); with
  the release keyed by K_m instead of the root's key the noise case fails.
  The fault simulation compares the masked unit.

Cost: three passes of the keystream over the signature (masking as units
are written, unmasking for the final verification, the release): about
740 SHA-256 compressions for 128s (7,856 B), against the signature's ~4
million with redundancy; 64 bytes of session (K, K_m) and the root. Measured:
[cost](#cost).

### G2: R derived once

**Where.** `slh_steps.c` `steps_digest`: `prf_msg` (or Bonsai's
`zip_rnd_begin`) into a stack buffer, once; pass 2 takes R from the session
(`steps_redigest`), the verifier from the signature. The comment above
`steps_redigest` records the choice: "a fault on it before the digest gives
a valid signature with another randomizer". Rust: `msg.rs` `RBase::begin`
(`r0` starts zero, so a skipped `prf_msg` gives R = 0).

**The issue.** One deterministic fault at the start of a signature (the
`prf_msg` call, its copy out, the absorption of SK.prf or of the message)
makes R a constant (stale stack, zeros) or a value the attacker computes
(H(opt_rand, M)). Both passes and the verifier agree on it: a fully valid
signature, nothing refused, nothing counted, and a glitch that misses only
gives a normal signature. The moment is fixed by the request, with no delay
before it. With R known the attacker computes H_msg for any message before
it is signed, grinds messages offline and so chooses which FORS instance and
which leaves each signature opens. For the sets with few kept FORS
instances that is a forgery: leanSPHINCS-160 and Bonsai (k = 17-18,
a = 10, 2^20-2^23 kept leaves) need about 2,000 glitched signatures and
2^31-2^34 hashes to gather, 2^34-2^36 to forge. For 128s, 128f and SHRINCS
aiming every signature at one instance costs 2^45-2^66 hashes a query:
nothing in practice.

**Fix: R derived again (`SLH_R_TWICE`, Rust `r-twice`; on by default in
the whole-signature redundant modes where a set it matters for is built:
Bonsai, leanSPHINCS-160 or leanSPHINCS-128, whose small hypertrees make
steering practical (leanSPHINCS-128: 2^26 leaves, about 2^26 hashes a
query); a build of 128s, 128f and SHRINCS alone leaves it off).** At the switch to pass 2 the signer
derives R again from scratch, through its own calls: SK.prf and opt_rand
are kept in the session for it, the base (PRF_msg, or ZIP 274's keyed
state) is rebuilt, and the candidate pass 1 found (grinding) applied
again. The result is compared with the R pass 1 used and with the R the
signature holds (read through the mask, G1); the difference, as a word
that is 0 only when all three agree, enters the final check's verdict and
the release token and counts as a fault. Both derivations write into
buffers poisoned with different values, so a skipped derivation or copy
on either side does not repeat on the other. A fault must now hit both
derivations alike: the same code twice, minutes apart in a stepped
signature, with the random delays between.

- **Tests:** the first derivation skipped (host-test bit 128) is refused
  and counted; with the check off (`SLH_R_TWICE=0`, `no-r-twice`) the same
  skip releases a valid signature under the poison's R: the gap
  (`test_slh_sign` `r_twice_test`, `tests/faults.rs` `r_twice`).
- **Not covered:** the interleaved mode (its two passes' digests are
  derived back to back at begin and it has no final check to fold into);
  SK.prf faulted where the caller loads the key, which both derivations
  read (a check value over the key at load is a production interface
  requirement, G15). Drawing opt_rand in the signer (hedged signing)
  would also cover the variant where only SK.prf's absorption is skipped.

Cost: one more PRF_msg: for the SHA-2 sets an HMAC-SHA-256 over
opt_rand ‖ message, 4 compressions for a 32-byte message plus one per 64
bytes more (BLAKE2b and Keccak alike for Bonsai and leanSPHINCS); with
grinding the base is derived again, not every candidate. SK.prf, opt_rand,
the candidate and the difference in the session. Measured: [cost](#cost).

### G3: the lockout is one branch

**Where.** `slh_steps.c` `slh_sign_begin_pre`: `g_faults >= SLH_FAULT_LIMIT`
and `slh_fault_persisted() >= SLH_FAULT_LIMIT_PERSISTENT`, one branch each,
read nowhere else and not in the release token. Rust: `steps.rs`
`begin_inner`.

**The issue.** One skipped branch (or a flipped flag) at begin, at a moment
the request fixes, turns the lockout into one more glitch per attempt. The
lockout is what bounds the open root-hash route ([G23](#g23-known-open-routes))
and the attempts of G1. The fault simulator covers the second pass and the
final step, not begin.

**Fix (`SLH_HARDEN_LOCKOUT`).** The limits read as a word without a
branch (`lockout_word`: 0 while signing is allowed, all ones once the RAM
count reaches `SLH_FAULT_LIMIT` or the store's its limit), read again at
begin after the two branches, at the start of every step (a session whose
step finds the limit reached, by another signature's detections between
its steps, ends there, uncounted: those detections were counted) and in
the final check's verdict and release token, the persistent count read
again there. Tests: a locked signer whose begin branch is skipped
(host-test bit 256) still refuses; a session ends at the limit, uncounted
(`test_slh_sign` `lockout_test`, `tests/faults.rs` `lockout_read_again`).

**Not covered.** A skipped count itself (the increment of `g_faults`, or
the call that counts) leaves nothing for a later read to see; the
Optiga's reads would need response protection (a shielded connection)
against someone on the I2C bus who answers 0.

### G4: the FORS public key compression

**Where.** `slh_steps.c` (the last FORS unit's `slh_t_*`) and the verifier
(`slh_sign.c`), the same loop, always at the end of the pass's FORS units:
the FORS shuffle does not move it.

**The issue.** Three deterministic faults (pass 1, pass 2, the verifier)
make the bottom layer's WOTS key sign a wrong FORS public key: the
root-hash route at layer 0. It needs an honest signature through the same
bottom leaf: about 2^63 for 128s, 2^20-2^23 for leanSPHINCS-160 and Bonsai,
and with G2 open, grinding offline.

**Status.** Open, with the root-hash route; G2's fix removes the cheap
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

### G6: a message changed at every step

**Where.** `slh_steps.c` `run_unit_checked` and `final_check`; Rust
`steps.rs` (`msg_unchanged`). After the switch to pass 2 the message is read
only to tell whether it changed.

**The issue.** A mismatch with a changed message is not counted (a caller
that changes its message is not an attacker). A coreapp that passes another
message to every pass-2 step still gets correct units (pass 2 works from the
stored digest) and turns every glitch-made mismatch into an uncounted
refusal: unlimited retries. The benchmark's message is a constant; any
production interface that takes the message with every step is exposed.

**Fix (the independent evaluation's).** Decide "the caller changed it"
before the work that could be faulted, never after a detection: a hash
of the message taken after a mismatch to excuse it is itself a place where
one fault uncounts a detection. The message is checked against its hash
before the switch to pass 2 derives anything from it (refused there,
uncounted, if it changed) and before the final verification; the
after-the-fact exemptions are gone (`run_unit_checked`, the pass switch,
the interleaved mode's begin, the whole-signature final check), so every
mismatch after a check counts. In the per-root mode pass 2 does not read
the message at all (its digest was derived at the switch). Test: a
message changed after the switch and a pass-2 fault: counted
(`caller_changes_test`, `caller_changes`). Cost: one hash of the message at
the switch (as before) and one at the final check.

## Counting

### G7: the ECC window

**Where.** `stm32u5/slh_memory_ecc.c`; `slh_steps.c` (cleared in
`slh_sign_begin_pre`, read in `final_check`). Rust: the same hooks.

**The erratum.** ST's errata sheets for the STM32U5 (ES0595 2.2.10 for the
STM32U5Fx/5Gx of the Safe 7; ES0499, ES0553, ES0587 for the others): "SRAM
ECC error flags and addresses are updated only if interrupt is enabled"; the
single-error flag and address only with SEIE set in RAMCFG_MxIER, the
double-error ones only with DEIE or ECCNMI. ST calls it a documentation
error. The memory check polls ISR with IER at its reset value: on the Safe 7
it never sees an error, single or double. The fault simulator and the host
tests stub RAMCFG, so nothing caught it; Codex did, when asked to design the
window (December 2026). ST's workaround for polling: SEIE and DEIE set, the
RAMCFG vector left disabled in the NVIC.

**The issue.** RAMCFG's flags cover all of SRAM2: secmon's data, the
storage, Optiga and Tropic drivers; on T3B1 and T3T1 the coreapp's stack. A
stepped session keeps the window open across every call between its steps.

- A weak cell anywhere in SRAM2, corrected silently for everything else,
  refuses and counts every signature: 3 a boot lock signing, 10 with the
  store lock it until a wipe.
- The flags are cleared by any begin, refused or not, and by a one-shot
  signature run between the steps of a stepped one; `backup_ram_init`
  resets RAMCFG on resume. A double-bit flip in the open session can be
  wiped from the record.
- The RAMCFG clock is left on.

**Fix.** Each operation of the signer (a begin, every step) is a window:
`slh_memory_begin` sets SEIE and DEIE (the RAMCFG vector stays disabled in
the NVIC: nothing is taken; ECCNMI is not used, it holds until reset) and
clears the flags, `slh_memory_end` reads them and puts IER, the vector's
pending bit and RAMCFG's clock back as it found them; the session ORs what
each window saw into its word (`mem_err`), and the final check reads that
word and the current window into its verdict and the token. Nothing between
the signer's operations is seen, and nothing there (a one-shot signature,
`backup_ram_init`) can clear what a window saw. Inside a window only the
signer and secure code run on SRAM2 (the non-secure world cannot reach it),
so both a double and a corrected single error refuse and count: the
single one's natural rate is far below one in a window, and an uncounted
refusal would be a free probe of a laser's aim (the evaluation's point; an
address filter on SEAR was dropped: a second shot elsewhere steers it).
Rust: `Platform::memory_end`, the same windows in `SignSession`. Tests: an
error in a middle step's window refuses and counts, also with a one-shot
signature between the steps; flags raised between operations are ignored
(`test_slh_sign`, `tests/steps.rs` `memory_windows`).

### G8: caller changes counted as faults

**Where.** `slh_steps.c` `final_check` (`fault_detected` when the final
verification fails, without the `msg_unchanged` exemption the pass switch
has); Rust the same.

**The issue.** A caller that frees or reuses the message, or passes another
buffer to a later step (units of earlier steps stay in the old one), fails
the final verification and is counted: 3 such calls lock signing for the
boot, 10 with the store until a wipe. With `SLH_COUNT_REFUSALS` a user's
cancel counts too.

**Fix.** Told first: before the final verification the signer checks the
message against its hash and every released unit and R (read back through
the mask) against pass 1's digests (`caller_changed`); a difference is the
caller's change (or a fault the signer cannot tell from one: the block
route's changed unit), refused there, uncounted, nothing released. A
failed verification after that counts. A fault on the check can only
refuse, and an attempt that evades the count releases nothing: getting a
release and evading the count need conflicting faults in one attempt.
Tests: a buffer swapped between steps is refused uncounted; a unit
changed after its checks is refused, uncounted, nothing released.
Cost: SHA-256 over the signature and one keystream pass at the final step
(about 500 compressions for 128s).

### G9: a swapped top cache is counted

**Where.** `slh_steps.c`: the top cache is checked against PK.root at
begin; a pass-2 top unit that differs from its pass-1 digest is counted.

**The issue.** A coreapp that passes the right cache in pass 1 and another
before the pass-2 top unit makes that unit differ: counted (the message is
unchanged). 3 calls lock signing, 10 with the store force a wipe.

**Fix.** The cache is hashed at begin (`cache_sha`) and checked before the
top layer's unit is computed, in either pass; a changed cache marks the
session changed by its caller and the unit is refused before it is
computed, uncounted; a mismatch after an unchanged check counts. Test: a
cache swapped between the passes is refused uncounted. Cost: SHA-256 over
the cache (8 KB for 128s's top layer) at begin and before each top unit.

### G10: the Rust signer and the fault counts

**Where.** `core/embed/sec/src/slh_rust.rs` (`Plat` leaves `fault_detected`
and `fault_persisted` at their defaults), `rust/trezor-slh/src/platform.rs`.

**The issue.** Rust detections are not written to the store; Rust signing
ignores a persistent lockout reached by C detections; the two signers keep
separate counts in RAM, so an image with both allows 3 + 3 a boot.

**Fix.** One count, one store: the glue's platform reports a Rust
detection to the C counter (`slh_fault_note`: the RAM count and, with
`SLH_FAULT_STORE`, the store), reads the persistent count through
`slh_fault_persisted`, and sets the Rust count from the C's at every entry
(`slh_fault_detections`, `State::set_faults`), so both lockouts read the
same number. The Rust detection's own once-per-step logic stays (the C's
`g_counted` no longer drops it). Test: the other signer's detections are
counted and stored (`test_slh_sign` `fault_note_test`, both builds).

### G11: the persistent fault store

**Where.** `slh_fault_store_optiga.c`: counter 0xE123, incremented after a
detection; `g_store_failed` in RAM; reset on wipe with its result ignored;
access conditions left at the defaults.

**The issues.**

- **A power cut evades it.** The count is written after the detection; an
  attacker who cuts the power when the Optiga write starts (visible on the
  I2C bus or by EM) keeps both counts unchanged and has learned the fault
  was detected: unlimited probes at a reboot each.
- **A failed reset is ignored**: signing stays refused until the next wipe.
- **The counter's access conditions are the defaults**: no provisioning
  locks it.
- **Cancels count** where `SLH_COUNT_REFUSALS` is on.

**Fix (the store stays optional hardening, `SLH_FAULT_STORE`).** The
independent evaluation rejected the first design (two counters, "begun"
and "clean"): clean can be incremented without a clean signature (a
glitch on an abort's check, which costs nothing when it misses), and each
increment erases a past detection. The marker only charges:

- **The pending marker.** Data object 0xF1E0 (unused by the firmware)
  holds a marker written before a signature computes anything, confirmed
  by reading it back, and cleared when it ends, however it ends
  (`slh_fault_store_begin` / `_end`, around every signing operation in
  the dispatcher, for both signers). A marker the next begin finds set is
  a signature that never ended (the power cut when the counter's write
  started, a crash, a reset mid-signature): counted once, then cleared. A
  glitched clear affects only the session it ends, never a count taken; a
  power cut after a counted detection but before the clear counts it
  twice (conservative). A session ended in an interrupt (the idle timer)
  or by a lock or suspend is cleared at the next operation's entry (no
  Optiga traffic there); with none before a power-off the next begin
  counts it.
- **The reset** on a wipe is retried three times; one that does not happen
  refuses signing (the store failed) until a wipe that works.
- **Fails closed:** an unreadable or unwritable marker or counter refuses
  signing.
- **Tests:** a signature that ends leaves nothing; one that never ends is
  counted at the next begin; a detection counts; a marker no signer wrote
  counts; failed writes, counts and reads refuse; a wipe retries
  (`test_fault_store`, the store file against a model of the Optiga's
  counter and data object).
- **Not done:** the access conditions of 0xE123 and 0xF1E0. Writing Optiga
  metadata can be irreversible: production provisioning sets them as for
  the PIN counters (change only from the secure world, metadata locked),
  after review, not code that runs on a development device. The Optiga's
  replies need response protection (the paired, shielded channel) against
  someone on the I2C bus answering 0. Cancels count only where
  `SLH_COUNT_REFUSALS` is on: keep it off with the store (an aborted
  session leaks nothing under G1's mask).
- **Where it builds:** where the signer's world drives the Optiga: the
  T3W1 secmon and the T3B1/T3T1 kernels (both checked: the store's
  functions link). The `test` preset disables the Optiga on a device
  build (`disable-optiga`), and with it the store: measure it on a build
  without the preset.
- **Cost:** about 550 B of flash (T3W1 secmon; the Optiga driver is there
  anyway) and 1 B of RAM; about 115 ms a signature from the driver's estimates (begin
  reads, writes and reads back the marker: 23 + 35 + 23 ms; end writes
  it: 35 ms), two writes of the marker's NVM a signature (endurance in
  the hundreds of thousands of signatures), and the counter's write on a
  detection.

### G12: waits without a timeout

**Where.** `stm32u5/slh_hash_sha2_hw.c` `wait_flag`; `sys/rng/stm32/rng.c`
(spins on SECS and CECS without recovery).

**The issue.** A stuck HASH engine or an RNG seed or clock error mid-step
hangs the signer (fails closed, a power cycle to recover).

**Fix.** HASH: a bounded wait, an uncounted refusal. RNG: upstream code; an
issue for the firmware team (CONDRST recovery, a bounded wait).

## Interfaces

### G13: Rust whole-signature modes write to the caller

**Where.** `core/embed/sec/src/slh_rust.rs` passes the caller's buffer as
the signer's own; `steps.rs` assumes `sig` is the signer's own buffer in the
signature and signature-hashed modes (the C benchmark stages them in
`g_checked_sig`).

**The issue.** In the signature mode pass 1 is in the caller's buffer
unchecked; in the hashed mode pass 2 is, before the comparison; the caller
can also overwrite R before the last pass-1 step and have pass 2 sign under
an R of its choice.

**Fix.** A production build of the glue refuses those modes (compile
error; a benchmark build may still measure them, and the footprint CI
does);
the per-root and interleaved modes, with G1's masked release, are the ones
for a caller's buffer.

### G14: R left after a refused begin

`slh_sign_begin_pre` writes R into the caller's buffer and returns on a
later refusal (the cache check, the redigest) without wiping it. R is a PRF
output: nothing leaks directly. Fixed: wiped on every refusal (Rust already
does).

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

### G16: abandoned sessions

Fixed on slh-suite ([Around the signer](surroundings.md#the-open-session)):
sessions end on the storage's lock and wipe, on suspend and after 5 s
without a step.

## Platform

These are upstream code (the TrustZone and tamper configuration, the
system timer, the RNG driver): on the branch as separate commits, for the
firmware team.

### G17: TAMP is non-secure

**Where.** `sec/secret/stm32u5/secret.c` writes `TAMP_S->SECCFGR` with
BKPRWSEC and BHKLOCK, TAMPSEC left 0; nothing sets TAMP_PRIVCFGR.

**The issue.** TAMP's configuration (CR1-CR3, IER, SCR) is writable from the
non-secure world: a compromised kernel clears the internal tamper enables
secmon set (backup-domain voltage, temperature, LSE, ITAMP9: TRNG and
crypto faults) or sets their no-erase bits, then the glitching starts: no
tamper response, no erase of SRAM2.

**Fix.** TAMPSEC and TAMPPRIV set with BHKLOCK (the backup registers the
kernel uses stay non-secure through BKPRWSEC).

### G18: secure SysTick can be masked

**Where.** `sys/time/stm32/systick.c` (priority `IRQ_PRI_NORMAL`, 0x80),
`tz_init.c` (AIRCR.PRIS = 1).

**The issue.** With PRIS set, non-secure priorities are mapped into the
lower half; a non-secure PRIMASK, BASEPRI or handler raises the execution
priority to at least 0x80, so secure SysTick at 0x80 waits. A kernel that
masks interrupts (or steps from a high-priority handler) silences the
random delays (`rdi_handler`) and the idle timeout during a step: step
timing becomes deterministic for the glitch.

**Fix.** Secure SysTick in secmon at a priority above every non-secure one
(below 0x80).

### G19: the RNG under non-secure re-entry

A non-secure interrupt that preempts the signer between its DRDY check and
its read of `RNG->DR` can drain the RNG through an smcall (`RNG_FILL_BUFFER`)
and leave the signer a read with DRDY clear. Fixed: RNG smcalls refused
while a signer operation runs (as the boot-image hash already is).

### G20: secure FP registers

`tz_init.c` leaves FPCCR.TS = 0: S0-S31 are not cleared when a non-secure
interrupt preempts secure code. The signer has no floating point, but GCC
uses `d8` as a 64-bit temporary in `unit`, `verify_root` and
`slh_keygen_step` (the T3W1 secmon, objdump): it holds the hypertree's tree
index, which the message digest gives and every signature publishes.
Checked, nothing secret. `-mgeneral-regs-only` would keep it so, but the
signer includes the RNG's header, and with it `rtl/conversion.h`'s float
functions; FPCCR.TS = 1 (secure FP state saved and cleared on a non-secure
exception) is the platform's fix.

### G21: minor platform items

CRS is non-secure (it trims HSI48, the RNG's kernel clock; the RNG's clock
error detection covers gross errors). The MPCBB, flash SECBB and GPDMA
attributions are not locked (secure-write-only: defence in depth). Open.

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

**The token's own fold.** `checked_w = CHECKED_W ^ w2 ^ ok_word ^ vw2 ^ vr2`
cancels when the verification's difference D = vw ^ vr shares no bit with
OK_WORD's set bits ((OK + D) ^ OK = D): one skipped `if (ok)` in
`final_check` and a failed verification gives a valid token with
probability 2^-16. Documented likewise: an attempt needs a faulty
signature both passes agree on (two faults, or the block route) and the
skip, three faults, and then succeeds once in 2^16; the root-hash route
([G23](#g23-known-open-routes)) takes three faults and succeeds outright, so
this route is dominated by one already open.

## Integration

### G22: integration items

- `SYSCALL_DISPLAY_FB_READY` was inserted mid-enum, moving every later
  syscall number in every build: appended, under `USE_SLH_BENCH`.
- `sec/slh/build.rs` adds the SLH defines as public: every downstream C
  library sees them, and anything in `SLH_DEFINES*` passes (`PRODUCTION=0`
  would too): private, and only `SLH_*` names accepted.
- Benchmark only: the HASH guard stops the device where it could refuse
  (returns an error now); one-shot operations block for seconds and can mask
  USB (the production interface is stepped only).
- Outside the trust model: the caller's pointers are probed, not
  range-checked; a Rust panic in secmon reboots (RAM is zeroed on the way).

### G23: known open routes

The root-hash route (three faults on a layer root's hash, both passes and
the verifier: [Attacks](attacks.md)), the step boundaries as a trigger
([Around the signer](surroundings.md#step-boundaries-are-a-trigger)), and
side channels (no evaluation yet).

## Cost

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

### Flash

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
| masked release (`SLH_MASK_OUTPUT`, [G1](#g1-units-released-before-the-final-verification)), on top of the final verification | a faulty signature the final verification rejects, readable in the caller's buffer before it does; an abort counts nothing | forgery (physical and coreapp) | +728 B | +958 B | 0 |
| R derived twice (`SLH_R_TWICE`, [G2](#g2-r-derived-once)) | R made known by one fault: valid signatures, messages ground to choose the leaves | forgery (leanSPHINCS-160, Bonsai) | +608 B | +374 B | 0 |
| comparison hardening (`SLH_FAULT_HARDENING`: poison, counts, infection, lockout, copy check) | a second fault that skips the second computation, a unit's comparison or the verdict; the lockout's one branch ([G3](#g3-the-lockout-is-one-branch)); a garbled copy after the comparison | forgery; the copy check only a wrong signature | +464 B | +504 B | 0 |
| every refusal counted (`SLH_COUNT_REFUSALS`), on top of the hardening | a detection made to look like a caller change, never counted | forgery (keeps the attempt limit) | −232 B | −458 B | 0 |
| shuffles (`SLH_SHUFFLE_*`) | the same timed fault in both passes | forgery | +1,096 B | +1,552 B | 0 |
| decode-twice (`SLH_DECODE_TWICE`) | a deterministic fault in decoding the digits or positions, repeated by both passes and the verifier | forgery | +784 B | +782 B | 0 |
| memory check (`SLH_MEMORY_CHECK`, [G7](#g7-the-ecc-window)) | a double-bit flip in SRAM2 that ECC detects and nothing reported | forgery (a cut chain); a wrong signature for flips in output bytes | +60 B | +160 B | +292 B |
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

### Time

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

### Branch changes without a switch of their own

| fix | switch | time |
|---|---|---|
| G16 idle timeout | `SLH_IDLE_MS` (0: off); 436 B in C | a timer set an operation |
| G6, G8, G9 caller changes | always (inlined) | a message hash at the switch and at the final check; SHA-256 and a keystream pass over the signature (~500 compressions, ~6 ms); with a cache, its hash at begin and before each top unit (8 KB, ~130 compressions each) |
| G11 store | `SLH_FAULT_STORE` (optional; ~550 B with the Optiga; CI's footprint build, with the `test` preset and no Optiga, sees +52 B) | ~115 ms a signature (Optiga: read, write, read back, write) |

The other fixes (G12-G14, G17-G19, G22) are a few instructions each or
none in the signer.
