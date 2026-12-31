# Testing

[Overview](index.md) · [Attacks](attacks.md) · [Recomputation](recomputation.md) ·
[Shared values](shared-values.md) · [Memory check](memory-check.md) ·
[Set and hash](key-binding.md) · [Around the signer](surroundings.md) ·
[Limits](limits.md) · **Testing**

## In short

The countermeasures are tested on the host, in the crate's own tests
(`rust/trezor-slh/tests`): the signer is built with its test hooks (the
feature `test-hooks`, never in a release), the HASH peripheral on a model
of its engine, and each test injects one fault and looks at what reaches
the caller's buffer after every step. There is no fault simulation of the
compiled image and no mutation tool on this branch; each kept check was
removed once by hand to see the tests fail.

```sh
cd rust/trezor-slh
./switches.sh test                                   # every feature combination
ONLY=all-schemes ./switches.sh test --test faults --test repeat --test steps   # the fault tests alone
make -C ../../core/embed/sec/slh/tests test          # the benchmark's entry over the glue
```

## The fault tests

In `tests/faults.rs`, `tests/repeat.rs` and `tests/steps.rs`, on
SLH-DSA-128s unless a row names another set. A hash backend wrapped so
that it can flip one bit of the output of a chosen hash call gives the
computation faults; hooks in the signer give the rest.

| test | the fault | what it shows |
|---|---|---|
| `one_fault` | one flipped hash output in the middle of every unit of each pass; a sample of them through one call; every 61st hash call of a small pruned WOTS+C set | every one in 128s refused; of the small set's, nine in ten or more refused and the rest without effect (the plain signature); the caller's buffer never holds a byte that is not the plain signature's |
| `unit_not_computed` | a unit of pass 2 not computed, each unit in turn | refused at that unit; nothing left in the buffer |
| `state_and_control_faults` | the stored message digest or the node to sign changed between steps, in either pass | refused: each pass derives them itself |
| `state_and_control_faults` | the session's step number or a pass's unit count moved, in either pass; a FORS tree of pass 2 computed twice | refused; nothing written past the signature |
| `repeated_faults` | the same wrong value in both passes: a checksum digit left 0, a layer's leaf left 0, a FORS index changed | refused by the second decoding; the buffer zeroed |
| `repeated_faults` | a WOTS+C digit changed after the sum, in both passes (a small set, Bonsai, leanSPHINCS-160); Bonsai: a counter accepted with its zero bit set | refused |
| `memory_windows` | a memory-error flag, a double error or a corrected single one, raised in each window of a signature in turn (begin, every step; redundant and single-pass) | refused in that operation, the buffer zeroed (a refused begin wrote nothing); flags between the operations ignored; no window left open |
| `r_twice` | the first derivation of R skipped, or made without the message (128s, Bonsai, leanSPHINCS-160) | refused at the switch; no byte of R or anything else was in the caller's buffer |
| `r_thrice` | the message left out of the first two derivations of R (128s, Bonsai, leanSPHINCS-160) | refused by the third, as pass 2's first step starts; nothing was written |
| `r_thrice` | Bonsai, leanSPHINCS-160: the first acceptable R passed over at begin | refused: the replays repeat the search |
| `wrong_top_cache` | wrong leaves in the cached top tree | refused in the first pass's top unit, nothing left |
| `damaged_seed_with_cache` | a wrong SK.seed in the key the hash context is set up from (one bit; all but four bytes), the cache right; all four schemes | refused in the first pass's top unit; no byte was in the buffer |
| `parameter_set`, and `digests` in `src/params.rs` | every built set's digest against the table; a changed copy of a set; an exact copy; another built set than the key's | the digests match; a changed copy makes no key and signs nothing; an exact copy is the same set; another set is refused |
| `set_reference_and_record` | the session's reference to the set against its complement, changed before a step of either pass, of a single-pass session, and before finish | refused at that step, the whole buffer zeroed; finish gives no length |
| `set_reference_and_record` | the session's record of the key's set changed (as a set hashing to another digest), in the first pass and in the second | refused at the switch before anything is written, and by the last step |
| `sk_prf_bound` | the key's SK.prf zeroed (as a skipped copy leaves it), as given and bound again from its source; the session's copy changed after begin | begin refuses; refused at the switch (a single pass: the last step); nothing left in the caller's buffer |
| `backend_family` | a key made on SHA-2 signed on SHAKE; on the HASH backend's model; on a backend that names no family | refused; signs, the same bytes; no key and no signature |

A top root computed wrong is one of `one_fault`'s cases (the fault in the
top unit of pass 1).

The tests of two faults are the ones a countermeasure of this branch
answers as built (the repeated decoding faults, R's third derivation).
The other two-fault routes are not tested: they are
[out by design](limits.md#two-or-more-faults-in-one-signature).

## Other host and CI checks

- **Known answers.** `tests/xcheck.rs` compares keys, top caches and
  signatures byte for byte with answers recorded from the C signer this
  crate was ported from (`tests/data/xcheck.txt`), every set in every
  signing mode, one call and in steps; `tests/schemes.rs` the schemes'
  wrappers and the SLIP-28 vectors; `tests/stm32_hash.rs` the HASH backend
  on its engine model against the software backend. A redundant signature
  is the same bytes as a single-pass one (`tests/steps.rs`).
  `test_secure_bench` checks the benchmark entry's known answers through
  the glue.
- **Official vectors** (`core/embed/sec/slh/tests/fetch_vectors.sh <dir>`,
  then `SLH_VECTORS=<dir>`): NIST ACVP for SLH-DSA-128s on SHA-2 and SHAKE
  (`tests/acvp.rs`), BIP 363's, the ZIP 274 vectors and the
  leanSPHINCS-160 vectors (`tests/official.rs`).
- **Build switches** (`switches.sh`): the crate's tests with the defaults,
  every scheme, `small`, each countermeasure off on its own and all off,
  no verifier, progress by steps, the image's primitives, the firmware's
  two variants and its limits, the digest length at 4 and 32 bytes, and
  production. Clippy runs on the same rows, for the library alone and with
  the tests.
- **Production** (`make -C core/embed/sec/slh/tests production_rust`, and
  the `production` row): a production build refuses single-pass signing,
  signs redundantly, and does not compile with redundancy or any other
  countermeasure off, or with the benchmark interface.
- **The signer as compiled** (`make hw_wots_unicorn stack_scrub_unicorn`,
  the workflow's job on T3W1 secmon, and its world emulation job per model
  by hand): the HASH backend's WOTS-key routine run in Unicorn against the
  scheme, with no secret word left on its stack; every operation run on
  the world's ELF, with no byte of the signer's frames left below the
  entry.
- **CI** (`.github/workflows/core-slh-bench.yml`): the host tests, the
  signer as compiled, the footprint per feature and the device benchmarks,
  which check each scheme's known answers on the device.

## The removal check

Done by hand on 2026-12-30, on the code as committed: for each kept check,
a copy of the crate with that one check taken out, rebuilt with every
scheme, and the three fault test files run. The tests must fail.

| the check taken out | the test that fails |
|---|---|
| the comparison of a second-pass unit with the first pass's digest | `one_fault`, `unit_not_computed`, `state_and_control_faults` |
| the top root against PK.root | `wrong_top_cache`, `damaged_seed_with_cache` |
| the second decoding of the WOTS digits | `repeated_faults` (the checksum digit) |
| the second decoding of a WOTS+C encoding | `repeated_faults` (the digit, the zero bit) |
| the second decoding of the positions | `repeated_faults` (a layer's leaf) |
| the second reading of a FORS index | `repeated_faults` (a FORS index) |
| R derived again at the switch | `r_twice` |
| R derived a third time as the second pass starts | `r_thrice` |
| R written only as the second pass starts | `r_twice`, `r_thrice`, `damaged_seed_with_cache`, `set_reference_and_record` |
| the signing leaf computed from the key | `damaged_seed_with_cache` |
| the memory window of begin | `memory_windows` |
| the memory window of a step | `memory_windows` |
| begin's check of the set and the family against the key's record | `parameter_set`, `backend_family`, `session_refusals` |
| the list of admissible sets | `parameter_set` |
| a backend must name a family | `backend_family` |
| the reference's complement at every step | `set_reference_and_record` |
| the reference's complement in finish | `set_reference_and_record` |
| the set and family at the switch | `set_reference_and_record` |
| the set and family in the last step | `set_reference_and_record` |
| every unit released, in the last step | `state_and_control_faults` |
| the reference's complement at the end of begin | none |

Twenty of the twenty-one failed the tests; the sources as they are pass.
The one without a test is the comparison that ends begin: a host test
cannot change the session's reference inside begin, and no hook was added
for it. The same comparison at the next step, which a test holds, meets a
reference changed there one step later.

The SK.prf checks of the key's record (begin, `set_intact`) came later and
were not part of that run; `sk_prf_bound` covers them.

It is not a tool and not in CI: after a change to a check, repeat it for
that check.

## Not tested here

- **No fault simulation.** The compiled image is not run under injected
  glitches, skipped instructions or register flips. The host tests fault
  values (a hash output, a stored value, a decision through a test hook),
  not instructions, so they say nothing about which single instruction of
  the compiled code a check hangs on.
- **No mutation tool.** The removal check above is by hand.
- **No fuzzing of the stepped interface** against the benchmark's entry.
- **No device run of the memory window.** `memory_windows` raises
  simulated flags. That SRAM2's flags rise inside a window on a device,
  and that a window restores what it changed, was not run here.
- **The single-fault items left open** on [limits](limits.md) have no
  test: there is no check to test.
- **Key generation** under faults.
- **No second independent read** of this signer as it is now
  ([limits](limits.md#in-short)).
