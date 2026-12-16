# trezor-thp

Rust library for *Trezor Host Protocol*. THP facilitates communication between an application
on a host computer and a [Trezor] cryptocurrency wallet.

To learn more about THP, please see the [full specification][THP-spec].

## Design

The goal of the library is to be used by both bare-metal firmware and desktop applications.

- Implements both the Host and the Device (Trezor) side.
- Usable on `no_std` and without `core::alloc`.
- I/O-free to make integration into any kind of event loop possible.
- Usable with any protobuf and cryptography libraries.
- Minimal dependencies.

Due to these requirements, the crate is very low-level - it provides a library of components that
you need to assemble to get a high-level abstraction of THP sessions.

Crates that provide a higher-level interface:
- [trezor-client](https://crates.io/crates/trezor-client) (work in progress)

C++ applications can use [trezor-thp-cpp](https://github.com/trezor/trezor-firmware/tree/main/rust/trezor-thp-cpp/).

## Examples

The examples assume Trezor emulator available through UDP.

```console
cargo run --example transport-level-ping
cargo run --example host-cli
cargo run --example host-cli -- --code-entry
```

## Features

- `use_std`: helpers for applications with the standard library.
  - `channel::buffered`: manages send and receive buffers.
  - `channel::blocking`: blocking I/O for the host side of a channel: acknowledgements,
    retransmissions, opening a channel.
- `pairing_code`: host side of the code entry (CPace) pairing method. It needs SHA-512 and
  Elligator2 from the application. SHA-512 is available in `trezor-noise-rust-crypto`.
- `pairing_code_elligator2`: Elligator2 for code entry implemented using `crypto-bigint`.

## Other implementations

- [trezorlib](https://github.com/trezor/trezor-firmware/tree/main/python/src/trezorlib/)
- [Suite/Connect](https://github.com/trezor/trezor-suite/tree/develop/packages/protocol/src/protocol-thp/)

## Credits

- [Trezor](https://github.com/trezor/trezor-firmware)

[THP-spec]: https://docs.trezor.io/trezor-firmware/common/thp/specification.html
[Trezor]: https://trezor.io/
