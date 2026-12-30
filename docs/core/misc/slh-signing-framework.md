# SLH signing framework

One signer, in C, for FIPS 205 SLH-DSA and the SPHINCS-family schemes
built on it, in `core/embed/sec/slh`. A parameter set is a table entry and
a hash is a backend behind one interface, so every scheme shares the same
trees, WOTS, FORS, stepped signing and fault countermeasures
([SLH fault countermeasures](slh-countermeasures/index.md)). It is built
into `--benchmark` firmware only; the code-level guide is the
[README](../../../core/embed/sec/slh/README.md), running the benchmarks is
in [SLH-DSA benchmarks](../../tests/slh-benchmarks.md).

## Schemes

| scheme | specification | build | n | layers (kept) | WOTS | FORS | hash | signature |
|---|---|---|--:|---|---|---|---|--:|
| **SLH-DSA-128s** | FIPS 205 (NIST ACVP vectors) | `SLH_HAVE_128S` | 16 | 7 × 9 | w 16, 35 chains | 14 × 2^12 | SHA-256, SHAKE256 | 7,856 B |
| SHRINCS fallback | BIP 363, stateless part | `SLH_HAVE_SHRINCS` | 16 | 5 × 9 | w 16, 35 chains | 10 × 2^13 | SHA-256 | 5,777 B |
| Bonsai | ZIP 274 (valargroup KATs) | `SLH_HAVE_BONSAI` | 20 | 8/8/16 (7/7/9) | WOTS+C, 53 × 3 bits | 18 × 2^10 | BLAKE2s, BLAKE2b for T | 7,812 B |
| leanSPHINCS-160, standard profile | ethereum/lean-sphincs (its Lean and Solidity vectors) | `SLH_HAVE_LEANSPHINCS160` | 20 | 5/5/20 (5/5/10) | WOTS+C, w 16, 40 chains | 17 × 2^10 | Keccak-256 over ADRSc | 6,772 B |

Each scheme passes its official vectors on the host and as a known-answer
check on the device. Bonsai also has its custody set (the same parameters,
nothing pruned). `slh_backend_fits` ties each scheme to its hash: Bonsai
to BLAKE2, leanSPHINCS-160 to Keccak over ADRSc, the other two to SHA-2 or
SHAKE. A profile chooses the schemes a world builds (`slh_config.h`):
secmon and the kernel or coreapp signers build SLH-DSA-128s and SHRINCS,
the full profile (emulator, host tests) all four; CI builds all four in
secmon.

## Architecture

```
 benchmark app (core/src/apps/benchmark/slh.py)
        │ syscall
        ▼
 kernel ──smcall──► secmon (T3W1, T3T2)    or the coreapp itself (other models)
                     │
   entry             ▼  bench/slh_secure_bench.c: one operation per call,
                     │  busy word, known answers
   schemes           ├─ slh_shrincs.c  slh_bonsai.c  slh_leansphincs160.c
                     ▼
   steps          slh_steps.c: keygen and signing in steps (progress bar),
                     │  the two passes and their checks
   core           slh_sign.c  slh_msg.c  slh_params.c: trees, FORS,
                     │  positions, message hashing, parameter sets
   WOTS           slh_wots.c: chains, keys, WOTS+C
                     ▼
   hash interface slh_hash.h  slh_hash_vt: seed, thash, T stream,
                     │  optional chain / WOTS-leaf / FORS slots
        ┌────────────┼──────────────┬──────────────┐
        ▼            ▼              ▼              ▼
   HASH driver   software SHA-2   Keccak         BLAKE2
   (STM32U5,     sha2-opt /       (ML-DSA's      (own compression in fast,
    secmon)      sha2-small       permutation)    trezor-crypto in small)
```

- **One translation unit.** The steps and core modules build as
  `slh_signer.c`, so their shared internals stay static and inline.
- **One world.** The signer runs where the HASH peripheral is reachable
  (secure-only): in secmon, or in the kernel of a model without secmon that
  opts in (`slh_kernel_signer`: T3B1, T3T1); else in the coreapp. While the
  signer runs, nothing else may use the HASH engine
  ([around the signer](slh-countermeasures/surroundings.md#the-hash-peripheral)).
- **Steps.** Keygen and signing run a step at a time (a FORS tree, a layer),
  so the caller draws the progress bar between steps and no step holds the
  CPU for long.

## Two implementations

`SLH_SMALL` picks one at build time; both make the same signatures.

| | fast (`SLH_SMALL=0`, default) | small (`SLH_SMALL=1`) |
|---|---|---|
| goal | shortest signing time | least flash |
| HASH driver | -O2, every digest inline, its own FORS walk | -Os, one shared PRF digest, the core walks FORS |
| BLAKE2 | one compression per hash, own code at -O2 | trezor-crypto, which secmon already links |
| software SHA-2 | `sha2-opt`: unrolled compression, chain slots | `sha2-small`: trezor-crypto's compression |
| progress bar | by hash work | by steps |

Flash, RAM, stack and signing times of this signer are measured by CI
(`.github/workflows/core-slh-bench.yml`: the footprint job and the device
benchmark job, per model, fast and small). No figures are written here.
Redundant signing, the mode to ship, takes about twice a single pass: it
runs every unit twice.

After every operation the entry zeroes the whole unused stack section
(`clear_unused_stack`), so no build's depth outgrows the scrub.

## Trade-offs

- **Speed against flash.** Anything that buys speed with flash goes into
  fast only, anything that saves flash at a speed cost into small only.
  Code that is neither faster nor smaller is not kept.
- **Shared code.** The signer reuses what the image already links:
  ML-DSA's Keccak-f[1600], trezor-crypto's SHA-256 and BLAKE2s.
  leanSPHINCS-160's Keccak-256 runs on the Keccak backend's sponge, so no
  SHA-3 is linked.
- **Software hashes stay slow.** Bonsai (BLAKE2) and leanSPHINCS-160
  (Keccak) hash in software in every world; for Keccak only an assembly
  permutation would speed it up.
- **Schemes behind switches.** A build pays only for the schemes it turns
  on.
- **Small and easy to audit over layers of defence.** The signer carries
  four fault countermeasures, against one fault per signature, and nothing
  for two; what that leaves open is on
  [limits](slh-countermeasures/limits.md).
- **Pruned and cached trees.** Bonsai and leanSPHINCS-160 keep fewer
  leaves per tree, and keygen caches the top tree, which signing reuses
  after checking its path against PK.root.

## Configuration

`inc/sec/slh_config.h` holds every switch; set them per build with
`SLH_DEFINES` (every world) or `SLH_DEFINES_SECURE` (the signer's world).

- **Profile**: `SLH_PROFILE_128S_SHRINCS` (secmon, a kernel or coreapp
  signer) builds SLH-DSA-128s and SHRINCS; the full profile all four.
- **Schemes**: `SLH_HAVE_128S`, `SLH_HAVE_SHRINCS`, `SLH_HAVE_BONSAI`,
  `SLH_HAVE_LEANSPHINCS160` turn a scheme on or off in either profile,
  with the hash it needs (`SLH_HASH_KECCAK`; BLAKE2 follows Bonsai). The
  limits that size stack frames and per-key state (`SLH_MAX_*`) follow the
  schemes built and cannot be set.
- **Implementation**: `SLH_SMALL`.
- **Countermeasures**: see
  [SLH fault countermeasures](slh-countermeasures/index.md#configuration).

## Tests

- Host (`make -C core/embed/sec/slh/tests test switches profiles`): hash
  vectors for every backend, signing against the sphincsplus reference,
  every build switch and profile, the fault tests, step fuzzing
  ([testing](slh-countermeasures/testing.md)).
- Official vectors (`fetch_vectors.sh`, `make acvp bonsai leansphincs160`):
  NIST ACVP for SLH-DSA-128s, the ZIP 274 KATs, the leanSPHINCS-160
  vectors.
- Device: `tests/device_tests/test_benchmark_slh.py`, and the CI workflow
  `.github/workflows/core-slh-bench.yml`, which builds, flashes and times
  fast and small on each model and prints the flash per part.
