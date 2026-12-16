# trezor-thp-cpp

C++ API of [trezor-thp](../trezor-thp), the host side of the *Trezor Host Protocol*, built using
[cxx](https://cxx.rs/).

The API covers what a host application needs to communicate with a Trezor using THP:

- `Channel`: opens a channel, using a stored pairing `Credential` if the device accepts one, and
  exchanges messages using blocking I/O. Acknowledgements, retransmissions and the device being
  busy are handled internally.
- `CodeEntry`: the cryptography of the code entry pairing method.
- `set_logger()`: passes log messages of the library to the application.

The application implements a `Link`, which sends and receives packets, e.g. over USB or UDP, see
[`include/trezor_thp_interfaces.h`](include/trezor_thp_interfaces.h).

Like trezor-thp, the library does not encode or decode protobuf messages, that is left to the
application. Cryptography is provided by RustCrypto, random numbers by the operating system.

The documentation of the API is in [`src/lib.rs`](src/lib.rs), from which the header is generated.
The [example](examples/host_cli.cpp) connects to the emulator, pairs using the code entry method,
stores the credential and sends a `Ping`.

```cpp
#include "trezor_thp.h"

std::vector<trezor_thp::Credential> credentials = load_credentials();
auto channel = trezor_thp::Channel::open(
    std::make_unique<MyLink>(),
    rust::Slice<const trezor_thp::Credential>(credentials.data(), credentials.size()),
    trezor_thp::default_config());
if (channel->needs_pairing()) {
  // Pairing and ThpCredentialRequest for channel->host_static_pubkey(), see the example.
}
// ThpEndRequest, then:
channel->end_pairing();

channel->write(session_id, message_type, payload);
trezor_thp::Message response;
while (!channel->read(response)) {
  // Timeout, the device may be waiting for the user.
}
```

## Building

`cargo build --release` builds a static library and generates the headers:

- library: `target/release/libtrezor_thp_cpp.a`.
- include directories: `include/` and `target/cxxbridge/`, which contains the generated headers
  `rust/cxx.h` and `trezor-thp-cpp/src/lib.rs.h`.
- with `--target <target>`, e.g. when cross-compiling, both the library and the generated headers
  are in `target/<target>/` instead.
- system libraries: listed by
  `cargo rustc --release --lib --crate-type staticlib -- --print native-static-libs`, on Linux
  `-lpthread -ldl -lm` and the C++ standard library.

Requires C++17. [`examples/CMakeLists.txt`](examples/CMakeLists.txt) shows how to build the
library from CMake:

```console
cmake -S examples -B target/examples && cmake --build target/examples
target/examples/host-cli [PORT] [--skip-pairing] [--verbose]
```

## Notes

- Methods throw `rust::Error`, derived from `std::exception`. An exception thrown by the `Link`
  is reported with its message. To keep the exception itself, the link can store
  `std::current_exception()` and the application rethrow it after catching `rust::Error`.
- A `Channel` and the `Link` it owns may be used from different threads, but not concurrently.
- `Link::read_packet()` needs to support timeouts, they are needed for retransmissions.
- Only devices supporting THP version 2.1 or newer are supported, which only very old firmware does
  not. Devices that do not support THP do not respond to the channel allocation, so
  `Channel::allocate()` fails. To detect them, send a protocol v1 `Cancel` message first: devices
  using THP respond with `Failure(InvalidProtocol)`.
