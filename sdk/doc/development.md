# Developing the SDK

How to work on the app SDK inside the `trezor-firmware` repository. The
crates' READMEs are for their users on crates.io; this file covers what only
applies here.

## Layout

| Path | Contents |
| ---- | -------- |
| `sdk/crates/trezor-app-sdk` | The `no_std` library apps link against; Core's side of the API (`core/embed/api`) shares its `traits` module |
| `sdk/crates/trezor-app-build` | The helpers apps call from `build.rs` |
| `sdk/crates/trezor-app-tool` | The tool that builds, checks and tests apps |
| `sdk/apps` | Trezor's own apps, one Cargo and uv workspace, see [its README](../apps/README.md) |

Each crate is its own Cargo project with its own `Cargo.lock` and
`supply-chain/` (cargo-vet); they are not one workspace.

## Running the Tool

In the repository, the tool runs from source instead of an installed binary:

```sh
cd sdk/apps && cargo app-tool <command> [options]   # alias in sdk/apps/.cargo/config.toml
xtask apps <command> [options]                      # from anywhere, the same
```

`xtask apps` forwards `--help` to the tool. To run the apps against firmware,
build an emulator with app loading and debuglink first:

```sh
xtask build firmware --emulator -m T3W1 -p test --apps true
```

## The App ABI

An app and the firmware are built apart, so the `UiV1` vtable and the types it
carries are frozen once an app ships against them. Their layout is recorded in
`sdk/crates/trezor-app-sdk/abi/ui_v1.json`, and a unit test fails when the
code no longer matches it:

- `layout`: each pinned type, its fields and their types, nested all the way
  down (`UiV1Vtable`, `TrezorUiEnumV1`, `TrezorUiResultV1`, `ProgressV1`).
- `discriminants`: the number of every variant.
- `words`: the size of the types that keep a `Reserved` variant.

```sh
make sdk_abi_check   # compare the code with the recorded ABI
make sdk_abi         # record the code's ABI into the file
```

A failing check means the ABI changed. If that is intended and nothing has
shipped with the old layout, record it and let review accept the diff of the
file. Once it has shipped, make the change a new version instead: a new type
such as `TrezorUiEnumV2`, taken by a new method such as `ui_call_v2`, next to
the old ones. A new variant that fits the `Reserved` room is not a new
version, but still a reviewed diff. `make gen` leaves the file alone on
purpose, so the ABI only changes when someone records it.

## Documentation

The rendered API documentation is what docs.rs shows. Build it as CI does:

```sh
cd sdk/crates/trezor-app-sdk && cargo doc --no-deps --all-features --open
```

`[package.metadata.docs.rs]` builds with all features, so the docs include
`debug` (`Error::Context`) and `test` (the mock). Modules that are public
only for Core or for macros (`traits`, `structs`, `app_runtime`,
`__private`) are `#[doc(hidden)]`; the app-facing API is re-exported at the
crate root.

## Changelogs and Releases

Each crate keeps a `CHANGELOG.md`, written from fragments in its
`.changelog.d/` like the rest of the repository, see
[the changelog docs](../../docs/misc/changelog.md#rust-crates). A change to a
crate that its users notice gets a fragment; `incompatible` and `removed`
mark breaking changes and require a major release.

To release a crate:

1. Set its `version` in `Cargo.toml`, and refresh the lockfiles that refer
   to it (`sdk/apps`, `core/embed`).
2. `tools/changelog.py generate sdk/crates/<crate> <version>`, which refuses
   a version that is smaller than the fragments require.
3. Publish with `cargo publish`.

## CI

`.github/workflows/sdk.yml` runs on every pull request that touches `sdk/`:

| Job | Checks |
| --- | ------ |
| Lint | `fmt`, `clippy` and `doc` of the crates, `fmt` and `clippy` of the apps |
| Docs build | The docs of all crates, as docs.rs builds them; uploaded as `sdk-docs-html` |
| Unit tests | The crates' tests, the apps' unit tests and builds |
| Dependency check | `cargo audit` and `cargo vet` |
| Package check | The crates package and build as published on crates.io; `trezor-app-sdk` fails until the `vendor/stabby` changes are on crates.io |
| Device tests | The apps' device tests on the T3W1 emulator |
