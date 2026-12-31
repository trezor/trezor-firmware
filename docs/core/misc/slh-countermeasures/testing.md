# Testing

[Overview](index.md) · [Attacks](attacks.md) · [Recomputation](recomputation.md) ·
[Shared values](shared-values.md) · [Memory check](memory-check.md) ·
[Set and hash](key-binding.md) · [Around the signer](surroundings.md) ·
[Limits](limits.md) · **Testing**

## In short

The countermeasures are tested on the host: the signer is built with its
test hooks (`SLH_TEST_HOOKS`), the HASH peripheral on a model, and each
test injects one fault and looks at what reaches the caller's buffer after
every step. There is no fault simulation of the compiled image and no
mutation tool on this branch; each kept check was removed once by hand to
see the tests fail.

```sh
make -C core/embed/sec/slh/tests test PYTHON=.venv/bin/python   # everything below but the switches
make -C core/embed/sec/slh/tests switches
core/embed/sec/slh/tests/test_slh_sign fault                    # the fault tests alone
```

## The fault tests

`./test_slh_sign fault`, on SLH-DSA-128s over a hash backend wrapped so
that it can flip one bit of the output of a chosen hash call; where a test
needs another set it says so.

| test | the fault | what it shows |
|---|---|---|
| `fault_test` | one flipped hash output at eleven points of a signature | single-pass signing releases a faulty signature; redundant signing, stepped or in one call, refuses, and the caller's buffer never holds a byte that is not the plain signature's |
| `fault_test` | the stored message digest or the node to sign changed between steps | refused: the second pass derives them again |
| `fault_test` | the session's step number or a pass's unit count moved | refused; nothing written past the signature |
| `unit_fault_test` | one flipped hash output in the middle of every unit of each pass | every one refused, no earlier than its step; the faulted unit is never written |
| `repeat_fault_test` | the same wrong value in both passes: the checksum's shift skipped, a layer's leaf left 0, a FORS index changed | refused by the second decoding; nothing faulty written |
| `repeat_fault_test` | Bonsai: a WOTS+C counter accepted with its zero bit set, in both passes | refused |
| `memory_window_test` | a memory-error flag raised in each window of a signature in turn (begin, every step) | refused in that window, the buffer zeroed; flags between the operations ignored; no window left open |
| `r_twice_test` | the first derivation of R skipped | refused at the switch; no byte of R or anything else was in the caller's buffer |
| `r_thrice_test` | the message left out of the first two derivations of R (128s, Bonsai) | refused by the third |
| `r_thrice_test` | Bonsai: the first acceptable R passed over at begin | refused: the replays repeat the search |
| `top_root_test` | the top root computed wrong; a wrong leaf in the cached top tree; a wrong SK.seed in the hash context with the cache right | each refused in the first pass's top unit, nothing written |
| `begin_pointer_test` | the set's pointer changed inside begin, after its checks | begin refuses; nothing in the caller's buffer |
| `sk_prf_test` | the key's SK.prf zeroed (as a skipped copy leaves it), as given and rebound from its source; the session's copy changed after begin | begin refuses; refused at the switch; nothing in the caller's buffer |
| `params_test` | every built set's digest against the table; a copy of a set, exact or changed; another built set than the key's | the digests match; the copy is not admissible, key generation and signing under it refuse |
| `params_test` | the set swapped past begin's checks with its complement kept, in the first pass and in the second | refused at the switch, and by the last step |
| `params_test` | the set's pointer changed, its complement not | refused at the next step |
| `params_test` | a copy of a backend table; another family than the key's; an equivalent implementation; another family swapped in past begin with its complement kept; the backend pointer alone changed | refused, refused, signs, refused, refused at the next step |

The tests of two faults are the ones a countermeasure of this branch
answers as built (the repeated decoding faults, R's third derivation, a
pointer with its complement). The other two-fault routes are not tested:
they are [out by design](limits.md#two-or-more-faults-in-one-signature).

## Other host and CI checks

- **Known answers.** `test_slh_sign` signs SLH-DSA-SHA2-128s against the
  vendored sphincsplus byte for byte and every set on every backend in
  every mode; `test_secure_bench` checks the secure entry's known answers.
  A redundant signature is the same bytes as a single-pass one.
- **Official vectors** (`fetch_vectors.sh`, then `make acvp bonsai
  leansphincs160`): NIST ACVP for SLH-DSA-128s, the ZIP 274 vectors for
  Bonsai, the leanSPHINCS-160 vectors.
- **Build switches** (`make switches`, `make profiles`): the secure entry
  with each switch changed and under secmon's profile gives the same known
  answers.
- **Production** (`make production`): a `PRODUCTION=1` build refuses
  single-pass signing, signs redundantly, and does not compile with
  redundancy or any other countermeasure off, or with the benchmark
  interface.
- **Stepped interface** (`test_steps_fuzz`): random interleavings of
  stepped signing and key generation against the secure entry; every unit
  of the signature area is the plain one, zero or what the caller left
  there.
- **Stack scrub** (`make stack_scrub_unicorn`, the workflow's stack scrub
  job on T3W1 secmon, and its world emulation job per model by hand):
  every operation run in Unicorn on the world's ELF; no byte of the
  signer's frames left below the entry.
- **CI** (`.github/workflows/core-slh-bench.yml`): the host tests, the
  stack scrub, the footprint per feature and the device benchmarks, which
  check each scheme's known answers on the device.

## The removal check

Done by hand on 2026-12-30, on the code as committed: for each kept check,
a copy of the sources with that one check taken out, rebuilt, and
`./test_slh_sign fault` run. The tests must fail.

| the check taken out | the test that fails |
|---|---|
| the comparison of a second-pass unit with the first pass's digest | `fault_test`, `unit_fault_test` |
| the top root against PK.root | `top_root_test` |
| the second decoding of the WOTS digits | `repeat_fault_test` (the checksum's shift) |
| the second decoding of a WOTS+C encoding | `repeat_fault_test` (the zero bit) |
| the second decoding of the positions | `repeat_fault_test` (a layer's leaf) |
| the second reading of a FORS index | `repeat_fault_test` (a FORS index) |
| R derived again at the switch | `r_twice_test`, `r_thrice_test` |
| R derived a third time as the second pass starts | `r_thrice_test` |
| R written only as the second pass starts | `r_twice_test`, `top_root_test` |
| the signing leaf computed from the key | `top_root_test` |
| the memory window of begin | `memory_window_test` |
| the memory window of a step | `memory_window_test` |
| begin's check of the set, the backend and the key's record | `params_test` |
| the list of the build's backend tables | `params_test` |
| the pointer complements at the end of begin | `begin_pointer_test` |
| the pointer complements at every step | `params_test` |
| the set and family at the switch | `params_test` |
| the set and family in the last step | `params_test` |

All eighteen failed the tests; the sources as they are pass. The SK.prf
checks of the key's record (begin, `set_word`) came later and were not
part of that run; `sk_prf_test` covers them.

It is not a tool and not in CI: after a change to a check, repeat it for
that check.

## Not tested here

- **No fault simulation.** The compiled image is not run under injected
  glitches, skipped instructions or register flips. The host tests fault
  values (a hash output, a stored value, a decision through a test hook),
  not instructions, so they say nothing about which single instruction of
  the compiled code a check hangs on.
- **No mutation tool.** The removal check above is by hand.
- **No device run of the memory window.** `memory_window_test` raises
  simulated flags. That SRAM2's flags rise inside a window on a device,
  and that a window restores what it changed, was not run here.
- **The single-fault items left open** on [limits](limits.md) have no
  test: there is no check to test.
- **Key generation** under faults.
