//! The build configuration: the switches as cargo features, and the
//! effective values (derived by build.rs) as constants.
//!
//! | feature              | default | firmware define (`defines`)      |
//! |----------------------|---------|----------------------------------|
//! | `small`              | off     | `SLH_RUST_SMALL`, `SLH_SMALL`    |
//! | `verify`             | on      | `SLH_HAVE_VERIFY` (1)            |
//! | `redundant`          | on      | `SLH_HAVE_REDUNDANT` (1)         |
//! | `require-redundant`  | off     | `SLH_REQUIRE_REDUNDANT` (0)      |
//! | `production`         | off     | (sec's `production`)             |
//! | `r-twice`            | on      | `SLH_R_TWICE` (1)                |
//! | `r-thrice`           | on      | `SLH_R_THRICE` (1)               |
//! | `decode-twice`       | on      | `SLH_DECODE_TWICE` (1)           |
//! | `memory-check`       | on      | `SLH_MEMORY_CHECK` (1)           |
//! | `progress-by-steps`  | off     | `SLH_PROGRESS_BY_WORK=0`         |
//! | `sha2`, `shake`      | on      |                                  |
//! | `shrincs`            | on      | `SLH_HAVE_SHRINCS` (1)           |
//! | `bonsai`             | off     | `SLH_HAVE_BONSAI` (0)            |
//! | `leansphincs160`     | off     | `SLH_HAVE_LEANSPHINCS160` (0; 1 with `SLH_PROFILE_SECURE=full`) |
//! | `stm32-hash`         | off     | `SLH_HASH_SHA2_HW` (1)           |
//! | `test-hooks`         | off     | (host tests)                     |
//!
//! The schemes bring their backends: `bonsai` the BLAKE2 one,
//! `leansphincs160` Keccak-256 over ADRSc. The crate's limits (`MAX_*`)
//! cover every set whatever the features; the firmware's `SLH_MAX_*` in
//! `SLH_DEFINES_SECURE` set them. `SLH_UNIT_SHA_LEN` there (8; 4 to 32) is
//! `UNIT_SHA_LEN`, the bytes kept of each unit's SHA-256 (lib.rs).
//!
//! With `defines` (the firmware's build) the switches also follow the
//! defines of `SLH_DEFINES_SECURE`, on top of the features, with the
//! defaults in parentheses above. The signer's own switches (`SLH_RUST_*`)
//! come from a variant, `smallft` unless `SLH_RUST_VARIANT` names another,
//! and the model's row (variants.txt).
//!
//! `r-twice` and `r-thrice` act where a set they matter for is built
//! (Bonsai, leanSPHINCS-160: steps.rs says why), and only with `redundant`.

/// `small`: minimum flash.
pub const SMALL: bool = cfg!(slh_small);
/// `verify`.
pub const HAVE_VERIFY: bool = cfg!(slh_verify);
/// `redundant`: the redundant computation is built.
pub const HAVE_REDUNDANT: bool = cfg!(slh_redundant);
/// `require-redundant`: single-pass signing is refused.
pub const REQUIRE_REDUNDANT: bool = cfg!(slh_require_redundant);
/// `r-twice` (effective).
pub const R_TWICE: bool = cfg!(slh_r_twice);
/// `r-thrice` (effective: with `R_TWICE`).
pub const R_THRICE: bool = cfg!(slh_r_thrice);
/// `decode-twice`.
pub const DECODE_TWICE: bool = cfg!(slh_decode_twice);
/// `memory-check`.
pub const MEMORY_CHECK: bool = cfg!(slh_memory_check);
/// Progress in hash units (not `small`, not `progress-by-steps`).
pub const PROGRESS_BY_WORK: bool = cfg!(slh_progress_by_work);

/// Steps of a stepped key generation.
pub const KEYGEN_STEPS: u32 = 8;
