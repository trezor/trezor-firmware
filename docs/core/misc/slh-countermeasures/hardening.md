# Hardening from the reviews

[Overview](index.md) · [Attacks](attacks.md) · [Recomputation](recomputation.md) · [Hardening the comparison](comparison.md) ·
[Shuffles and delays](shuffles.md) · [Counting faults](lockout.md) ·
[Around the signer](surroundings.md) · **Hardening** · [Gaps](gaps.md) · [Testing](testing.md)

What three reviews of the signer and its surroundings (December 2026), and
the second round on 2026-12-28, changed in it: each entry is a measure the
signer or its platform now takes: what the code did before, the attack
that allowed (why), what it does now, its cost and its tests. Each measure that is a countermeasure is a switch,
so its cost can be measured and it can be left out of a build that does not
want it. What remains open, and the limits of these measures:
[Gaps](gaps.md). Who the attackers are: [Gaps, attackers](gaps.md#attackers).

## Summary

| id | measure | what it does | what it answers |
|---|---|---|---|
| [H1](#h1-masked-release) | Masked release | the caller's buffer holds only keystream until the final verification passes; the release key comes from the verified root | a faulty unit read from the buffer before the final verification, the session then aborted uncounted |
| [H2](#h2-r-derived-twice) | R derived twice | pass 2 derives R again through its own calls; a difference refuses, counts and changes the release key | one fault making R a known constant: valid signatures with a predictable R (Bonsai, leanSPHINCS) |
| [H3](#h3-the-lockout-read-throughout) | The lockout read throughout | the limits read as a word at begin, at every step, in the verdict and the token | one skipped branch at begin unlocking a locked signer |
| [H4](#h4-the-message-checked-before-the-work) | The message checked before the work | the message checked against its hash before pass 2 derives anything and before the final verification | a message changed at every step turning detections into uncounted refusals |
| [H5](#h5-memory-check-windows) | Memory check windows | SRAM2's ECC flags enabled and read over each operation (they update only with their interrupt enables set: ST erratum) | laser bit flips in SRAM going into the signature unnoticed |
| [H6](#h6-caller-changes-told-first) | Caller changes told first | the caller's changes (message, R, released units) told apart before the final verification, refused uncounted | a caller's legitimate change counted as a fault (denial of service) |
| [H7](#h7-the-top-cache-hashed) | The top cache hashed | the cache hashed at begin and checked before the top unit | a cache swapped between the passes counted as a fault (denial of service) |
| [H8](#h8-one-fault-count-for-both-signers) | One fault count for both signers | Rust detections counted and persisted by the C's counter | two counts (3 + 3 a boot), Rust ignoring the persistent count |
| [H9](#h9-the-persistent-stores-pending-marker) | The persistent store's pending marker | a marker set before each signature, a signature that never ended counted at the next begin; resets retried; fails closed | a power cut or a failed count evading the persistent lockout |
| [H10](#h10-bounded-hash-waits) | Bounded HASH waits | every HASH wait bounded; a stopped engine stops the device | the signer hanging with its session open |
| [H11](#h11-rust-whole-signature-modes-refused-in-production) | Rust whole-signature modes refused in production | a compile error in a production build of the glue | unchecked whole signatures in the caller's buffer |
| [H12](#h12-r-wiped-on-every-refusal) | R wiped on every refusal | R zeroed on every refusal of a begin | R left in the caller's buffer |
| [H13](#h13-sessions-ended) | Sessions ended | sessions end on lock, wipe, suspend and after 5 s idle | SK.seed kept in RAM by an abandoned session |
| [H14](#h14-tamper-configuration-secure) | Tamper configuration secure | TAMP's configuration secure-only in secmon (TAMPSEC) | a kernel switching tamper detection off before glitching |
| [H15](#h15-secure-systick-above-the-non-secure-priorities) | Secure SysTick above the non-secure priorities | secmon's SysTick at a priority no non-secure code can mask | a kernel silencing the random delays and the idle timeout |
| [H16](#h16-the-rng-read-under-the-irq-lock) | The RNG read under the IRQ lock | the RNG read bounded, under the IRQ lock | a non-secure interrupt draining the RNG under the signer |
| [H17](#h17-secure-fp-registers-checked) | Secure FP registers checked | the FP register the compiler uses holds only a public value (checked) | secret values visible to a non-secure interrupt |
| [H18](#h18-integration) | Integration | syscall numbers appended; only `SLH_*` defines accepted | every build's syscalls renumbered; arbitrary defines reaching the signer |
| [H19](#h19-the-release-tokens-parts-ored-then-encoded-positively) | The release token encoded positively | the token takes the checked word itself and adds the folds' difference and memory errors, multiplied and rotated; both folds held in the session, none computed by the final check | XORed parts cancelling; ORed differences left at 0 by one glitch; one call skipped so that the other fold's word stood for both |
| [H20](#h20-review-of-2026-12-28) | Review of 2026-12-28 | the first round's measures: one error word in the final check, R's word starting as a difference, the release key bound to it, chain orders in every backend, and more | listed in the entry |
| [H21](#h21-the-layer-trees) | The layer trees | alternating node buffers, surrogates derived twice, top-root mismatches counted | two-fault routes through the layer trees; free calibration tries |
| [H22](#h22-the-benchmark-interface-refused-in-production) | The benchmark interface refused in production | an `#error` under `SLH_PRODUCTION` | SK returned and signing under a caller's key in a production build |
| [H23](#h23-the-first-wotsc-counter) | The first WOTS+C counter | the signer's final verification hashes every counter below the signed one and refuses if one is acceptable, by a test written apart from the search's | a fault on the first acceptable counter in both passes: one key signing one root with two digit vectors (Bonsai, leanSPHINCS) |
| [H24](#h24-the-parameter-set-bound-to-the-key) | The parameter set bound to the key | only admissible sets (a table of each set with its digest); the key records its set's digest; begin checks the stored pointer, the final check hashes the set again into the error word and the release key | a set or a pointer changed by one fault, before or after begin's checks, signing under a set the key was not made for |
| [H25](#h25-the-wotsc-zero-bits-decoded-twice) | The WOTS+C zero bits decoded twice | the second decoding checks the leading zero bits as well as the digits and their sum | a counter with a leading bit set, taken by both passes and the verifier, signing a second digit vector |
| [H26](#h26-the-mask-key-unique-across-boots) | The mask key unique across boots | the draw checked to have landed, a secret drawn once per boot, the key derived twice and compared | one skip replaying the mask key across boots, so that an aborted session's buffer became readable |
| [H27](#h27-memory-errors-counted-when-a-session-ends) | Memory errors counted when a session ends | a window's flags counted when its step refuses, a session's collected flags counted at abort and early finish | ECC flags dropped with a refused or aborted session, so RAM flips went uncounted |
| [H28](#h28-r-derived-a-third-time) | R derived a third time | the final check derives R once more from fresh state and replays its search from candidate 0; all three derivations must agree | the same skip in both derivations of R (two faults: an R that no longer depends on the message); pass 1's first acceptable candidate passed over (one fault) |
| [H29](#h29-every-level-of-a-shuffled-tree-hashed-twice) | Every level of a shuffled tree hashed twice | each parent hashed again in index order and compared where the next level reads it; the root hashed into its place; the FORS public key and the pruned levels hashed twice too; a difference refuses, counts and spoils the root | the same H call skipped or wrong in both passes near a layer root, where a level has 16, 8, 4, 2 or 1 parents (two faults, 1/4 an attempt); the root-hash route (three faults, now five) |
| [H30](#h30-a-fors-trees-subtrees-in-a-random-order) | A FORS tree's subtrees in a random order | each FORS tree cut into 32 subtrees built in a random order by the backend's own routine, the five levels above them as a layer tree's | the same fault in the same FORS tree in both passes (two faults, 1 in k an attempt) |
| [H31](#h31-review-of-2026-12-30) | Review of 2026-12-30 | what two independent reads of H28-H30 and the session changed: unbuilt and misplaced parts of a tree, the second hash's own address, the FORS order across the switch, the keystream's key derived twice, the release key's whole error word, and more | listed in the entry |
| [H32](#h32-the-wotsc-encoding-hashed-again) | The WOTS+C encoding hashed again | an accepted encoding hashed a second time from an input of its own, the digits compared with it | the value's copy into the encoding's input skipped in both passes and the verifier: a WOTS+C key signs a second digit vector (three faults; six now) |
| [H33](#h33-the-hash-backend-bound-to-the-key) | The hash backend bound to the key | each backend table names its function family; only the build's own tables (by address) are used, checked before the first call through one; the key commits to the set and the family; the final check recomputes both | a backend swapped by a fault that keeps the tree hash and changes the message functions (released, R predictable or digests steered); a call through a forged table |

## Release

### H1: Masked release

**Before.** `slh_steps.c` `run_unit_checked` writes every unit of the second
pass to `s->sig + place` once it matches its first-pass digest;
`final_check` gates only the length `slh_sign_finish` returns;
`slh_sign_abort`, a finish before the last step and the idle timeout count
nothing (without `SLH_COUNT_REFUSALS`) and do not wipe a caller's buffer.
Rust: `steps.rs` `run_unit_checked` (`dst.copy_from_slice`), `finish_inner`,
`abort`. The glue and the benchmark pass the coreapp's buffer: on T3W1 the
kernel forwards it to secmon.

**Why.** In the per-root mode (the default: per-unit digests of pass 1,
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
persistent) is what keeps that out of reach, and this route bypassed it.

**Which redundancy mode helps.** None without the signature in RAM:

| mode | what reaches the caller before the final check |
|---|---|
| signature (`SLH_REDUNDANCY_SIGNATURE`) | pass 1 whole, unchecked (the C benchmark stages it in `g_checked_sig`: a signature of RAM; Rust writes it to the caller, [H11](#h11-rust-whole-signature-modes-refused-in-production)) |
| signature-hashed | pass 2 whole, before the comparison of the two passes' hashes |
| per-root (default) | every unit, checked against its pass-1 digest, before the final verification |
| interleaved (per step) | every unit, checked against its in-step twin, before the final verification |

Counting every refusal (`SLH_COUNT_REFUSALS`, an early finish included;
`slh_sign_abort`, a new begin and the idle timeout still end uncounted:
[G35](gaps.md#g35-sessions-that-end-uncounted)) with the persistent store bounds the attacker to the limit (10
faulty units before a wipe), but counts a user's cancel as an attack and
still hands out the first faulty units.

**What it does: masked release (`SLH_MASK_OUTPUT`, Rust `mask-output`; on by
default in the per-root mode).**

- **The mask.** Every byte the signer writes to the caller's buffer, R and
  each unit, is XORed with a keystream: block b of a key is SHA-256(key ‖
  b), b the block of the byte's offset in the signature (not its address
  or the order of writing: the FORS units are shuffled and the caller may
  move its buffer between steps). The key K_m = SHA-256(K ‖ PK.root), and
  K = SHA-256(32 RNG bytes ‖ a count of sessions since boot ‖ SK.prf): never
  a value the caller knows (a skipped draw still leaves SK.prf and the
  count; the seed buffer starts as poison, not zeros) and never the same
  twice in a boot. Across boots it is: the count restarts and nothing
  checks that the draw landed, so one skip a session replays K
  ([H26](#h26-the-mask-key-unique-across-boots), now closed). Each offset is written once per session, so the buffer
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
  gated by value, not by a branch. K is wiped with it. The key also takes
  the error word of what only a fault changes and a verifying signature
  does not show: R's difference (H2) and the memory errors (H5). Before,
  those entered only the final check's verdict, one branch: skipped, a
  valid signature under a faulted R came out readable (H20).
- An abort, a refusal, the idle timeout or a crash leave the caller a
  one-time pad and wipe K with the session.
- **Not covered:** the interleaved mode has no final verification, so the
  mask would gate nothing (`SLH_MASK_OUTPUT` needs the per-root mode); the
  whole-signature modes stage the signature in RAM in the C benchmark and
  are refused on a device by the Rust glue (H11).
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
[cost](cost.md).

### H2: R derived twice

**Before.** `slh_steps.c` `steps_digest`: `prf_msg` (or Bonsai's
`zip_rnd_begin`) into a stack buffer, once; pass 2 takes R from the session
(`steps_redigest`), the verifier from the signature. The comment above
`steps_redigest` records the choice: "a fault on it before the digest gives
a valid signature with another randomizer". Rust: `msg.rs` `RBase::begin`
(`r0` starts zero, so a skipped `prf_msg` gives R = 0).

**Why.** One deterministic fault at the start of a signature (the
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

**What it does: R derived again (`SLH_R_TWICE`, Rust `r-twice`; on by default in
the whole-signature redundant modes where a set it matters for is built:
Bonsai, leanSPHINCS-160 or leanSPHINCS-128, whose small hypertrees make
steering practical (leanSPHINCS-128: 2^26 leaves, about 2^26 hashes a
query); a build of 128s, 128f and SHRINCS alone leaves it off).** At the switch to pass 2 the signer
derives R again from scratch: SK.prf and opt_rand are kept in the session
for it, the base (PRF_msg, or ZIP 274's keyed state) is rebuilt, and the
search for an acceptable candidate replayed from candidate 0 (since
[H28](#h28-r-derived-a-third-time); it applied the candidate pass 1 had found before). The result is
compared with the R pass 1 used; the difference, a
word that starts as a difference (so a skipped derivation or store of it
never reads as agreement) and is 0 only when they agree, enters the final
check's verdict, the release key (H1) and the token, and counts as a
fault. The R in the caller's buffer is compared with pass 1's by the check
of the caller's changes (H6), not here: compared here, a caller that
changed it for the switch step only was counted (H20). Both derivations write into
buffers poisoned with different values, so a skipped derivation or copy
on either side does not repeat on the other. A fault must now hit both
derivations alike: the same code twice, minutes apart in a stepped
signature, with the random delays between.

- **Tests:** the first derivation skipped (host-test bit 128) is refused
  and counted; with the check off (`SLH_R_TWICE=0`, `no-r-twice`) the same
  skip releases a valid signature under the poison's R: the route closed
  (`test_slh_sign` `r_twice_test`, `tests/faults.rs` `r_twice`).
- **Not covered:** the interleaved mode (its two passes' digests are
  derived back to back at begin and it has no final check to fold into);
  SK.prf faulted where the caller loads the key, which both derivations
  read (a check value over the key at load is a production interface
  requirement, [G15](gaps.md#g15-the-benchmark-interface-is-not-a-production-interface)). Drawing opt_rand in the signer (hedged signing)
  would also cover the variant where only SK.prf's absorption is skipped.

Cost: one more PRF_msg: for the SHA-2 sets an HMAC-SHA-256 over
opt_rand ‖ message, 4 compressions for a 32-byte message plus one per 64
bytes more (BLAKE2b and Keccak alike for Bonsai and leanSPHINCS); with
grinding, R's search once more (H28). SK.prf, opt_rand, the candidate and
the difference in the session. Measured: [cost](cost.md).

### H3: The lockout read throughout

**Before.** `slh_steps.c` `slh_sign_begin_pre`: `g_faults >= SLH_FAULT_LIMIT`
and `slh_fault_persisted() >= SLH_FAULT_LIMIT_PERSISTENT`, one branch each,
read nowhere else and not in the release token. Rust: `steps.rs`
`begin_inner`.

**Why.** One skipped branch (or a flipped flag) at begin, at a moment
the request fixes, turns the lockout into one more glitch per attempt. The
lockout is what bounds the open root-hash route ([G23](gaps.md#g23-known-open-routes))
and the attempts of H1. The fault simulator covers the second pass and the
final step, not begin.

**What it does (`SLH_HARDEN_LOCKOUT`).** The limits read as a word without a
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

### H4: The message checked before the work

**Before.** `slh_steps.c` `run_unit_checked` and `final_check`; Rust
`steps.rs` (`msg_unchanged`). After the switch to pass 2 the message is read
only to tell whether it changed.

**Why.** A mismatch with a changed message is not counted (a caller
that changes its message is not an attacker). A coreapp that passes another
message to every pass-2 step still gets correct units (pass 2 works from the
stored digest) and turns every glitch-made mismatch into an uncounted
refusal: unlimited retries. The benchmark's message is a constant; any
production interface that takes the message with every step is exposed.

**What it does (the independent evaluation's).** Decide "the caller changed it"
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

## Counting and memory

### H5: Memory check windows

**Before.** `stm32u5/slh_memory_ecc.c`; `slh_steps.c` (cleared in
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

**Why.** RAMCFG's flags cover all of SRAM2: secmon's data, the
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

**What it does.** Each operation of the signer (a begin, every step) is a window:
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

### H6: Caller changes told first

**Before.** `slh_steps.c` `final_check` (`fault_detected` when the final
verification fails, without the `msg_unchanged` exemption the pass switch
has); Rust the same.

**Why.** A caller that frees or reuses the message, or passes another
buffer to a later step (units of earlier steps stay in the old one), fails
the final verification and is counted: 3 such calls lock signing for the
boot, 10 with the store until a wipe. With `SLH_COUNT_REFUSALS` a user's
cancel counts too.

**What it does.** Told first (but after what only a fault changes: the counts, the
memory errors and R's difference are counted before this check, H20):
before the final verification the signer checks the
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

### H7: The top cache hashed

**Before.** `slh_steps.c`: the top cache is checked against PK.root at
begin; a pass-2 top unit that differs from its pass-1 digest is counted.

**Why.** A coreapp that passes the right cache in pass 1 and another
before the pass-2 top unit makes that unit differ: counted (the message is
unchanged). 3 calls lock signing, 10 with the store force a wipe.

**What it does.** The cache is hashed at begin (`cache_sha`) and checked before the
top layer's unit is computed, in either pass; a changed cache marks the
session changed by its caller and the unit is refused before it is
computed, uncounted; a mismatch after an unchanged check counts. Test: a
cache swapped between the passes is refused uncounted. Cost: SHA-256 over
the cache (8 KB for 128s's top layer) at begin and before each top unit.

### H8: One fault count for both signers

**Before.** `core/embed/sec/src/slh_rust.rs` (`Plat` leaves `fault_detected`
and `fault_persisted` at their defaults), `rust/trezor-slh/src/platform.rs`.

**Why.** Rust detections are not written to the store; Rust signing
ignores a persistent lockout reached by C detections; the two signers keep
separate counts in RAM, so an image with both allows 3 + 3 a boot.

**What it does.** One count, one store: the glue's platform reports a Rust
detection to the C counter (`slh_fault_note`: the RAM count and, with
`SLH_FAULT_STORE`, the store), reads the persistent count through
`slh_fault_persisted`, and sets the Rust count from the C's at every entry
(`slh_fault_detections`, `State::set_faults`), so both lockouts read the
same number. The Rust detection's own once-per-step logic stays (the C's
`g_counted` no longer drops it). Test: the other signer's detections are
counted and stored (`test_slh_sign` `fault_note_test`, both builds).

### H9: The persistent store's pending marker

**Before.** `slh_fault_store_optiga.c`: counter 0xE123, incremented after a
detection; `g_store_failed` in RAM; reset on wipe with its result ignored;
access conditions left at the defaults.

**Why.**

- **A power cut evades it.** The count is written after the detection; an
  attacker who cuts the power when the Optiga write starts (visible on the
  I2C bus or by EM) keeps both counts unchanged and has learned the fault
  was detected: unlimited probes at a reboot each.
- **A failed reset is ignored**: signing stays refused until the next wipe.
- **The counter's access conditions are the defaults**: no provisioning
  locks it.
- **Cancels count** where `SLH_COUNT_REFUSALS` is on.

**What it does (the store stays optional hardening, `SLH_FAULT_STORE`).** The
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
- **Fails closed:** an unwritable marker or counter refuses signing; a
  marker read once as unreadable counts as a signature that never ended.
  A detection the counter did not take (`g_store_failed`) keeps the
  marker set at the end, so the next boot counts it (cleared, the reboot
  that ends the refusal erased the detection); a begin whose store fails
  ends the open sessions (H20).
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
  session leaks nothing under H1's mask).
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

### H10: Bounded HASH waits

**Before.** `stm32u5/slh_hash_sha2_hw.c` `wait_flag`; `sys/rng/stm32/rng.c`
(spins on SECS and CECS without recovery).

**Why.** A stuck HASH engine or an RNG seed or clock error mid-step
hangs the signer (fails closed, a power cycle to recover).

**What it does.** HASH: every wait bounded, the suspend's BUSY wait and the Rust
backend's included (H20); a stopped engine stops the device
(`error_shutdown`; Rust: a panic, which reboots), not a refusal: the step's
digests would be garbage. RNG: the read is bounded and under the IRQ lock;
recovery (CONDRST) is upstream work.

## Interfaces

### H11: Rust whole-signature modes refused in production

**Before.** `core/embed/sec/src/slh_rust.rs` passes the caller's buffer as
the signer's own; `steps.rs` assumes `sig` is the signer's own buffer in the
signature and signature-hashed modes (the C benchmark stages them in
`g_checked_sig`).

**Why.** In the signature mode pass 1 is in the caller's buffer
unchecked; in the hashed mode pass 2 is, before the comparison; the caller
can also overwrite R before the last pass-1 step and have pass 2 sign under
an R of its choice.

**What it does.** A production build of the glue refuses those modes (compile
error; a benchmark build may still measure them, and the footprint CI
does);
the per-root mode, with H1's masked release, is the one for a caller's
buffer. The interleaved mode writes only checked units too, but it has no
final verification, so no masked release, R derived twice, first-counter
scan or set recheck: not a production mode ([G38](gaps.md#g38-the-production-gate)), although the
production rule still allows it.

### H12: R wiped on every refusal

`slh_sign_begin_pre` writes R into the caller's buffer and returns on a
later refusal (the cache check, the redigest) without wiping it. R is a PRF
output: nothing leaks directly. Wiped on every refusal, the FORS
shuffle's at begin included; the Rust begin's fault exits wipe it too
(H20).

### H13: Sessions ended

On slh-suite ([Around the signer](surroundings.md#the-open-session)):
sessions end on the storage's lock and wipe, on suspend and after 5 s
without a step.

## Platform

### H14: Tamper configuration secure

**Before.** `sec/secret/stm32u5/secret.c` writes `TAMP_S->SECCFGR` with
BKPRWSEC and BHKLOCK, TAMPSEC left 0; nothing sets TAMP_PRIVCFGR.

**Why.** TAMP's configuration (CR1-CR3, IER, SCR) is writable from the
non-secure world: a compromised kernel clears the internal tamper enables
secmon set (backup-domain voltage, temperature, LSE, ITAMP9: TRNG and
crypto faults) or sets their no-erase bits, then the glitching starts: no
tamper response, no erase of SRAM2.

**What it does.** TAMPSEC set with BHKLOCK (the backup registers the kernel uses
stay non-secure through BKPRWSEC). TAMPPRIV is not set yet, and the setting
is skipped if the tamper clock does not start (secmon ignores that
result): open.

### H15: Secure SysTick above the non-secure priorities

**Before.** `sys/time/stm32/systick.c` (priority `IRQ_PRI_NORMAL`, 0x80),
`tz_init.c` (AIRCR.PRIS = 1).

**Why.** With PRIS set, non-secure priorities are mapped into the
lower half; a non-secure PRIMASK, BASEPRI or handler raises the execution
priority to at least 0x80, so secure SysTick at 0x80 waits. A kernel that
masks interrupts (or steps from a high-priority handler) silences the
random delays (`rdi_handler`) and the idle timeout during a step: step
timing becomes deterministic for the glitch.

**What it does.** Secure SysTick in secmon at a priority above every non-secure one
(below 0x80).

### H16: The RNG read under the IRQ lock

A non-secure interrupt that preempts the signer between its DRDY check and
its read of `RNG->DR` can drain the RNG through an smcall (`RNG_FILL_BUFFER`)
and leave the signer a read with DRDY clear. Closed by the RNG driver reading
DRDY and DR under `irq_lock` (secure PRIMASK masks non-secure interrupts),
not by refusing the smcalls: `smcall_dispatch.c` refuses only the
boot-image hash during an operation.

### H17: Secure FP registers checked

`tz_init.c` leaves FPCCR.TS = 0: S0-S31 are not cleared when a non-secure
interrupt preempts secure code. The signer has no floating point, but GCC
uses `d8` as a 64-bit temporary in `unit`, `verify_root` and
`slh_keygen_step` (the T3W1 secmon, objdump): it holds the hypertree's tree
index, which the message digest gives and every signature publishes.
Checked, nothing secret. `-mgeneral-regs-only` would keep it so, but the
signer includes the RNG's header, and with it `rtl/conversion.h`'s float
functions; FPCCR.TS = 1 (secure FP state saved and cleared on a non-secure
exception) is the platform's fix.

## Integration

### H18: Integration

- `SYSCALL_DISPLAY_FB_READY` was inserted mid-enum, moving every later
  syscall number in every build: appended, under `USE_SLH_BENCH`.
- `sec/slh/build.rs` adds the SLH defines as public: every downstream C
  library sees them, and anything in `SLH_DEFINES*` passes (`PRODUCTION=0`
  would too): only `SLH_*` names accepted. Still public: open.
- Benchmark only: the HASH guard stops the device where it could refuse
  (returns an error now); one-shot operations block for seconds and can mask
  USB (the production interface is stepped only).
- Outside the trust model: the caller's pointers are probed, not
  range-checked; a Rust panic in secmon reboots (RAM is zeroed on the way).

### H19: The release token's parts ORed, then encoded positively

**Why.** The token was `checked_w = CHECKED_W ^ w2 ^ ok_word ^
vw2 ^ vr2`, and the verdict's offset `(OK_WORD + D) ^ OK_WORD` equals the
folds' difference D whenever the addition carries nowhere: the two
cancelled, and one skipped `if (ok)` in `final_check` with a failed
verification gave a valid token. Documented at first as 2^-16 a try; the
fault simulation of the Rust small build's final step then found a single
glitch that did it (the stub's D cancelled), once the token took the folds'
difference again (H20). The token's parts were then ORed,
`CHECKED_W ^ ((w2 ^ ok_word) | (vw2 ^ vr2) | memory errors)`, so that it is
`CHECKED_W` only when each part is 0. That encoding is negative: the right
token is a constant with zeros mixed in, and a skipped computation of the
zeros gives it. The fault simulation's final step found exactly that on the
C Bonsai, leanSPHINCS-160 and SHRINCS builds: one glitch over `if (ok)` and
the seven instructions after it left the register that held the differences
at 0. It also found, on the Rust small build, a glitch over the call to
`verify_word` and the inversion of PK.root's fold: folded first, PK.root's
fold was left in both registers `vw` and `vr` came from, so they agreed
without a verification.

**What it does.** `token_word` (C and Rust):
`((CHECKED_W ^ OK_WORD) ^ w2) + rotl13(((vw ^ vr) | memory errors) *
0x9E3779B1)`. `w2`, the error word read again from memory, goes in itself,
so the token is right only where the word is OK_WORD, and the word holds
every term of the check, the verification's difference included (in the
signature-recomputation modes too, now). The folds' difference and the late
memory errors are added after an odd multiplication and a rotation, never
XORed: no carry pattern cancels them against the word's offset (the
rotation because an odd multiple keeps the top bit alone, and adding the
top bit flips it as XOR does). A skipped addend leaves the `w2` term to
decide; a skipped `e |= vw ^ vr` with a skipped `if (ok)` still leaves the
product.

Neither word comes from a call the final check makes. With two calls one
glitch over the second left the first one's word in the register the second
comes from, and the first check, the second and the token agreed: with
PK.root folded first, a skipped `verify_word` (the Rust small build's final
step); with the verification first, a 3-instruction skip of the fold's
argument, call and inversion (the C Bonsai build's, `slh_sign_step+0x1a6`).
Now `begin` folds PK.root into the session (`pk_fold`), and `verify_word`
stores its own fold there (`vfold`, PK.root's complemented fold until
then); the second check and the token read both from the session. A
skipped verification leaves `vfold` at a value that never agrees; there is
no second call to skip. Even where the token was set, the masked release
held: the release key is derived from the root the verifier computed
(`vroot`), so the bytes released stayed noise.

**Tests.** The fault simulation's final step (C Bonsai, Rust small): no
token set by one glitch, register bit flip or flood. Rust `steps::tests::token_never_cancels`: for every difference
within the bits OK_WORD leaves clear and every memory-error value below
2^16, the token is not `CHECKED_W` (the XORed token fails it).
`release_gate` case g, C and Rust: a late memory error refuses the last
step itself (without `e |= me2` the check passed and only the token was
spoiled: the removal check's survivor).

**Cost.** A multiplication, a rotation and an addition in the final step;
PK.root folded at begin instead (8 bytes of session).

## Reviews

### H20: Review of 2026-12-28

Four reviews (the C and the Rust release path, the computation inside a
unit, the surroundings); each measure answers a route the reviews reproduced
or traced;
every measure marked with a test has a host test that fails without it. The
Rust `release_gate` needs R twice and the mask with count-refusals off:
CI runs it in the `all-schemes` configuration.

| measure | what it answers | test |
|---|---|---|
| one error word, the OR of the terms, added to `OK_WORD` once (both signers, every mode) | the final check summed its terms: a corrected memory error (1) and R's difference (all ones) cancelled, and a signature under a faulted R was unmasked into the caller's buffer | `release_gate` c |
| it starts as a difference; the derivation's loop checks it ran to its end | R's word started at 0, "agree": R faulted and the store of pass 2's derivation skipped released a valid signature with a known R, uncounted | `release_gate` b |
| both enter the release key (H1) | R's difference and the memory errors gated the masked release by one branch only | `release_gate` a |
| not compared there; the caller-change check compares it at the end | R in the caller's buffer was compared at the switch: a caller that changed it for that step only was counted | `release_gate` e |
| those terms are counted first | `caller_changed` returned before the counts and the memory errors were read: a memory error ended uncounted (a free probe, H5) | `release_gate` f |
| counted once a check | the verifier's own count and the final check's counted one fault twice (C) | by reading (`release_gate` d covers a skipped verification only) |
| the memory errors read again at the end of the check, counted | a memory error raised during the final check's slow part (the caller-change check, the store, the verification) spoiled the token, uncounted (a free probe, H5) | `release_gate` g |
| the key takes the word the final check stored (`rel_e`, an error until then) | the release key read the memory errors a third time: an error after the token made the buffer noise while finish reported the full length | by reading |
| the parts ORed | the token's parts XORed could cancel ([H19](#h19-the-release-tokens-parts-ored-then-encoded-positively)): one glitch set it in the Rust small build's final step (fault simulation) | fault simulation, final step |
| counted | the signature-recomputation modes: a failed final verification with agreeing passes refused uncounted | by reading |
| fresh loads of both folds for the token | Rust: the token's fold term was folded away by the compiler (`agree` known 0 inside `if ok`) | by reading |
| refused and counted | Rust: a WOTS+C decode difference made the signer try the next counter, uncounted (C refuses and counts) | `repeated_faults` (hook 4) |
| the chains in the order, the ends into T_len in index order | the fast software SHA-2 WOTS key (C `sha2-opt`, Rust fast `Sha2`) ran the chains in index order whatever the order said: the chain shuffle did nothing there | `layer_order_test`, `sha2_wots_takes_the_order` |
| the marker stays set | the Optiga store cleared its marker after a count that failed: a reboot erased the detection | `test_fault_store` |
| the sessions end | a failed store begin left an earlier session open, unmarked | by reading |
| bounded, the device stops | HASH waits: the suspend's BUSY wait (C) and every Rust wait unbounded | by reading |
| wiped | R left after the shuffle's refusal at begin (C) and the Rust begin's fault exits | by reading |
| wiped only through pointers that pass their checks | a failed `session_intact` wiped through an unchecked `sig` | by reading |
| zeroed at the switch | pass 1's digest survived the switch: a skipped redigest left it in place | by reading |
| poisoned in both derivations | Bonsai's R base state not poisoned (C) | by reading |
| docs | the block route was documented as counted; it ends at the caller-change check, uncounted | - |

### H21: The layer trees

Found by the second review (2026-12-28); route A reproduced on the code
before the fix (a host test: released, verifies, nothing counted, layer 1's
WOTS key signed another root), route B too (Bonsai).

- **Route A: the level copy.** The shuffled tree build (`tree_shuffled`,
  Rust `Shuffled::tree`) wrote each level's parents in a random order, then
  copied the level from one buffer to the other in index order, at a fixed
  point after the H calls: the same node at the same moment in both passes.
  One skipped store there left a stale node that only the authentication
  path carries (any node not on the leaf's own path), so both passes and
  the final verification agreed on a wrong layer root and the layer above
  signed it: two faults, nothing counted, every set but 128-24. **What it does:** the
  two buffers alternate (each level's parents go into the other one), so a
  parent is written only by its own H call, in the level's random order;
  the copy is gone (no cost). What remains is the shuffle's own limit: near
  the root a level has few parents, so the same H call in both passes
  lands on the same node more often ("what remains" in
  [shuffles](shuffles.md#what-remains)). Test: repeat bit 8, the store of
  the level's first H call skipped in every computation, is refused and
  counted (C `layer_routes_test`, Rust `repeated_faults`).
- **Route B: Bonsai's surrogates.** The pruned levels' surrogates were
  derived once, in a fixed order after the kept subtree, and carried in the
  authentication path: a fault in the derivation (a skipped address word, a
  skipped store) in each pass gave the same consequence as route A for
  Bonsai's two lower layers (leanSPHINCS-160 prunes only its top layer,
  checked against PK.root). **What it does:** each surrogate derived twice, the
  second time from an address built another way (the layer's, retyped)
  into a buffer poisoned with another value; a difference refuses and
  counts. One extra BLAKE2b (or PRF) per surrogate. A fault must now hit
  both derivations alike in each pass; the hash itself is shared. Test:
  repeat bit 4 (Rust 16), the first derivation wrong below the top, is
  refused and counted; on the code before it released a verifying
  signature, nothing counted. Key generation makes the same check for the
  top layer: the C signer counted a difference there and returned the key
  all the same, the Rust signer refused; both refuse now (2026-12-30).
- **Route C: a pass-1 top refusal uncounted.** The top unit's root against
  PK.root was refused uncounted ("the cache may be the caller's"), and
  Rust told the caller it was a root mismatch: unlimited free tries to
  calibrate routes A and B on the top layer's identical code. **What it does:** the
  top cache is checked against PK.root at begin in every build (it was with
  `SLH_COUNT_REFUSALS` only; a wrong cache is refused there, uncounted),
  and `cache_unchanged` holds it to the end, so a later mismatch can only be
  a fault: counted, reported as a fault. Cost: one top root from the cached
  leaves at begin (2^live H calls). Without a cache the top tree is the
  key's: a mismatch counts too (a caller that passes an inconsistent key to
  the benchmark interface is counted, [G15](gaps.md#g15-the-benchmark-interface-is-not-a-production-interface)). Test: hook 2048, the top root
  computed wrong, is counted once; a wrong cache at begin is refused,
  uncounted.

### H22: The benchmark interface refused in production

A production build that includes the benchmark interface stops at build
time (`slh_secure_bench.c`, `#error` under `SLH_PRODUCTION`; `make
production` checks it): xtask's `--benchmark` was not refused with
`--production`, and the interface returns SK, signs under a caller's key and
reports which check refused at which step.

### H23: The first WOTS+C counter

**Why.** The WOTS+C signer takes, for each key, the first counter whose
encoding is acceptable (its digits sum to the target, its leading bits are
zero), and a verifier accepts any acceptable counter. A fault that spoils
the first acceptable counter c0 (its hash, its sum or its compare) in both
passes makes both take a later one: the passes agree, the signature
verifies, nothing is counted, and one WOTS+C key has signed the same root
with two digit vectors (two faults, Bonsai and leanSPHINCS; with R
deterministic the attacker learns c0 from an honest signature of the same
message). Reproduced on the code before (host test, repeat bit 32: released).

**What it does.** The signer's own final verification
(`wots_pk_from_sig` with `first`, from `verify_word` only; `slh_verify`
accepts any acceptable counter, as the specifications do) hashes every
counter below the signed one and refuses if one is acceptable
(`wotsc_not_first`, Rust the same). The scan's test, `wotsc_reject_mask`,
is written apart from the search's: one bit at a time, each weighted by
its place in its digit, no digits, no branch on the encoding, so one fault
does not repeat in both. The scan reads the message node and the counter
the verification itself read and goes on to use; its loop's count is
checked; a counter past the search's limit is refused (a caller's counter
cannot make it run long). A fault must now spoil c0 in both passes and the
scan too: three faults. `SLH_WOTSC_FIRST` (Rust `wotsc-first`), on by
default, effective with the verifier and a WOTS+C set.

**Tests.** C `wotsc_first_test`, Rust `wotsc_first_tests` and
`repeated_faults`: the two tests agree on every encoding hashed and on
2,000 built ones per set (acceptable, a digit up, a digit moved, a zero bit
set); per key, the scan passes at the first acceptable counter c1 and at 0,
255, 256 and 257 below it (Bonsai's digit hash keeps a prefix per 256
counters), refuses at c1 + 1, at the second acceptable counter and past the
limit; a signature whose first counters every pass passed over (repeat bit
32) is refused and counted, Bonsai and leanSPHINCS-160. With the scan
disabled, that signature is released and the scan's cases fail (removal
check). The final step's fault simulation replaces the verifier with a
stub, so it does not run the scan.

**Cost.** The search's hashes once more, in the last step: about 4,100 per
key for Bonsai and 2,000 for leanSPHINCS-160, three keys a signature.

### H24: The parameter set bound to the key

**Why.** Every computation of a signature reads the set through one
pointer, so a fault that gives the session another set makes the passes
and the final verification agree on it. The final verification compares
with PK.root, and PK.root depends only on the top layer (n, d, the top
layer's height and kept leaves, WOTS, `sk_len`, `msg_mode`, the hash):
`wotsc_sum`, `wotsc_zero`, `k`, `a` and the lower layers bind nothing. A
set differing only there verifies and is released; a lower `wotsc_sum`
makes the top key's one-time signature forgeable. No two sets built today
share a top layer, and the sets are constants in flash, so no single fault
did it yet; the protection was an accident of the table, not a check: a set
built at run time, a copy in RAM or a future set with the same top layer
would have made it one fault. Besides (the independent review of
2026-12-29): a pointer faulted between `slh_params_valid` and its store
was used unchecked (`p_inv` was made from the same register), a wrong set
was refused uncounted (free tries), the backend pointer had no inverse, and
`slh_params_valid` checks shape, not admissibility (it accepts
`wotsc_sum` 104).

**What it does.**
- **Admissible sets.** `slh_params_digest` (Rust `Params::digest`): SHA-256
  of a canonical encoding of every field but the name. A set is admissible
  when it is one of the table's (`ADMISSIBLE` in `slh_params.c`, the same
  digests in Rust `params.rs`): in C the pointer and the digest both, in
  Rust the digest (an exact copy is the same set). A set changed in the
  source no longer matches its digest and is refused until the table is
  changed too, so a change to a set is a reviewed change.
- **Bound to the key.** keygen refuses a set that is not admissible and
  records its digest in the key (`set_digest`); a key put together from its
  parts is bound with `slh_key_bind` (Rust `Key::bind`, `from_bytes`).
- **Begin checks what it stored.** The pointer is stored first and read
  back; the stored one is validated, checked admissible and against the
  key's digest, and only it is used from there (a mismatch is refused and
  counted). `p_inv` and the new `vt_inv` are made from the stored pointers,
  so a pointer faulted on its way is caught by the digest, not agreed with;
  every step checks both (`session_intact`).
- **Checked at the point of use (no TOCTOU).** The final check hashes the
  set again through the session's pointer and compares it with the key's
  digest as begin copied it, not with begin's own result: the difference
  goes into the error word and into the release key (`rel_e`), so a skipped
  comparison releases noise.

For a key from keygen, a set the key was not made for now needs a fault at
begin and another on the final check and the release key: the MVP level. A
key put together from its parts is bound to the set its caller names, so
the binding holds only where secmon derives the key itself
([G39](gaps.md#g39-what-the-production-interface-must-do)). In host tests only,
`slh_test_admit` (Rust `test_admit`) admits a test's own small sets.

**Tests.** C `params_test`, Rust `parameter_set` and `params::tests::digests`:
every set's digest is the table's (C and Rust the same bytes); a changed
copy is not admissible, keygen refuses it and no key binds to it; signing
under another set than the key's is refused and counted; in C a set
swapped past begin's checks with its inverse kept (only the chain order
changed, so the passes and the verifier agree) is refused at the final
check and counted.

**Cost.** Two SHA-256 compressions of about 40 bytes a signature (begin and
the final check), the table's 32 bytes a set, 32 bytes in the key and the
session.

The Rust glue (`sec/src/slh_rust.rs`) takes a set from C only if it is an
entry of its own table (the pointer) and its variant one the build has: it
fell back to SHA-2 for an unknown variant.

**Left.** The backend is not in the digest (another hash changes PK.root;
the same hash in another backend is the same signature); Rust's backend is a
trait object with no inverse.

### H25: The WOTS+C zero bits decoded twice

**Why.** The second decoding of WOTS+C digits (`digits_diff`, Rust the
same; [SLH_DECODE_TWICE](#h23-the-first-wotsc-counter)) read the digits from bit `wotsc_zero` on and checked
them and their sum, not the leading zero bits (Bonsai has one). An attacker
computes offline, from public data, a counter below the signer's first
acceptable one whose digits sum to the target but whose zero bit is set;
skipping the zero test there in both passes' searches and in the verifier
made all three take it, the first-counter scan ([H23](#h23-the-first-wotsc-counter)) passed (no counter
below is acceptable), and a key signed a second digit vector: three faults,
about half of messages. Found by the review of 2026-12-29 (G37);
reproduced: with the test hook below and the check removed, the signature
is released.

**What it does.** `digits_diff` ORs the leading `off` bits into its
difference (`off` is `wotsc_zero` for WOTS+C, 0 for WOTS): a set bit is a
difference, refused and counted.

**Tests.** C `wotsc_first_test`, Rust `repeated_faults`: repeat bit 64 skips
the zero test in the search and the verifier; a Bonsai signature that takes
a counter with its zero bit set is refused and counted (released without
the check).

**Cost.** A loop over one bit, per decoding.

### H26: The mask key unique across boots

**Why.** The masked release ([H1](#h1-masked-release)) is a one-time pad only while the
mask key K never repeats: a clean release under the same K gives the
keystream, and with it every aborted session's buffer. K was SHA-256(8 RNG
words ‖ a count ‖ SK.prf), the count restarting at every boot: one skipped
draw loop left the poisoned seed (the same K in the first session of every
boot), one skipped absorption of the seed left SK.prf alone (the same K in
every session). One skip a session, after one clean run, made an aborted
session's units readable, so a fault repeated in both passes was read out
before the final verification would refuse it, uncounted (G35). Found by
the review of 2026-12-29 (G34).

**What it does.**
- **The draw checked.** `mask_draw` fills a poisoned buffer from the RNG
  and refuses unless the loop ran to its end, no word is still the poison
  and the words are not all equal (an RNG stuck on a value).
- **A secret drawn once per boot**, with the same check, goes into K with
  the session's seed and count: K differs across boots even where a
  session's draw is skipped, unless the boot's draw is attacked too.
- **K derived twice.** The same bytes hashed again in a separate context,
  split another way; a difference (a skipped update in either) refuses.

A refusal here is a fault, counted, before anything is written but R
(wiped). Rust the same (`State::mask_boot`).

**Tests.** C `mask_key_test`, Rust `mask_key`: the draw skipped (skip 4096)
and the seed not absorbed (skip 8192) are each refused at begin and counted
once; a normal session after them begins.

**Cost.** Eight more RNG words once a boot, one more SHA-256 of 100 bytes
a session.

K_m, the key derived from K that the keystream uses, was still derived
once: [H31](#h31-review-of-2026-12-30).

**Left.** Uniqueness across boots still rests on the RNG (the session's
draw and the boot secret): a repeat now needs both draws defeated, the
boot's at boot, against one skip before. A rollback-resistant boot epoch (a
persistent counter, the Optiga's or flash) as the key's nonce would not
rest on the RNG (Codex's design review of 2026-12-29); it costs a
persistent write per boot.

### H27: Memory errors counted when a session ends

**Why.** A memory-check window's ECC flags ([H5](#h5-memory-check-windows)) went into the session
only while it was still active, and only the final check counted them: a
step that refused dropped its window's flags with the session, and an
abort, a new begin, the idle timeout or an early finish dropped all of
them. A double-bit flip of state kept in RAM between steps, timed the same
in both passes, was therefore never counted when the session ended before
the final check (with G35, at will). Found by the review of 2026-12-29
(G36).

**What it does.** When a window closes on a step (or a begin) that ended
the session, its flags are counted unless that step already counted a
fault (so one event is counted once); `slh_sign_abort` and a finish before
the last step count the flags the session collected (Rust `abort` now takes
the platform to count). A flip made between steps is flagged when the next
step reads it, inside that step's window (ECC detects on read; the flags do
not rise outside a window anyway, ST's erratum). The release runs in the
last step after the final check, so a flag raised there after the check
reached the session only as the window closed, and a finish that succeeded
discarded it uncounted, with no injected fault (Codex's design review of
2026-12-29): such a finish now counts it and refuses, wiping the buffer (a
flag present at the final check refused there, so each event counts
once).

**Tests.** C `memory_window_test`: an error in a step's window, then an
abort, counted once; an error in the window of the step that refuses as the
caller's (the message changed before pass 2), counted once; an error that
rises as the last step's window closes, after the final check, refused at
finish and counted. Rust `memory_error_then_abort`,
`memory_error_after_final_check`.

**Cost.** None measurable.

### H28: R derived a third time

**Why.** [H2](#h2-r-derived-twice) derives R twice so that one fault on R is caught, but both
derivations run the same instructions on the same inputs, at two moments
the request fixes: begin, and the switch to pass 2. One skip repeated at
the same instruction of both (the absorption of the message, one block's
compression, the HASH driver's word load) leaves them agreeing on an R
that no longer depends on the message. The signature verifies and nothing
is counted; with R known in advance the attacker grinds messages offline
and steers signatures onto one FORS instance, the attack H2 answers: two
faults a signature, for the sets whose R is deterministic and whose
hypertree is small (Bonsai, leanSPHINCS-160). Found by the review of
2026-12-29 (G33). A second route took one fault (G29, route F): pass 2
derived the candidate pass 1 had taken, so a fault that made pass 1's
search pass over its first acceptable candidate gave a valid signature
under the next one, uncounted (no key reused; weak steering). Both
reproduced with the test hooks below.

**What it does: a third derivation, and every derivation a replay of the
search (`SLH_R_THRICE`, Rust `r-thrice`; on wherever `SLH_R_TWICE` is).**
The final check derives R once more from fresh state, into buffers with
their own poison. It and pass 2's derivation ([H2](#h2-r-derived-twice)) are one routine
(`r_replay`), which replays the search from candidate 0 through the
routine begin searched with (`r_search`: one copy of the loop, called
three times). The search must end at the candidate pass 1 took, with the R
both passes sign with and the digest pass 2 signs with (a fourth
computation of H_msg, beside the two passes' and the verifier's). The
difference is a word that starts as a difference and is 0 only if all of
it agrees; it enters the final check's verdict, the release key
([H1](#h1-masked-release)) and the fault count. All three derivations must agree: two out of
three would let the two faulted ones release. The third runs after the
caller's changes are told ([H6](#h6-caller-changes-told-first)): it reads the message, and a
difference past that point is a fault. A wrong R now takes three faults
whatever instruction is skipped, and so does a later candidate, with the
code the signer already has: no second implementation of a hash, and SHA-2
stays where it runs today (the third derivation is the design of Codex's
review of 2026-12-29, under those two constraints).

**Not built.**
- Checks of each hash state's absorbed length (the first design for G33).
  They catch a skipped update call, not a skip inside the primitive: the
  route stays at three faults with or without them, for code in every hash
  family of both signers.
- Pass 2 absorbing through a loop of its own: duplicate code, and the
  compression under it is still shared.

**Tests.** C `r_thrice_test`, Rust `r_thrice`, for 128s and Bonsai:
the message's absorption skipped in the first two derivations is refused
and counted once (with `SLH_R_THRICE=0`, Rust `no-r-thrice`: released,
verifying, nothing counted); skipped in all three it is released, the
measure's limit; Bonsai's first acceptable candidate passed over in pass 1
is refused and counted once (before the replays: a valid signature under
the next candidate).

**Cost.** R's search twice more, at the switch and in the last step: one
PRF_msg and one H_msg each where nothing is pruned (128s, SHRINCS); Bonsai
about 512 candidates a search (a keyed BLAKE2b and a digest each),
leanSPHINCS-160 about 1,024 (a Keccak-256 each). No session state beyond
H2's. Measured: [cost](cost.md).

**Left.** Three faults, each the same skip at a moment the request fixes
(begin, the switch, the last step): no order can move them. The
interleaved mode (no final check) and SK.prf faulted where the caller
loads the key, as for H2.

### H29: Every level of a shuffled tree hashed twice

**Why.** The shuffled tree build ([H21](#h21-the-layer-trees), route A) writes each level's
parents in a random order, but near the root a level has few: 16, 8, 4, 2
and 1. The same H call skipped, or its output wrong, in both passes lands
on the same parent with probability 1/parents; unless that parent lies
above the signing leaf (1/parents again), the wrong node goes into the
authentication path and into the root alike. Both passes agree, the final
verification climbs the released path to the same wrong root, and the
layer above signs it: a WOTS key signs a foreign root, the grafting
route. One level below the root that is 1/4 an attempt, then 3/16, 7/64
and 15/256: two faults, nothing counted on a success, in every set with
two or more layers. A second fixed point: the root was copied out of the
buffer after the last level, and that copy skipped in both passes left
what the destination held. Found by the review of 2026-12-29 (G31).

**What it does: every level hashed again (`SLH_TREE_RECHECK`, Rust
`tree-recheck`; on with the shuffled build).** Once a level's parents are
written, each is hashed a second time from its two children: in index
order, through its own call, into a poisoned scratch node, and compared
with the parent where the next level reads it. The path's sibling is
compared where it was copied to, and the root is hashed straight into its
place (no copy), where the second hash compares it. A difference refuses
and counts, and is XORed into the root as well, the part's and the whole
tree's: past a skipped verdict the tree's root is not the one the released
path leads to, and the final verification refuses the signature. This
holds for every part of the two-level build, down to the leaves. A wrong
inner node now takes two faults a pass, four in all, at any level. The top
layer is left out: its root is compared with PK.root.

Three things beside the hashes, found by the review of the first version
([H31](#h31-review-of-2026-12-30)):

- **A part that was never built.** The outer level builds 32 parts, each by
  one call. That call skipped (or its levels left early) in both passes
  left the part's node as the buffer held it, zeros, the same in both
  passes whenever they built the same part there: 1 in 32, with every
  parent above it hashed twice in agreement. The parts' nodes now start as
  a fresh random value per call, so an unbuilt node differs between the
  passes, and the loops over the parts and over the levels are checked to
  have run to their end.
- **A part built in the wrong place.** A part built from another part's
  leaves (its first index wrong) is a valid subtree, and hashing twice
  agrees with it. The leaves built (FORS: the subtrees) are counted and
  their indices summed; the count and the sum are compared when the tree is
  done. A part skipped, built twice or built elsewhere is refused and
  counted.
- **The second hash's address.** Both hashes of a node took one tree
  address, built once, and the verifier builds its own the same way: one
  skipped store in it (the tree word left 0) in pass 1, pass 2 and the
  verifier was the root-hash route in three faults again. The second
  hashes take an address built by another call.

The same second hash covers the two other places where a root's last hash
sits at a fixed point of its unit: the FORS public key (the compression of
the k roots, after a pass's last tree) and the hash of each pruned level
above a lower layer's kept subtree (Bonsai). No order was involved there:
the same skip in pass 1, in pass 2 and in the verifier, which makes these
hashes with the same code, had the key above sign a wrong value, the
root-hash route ([G4](gaps.md#g4-the-fors-public-key-compression), [attacks](attacks.md#deterministic-faults-in-every-computation)): three faults. It takes five
now, as for every layer root below the top one: two a pass and one in the
verifier.

Codex's design (2026-12-29) was an independent reduction of the top three
levels from the eight nodes below them, once a signature (three faults).
Hashing every level again costs the same per level, needs no saved nodes,
runs in both passes, and leaves no level uncovered: with three or four
levels checked, the level below them stays at 7/64 or 15/256 an attempt
(not 1/32: every parent but the signing leaf's ancestor carries the wrong
node into the path).

**Tests.** C `layer_routes_test`, Rust `repeated_faults`, 16 redundant
signatures a case, the fault at the first H call of layer 0's outermost
cut level in every computation: its store skipped, or its output wrong, is
refused and counted 16 times of 16 (with `SLH_TREE_RECHECK=0` only where
the passes' orders differ: the shuffle's limit); the output and its second
hash wrong alike, two faults a pass, is refused only where the orders
differ (C: 1 of 16 released), the limit that is left. The fault-pair model
([shuffles](shuffles.md#what-each-shuffle-buys)), the same fault at the same hash call of both
passes, drawn in the layer trees' H nodes: 4 of 600 released without the
second hash, 0 of 600 with it. The root-hash route (C `root_hash_test`,
Rust `repeated_faults`): the FORS public key's hash, and a Bonsai pruned
level's, wrong in both passes and in the verifier are refused and counted
(without the second hash released: a key signed a wrong value); with the
second hash wrong alike, released: five faults. A part of 16 leaves never
built, and one built from its neighbour's leaves, at a fixed point of
every computation: refused and counted 16 times of 16.

**Cost.** 2^height - 1 H calls a layer and pass below the top layer (128s:
511 beside about 300,000; Bonsai 127; leanSPHINCS-160 31), one compression
of the FORS roots a pass and one H call a pruned level; one RNG word a
build; one node and one address of stack. Measured: [cost](cost.md).

**Left.** A wrong leaf (a WOTS key computed wrong, or its slot left
unwritten) is the same in both passes only where both build the same leaf
at that moment: 2^-height an attempt (128s and SHRINCS 1/512, Bonsai 1/128,
leanSPHINCS-160 1/32, 128f 1/8), the shuffle's limit, each miss counted.
And two faults a pass, a node and its second hash wrong alike.

### H30: A FORS tree's subtrees in a random order

**Why.** A FORS tree was built bottom-up in index order; `SLH_SHUFFLE_FORS`
orders the k trees, not the work inside one. The same fault at the same
moment of both passes therefore landed on the same node whenever both
passes built the same tree there: 1 in k. A wrong value anywhere off the
revealed leaf's own path (a leaf, an inner node, a store onto the treehash
stack) goes into the authentication path and the root alike: the passes
agree, the final verification follows them, and the bottom layer's WOTS
key signs a second FORS public key. With an honest signature through the
same bottom leaf that is the grafting route: practical where the
hypertree is small (Bonsai, leanSPHINCS-160, 128-24: 2^20 to 2^23 kept
leaves), not for 128s, 128f or SHRINCS. Found by the review of 2026-12-29
(G32).

**What it does: the layer trees' build for the FORS trees
(`SLH_SHUFFLE_SUBTREES`, Rust `shuffle-subtrees`; on by default).** Each
tree is cut into 2^5 subtrees, built in a fresh random order, each by the
routine that built the whole tree before (the backend's FORS walk where it
has one: SHA-2 stays on the HASH peripheral, and no code is duplicated).
The five levels above them are the shuffled build's: each level's H calls
in a random order, and hashed again ([H29](#h29-every-level-of-a-shuffled-tree-hashed-twice)). The passes must now build
the same tree and the same subtree at the faulted moment: 1 in 32 k (128s
1/448, SHRINCS 1/320, Bonsai 1/576), as rare as the same leaf of a layer
tree, each miss counted; a wrong node in the five levels above takes four
faults. The signatures are the same bytes.

The tree order itself had a hole at the switch to pass 2 (found by the
review, [H31](#h31-review-of-2026-12-30)): the session still held pass 1's order, a valid one,
when pass 2 drew its own, so one skipped draw had pass 2 build its trees
in pass 1's order, and with that the same tree met the same fault every
time. The order is poisoned before each draw now: left undrawn it names no
tree, refused and counted at the first FORS unit.

**Evaluated, not built: a third build of each tree** (Codex's design,
2026-12-29). One more, independent build of each FORS tree a signature,
its halves split between the passes, its root compared with the root the
released opening leads to: three faults for any node, in every set. It
costs one more FORS pass a signature: by the hash counts about 18% of
Bonsai's signing time and 22% of leanSPHINCS-160's with a cached top tree
(FORS is 36% and 44% of a pass there), 4% of 128s's; the earlier estimate
of 5 to 12% did not count the cached top tree. And it would raise one
route above the rest: a wrong leaf of a layer tree stays at two faults
([H29](#h29-every-level-of-a-shuffled-tree-hashed-twice), left). It remains the option for the stream sets:
[G32](gaps.md#g32-fors-trees-built-from-one-stream).

**Tests.** C `fors_routes_test`, Rust `repeated_faults`, 16 redundant
signatures a case, the fault in each pass's first FORS tree: the first
subtree it builds given a wrong root is refused and counted wherever the
passes built another tree or subtree there (16 of 16 in both signers); a
store skipped or an H output wrong in the levels above is refused every
time. A faulted subtree order (an index out of range or repeated, either
pass, single-pass too) is refused and counted (`order_fault_test`,
`order_faults`). The fault-pair model, the same fault at the same hash
call of both passes, drawn in FORS: 36 of 600 released with the tree order
alone (1 in 14 expected), 8 of 3,600 with the subtree order (1 in 448:
8 expected).

**Cost.** 31 more H calls a tree (the 31 above the subtrees are made
twice, through the backend's H) and 57 draws; no session state. Measured:
[cost](cost.md).

**Left.** The sets that draw a tree's secrets from one sequential stream
(leanSPHINCS-160): a subtree out of order would squeeze the stream from
its start, so they keep the sequential build and 1 in k
([G32](gaps.md#g32-fors-trees-built-from-one-stream)). An attacker who sees which work runs (power analysis)
aims past any order: two faults then, as for every shuffle.

### H31: Review of 2026-12-30

Three independent reads of the signer after [H28](#h28-r-derived-a-third-time), [H29](#h29-every-level-of-a-shuffled-tree-hashed-twice) and [H30](#h30-a-fors-trees-subtrees-in-a-random-order): one of
the change itself (with experiments: a skipped part released 13 of 640
signatures in the Rust signer and 14 of 400 in the C before the fix), one
of the trees, WOTS and FORS, one of the session, each without the others'
conclusions or the author's. What they found and the code now does (what
it does not: [G41](gaps.md#g41-the-stores-marker-cleared-however-a-session-ends) to [G43](gaps.md#g43-a-count-from-the-idle-timers-interrupt); the WOTS+C encoding's input: [H32](#h32-the-wotsc-encoding-hashed-again)):

- **A part of a tree never built, or built in the wrong place; one address
  for a node and its second hash.** H29 as first written left a whole part
  at 1 in 32 and the root-hash route at three faults through the shared
  address: described and closed in [H29](#h29-every-level-of-a-shuffled-tree-hashed-twice).
- **The candidate replayed once only.** The final check replayed R's
  search, pass 2 did not: the first acceptable candidate passed over in
  pass 1 and again in the one replay was two faults, not the three
  [H28](#h28-r-derived-a-third-time) claimed (reproduced by the review). Pass 2's derivation is the
  same replay now.
- **A skipped verdict inside a part.** A difference found in a part off
  the signing path spoiled that part's root, which is wrong already and
  reaches path and root alike. It goes up to the whole tree's root now.
- **Rust: test hooks in every build.** The first version passed the R
  hooks as a flag of the derivations, a branch that stayed in non-test
  builds. They are an empty type outside test builds now.
- **Pass 1's FORS order kept by pass 2** (one skipped draw at the switch):
  in [H30](#h30-a-fors-trees-subtrees-in-a-random-order). `shuffle` also refuses a loop cut short: it returned the plain
  order from there down, a valid order, the same in both passes.
- **Rust: one address for a FORS tree's secrets.** `fors_sign_tree` built
  the secrets' address once, for the revealed secret and for every leaf of
  the tree. One skipped store in it (the key pair word left 0) gave a
  consistent tree of another key pair's secrets whenever both passes built
  the same tree there: 1 in k whatever the subtrees' order, released with
  one of those secrets in it. The C signer built them apart; the Rust
  signer does now (the revealed secret's own, and each subtree's).
- **The keystream's key derived once.** [H26](#h26-the-mask-key-unique-across-boots) derives K twice; K_m, the key
  the keystream uses, was derived once into the zeroed session. One
  skipped call left it zero, or without K: the caller could then unmask
  every unit as it was written, and the session ended uncounted, its
  output noise (the release key is derived apart), so finding the skip
  cost nothing. Derived twice and compared now, with K: refused at begin
  and counted.
- **The release key's word.** It held what a verifying signature does not
  show (R, the memory errors, the set). It is the final check's whole
  error word now: the lockout and the pass's counts gated the bytes through
  one branch.
- **Memory flags of the earlier windows.** [H27](#h27-memory-errors-counted-when-a-session-ends) counted the window of a
  step that ended the session; the flags the session had collected before
  were zeroed with it when that step refused uncounted (the cache or the
  message changed, the lockout reached). Counted with that window's.
- **The lockout word in 64 bits** (C; the Rust was): in 32, a count with its
  top bit set, one flipped bit, read as under the limit.
- **Key generation and the surrogates** (C): in [H21](#h21-the-layer-trees), route B.

**Tests.** C `layer_routes_test` and Rust `repeated_faults` (a part never
built, a part built from its neighbour's leaves: refused and counted 16 of
16); C `fors_redraw_test`, Rust `fors_redraw` (pass 2's draw skipped:
refused at the first FORS unit, counted); C `mask_key_test`, Rust
`mask_key` (the keystream's key not derived: refused at begin, counted).

**Cost.** In H29's and H30's figures ([cost](cost.md)); the keystream key's
second derivation is one SHA-256 of 52 bytes a signature.

### H32: The WOTS+C encoding hashed again

**Why.** A WOTS+C signature signs the digits of a hash of the value (the
root below) and a counter. The search for the counter and the verifier
each copied the value once into that hash's input. The copy not made in
pass 1, pass 2 and the verifier left all three agreeing on a counter and a
digit vector that do not depend on the value: the passes compare equal,
the verifier follows, and the first-counter scan ([H23](#h23-the-first-wotsc-counter)), which hashes
the true value, passes whenever no lower counter is acceptable for it
(2 of 8 messages in the host test). Released: a signature that does not
verify, in which a WOTS+C key has signed a second digit vector. Three
faults at the start of a unit, where no order moves them; the second
decoding ([attacks](attacks.md#deterministic-faults-in-every-computation)) reads the encoding, not the value. Found by the
review of 2026-12-30 (G40); reproduced with the test hook below. The sets
with WOTS+C: Bonsai, leanSPHINCS.

**What it does (in `SLH_DECODE_TWICE`, Rust `decode-twice`).** Once the
search or the verifier accepts an encoding, the encoding is hashed again
at that counter by one routine (`wotsc_enc`), from an input and an address
it builds itself, in a buffer with its own poison, and the digits are
compared with that second encoding's by the second decoding
(`digits_diff`). A copy missing in both now gives two different
encodings: refused and counted. A wrong digit vector takes two faults in
each of the three computations, six in all, as for the WOTS sets. The
verifier's own hash is the same routine (it had a copy of the code), so
the encoding at one counter is one piece of flash for the verifier, the
second hashes and the tests.

**Tests.** C `wotsc_input_test`, Rust `repeated_faults`: Bonsai, 8
messages, the bottom key's input left zeros in every computation (repeat
bit 131072): refused and counted 8 of 8 (with `SLH_DECODE_TWICE=0`: 2 of 8
released, the rest refused by the scan); in the second hashes too
(262144): released again, the limit.

**Cost.** One encoding hash a WOTS+C signature and one a verification:
3 d hashes a signature in all (Bonsai: BLAKE2s, leanSPHINCS: Keccak).
Measured: [cost](cost.md).

**Left.** Six faults. The Rust signer's Bonsai hash absorbs the value
without a buffer between, so there the two hashes differ by their calls
only, not by a poison.


### H33: The hash backend bound to the key

**Why.** PK.root binds the tree hash: a backend computing other F, H or T
gives another root, and the final verification refuses. It does not bind
the message functions: a backend table selects PRF_msg and H_msg
(`msg_family`) too, so a table swapped by a fault before begin that keeps
the tree hash and computes them otherwise would sign consistently, verify
internally (the verifier uses the session's backend) and be released, with
R predictable or the digests steered. No two backends built today share a
tree hash with other message functions; the protection was the table's
luck, as the set's was before H24. Besides: the backend was checked
(`backend_fits`) on the argument before its store; a pointer flipped
toward bytes made to look like a table would have been called through; and
the stepped keygen recorded no set digest at all (its keys were refused at
signing until bound). Found in discussion on 2026-12-30, the design
reviewed with Codex.

**What it does.**
- **A function family per backend** (`slh_hash_vt.suite`, Rust
  `Backend::suite`, a required method): one id for every implementation
  that gives the same bytes (SHA-256 in software, optimized, small, on the
  HASH peripheral), its own for each other family (SHAKE256, SHAKE128,
  Keccak, Keccak over ADRSc, ZIP 274's BLAKE2, BLAKE2s). A table that names
  none (0) is refused.
- **The key commits to set and family:** `slh_key.set_digest` is now
  SHA-256("SLH key v1" ‖ the set's digest ‖ the family), C
  `slh_key_commit`, Rust `key_commit`, the same bytes. keygen (the stepped
  one too) and `slh_key_bind` / `Key::bind` (now given the backend) write
  it.
- **Only the build's tables, checked before any call through one** (C):
  `slh_backend_inadmissible` compares the address with the build's tables
  (weak references, so a table the build leaves out is no entry); a copy of
  a table, its bytes the same, has no authority. keygen checks it before
  `key_ctx` (the first call); begin stores the pointer, reads it back and
  checks the stored one with the set and the key's commitment (refused and
  counted). The complements `p_inv` and `vt_inv` are made from the
  read-back pointers before these checks, and begin ends by checking the
  stored pointers against them: made after the checks (as first written), a
  pointer changed between the two got a complement that agreed with it, and
  that one fault passed every later step. (Rust reads `self.p` once, before
  its checks, and makes `p_inv` from that checked value.)
- **At the point of use:** the final check recomputes the commitment
  through the session's set and backend into the error word (refused and
  counted), and recomputes it **again**, separately, into the release key's
  term (`rel_e = e | set_word`). Both uses of one word, as first written,
  fell to one fault zeroing it: the gate passed and the release key was
  right.

A set or backend the key was not made for now needs, at least: the swap;
where a complement holds the pointer (the set in both signers, the C
backend), a second fault at begin, as a swap before the read-back is
checked and one after it disagrees with its complement; and one on each of
the final check's two recomputations. Four for those; three for the Rust
backend, a trait object with no complement (its family is what the final
check recomputes). Was two: the swap in begin's window, and the one word. In host tests only,
`slh_test_admit_backend` admits a table built at run time (the fault
backend, its wrapped backend's family; the shuffle test's wrapper, a family
of its own: its message hashes go through T).

**Tests.** C `params_test`: a copy of the SHA-2 table refused at keygen and
at signing (counted); a SHA-2 key signed on SHAKE refused and counted; an
equivalent implementation (sha2-opt for a key made on sha2) signs; a table
computing SHA-2's functions but naming another family, swapped past begin
with its inverse kept, refused at the final check and counted; a set swapped
the same way with the error word's set term zeroed (test hook 65536):
released, but as noise (removed, the second recomputation: released, and it
verifies). Rust
`backend_family`. The fault-simulation harnesses commit their keys the same
way (the family read from the image's table).

**Cost.** One SHA-256 of 46 bytes more at keygen and begin, two at the final
check (with the set's digest: two of the set's encoding).

**Left** ([G44](gaps.md#g44-calls-through-backend-tables)): the signer still calls through function
pointers (C) and a trait object (Rust); the checks bound which table is
used, not each call through it.

## Cost

The measured cost of each countermeasure (flash, time, the attack it
closes): [cost](cost.md).
