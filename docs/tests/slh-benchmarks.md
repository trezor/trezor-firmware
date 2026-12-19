# SLH-DSA benchmarks

Keygen, signing and verification on the device for FIPS 205 SLH-DSA-128s
and the SPHINCS-family schemes (SHRINCS fallback, Bonsai on BLAKE2,
leanSPHINCS as EIP-8504 on Keccak), on
the signer in `core/embed/sec/slh` (see its
[README](../../core/embed/sec/slh/README.md)).

The key comes from a fixed seed and the message is fixed, so every run does
the same work. After each timed operation the firmware compares the key and
the signature with known answers, so a benchmark that returns a time also
checked its output. `known-answers` also checks the official vectors where
they exist: NIST ACVP for 128s, the SHRINCS BIP for SHRINCS, ZIP 274 for
Bonsai, EIP-8504 for leanSPHINCS.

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
`bonsai`, `lean`; op `keygen`, `sign` (every tree rebuilt), `sign-cached`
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
flash; both make the same signatures. Flash of the SLH framework from
`slh_footprint.py`, progress and fault hardening included, without the
benchmark harness or trezor-crypto's hash code:

| build | fast | small |
|---|--:|--:|
| **secmon, default profile: 128s, SHRINCS (T3W1, T3T2)** | **17,279 B** | **15,356 B** |
| secmon, every scheme: ACVP 128s, BIP, ZIP 274, EIP-8504 | 26,288 B | 23,097 B |
| coreapp, default profile (T3T1, T3B1, T2B1, T2T1) | 20,000 B | 15,668 B |

Static RAM is 801 B (default secmon), 1,574 B (every scheme) and 805 B
(coreapp) in both; the worst static stack is 6.6-6.7 KB. Fault hardening
is about 1.7 KB of each build; fast's progress by hash work 328 B.
Bonsai also links trezor-crypto's BLAKE2b (2,464 B); EIP-8504's
Keccak-256 runs on the Keccak backend's sponge, so no SHA-3 is linked.

Times in secmon on the HASH peripheral, every scheme built, USB on, mean
of 3 runs (spread under 0.1%); every set passed its known answers in both
builds:

| set | operation | fast | small | small against fast |
|---|---|--:|--:|--:|
| **SLH-DSA-SHA2-128s** | **sign** | **3,638.5 ms** | **4,467.1 ms** | **+22.8%** |
| SLH-DSA-SHA2-128s | sign, top tree cached | 3,174.2 ms | 3,967.3 ms | +25.0% |
| SLH-DSA-SHA2-128s | redundant, cached | 6,468.6 ms | 8,054.9 ms | +24.5% |
| SLH-DSA-SHA2-128s | keygen | 467.1 ms | 504.0 ms | +7.9% |
| SLH-DSA-SHA2-128s | verify | 7.7 ms | 8.4 ms | +9.1% |
| SHRINCS | sign | 2,859.3 ms | 3,862.3 ms | +35.1% |
| SHRINCS | sign, cached | 2,396.6 ms | 3,361.7 ms | +40.3% |
| SHRINCS | redundant, cached | 4,882.1 ms | 6,811.4 ms | +39.5% |
| Bonsai (ZIP 274, BLAKE2) | sign, cached | 5,786.3 ms | 9,132.8 ms | +57.8% |
| Bonsai (ZIP 274, BLAKE2) | redundant, cached | 11,674.3 ms | 18,373.3 ms | +57.4% |
| leanSPHINCS (EIP-8504, Keccak) | sign, cached | 31,771.5 ms | 32,056.0 ms | +0.9% |
| leanSPHINCS (EIP-8504, Keccak) | redundant, cached | 63,674.9 ms | 64,180.4 ms | +0.8% |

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
  official vectors (`fetch_vectors.sh`, `make acvp bonsai eip8504`).
- Core unit test (emulator): `make -C core test TESTOPTS=test_apps.benchmark.slh.py`.
- Device: `pytest tests/device_tests/test_benchmark_slh.py` (the sets are
  marked `slow`).
