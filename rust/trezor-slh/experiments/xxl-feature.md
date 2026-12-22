# The crate's `xxl` feature: what its removal has to touch

`xxl` (the C side's name: fast-xxl, `SLH_RUST_XXL=1`) compiles the core
generic over the backend and the platform, one monomorphized copy per
backend, instead of one copy behind `&dyn Backend` and `&dyn Platform`. It
is refused for the same reason as the `xxl` instance ([README](README.md)):
the largest build (76,885 B, 16,392 B of them the per-backend copies of the
core in the glue) with no speed gain (569 / 7,760 / 10.4 ms against `ext`'s
573 / 7,872 / 10.3).

The feature is still in the tree: only the `xxl` instance package moved here.
This is the list for the commit that removes it. In the crate the feature is
the cfg `slh_dyn` (set in every build but `xxl`); in the firmware glue the
cfg `slh_rust_xxl`. Removing it means: `slh_dyn` is always true, so every
`#[cfg(slh_dyn)]` item stays without its attribute and every
`#[cfg(not(slh_dyn))]` item goes; the same for `slh_rust_xxl` the other way
round.

Line numbers are those of the tree when this file was last changed; find the
sites again with

```sh
git grep -n -E 'xxl|XXL|slh_dyn' -- rust/trezor-slh core/embed/sec core/tools \
  .github/workflows/core-slh-bench.yml ':!rust/trezor-slh/experiments'
```

## The crate (`rust/trezor-slh`)

| site | what it does | on removal |
|---|---|---|
| `Cargo.toml:32-40` | the comment on the three configurations and the feature `xxl = []` | two configurations (fast, `small`); drop the feature |
| `Cargo.toml:45` | comment: `SLH_RUST_XXL` applies without `defines` | drop the name |
| `build.rs:11-12` | comment: `SLH_RUST_XXL=1` is `xxl` | drop |
| `build.rs:24-25` | `let xxl = f("xxl") \|\| define("SLH_RUST_XXL") == "1"`, and the note that `xxl` with `small` stops the build | drop |
| `build.rs:134-135` | the cfg `slh_dyn = !xxl`, also passed to dependents as `DEP_<links>_SLH_DYN` | drop the entry (and with it the metadata) |
| `src/lib.rs:10-23` | crate docs: "Three configurations", the `xxl` bullet, "`xxl` and `small` exclude each other", `SLH_RUST_XXL=1` | two configurations |
| `src/lib.rs:45-46` | `compile_error!` for `xxl` with `small` | drop |
| `src/lib.rs:48-82` | `plat_ty!`, `backend_ty!`, `fixed_backend!`: each in two arms, `impl Trait + ?Sized` / `&$b` for `xxl`, `dyn Trait` / `&$b as &dyn Backend` otherwise | keep the `slh_dyn` arms |
| `src/lib.rs:227-270` | `api!`: the public functions generic over `B` and `P` (`xxl`) or taking `&dyn Backend`, `&mut dyn Platform` | keep the `slh_dyn` arm |
| `src/core.rs:30-43` | `leaf_fn!`: the leaf callback as `&mut dyn FnMut` (one copy of `tree_build`) or as it is (`xxl`) | keep the `slh_dyn` arm |
| `src/core.rs:1111-1114` | keygen's `NoPlatform` as `&mut dyn Platform` or concrete | keep the `slh_dyn` line |
| `src/steps.rs:244-260` | `SignSession::new`: generic over `B` (`xxl`) or for `dyn Backend` | keep the `slh_dyn` impl |
| `src/steps.rs:1740-1755` | `KeygenSession::new`, likewise | keep the `slh_dyn` impl |
| `src/config.rs:8` | the switch table's `xxl` row | drop |
| `src/config.rs:42` | docs: `SLH_RUST_XXL` selects `xxl` | drop the name |
| `src/config.rs:56-57` | `pub const XXL: bool = !cfg!(slh_dyn)` (no user in the repository) | drop |
| `switches.sh:18-21, 43, 58, 61` | the configurations `defaults-xxl`, `xxl`, `xxl-per-step`, `xxl-whole`, `extern-xxl`, `all-on-xxl`, `ci-xxl` | drop the seven lines |
| `size-probe/Cargo.toml:17` | `xxl = ["trezor-slh/xxl"]` | drop |
| `instances/{ext,smallft}/Cargo.toml:19-27, 32` | each package's copy of the crate's feature table: the comment, `xxl = []`, `SLH_RUST_XXL` | as `Cargo.toml` |

The session types (`SignSession<'a, B>`, `KeygenSession<'a, B>`) and the
core's functions stay generic over `B: Backend + ?Sized`: the fast and small
builds instantiate them with `dyn Backend` only. Making them non-generic is a
separate change.

## The firmware glue and its build (`core/embed/sec`)

| site | what it does | on removal |
|---|---|---|
| `src/slh_rust_cfg.rs:11-14` | `slh_rust_cfgs`: the cfg `slh_rust_xxl` from `DEP_TREZOR_SLH_SLH_DYN == "0"` | drop the entry |
| `src/slh_rust_cfg.rs:144-147` | `slh_rust_generate`: the same per instance, from `DEP_<links>_SLH_DYN`, substituted into the glue template | drop the entry |
| `src/slh_rust.rs:16` | docs: "fast, small or fast-xxl (SLH_SMALL, SLH_RUST_XXL)" | fast or small |
| `src/slh_rust.rs:437-470` | `with_backend!`: runs an expression with the variant's concrete backend, so that an `xxl` build calls its monomorphized core (used at `:668`, `:745`, `:799`, `:838`) | stays as it is (the comment loses `xxl`); it can become a function returning `Option<&dyn Backend>` |
| `src/slh_rust.rs:472-489` | `sign_ty!`, `keygen_ty!`: the session type per backend (`xxl`) or `SignSession<'static, dyn Backend>` / `KeygenSession<'static, dyn Backend>` | keep the `not(slh_rust_xxl)` arms, or write the two types out at their uses (`:494-502`, `:508-516`) |
| `Cargo.toml:19` | comment: "fast / small / fast-xxl" | fast / small |
| `slh/tests/Makefile:231, 235` | comments: `SLH_RUST_XXL=1` picks fast-xxl in the host glue | drop the name |

With every session type the same, the `Sess` and `Kg` enums
(`src/slh_rust.rs:491-517`) no longer need a variant per backend; folding
them is optional and not part of the removal.

## Tools and CI

| site | what it does | on removal |
|---|---|---|
| `core/tools/slh_rust_footprint.py:86` | the switch `"xxl": "SLH_RUST_XXL=1 SLH_SMALL=0"` of the footprint matrix | drop |
| `core/tools/slh_rust_footprint.py:144` | the build `("build-xxl", "SLH_SMALL=0 SLH_RUST_XXL=1")`, at four opt-levels | drop |
| `.github/workflows/core-slh-bench.yml:136` | the `rust_host` job's clippy list: `'stm32-hash,xxl'` | drop the entry |

The job's switch list (`defaults defaults-small all-on all-on-small all-off
all-off-small ci ci-small`, `:142`) has no `xxl` configuration.

## Here (`rust/trezor-slh/experiments`)

- `instances/xxl/Cargo.toml` enables the feature (its `default`), and all seven
  packages carry the copy of the feature table (`xxl = []`). They can stay
  as they are: without the crate's feature, `xxl` builds as `lean`.
- `README.md` ends with the note that `xxl.patch` needs `xxl-feature.patch`
  first, once the feature is gone.

## Keeping the removed code

As `experiments/xxl-feature.patch`, in the commit that removes the feature:
the reverse of that commit's changes to the files above, so that applying it
puts the feature back.

```sh
# with the removal done in the working tree, before committing it:
git diff -R -- rust/trezor-slh core/embed/sec core/tools/slh_rust_footprint.py \
  .github/workflows/core-slh-bench.yml ':!rust/trezor-slh/experiments' \
  > /tmp/xxl-feature.patch
mv /tmp/xxl-feature.patch rust/trezor-slh/experiments/xxl-feature.patch
# commit both, then check:
git apply --check rust/trezor-slh/experiments/xxl-feature.patch
```

Check it as the instance patches were checked: apply it, then `xxl.patch`
(after `git mv` of the package, see the README), run
`./switches.sh test` with `ONLY=ci-xxl` and
`make -C core/embed/sec/slh/tests test_secure_bench_rust_multi`, and undo.
