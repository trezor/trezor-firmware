# SLH signing framework

One signer for FIPS 205 SLH-DSA and the SPHINCS-family schemes built on it,
in `core/embed/sec/slh`. A parameter set is a table entry and a hash is a
backend behind one interface, so every scheme shares the same trees, WOTS,
FORS, stepped signing and fault countermeasures
([SLH fault countermeasures](slh-countermeasures/index.md)). It is built
into `--benchmark` firmware only; the code-level guide is the
[README](../../../core/embed/sec/slh/README.md), the measurements are in
[SLH-DSA benchmarks](../../tests/slh-benchmarks.md).

## Schemes

| scheme | specification | build | n | layers (kept) | WOTS | FORS | hash | signature |
|---|---|---|--:|---|---|---|---|--:|
| **SLH-DSA-128s** | FIPS 205 (NIST ACVP vectors) | always | 16 | 7 × 9 | w 16, 35 chains | 14 × 2^12 | SHA-256, SHAKE256 | 7,856 B |
| SHRINCS fallback | BIP (SHRINCS), stateless part | always | 16 | 5 × 9 | w 16, 35 chains | 10 × 2^13 | SHA-256 | 5,777 B |
| leanSPHINCS-160, standard profile | EIP-8141 (ethereum/lean-sphincs 27c690a: Lean and Solidity vectors) | `SLH_HAVE_LEANSPHINCS160` | 20 | 5/5/20 (5/5/10) | WOTS+C, w 16, 40 chains | 17 × 2^10 | Keccak-256 over ADRSc | 6,772 B |
| Bonsai | ZIP 274 (valargroup KATs) | `SLH_HAVE_BONSAI` | 20 | 8/8/16 (7/7/9) | WOTS+C, 53 × 3 bits | 18 × 2^10 | BLAKE2s, BLAKE2b for T | 7,812 B |
| leanSPHINCS-128 | EIP-8504 draft (EthLib vectors) | `SLH_HAVE_LEANSPHINCS128` | 16 | 8/8/10 | WOTS+C, w 4, 64 chains | 24 × 2^10 | Keccak-256 | 7,740 B |
| SLH-DSA-SHA2-128-24 | NIST SP 800-230 draft (sphincsplus with its parameters) | `SLH_HAVE_128_24` | 16 | 1 × 22 | w 4, 68 chains | 6 × 2^24 | SHA-256 | 3,856 B |
| SLH-DSA-128f | FIPS 205 (NIST ACVP vectors; sphincsplus) | `SLH_HAVE_128F` | 16 | 22 × 3 | w 16, 35 chains | 33 × 2^6 | SHA-256, SHAKE256 | 17,088 B |
| SLH-BLAKE2s-128s | Starknet L1's own construction, not FIPS 205 (starkware-libs/starknet-l1 2ce1e4db: its code and account keys; no official vectors) | `SLH_HASH_BLAKE2S` | 16 | 7 × 9 | w 16, 35 chains | 14 × 2^12 | BLAKE2s-256 under tags | 7,856 B |
| SLH-BLAKE2s-128f | the same | `SLH_HASH_BLAKE2S` with `SLH_HAVE_128F` | 16 | 22 × 3 | w 16, 35 chains | 33 × 2^6 | BLAKE2s-256 under tags | 17,088 B |

Each scheme passes its official vectors on the host and as a known-answer
check on the device (128-24: on the host, against the reference).
SLH-DSA-128f is the 128s signer with other numbers (and a 64-bit set of
FORS trees done, for its 33): a build turns it on with the limits it
needs, `SLH_HAVE_128F=1 SLH_MAX_D=22 SLH_MAX_K=33`, and without the switch
is the same image as before.

SLH-BLAKE2s-128s and SLH-BLAKE2s-128f are those two FIPS 205 sets on
Starknet L1's BLAKE2s instantiation of the hash functions
(`SLH_HASH_BLAKE2S=1`, off in every build; `slh_hash_blake2s.c`, the Rust
signer's `blake2s`): Starknet's own construction, not a FIPS 205
instantiation, with FIPS 205's algorithms and limits (2^64 signatures).
Every function is unkeyed BLAKE2s-256 of `08 00 00 00`, an 8-byte tag
(`SLH-F/v0`, `H`, `T`, `P` for PRF, `R` for PRF_msg, `D` for H_msg, `M` for
its stretch) and the inputs concatenated, cut to 16 bytes. The address is
20 bytes, five little-endian words (layer and type in one, the tree in two,
key pair and chain or height in one, the hash address or index), a third
ADRS layout next to FIPS 205's two; so F and PRF hash exactly one block,
one compression each, with no midstate. H_msg is one digest for 128s (30
bytes), and for 128f (34 bytes) that digest stretched as FIPS 205's SHA-2
sets do with MGF1. The backend is not Bonsai's: other framing, other
address, no BLAKE2b; it shares only the BLAKE2s compression (in fast the
framework's own, in small trezor-crypto's). Upstream publishes no vectors
for the instantiation, only the eight account public keys of its wallet
key derivation: the host tests check both signers against
`tests/slh_blake2s_ref.py` (the instantiation written after upstream's
code, on hashlib; its keys are upstream's eight), and against each other.
`slh_backend_fits` ties each scheme to its hash: ZIP 274 to BLAKE2, leanSPHINCS-160
to Keccak over ADRSc, leanSPHINCS-128 to Keccak over ADRS, the rest to SHA-2 or
SHAKE (Starknet L1's BLAKE2s takes the sets of n = 16 with FIPS 205's
message hashing; the benchmark offers it the two FIPS 205 sets). Builds leave out the schemes behind a switch (`slh_config.h`);
secmon builds SLH-DSA-128s and SHRINCS, CI also ZIP 274 and leanSPHINCS-160.

## Architecture

```
 benchmark app (core/src/apps/benchmark/slh.py)
        │ syscall
        ▼
 kernel ──smcall──► secmon (T3W1, T3T2)    or the coreapp itself (other models)
                     │
   entry             ▼  bench/slh_secure_bench.c: one operation per call,
                     │  busy word, known answers
   schemes           ├─ slh_shrincs.c  slh_bonsai.c  slh_leansphincs160.c  slh_leansphincs128.c
                     ▼
   steps          slh_steps.c: keygen and signing in steps (progress bar),
                     │  the two passes, comparison and release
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
  opts in (`slh_kernel_signer`: T3B1, T3T1); else in the coreapp. In secmon, while
  the signer runs, smcalls that would use the HASH engine are refused; in
  the kernel nothing else can reach it meanwhile (no syscall runs during the
  signer's, no interrupt handler uses the engine).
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

On a Safe 7 (secmon, HASH peripheral, the CI default: 128s, SHRINCS, ZIP
274, leanSPHINCS-160; the progress bar drawn):

| | fast | small |
|---|--:|--:|
| **framework flash** | **26,463 B** | **23,292 B** |
| secmon default flash (128s and SHRINCS only) | 17,283 B | 15,360 B |
| static RAM, worst stack (measured) | 1,574 B, 10.4 KB | 1,574 B, 10.4 KB |
| 128s sign | 3,629.1 ms | 4,472.9 ms |
| SHRINCS sign | 2,855.4 ms | 3,861.6 ms |
| Bonsai (ZIP 274) sign, top tree cached | 5,782.3 ms | 9,134.5 ms |
| leanSPHINCS-160 (EIP-8141) sign, top tree cached | 10.80 s | 10.96 s |

The worst stack is a single-pass Bonsai signature's, below the secure
benchmark's entry (`tests/stack_scrub_unicorn.py`, in Unicorn: the C and
the Rust signer within 0.3 KB of each other; 7.3 KB with the default sets,
7.2 KB for a redundant signature). After every operation the entry zeroes
the whole unused stack section (`clear_unused_stack`), so no build's depth
outgrows the scrub; `slh_footprint.py`'s static figure is a lower bound.

Redundant signing, the mode to ship, takes about twice these times. The
full tables, the coreapp numbers and each optimization's measured cost are in
[SLH-DSA benchmarks](../../tests/slh-benchmarks.md).

## Trade-offs

- **Speed against flash.** Anything that buys speed with flash goes into
  fast only, anything that saves flash at a speed cost into small only. Code
  that is neither faster nor smaller is not kept: the bit-interleaved Keccak
  permutation in C was 7.9% slower than ML-DSA's, and unrolling the BLAKE2s
  rounds cost 4.8 KB for nothing.
- **Shared code.** The signer reuses what the image already links:
  ML-DSA's Keccak-f[1600], trezor-crypto's SHA-256 and BLAKE2s. leanSPHINCS-128's
  Keccak-256 runs on the Keccak backend's sponge, so no SHA-3 is linked.
- **Software hashes stay slow.** The leanSPHINCS sets spend 85% of their
  time in the Keccak permutation (leanSPHINCS-160 about 83,000 per signature,
  leanSPHINCS-128 about 260,000); only an assembly permutation would speed them up.
- **Schemes behind switches.** A build pays only for the schemes it turns
  on: ZIP 274 adds about 6 KB fast (5 KB small) plus BLAKE2b, leanSPHINCS-160 about
  5 KB, leanSPHINCS-128 about 4 KB, 128-24 8 bytes, 128f about 0.4 KB (its
  limits, 22 layers and 33 FORS trees, are most of it, and 1.5 KB of the
  session's RAM). Starknet L1's BLAKE2s backend adds 1.9 KB small and
  3.2 KB fast to the default, and 1.1 KB and 1.4 KB next to Bonsai, which
  already has the generic WOTS code and (fast) the compression; no RAM.
- **Security over speed.** Fault hardening costs about 1.7 KB of flash and
  about 1% of time on top of the second pass. Redundant signing doubles the
  time and is what BIP 363 requires.
- **Pruned and cached trees.** The drafts keep fewer leaves per tree
  (Bonsai, leanSPHINCS) and keygen caches the top tree, which signing reuses
  after checking its path against PK.root.

## Configuration

`inc/sec/slh_config.h` holds every switch; set them per build with
`SLH_DEFINES` (every world) or `SLH_DEFINES_SECURE` (the signer's world).

- **Profile**: the default profile has every scheme; `SLH_PROFILE_128S_SHRINCS`
  (secmon, coreapp) limits n, layers, FORS trees and WOTS chains to those
  two schemes and sizes the state for them.
- **Schemes**: `SLH_HAVE_LEANSPHINCS160`, `SLH_HAVE_BONSAI`, `SLH_HAVE_LEANSPHINCS128`,
  `SLH_HAVE_128_24`, `SLH_HAVE_128F` (off in secmon's profile), with the
  hash they need (`SLH_HASH_KECCAK`; BLAKE2 follows Bonsai), `SLH_HASH_BLAKE2S`
  (Starknet L1's BLAKE2s on 128s, and on 128f where built), and the limits
  `SLH_MAX_*`. A scheme's switch raises no limit: a build names the limits
  its schemes need, and does not compile if one is too small.
- **Implementation**: `SLH_SMALL`.
- **Countermeasures**: see
  [SLH fault countermeasures](slh-countermeasures/index.md#configuration).

## Tests

- Host (`make -C core/embed/sec/slh/tests test switches profiles`): hash
  vectors for every backend, signing against the sphincsplus reference, every
  build switch and profile, fault injection, step fuzzing.
- Official vectors (`fetch_vectors.sh`, `make acvp bonsai leansphincs128`): NIST
  ACVP for 128s and 128f, the ZIP 274 KATs, the leanSPHINCS-128 EthLib vectors.
- SLH-DSA-128f (`make test128f`): against sphincsplus, every backend and
  mode, the fault tests in each redundancy mode.
- SLH-BLAKE2s-128s and -128f (`make testblake2s`): the functions against
  hashlib, keys and signatures against `slh_blake2s_ref.py`'s vectors,
  fast and small, every mode, the fault tests on the backend in each
  redundancy mode; `make rust_xcheck_blake2s` for the Rust signer's
  reference, `make slip28` for upstream's account keys.
- Device: `tests/device_tests/test_benchmark_slh.py`, and the CI workflow
  `.github/workflows/core-slh-bench.yml`, which builds, flashes and times fast
  and small on each model and prints the flash per part.
