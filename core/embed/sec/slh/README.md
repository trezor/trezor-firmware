# SLH signing framework

One signer, in C, for four schemes on pluggable hash backends: FIPS 205
SLH-DSA-128s (SHA-2 and SHAKE), the SHRINCS stateless fallback (BIP 363),
Bonsai (ZIP 274) and leanSPHINCS-160. A parameter set is a table entry,
not new code. Built into `--benchmark` firmware only; see
[docs/core/misc/slh-signing-framework.md](../../../../docs/core/misc/slh-signing-framework.md)
for the design, [docs/core/misc/slh-countermeasures](../../../../docs/core/misc/slh-countermeasures/index.md)
for the fault countermeasures and
[docs/tests/slh-benchmarks.md](../../../../docs/tests/slh-benchmarks.md) for
running it.

## Layers

| Layer | Files | Role |
|---|---|---|
| entry | `bench/slh_secure_bench.c` | one operation per call: keygen, sign (whole or in steps), verify, known answers |
| steps | `slh_steps.c` | signing and keygen in steps: the one signing engine, the two passes and their checks |
| core | `slh_sign.c`, `slh_msg.c`, `slh_params.c`, `slh_core.h` | trees, WOTS, FORS, positions, one-call keygen / sign / verify; message hashing (FIPS 205, ZIP 274, leanSPHINCS-160); parameter sets and the tables a key is bound to |
| schemes | `slh_shrincs.c`, `slh_bonsai.c`, `slh_leansphincs160.c` | SHRINCS, Bonsai (ZIP 274) and leanSPHINCS-160 on the core |
| WOTS | `slh_wots.c` | chains, keys, WOTS+C |
| hash interface | `inc/sec/slh_hash.h`, `slh_hash.c` | `slh_hash_vt`: the backend slots |
| backends | `stm32u5/slh_hash_sha2_hw.c`, `bench/slh_bench_sha2*.c`, `slh_hash_keccak.c`, `slh_hash_blake2.c` | the hashes |

The steps and core modules build as one translation unit, `slh_signer.c`,
so their shared internals stay static and inline across modules.

The signer runs in one world: secmon on models that have it (T3W1, T3T2;
the HASH peripheral is secure-only), the kernel of a model that opts in
(`slh_kernel_signer`: T3B1, T3T1), else the coreapp (software SHA-2), and
the emulator. The benchmark app reaches it through a syscall, forwarded to
secmon as an smcall.

## Hash interface

Every hot hash is `Hash(PK.seed || ADRS || data)`; a backend owns that
framing, the ADRS byte layout and any precomputation over PK.seed.

| Slot | Used for |
|---|---|
| `seed` | once per key: midstate or seed block |
| `thash` | F, H, PRF (input up to 2n) |
| `t_begin/absorb/finish` | T_len, T_k, streamed |
| `chain`, `wots_leaf`, `fors_leaf`, `fors_tree` | optional fast paths; NULL: the core loops over `thash` |

H_msg and PRF_msg run once per signature, in the scheme layer.

## Backends

| Backend | Hash | Where |
|---|---|---|
| `sha2-hw-reseed` | SHA-256 on the HASH peripheral, the seed block re-sent per digest | secmon (STM32U5), the T3B1 and T3T1 kernels (`slh_kernel_signer`) |
| `sha2-opt` | SHA-256, unrolled compression, chain and WOTS-key slots | coreapp, emulator (fast) |
| `sha2-small` | SHA-256 on trezor-crypto's compression, generic paths | coreapp (small) |
| `sha2` | SHA-256, plain | host tests' reference |
| `shake` | SHAKE256 (on ML-DSA's sponge where ML-DSA is linked) | where built |
| `blake2` | BLAKE2s / BLAKE2b | Bonsai (ZIP 274) |
| `keccak-c` | Keccak-256 over ADRSc | leanSPHINCS-160 |

Every SHA-2 backend gives the same keys and signatures.

## Configuration (`inc/sec/slh_config.h`)

- **Profile** (per world, `build.rs`): `128s_shrincs` (secmon, a kernel or
  coreapp signer: SLH-DSA-128s and SHRINCS) or `full` (all four schemes: the
  emulator, the host tests).
- **Schemes**: `SLH_HAVE_128S`, `SLH_HAVE_SHRINCS`, `SLH_HAVE_BONSAI`,
  `SLH_HAVE_LEANSPHINCS160` turn a scheme on or off in either profile. The
  limits that size stack frames and per-key state (`SLH_MAX_*`) follow the
  schemes built.
- **Implementation**: `SLH_SMALL=0` fast (shortest signing time: the HASH
  driver and the BLAKE2 backend at -O2, BLAKE2s as one compression per
  hash), `1` small (least flash: the HASH driver at -Os with one shared PRF
  digest and without its FORS walk, BLAKE2s through trezor-crypto,
  `sha2-small`, progress by steps). Flash and time of each are measured
  by CI (`.github/workflows/core-slh-bench.yml`).
- **Fault countermeasures**, against one fault per signature
  ([docs](../../../../docs/core/misc/slh-countermeasures/index.md)):
  per-root recomputation (`SLH_HAVE_REDUNDANT`; production builds refuse
  anything else, `SLH_REQUIRE_REDUNDANT`); the values both passes share
  confirmed a second way: WOTS digits, leaf positions and FORS indices
  decoded again (`SLH_DECODE_TWICE`), R derived again at the switch and as
  the second pass starts and written only then (`SLH_R_TWICE`,
  `SLH_R_THRICE`, for every set), the signing leaf of a cached top tree
  computed from the key; the memory-error check (`SLH_MEMORY_CHECK`); and
  only the build's parameter sets and hash backends, each key bound to the
  set and the function family it was made for (no switch).

Set any of these for a build with `SLH_DEFINES` (every world) or
`SLH_DEFINES_SECURE` (the signer's world), e.g.
`SLH_DEFINES_SECURE="SLH_SMALL=1"`.

## Tests

`make -C core/embed/sec/slh/tests test PYTHON=.venv/bin/python` (host; the
HASH peripheral on a model, `tests/slh_hw_mock.h`):

- each backend's F, H, PRF, T, chain and WOTS leaf against hashlib;
- 128s signatures against the vendored sphincsplus; every set and backend
  in every signing mode; fault injection (`./test_slh_sign fault`);
- the secure entry point in every profile and switch (`profiles`,
  `switches`); the stepped API fuzzer (`test_steps_fuzz`);
- official vectors: `fetch_vectors.sh <dir>`, then
  `make acvp ACVP_DIR=<dir>` (NIST ACVP, 128s),
  `make bonsai BONSAI_KAT=<dir>/bonsai_kat.json` (ZIP 274) and
  `make leansphincs160 LEANSPHINCS160_DIR=<dir>/leansphincs160`.
