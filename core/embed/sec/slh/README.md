# SLH signer: what the firmware adds to it

The signer is the Rust crate `rust/trezor-slh`: FIPS 205 SLH-DSA-128s (on
SHA-2 and SHAKE), the SHRINCS fallback, Bonsai (ZIP 274) and
leanSPHINCS-160. This directory holds what it needs from the image, and the
benchmark's entry point. Built into `--benchmark` firmware only; see
[docs/core/misc/slh-signing-framework.md](../../../../docs/core/misc/slh-signing-framework.md)
for the design, [docs/core/misc/slh-countermeasures](../../../../docs/core/misc/slh-countermeasures/index.md)
for the fault countermeasures and
[docs/tests/slh-benchmarks.md](../../../../docs/tests/slh-benchmarks.md) for
running it.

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

## Configuration

`SLH_DEFINES_SECURE` holds the defines of the signer's world: the crate's
`build.rs` reads them for the signer (`rust/trezor-slh/src/config.rs` lists
the switches), `build.rs` here for the C around it.

- **Schemes**: SLH-DSA-128s and SHRINCS by default; `SLH_HAVE_BONSAI=1`,
  `SLH_HAVE_LEANSPHINCS160=1` with their limits (`SLH_MAX_*`) add the
  others, `SLH_RUST_SHAKE=1` SLH-DSA-SHAKE-128s.
- **Implementation**: `SLH_RUST_VARIANT` (`smallft`, the default: least
  flash; `ext`: the fast core; `rust/trezor-slh/variants.txt`),
  `SLH_RUST_OPT`, `SLH_HASH_SHA2_HW=0` for software SHA-2. Flash and time
  of each are measured by CI (`.github/workflows/core-slh-bench.yml`).
- **Fault countermeasures**, against one fault per signature
  ([docs](../../../../docs/core/misc/slh-countermeasures/index.md)):
  per-root recomputation (`SLH_HAVE_REDUNDANT`; production builds refuse
  anything else, `SLH_REQUIRE_REDUNDANT`); the values both passes share
  confirmed a second way: WOTS digits, leaf positions and FORS indices
  decoded again (`SLH_DECODE_TWICE`), R derived again at the switch and as
  the second pass starts and written only then (`SLH_R_TWICE`,
  `SLH_R_THRICE`, for every set), the signing leaf of a cached top tree
  computed from the key; the memory-error check (`SLH_MEMORY_CHECK`); and
  only the build's parameter sets and a hash that names its function
  family, each key bound to the set and the family it was made for (no
  switch).

## Tests

`make -C core/embed/sec/slh/tests test` (host): the benchmark's entry
point over the glue built for the host, the HASH peripheral on the crate's
engine model (`test_secure_bench`), on software SHA-2
(`test_secure_bench_sw`) and with SHAKE (`test_secure_bench_shake`), each
with the known answers and official vectors of the schemes it has; and the
production rule (`production_rust`).

The signer's own tests are the crate's: `cd rust/trezor-slh &&
./switches.sh test` (the fault tests among them), with the official
vectors after `tests/fetch_vectors.sh <dir>` and `SLH_VECTORS=<dir>`.

`make -C core/embed/sec/slh/tests hw_wots_unicorn stack_scrub_unicorn
cost_unicorn ELF=<a world's ELF>` run a firmware image in Unicorn: the
HASH backend's WOTS-key routine against the scheme, the stack scrub, and
what a redundant signature costs.
