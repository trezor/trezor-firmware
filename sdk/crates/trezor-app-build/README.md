# trezor-app-build

Build-script helpers for Trezor apps written with
[`trezor-app-sdk`](https://crates.io/crates/trezor-app-sdk). An app calls them
from its `build.rs`.

> ⚠️ **Work in progress.** The API can change in any release until 1.0.

## Usage

```toml
[build-dependencies]
anyhow = "1"
trezor-app-build = "0.9"
```

```rust,ignore
fn main() -> anyhow::Result<()> {
    trezor_app_build::build_protobufs()?;
    trezor_app_build::build_translations()?;
    trezor_app_build::link()
}
```

| Function | What it does |
| -------- | ------------ |
| `link` | Links the emulator build of the app for the host. Every app calls it |
| `build_protobufs` | Compiles the `.proto` files in `protob/` with `prost-build`, for apps that speak protobuf with the host. Needs `protoc` |
| `build_translations` | Turns `translations/<lang>.json` of the language `trezor-app-tool` builds for into a `tr!` macro |

The generated code lands in `OUT_DIR`, and the app includes it:

```rust,ignore
include!(concat!(env!("OUT_DIR"), "/translations.rs"));
include!(concat!(env!("OUT_DIR"), "/hw.trezor.example.rs")); // per proto package
```

The [API documentation](https://docs.rs/trezor-app-build) has the details.

## License

GPL-3.0-only.

## Links

- [API documentation](https://docs.rs/trezor-app-build)
- [Changelog](https://github.com/trezor/trezor-firmware/blob/main/sdk/crates/trezor-app-build/CHANGELOG.md)
- [Source code](https://github.com/trezor/trezor-firmware/tree/main/sdk/crates/trezor-app-build)
- [`trezor-app-sdk`](https://crates.io/crates/trezor-app-sdk) and
  [`trezor-app-tool`](https://crates.io/crates/trezor-app-tool)
