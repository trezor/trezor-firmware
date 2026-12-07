# trezor-app-tool

Builds, checks and tests Trezor apps written with
[`trezor-app-sdk`](https://crates.io/crates/trezor-app-sdk). It runs Cargo
with the target, features and profile an app needs, and turns the app's ELF
into the image Trezor Core loads.

> ⚠️ **Work in progress.** Commands and options can change in any release
> until 1.0, and no released Trezor firmware loads apps yet.

## Installation

```sh
cargo install trezor-app-tool
```

This installs the `trezor-app-tool` binary. Run it from the app's directory,
or from a Cargo workspace that holds several apps.

## Requirements

- The app's toolchain: nightly Rust with the `rust-src` component and the
  `thumbv8m.main-none-eabihf` target, see the `trezor-app-sdk` README.
- For `size`: [`cargo-binutils`](https://crates.io/crates/cargo-binutils)
  and the `llvm-tools` component.
- For `device-test`: [`uv`](https://docs.astral.sh/uv/), and the app set up
  as a Python project that depends on `trezor` (the Python client) and
  `pytest`, with a `tests/conftest.py` that takes the `--app` and `--lang`
  options. The [example apps](https://github.com/trezor/trezor-firmware/tree/main/sdk/apps)
  show the setup.
- For `fmt`: `ruff`, `flake8` and `pyright`, for the Python tests.

## Usage

```sh
trezor-app-tool <command> [options]
```

| Command | Purpose |
| ------- | ------- |
| `build` | Build the app and write its image, proof and root packet into the artifacts directory |
| `check` | Type-check the app |
| `clippy` | Run Clippy on the app |
| `size` | Show the size of the app's sections; build first |
| `test` | Run the app's unit tests on the host |
| `device-test` | Build the app and run its Python device tests against a running emulator |
| `fmt` | Format the Rust sources, translations and Python tests; `--check` only reports |
| `clean` | Remove the build artifacts |

`trezor-app-tool --help` lists every command, and `trezor-app-tool <command>
--help` its options. The common ones:

| Option | Meaning |
| ------ | ------- |
| `-p`, `--package <PACKAGE>` | The app to work on; repeat it for several. Without it, every app in the workspace |
| `--arch <ARCH>` | The device architecture, by default `armv8m`; one build runs on every model |
| `-e`, `--emulator` | Build for the emulator on the host |
| `-d`, `--debug` | Use the `debug-fw` profile and the `debug` feature |
| `--lang <LANG>` | The language the app is built for, by default `en` |
| `--log-level <LEVEL>` | `error`, `warn`, `info` (default) or `debug` |
| `--production` | Build without development keys |

## Build

```sh
trezor-app-tool build      # for the device
trezor-app-tool build -e   # for the emulator
```

A build enables the app's features for the language and log level
(`lang_en`, `log_level_info`, ...), plus `emulator`, `debug` and `dev_keys`
as selected, so the app's `Cargo.toml` defines them all. It uses the
`release-fw` profile, or `debug-fw` with `--debug`.

Next to the app's image, the build writes the app's Merkle proof and a root
packet signed with development keys, which only development firmware
accepts. `--production` does not change the signing yet.

## Tests

```sh
trezor-app-tool test             # unit tests on the host
trezor-app-tool device-test -e   # device tests against a running emulator
```

`test` runs `cargo test` with the `test` feature, which swaps Core for
`trezor-app-sdk`'s mock.

`device-test` builds the app, generates the Python classes of its protobuf
messages into `tests/generated/`, and runs `pytest` with the built app. It does
not start the emulator: start one with app support first. `-t <TEST>` selects
a test, `--ui test` checks screenshots against the app's fixtures and
`--ui record` records them.

## License

GPL-3.0-only.

## Links

- [Changelog](https://github.com/trezor/trezor-firmware/blob/main/sdk/crates/trezor-app-tool/CHANGELOG.md)
- [Source code](https://github.com/trezor/trezor-firmware/tree/main/sdk/crates/trezor-app-tool)
- [`trezor-app-sdk`](https://crates.io/crates/trezor-app-sdk) and
  [`trezor-app-build`](https://crates.io/crates/trezor-app-build)
