# SLH-DSA benchmarks

Keygen, signing and verification on the device for FIPS 205 SLH-DSA and
for cost models of the SPHINCS-family drafts (SHRINCS fallback, Bonsai,
leanSPHINCS, SHRIMPS), on each hash backend of the signer in
`core/embed/sec/slh` (see its [README](../../core/embed/sec/slh/README.md)):

| Backend | Hash | Built on |
|---|---|---|
| `sha2-opt` | SHA-256 in software (trezor-crypto) | every model, emulator |
| `shake` | SHAKE256 in software (trezor-crypto) | every model, emulator |
| `blake2` | BLAKE2s / BLAKE2b in software (Bonsai's hash) | every model, emulator |
| `sha2-hw-seed-replay-236c` | SHA-256 on the HASH peripheral, seed block re-sent | STM32U5 models |
| `sha2-hw-ctx` | SHA-256 on the HASH peripheral, saved context (for benchmarks) | STM32U5 models |
| `sha2-hw-ctx-exact` | SHA-256 on the HASH peripheral, a saved context per first ADRS word (for benchmarks) | STM32U5 models |

Every SHA-2 backend uses the FIPS 205 form: PK.seed padded to a 64-byte
block. The HASH backends' digests are C at -O2 with two short inline
assembly bursts (the context restore and the seed block): routines for
n = 16 and a generic one for any even n up to 32 (leanSPHINCS n 18, Bonsai
n 20), the latter compiled only where the profile allows n > 16. The same
routines in Thumb-2 assembly (`slh_hw_chain_thumb2.S`) build with
`SLH_HW_C=0`; the C measured 2.5 to 4.0% faster for about 1.7 KB of flash
(set `c-final` below).

The key comes from a fixed seed and the message is fixed, so every run does
the same work and every backend of a hash family gives the same signature.
After each timed signature the firmware compares the key and the signature
with known answers, so a benchmark that returns a time also checked its
output. `known-answers` checks the official vectors where they exist: NIST
ACVP for SLH-DSA-128s/128f (SHA-2, SHAKE), the SHRINCS BIP for SHRINCS
(SHA-2); the drafts' cost models have regression values only.

## Where it runs

Each world builds its own profile of the signer
(`core/embed/sec/slh/inc/sec/slh_config.h`), sized for the sets it serves:

| World (T3W1) | Profile | Sets | Backends | Stack |
|---|---|---|---|---|
| secmon | `128s_shrincs` (n = 16, d <= 7, k <= 14) | 128s, SHRINCS fallback | HASH peripheral, `sha2-opt` | 32 KB, SRAM2 |
| kernel | `all_but_128f` (n <= 20, d <= 7, k <= 18) | all but 128f | software (no HASH access) | 12 KB, SRAM5 |
| emulator | `full` | all | software | host |

This default build is the best variant measured so far. The kernel runs a
request itself when it has the backend and set, and hands the rest to
secmon. A software backend that both worlds have also appears as
`<backend>@secmon`, the same code timed from secmon. On models without
secmon the kernel is the secure world and runs everything. The screen names
the scheme, the backend and world, the networks that use the scheme with
that hash (or "<scheme> alt. candidate"), and the operation.

### Build variants

The profile and its limits can be changed per world at build time, without
editing sources (`sec/slh/build.rs`):

| Variable | Values |
|---|---|
| `SLH_PROFILE_SECURE`, `SLH_PROFILE_NONSECURE` | `128s_shrincs`, `all_but_128f`, `full` |
| `SLH_DEFINES_SECURE`, `SLH_DEFINES_NONSECURE`, `SLH_DEFINES` | space-separated `NAME=VALUE` |

Defines: the limits `SLH_MAX_N`, `SLH_MAX_D`, `SLH_MAX_K`, `SLH_MAX_TREE_H`,
`SLH_MAX_WOTS_LEN`, the sets `SLH_HAVE_128F`, `SLH_HAVE_DRAFTS`,
`SLH_HAVE_EIP8504`, the hashes `SLH_HASH_KECCAK`, `SLH_HASH_BLAKE2`, and
`SLH_WOTS_W256` (w = 256), `SLH_HW_ANY_N`, `SLH_HW_TOPS16`,
`SLH_HW_GENERIC_N16`, `SLH_HW_C` (1, the default: the HASH digests in C;
0: from `slh_hw_chain_thumb2.S`), `SLH_HW_C_ASM_RESTORE` and
`SLH_HW_C_ASM_SEED` (1, the default: the context restore and the seed
block as inline assembly), how a HASH digest starts (`SLH_HW_CR_ONCE=0`,
`SLH_HW_SEED_ZEROS=0`, `SLH_HW_CTX_EXACT=0`, `SLH_HW_CTX_SELFCHECK_WIDE`,
see the README), and for measurements only `SLH_HW_LAYOUT_PAD`,
`SLH_BENCH_STACK_PAD`. `SLH_HW_CFLAGS` replaces the HASH driver's `-O2`
(empty: the firmware's `-Os`). For example a kernel as specialised as secmon, to
time the same code in SRAM5 and SRAM2:

```sh
SLH_PROFILE_NONSECURE=128s_shrincs xtask build firmware -m T3W1 --benchmark -p test
```

## Build and run

Build the firmware with `--benchmark` (add `-p test` for the device tests,
which need debuglink):

```sh
xtask build firmware -m T3W1 --benchmark -p test     # or --emulator
```

Names are `slh/<params>/<backend>/<op>`: params `128s`, `128f`,
`shrincs`, `bonsai`, `lean`, `shrimps`; op `keygen`, `sign` (every tree
rebuilt), `sign-cached` (top tree from keygen's cache), `verify`,
`known-answers`, and the signing variants `-usb-masked` (USB interrupt
masked by the kernel during the call) and `-usb-stopped` (`usb_stop()` ...
`usb_start()` around it). The drafts sign with the top tree cached only.
`slh/kat/<backend>` checks the hash-level known answers. Each
request times one operation and returns milliseconds to the microsecond.

The firmware sends the names of all its benchmarks in one message of at
most 8,704 bytes, which these names spelled out would not fit, so it lists
them by number, `slh/<params>/<backend>/<op and flags, hex>`, and adds four
entries that name the numbers (`slh:p=...`, `slh:v=...`, `slh:o=...`,
`slh:f=...`; `core/src/apps/benchmark/slh.py`). The tools and the tests
below translate both ways (`core/tools/slh_names.py`) and show, take and
save the names above. With trezorctl, look a benchmark up first:

```sh
core/tools/slh_benchmark.py --list       # slh/128s/sha2-hw-ctx/sign-cached  slh/0/4/3
trezorctl benchmark run 'slh/0/4/3'
```

### Signing in steps, with progress

`slh_sign_begin` / `slh_sign_step` / `slh_sign_finish` (`slh_sign.h`) sign
in k + d steps, one FORS tree or one layer each (21 for 128s, 15 for the
SHRINCS fallback), so a UI can show progress between them without
callbacks; the session stays in the signing world's RAM (secmon for the
HASH backends) and the bytes equal `slh_sign`'s. The benchmarks
`sign-cached-stepped*` (128s and SHRINCS on the HASH backends) time it:
`-stepped` without a screen update, `-stepped-progress` redrawing the
progress screen's green border after every step, `-stepped-border` only the
border (`LayoutObj.paint_incremental`), `-stepped-border-skip` skipping a
paint while the display still holds the last frame
(`display_frame_buffer_ready`), `-painttime` reporting the time inside the
paints; `ui/progress-paint*` paints without signing. The progress screen
moves only with animations on: the set `stepped` builds with
`--disable-animation false`.

## Tools

- `tests/device_tests/test_benchmark_slh.py`: all benchmarks of a set
  (`test_slh_128s`, ...), or the ones named by `SLH_BENCH_NAMES` (globs over
  `<params>/<backend>/<op>`, `test_slh_names`) `SLH_BENCH_REPEAT` times.
  `SLH_BENCH_JSON=<file>` saves every result as it arrives.
- `core/tools/slh_tables.py results.json`: the tables, one set per scheme,
  every value with its change against the row above: operations by backend
  and world, signing with USB on, masked and stopped, the test vectors.
- `core/tools/slh_footprint.py`: SLH flash and RAM in the last build (from
  the linker map) and its worst static stack (the build's own compile
  commands replayed with stack usage), per world.
- `core/tools/slh_experiments.py`: builds, flashes and measures variants and
  writes `report.md` with all tables. `list` shows the variants and the
  experiment sets (`baseline`, `placement`, `support`, `secmon-n20`,
  `c-vs-asm`, `c-vs-asm-2`, `c-final`, `layout`, `isolation`, `stepped`,
  `start`); `run <set>`
  runs one (`--from <label>` resumes), `build <variant>` only builds. The
  report starts with a summary: the baseline in absolute values, every
  other variant against it.

```sh
core/tools/slh_experiments.py run placement -o results/placement
core/tools/slh_tables.py results/placement/kernel-n16.json
```

## Tests

- Host: `make -C core/embed/sec/slh/tests test PYTHON=.venv/bin/python`
  (signer, hashes, SHRINCS BIP vectors, the secure entry point in every
  profile); `switches` (the build switches), `acvp` (all NIST ACVP
  vectors), `official` (regenerates the device's official vectors).
- Core unit test (emulator): `make -C core test TESTOPTS=test_apps.benchmark.slh.py`.
- Device tests: `pytest tests/device_tests/test_benchmark_slh.py`
  (the sets are marked `slow`).
- HASH context on the device: `pytest tests/device_tests/test_benchmark_slh.py -k hash_`
  (the start-method matrix with USB on and masked, a soak of
  `SLH_HASH_SOAK_ROUNDS` runs with new inputs, the register liveness map,
  and `SLH_HASH_BENCH_BATCHES` batches of cycles per digest). Run it on
  every MCU and silicon revision the saved context is enabled for; each
  report names the silicon ID.
