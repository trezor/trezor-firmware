# SLH-DSA benchmarks

Keygen, signing and verification on the device for FIPS 205 SLH-DSA-128s
and the SPHINCS-family schemes (SHRINCS fallback, Bonsai on BLAKE2,
leanSPHINCS as EIP-8141 and EIP-8504 on Keccak), on
the signer in `core/embed/sec/slh` (see its
[README](../../core/embed/sec/slh/README.md)).

The key comes from a fixed seed and the message is fixed, so every run does
the same work. After each timed operation the firmware compares the key and
the signature with known answers, so a benchmark that returns a time also
checked its output. `known-answers` also checks the official vectors where
they exist: NIST ACVP for 128s, the SHRINCS BIP for SHRINCS, ZIP 274 for
Bonsai, EIP-8141 and EIP-8504 for the two leanSPHINCS sets.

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
`bonsai`, `eip8504`, `eip8141`; op `keygen`, `sign` (every tree rebuilt), `sign-cached`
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
| **CI default: those, Bonsai (ZIP 274), leanSPHINCS (EIP-8141)** | **26,463 B** | **23,292 B** |
| every scheme: also EIP-8504, SLH-DSA-SHA2-128-24 (SP 800-230 draft) | 27,388 B | 24,213 B |

What each build switch adds to the secmon default:

| switch | scheme | fast | small |
|---|---|--:|--:|
| `SLH_HAVE_EIP8141=1` | leanSPHINCS, EIP-8141 | +5,160 B | +5,172 B |
| `SLH_HAVE_BONSAI=1` | Bonsai, ZIP 274; also trezor-crypto's BLAKE2b (2,464 B) | +5,964 B | +4,716 B |
| `SLH_HAVE_EIP8504=1` | leanSPHINCS, EIP-8504 | +4,113 B | +4,117 B |
| `SLH_HAVE_128_24=1` | SLH-DSA-SHA2-128-24 | +8 B | +8 B |

With THP the benchmark firmware still fits on T3T1 and T3T2 (CI default
suite; T3T1 with `thp` added to its model features), the firmware flash
region used:

| model, THP on | no benchmark | suite, fast | suite, small |
|---|--:|--:|--:|
| T3T1 (1,664 KB) | 1,604.5 KB (96.4%) | 1,655.5 KB (99.5%) | 1,650.0 KB (99.2%) |
| T3T2 (1,640 KB) | 1,582.5 KB (96.5%) | 1,640.0 KB (100.0%) | 1,632.0 KB (99.5%) |

On T3T1 the signer is in that region (26,979 B fast, 21,136 B small, plus
the 7.2 KB harness); on T3T2 it is in secmon's, and the region holds the
benchmark app. T3T2's fast build has under 0.5 KB left.

Static RAM is 801 B (default), 1,574 B with Bonsai, in both; the worst
static stack is 6.5 KB. Fault hardening is about 1.7 KB of each build;
fast's progress by hash work 328 B. The leanSPHINCS EIPs' Keccak-256 runs
on the Keccak backend's sponge (ML-DSA's permutation): no SHA-3 is linked.

Times of the CI default in secmon on the HASH peripheral, the progress bar
drawn (animations on), USB on, mean of 3 runs (spread under 0.1%); every
set passed its known answers in both builds (ACVP, BIP 363, ZIP 274,
EIP-8141):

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
| leanSPHINCS (EIP-8141, Keccak) | sign, cached | 10.80 s | 10.96 s | +1.6% |
| leanSPHINCS (EIP-8141, Keccak) | redundant, cached | 21.70 s | 22.02 s | +1.5% |

EIP-8504 (its switch on) signs in 31.77 s fast, 32.06 s small with the top
tree cached: its trees are larger than EIP-8141's (2^8 bottom leaves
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
| Keccak-f[1600] bit-interleaved in C (32-bit words) | +4,067 B | EIP-8504 +7.9% | neither |
| Keccak: one-block F absorbed by lanes, backend at -O2 | +683 B | EIP-8504 +0.3% | neither |

EIP-8504 spends 85% of its time in the permutation (about 250,000 per
signature, 127 µs each on the ML-DSA one): only an assembly Keccak-f[1600]
would make it faster.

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
- CI: `.github/workflows/core-slh-bench.yml` (manual) runs the host tests,
  then builds, flashes and times the chosen benchmarks on a hardware runner.

## Tests

- Host: `make -C core/embed/sec/slh/tests test switches profiles`, and the
  official vectors (`fetch_vectors.sh`, `make acvp bonsai eip8504 eip8141`);
  `make test_128_24` (about half an hour).
- Core unit test (emulator): `make -C core test TESTOPTS=test_apps.benchmark.slh.py`.
- Device: `pytest tests/device_tests/test_benchmark_slh.py` (the sets are
  marked `slow`).
