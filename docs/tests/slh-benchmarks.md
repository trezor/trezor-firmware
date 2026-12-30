# SLH-DSA benchmarks

Keygen, signing and verification on the device for FIPS 205 SLH-DSA-128s
and the SPHINCS-family schemes (SHRINCS fallback, Bonsai on BLAKE2,
leanSPHINCS-160 on Keccak), on the signer in `core/embed/sec/slh` (see its
[README](../../core/embed/sec/slh/README.md) and
[SLH signing framework](../core/misc/slh-signing-framework.md)).

The key comes from a fixed seed and the message is fixed, so every run does
the same work. After each timed operation the firmware compares the key and
the signature with known answers, so a benchmark that returns a time also
checked its output. `known-answers` also checks the official vectors where
they exist: NIST ACVP for SLH-DSA-128s, the SHRINCS BIP for SHRINCS, ZIP
274 for Bonsai, the leanSPHINCS-160 vectors.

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
`bonsai`, `leansphincs160`; op `keygen`, `sign` (every tree rebuilt),
`sign-cached` (top tree from keygen's cache), `sign-redundant-progress`,
`sign-cached-redundant-progress` (the redundant computation, with the
progress counter), `verify`, `known-answers`, and the signing variants
`-usb-masked` (the USB interrupt masked) and `-usb-stopped`. Bonsai and
leanSPHINCS-160 sign with the top tree cached only. `slh/kat/<backend>`
checks the hash-level known answers.

The firmware lists its benchmarks by number to fit THP's 8,704-byte message
(`core/src/apps/benchmark/slh.py`); `core/tools/slh_names.py` translates,
and `core/tools/slh_benchmark.py --list` shows them for `trezorctl
benchmark run`.

## Results

None are written here. The flash, RAM and signing times of this signer
(the C signer with its four fault countermeasures) are measured by CI,
`.github/workflows/core-slh-bench.yml`:

- the **footprint** job builds T3W1 secmon with each scheme and built-in
  feature changed alone and prints what each adds, per SHA-2 variant
  (`core/tools/slh_feature_footprint.py`);
- the **device benchmark** job builds, flashes and times fast
  (`SLH_SMALL=0`) and small (`SLH_SMALL=1`) on each model on a hardware
  runner, checks every scheme's known answers in both, and prints the
  times with the flash per part.

Where each model signs: T3W1 and T3T2 in secmon and T3B1 and T3T1 in their
kernels, on the HASH peripheral; T2T1 and T2B1 in the coreapp, on software
SHA-2. Bonsai and leanSPHINCS-160 hash in software in every world.
Redundant signing, the mode to ship, runs every unit twice.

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
- `core/embed/sec/slh/tests/cost_unicorn.py`: instructions and HASH blocks
  of one redundant signature, counted in Unicorn on a world's ELF.
- CI: `.github/workflows/core-slh-bench.yml` runs the host tests, the stack
  scrub, the footprint job, and builds, flashes and times the chosen
  benchmarks on a hardware runner.

## Tests

- Host: `make -C core/embed/sec/slh/tests test switches profiles`, and the
  official vectors (`fetch_vectors.sh`, `make acvp bonsai leansphincs160`).
- Core unit test (emulator): `make -C core test TESTOPTS=test_apps.benchmark.slh.py`.
- Device: `pytest tests/device_tests/test_benchmark_slh.py` (the sets are
  marked `slow`).
