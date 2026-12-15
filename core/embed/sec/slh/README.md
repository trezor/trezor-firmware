# SLH-DSA signer with pluggable hash backends

A FIPS 205 SLH-DSA signer (`slh_sign.c`, WOTS in `slh_wots.c`) on a
pluggable tweakable-hash layer (`slh_hash.c`, `inc/sec/slh_hash.h`), with
software and STM32U5 HASH-peripheral backends. The signer also takes the
shapes of the SPHINCS-family drafts (per-layer heights with pruning,
WOTS+C, FORS or PORS+FP: SHRINCS, SHRIMPS, Bonsai, leanSPHINCS), so their
costs can be measured on the same code; only `128s` and `128f` are
FIPS 205.

It is built only into `--benchmark` firmware (`sec/slh_bench`), in the
secure world: secmon on T3W1, the kernel on the other models, the emulator
process. The benchmark app reaches it through `slh_secure_bench()`
(`inc/sec/slh_secure_bench.h`), a syscall from the coreapp and, on T3W1,
an smcall from the kernel. See
[docs/tests/slh-benchmarks.md](../../../../docs/tests/slh-benchmarks.md).

## Profiles (`inc/sec/slh_config.h`)

The limits that size the stack frames and per-key state, and the parameter
sets built, come from a profile chosen per project by a cargo feature of
`sec`: the default (every set), `slh_profile_all_but_128f` (kernel: n <= 20,
d <= 7, k <= 18) and `slh_profile_128s_shrincs` (secmon: 128s and the SHRINCS
fallback, n = 16; only the HASH backends and the software SHA-2 ones). The
smaller profiles also drop the HASH driver's intermediate backends, its
n != 16 fallbacks under n = 16, and the cycle profile.
`make -C tests profiles` checks both.

## Interface (`inc/sec/slh_hash.h`)

Every hot hash is `Hash(PK.seed || ADRS || data)`. A backend owns that
framing, the ADRS byte layout and any precomputation over PK.seed:

| Slot | Used for | Notes |
|---|---|---|
| `seed` | once per key | midstate, seed block, or saved HASH context |
| `thash` | F, H, PRF | input ≤ 2n, caller keeps no state |
| `t_begin/absorb/finish` | T_len, T_k | streamed: chain ends and FORS roots are never buffered |
| `chain`, `wots_leaf`, `fors_leaf`, `fors_tree` | optional fast paths | NULL: the core loops over `thash` |

H_msg and PRF_msg run once per signature and stay in the scheme layer.
With one backend, `-DSLH_HASH_ONLY=slh_hash_x` makes the calls direct.

## Backends

| Backend | Hash | Where | Notes |
|---|---|---|---|
| `sha2` | SHA-256 (FIPS 205 SHA2, cat. 1) | everywhere | midstate after the padded PK.seed block |
| `sha2-opt` | same | everywhere | chain, WOTS-key and FORS-leaf slots: one compression per F from a block built once per chain |
| `shake` | SHAKE256 (FIPS 205 SHAKE) | everywhere | one Keccak-f per F/H |
| `sha2-hw-seed-replay-236c` | SHA-256 on the HASH peripheral | STM32U5, secure world | chain steps, FORS leaves and tree nodes in C (-O2, two inline-assembly bursts; `SLH_HW_C=0`: Thumb-2 in `slh_hw_chain_thumb2.S`); re-sends the 64-byte seed block per digest. The one to use: documented behaviour of the peripheral only. `236c`: an F takes 236 cycles on a Safe 7 |
| `sha2-hw-ctx` | same | STM32U5, secure world | as seed-replay, resuming each digest from a saved context instead of the seed block; kept for benchmarks |
| `sha2-hw-ctx-exact` | same | STM32U5, secure world | as ctx, with a context captured for each first ADRS word; kept for benchmarks |

Every SHA-2 backend gives the same keys and signatures. `sha2-hw`,
`-opt`, `-opt2`, `-opt3` and `-opt4` are the steps from the C driver to
`sha2-hw-seed-replay-236c`, kept for the host tests; `keccak` (SHAKE
layout with Keccak-256) is a placeholder for an Ethereum-oriented variant.

### How a HASH digest starts

The peripheral cannot load a midstate, so every digest has to get past the
64-byte seed block first. Three ways, measured on a Safe 7 (silicon
`0x10016476`; one firmware with the C digests, its secmon built for
n <= 20; medians of five SLH-DSA-SHA2-128s runs, signing with the top tree
cached, USB interrupts on; cycles per F in a 512-step chain):

| Backend | Start | Cycles per F | Keygen | Sign | Against seed replay |
|---|---|---:|---:|---:|---:|
| `sha2-hw-seed-replay-236c` | the seed block again: one `CR` write, PK.seed, twelve zero words from a register | 236.4 | 476.5 ms | 3,258.4 ms | |
| `sha2-hw-ctx` | INIT, then 22 saved context registers with the digest's first ADRS word written into `CSR1` | 213.6 | 442.3 ms | 3,045.9 ms | -6.5% |
| `sha2-hw-ctx-exact` | INIT, then the 22 registers of a context captured with that first word | 213.1 | 446.6 ms | 3,085.2 ms | -5.3% |

`sha2-hw-seed-replay-236c` is the default, named after its cycles per F.
With the assembly digests (`SLH_HW_C=0`), where the change was measured, it
went from 277.2 cycles and 3,716.4 ms with two `CR` writes and the whole
block loaded from memory (`SLH_HW_CR_ONCE=0 SLH_HW_SEED_ZEROS=0`) to 240.5
and 3,397.7: 9% off a signature and more than half of what the saved
context had over it. It uses the peripheral only as ST documents it, and
keeps no state between digests.

The context backends are faster by a compression of the seed block, less
22 register writes, and rest on behaviour ST does not document:

- `sha2-hw-ctx`: that `CSR1` holds the pending data word, and that
  `CSR22..37` can be left out after the seed block. One context per key.
- `sha2-hw-ctx-exact`: only that `CSR22..37` can be left out: the 22
  registers go back as they were read. One context per first ADRS word
  (the layer and the top of the tree address: one per layer of a
  signature), captured on demand into a table of eight.

Both check two chain steps against the seed block when a key is set up and
fall back to it on a mismatch (`SLH_HW_CTX_SELFCHECK_WIDE=1`: four first
words, both digest lengths, 160 bits). What the Safe 7 showed
(`tests/slh_hw_context_probe.c`, software SHA-256 as the oracle):

- no wrong digest in 16 million comparisons: eight ways to start a digest
  over 48 first words (every bit alone, zero, all ones, address-like,
  random), 129 tail lengths and seven predecessor states (a finished
  digest, two kinds of half-fed message, another message's 38 registers,
  the multi-part DMA bit in `CR`, the clock gated, the peripheral reset),
  then the chain, tree node and FORS leaf digests themselves, with new
  random inputs in each of 156 runs (144 with the assembly digests, 12
  with the C ones);
- other values written into `CSR22..37` read back, and INIT, which every
  restore starts with, cleared them all; the values a context holds there
  depend on the state, and the engine ignores them;
- a timer interrupt swept over the restore hit every paired store, about
  130 times per sweep, and changed no digest; USB interrupts on or masked
  made no difference;
- INIT already leaves in `CSR2` and `CSR5` what the context holds there:
  20 writes would do;
- a complemented value in one restored register froze the MCU, USB
  included, until a power cycle. A corrupted saved context is therefore
  not a wrong digest but a dead device, which no bounded wait recovers;
  the seed block has no such state.

A wrong digest in a tree node off the signing path goes into the
authentication path, so the signature still verifies while a WOTS key
signs a second root: a product on a context backend should sign with
`SLH_SIGN_ROOTS` and `sha2-hw-seed-replay-236c` as the second backend, only on silicon
that passed the checks above (they name the silicon ID), with a watchdog
for the freeze. Not tested: other MCUs and revisions (STM32U585 of the
Safe 5 and Safe 3, U5A), voltage and temperature, interrupts outside the
restore, the real `hash_processor` in between. STM32H5 parts have 103
context registers, not 54: nothing here carries over.

On the device (benchmark firmware, run by
`tests/device_tests/test_benchmark_slh.py -k hash_`), every wait bounded:

- `hash-context`: the start-method matrix above; `hash-context-soak` draws
  new inputs each run and names its seed;
- `hash-liveness`: which context registers a restore has to write (the
  ones whose captured value is not what INIT leaves), read-only;
- `hash-start-bench`: cycles per F and per tree node of the assembly
  digests in this build, each result checked;
- `hash-preemption` (`SLH_HW_C=0 SLH_HW_TIM6_PROBE=1`): a timer interrupt
  swept over the assembly restore.

## Tests

`make -C core/embed/sec/slh/tests PYTHON=.venv/bin/python` (host):

- every backend's F, H, PRF, T, chain and WOTS leaf against hashlib and
  pycryptodome, and the SHA-2 leaf against the vendored sphincsplus;
- the HASH-peripheral backends on a model of the peripheral
  (`tests/slh_hw_mock.h`: the C digests themselves, and C twins of the
  Thumb-2 routines for `SLH_HW_C=0`);
- 128s signatures against sphincsplus, sign / verify / tampering for every
  parameter set and backend, and identical signatures across the SHA-2
  backends;
- `slh_secure_bench` with every variant, and its known answers
  (`make vectors` regenerates `bench/slh_secure_bench_vectors.h`).

`make ... acvp ACVP_DIR=<dir>` runs the NIST ACVP FIPS 205 vectors
(keyGen, sigGen and sigVer from usnistgov/ACVP-Server, SHA-2 and SHAKE)
against every SHA-2 backend and SHAKE.
