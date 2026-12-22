//! The effective build switches, derived from the features as slh_config.h
//! derives them from its defines (src/config.rs documents the mapping).

fn main() {
    let f = |name: &str| {
        let var = format!("CARGO_FEATURE_{}", name.to_uppercase().replace('-', "_"));
        std::env::var_os(var).is_some()
    };
    // The firmware's benchmark build selects the C signer by its defines
    // (SLH_DEFINES_SECURE, core/embed/sec/slh/build.rs); the Rust one in the
    // same image follows them: SLH_SMALL=1 is `small`, SLH_RUST_XXL=1 is
    // `xxl`, SLH_MAX_* set the limits.
    println!("cargo::rerun-if-env-changed=SLH_DEFINES_SECURE");
    let defines = std::env::var("SLH_DEFINES_SECURE").unwrap_or_default();
    let define = |name: &str| -> Option<String> {
        defines
            .split_whitespace()
            .filter_map(|d| d.split_once('='))
            .filter(|(n, _)| *n == name)
            .map(|(_, v)| v.to_string())
            .next_back()
    };
    let small = f("small") || define("SLH_SMALL").as_deref() == Some("1");
    let xxl = f("xxl") || define("SLH_RUST_XXL").as_deref() == Some("1");
    // `xxl` with `small`: lib.rs stops the build (compile_error!).
    // The limits (MAX_*): the defaults cover every ported set.
    let limit = |name: &str, default: usize| -> usize {
        define(name).map_or(default, |v| v.parse().expect(name))
    };
    // The firmware's defaults: the C's secmon profile (128s_shrincs,
    // slh_config.h: n 16, d 7, k 14, heights 13, 35 chains) unless
    // SLH_PROFILE_SECURE=full; the defines above override them.
    let profile = f("defines") && std::env::var("SLH_PROFILE_SECURE").map_or(true, |p| p != "full");
    let pick = |full: usize, prof: usize| if profile { prof } else { full };
    let n = limit("SLH_MAX_N", pick(32, 16));
    // The schemes and the HASH peripheral backend: the features, or with
    // `defines` the C's switches.
    let from_defines = f("defines");
    println!("cargo::rerun-if-env-changed=SLH_PROFILE_SECURE");
    let full = std::env::var("SLH_PROFILE_SECURE").is_ok_and(|p| p == "full");
    let have = |feature: &str, name: &str, default: bool| {
        f(feature) || (from_defines && define(name).map_or(default, |v| v != "0"))
    };
    let shrincs = have("shrincs", "SLH_HAVE_SHRINCS", true);
    let bonsai = have("bonsai", "SLH_HAVE_BONSAI", false);
    let eip8141 = have("eip8141", "SLH_HAVE_EIP8141", full);
    let eip8504 = have("eip8504", "SLH_HAVE_EIP8504", false);
    let p128_24 = have("p128-24", "SLH_HAVE_128_24", false);
    let stm32_hash = have("stm32-hash", "SLH_HASH_SHA2_HW", true);
    // The image's primitives (ffi/): the feature, or SLH_RUST_EXTERN=1.
    // Hot paths at speed in a crate built for size (nightly's
    // optimize_attribute): the feature, or SLH_RUST_HOT=1.
    let trim = f("trim") || (from_defines && define("SLH_RUST_TRIM").is_some_and(|v| v != "0"));
    let hot = f("hot") || (from_defines && define("SLH_RUST_HOT").is_some_and(|v| v != "0"));
    // The feature: every primitive (the host tests); the defines: as ext().
    let ext = |name: &str, default: bool| {
        let feat = name
            .trim_start_matches("SLH_RUST_")
            .to_lowercase()
            .replace('_', "-");
        f("extern-primitives")
            || f(&feat)
            || (from_defines
                && define(name).map_or(
                    define("SLH_RUST_EXTERN").is_some_and(|v| v != "0") && default,
                    |v| v != "0",
                ))
    };
    let eip = eip8141 || eip8504;
    let sk = if eip && n < 32 { 32 } else { n };
    let out = std::path::Path::new(&std::env::var("OUT_DIR").unwrap()).join("limits.rs");
    std::fs::write(
        out,
        format!(
            "/// Largest hash output n.\npub const MAX_N: usize = {n};\n\
             /// Largest SK.seed / SK.prf (leanSPHINCS: 32 bytes).\npub const MAX_SK: usize = {sk};\n\
             /// Most hypertree layers (128s: 7).\npub const MAX_D: usize = {};\n\
             /// Most FORS trees (EIP-8504: 24).\npub const MAX_K: usize = {};\n\
             /// Largest tree height, hypertree layer or FORS (SP 800-230 128-24: 24).\n\
             pub const MAX_TREE_H: usize = {};\n\
             /// Most WOTS chains (SP 800-230 128-24: 68).\npub const MAX_WOTS_LEN: usize = {};\n",
            limit("SLH_MAX_D", 7),
            limit("SLH_MAX_K", pick(24, 14)),
            limit("SLH_MAX_TREE_H", pick(24, 13)),
            limit("SLH_MAX_WOTS_LEN", pick(68, 35)),
        ),
    )
    .unwrap();
    // The countermeasures: the features, or with `defines` the C's switches
    // (slh_config.h's names and defaults; SLH_FAULT_HARDENING=0 turns the
    // SLH_HARDEN_* defaults off), so a build selects them as the C's.
    let hardening = define("SLH_FAULT_HARDENING").is_none_or(|v| v != "0");
    let cm = |feature: &str| -> bool {
        let (name, default) = match feature {
            "verify" => ("SLH_HAVE_VERIFY", true),
            "redundant" => ("SLH_HAVE_REDUNDANT", true),
            "require-redundant" => ("SLH_REQUIRE_REDUNDANT", false),
            "redundant-per-step" => ("SLH_REDUNDANT_PER_STEP", false),
            "whole-pass1-hash" => ("SLH_WHOLE_PASS1_HASH", false),
            "unit-check" => ("SLH_WHOLE_UNIT_CHECK", true),
            "harden-infect" => ("SLH_HARDEN_INFECT", hardening),
            "harden-counts" => ("SLH_HARDEN_COUNTS", hardening),
            "harden-copy" => ("SLH_HARDEN_COPY", hardening),
            "harden-poison" => ("SLH_HARDEN_POISON", hardening),
            "harden-lockout" => ("SLH_HARDEN_LOCKOUT", hardening),
            "count-refusals" => ("SLH_COUNT_REFUSALS", false),
            "fault-store" => ("SLH_FAULT_STORE", false),
            "shuffle-fors" => ("SLH_SHUFFLE_FORS", true),
            "shuffle-wots" => ("SLH_SHUFFLE_WOTS", true),
            "shuffle-leaves" => ("SLH_SHUFFLE_LEAVES", true),
            "shuffle-chains" => ("SLH_SHUFFLE_CHAINS", true),
            "random-delays" => ("SLH_RANDOM_DELAYS", false),
            _ => unreachable!("{feature}"),
        };
        f(feature) || (from_defines && define(name).map_or(default, |v| v != "0"))
    };
    let redundant = cm("redundant");
    let per_step = redundant && cm("redundant-per-step");
    let pass1_hash = redundant && !per_step && cm("whole-pass1-hash");
    let unit_check = redundant && !per_step && !pass1_hash && cm("unit-check");
    let whole = redundant && !per_step;
    let lockout = cm("harden-lockout");
    let fault_store = cm("fault-store");
    assert!(
        !fault_store || lockout,
        "fault-store keeps the lockout's count (harden-lockout)"
    );
    let shuffle_fors = cm("shuffle-fors") && whole && !pass1_hash;
    let shuffle_any =
        shuffle_fors || cm("shuffle-wots") || cm("shuffle-leaves") || cm("shuffle-chains");
    let infect = cm("harden-infect");
    let cfgs = [
        ("slh_small", small),
        // The core through `dyn Backend` and `dyn Platform` (all but `xxl`).
        ("slh_dyn", !xxl),
        ("slh_verify", cm("verify")),
        ("slh_redundant", redundant),
        ("slh_require_redundant", cm("require-redundant")),
        ("slh_per_step", per_step),
        ("slh_pass1_hash", pass1_hash),
        ("slh_unit_check", unit_check),
        ("slh_whole", whole),
        // The parts staged through the scratch (per step, pass-1 hash).
        ("slh_parts", per_step || pass1_hash),
        ("slh_harden_infect", infect),
        ("slh_harden_counts", cm("harden-counts")),
        ("slh_harden_copy", cm("harden-copy")),
        ("slh_harden_poison", cm("harden-poison")),
        ("slh_harden_lockout", lockout),
        // Counting is for the lockout: without it there is nothing to count.
        ("slh_count_refusals", cm("count-refusals") && lockout),
        ("slh_fault_store", fault_store),
        ("slh_shuffle_fors", shuffle_fors),
        ("slh_shuffle_wots", cm("shuffle-wots")),
        ("slh_shuffle_leaves", cm("shuffle-leaves")),
        ("slh_shuffle_chains", cm("shuffle-chains")),
        ("slh_shuffle_any", shuffle_any),
        ("slh_random_delays", cm("random-delays")),
        (
            "slh_need_rng",
            cm("random-delays") || (redundant && infect) || shuffle_any,
        ),
        (
            "slh_progress_by_work",
            !(small
                || f("progress-by-steps")
                || (from_defines && define("SLH_PROGRESS_BY_WORK").is_some_and(|v| v == "0"))),
        ),
        ("slh_test_hooks", f("test-hooks")),
        ("slh_shrincs", shrincs),
        ("slh_bonsai", bonsai),
        ("slh_eip8141", eip8141),
        ("slh_eip8504", eip8504),
        ("slh_p128_24", p128_24),
        ("slh_stm32_hash", stm32_hash),
        // Per primitive: SLH_RUST_EXTERN=1 shares SHA-256 and Keccak (BLAKE2
        // stays the crate's: the shim through trezor-crypto's streaming API
        // is slower); SLH_RUST_EXTERN_SHA256/_KECCAK/_BLAKE2 set each.
        ("slh_extern_sha256", ext("SLH_RUST_EXTERN_SHA256", true)),
        ("slh_extern_keccak", ext("SLH_RUST_EXTERN_KECCAK", true)),
        ("slh_extern_blake2", ext("SLH_RUST_EXTERN_BLAKE2", false)),
        ("slh_extern_hmac", ext("SLH_RUST_EXTERN_HMAC", true)),
        // The HASH backend's FORS-tree walk: fast builds, or small with
        // SLH_RUST_HW_FORS_TREE=1 (the C's small build has none).
        (
            "slh_hw_fors_tree",
            !small
                || f("hw-fors-tree")
                || (from_defines && define("SLH_RUST_HW_FORS_TREE").is_some_and(|v| v != "0")),
        ),
        ("slh_hot", hot),
        // The parameter-set features only the enabled schemes need, as the
        // C's SLH_HAVE_WOTSC / _PRUNING / _BULK: with `trim` (SLH_RUST_TRIM=1)
        // the rest is not compiled and is_valid refuses such sets.
        ("slh_wotsc", !trim || bonsai || eip8141 || eip8504),
        ("slh_pruning", !trim || bonsai || eip8141),
        ("slh_bulk", !trim || eip8141),
        // The HASH backend's register writes straight-line (SLH_RUST_HW_UNROLL=1).
        (
            "slh_hw_unroll",
            f("hw-unroll")
                || (from_defines && define("SLH_RUST_HW_UNROLL").is_some_and(|v| v != "0")),
        ),
        // The HASH backend's WOTS key in one routine (SLH_RUST_HW_WOTS_ONE=1).
        (
            "slh_hw_wots_one",
            f("hw-wots-one")
                || (from_defines && define("SLH_RUST_HW_WOTS_ONE").is_some_and(|v| v != "0")),
        ),
    ];
    for (name, on) in cfgs {
        println!("cargo::rustc-check-cfg=cfg({name})");
        if on {
            println!("cargo::rustc-cfg={name}");
        }
        // To dependents' build scripts: DEP_TREZOR_SLH_<NAME> = 0 / 1.
        println!("cargo::metadata={name}={}", u8::from(on));
    }
    println!("cargo::rerun-if-changed=build.rs");
}
