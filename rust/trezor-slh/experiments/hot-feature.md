# The crate's `hot` feature: what its removal has to touch

`hot` (`SLH_RUST_HOT=1` with `defines`) is for a crate built for size
(opt-level z): it compiles the hash compressions, the backends' thash and
chain slots and the core's chain, leaf and node loops for speed
(`#[optimize(speed)]`, nightly's `optimize_attribute`). That is the `hotz`
configuration, refused ([README](README.md)): without the assembly it is
slower than the default (504 / 7,103 / 10.3 ms against 468 / 6,682 / 11.0),
and with it about 2% faster for about 0.7 KB more.

The feature is still in the tree: only the `hotz` package moved here. Its
users are the refused packages `hotz` and `hotz-cut`, and the `fast-hotz`
image of the workflow's `device_bench` job, which is being replaced by the
default variant in another change. This is the list for the commit that
removes it. In the crate the feature is the cfg `slh_hot`; nothing outside
the crate reads it. Removing it means deleting the attribute lines: the
functions they mark stay as they are. `hot` is also the crate's only use of
a nightly feature: without it the crate builds on stable (checked with
`cargo check` on 1.96, the default features; with `--features hot` stable
stops at `#![feature]`).

Line numbers are those of the tree when this file was last changed; find the
sites again with

```sh
git grep -n -E 'slh_hot|SLH_RUST_HOT|optimize_attribute|\bhot\b|hotz' -- \
  rust/trezor-slh core/embed/sec core/tools .github/workflows/core-slh-bench.yml \
  ':!rust/trezor-slh/experiments'
```

## The crate (`rust/trezor-slh`)

| site | what it does | on removal |
|---|---|---|
| `Cargo.toml:53-56` | the comment and the feature `hot = []` | drop |
| `build.rs:51-52` | comment: hot paths at speed, the feature or `SLH_RUST_HOT=1` | drop |
| `build.rs:54` | `let hot = f("hot") \|\| (from_defines && SLH_RUST_HOT != "0")` | drop |
| `build.rs:191` | the cfg `slh_hot`, also passed to dependents as `DEP_<links>_SLH_HOT` (no reader) | drop the entry |
| `src/lib.rs:41` | `#![cfg_attr(slh_hot, feature(optimize_attribute))]` | drop |
| `src/core.rs:46, 102, 350, 365, 405, 956` | `#[cfg_attr(slh_hot, optimize(speed))]` on `prf`, `tree_node`, `chain`, `chain_generic`, `wots_leaf_generic` and `fors_leaf_from_secret` | drop the attribute lines |
| `src/hash/sha256.rs:76, 131, 167` | the same on the three `compress` variants | drop |
| `src/hash/sha2.rs:69, 103, 109, 123, 155` | on the SHA-2 backend's `thash`, `chain`, `wots_leaf`, `fors_leaf`, `block_hash` | drop |
| `src/hash/stm32_hash.rs:277, 294, 306, 325, 345, 366, 507` | on the HASH backend's `digest`, `chain_n`, `prf_chain_n`, `fors_leaf_n`, `h_n`, `hash_long`, `thash` | drop |
| `src/hash/keccak.rs:48, 55` | on the two `f1600` variants | drop |
| `src/hash/keccak_backends.rs:44, 74` | on the Keccak backends' `thash` and `prf_next` | drop |
| `src/hash/blake2.rs:49` | on the BLAKE2 compressions (the macro's `$compress`) | drop |
| `src/hash/b2.rs:45` | on the BLAKE2 backend's `thash` | drop |
| `switches.sh:44-45` | the configurations `hot` and `hot-extern` | drop the two lines |
| `switches.sh:47` | `hw-unroll-small-extern-hot`: the only configuration with `hw-unroll`, `small` and `extern-host` together | keep it without `hot` (and rename it) |
| `instances/{ext,smallft}/Cargo.toml:40-43` | each package's copy of the crate's feature table: the comment and `hot = []` | as `Cargo.toml` |

That is 27 attribute lines in eight files.

## Tools and CI

| site | what it does | on removal |
|---|---|---|
| `core/tools/slh_rust_footprint.py:83` | the switch `"hot": "SLH_RUST_HOT=1"` of the footprint matrix | drop |
| `.github/workflows/core-slh-bench.yml:136` | the `rust_host` job's clippy list: `'stm32-hash,extern-host,hot'` | `'stm32-hash,extern-host'` |
| `.github/workflows/core-slh-bench.yml:416-418, 429, 435, 475-476, 577` | the `device_bench` job's `fast-hotz` image (`SLH_RUST_HOT=1 … RUST_OPT=z`) and its special cases in the timing and the summary | whatever the other change leaves of it |

The firmware glue (`core/embed/sec/src/slh_rust*.rs`) and xtask have no
site: the opt-levels come from `SLH_RUST_OPT` and `SLH_RUST_PKG_OPTS`,
whatever the features.

## Here (`rust/trezor-slh/experiments`)

- `instances/hotz/Cargo.toml` and `instances/hotz-cut/Cargo.toml` enable the
  feature (their `default`), and all seven packages carry the copy of the
  feature table (`hot = []`). They can stay as they are: without the crate's
  feature, `hotz` builds as `ext` at opt-level z.
- `README.md` ends with the note that `hotz.patch` and `hotz-cut.patch` need
  `hot-feature.patch` first, once the feature is gone.

## Keeping the removed code

As `experiments/hot-feature.patch`, in the commit that removes the feature:
the reverse of that commit's changes to the files above, so that applying it
puts the feature back.

```sh
# with the removal done in the working tree, before committing it:
git diff -R -- rust/trezor-slh core/tools/slh_rust_footprint.py \
  .github/workflows/core-slh-bench.yml ':!rust/trezor-slh/experiments' \
  > /tmp/hot-feature.patch
mv /tmp/hot-feature.patch rust/trezor-slh/experiments/hot-feature.patch
# commit both, then check:
git apply --check rust/trezor-slh/experiments/hot-feature.patch
```

Check it as the instance patches were checked: apply it, then `hotz.patch`
(after `git mv` of the package, see the README), run `./switches.sh test`
with `ONLY=hot` (nightly) and
`SLH_RUST_MULTI_SET=ext-asm,hotz make -C core/embed/sec/slh/tests test_secure_bench_rust_multi`,
and undo.
