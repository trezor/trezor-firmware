# SLH signer: what the firmware adds to it

The signer is the Rust crate `rust/trezor-slh`: FIPS 205 SLH-DSA-128s (on
SHA-2 and SHAKE), the SHRINCS fallback, Bonsai (ZIP 274) and
leanSPHINCS-160. This directory holds what it needs from the image, and the
benchmark's entry point. Built into `--benchmark` firmware only; see
[docs/tests/slh-benchmarks.md](../../../../docs/tests/slh-benchmarks.md).

| Part | Files | Role |
|---|---|---|
| entry | `bench/slh_secure_bench.c`, `inc/sec/slh_secure_bench.h` | one operation per call: keygen, sign (one call or in steps), verify, known answers; the sessions' end on lock, suspend and idle; the stack scrub |
| glue | `../src/slh_rust.rs`, `inc/sec/slh_rust.h` | `extern "C"` functions over the crate's API, its platform (the memory-error flags) and its sessions |
| primitives | `slh_rust_prims.c` | trezor-crypto's SHA-256 and BLAKE2 compressions as the crate takes them (`extern-primitives`) |
| Keccak | `slh_keccak.c`, `inc/sec/slh_keccak.h`, `slh_keccak_xkcp.c`, `slh_keccak_bi_thumb2.S`, `xkcp/`, `eth/` | the image's Keccak-f[1600] for the crate, the implementations a build can choose from, leanSPHINCS-160's one-block hashes in Thumb-2 |
| memory check | `stm32u5/slh_memory_ecc.c` | SRAM2's ECC flags over each operation of the signer |
| vectors | `bench/slh_secure_bench_vectors.h`, `bench/slh_secure_bench_official.h`, `bench/slh_bench_vectors.h` | known answers and official vectors the entry point checks |
| host test | `tests/` | the entry point over the glue built for the host; tools that run a firmware image in Unicorn |

The signer runs in one world: secmon on models that have it (T3W1, T3T2),
the kernel of a model that signs there (T3B1, T3T1), else the coreapp. The
benchmark app reaches it through a syscall, forwarded to secmon as an
smcall. The emulator has no signer: the benchmark offers nothing there.
