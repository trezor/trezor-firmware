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
| [G4](#g4-the-fors-public-key-compression) | FORS public key compression: the root-hash route at layer 0 | physical, 5 faults (3 before H29) | low | none: two faults a pass and one in the verifier | documented |
| [G5](#g5-fors-indices-decoded-once) | FORS indices decoded once | physical, 3 faults | low | none: three faults and a 1/k alignment for what another digest's signature reveals | documented |
| [G15](#g15-the-benchmark-interface-is-not-a-production-interface) | the benchmark takes the key, PK.root and the cache from the caller | coreapp | high, if it shipped | a production interface | requirement (a production build with it no longer compiles, H22) |
| [G21](#g21-minor-platform-items) | CRS non-secure; MPCBB, flash SECBB, GPDMA attribution not locked | kernel | low | defence in depth | open |
| [G23](#g23-known-open-routes) | the root-hash route (5 faults; 3 before H29), step boundaries, side channels | physical | - | - | open (known) |
| [G24](#g24-the-final-verification-compares-32-bits) | the final verification compares the root through a 32-bit fold, not all n bytes | physical | low | the n bytes compared as a word | documented |
| [G27](#g27-open-items-of-the-review) | interleaved mode never reads the memory check; `SLH_DEFINES` reaches the C signer only; Rust ignores `SLH_FAULT_LIMIT` and an explicit `SLH_R_TWICE`; production requires neither the final verification nor the mask; secmon SysTick against the I2C driver's same-priority exclusion | various | medium to low | listed | open |
| [G29](#g29-open-items-of-the-second-review) | keygen computed once (route D); decode-twice checks the decoded positions, not the copies used (E); the RAMCFG interrupt routed non-secure; the stack scrub test blind to the entry's frame; the HASH guard one way | various | medium to low | listed | open |
| [G30](#g30-what-the-hardening-leaves-open) | what the hardening measures leave open (interleaved mode, a skipped count, the memory check's reach, the store's provisioning, RNG recovery, TAMPPRIV, public defines, the orders' limit per set, three alike skips on R) | various | low to medium | listed per item | open |
| [G32](#g32-fors-trees-built-from-one-stream) | the sets that draw a FORS tree's secrets from one stream (leanSPHINCS-160) keep the sequential build: the same fault in the same tree in both passes agrees | physical, 2 faults, 1/17 an attempt | medium (leanSPHINCS-160, whose layer trees stand at 1/32) | a third build of each tree (3 faults, about 22% of a signature), or saved stream states for a subtree order (1/136): by measurement | open |
| [G35](#g35-sessions-that-end-uncounted) | abort, a new begin, the idle timeout, a mismatched finish and "caller changed" end a session uncounted; the lockout is in RAM | coreapp, 0 faults | medium: free, unlimited tries (high before H26 closed the mask key's replay) | count every end without a release once pass 2 has written; the persistent store required | open |
| [G38](#g38-the-production-gate) | the production rule requires only redundancy and the digest length: interleaved mode, every other countermeasure off, the RAM lockout, half-applied defines, `SLH_TEST_HOOKS=0`, C and Rust parsing apart | developer, then 1-2 faults | high (latent: no production image yet) | one production gate in C and Rust requiring every countermeasure; switches parsed once | open |
| [G39](#g39-what-the-production-interface-must-do) | what the production interface must do: approve the message in secmon, derive keys per set, copy the message in, no mode flags, the schemes' framing, a per-key count | coreapp/kernel, 0 faults | critical for a production interface | listed | requirement |
| [G41](#g41-the-stores-marker-cleared-however-a-session-ends) | the persistent store's pending marker is cleared whenever no session is left, also after a refusal whose count was skipped | physical, 1 more fault a counted try (store builds) | medium for the persistent lockout | clear the marker only after a release or a counted refusal | open |
| [G42](#g42-memory-windows-fail-open) | a window whose ECC enables were not set (one skipped store, RAMCFG's clock off) reads no flags | physical, 1 more fault | low to medium (lasers on T3W1) | the window's read returns an error unless the enables read back set | open; needs the device |
| [G43](#g43-a-count-from-the-idle-timers-interrupt) | an abort from the idle timer counts collected memory flags, which in store builds talks to the Optiga inside the SysTick handler | none (a failed count or a hang) | low (store builds; not traced in the driver) | abort leaves a pending mark, the next operation counts it | open |
| [G44](#g44-calls-through-backend-tables) | the signer calls the hash backend through function pointers (C) and a trait object (Rust): the table is checked at begin and every step, not each call through it | physical, a pointer or register fault between a check and a call | low (H33 bounds which table) | an integer backend selector and direct calls (Codex's design) | open |

### G4: the FORS public key compression

**Where.** `slh_steps.c` (the last FORS unit's `slh_t_*`) and the verifier
(`slh_sign.c`), the same loop, always at the end of the pass's FORS units:
the FORS shuffle does not move it.

**The issue.** Three deterministic faults (pass 1, pass 2, the verifier)
made the bottom layer's WOTS key sign a wrong FORS public key: the
root-hash route at layer 0. It needs an honest signature through the same
bottom leaf: about 2^63 for 128s, 2^20-2^23 for leanSPHINCS-160 and Bonsai.

**Status.** Five faults since [H29](hardening.md#h29-every-level-of-a-shuffled-tree-hashed-twice): each pass makes the compression
twice and compares, the verifier once. Documented, no further measure. The
same consequence through two faults, a node inside a FORS tree, is
answered by [H30](hardening.md#h30-a-fors-trees-subtrees-in-a-random-order) but for the stream sets
([G32](#g32-fors-trees-built-from-one-stream)).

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

The root-hash route (the same fault on a root's last hash in both passes
and the verifier: three faults before [H29](hardening.md#h29-every-level-of-a-shuffled-tree-hashed-twice), five since each pass makes
that hash twice; [Attacks](attacks.md#deterministic-faults-in-every-computation)), the step boundaries as a trigger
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

- **The interleaved mode** ([H1](hardening.md#h1-masked-release), [H2](hardening.md#h2-r-derived-twice), [H23](hardening.md#h23-the-first-wotsc-counter), [H24](hardening.md#h24-the-parameter-set-bound-to-the-key)): it has no final
  verification at all, so no masked release, no R derived twice, no
  first-counter scan and no set recheck: a forgery route, not a detail
  ([G38](#g38-the-production-gate)).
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
- **The orders' limit** ([H29](hardening.md#h29-every-level-of-a-shuffled-tree-hashed-twice), [H30](hardening.md#h30-a-fors-trees-subtrees-in-a-random-order)): the same fault on the
  same work in both passes still agrees, verifies and is released; what
  the orders decide is how often two blind faults meet, each miss counted
  (3 a boot in RAM, [G35](#g35-sessions-that-end-uncounted)):

  | set | a FORS tree's work | a layer tree's leaf |
  |---|--:|--:|
  | 128s | 1/448 | 1/512 |
  | SHRINCS | 1/320 | 1/512 |
  | 128f | 1/1,056 | 1/8 |
  | Bonsai | 1/576 | 1/128 |
  | Bonsai, custody profile | 1/576 | 1/256 |
  | leanSPHINCS-160 | 1/17 ([G32](#g32-fors-trees-built-from-one-stream)) | 1/32 |
  | leanSPHINCS-128 | 1/768 | 1/256 |
  | 128-24 | 1/192 | (one layer, compared with PK.root) |

  The FORS column counts the tree order too (`SLH_SHUFFLE_FORS`: the
  per-root and signature modes; 1/32 without it). Small trees are the
  scheme's: 128f's layers have 8 leaves, leanSPHINCS-160's two lower layers
  32. A fault inside a leaf's WOTS key also has to meet the chain order
  (1/len more); leanSPHINCS-160's WOTS signatures run their chains in the
  stream's order (the same chain in both passes, but a chain cut short
  does not verify: the final verification's to refuse). An attacker who
  sees which work runs aims past any order. Closing it by count, not by
  chance, takes a third computation of the leaves: about half a signature
  more.
- **R by three alike skips** ([H28](hardening.md#h28-r-derived-a-third-time)): the three derivations run at
  moments the request fixes, so three skips of the same instruction give
  an R without the message, or the next candidate; nothing moves them.
- **A node and its second hash wrong alike** ([H29](hardening.md#h29-every-level-of-a-shuffled-tree-hashed-twice)): two faults a pass,
  met by both passes on the same parent 1/parents of the time above a
  tree's parts, and 1/32 of that inside a part.
- **Smaller items of the review of 2026-12-30** ([H31](hardening.md#h31-review-of-2026-12-30)): a finish at the
  last step without the token, which only a fault reaches, is not counted;
  `mask_draw`'s verdict is a bool from a call (a skipped call may read as
  drawn); a skipped block inside `mask_xor` leaves 32 bytes under a public
  or poison keystream until the copy check wipes and counts it; the C
  signer makes the top layer's WOTS signature before it checks the cache
  unchanged ([H7](hardening.md#h7-the-top-cache-hashed)'s wording: nothing is hidden by it); the WOTS digits are
  checked before the chains use them, not again after (a flip of a stored
  digit between: one shot a computation where no ECC is, route E's gap in
  time).
- **TAMPPRIV** ([H14](hardening.md#h14-tamper-configuration-secure)): not set yet, and the tamper setting is skipped if
  the tamper clock does not start (secmon ignores that result).
- **SLH defines public** ([H18](hardening.md#h18-integration)): only `SLH_*` names are accepted, but the
  defines still reach every downstream library.

### G32: FORS trees built from one stream

Found by the review of 2026-12-29 (shared values); what
[H30](hardening.md#h30-a-fors-trees-subtrees-in-a-random-order) leaves.

**Where.** `slh_steps.c` `fors_unit` (Rust `fors_sign_tree`): a set with
bulk secrets (leanSPHINCS-160) draws a FORS tree's leaf secrets from one
sequential SHAKE256 stream, in leaf order, and builds the tree bottom-up
in index order (`tree_build`). The FORS shuffle orders the trees, not the
work inside one.

**The issue.** As for every set before H30: the same fault at the same
moment of both passes lands on the same node whenever both build the same
tree there, 1 in k (1/17). A wrong value off the revealed leaf's own path
goes into the authentication path and the root alike: the passes agree,
the verifier follows, and the bottom WOTS key signs a second FORS public
key (the grafting route with an honest signature through the same bottom
leaf: 2^20 kept leaves). One skipped squeeze of the stream also shifts
every later secret by one leaf, the revealed one included: a secret of
another index, in a signature that verifies. Two faults. The set's layer
trees give the same kind of chance: a wrong leaf in a layer of 2^5 leaves,
1/32 an attempt ([G30](#g30-what-the-hardening-leaves-open)).

**What would close it.** To be chosen by measurement on the device:

| measure | an attempt succeeds | cost |
|---|---|---|
| a third, independent build of each tree, its root compared with the released opening's ([H30](hardening.md#h30-a-fors-trees-subtrees-in-a-random-order), evaluated) | three faults, 1/17 | one more FORS pass: about 22% of a leanSPHINCS-160 signature with a cached top tree (from the hash counts); k half-roots in the session |
| the subtree order with saved stream states: the stream squeezed once ahead, the sponge kept at each of 8 subtree starts | two faults, 1/136 | about 7% of the FORS work (3% of a signature), 1.4 KB of stack |
| neither | two faults, 1/17 | none; the layer trees stand at 1/32 |

### G35: sessions that end uncounted

Found by the review of 2026-12-29 (release path, caller inputs); the code
checked.

**Where.** `slh_sign_abort` (`slh_steps.c`) zeroes and ends the session
without a detection, with or without `SLH_COUNT_REFUSALS` (only a finish
before the last step counts); so do a new begin over an active session
(the benchmark calls `slh_sign_abort`), the idle timeout, storage lock and
a finish with a mismatched id (`bench/slh_secure_bench.c`). `caller_changed`
refuses uncounted whenever the caller has changed one byte of its buffer
([H6](hardening.md#h6-caller-changes-told-first)). The fault count is in RAM by default (`SLH_FAULT_STORE` 0): 3 a
boot, cleared by a reset.

**The issue.** Whatever only the final verification would catch (a fault
repeated on the same work in both passes: [G30](#g30-what-the-hardening-leaves-open)'s orders, [G32](#g32-fors-trees-built-from-one-stream), the block route) can be tried without
being counted: abort before the last step, or change a byte so the final
check blames the caller. Misses that are counted are cleared by a power
cycle. Together with the step-refusal oracle of the benchmark interface,
the attacker calibrates without limit. With [H26](hardening.md#h26-the-mask-key-unique-across-boots), the aborted session's
units are readable.

**What would close it.** Count every end without a release once pass 2 has
written a masked unit (abort, a new begin, the idle timeout, lock, a
mismatched finish, `caller_changed`), persistently: `SLH_FAULT_STORE` with
`SLH_COUNT_REFUSALS` in production ([G38](#g38-the-production-gate)). A user's cancel after confirming,
during pass 2, is rare enough to count. Bound the caller's
"changed" refusals per boot.

### G38: the production gate

Found by the review of 2026-12-29 (configurations); the code checked.
Latent: no production image can contain the signer yet (the benchmark
interface is refused under `SLH_PRODUCTION`, [H22](hardening.md#h22-the-benchmark-interface-refused-in-production)), so every statement
below is about the configuration the code would allow.

- **What production requires.** `slh_config.h` refuses a production build
  only without redundancy or with fewer than 8 bytes of each unit's
  digest. The interleaved mode is allowed, and the Rust glue's comment
  names it a production mode ([H11](hardening.md#h11-rust-whole-signature-modes-refused-in-production)), but it has no final verification:
  no first-counter scan ([H23](hardening.md#h23-the-first-wotsc-counter)), no R derived twice ([H2](hardening.md#h2-r-derived-twice)), no masked
  release ([H1](hardening.md#h1-masked-release)), no memory-check refusal, no set recheck ([H24](hardening.md#h24-the-parameter-set-bound-to-the-key)). H2's and
  H23's attacks are back there (one and two faults, Bonsai and
  leanSPHINCS-160).
- **Everything else can be turned off.** `SLH_HAVE_VERIFY`,
  `SLH_FAULT_HARDENING` and every `SLH_HARDEN_*`, `SLH_DECODE_TWICE`,
  `SLH_WOTSC_FIRST`, `SLH_MEMORY_CHECK`, `SLH_R_TWICE`, `SLH_MASK_OUTPUT`
  and the shuffles are accepted in a production build through
  `SLH_DEFINES_SECURE` (`build.rs` filters only the `SLH_` prefix).
- **The lockout's defaults.** `SLH_COUNT_REFUSALS` 0 and `SLH_FAULT_STORE` 0
  in both signers: 3 faults a boot, cleared by a reset ([G35](#g35-sessions-that-end-uncounted)).
  `SLH_FAULT_LIMIT` is a C define with no production bound; Rust has the
  constant 3. CI sets `SLH_COUNT_REFUSALS=1` by hand.
- **Half-applied defines.** `build.rs` links the Optiga store only for
  `SLH_FAULT_STORE` exactly `1`: a bare name or `=01` turns the header
  switch on and leaves the weak `slh_fault_persisted` (0) and
  `store_begin` (true), a store that never locks. The same fail-open weak
  functions stand where the memory check's RAMCFG code is not compiled.
- **Test hooks.** `SLH_TEST_HOOKS` is tested with `#ifdef`, so
  `SLH_TEST_HOOKS=0` enables them, and the name passes the prefix filter:
  a RAM bitmask that skips a comparison, the verification or a refusal, and
  `slh_test_admit` admitting any set. (Rust's `test-hooks` feature is not
  reachable from the firmware.)
- **Two signers, two parsers.** One image holds the C and the Rust signer,
  and the caller picks one by variant. `SLH_DEFINES` reaches the C only;
  Rust drops bare names; `00`, `0x0` and `false` are off in C and on in
  Rust, `true` the reverse; the two keep separate pending marks, so each
  can hold one uncounted detection.
- **Not traced.** Internal names (`SLH_IN_APP`, `SLH_HW_MOCK`,
  `SLH_SHARED_SESSIONS`, `SLH_RUST_*`) can be set the same way.

**What would close it.** One production gate, the same in `slh_config.h`
and in the Rust build: the per-root mode, the verifier, the final
verification, the mask, R derived twice, the first-counter scan, every
hardening part, decode-twice, the memory check, counted refusals and the
store (with the real store linked), `SLH_FAULT_LIMIT` at most 3, no test
hooks. Simpler: `build.rs` refuses any countermeasure name in the defines
of a production build. Parse the switches once (bare names as 1, values
normalised, an allowlist of names), hand the result to the Rust build and
check that its effective values equal the C's; drop the weak fail-open
functions in production.

### G39: what the production interface must do

Found by the review of 2026-12-29 (caller inputs). Today's only interface
is the benchmark's (`SMCALL_SLH_SECURE_BENCH`), which takes the key from the
caller ([G15](#g15-the-benchmark-interface-is-not-a-production-interface)); these are requirements for the interface that will replace it,
checked against the core it will reuse.

- **The message approved in secmon.** Secmon signs any message it is
  given: a compromised kernel or coreapp gets valid signatures on its own
  messages. The approval (what the user confirmed) has to be bound inside
  secmon, or the signer's guarantees stop at the kernel.
- **Keys derived per set, in secmon.** A key built from caller-supplied
  parts is bound to whatever set the caller names ([H24](hardening.md#h24-the-parameter-set-bound-to-the-key) compares the set
  with itself then). 128s and SHRINCS share their one-time keys from the
  same seed (`shrincs_keygen` puts the seed into an SLH key as 128s does;
  the same n, layer height, WOTS and hash), so one seed under both signs
  two values with one WOTS key. SLIP-27 separates the schemes by label;
  the interface must derive every key in secmon per scheme label and set,
  store it with its set digest, and never accept seeds, keys or PK.root
  from the caller. Bonsai (the mode in the derivation) and leanSPHINCS-160
  (the profile tag) are separated already.
- **The approved message's digest compared.** R (three times), H_msg
  (four times) and the message's own hash all read one descriptor, built
  once at begin: a length faulted before it is built (the prefix's or the
  message's, to 0) gives a valid, released, uncounted signature on the
  message without its framing, or on a prefix of it. The interface passes
  the digest of what the user approved and the signer compares it with the
  hash it took at begin, into the error word: no extra hash.
- **The message copied into secmon.** The message is hash-checked and then
  read again (`msg_unchanged` before pass 2's derivations, the
  verification, `r_replay`); a non-secure interrupt (they preempt the
  signer) or a non-secure DMA channel can swap it between the check and
  the read: M' between PRF_msg and H_msg, M back for the check, gives a
  valid signature on a ground M' under a known R with no fault. Copy the
  message (bounded) and opt_rand into the session at begin; read each top
  cache leaf once into secmon memory for both the hash and the
  computation; in the Rust glue, no `&[u8]` over memory the caller can
  change (raw pointers, volatile copies).
- **No mode flags, no oracle.** Single-pass signing is a caller flag in the
  benchmark (`SLH_SECURE_FLAG_REDUNDANT`, the one-call SIGN operations):
  with it one fault grafts a tree. The step-refusal and last-error reports
  are a calibration oracle.
- **The schemes' framing.** The stepped benchmark path signs raw bytes for
  Bonsai and SHRINCS (no M' context framing, no sf_root binding), and a
  session's prefix points at shared static buffers (`g_framed`, `g_frame`)
  that a verify call between steps overwrites. Frame in each scheme's
  entry point, into the session.
- **A per-key count.** No signature counter: a caller can exceed
  leanSPHINCS-160's 130,687 requests or Bonsai's 2^21. A persistent per-key
  counter, advanced at begin.
- **Smaller items.** R is in the caller's buffer unmasked from its write
  until the mask is applied, several hashes later (a non-secure interrupt
  can read it); the session's busy word is one store (a skipped store
  allows a nested begin from an interrupt); a skipped
  `probe_write_access` would let `sig` point into secure RAM, where the
  refusal's wipe and the release's XOR write about 7.8 KB (not verified).

### G41: the store's marker cleared however a session ends

Found by the review of 2026-12-30 (session); read from the code. Builds
with the persistent store only (`SLH_FAULT_STORE`, off by default).

**Where.** `bench/slh_secure_bench.c` (the dispatcher's
`slh_fault_store_end` once no session is open), `slh_fault_store_optiga.c`.

**The issue.** The pending marker ([H9](hardening.md#h9-the-persistent-stores-pending-marker)) answers a signature that never
ended. It is cleared whenever an operation leaves no session open: also
after a step that refused. Skip the one call that counts a pass-2
mismatch, then cut the power: the step has returned, no session is open,
the marker was cleared, and the RAM mark of `SLH_COUNT_REFUSALS` dies with
the reset. Nothing persists, with both switches that [G35](#g35-sessions-that-end-uncounted) and [G38](#g38-the-production-gate) name
as the closure. One more fault a try.

**What would close it.** Clear the marker only after a finish that returned
the signature's length, or when the count advanced in that operation;
otherwise leave it for the next begin to count. That also counts the
uncounted ends of G35 in the store, with no new state. A cancel then
costs a persistent count (10 a wipe): the production interface has to
decide which ends are the user's ([H9](hardening.md#h9-the-persistent-stores-pending-marker) asks for refusal counting off with
the store for that reason; G35 and G38 ask for both).

### G42: memory windows fail open

Found by the review of 2026-12-30 (session); read from the code.

**Where.** `stm32u5/slh_memory_ecc.c`: `slh_memory_begin` sets SEIE and DEIE
(the flags rise only with them set, [H5](hardening.md#h5-memory-check-windows)); `slh_memory_errors` and
`slh_memory_end` read the flags.

**The issue.** One skipped store of IER at a window's start, or RAMCFG's
clock off, and the flags never rise: the window reads 0 and the memory
check sees nothing, for that operation. A laser flip in that window
(between two faults that agree) is then uncounted.

**What would close it.** The two reads return an error bit unless SEIE and
DEIE read back set and the clock is on (about 20 B). Not built here: it
cannot be tested off the device, and a readback that behaves otherwise on
the part would refuse every signature.

### G43: a count from the idle timer's interrupt

Found by the review of 2026-12-30 (session); the driver not traced.

**Where.** `slh_sign_abort` counts the memory flags a session collected
([H27](hardening.md#h27-memory-errors-counted-when-a-session-ends)); the benchmark's idle timeout ends sessions from the SysTick
handler (`idle_expired`, `end_all`), whose comment says no Optiga traffic
runs there.

**The issue.** In a build with the persistent store, that count writes the
Optiga's counter from inside the SysTick handler, where the I2C handlers
cannot run: a failed count (signing refused until a reboot) or a hang.
Only with a memory error collected in the session that timed out.

**What would close it.** The abort leaves a pending mark; the next
operation's entry counts it.


### G44: calls through backend tables

**Where.** C: every hash goes through `hc->vt->...` (and `st->hc->vt` in
the streams); Rust: through `&dyn Backend`, whose vtable is a second
pointer with no inverse.

**The issue.** [H33](hardening.md#h33-the-hash-backend-bound-to-the-key) makes sure the table the session holds is one of the
build's and of the key's family, at begin, at every step (`vt_inv`, C) and
at the final check. Between those checks a call loads its target from the
table through the pointer: a fault on the register that holds the pointer
or the target, between the check and the branch, can call elsewhere. A
check on a Rust trait object (`suite()`) itself dispatches through the
vtable it would check, and pointer equality of vtables is not an identity
in Rust.

**What would close it** (Codex's design, 2026-12-30): carry the backend as
an integer selector (with a code of Hamming distance 3 or more, checked at
every operation) and dispatch through a closed `switch` to direct calls to
statically bound implementations, C and Rust (no `&dyn Backend` in the
production session, the default slots' dynamic dispatch removed); inspect
the linked code for jump tables and indirect veneers. A rework of the hash
layer in both signers.

**Status.** Open; low, as H33 bounds the table, and a forged one needs a
precise multi-bit pointer value.

## Cost

The measured cost of each countermeasure (flash, time, the attack it
closes): [cost](cost.md).
