# Refused configurations of the Rust SLH signer

Build variants of `trezor-slh` that were measured on the device (T3W1) and
refused. They are kept here so that one can be rebuilt and measured again,
but they are in no catalogue, table, image or CI job of the main tree.

- `instances/<package>/`: the package, as those of `../instances`: the
  crate's sources with its own features (and its own opt-level, which the
  build passes in `SLH_RUST_PKG_OPTS`).
- `<package>.patch`: the lines that put the package back into the
  multi-variant benchmark image (see [Re-enabling](#re-enabling-an-instance)).
- [`xxl-feature.md`](xxl-feature.md), [`hot-feature.md`](hot-feature.md): the
  crate's `xxl` and `hot` features, refused as well but not removed yet: what
  their removal has to touch.

## What was refused, and why

Flash is the signer and its primitives without the glue, in an image with
four schemes (128s, SHRINCS, Bonsai, EIP-8141). Times are SLH-DSA-SHA2-128s
on the HASH peripheral, in ms: `keygen` / `sign-cached-redundant-progress` /
`verify`. The default variant is `smallft-asm` at opt-level z.

| instance | package, opt-level | configuration | flash | times | why refused |
|---|---|---|--:|---|---|
| `lean` | `lean`, 3 | the crate's own primitives, `hw-unroll` | 60,863 B | 573 / 7,832 / 10.4 | bigger and slower than `ext-asm`; EIP-8141 2× slower (its own Keccak) |
| `o2` | `o2`, 2 | the image's SHA-256 and Keccak (`extern-*`), `hw-unroll` | 51,405 B | 571 / 7,841 / 10.3 | no faster than `lean` or `ext`, 20 KB over `smallft-asm` |
| `xxl` | `xxl`, 3 | the core per backend (feature `xxl`), `hw-unroll` | 76,885 B, of which 16,392 B are the per-backend copies of the core in the glue | 569 / 7,760 / 10.4 | the largest, no speed gain |
| `hotz` | `hotz`, z | as `ext` built for size, the hot paths at speed (`hot`) | 31,769 B | 504 / 7,103 / 10.3 | without the assembly slower than the default; with it (measured as `hotz-asm-cut`) about 2% faster than the default (458 / 6,555 / 10.3 against 468 / 6,682 / 11.0) for about 0.7 KB more: not worth a second variant |
| `smallft-asm-cut` | `smallft-cut`, z | as `smallft-asm`, with `trim` and `extern-hmac`, 128s and SHRINCS only | not measured | 467 / 6,682 / 10.7 | the "cuts" these packages were made for were reverted: they are now the code of `smallft`, `ext` and `hotz` with two switches set (`trim`, `extern-hmac`), and the names mislead |
| `ext-asm-cut` | `ext-cut`, 3 | as `ext-asm`, likewise | not measured | 458 / 6,484 / 10.0 | as above |
| `hotz-asm-cut` | `hotz-cut`, z | as `hotz` with the WOTS chains in assembly, likewise | not measured | 458 / 6,555 / 10.3 | as above |

The times of the three `-cut` instances are from a second image (below),
where the default measured 468 / 6,682 / 11.0 and `ext-asm` 458 / 6,466 /
10.0; the others are from the first.

What stays in the main tree, for comparison:

| signer | flash | times |
|---|--:|---|
| C fast | 30,415 B | 468 / 6,662 / 7.6 |
| C small | 27,228 B | 505 / 8,221 / 8.8 |
| Rust `ext-asm` | 54,975 B | 457 / 6,465 / 10.9 |
| Rust `smallft-asm` (the default) | 31,749 B | 467 / 6,663 / 10.8 |

The crate's switches stay (`extern-*`, `hw-unroll`, `hw-fors-tree`, `trim`,
`defines` ...): what is refused is these combinations of them, and the two
features only refused variants use, `xxl` ([`xxl-feature.md`](xxl-feature.md))
and `hot` ([`hot-feature.md`](hot-feature.md)).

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
ZIP 274, EIP-8141) on every instance.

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

Bonsai on BLAKE2 and EIP-8141 on Keccak-256 (both in software):
`sign-cached` and `sign-cached-redundant-progress`:

| signer | Bonsai | Bonsai, redundant | EIP-8141 | EIP-8141, redundant |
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

`lean` and `xxl` run EIP-8141 on the crate's own Keccak-f[1600]; the others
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

## Building a package on its own

Each package builds from here with the features it declares (the repository's
nightly toolchain, `nix-shell`: `hot` needs it):

```sh
cd rust/trezor-slh/experiments/instances/lean && cargo check
```

None of them needs the firmware to compile. `o2`, `hotz` and the three
`-cut` packages only declare the image's primitives (`../ffi`), so anything that
links them needs those functions: the firmware image, or the host glue test
below, which builds them from trezor-crypto.

## Re-enabling an instance

Move the package back and apply its patch, from the repository root:

```sh
P=lean  # or o2, xxl, hotz, smallft-cut, ext-cut, hotz-cut
git mv rust/trezor-slh/experiments/instances/$P rust/trezor-slh/instances/$P
git apply rust/trezor-slh/experiments/$P.patch
```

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
SLH_RUST_MULTI_SET=ext-asm,lean make -C core/embed/sec/slh/tests test_secure_bench_rust_multi
cd core/embed && SLH_RUST_MULTI=1 SLH_RUST_MULTI_SET=ext-asm,lean \
  SLH_RUST_PKG_OPTS="trezor-slh-ext=3 trezor-slh-lean=3" \
  SLH_DEFINES_SECURE="SLH_MAX_N=20 SLH_MAX_D=7 SLH_MAX_K=18 SLH_MAX_TREE_H=20 SLH_MAX_WOTS_LEN=53 SLH_HAVE_EIP8141=1 SLH_HAVE_BONSAI=1 SLH_HASH_KECCAK=1 SLH_COUNT_REFUSALS=1 SLH_SMALL=0" \
  cargo xtask build firmware -m T3W1 --benchmark --bootloader-devel -p test
```

Each patch is made against the tree without any refused instance, and the
tables are positional: the catalogue index is the instance's table
(`SLH_RUST_VT_<n>`) and the place of its three names in C and Python. A
second patch therefore does not apply on top of the first: use
`git apply --3way` and resolve, or add its lines by hand after the first's
(the next index, the next three names, the counts one higher). To bring
them all back at once, revert the commits that moved them here
(`git log --oneline -- rust/trezor-slh/experiments/instances`).

`xxl` also needs the crate's `xxl` feature, and `hotz` and `hotz-cut` its
`hot` feature: once one is removed ([`xxl-feature.md`](xxl-feature.md),
[`hot-feature.md`](hot-feature.md)), apply `xxl-feature.patch` or
`hot-feature.patch` first.
