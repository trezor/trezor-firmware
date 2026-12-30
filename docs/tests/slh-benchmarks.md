# SLH-DSA benchmarks

Keygen, signing and verification on the device for FIPS 205 SLH-DSA-128s
and the SPHINCS-family schemes (SHRINCS fallback, Bonsai on BLAKE2,
leanSPHINCS-160 on Keccak), on the signer `rust/trezor-slh` (see
[SLH signing framework](../core/misc/slh-signing-framework.md), and the
[README](../../core/embed/sec/slh/README.md) of what the firmware adds
around it).

The key comes from a fixed seed and the message is fixed, so every run does
the same work. After each timed operation the firmware compares the key and
the signature with known answers, so a benchmark that returns a time also
checked its output. `known-answers` also checks the official vectors where
they exist: NIST ACVP for SLH-DSA-128s, the SHRINCS BIP for SHRINCS, ZIP
274 for Bonsai, the leanSPHINCS-160 vectors.

## Build and run

```sh
xtask build firmware -m T3W1 --benchmark -p test          # the default variant, smallft
SLH_DEFINES_SECURE="SLH_RUST_VARIANT=ext" xtask build ... # the fast core
pytest tests/device_tests/test_benchmark_slh.py -k test_slh_128s
SLH_BENCH_NAMES="128s/*/sign-cached" SLH_BENCH_REPEAT=3 SLH_BENCH_JSON=out.json \
  pytest tests/device_tests/test_benchmark_slh.py -k test_slh_names
core/tools/slh_bench_summary.py out.json                  # speed per operation
core/tools/slh_rust_footprint.py --map core/build/artifacts/T3W1/secmon.map \
  --out footprint.json                                    # flash and RAM of the signer
```

The signer is in the image of a device only: the emulator has none, and
the benchmark offers nothing there.

`SLH_DEFINES_SECURE` sets the signer's switches for a build. The default
builds SLH-DSA-128s and SHRINCS; `SLH_HAVE_BONSAI=1
SLH_HAVE_LEANSPHINCS160=1` with their limits (`SLH_MAX_N=20 SLH_MAX_K=18
SLH_MAX_TREE_H=20 SLH_MAX_WOTS_LEN=53`) adds the other two, as CI does;
`SLH_RUST_SHAKE=1` adds SLH-DSA-SHAKE-128s; `SLH_HASH_SHA2_HW=0` signs on
software SHA-2 instead of the HASH peripheral, to time it on a Safe 7.

Names are `slh/<params>/<backend>/<op>`: params `128s`, `shrincs`,
`bonsai`, `leansphincs160`; backend `rust-sha2-hw` (the HASH peripheral),
`rust-sha2` (software), `rust-shake`, `rust-blake2` (Bonsai),
`rust-keccak-c` (leanSPHINCS-160); op `keygen`, `sign` (every tree
rebuilt), `sign-cached` (top tree from keygen's cache),
`sign-redundant-progress`, `sign-cached-redundant-progress` (the redundant
computation, with the progress counter), `verify`, `known-answers`, and the
signing variants `-usb-masked` (the USB interrupt masked) and
`-usb-stopped`. Bonsai and leanSPHINCS-160 sign with the top tree cached
only. `slh/kat/<backend>` checks the hash-level known answers.

The firmware lists its benchmarks by number to fit THP's 8,704-byte message
(`core/src/apps/benchmark/slh.py`); `core/tools/slh_names.py` translates,
and `core/tools/slh_benchmark.py --list` shows them for `trezorctl
benchmark run`.

## Results

None are written here. The flash, RAM and signing times of this signer
(the Rust signer with its four fault countermeasures) are measured by CI,
`.github/workflows/core-slh-bench.yml`:

- the **footprint** job builds T3W1 secmon with each scheme and each
  countermeasure changed alone and prints what each adds
  (`core/tools/slh_rust_footprint.py`);
- the **device benchmark** job builds, flashes and times the signer's
  variants (`smallft`, the default, and `ext`; where the HASH peripheral
  signs, `smallft` also on software SHA-2) on each model on a hardware
  runner, checks every scheme's known answers in each, and prints the
  times with the signer's flash and RAM per variant.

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
  fastest, slowest, spread) and the known answers; `--flash` adds the
  signer's flash to every row, `--baseline` compares with another run.
- `core/tools/slh_rust_footprint.py`: the signer's flash and RAM from a
  linker map, by part (the crate, its primitives, the glue, the C it
  links); with `--matrix`, builds T3W1 secmon per scheme, per
  countermeasure and per build switch and prints what each adds. The CI's
  footprint job runs it.
- `core/embed/sec/slh/tests/cost_unicorn.py`: instructions and HASH blocks
  of one redundant signature, counted in Unicorn on a world's ELF.
- CI: `.github/workflows/core-slh-bench.yml` runs the host tests, the
  signer as compiled in Unicorn (its WOTS-key routine, the stack scrub),
  the footprint job, and builds, flashes and times the chosen benchmarks
  on a hardware runner.

## Tests

- Host: `cd rust/trezor-slh && ./switches.sh test` (the crate, every
  switch row; with `SLH_VECTORS=<dir>` after
  `core/embed/sec/slh/tests/fetch_vectors.sh <dir>` also the official
  vectors), and `make -C core/embed/sec/slh/tests test` (the benchmark's
  entry over the glue).
- Core unit test (emulator): `make -C core test TESTOPTS=test_apps.benchmark.slh.py`;
  the emulator has no signer, so the test finds nothing offered and signs
  nothing there.
- Device: `pytest tests/device_tests/test_benchmark_slh.py` (the sets are
  marked `slow`).
