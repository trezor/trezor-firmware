# SLH-DSA benchmarks

Keygen, signing and verification on the device for FIPS 205 SLH-DSA-128s
and the SPHINCS-family drafts (SHRINCS fallback, Bonsai, leanSPHINCS), on
the signer in `core/embed/sec/slh` (see its
[README](../../core/embed/sec/slh/README.md)).

The key comes from a fixed seed and the message is fixed, so every run does
the same work. After each timed operation the firmware compares the key and
the signature with known answers, so a benchmark that returns a time also
checked its output. `known-answers` also checks the official vectors where
they exist: NIST ACVP for 128s, the SHRINCS BIP for SHRINCS.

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
  official vectors (`fetch_vectors.sh`, `make acvp bonsai`).
- Core unit test (emulator): `make -C core test TESTOPTS=test_apps.benchmark.slh.py`.
- Device: `pytest tests/device_tests/test_benchmark_slh.py` (the sets are
  marked `slow`).
