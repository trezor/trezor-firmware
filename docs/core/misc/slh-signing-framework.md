# SLH signing framework

One signer, in Rust, for FIPS 205 SLH-DSA and the SPHINCS-family schemes
built on it: the crate `rust/trezor-slh`. A parameter set is a table entry
and a hash is a backend behind one trait, so every scheme shares the same
trees, WOTS, FORS, stepped signing and fault countermeasures
([SLH fault countermeasures](slh-countermeasures/index.md)). It is built
into `--benchmark` firmware only; what the firmware adds around it is in
`core/embed/sec/slh` (its
[README](../../../core/embed/sec/slh/README.md)), running the benchmarks
is in [SLH-DSA benchmarks](../../tests/slh-benchmarks.md).

## Schemes

| scheme | specification | build | n | layers (kept) | WOTS | FORS | hash | signature |
|---|---|---|--:|---|---|---|---|--:|
| **SLH-DSA-128s** | FIPS 205 (NIST ACVP vectors) | always | 16 | 7 × 9 | w 16, 35 chains | 14 × 2^12 | SHA-256, SHAKE256 | 7,856 B |
| SHRINCS fallback | BIP 363, stateless part | `shrincs` (`SLH_HAVE_SHRINCS`) | 16 | 5 × 9 | w 16, 35 chains | 10 × 2^13 | SHA-256 | 5,777 B |
| Bonsai | ZIP 274 (valargroup KATs) | `bonsai` (`SLH_HAVE_BONSAI`) | 20 | 8/8/16 (7/7/9) | WOTS+C, 53 × 3 bits | 18 × 2^10 | BLAKE2s, BLAKE2b for T | 7,812 B |
| leanSPHINCS-160, standard profile | ethereum/lean-sphincs (its Lean and Solidity vectors) | `leansphincs160` (`SLH_HAVE_LEANSPHINCS160`) | 20 | 5/5/20 (5/5/10) | WOTS+C, w 16, 40 chains | 17 × 2^10 | Keccak-256 over ADRSc | 6,772 B |

Each scheme passes its official vectors on the host and as a known-answer
check on the device. Bonsai also has its custody set (the same parameters,
nothing pruned). `Params::backend_fits` ties each scheme to its hash:
Bonsai to BLAKE2, leanSPHINCS-160 to Keccak over ADRSc, the other two to
SHA-2 or SHAKE. The firmware's signer builds SLH-DSA-128s and SHRINCS
unless its defines add the others (`SLH_HAVE_BONSAI`,
`SLH_HAVE_LEANSPHINCS160`, with the limits they need); SHAKE256 for
SLH-DSA-128s is in a firmware build with `SLH_RUST_SHAKE=1`. CI builds all
four schemes in the world that signs.

## Architecture

```
 benchmark app (core/src/apps/benchmark/slh.py)
        │ syscall
        ▼
 kernel ──smcall──► secmon (T3W1, T3T2)    or the coreapp itself (T2T1, T2B1)
                     │
   entry             ▼  core/embed/sec/slh/bench/slh_secure_bench.c: one
                     │  operation per call, busy word, known answers
   glue              ▼  core/embed/sec/src/slh_rust.rs: extern "C" over the
                     │  crate, its platform and its sessions
 ── rust/trezor-slh ─┼──────────────────────────────────────────────────────
   schemes           ├─ shrincs.rs  bonsai.rs  leansphincs160.rs
                     ▼
   steps          steps.rs: signing and keygen in steps (progress bar),
                     │  the two passes and their checks
   core           core.rs  msg.rs  params.rs: trees, WOTS and WOTS+C, FORS,
                     │  positions, message hashing, parameter sets
   verifier       verifier.rs: verification, on the core's hashing
                     ▼
   hash trait     hash/mod.rs  Backend: seed, thash, T stream,
                     │  optional chain / WOTS-leaf / FORS slots
        ┌────────────┼──────────────┬──────────────┐
        ▼            ▼              ▼              ▼
   HASH peripheral  software SHA-2  SHAKE, Keccak  BLAKE2
   (stm32_hash.rs,  (sha2.rs)       (shake.rs,     (b2.rs)
    STM32U5)                         keccak_backends.rs)
```

- **One copy.** The core is generic over the backend and is called through
  `dyn Backend` and `dyn Platform`, so an image has one copy of it whatever
  the number of schemes.
- **One world.** The signer runs where the HASH peripheral is reachable
  (secure-only): in secmon, or in the kernel of a model without secmon that
  opts in (`slh_kernel_signer`: T3B1, T3T1); else in the coreapp (T2T1,
  T2B1), on software SHA-2. The emulator has no signer. While the signer
  runs, nothing else may use the HASH engine
  ([around the signer](slh-countermeasures/surroundings.md#the-hash-peripheral)).
- **Steps.** Keygen and signing run a step at a time (a FORS tree, a layer),
  so the caller draws the progress bar between steps and no step holds the
  CPU for long.
- **The image's primitives.** In the firmware the crate takes SHA-256,
  HMAC and Keccak-f[1600] from the image through `ffi/`
  (`slh_rust_prims.c`, `slh_keccak.c`), and keeps its own BLAKE2
  compressions.
- **No unsafe code** in the crate (`#![forbid(unsafe_code)]`); the glue and
  `ffi/` hold what there is.

## Two configurations

The feature `small` picks one at build time; both make the same keys and
signatures. A firmware build takes a **variant** (`variants.txt`), a row of
the signer's own switches with the crate's optimization level: `smallft`,
the default, is `small` at size optimization with the HASH backend's fast
paths kept; `ext` is the fast core at speed optimization. `SLH_RUST_VARIANT`
names one, `SLH_RUST_OPT` overrides the level.

| | fast | `small` |
|---|---|---|
| goal | shortest signing time | least flash |
| software SHA-256 | unrolled compression (the image's, where the build takes the image's primitives); the backend's midstate and its chain, WOTS-key and FORS-leaf slots | a rolled compression (or the image's); no slots, the core's generic loops |
| HASH backend | chain, WOTS-key, FORS-leaf and FORS-tree slots | the same without the FORS-tree walk (`hw-fors-tree` keeps it, as `smallft` does) |
| BLAKE2 | both compressions unrolled, unless switched (`blake2s-unroll`, `blake2b-unroll`) | both rolled, unless switched (`smallft` unrolls both) |
| progress bar | by hash work | by steps |

Flash, RAM and signing times of this signer are measured by CI
(`.github/workflows/core-slh-bench.yml`: the footprint job and the device
benchmark job, per model and variant). No figures are written here.
Redundant signing, the mode to ship, takes about twice a single pass: it
runs every unit twice.

After every operation the entry zeroes the whole unused stack section
(`clear_unused_stack`), so no build's depth outgrows the scrub.

## Trade-offs

- **Speed against flash.** What buys speed with flash is behind a switch
  (the unrolled compressions, the backend slots, the HASH backend's
  FORS-tree walk and unrolled register writes), and a variant chooses.
- **Shared code.** The signer reuses what the image already links:
  trezor-crypto's SHA-256 and HMAC, the image's Keccak-f[1600] (ML-DSA's
  where ML-DSA is linked). SHAKE256 and leanSPHINCS-160's Keccak-256 run
  on the crate's sponge over that permutation.
- **Software hashes stay slow.** Bonsai (BLAKE2) and leanSPHINCS-160
  (Keccak) hash in software in every world.
- **Schemes behind switches.** A build pays only for the schemes it turns
  on; with `trim` (in both variants) the parameter-set features no built
  scheme uses (WOTS+C, pruning, bulk secrets) are not compiled.
- **Small and easy to audit over layers of defence.** The signer carries
  four fault countermeasures, against one fault per signature, and nothing
  for two; what that leaves open is on
  [limits](slh-countermeasures/limits.md).
- **Pruned and cached trees.** Bonsai and leanSPHINCS-160 keep fewer
  leaves per tree, and keygen caches the top tree, which signing reuses
  after checking its path against PK.root.

## Configuration

The crate's switches are cargo features (`rust/trezor-slh/Cargo.toml`;
`src/config.rs` lists them). The firmware's build sets them with defines
in `SLH_DEFINES_SECURE` (the signer's world), which the crate's `build.rs`
reads; `core/embed/sec/slh/build.rs` reads the same variable for the C
around the signer.

- **Schemes**: `SLH_HAVE_SHRINCS` (on), `SLH_HAVE_BONSAI`,
  `SLH_HAVE_LEANSPHINCS160`, `SLH_RUST_SHAKE`. The limits that size stack
  frames and the session (`SLH_MAX_N`, `SLH_MAX_D`, `SLH_MAX_K`,
  `SLH_MAX_TREE_H`, `SLH_MAX_WOTS_LEN`) default to what SLH-DSA-128s and
  SHRINCS need; a build with the other schemes raises them
  (`SLH_PROFILE_SECURE=full` takes the limits of all four).
- **Implementation**: `SLH_RUST_VARIANT` (`smallft`, `ext`, `none`), the
  model's row of `variants.txt`, single `SLH_RUST_*` switches, and
  `SLH_RUST_OPT`; `SLH_HASH_SHA2_HW=0` signs on software SHA-2 where the
  HASH peripheral would be used.
- **Countermeasures**: see
  [SLH fault countermeasures](slh-countermeasures/index.md#configuration).

## Tests

- Host, the crate (`cd rust/trezor-slh && ./switches.sh test`): every
  feature combination the crate is checked in; known answers recorded from
  the C signer this crate was ported from, byte for byte; the HASH backend
  on a model of the engine; the fault tests
  ([testing](slh-countermeasures/testing.md)).
- Official vectors (`core/embed/sec/slh/tests/fetch_vectors.sh <dir>`,
  then `SLH_VECTORS=<dir> ./switches.sh test`): NIST ACVP for
  SLH-DSA-128s, the ZIP 274 KATs, the leanSPHINCS-160 vectors.
- Host, the firmware's side (`make -C core/embed/sec/slh/tests test`): the
  benchmark's entry over the glue built for the host, with each scheme's
  known answers and official vectors, and the production rule.
- Device: `tests/device_tests/test_benchmark_slh.py`, and the CI workflow
  `.github/workflows/core-slh-bench.yml`, which builds, flashes and times
  the variants on each model and prints the signer's flash and RAM.
