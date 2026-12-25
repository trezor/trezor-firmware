# trezor-client

[![Downloads][downloads-badge]][crates-io]

A fork of a [fork](https://github.com/romanz/rust-trezor-api) of a [library](https://github.com/stevenroose/rust-trezor-api) that provides a way to communicate with Trezor devices from a Rust project.

Previous iterations provided implementations for Bitcoin only.
This crate also provides an Ethereum interface, mainly for use in [alloy-rs](https://github.com/alloy-rs/alloy).

## Requirements

**MSRV: 1.88**

See the [Trezor guide](https://trezor.io/learn/a/os-requirements-for-trezor) on how to install and use the Trezor Suite app.

## Usage

```rust
use bitcoin::{bip32::DerivationPath, Network};
use trezor_client::{Config, InputScriptType, Passphrase};

let mut trezor = trezor_client::unique(&Config::new("My App"))?;
if trezor.needs_pairing() {
    // Trezor Safe 7: the user confirms the pairing and rewrites the code shown on the device.
    let mut pairing = trezor.pair_code_entry()?;
    pairing.send_code(&read_code())?;
}
// Only the Trezor One asks for the PIN on the host.
trezor.set_pin_callback(|_| Some(read_pin()));
// Tell the user when they need to confirm something on the device.
trezor.set_button_callback(|_| println!("Confirm on the device."));
// Open the standard wallet, or ask for the passphrase on the device if it is enabled.
trezor.new_session(Passphrase::Auto)?;

let path: DerivationPath = "m/84h/0h/0h/0/0".parse()?;
let address = trezor.get_address(&path, InputScriptType::SPENDWITNESS, Network::Bitcoin, false)?;
println!("{address}");
```

## Examples / Tests

`cargo run --example features`

## Trezor Host Protocol

Trezor Safe 7 and newer models communicate using the encrypted
[Trezor Host Protocol](https://docs.trezor.io/trezor-firmware/common/thp/) (THP). The protocol
is detected automatically when connecting. Before a THP device can be used, the host has to be
paired with it, see the documentation of the `thp` module. The examples pair when needed, see
[`examples/common/mod.rs`](https://github.com/trezor/trezor-firmware/blob/main/rust/trezor-client/examples/common/mod.rs).

## Features

-   `client` (default): blocking client communicating with the devices;
-   `webusb` (default): connecting to devices over USB, requires libusb;
-   `bitcoin`, `ethereum` and `solana` (default): client implementation and full support;
-   `cardano`, `monero`, `ripple`, `stellar` and `tron`: only protobuf bindings.

Applications that handle the communication with the device themselves can disable the default
features, e.g. `default-features = false, features = ["bitcoin"]`. The crate then provides the
protobuf messages, the protocol v1 codec in `protocol::v1` and the Bitcoin helpers, and can be
built for `wasm32-unknown-unknown`.

## Credits

See the `AUTHORS` file.

[downloads-badge]: https://img.shields.io/crates/d/trezor-client?style=for-the-badge&logo=rust
[crates-io]: https://crates.io/crates/trezor-client
