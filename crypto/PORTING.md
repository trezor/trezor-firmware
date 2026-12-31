# Porting and Integrating `trezor-crypto`

When integrating `trezor-crypto` into a firmware or application target, the
host platform must implement a small set of security-critical functions.
When linking final binaries that pull in `consteq.c` or `rand.c`, omitting a
required function fails with an undefined reference error (though shared-library
builds or subsets such as SHA-256-only targets may link without them depending
on linker options and selected modules).

## Required Platform Functions

### 1. Fault Injection Handler (`fault_handler.h`)

```c
void tc_fault_handler(const char *msg);
```

Called when `trezor-crypto` detects an internal integrity or fault-injection
check failure (for example, the loop-completion check in `consteq()`).

- **Production requirement:** Your implementation **must halt, reset, or
  otherwise terminate execution** and **must never return** to the caller.
- **Test-only stub:** `fault_handler_noop.c` is provided strictly for
  non-production host/unit tests and emits a compile-time warning. Do not
  compile or link `fault_handler_noop.c` into production builds.
- **In-tree examples:**
  - `core/embed/crypto/src/fault_handler.c` (`system_exit_error`)
  - `legacy/common.c` (`ensure(secfalse, msg)`)

Example production implementation:

```c
#include "fault_handler.h"

void tc_fault_handler(const char *msg) {
  (void)msg;
  // Log/report if safe, wipe sensitive state, and halt or reset the MCU.
  while (1) {
  }
}
```

### 2. Cryptographic Random Number Generator (`rand.h`)

```c
void random_buffer(uint8_t *buf, size_t len);
```

Called internally (including by `random32()`, `random_uniform()`, and
`random_permute()`) whenever random bytes are needed.

- **Production requirement:** Fill `buf` with `len` bytes from a
  cryptographically secure random number generator (CSPRNG / hardware TRNG).
- **Test-only stub:** `rand_insecure.c` (with `-DUSE_INSECURE_PRNG=1`) is
  for testing only and must never be used in production.

## Optional Hooks and Compile-Time Options (`options.h`)

- **`options.h` macros:** You can override build options via compiler `-D`
  flags, including `CONFIDENTIAL` / `LOCAL_CONFIDENTIAL` section placement
  macros and feature toggles (`USE_ETHEREUM`, `USE_MONERO`, `USE_CARDANO`,
  `USE_KECCAK`, `OPTIMIZE_SIZE`). Note that `USE_BIP32_CACHE` and
  `USE_BIP39_CACHE` are enabled by default in `options.h`; if you explicitly
  define `-DUSE_BIP32_CACHE=1`, you must also define `BIP32_CACHE_SIZE` and
  `BIP32_CACHE_MAXDEPTH`, and if you define `-DUSE_BIP39_CACHE=1`, you must
  also define `BIP39_CACHE_SIZE` (or leave them undefined to keep the defaults).
- **`secp256k1-zkp` callbacks (when `USE_SECP256K1_ZKP` is enabled):**
  If you compile `secp256k1-zkp` with `-DUSE_EXTERNAL_DEFAULT_CALLBACKS` to use
  custom callbacks, provide `secp256k1_default_illegal_callback_fn` and
  `secp256k1_default_error_callback_fn` (see
  `core/embed/crypto/src/fault_handler.c` for an example).
