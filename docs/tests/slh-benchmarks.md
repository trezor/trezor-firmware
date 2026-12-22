# SLH-DSA benchmarks

Keygen, signing and verification on the device for FIPS 205 SLH-DSA-128s
and the SPHINCS-family schemes (SHRINCS fallback, Bonsai on BLAKE2,
leanSPHINCS-160 and leanSPHINCS-128 on Keccak), on
the signer in `core/embed/sec/slh` (see its
[README](../../core/embed/sec/slh/README.md)).

The key comes from a fixed seed and the message is fixed, so every run does
the same work. After each timed operation the firmware compares the key and
the signature with known answers, so a benchmark that returns a time also
checked its output. `known-answers` also checks the official vectors where
they exist: NIST ACVP for 128s, the SHRINCS BIP for SHRINCS, ZIP 274 for
Bonsai, leanSPHINCS-160 and leanSPHINCS-128 for the two leanSPHINCS sets.

## Build and run

```sh
xtask build firmware -m T3W1 --benchmark -p test          # or --emulator
SLH_DEFINES_SECURE="SLH_SMALL=1" xtask build ...           # the small implementation
pytest tests/device_tests/test_benchmark_slh.py -k test_slh_128s
SLH_BENCH_NAMES="128s/*/sign-cached" SLH_BENCH_REPEAT=3 SLH_BENCH_JSON=out.json \
  pytest tests/device_tests/test_benchmark_slh.py -k test_slh_names
core/tools/slh_bench_summary.py out.json                  # speed per operation
core/tools/slh_footprint.py -m T3W1                       # flash, RAM, stack
```

`SLH_DEFINES_SECURE="SLH_HASH_SHA2_HW=0 SLH_HASH_SHA2_OPT=1
SLH_HASH_SHA2_SMALL=1"` builds secmon with both software SHA-2 backends
instead of the HASH peripheral, to time them on a Safe 7.

Names are `slh/<params>/<backend>/<op>`: params `128s`, `shrincs`,
`bonsai`, `leansphincs128`, `leansphincs160`; op `keygen`, `sign` (every tree rebuilt), `sign-cached`
(top tree from keygen's cache), `sign-redundant-progress`,
`sign-cached-redundant-progress` (the default redundant computation, with
the progress counter), `verify`, `known-answers`, and the signing variants
`-usb-masked` (the USB interrupt masked) and `-usb-stopped`. The drafts sign
with the top tree cached only. `slh/kat/<backend>` checks the hash-level
known answers.

The firmware lists its benchmarks by number to fit THP's 8,704-byte message
(`core/src/apps/benchmark/slh.py`); `core/tools/slh_names.py` translates,
and `core/tools/slh_benchmark.py --list` shows them for `trezorctl
benchmark run`.

## Results (Safe 7)

Fast (`SLH_SMALL=0`) is built for signing time, small (`SLH_SMALL=1`) for
flash; both make the same signatures. Flash of the SLH framework in secmon
from `slh_footprint.py`, progress and fault hardening included, without the
benchmark harness or trezor-crypto's hash code:

| build | fast | small |
|---|--:|--:|
| secmon default: SLH-DSA-SHA2-128s (FIPS 205), SHRINCS (BIP 363) | 17,283 B | 15,360 B |
| **CI default: those, Bonsai (ZIP 274), leanSPHINCS-160 (EIP-8141)** | **26,463 B** | **23,292 B** |
| every scheme: also leanSPHINCS-128, SLH-DSA-SHA2-128-24 (SP 800-230 draft) | 27,388 B | 24,213 B |

What each build switch adds to the secmon default:

| switch | scheme | fast | small |
|---|---|--:|--:|
| `SLH_HAVE_LEANSPHINCS160=1` | leanSPHINCS-160, EIP-8141 | +5,160 B | +5,172 B |
| `SLH_HAVE_BONSAI=1` | Bonsai, ZIP 274; also trezor-crypto's BLAKE2b (2,464 B) | +5,964 B | +4,716 B |
| `SLH_HAVE_LEANSPHINCS128=1` | leanSPHINCS-128, EIP-8504 | +4,113 B | +4,117 B |
| `SLH_HAVE_128_24=1` | SLH-DSA-SHA2-128-24 | +8 B | +8 B |
| `SLH_HAVE_128F=1` with `SLH_MAX_D=22 SLH_MAX_K=33` | SLH-DSA-SHA2-128f; the limits alone are +320 B and +308 B, and 1,472 B of the session's RAM (2,080 to 3,552 B) | +384 B | +372 B |
| `SLH_HASH_BLAKE2S=1` | SLH-BLAKE2s-128s (Starknet L1's BLAKE2s instantiation, not FIPS 205), and with `SLH_HAVE_128F` SLH-BLAKE2s-128f; next to Bonsai +1,368 B and +1,132 B; trezor-crypto's BLAKE2s is in secmon already, no BLAKE2b, no RAM | +3,216 B | +1,936 B |

With THP the benchmark firmware still fits on T3T1 and T3T2 (CI default
suite; T3T1 with `thp` added to its model features), the firmware flash
region used:

| model, THP on | no benchmark | suite, fast | suite, small |
|---|--:|--:|--:|
| T3T1 (1,664 KB) | 1,604.5 KB (96.4%) | 1,654.0 KB (99.4%) | 1,654.0 KB (99.4%) |
| T3T2 (1,640 KB) | 1,582.5 KB (96.5%) | 1,640.0 KB (100.0%) | 1,632.0 KB (99.5%) |

On T3T1 the signer is in that region too, in its kernel (34,988 B fast,
31,797 B small, on the HASH peripheral since the kernel signer); on T3T2 it
is in secmon's, and the region holds the benchmark app. T3T2's fast build
has under 0.5 KB left.

Static RAM is 801 B (default), 1,574 B with Bonsai, in both; the worst
static stack is 6.5 KB. Fault hardening is about 1.7 KB of each build;
fast's progress by hash work 328 B. The leanSPHINCS EIPs' Keccak-256 runs
on the Keccak backend's sponge (ML-DSA's permutation): no SHA-3 is linked.

Times of the CI default in secmon on the HASH peripheral, the progress bar
drawn (animations on), USB on, mean of 3 runs (spread under 0.1%); every
set passed its known answers in both builds (ACVP, BIP 363, ZIP 274,
leanSPHINCS-160):

| set | operation | fast | small | small against fast |
|---|---|--:|--:|--:|
| **SLH-DSA-SHA2-128s** | **sign** | **3,629.1 ms** | **4,472.9 ms** | **+23.3%** |
| SLH-DSA-SHA2-128s | sign, top tree cached | 3,167.4 ms | 3,970.3 ms | +25.4% |
| SLH-DSA-SHA2-128s | redundant, progress | 7,506.7 ms | 9,189.9 ms | +22.4% |
| SLH-DSA-SHA2-128s | keygen | 466.4 ms | 504.4 ms | +8.2% |
| SLH-DSA-SHA2-128s | verify | 7.8 ms | 8.4 ms | +7.4% |
| SHRINCS | sign | 2,855.4 ms | 3,861.6 ms | +35.2% |
| SHRINCS | redundant, progress | 5,898.5 ms | 7,915.1 ms | +34.2% |
| Bonsai (ZIP 274, BLAKE2) | sign, cached | 5,782.3 ms | 9,134.5 ms | +58.0% |
| Bonsai (ZIP 274, BLAKE2) | redundant, cached | 11.73 s | 18.43 s | +57.1% |
| leanSPHINCS-160 (EIP-8141, Keccak) | sign, cached | 10.80 s | 10.96 s | +1.6% |
| leanSPHINCS-160 (EIP-8141, Keccak) | redundant, cached | 21.70 s | 22.02 s | +1.5% |

leanSPHINCS-128 (its switch on) signs in 31.77 s fast, 32.06 s small with the top
tree cached: its trees are larger than leanSPHINCS-160's (2^8 bottom leaves
against 2^5, w 4 against 16), about 260,000 Keccak permutations against
83,000. SLH-DSA-SHA2-128-24 matches the vendored sphincsplus with the
draft's parameters byte for byte (`make test_128_24`); it is not timed on
the device: its keygen builds a 2^22-leaf tree (about half an hour) and its
top-tree cache (64 MB) does not fit.

Small loses most where FORS trees are large (SHRINCS 2^13 leaves, 128s
2^12) and on Bonsai, whose fast build has its own BLAKE2s compression.
Bonsai and leanSPHINCS sign the benchmark's one fixed message (they grind).

### What each build has, and what was tried

| change | flash | speed | in |
|---|--:|--:|---|
| HASH driver: per-n routines, every digest inline | +508 B | 128s sign -2.4% | both |
| generic WOTS code only where a backend needs it | -768 B | none | both |
| one shared PRF and FORS-leaf digest | -332 B | 128s sign +2.5% (fast: +5.1%) | small |
| driver's cold paths built for size | -148 B | +0.1% | neither |
| BLAKE2s: one compression per F, H, PRF from the midstate, rounds as a loop | +1,271 B | Bonsai -37.2% | fast |
| the same with the rounds unrolled | +6,056 B | Bonsai -36.4% | neither |
| Keccak-256 on the backend's sponge instead of trezor-crypto's SHA-3 | -2,252 B | none | both |
| each Keccak backend only with its EIP; the HASH driver's other-n code only in host tests | -120 to -310 B | none | both |
| the HASH driver's WOTS frame sized for 68 chains with 128-24 (no generic WOTS code) | -760 B | 128-24 on the HASH driver | both |
| Keccak-f[1600] bit-interleaved in C (32-bit words) | +4,067 B | leanSPHINCS-128 +7.9% | neither |
| Keccak: one-block F absorbed by lanes, backend at -O2 | +683 B | leanSPHINCS-128 +0.3% | neither |

leanSPHINCS-128 spends 85% of its time in the permutation (about 250,000 per
signature, 127 µs each on the ML-DSA one): only an assembly Keccak-f[1600]
would make it faster.

## Results (Safe 3, T3B1)

T3B1 has no secmon. Its kernel runs the signer on the HASH peripheral
(`slh_kernel_signer`, since `b23f292337`); its coreapp calls it through the
benchmark syscall, as T3W1's does. Before, the coreapp signed in software.
Flash of the SLH framework in the kernel from `slh_footprint.py`, CI default
suite:

| build | fast | small |
|---|--:|--:|
| kernel, HASH (`sha2-hw-reseed`) | 34,936 B | 31,745 B |
| before: coreapp, software SHA-2 | 35,372 B | 29,521 B |

Static RAM is 5,774 B; the worst static stack is 7,400 B (9,976 B in the
`small-sw` build, the kernel signing with `sha2-small`), so these kernel
builds take a 16 KB stack instead of 8 KB. With the CI's switches the
kernel uses about 29 of its 32 KB RAM, the firmware 85% of its flash.

T3T1 (Safe 5) runs the signer in its kernel the same way, with a 13 KB
stack: its kernel has 28 KB of RAM. With the CI's switches about 1.2 KB of
it is left (212 B with every scheme), the firmware uses 96.4% of its flash;
the stack keeps 3.3 KB over `small-sw`'s 9,976 B. Not yet timed on the
device.

Times of the CI default in the kernel on the HASH peripheral (`b23f292337`),
the same conditions as on the Safe 7 (progress bar drawn, animations on, USB
on, mean of 3 runs, spread under 0.2%); every set passed its known answers
in both builds (ACVP, BIP 363, ZIP 274, leanSPHINCS-160):

| set | operation | fast | small | small against fast |
|---|---|--:|--:|--:|
| **SLH-DSA-SHA2-128s** | **sign** | **3,395.4 ms** | **4,190.8 ms** | **+23.4%** |
| SLH-DSA-SHA2-128s | sign, top tree cached | 2,963.6 ms | 3,724.3 ms | +25.7% |
| SLH-DSA-SHA2-128s | redundant, progress | 6,902.4 ms | 8,498.9 ms | +23.1% |
| SLH-DSA-SHA2-128s | keygen | 433.9 ms | 472.4 ms | +8.9% |
| SLH-DSA-SHA2-128s | verify | 7.2 ms | 8.0 ms | +10.0% |
| SHRINCS | sign | 2,668.5 ms | 3,615.5 ms | +35.5% |
| SHRINCS | redundant, progress | 5,417.4 ms | 7,309.3 ms | +34.9% |
| Bonsai (ZIP 274, BLAKE2) | sign, cached | 5,416.9 ms | 8,586.0 ms | +58.5% |
| Bonsai (ZIP 274, BLAKE2) | redundant, cached | 10.92 s | 17.27 s | +58.1% |
| leanSPHINCS-160 (EIP-8141, Keccak) | sign, cached | 15.74 s | 15.77 s | +0.1% |
| leanSPHINCS-160 (EIP-8141, Keccak) | redundant, cached | 31.50 s | 31.54 s | +0.1% |

The HASH peripheral against the coreapp's software SHA-2 on the same device
(the coreapp at `6f57759090`):

| operation | fast: coreapp `sha2-opt` | fast: kernel HASH | small: coreapp `sha2-small` | small: kernel HASH |
|---|--:|--:|--:|--:|
| 128s sign | 58.10 s | 3,395.4 ms (17.1×) | 76.63 s | 4,190.8 ms (18.3×) |
| 128s redundant, progress | 116.36 s | 6,902.4 ms (16.9×) | 153.42 s | 8,498.9 ms (18.1×) |
| 128s keygen | 7,541.1 ms | 433.9 ms (17.4×) | 10.06 s | 472.4 ms (21.3×) |
| 128s verify | 68.1 ms | 7.2 ms (9.4×) | 87.0 ms | 8.0 ms (10.9×) |
| SHRINCS sign | 45.28 s | 2,668.5 ms (17.0×) | 59.12 s | 3,615.5 ms (16.4×) |
| SHRINCS redundant, progress | 90.60 s | 5,417.4 ms (16.7×) | 118.30 s | 7,309.3 ms (16.2×) |

Against the Safe 7's secmon, the SHA-2 sets and Bonsai take 6-8% less time
(128s redundant 6.90 s against 7.51 s); leanSPHINCS takes 44-46% more: the
T3B1 kernel links no ML-DSA, so its Keccak runs on trezor-crypto's
permutation (`SLH_KECCAK_MLDSA` off). Bonsai and leanSPHINCS hash in
software in either world, so their times did not move with the signer.

## Tools

- `tests/device_tests/test_benchmark_slh.py`: every benchmark of a set, or
  the ones `SLH_BENCH_NAMES` selects. `SLH_BENCH_JSON` saves each result as
  it arrives; `SLH_BENCH_TIMEOUT` limits one call (2 h);
  `SLH_BENCH_CACHE_DIR` with `SLH_BENCH_FW_HASH` keeps results per firmware
  image, so a rerun skips them.
- `core/tools/slh_bench_summary.py`: the speed per operation (mean,
  fastest, slowest, spread) and the known answers; `--baseline` compares
  with an earlier run.
- `core/tools/slh_footprint.py`: SLH flash and RAM from the linker map and
  the worst static stack, per world.
- `core/tools/slh_feature_footprint.py`: the flash each scheme switch and
  built-in feature adds, per SHA-2 variant (sha2-hw fast and small,
  sha2-sw-opt, sha2-sw-small; built in T3W1 secmon), and which variants
  each model's signer uses (from its `model.toml`). The CI's footprint job
  runs it.
- CI: `.github/workflows/core-slh-bench.yml` (manual) runs the host tests,
  then builds, flashes and times the chosen benchmarks on a hardware runner.

## Tests

- Host: `make -C core/embed/sec/slh/tests test switches profiles`, and the
  official vectors (`fetch_vectors.sh`, `make acvp bonsai leansphincs128 leansphincs160`);
  `make test_128_24` (about half an hour); `make test128f` (SLH-DSA-128f:
  sphincsplus, every mode, the fault tests in each redundancy mode);
  `make testblake2s` (SLH-BLAKE2s-128s and -128f against
  `slh_blake2s_ref.py`'s vectors, the same modes and fault tests).
- Core unit test (emulator): `make -C core test TESTOPTS=test_apps.benchmark.slh.py`.
- Device: `pytest tests/device_tests/test_benchmark_slh.py` (the sets are
  marked `slow`).
