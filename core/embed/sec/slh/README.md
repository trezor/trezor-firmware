# SLH signing framework

One signer for FIPS 205 SLH-DSA (128s, and 128f behind a switch) and the
SPHINCS-family drafts (SHRINCS fallback, Bonsai / ZIP 274, leanSPHINCS-160
and leanSPHINCS-128, the SP 800-230 draft's SLH-DSA-SHA2-128-24) on
pluggable hash backends; also Starknet L1's BLAKE2s instantiation of the
two FIPS 205 sets (SLH-BLAKE2s-128s and -128f, behind a switch). A parameter set is a table entry, not new code. Built into
`--benchmark` firmware only; see
[docs/tests/slh-benchmarks.md](../../../../docs/tests/slh-benchmarks.md).

## Layers

| Layer | Files | Role |
|---|---|---|
| entry | `bench/slh_secure_bench.c` | one operation per call: keygen, sign (whole or in steps), verify, known answers |
| steps | `slh_steps.c` | signing and keygen in steps: the one signing engine, the redundant computation and its hardening |
| core | `slh_sign.c`, `slh_msg.c`, `slh_params.c`, `slh_core.h` | trees, WOTS, FORS, positions, one-call keygen / sign / verify; message hashing (FIPS 205, ZIP 274, leanSPHINCS-128); parameter sets |
| schemes | `slh_shrincs.c`, `slh_bonsai.c`, `slh_leansphincs160.c`, `slh_leansphincs128.c` | SHRINCS, Bonsai (ZIP 274) and leanSPHINCS-160 and leanSPHINCS-128 on the core |
| WOTS | `slh_wots.c` | chains, keys, WOTS+C |
| hash interface | `inc/sec/slh_hash.h`, `slh_hash.c` | `slh_hash_vt`: the backend slots |
| backends | `stm32u5/slh_hash_sha2_hw.c`, `bench/slh_bench_sha2*.c`, `slh_hash_keccak.c`, `slh_hash_blake2.c` (with `slh_hash_blake2s.c`) | the hashes |

The steps and core modules build as one translation unit, `slh_signer.c`,
so their shared internals stay static and inline across modules.

The signer runs in one world: secmon on models that have it (T3W1, T3T2;
the HASH peripheral is secure-only), else the coreapp (software SHA-2), and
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
| `keccak` | Keccak-256 over ADRS | leanSPHINCS-128 (EIP-8504) |
| `keccak-c` | Keccak-256 over ADRSc | leanSPHINCS-160 (EIP-8141) |
| `blake2s` | BLAKE2s-256 under tags, a 20-byte packed address (`SLH_HASH_BLAKE2S`) | SLH-BLAKE2s-128s, -128f (Starknet L1's own, not FIPS 205) |
| `shake128` | comparisons only | host |

Every SHA-2 backend gives the same keys and signatures.

## Configuration (`inc/sec/slh_config.h`)

- **Profile** (per world, `build.rs`): `128s_shrincs` (secmon, coreapp) or
  every set; the limits size stack frames and per-key state.
- **Schemes**: SLH-DSA-128s and SHRINCS always; `SLH_HAVE_LEANSPHINCS160`,
  `SLH_HAVE_BONSAI`, `SLH_HAVE_LEANSPHINCS128`, `SLH_HAVE_128_24`,
  `SLH_HAVE_128F` add the others. A set beyond the profile's limits is
  built with them (SLH-DSA-128f: `SLH_HAVE_128F=1 SLH_MAX_D=22
  SLH_MAX_K=33`); with too small a limit the build stops.
  `SLH_HASH_BLAKE2S=1` adds Starknet L1's BLAKE2s backend: SLH-BLAKE2s-128s,
  and SLH-BLAKE2s-128f in a build with that set.
- **Implementation**: `SLH_SMALL=0` fast (shortest signing time: the HASH
  driver and the BLAKE2 backend at -O2, BLAKE2s as one compression per
  hash), `1` small (least flash: the HASH driver at -Os with one shared PRF
  digest and without its FORS walk, BLAKE2s through trezor-crypto,
  `sha2-small`, progress by steps). Results and the trade-offs in
  [docs/tests/slh-benchmarks.md](../../../../docs/tests/slh-benchmarks.md).
- **Redundancy**: per-root recomputation by default; signature
  recomputation and interleaved subtree recomputation as options.
- **Hardening**: comparison hardening, FORS and WOTS shuffles (on);
  random delays (off).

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
  `make acvp ACVP_DIR=<dir>` (NIST ACVP, 128s and 128f) and
  `make bonsai BONSAI_KAT=<dir>/bonsai_kat.json` (ZIP 274);
- SLH-DSA-128f: `make test128f` (the vendored sphincsplus, every backend
  and mode, the fault tests in each redundancy mode, the secure entry
  point);
- SLH-BLAKE2s-128s and -128f: `make testblake2s` (the functions against
  hashlib; keys and signatures against `slh_blake2s_ref.py`'s vectors,
  `make blake2s_ref` writes them; fast and small, every mode, the fault
  tests on the backend in each redundancy mode, the secure entry point).
  Upstream has no vectors of the instantiation: its eight account public
  keys are checked by `make slip28`.
