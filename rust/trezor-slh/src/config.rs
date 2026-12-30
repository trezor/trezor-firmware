//! The build configuration (`slh_config.h`): the C's switches as cargo
//! features, the effective values (derived by build.rs as the C derives
//! them) as constants, and the C's numeric parameters.
//!
//! | C define                  | C default                        | feature              | default |
//! |---------------------------|----------------------------------|----------------------|---------|
//! | `SLH_SMALL`               | 0                                | `small`              | off     |
//! | `SLH_HAVE_VERIFY`         | 1                                | `verify`             | on      |
//! | `SLH_HAVE_REDUNDANT`      | 1                                | `redundant`          | on      |
//! | `SLH_REQUIRE_REDUNDANT`   | 0                                | `require-redundant`  | off     |
//! | `SLH_REDUNDANCY`          | `SLH_REDUNDANCY_PER_ROOT`        | `redundancy-*`       | per-root |
//! | `SLH_FINAL_VERIFY`        | VERIFY && WHOLE_UNIT_CHECK       | `final-verify`       | on      |
//! | `SLH_HARDEN_INFECT`       | SLH_FAULT_HARDENING (1)          | `harden-infect`      | on      |
//! | `SLH_HARDEN_COUNTS`       | 1                                | `harden-counts`      | on      |
//! | `SLH_HARDEN_COPY`         | 1                                | `harden-copy`        | on      |
//! | `SLH_DECODE_TWICE`        | 1                                | `decode-twice`       | on      |
//! | `SLH_WOTSC_FIRST`         | 1                                | `wotsc-first`        | on      |
//! | `SLH_MEMORY_CHECK`        | 1                                | `memory-check`       | on      |
//! | `SLH_HARDEN_POISON`       | 1                                | `harden-poison`      | on      |
//! | `SLH_HARDEN_LOCKOUT`      | 1                                | `harden-lockout`     | on      |
//! | `SLH_COUNT_REFUSALS`      | 0 (forced 0 without the lockout) | `count-refusals`     | off     |
//! | `SLH_FAULT_STORE`         | 0 (needs the lockout)            | `fault-store`        | off     |
//! | `SLH_SHUFFLE_FORS`        | REDUNDANT && whole && !PASS1     | `shuffle-fors`       | on      |
//! | `SLH_SHUFFLE_WOTS`        | 1                                | `shuffle-wots`       | on      |
//! | `SLH_SHUFFLE_LEAVES`      | 1                                | `shuffle-leaves`     | on      |
//! | `SLH_SHUFFLE_CHAINS`      | 1                                | `shuffle-chains`     | on      |
//! | `SLH_RANDOM_DELAYS`       | 0                                | `random-delays`      | off     |
//! | `SLH_PROGRESS_BY_WORK`    | !SLH_SMALL                       | `progress-by-steps`  | off     |
//! | `SLH_TEST_HOOKS`          | (host tests)                     | `test-hooks`         | off     |
//! | `SLH_HASH_SHA2`, `_KECCAK`| 1                                | `sha2`, `shake`      | on      |
//! | `SLH_HAVE_SHRINCS`        | 1                                | `shrincs`            | on      |
//! | `SLH_HAVE_BONSAI`         | 0                                | `bonsai`             | off     |
//! | `SLH_HAVE_LEANSPHINCS160`        | 1 (0 in secmon's profile)        | `leansphincs160`            | off     |
//! | `SLH_HAVE_LEANSPHINCS128`        | 0                                | `leansphincs128`            | off     |
//! | `SLH_HAVE_128_24`         | 0                                | `p128-24`            | off     |
//! | `SLH_HAVE_128F`           | 0                                | `p128f`              | off     |
//! | `SLH_HASH_SHA2_HW`        | 1 in privileged STM32U5 code     | `stm32-hash`         | off     |
//! | (`SLH_DEFINES_SECURE`)    |                                  | `defines`            | off     |
//!
//! The schemes bring their backends: `bonsai` the BLAKE2 one, `leansphincs160`
//! Keccak-256 over ADRSc, `leansphincs128` Keccak-256; `shake` also SHAKE128. The
//! crate's limits (`MAX_*`) cover every set whatever the features, but
//! SLH-DSA-*-128f's 22 layers and 33 FORS trees, which come with `p128f`
//! (without it the limits stay 7 and 24, and a pass's set of FORS trees
//! done 32 bits); the firmware's SLH_MAX_* in SLH_DEFINES_SECURE set them,
//! as `SLH_SMALL` there selects `small`, and a
//! firmware build with SLH_HAVE_128F=1 states SLH_MAX_D=22 SLH_MAX_K=33
//! (it does not compile otherwise, as the C). `SLH_UNIT_SHA_LEN` there (8;
//! 4 to 32) is `UNIT_SHA_LEN`, the bytes kept of each unit's SHA-256
//! (lib.rs). With `defines` the
//! schemes and `stm32-hash` also follow those defines (the C's defaults),
//! on top of the features: the firmware's Rust signer then has what the C
//! one in the same image has. Its own switches (SLH_RUST_*) come from a
//! variant, `smallft` unless SLH_RUST_VARIANT names another, and the
//! model's row (variants.txt); there `SLH_RUST_SMALL`, not the C's
//! `SLH_SMALL`, selects `small`.
//!
//! The redundancy mode is chosen by its name in the literature
//! (`redundancy-per-root`, the default, `-signature`, `-signature-hashed`,
//! `-interleaved`: Cargo.toml says which wins). Where the C stops the build with `#error`
//! (`SLH_SHUFFLE_FORS` with a mode that does not release FORS trees by
//! place), the feature is ignored; `fault-store` without `harden-lockout`
//! stops the build, as in the C.

/// `SLH_SMALL`: minimum flash.
pub const SMALL: bool = cfg!(slh_small);
/// `SLH_HAVE_VERIFY`.
pub const HAVE_VERIFY: bool = cfg!(slh_verify);
/// `SLH_HAVE_REDUNDANT`.
pub const HAVE_REDUNDANT: bool = cfg!(slh_redundant);
/// `SLH_REQUIRE_REDUNDANT`.
pub const REQUIRE_REDUNDANT: bool = cfg!(slh_require_redundant);
/// `SLH_REDUNDANT_PER_STEP` (effective: with the redundant computation).
pub const REDUNDANT_PER_STEP: bool = cfg!(slh_per_step);
/// `SLH_WHOLE_PASS1_HASH` (effective).
pub const WHOLE_PASS1_HASH: bool = cfg!(slh_pass1_hash);
/// `SLH_WHOLE_UNIT_CHECK` (effective).
pub const WHOLE_UNIT_CHECK: bool = cfg!(slh_unit_check);
/// `SLH_FINAL_VERIFY` (effective: the per-root recomputation, the verifier).
pub const FINAL_VERIFY: bool = cfg!(slh_final_verify);
/// `SLH_MASK_OUTPUT` (effective).
pub const MASK_OUTPUT: bool = cfg!(slh_mask_output);
/// `SLH_R_TWICE` (effective).
pub const R_TWICE: bool = cfg!(slh_r_twice);
/// `SLH_R_THRICE` (effective: with `R_TWICE`).
pub const R_THRICE: bool = cfg!(slh_r_thrice);
/// `SLH_HARDEN_INFECT`.
pub const HARDEN_INFECT: bool = cfg!(slh_harden_infect);
/// `SLH_HARDEN_COUNTS`.
pub const HARDEN_COUNTS: bool = cfg!(slh_harden_counts);
/// `SLH_HARDEN_COPY`.
pub const HARDEN_COPY: bool = cfg!(slh_harden_copy);
/// `SLH_DECODE_TWICE`.
pub const DECODE_TWICE: bool = cfg!(slh_decode_twice);
/// `SLH_WOTSC_FIRST` (effective: with the verifier and a WOTS+C set).
pub const WOTSC_FIRST: bool = cfg!(slh_wotsc_first);
/// `SLH_MEMORY_CHECK`.
pub const MEMORY_CHECK: bool = cfg!(slh_memory_check);
/// `SLH_HARDEN_POISON`.
pub const HARDEN_POISON: bool = cfg!(slh_harden_poison);
/// `SLH_HARDEN_LOCKOUT`.
pub const HARDEN_LOCKOUT: bool = cfg!(slh_harden_lockout);
/// `SLH_COUNT_REFUSALS` (effective: only with the lockout).
pub const COUNT_REFUSALS: bool = cfg!(slh_count_refusals);
/// `SLH_FAULT_STORE`.
pub const FAULT_STORE: bool = cfg!(slh_fault_store);
/// `SLH_SHUFFLE_FORS` (effective).
pub const SHUFFLE_FORS: bool = cfg!(slh_shuffle_fors);
/// `SLH_SHUFFLE_WOTS`.
pub const SHUFFLE_WOTS: bool = cfg!(slh_shuffle_wots);
/// `SLH_SHUFFLE_LEAVES`.
pub const SHUFFLE_LEAVES: bool = cfg!(slh_shuffle_leaves);
/// `SLH_SHUFFLE_SUBTREES`.
pub const SHUFFLE_SUBTREES: bool = cfg!(slh_shuffle_subtrees);
/// `SLH_TREE_RECHECK` (effective: with `SHUFFLE_LEAVES` or
/// `SHUFFLE_SUBTREES`).
pub const TREE_RECHECK: bool = cfg!(slh_tree_recheck);
/// `SLH_SHUFFLE_CHAINS`.
pub const SHUFFLE_CHAINS: bool = cfg!(slh_shuffle_chains);
/// `SLH_RANDOM_DELAYS`.
pub const RANDOM_DELAYS: bool = cfg!(slh_random_delays);
/// `SLH_PROGRESS_BY_WORK`.
pub const PROGRESS_BY_WORK: bool = cfg!(slh_progress_by_work);

/// `SLH_FAULT_LIMIT`: detections since boot after which signing is refused.
pub const FAULT_LIMIT: u32 = 3;
/// `SLH_FAULT_LIMIT_PERSISTENT`: detections in the persistent store after
/// which signing is refused (`fault-store`).
pub const FAULT_LIMIT_PERSISTENT: u32 = 10;
/// `SLH_JITTER_LEAF_BITS`: dummy F calls per WOTS leaf and 16th FORS leaf.
pub const JITTER_LEAF_BITS: u32 = 2;
/// `SLH_JITTER_UNIT_BITS`: per unit.
pub const JITTER_UNIT_BITS: u32 = 8;
/// `SLH_JITTER_PASS_BITS`: between the passes.
pub const JITTER_PASS_BITS: u32 = 15;
/// Steps of a stepped key generation (`KEYGEN_STEPS`).
pub const KEYGEN_STEPS: u32 = 8;
