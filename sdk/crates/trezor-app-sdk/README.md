# trezor-app-sdk

The `no_std` Rust library for writing Trezor apps: programs that Trezor Core
loads from the device's storage and runs in a task of their own. Core holds
the seed, draws the screens and talks to the host; an app asks for these
through this crate.

> ⚠️ **Work in progress.** The API can change in any release until 1.0, and
> no released Trezor firmware loads apps yet.

The API is documented on [docs.rs](https://docs.rs/trezor-app-sdk).

## Requirements

- A nightly Rust toolchain with the `rust-src` component and the
  `thumbv8m.main-none-eabihf` target:

  ```sh
  rustup toolchain install nightly --component rust-src --target thumbv8m.main-none-eabihf
  ```

- [`trezor-app-tool`](https://crates.io/crates/trezor-app-tool) to build,
  check and test the app.
- [`trezor-app-build`](https://crates.io/crates/trezor-app-build) in the
  app's `build.rs`.

## Getting Started

An app is a binary crate with three parts.

`rust-toolchain.toml` pins the nightly toolchain:

```toml
[toolchain]
channel = "nightly"
components = ["rust-src"]
targets = ["thumbv8m.main-none-eabihf"]
```

`Cargo.toml` declares the app (see [the manifest](#the-app-manifest)), the
features and the two profiles `trezor-app-tool` builds with:

```toml
cargo-features = ["panic-immediate-abort"]

[package]
name = "hello"
version = "0.1.0"
edition = "2024"

[package.metadata.trezor]
id = "hello.example.com"
name = "Hello"
vendor = "Example"
stack-size = 16384
heap-size = 32768
app-ring = 2
curves = ["secp256k1"]
paths = ["m/44'/1'/account'/change/address_index/**"]

[dependencies]
trezor-app-sdk = "0.9"

[dev-dependencies]
trezor-app-sdk = { version = "0.9", features = ["test"] }

[build-dependencies]
anyhow = "1"
trezor-app-build = "0.9"

# trezor-app-tool selects these
[features]
lang_en = []
log_level_error = ["trezor-app-sdk/log_level_error"]
log_level_warn = ["trezor-app-sdk/log_level_warn"]
log_level_info = ["trezor-app-sdk/log_level_info"]
log_level_debug = ["trezor-app-sdk/log_level_debug"]
emulator = []
debug = ["trezor-app-sdk/debug"]
test = ["trezor-app-sdk/test"]
dev_keys = []

[profile.debug-fw]
inherits = "dev"
split-debuginfo = "off"
debug = 2
strip = "none"
panic = "abort"

[profile.release-fw]
inherits = "release"
opt-level = "z"
lto = "fat"
codegen-units = 1
split-debuginfo = "off"
debug = 0
debug-assertions = false
overflow-checks = false
incremental = false
panic = "immediate-abort"
```

`build.rs` links the emulator build for the host:

```rust,ignore
fn main() -> anyhow::Result<()> {
    trezor_app_build::link()
}
```

`src/main.rs` holds the app's entry point. Core starts the app for a host
message meant for it; the app reads the message, answers it and returns.
This one sends every message back:

```rust,ignore
#![cfg_attr(not(test), no_std)]
#![cfg_attr(not(test), no_main)]

extern crate alloc;

use trezor_app_sdk::{Result, ResultExt, wire_receive, wire_send};

#[cfg(not(test))]
#[trezor_app_sdk::app]
fn app() -> Result<()> {
    let (id, data) = wire_receive().c()?;
    wire_send(id, data.as_ref())
}
```

Build it for the device, or for the emulator, and run its unit tests:

```sh
trezor-app-tool build
trezor-app-tool build -e
trezor-app-tool test
```

Unit tests, from `trezor-app-tool test` or a plain `cargo test`, run on the
host with the SDK's `test` feature, which mocks Core's services. It also
implements the entry point, so the app leaves its own out with
`#[cfg(not(test))]`.

The SDK's own tests need the feature too: `cargo test --features test`.

## The App Manifest

`trezor-app-tool` reads the app's identity and resources from
`[package.metadata.trezor]` in its `Cargo.toml` and writes them into the
app's image. The package's `version` is the app's version.

| Key | Required | Meaning |
| --- | -------- | ------- |
| `id` | yes | The app's unique identifier, a domain name, e.g. `hello.example.com` |
| `name` | yes | The app's name |
| `vendor` | yes | Who publishes the app |
| `stack-size` | yes | Stack size in bytes, at most 256 KiB |
| `heap-size` | yes | Heap size in bytes, at most 256 KiB |
| `ipc-buffer-size` | no | Size in bytes of the inbox for Core's replies and host messages, taken from the heap: a multiple of 8, from 256 B to 64 KiB. Defaults to 1 KiB, which covers Core's replies but not host messages, so an app that receives them sets it |
| `app-ring` | yes | `2` for an ordinary app. `0` and `1` are high-trust apps, which may use private keys and randomness (`trezor_app_sdk::high_trust`) |
| `curves` | yes | The curves the app derives keys on, e.g. `["secp256k1", "ed25519"]` |
| `paths` | yes | The derivation paths the app may use, as patterns such as `m/44'/1'/account'/change/address_index/**` |

## Compatibility

- **Devices:** Trezor Safe 5 and Trezor Safe 7, and their emulators.
- **Firmware:** an app talks to Core through version 1 of the app API. Apps
  and firmware built against the same version work together.
- **Rust:** a recent nightly toolchain. The entry point is built on the
  unstable `extern_item_impls` feature.

## License

GPL-3.0-only.

## Links

- [API documentation](https://docs.rs/trezor-app-sdk)
- [Changelog](https://github.com/trezor/trezor-firmware/blob/main/sdk/crates/trezor-app-sdk/CHANGELOG.md)
- [Source code](https://github.com/trezor/trezor-firmware/tree/main/sdk/crates/trezor-app-sdk)
- [`trezor-app-tool`](https://crates.io/crates/trezor-app-tool) and
  [`trezor-app-build`](https://crates.io/crates/trezor-app-build)
- Example apps: [`sdk/apps`](https://github.com/trezor/trezor-firmware/tree/main/sdk/apps)
