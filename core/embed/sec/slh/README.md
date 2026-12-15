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
| `sha2-hw-opt5` | SHA-256 on the HASH peripheral | STM32U5, secure world | chain steps, FORS leaves and tree nodes in C (-O2, two inline-assembly bursts; `SLH_HW_C=0`: Thumb-2 in `slh_hw_chain_thumb2.S`); re-sends the 64-byte seed block per digest |
| `sha2-hw-ctx` | same | STM32U5, secure world | as opt5, resuming each digest from a saved context instead of the seed block |

Every SHA-2 backend gives the same keys and signatures. `sha2-hw`,
`-opt`, `-opt2`, `-opt3` and `-opt4` are the steps from the C driver to
opt5, kept for the host tests; `keccak` (SHAKE layout with Keccak-256) is
a placeholder for an Ethereum-oriented variant.

### Saved HASH context (`sha2-hw-ctx`)

The peripheral cannot load a midstate, but its context-swap registers can
be restored. After the seed block and one data word, `CSR0..21` hold all a
resume needs: the configuration, the pending first data word (`CSR1`), the
message length and the hash state twice. `seed_ctx` saves them once per
key; each digest writes them back in one `ldrd`/`strd` burst after INIT,
with `CSR1` set to its own first ADRS word. On a T3W1 that makes an F 205
cycles against 244 with the seed block re-sent, and 128s signing about 13%
faster. The register layout is not documented, so `seed_ctx` checks two
chain steps against the padded path and falls back to it on a mismatch.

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
