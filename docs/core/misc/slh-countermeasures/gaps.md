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
| [G27](#g27-open-items-of-the-review) | interleaved mode never reads the memory check; `SLH_DEFINES` reaches the C signer only; Rust ignores `SLH_FAULT_LIMIT` and an explicit `SLH_R_TWICE`; production requires neither the final verification nor the mask; secmon SysTick against the I2C driver's same-priority exclusion | various | medium to low | listed | open |
| [G29](#g29-open-items-of-the-second-review) | keygen computed once (route D); decode-twice checks the decoded positions, not the copies used (E); R grinding trusts pass 1's candidate (F); the RAMCFG interrupt routed non-secure; the stack scrub test blind to the entry's frame; the HASH guard one way | various | medium to low | listed | open |
| [G30](#g30-what-the-hardening-leaves-open) | what the hardening measures leave open (interleaved mode, a skipped count, the memory check's reach, the store's provisioning, RNG recovery, TAMPPRIV, public defines) | various | low to medium | listed per item | open |
| [G31](#g31-the-node-below-a-layer-root) | the layer tree's near-root levels have one or two parents: the same H call skipped in both passes leaves a stale node in the authentication path, which the verifier climbs too | physical, 2 faults, 1/4 an attempt | high: breaks the hardened level, every set with d >= 2 | the authentication-path nodes of the top cut levels recomputed apart and compared | open |
| [G32](#g32-a-fors-trees-inner-nodes) | FORS trees are built in index order: one skipped `thash` at the same index in both passes puts a stale node into the authentication path | physical, 2 faults, about 1/35 an attempt | high for Bonsai and leanSPHINCS-160 | an order inside each FORS tree and the near-root recheck of G31 | open |
| [G33](#g33-r-derived-twice-by-the-same-code) | both derivations of R run the same function: one skip of the message absorption in each makes R independent of the message, every signature valid | physical, 2 faults a signature, nothing counted | medium to high (Bonsai, leanSPHINCS-160) | the second derivation built another way; absorbed lengths checked into `r_diff` | open |
| [G34](#g34-the-mask-key-replayed-across-boots) | the mask key repeats across boots: its count restarts at boot and nothing checks that the RNG words landed | physical + coreapp, 1 skip a session after one clean run | high: removes the masked release | the mask base derived twice and compared, the draw checked, a per-boot secret | open |
| [G35](#g35-sessions-that-end-uncounted) | abort, a new begin, the idle timeout, a mismatched finish and "caller changed" end a session uncounted; the lockout is in RAM | coreapp, 0 faults | high with G34, medium alone: free, unlimited tries | count every end without a release once pass 2 has written; the persistent store required | open |
| [G36](#g36-memory-errors-dropped-with-a-refused-step) | a window's ECC flags are kept only while the session is active and counted only in the final check: a refused step or an abort drops them | physical + coreapp, 2 RAM flips | high with G35 | flags counted when each window closes | open |
| [G37](#g37-the-wotsc-zero-bit-decoded-once) | WOTS+C's leading zero bits are not in `digits_diff`: a counter that fails only on them, skipped in both passes and the verifier, signs a second digit vector | physical, 3 faults (Bonsai) | medium (the level of H23) | the zero bits in the second decoding | open |
| [G38](#g38-the-production-gate) | the production rule requires only redundancy and the digest length: interleaved mode, every other countermeasure off, the RAM lockout, half-applied defines, `SLH_TEST_HOOKS=0`, C and Rust parsing apart | developer, then 1-2 faults | high (latent: no production image yet) | one production gate in C and Rust requiring every countermeasure; switches parsed once | open |
| [G39](#g39-what-the-production-interface-must-do) | what the production interface must do: approve the message in secmon, derive keys per set, copy the message in, no mode flags, the schemes' framing, a per-key count | coreapp/kernel, 0 faults | critical for a production interface | listed | requirement |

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
variant. The same consequence through two faults, a node inside a FORS
tree: [G32](#g32-a-fors-trees-inner-nodes).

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
- **TAMPPRIV** ([H14](hardening.md#h14-tamper-configuration-secure)): not set yet, and the tamper setting is skipped if
  the tamper clock does not start (secmon ignores that result).
- **SLH defines public** ([H18](hardening.md#h18-integration)): only `SLH_*` names are accepted, but the
  defines still reach every downstream library.

### G31: the node below a layer root

Found by the review of 2026-12-29 (shared values); read from the code, not
yet reproduced by a host test or the fault simulation.

**Where.** `slh_sign.c` `tree_shuffled` (Rust `core.rs` `Shuffled::tree`):
each cut level's parents are computed in a random order (`shuffle(order,
pairs)`), and the authentication path's sibling is copied from the level's
buffer before the next level is computed.

**The issue.** The last levels below a layer's root have two parents and
one: the random order is one bit, or none. Skipping the same H call (or its
store) in both passes, at the same instruction, leaves that parent's slot
holding the node the alternating buffer held two levels down. The
attacker chooses the moment; the passes' orders agree with probability 1/2
and the stale node is the path's sibling with probability 1/2: 1/4 an
attempt. The stale node goes into the authentication path and into the
root alike, so both passes agree on a wrong layer root, the final
verification climbs the released path to the same wrong root, and the
layer above signs it: a WOTS key signs a foreign root. At layer d - 2 the
top WOTS key is then used for two roots: the grafting route, a full
forgery. Every set with d >= 2 (128s, 128f, SHRINCS, Bonsai,
leanSPHINCS-160); the top layer itself is checked against PK.root.

**Why the countermeasures miss it.** The redundancy compares the passes,
which agree; the verifier recomputes from the released path, which carries
the stale node; the shuffle that answers [H21](hardening.md#h21-the-layer-trees)'s route A has no room near
the root ([shuffles](shuffles.md#what-remains) notes the effect, nothing rated it). A miss (the
passes' orders differ) is counted: 3 a boot in RAM, cleared by a reset
([G35](#g35-sessions-that-end-uncounted)).

**What would close it.** Recompute every authentication-path node of the
top two or three cut levels from its children at another moment (into the
other buffer, after the level is done) and compare; a difference refuses
and counts. At most 7 extra H calls a layer; the route then needs four
faults. With the persistent store the misses are bounded too.

### G32: a FORS tree's inner nodes

Found by the review of 2026-12-29 (shared values); read from the code.

**Where.** `slh_sign.c` `tree_build` (called by the FORS units in
`slh_steps.c`, or the backend's `fors_tree`), Rust the same: a FORS tree is
built bottom-up in index order. The FORS shuffle orders the trees, not the
nodes inside one.

**The issue.** One skipped `thash` (or store) at the same index in both
passes leaves the slot of the node above holding a stale value; if that node
is on the revealed leaf's authentication path, it goes into the path and
into the tree's root alike. The passes agree, the verifier recomputes the
same wrong FORS public key, and the bottom layer's WOTS key signs it: that
key then signs two FORS keys (with an honest signature through the same
bottom leaf), the grafting route. The two passes run the same tree at the
same point with probability about 1/k (the FORS shuffle), the node is on the
path about 1/2: about 1/35 an attempt. Practical where an honest signature
through the same bottom leaf is cheap: Bonsai and leanSPHINCS-160 (2^20 to
2^23 signatures, less with [G33](#g33-r-derived-twice-by-the-same-code)); not 128s, 128f or SHRINCS. [G4](#g4-the-fors-public-key-compression)'s
route (the FORS public key's compression) is the same consequence through
three faults.

**What would close it.** An order inside each FORS tree (the two-level
in-tree shuffle in [shuffles](shuffles.md) estimates 1/57,344 for 128s) and the
recheck of [G31](#g31-the-node-below-a-layer-root) near the tree's root.

### G33: R derived twice by the same code

Found by the review of 2026-12-29 (shared values); read from the code.

**Where.** `slh_steps.c`: pass 1 derives R in `steps_digest` and pass 2
again in `r_again`, both through `r_base` and the same message code
(`slh_msg.c`, `zip_rnd_begin` for Bonsai, the PRF_msg of the other modes).

**The issue.** [H2](hardening.md#h2-r-derived-twice) derives R twice so that one fault on R is caught, but
both derivations run the same instructions on the same inputs. Skipping the
absorption of the message (`blake2b_Update(b, mv->msg, mv->msg_len)`) at the
same instruction in both makes R independent of the message; the two Rs
agree, the signature is valid, nothing is counted. With R predictable the
attacker steers messages onto one FORS instance (the attack H2 answers:
about 2,000 such signatures, Li et al.). Two precise faults a signature,
on Bonsai and leanSPHINCS-160 (R deterministic). The same holds for
`h_msg`: its three computations run the same code.

**What would close it.** Build the second derivation another way (the
message absorbed in other pieces, through another call path), and after
each absorption check the hash state's length counter (BLAKE2b's `t`, the
SHA-256 bit count) against the expected length, into `r_diff` (and the
error word for `h_msg`): a skipped update is then a counted difference.

### G34: the mask key replayed across boots

Found by the review of 2026-12-29 (release path); the code checked.

**Where.** `slh_steps.c` `begin_body` (Rust `steps.rs` the same): K =
SHA-256(8 RNG words ‖ count ‖ SK.prf), the count a RAM static
(`mask_count`) that restarts at 1 every boot; the RNG words are written into
a seed buffer poisoned with 0x6D, and nothing checks that they landed.

**The issue.** One skipped draw loop leaves K = f(poison, count, SK.prf):
the same in the first session of every boot. One skipped
`sha256_Update(&c, seed, ...)` leaves K = SHA-256(SK.prf): the same in
every session. A clean signature with the same skip gives the keystream
(masked buffer XOR released signature). From then on, every session the
attacker gives the same skip has a readable buffer: a faulty unit that both
passes agreed on (a fault repeated in both passes, which only the final
verification would refuse) is read out and the session aborted, uncounted
([G35](#g35-sessions-that-end-uncounted)). This removes [H1](hardening.md#h1-masked-release)'s barrier for one fault a session: H1's
"never the same twice in a boot" is true, and beside the point.

**What would close it.** Derive the mask base twice through separate calls
and compare (refuse and count a difference); check positively that the
draw landed (the seed is not the poison, a word that counts the draws);
mix in a secret drawn at secmon start (or derived from a device key), so
that K cannot repeat across boots even with the RNG skipped.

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
repeated in both passes: [G31](#g31-the-node-below-a-layer-root), [G32](#g32-a-fors-trees-inner-nodes), the block route) can be tried without
being counted: abort before the last step, or change a byte so the final
check blames the caller. Misses that are counted are cleared by a power
cycle. Together with the step-refusal oracle of the benchmark interface,
the attacker calibrates without limit. With [G34](#g34-the-mask-key-replayed-across-boots), the aborted session's
units are readable.

**What would close it.** Count every end without a release once pass 2 has
written a masked unit (abort, a new begin, the idle timeout, lock, a
mismatched finish, `caller_changed`), persistently: `SLH_FAULT_STORE` with
`SLH_COUNT_REFUSALS` in production ([G38](#g38-the-production-gate)). A user's cancel after confirming,
during pass 2, is rare enough to count. Bound the caller's
"changed" refusals per boot.

### G36: memory errors dropped with a refused step

Found by the review of 2026-12-29 (release path); the code checked.

**Where.** `slh_sign_step` keeps a window's ECC flags (`slh_memory_end`) in
`s->mem_err` only while the session is still active, and `final_check`
counts them. A step that refuses zeroes the session first; an abort drops
everything.

**The issue.** State that stays in RAM between steps (`s->a.node`,
`s->a.digest`) can be flipped at the same step boundary in both passes (the
caller sets the timing): a double-bit flip that ECC detects but nothing
counts, because the session never reaches the final check ([G35](#g35-sessions-that-end-uncounted)), gives
consistent faulty units (a layer's WOTS signature over a flipped node, FORS
secrets at flipped indices). On T3T2 (no ECC, [G30](#g30-what-the-hardening-leaves-open)) single-bit flips leave
no flag at all. Between steps no window is open at all ([H5](hardening.md#h5-memory-check-windows)).

**What would close it.** Count the flags when each window closes (in
`slh_sign_step` and begin), including in steps that refuse; read them once
more at the start of each step for what happened between steps.

### G37: the WOTS+C zero bit decoded once

Found by the review of 2026-12-29 (shared values); read from the code.

**Where.** `slh_sign.c` `digits_diff` (the second decoding,
`SLH_DECODE_TWICE`), Rust `core.rs` the same: for WOTS+C it reads the digits
from bit `wotsc_zero` on and checks them and their sum, not the leading
zero bits. Bonsai has `wotsc_zero` = 1.

**The issue.** The attacker computes offline, from public data, a counter
c' below the signer's first acceptable counter whose digits sum to the
target but whose zero bit is set. Skipping the zero test at c' in both
passes' searches and in the verifier's check makes all three accept c'; the
first-counter scan ([H23](hardening.md#h23-the-first-wotsc-counter)) passes, as no counter below c' is acceptable; a
key signs a second digit vector. About half of messages have such a c'.
Three faults, the level of H23's route.

**What would close it.** The zero bits read and checked in `digits_diff`
(a few instructions, C and Rust).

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
- **The message copied into secmon.** The message is hash-checked and then
  read again (`msg_unchanged` before pass 2's derivations, the
  verification, `r_again`); a non-secure interrupt (they preempt the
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

## Cost

The measured cost of each countermeasure (flash, time, the attack it
closes): [cost](cost.md).
