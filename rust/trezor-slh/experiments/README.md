# Refused configurations of the Rust SLH signer

Build variants of `trezor-slh` that were measured on the device (T3W1) and
refused. They are kept here so that one can be rebuilt and measured again,
but they are in no catalogue, table, image or CI job of the main tree.

- `instances/<package>/`: the package, as those of `../instances`: the
  crate's sources with its own features (and its own opt-level, which the
  build passes in `SLH_RUST_PKG_OPTS`).
- `<package>.patch`: the lines that put the package back into the
  multi-variant benchmark image (see [Re-enabling](#re-enabling-an-instance)).
- `asm-wots.patch`: the HASH backend's WOTS chains in assembly, a switch of
  the firmware glue and not a package, with its two instances (see
  [The WOTS chains in assembly](#the-wots-chains-in-assembly)).
- `xxl-feature.patch`, `hot-feature.patch`: the crate's `xxl` and `hot`
  features, which only refused variants used and which are no longer in the
  crate (see [The crate's `xxl` and `hot` features](#the-crates-xxl-and-hot-features)).

## What was refused, and why

Flash is the signer and its primitives without the glue, in an image with
four schemes (128s, SHRINCS, Bonsai, leanSPHINCS-160). Times are SLH-DSA-SHA2-128s
on the HASH peripheral, in ms: `keygen` / `sign-cached-redundant-progress` /
`verify`. The default variant is `smallft` at opt-level z (`variants.txt`:
the firmware's build takes it unless SLH_RUST_VARIANT names another). Until the HASH
backend's WOTS key became one Rust routine it was `smallft-asm`, the same
package with the WOTS chains in assembly, refused since (the last two rows):
"the default" in the reasons of the rows before them is that one.

| instance | package, opt-level | configuration | flash | times | why refused |
|---|---|---|--:|---|---|
| `lean` | `lean`, 3 | the crate's own primitives, `hw-unroll` | 60,863 B | 573 / 7,832 / 10.4 | bigger and slower than `ext-asm`; leanSPHINCS-160 2× slower (its own Keccak) |
| `o2` | `o2`, 2 | the image's SHA-256 and Keccak (`extern-*`), `hw-unroll` | 51,405 B | 571 / 7,841 / 10.3 | no faster than `lean` or `ext`, 20 KB over `smallft-asm` |
| `xxl` | `xxl`, 3 | the core per backend (feature `xxl`), `hw-unroll` | 76,885 B, of which 16,392 B are the per-backend copies of the core in the glue | 569 / 7,760 / 10.4 | the largest, no speed gain |
| `hotz` | `hotz`, z | as `ext` built for size, the hot paths at speed (`hot`) | 31,769 B | 504 / 7,103 / 10.3 | without the assembly slower than the default; with it (measured as `hotz-asm-cut`) about 2% faster than the default (458 / 6,555 / 10.3 against 468 / 6,682 / 11.0) for about 0.7 KB more: not worth a second variant |
| `smallft-asm-cut` | `smallft-cut`, z | as `smallft-asm`, with `trim` and `extern-hmac`, 128s and SHRINCS only | not measured | 467 / 6,682 / 10.7 | the "cuts" these packages were made for were reverted: they are now the code of `smallft`, `ext` and `hotz` with two switches set (`trim`, `extern-hmac`), and the names mislead |
| `ext-asm-cut` | `ext-cut`, 3 | as `ext-asm`, likewise | not measured | 458 / 6,484 / 10.0 | as above |
| `hotz-asm-cut` | `hotz-cut`, z | as `hotz` with the WOTS chains in assembly, likewise | not measured | 458 / 6,555 / 10.3 | as above |
| `smallft-asm` | `smallft`, z | as `smallft`, the WOTS chains in the glue's assembly routine (`SLH_RUST_ASM_WOTS=1`) | the WOTS-key path alone: 1,380 B, against 1,138 B | 468 / 6,674 / 10.6 | the Rust routine that replaced it is faster (409 / 5,962 / 10.6: keygen takes 12.6% less) and smaller, and it leaves no assembly to maintain |
| `ext-asm` | `ext`, 3 | as `ext`, likewise | not measured | 457 / 6,465 / 10.9 | as above (`ext` has not been measured with the routine yet) |

The times of the three `-cut` instances are from a second image (below),
where the default of then measured 468 / 6,682 / 11.0 and `ext-asm` 458 /
6,466 / 10.0; those of `smallft-asm` from the third, next to the routine;
the others are from the first.

What stays in the main tree, for comparison:

| signer | flash | times |
|---|--:|---|
| C fast | 30,415 B | 468 / 6,662 / 7.6 |
| C small | 27,228 B | 505 / 8,221 / 8.8 |
| Rust `ext` | 54,975 B as `ext-asm` | not measured with the routine (first image: 573 / 7,872 / 10.3 with the Rust loop over the chains, 457 / 6,465 / 10.9 with the assembly) |
| Rust `smallft` (the default) | 31,749 B as `smallft-asm`; with the routine about 250 B less | 409 / 5,962 / 10.6 (third image, as `smallft-one`) |

The 250 B are of the 128s and SHRINCS image with the production-shaped glue
(`SLH_RUST_GLUE=min SLH_RUST_TRIM=1`, opt-level z): the Rust signer is
12,909 B there with the routine, 13,159 B with the assembly and 12,491 B
with the loop over the chains that both replaced.

The crate's switches stay (`extern-*`, `hw-unroll`, `hw-fors-tree`, `trim`,
`defines` ...): what is refused is these combinations of them, and the two
features only refused variants used, `xxl` and `hot`, which were removed
from the crate and are kept here as patches
([below](#the-crates-xxl-and-hot-features)).

## Raw results

Two images, both measured on a T3W1 (Safe 7) on 2026-12-22, in ms; the
columns are the benchmark's operations. The device's JSON is not kept in the
repository. The flash figures of the first table were measured separately
and are recorded as reported: there is no raw data for them here, and no
flash figure for the `-cut` instances. Refused instances are in bold.

### First image

C fast, C small and the Rust instances `lean`, `ext`, `ext-asm`, `hotz`,
`o2`, `smallft`, `smallft-asm` and `xxl` side by side (and `ext-stats` and
`smallft-stats`, not timed), one run of each benchmark, the USB interrupt not
masked. All 244 benchmarks of the run passed: the hash-level known answers,
the key and signature known answers and the official vectors (ACVP, BIP 363,
ZIP 274, leanSPHINCS-160) on every instance.

SLH-DSA-SHA2-128s, on the HASH peripheral (`rust-<instance>-sha2-hw`,
C: `sha2-hw-reseed`, `c-small-sha2-hw`):

| signer | `keygen` | `sign` | `sign-cached` | `sign-cached-redundant-progress` | `sign-redundant-progress` | `verify` |
|---|--:|--:|--:|--:|--:|--:|
| **lean** | 572.6 | 4,366.9 | 3,808.7 | 7,831.8 | 8,950.7 | 10.4 |
| **o2** | 571.1 | 4,357.4 | 3,795.6 | 7,841.0 | 8,974.7 | 10.3 |
| **xxl** | 569.0 | 4,331.9 | 3,774.6 | 7,759.8 | 8,878.9 | 10.4 |
| ext | 572.6 | 4,374.8 | 3,811.6 | 7,872.2 | 9,003.9 | 10.3 |
| ext-asm | 456.9 | 3,554.8 | 3,112.7 | 6,465.1 | 7,366.3 | 10.9 |
| **hotz** | 504.5 | 3,914.0 | 3,419.6 | 7,102.9 | 8,089.1 | 10.3 |
| smallft | 544.7 | 4,202.4 | 3,674.8 | 7,590.0 | 8,673.4 | 10.8 |
| smallft-asm | 466.6 | 3,653.8 | 3,204.1 | 6,663.3 | 7,579.0 | 10.8 |
| C fast | 468.3 | 3,665.3 | 3,204.1 | 6,662.3 | 7,587.1 | 7.6 |
| C small | 505.5 | 4,480.4 | 3,983.1 | 8,220.7 | 9,216.8 | 8.8 |

SHRINCS (stateless path), on the HASH peripheral:

| signer | `sign` | `sign-cached` | `sign-cached-redundant-progress` | `sign-redundant-progress` |
|---|--:|--:|--:|--:|
| **lean** | 3,368.0 | 2,805.0 | 5,769.5 | 6,897.8 |
| **o2** | 3,356.8 | 2,796.1 | 5,781.1 | 6,908.4 |
| **xxl** | 3,334.7 | 2,774.7 | 5,708.5 | 6,827.5 |
| ext | 3,369.8 | 2,804.1 | 5,787.6 | 6,924.0 |
| ext-asm | 2,786.7 | 2,342.1 | 4,859.3 | 5,758.7 |
| **hotz** | 3,056.1 | 2,565.5 | 5,325.5 | 6,317.4 |
| smallft | 3,267.1 | 2,736.3 | 5,667.0 | 6,733.2 |
| smallft-asm | 2,875.8 | 2,419.0 | 5,036.5 | 5,952.8 |
| C fast | 2,878.9 | 2,416.9 | 5,026.3 | 5,952.6 |
| C small | 3,859.2 | 3,359.5 | 6,915.7 | 7,920.5 |

Bonsai on BLAKE2 and leanSPHINCS-160 on Keccak-256 (both in software):
`sign-cached` and `sign-cached-redundant-progress`:

| signer | Bonsai | Bonsai, redundant | leanSPHINCS-160 | leanSPHINCS-160, redundant |
|---|--:|--:|--:|--:|
| **lean** | 5,515.7 | 11,166.8 | 21,247.9 | 42,298.8 |
| **o2** | 5,520.4 | 11,208.1 | 10,762.2 | 21,545.4 |
| **xxl** | 5,594.2 | 11,322.0 | 21,377.1 | 42,533.4 |
| ext | 5,520.5 | 11,201.0 | 10,898.4 | 21,791.7 |
| ext-asm | 5,519.3 | 11,192.5 | 10,913.3 | 21,812.9 |
| **hotz** | 5,869.4 | 11,900.7 | 11,271.0 | 22,528.9 |
| smallft | 6,116.7 | 12,388.7 | 11,256.1 | 22,532.1 |
| smallft-asm | 6,111.0 | 12,394.2 | 11,256.5 | 22,534.4 |
| C fast | 5,654.6 | 11,458.1 | 10,983.3 | 21,917.8 |
| C small | 8,996.3 | 18,122.4 | 10,994.6 | 21,987.1 |

`lean` and `xxl` run leanSPHINCS-160 on the crate's own Keccak-f[1600]; the others
on the image's (`extern-keccak`).

### Second image

C fast, C small, the default and `ext-asm`, and the three `-cut` instances.
All 98 benchmarks of the run passed; the times are recorded as reported.
SLH-DSA-SHA2-128s and SHRINCS on the HASH peripheral:

| signer | 128s `keygen` | 128s `sign-cached` | 128s `sign-cached-redundant-progress` | 128s `sign-redundant-progress` | 128s `verify` | SHRINCS `sign-cached` | SHRINCS `sign-cached-redundant-progress` |
|---|--:|--:|--:|--:|--:|--:|--:|
| **smallft-asm-cut** | 467 | 3,219 | 6,682 | 7,613 | 10.7 | 2,442 | 5,074 |
| **ext-asm-cut** | 458 | 3,120 | 6,484 | 7,389 | 10.0 | 2,344 | 4,871 |
| **hotz-asm-cut** | 458 | 3,153 | 6,555 | 7,445 | 10.3 | 2,388 | 4,967 |
| smallft-asm | 468 | 3,219 | 6,682 | 7,607 | 11.0 | 2,443 | 5,082 |
| ext-asm | 458 | 3,110 | 6,466 | 7,365 | 10.0 | 2,341 | 4,864 |
| C fast | 468 | 3,201 | 6,645 | 7,577 | 7.6 | 2,415 | 5,025 |
| C small | 505 | 3,982 | 8,214 | 9,212 | 8.8 | 3,362 | 6,917 |

### Third image

C fast, C small and the Rust instances `smallft` (then a loop over a WOTS
key's chains, a call per chain), `smallft-asm` (the chains in assembly) and
`smallft-one` (the chains in one Rust routine, then behind a feature; now it
is the HASH backend's only WOTS-key path, and `smallft` is this instance),
and the stats twins of the first and the last, not timed. All 76 benchmarks
of the run passed. SLH-DSA-SHA2-128s and SHRINCS on the HASH peripheral:

| signer | 128s `keygen` | 128s `sign-cached` | 128s `sign-cached-redundant-progress` | 128s `sign-redundant-progress` | 128s `verify` | SHRINCS `sign-cached` | SHRINCS `sign-cached-redundant-progress` |
|---|--:|--:|--:|--:|--:|--:|--:|
| smallft (the loop) | 529.1 | 3,573.6 | 7,398.0 | 8,438.3 | 10.6 | 2,667.0 | 5,523.3 |
| **smallft-asm** | 468.0 | 3,208.3 | 6,673.8 | 7,583.4 | 10.6 | 2,423.7 | 5,033.5 |
| smallft-one (the routine) | 409.1 | 2,855.7 | 5,961.7 | 6,762.0 | 10.6 | 2,188.4 | 4,571.5 |
| C fast | 468.4 | 3,204.1 | 6,647.6 | 7,574.5 | 7.7 | 2,419.5 | 5,027.5 |
| C small | 506.4 | 3,981.2 | 8,232.1 | 9,228.9 | 8.7 | 3,364.5 | 6,915.1 |

The HASH backend's own counters (the stats twins; a counted poll is slower
than a plain one, so their totals are above the timed instances'): a 128s
keygen is 512 WOTS keys and 287,743 digests; in the WOTS-key slot the loop
took 88,165,081 cycles and 3,757,208 polls of the status register, the
routine 67,238,316 cycles and 3,489,321 polls.

## Building a package on its own

Each package builds from here with the features it declares (the repository's
toolchain, `nix-shell`):

```sh
cd rust/trezor-slh/experiments/instances/lean && cargo check
```

The packages `xxl`, `hotz` and `hotz-cut` still name the crate's `xxl` and
`hot` features in their tables, but the crate no longer reads them: as the
tree is, `xxl` builds as `lean`, and `hotz` and `hotz-cut` as `ext` at
opt-level z. To build what was measured, apply `xxl-feature.patch` or
`hot-feature.patch` first
([below](#the-crates-xxl-and-hot-features)).

None of them needs the firmware to compile. `o2`, `hotz` and the three
`-cut` packages only declare the image's primitives (`../ffi`), so anything that
links them needs those functions: the firmware image, or the host glue test
below, which builds them from trezor-crypto.

## Re-enabling an instance

Move the package back and apply its patch, from the repository root:

```sh
P=lean  # or o2, xxl, hotz
git mv rust/trezor-slh/experiments/instances/$P rust/trezor-slh/instances/$P
git apply rust/trezor-slh/experiments/$P.patch
```

The three `-cut` instances (`smallft-cut`, `ext-cut`, `hotz-cut`) run the
WOTS chains in assembly: apply `asm-wots.patch` first (below); their patches
are made against the tree with it, and with nothing else.

The patch sets the package's relative paths back, adds it to the
dependencies and the multi feature (`core/embed/sec/Cargo.toml`, the host
glue's `core/embed/sec/slh/tests/rust_glue/Cargo.toml`), appends the instance
to the catalogue (`core/embed/sec/src/slh_rust_cfg.rs`) with its table, names
and ids on the C side (`slh_rust.h`, `slh_secure_bench.h`,
`slh_secure_bench.c`, the host test's `test_secure_bench.c`) and in the
benchmark app (`core/src/apps/benchmark/slh.py`), and adds its opt-level to
the workflow's `SLH_RUST_PKG_OPTS`. The next build adds the package to
`core/embed/Cargo.lock`.

Then, for example (the host test runs every instance of the catalogue
unless `SLH_RUST_MULTI_SET` names some):

```sh
SLH_RUST_MULTI_SET=ext,lean make -C core/embed/sec/slh/tests test_secure_bench_rust_multi
cd core/embed && SLH_RUST_MULTI=1 SLH_RUST_MULTI_SET=ext,lean \
  SLH_RUST_PKG_OPTS="trezor-slh-ext=3 trezor-slh-lean=3" \
  SLH_DEFINES_SECURE="SLH_MAX_N=20 SLH_MAX_D=7 SLH_MAX_K=18 SLH_MAX_TREE_H=20 SLH_MAX_WOTS_LEN=53 SLH_HAVE_LEANSPHINCS160=1 SLH_HAVE_BONSAI=1 SLH_HASH_KECCAK=1 SLH_COUNT_REFUSALS=1 SLH_SMALL=0" \
  cargo xtask build firmware -m T3W1 --benchmark --bootloader-devel -p test
```

Each patch is made against the tree without any refused instance (those of
the `-cut` instances: with `asm-wots.patch` alone), and the tables are
positional: the catalogue index is the instance's table
(`SLH_RUST_VT_<n>`) and the place of its three names in C and Python. A
second patch therefore does not apply on top of the first: use
`git apply --3way` and resolve, or add its lines by hand after the first's
(the next index, the next three names, the counts one higher). To bring
them all back at once, revert the commits that moved them here
(`git log --oneline -- rust/trezor-slh/experiments/instances`).

`xxl` also needs the crate's `xxl` feature, and `hotz` and `hotz-cut` its
`hot` feature: apply `xxl-feature.patch` or `hot-feature.patch` first
([below](#the-crates-xxl-and-hot-features)).

The instance patches were made before the variants `rust-shake` and
`*-blake2s` (ids 28 to 35) were appended to the C tables and the benchmark
app, and `asm-wots.patch` before a later change of the workflow: on the
tree as it is they no longer apply as they are. `git apply --3way` leaves
conflicts in `slh_secure_bench.c`, `slh_secure_bench.h`, the host glue's
`Cargo.toml` and the workflow, to resolve by hand as described above for a
second patch (the next index, the next three names before the later
variants' lines, the counts one higher).

## The WOTS chains in assembly

`slh_asm_wots_chains16` (`core/embed/sec/slh/slh_rust_asm.S`, Cortex-M33)
computed all chains of a WOTS key on the HASH peripheral in one routine: the
value in registers, ADRSc as words patched in place. The HASH backend asked
the platform for it through `HashRegs::wots_chains16`, which the firmware
glue implemented with `SLH_RUST_ASM_WOTS=1` (or `SLH_RUST_ASM=1`) in
`SLH_DEFINES_SECURE`, and which the instances `ext-asm` and `smallft-asm`
had in a combined image. `smallft-asm` was the default variant.

Why it was written, from the file's header:

> the WOTS keys are 99% of keygen and 85 to 88% of a signature's hashing,
> and the Rust loop over a key's chains is slower than the C driver's.
> SLH-DSA-SHA2-128s keygen (512 WOTS keys, 287,743 digests) on a Safe 7
> (T3W1 secmon, 160 MHz), measured 2026-12-22 in one image, small builds
> with the FORS-tree slot (smallft):
>
> | signer | keygen | cycles per digest |
> |---|--:|--:|
> | C fast (`slh_hash_sha2_hw.c`) | 468 ms | about 260 |
> | Rust smallft (Rust loop) | 545 ms | about 303 |
> | Rust smallft-asm (this file) | 467 ms | about 260 |
>
> A chain step of the Rust loop is the C's instruction for instruction;
> its extra cost is per chain (about 700 cycles per 16-digest chain) and
> not explained yet.

What the cost was: about 300 instructions per chain around its PRF (the
ADRS turned from bytes into words twice, a wipe through `memset`, the
prologues and outlined helpers of three calls, the order's next index by a
division). And the engine hashes a block for longer than a digest takes to
prepare, which neither the loop, the C nor the assembly used: they compute
the data words and step the address between the engine's waits, while it is
idle.

Why it was refused: the Rust routine that does both
(`Stm32Hash::wots_chains` in `src/hash/stm32_hash.rs`: no call per chain,
what a digest reads and steps done while the engine hashes) is the faster
one, on the same device in one image (the third above): 128s keygen 409 ms
against the assembly's 468 ms (12.6% less; 228 cycles per digest against
260), and the same in signing. Its WOTS-key path is 1,138 B against 1,380 B
with the assembly (which kept the loop as its fallback). And it is safe
Rust, tested on the host against the engine model, where the assembly had
to be kept in step by hand.

`asm-wots.patch` is the reverse of the change that removed it: the `.S`
and its line in `sec/slh/build.rs`, the glue's hook and the `slh_rust_asm_wots`
cfg with the catalogue's asm column (`sec/src/slh_rust.rs`,
`slh_rust_cfg.rs`), the trait's `wots_chains16` with its call in `wots_leaf`
and its specification in the engine model (`EngineModel::with_asm`, with the
tests on it), the instances `ext-asm` and `smallft-asm` in the C tables and
the benchmark app, the switch in the workflow's device images and in
`core/tools/slh_rust_footprint.py`. From the repository root:

```sh
git apply rust/trezor-slh/experiments/asm-wots.patch
(cd rust/trezor-slh && cargo test --features stm32-hash --lib --test stm32_hash)
SLH_RUST_MULTI_SET=smallft,smallft-asm make -C core/embed/sec/slh/tests test_secure_bench_rust_multi
```

With it the platform's routine is asked first and the Rust routine runs
where it declines (a host build, or without the switch), so both are in the
image: to time the assembly against the routine, build `smallft` and
`smallft-asm` side by side as the third image did (the instance patches
above then need `--3way`, as any second patch). The assembly has no test of
its own in the tree: it was checked in Unicorn against the specification
that `make -C core/embed/sec/slh/tests hw_wots_unicorn` now checks the Rust
routine against (`hw_wots_unicorn.py`: `chains_spec`), with the same
calling convention but for the lengths (`ctx`, `order`, `tops`).

## The crate's `xxl` and `hot` features

Two cargo features of `trezor-slh` that only refused variants used. Both
were removed from the crate, its build script, the instance packages, the
firmware glue, `switches.sh`, the footprint tool and the workflow; each is
kept as a patch that puts it back on the tree of the commit that added the
patch. With both off the code was already what it is now: the supported
images (the default, the C-only, the production-shaped small one, the stock
one and `ext`) are byte for byte the same before and after the removal.

### `xxl`: the core per backend

`xxl` (the C side's name: fast-xxl, `SLH_RUST_XXL=1`; in the crate the cfg
`not(slh_dyn)`, in the glue `slh_rust_xxl`) compiled the core generic over
the backend and the platform, one monomorphized copy per backend, instead
of one copy behind `&dyn Backend` and `&dyn Platform`. It was the `xxl`
instance's configuration: the largest build (76,885 B, of which 16,392 B
are the per-backend copies of the core in the glue) with no speed gain
(569 / 7,760 / 10.4 ms against `ext`'s 573 / 7,872 / 10.3; the tables
above). The shared core is the only shape now.

What the removal kept: every `slh_dyn` arm, without its cfg (the macros
`plat_ty!`, `backend_ty!`, `fixed_backend!`, `api!`, `leaves!`,
`slot_backend!` have one arm each; the glue's `with_backend!` and
`backend_arg!` likewise). The session types (`SignSession<'a, B>`,
`KeygenSession<'a, B>`) and the core's functions are still generic over
`B: Backend + ?Sized`; every build instantiates them with `dyn Backend`
only. Making them non-generic would be a separate change, and would make
this patch stale.

`xxl-feature.patch` puts back: the feature and `SLH_RUST_XXL` (`Cargo.toml`,
`build.rs`: the cfg `slh_dyn`, also `DEP_<links>_SLH_DYN` for the glue; the
instance packages' and size-probe's copies), the generic arms of those
macros and of `SignSession::new` / `KeygenSession::new`, keygen's `Never`
platform, `config::XXL` and the `compile_error!` for `xxl` with `small`
(`src/lib.rs`, `core.rs`, `steps.rs`, `hash/mod.rs`, `config.rs`); in the
glue the cfg `slh_rust_xxl` (`sec/src/slh_rust_cfg.rs`) and the per-backend
session enums of `mod xxl` with the concrete arm of `with_backend!`
(`sec/src/slh_rust.rs`; SHAKE and Starknet L1's BLAKE2s are left out of an
`xxl` glue, as before); the `switches.sh` configurations `defaults-xxl`,
`xxl`, `xxl-per-step`, `xxl-whole`, `extern-xxl`, `all-on-xxl` and
`ci-xxl`; the footprint tool's switch `xxl` and build `build-xxl`; the
workflow's clippy entry `'stm32-hash,xxl'`. From the repository root:

```sh
git apply rust/trezor-slh/experiments/xxl-feature.patch
(cd rust/trezor-slh && ONLY=ci-xxl ./switches.sh test)
SLH_DEFINES_SECURE="SLH_RUST_XXL=1 SLH_RUST_VARIANT=none" \
  make -C core/embed/sec/slh/tests test_secure_bench_rust
```

(`SLH_RUST_VARIANT=none`, or `SLH_RUST_SMALL=0`: with `defines` the default
variant, `smallft`, is a small build, and `xxl` with `small` stops the
build.) Both commands were run with the patch on the commit that added it:
`ci-xxl` passes, and the dispatcher's known answers and official vectors
pass on the per-backend sessions.

### `hot`: speed attributes in a crate built for size

`hot` (`SLH_RUST_HOT=1` with `defines`; the cfg `slh_hot`) was for a crate
built at opt-level z: `#[optimize(speed)]` (nightly's `optimize_attribute`)
on the hash compressions, the backends' `thash` and chain slots and the
core's chain, leaf and node loops. That was the `hotz` configuration:
31,769 B and 504 / 7,103 / 10.3 ms, slower than the default of then
(`smallft-asm`, 468 / 6,682 / 11.0) without the WOTS chains in assembly,
and with them (`hotz-asm-cut`, 458 / 6,555 / 10.3) about 2% faster for
about 0.7 KB more: not worth a second variant. The default is now `smallft`
with the WOTS key in one Rust routine (409 / 5,962 / 10.6); `hotz` has not
been measured with it.

What the removal kept: the functions, as they are (only attribute lines
went), and the crate's one other use of the optimize attribute, which is
why the default is fast: the HASH backend's WOTS-key routine
(`Stm32Hash::wots_chains_run`, `#[cfg_attr(target_os = "none",
optimize(speed))]` in `src/hash/stm32_hash.rs`) and the crate-root gate
for it, `#![cfg_attr(all(slh_stm32_hash, target_os = "none"),
feature(optimize_attribute))]`. A host build, and a firmware build without
the HASH backend, use no nightly feature of the crate.

`hot-feature.patch` puts back: the feature and `SLH_RUST_HOT` (`Cargo.toml`,
`build.rs`: the cfg `slh_hot`; the instance packages' copies), `slh_hot` in
the crate-root gate, and the 26 lines `#[cfg_attr(slh_hot,
optimize(speed))]` in nine files (`src/core.rs`: `prf`, `tree_node`,
`chain`, `chain_generic`, `wots_leaf_generic`; `hash/sha256.rs`: the three
`compress`; `hash/sha2.rs`: `thash`, `chain`, `wots_leaf`, `fors_leaf`,
`block_hash`; `hash/stm32_hash.rs`: `digest`, `chain_n`, `fors_leaf_n`,
`h_n`, `hash_long`, `thash`; `hash/keccak.rs`: the two `f1600`;
`hash/keccak_backends.rs`: `thash`, `prf_next`; `hash/blake2.rs`: the
compressions; `hash/b2.rs` and `hash/slh_blake2s.rs`: `thash`); the
`switches.sh` configurations `hot` and `hot-extern`, and `hot` in
`hw-unroll-small-extern` (under its old name, `hw-unroll-small-extern-hot`);
`SLH_RUST_HOT=1` in size-probe's fast configuration; the footprint tool's
switch `hot`; the workflow's clippy entry `'stm32-hash,extern-host,hot'`.
The firmware glue and xtask have no site: the opt-levels come from
`SLH_RUST_OPT` and `SLH_RUST_PKG_OPTS`. From the repository root (nightly:
the repository's toolchain):

```sh
git apply rust/trezor-slh/experiments/hot-feature.patch
(cd rust/trezor-slh && ONLY=hot ./switches.sh test)
```

Run with the patch on the commit that added it: `hot`, `hot-extern` and
`hw-unroll-small-extern-hot` pass.

### Both, and the instances

Each patch is made against the tree without the other feature, and both
change the workflow's clippy line: the second does not apply after the
first as it is. Apply the first to the index too and the second three-way;
the one conflict is that line of `.github/workflows/core-slh-bench.yml`,
which takes both entries (`'stm32-hash,xxl' 'stm32-hash,extern-host,hot'`):

```sh
git apply --index rust/trezor-slh/experiments/hot-feature.patch
git apply --3way rust/trezor-slh/experiments/xxl-feature.patch
```

Or revert the two commits that removed them, the later one first
(`git log --oneline --grep 'retire the .* feature' -- rust/trezor-slh/Cargo.toml`).

Then the instance (`xxl`, or `hotz` / `hotz-cut`) as in
[Re-enabling an instance](#re-enabling-an-instance).
