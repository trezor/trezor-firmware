# Origin: hardware-wallet-benchmark's Keccak (not in the repository)

`keccak.c`, `keccak.h` and `keccak_thumb2.S` are
[TomWambsgans/hardware-wallet-benchmark](https://github.com/TomWambsgans/hardware-wallet-benchmark)'s
at commit `6b92def295e1e4b1d17a5131702601dd59b3a63d`
(`ledger-app/src/crypto/`), the code behind the Safe 3 hash rates that
sphincs.art uses; `keccak_thumb2.S` is generated there by
`scripts/gen_asm.py`.

They carry **no licence**: all rights remain with the author. They are
therefore not in this repository. `fetch.sh` downloads them into this
directory (git-ignored), checking each file's SHA-256, for local and CI
benchmark builds only (SLH_KECCAK_ETH=1, or the permutation `-eth` of a
build with SLH_KECCAK_RUNTIME=1). Do not commit, publish or ship them
without the author's permission or a licence.

Ours: `eth_keccak.c` (builds `keccak.c` under the names of
`eth_names.h`, which prefixes its C API with `eth_`: `keccak_absorb` and
others already name firmware functions), `fetch.sh` and this file.
