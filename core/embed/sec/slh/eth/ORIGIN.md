# Origin and licence: internal benchmarking only

> **TODO: licence to be clarified.** These files have no licence. Downloaded from
> <https://github.com/TomWambsgans/hardware-wallet-benchmark/tree/6b92def295e1e4b1d17a5131702601dd59b3a63d/ledger-app/src/crypto>.

`keccak*`, `sha256*` and `blake2s*` here are copied, unchanged apart from an attribution
header in each file, from
[TomWambsgans/hardware-wallet-benchmark](https://github.com/TomWambsgans/hardware-wallet-benchmark)
at commit `6b92def295e1e4b1d17a5131702601dd59b3a63d`, `ledger-app/src/crypto/`. The
`*_thumb2.S` files are generated there by `scripts/gen_asm.py`. Those are the
implementations behind the Safe 3 hash rates that sphincs.art uses.

Author: [TomWambsgans](https://github.com/TomWambsgans). The repository and these files
carry **no licence**, so all rights remain with the author. They are here only to measure
the `*_eth` hash backends on our own devices, and are pushed only to the private
trezor-firmware repository. Do not merge them, push them to the public repository or
distribute them without the author's permission or a licence.

`eth_names.h` (ours) prefixes their C API with `eth_`.
