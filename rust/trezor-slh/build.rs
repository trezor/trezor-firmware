//! The effective build switches, derived from the features as slh_config.h
//! derives them from its defines (src/config.rs documents the mapping).

fn main() {
    let f = |name: &str| {
        let var = format!("CARGO_FEATURE_{}", name.to_uppercase().replace('-', "_"));
        std::env::var_os(var).is_some()
    };
    // The firmware's benchmark build selects the C signer by its defines
    // (SLH_DEFINES_SECURE, core/embed/sec/slh/build.rs); the Rust one in the
    // same image follows them: SLH_SMALL=1 is `small`, SLH_MAX_* set the
    // limits (SLH-DSA-*-128f's too: below).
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
    // The firmware's Rust signer (with `defines`): a variant and the model's
    // row of variants.txt fill in the SLH_RUST_* switches the defines leave
    // unset (that file says how; default smallft, whatever the C's
    // SLH_SMALL).
    let preset = if f("defines") {
        variant_preset(&define("SLH_RUST_VARIANT"))
    } else {
        Vec::new()
    };
    // A Rust switch: its define, else the model's or the variant's value.
    let rdef = |name: &str| -> Option<String> {
        define(name).or_else(|| {
            preset
                .iter()
                .rev()
                .find(|(n, _)| n == name)
                .map(|(_, v)| v.clone())
        })
    };
    let small = f("small")
        || rdef("SLH_RUST_SMALL").map_or(define("SLH_SMALL").as_deref() == Some("1"), |v| v != "0");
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
    // SLH-DSA-*-128f: the feature, or with `defines` SLH_HAVE_128F=1 as the
    // other schemes (below). Its limits (22 layers, 33 FORS trees)
    // are no profile's and no other set's: a firmware build states them
    // next to the switch (SLH_MAX_D=22 SLH_MAX_K=33), as for the C signer
    // (slh_config.h), and lib.rs stops a build where they are too small.
    // Only the crate's own builds (the feature, no `defines`) take them as
    // defaults; without the feature the limits stay 7 and 24, and the set
    // of FORS trees done 32 bits wide.
    let p128f = f("p128f") || (f("defines") && define("SLH_HAVE_128F").is_some_and(|v| v != "0"));
    let own_128f = f("p128f") && !f("defines");
    // Starknet L1's BLAKE2s instantiation (hash::SlhBlake2s): the feature,
    // or SLH_HASH_BLAKE2S=1 as the C signer reads it (off in every profile).
    let hash_blake2s =
        f("blake2s") || (f("defines") && define("SLH_HASH_BLAKE2S").is_some_and(|v| v != "0"));
    let max_d = limit("SLH_MAX_D", if own_128f { 22 } else { 7 });
    let max_k = limit("SLH_MAX_K", pick(if own_128f { 33 } else { 24 }, 14));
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
    let leansphincs160 = have("leansphincs160", "SLH_HAVE_LEANSPHINCS160", full);
    let leansphincs128 = have("leansphincs128", "SLH_HAVE_LEANSPHINCS128", false);
    let p128_24 = have("p128-24", "SLH_HAVE_128_24", false);
    // Bonsai's and leanSPHINCS-160's trees on SHA-256 (benchmark builds,
    // as the C's SLH_HAVE_SHA2HW_SETS): their building blocks come with
    // the two schemes.
    let sha2hw_sets = have("sha2hw-sets", "SLH_HAVE_SHA2HW_SETS", false);
    assert!(
        !sha2hw_sets || (bonsai && leansphincs160),
        "SLH_HAVE_SHA2HW_SETS needs SLH_HAVE_BONSAI and SLH_HAVE_LEANSPHINCS160"
    );
    let stm32_hash = have("stm32-hash", "SLH_HASH_SHA2_HW", true);
    // The image's primitives (ffi/): the feature, or SLH_RUST_EXTERN=1.
    let trim = f("trim") || (from_defines && rdef("SLH_RUST_TRIM").is_some_and(|v| v != "0"));
    // The feature: every primitive (the host tests); the defines: as ext().
    let ext = |name: &str, default: bool| {
        let feat = name
            .trim_start_matches("SLH_RUST_")
            .to_lowercase()
            .replace('_', "-");
        f("extern-primitives")
            || f(&feat)
            || (from_defines
                && rdef(name).map_or(
                    rdef("SLH_RUST_EXTERN").is_some_and(|v| v != "0") && default,
                    |v| v != "0",
                ))
    };
    let eip = leansphincs160 || leansphincs128;
    let sk = if eip && n < 32 { 32 } else { n };
    let out = std::path::Path::new(&std::env::var("OUT_DIR").unwrap()).join("limits.rs");
    std::fs::write(
        out,
        format!(
            "/// Largest hash output n.\npub const MAX_N: usize = {n};\n\
             /// Largest SK.seed / SK.prf (leanSPHINCS: 32 bytes).\npub const MAX_SK: usize = {sk};\n\
             /// Most hypertree layers (128s: 7; 128f: 22).\npub const MAX_D: usize = {max_d};\n\
             /// Most FORS trees (leanSPHINCS-128: 24; 128f: 33).\n\
             pub const MAX_K: usize = {max_k};\n\
             /// Largest tree height, hypertree layer or FORS (SP 800-230 128-24: 24).\n\
             pub const MAX_TREE_H: usize = {};\n\
             /// Most WOTS chains (SP 800-230 128-24: 68).\npub const MAX_WOTS_LEN: usize = {};\n\
             /// Bytes of each unit's SHA-256 the per-root recomputation keeps\n\
             /// (SLH_UNIT_SHA_LEN; lib.rs says why 8).\n\
             pub const UNIT_SHA_LEN: usize = {};\n",
            limit("SLH_MAX_TREE_H", pick(24, 13)),
            limit("SLH_MAX_WOTS_LEN", pick(68, 35)),
            limit("SLH_UNIT_SHA_LEN", 8),
        ),
    )
    .unwrap();
    // The countermeasures: the features, or with `defines` the C's switches
    // (slh_config.h's names and defaults; SLH_FAULT_HARDENING=0 turns the
    // SLH_HARDEN_* defaults off), so a build selects them as the C's.
    let hardening = define("SLH_FAULT_HARDENING").is_none_or(|v| v != "0");
    // A production build (the firmware's `production`) signs redundantly
    // only: require-redundant defaults to on, and lib.rs stops a build that
    // has it off or has no redundancy (slh_config.h's rule for the C).
    let production = f("production");
    let cm = |feature: &str| -> bool {
        let (name, default) = match feature {
            "verify" => ("SLH_HAVE_VERIFY", true),
            "redundant" => ("SLH_HAVE_REDUNDANT", true),
            "require-redundant" => ("SLH_REQUIRE_REDUNDANT", production),
            "final-verify" => ("SLH_FINAL_VERIFY", true),
            "mask-output" => ("SLH_MASK_OUTPUT", true),
            "r-twice" => ("SLH_R_TWICE", true),
            "r-thrice" => ("SLH_R_THRICE", true),
            "tree-recheck" => ("SLH_TREE_RECHECK", true),
            "shuffle-subtrees" => ("SLH_SHUFFLE_SUBTREES", true),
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
            "decode-twice" => ("SLH_DECODE_TWICE", true),
            "wotsc-first" => ("SLH_WOTSC_FIRST", true),
            "memory-check" => ("SLH_MEMORY_CHECK", true),
            _ => unreachable!("{feature}"),
        };
        f(feature)
            || if from_defines {
                define(name).map_or(default, |v| v != "0")
            } else {
                // Without `defines` only the default production adds.
                feature == "require-redundant" && production
            }
    };
    let redundant = cm("redundant");
    // The redundancy mode by its name (Cargo.toml): a feature other than
    // the default, else with `defines` SLH_REDUNDANCY as the C reads it,
    // else the default per-root recomputation (none: signature).
    for old in [
        "SLH_REDUNDANT_PER_STEP",
        "SLH_WHOLE_PASS1_HASH",
        "SLH_WHOLE_UNIT_CHECK",
    ] {
        assert!(
            !(from_defines && define(old).is_some()),
            "{old}: the redundancy mode is chosen by SLH_REDUNDANCY"
        );
    }
    let mode = if f("redundancy-interleaved") {
        "interleaved"
    } else if f("redundancy-signature-hashed") {
        "signature-hashed"
    } else if f("redundancy-signature") {
        "signature"
    } else if from_defines {
        match define("SLH_REDUNDANCY").as_deref() {
            None | Some("SLH_REDUNDANCY_PER_ROOT") => "per-root",
            Some("SLH_REDUNDANCY_SIGNATURE") => "signature",
            Some("SLH_REDUNDANCY_SIGNATURE_HASHED") => "signature-hashed",
            Some("SLH_REDUNDANCY_INTERLEAVED") => "interleaved",
            Some(v) => panic!("SLH_REDUNDANCY={v}: unknown mode"),
        }
    } else if f("redundancy-per-root") {
        "per-root"
    } else {
        "signature"
    };
    let per_step = redundant && mode == "interleaved";
    let pass1_hash = redundant && mode == "signature-hashed";
    let unit_check = redundant && mode == "per-root";
    let whole = redundant && !per_step;
    let lockout = cm("harden-lockout");
    let fault_store = cm("fault-store");
    assert!(
        !fault_store || lockout,
        "fault-store keeps the lockout's count (harden-lockout)"
    );
    let shuffle_fors = cm("shuffle-fors") && whole && !pass1_hash;
    let shuffle_any = shuffle_fors
        || cm("shuffle-wots")
        || cm("shuffle-leaves")
        || cm("shuffle-chains")
        || cm("shuffle-subtrees");
    let infect = cm("harden-infect");
    let r_twice =
        redundant && !per_step && cm("r-twice") && (bonsai || leansphincs160 || leansphincs128);
    let cfgs = [
        ("slh_small", small),
        ("slh_verify", cm("verify")),
        ("slh_redundant", redundant),
        ("slh_require_redundant", cm("require-redundant")),
        ("slh_production", production),
        ("slh_per_step", per_step),
        ("slh_pass1_hash", pass1_hash),
        ("slh_unit_check", unit_check),
        // The finished signature verified (needs the verifier).
        (
            "slh_final_verify",
            unit_check && cm("verify") && cm("final-verify"),
        ),
        // R derived again in pass 2 (a whole-signature mode), where a set
        // it matters for is built (slh_config.h's default: a small
        // hypertree, Bonsai and leanSPHINCS).
        ("slh_r_twice", r_twice),
        // R derived a third time in the final check, its search replayed
        // (with r-twice: its inputs are the second derivation's).
        ("slh_r_thrice", r_twice && cm("r-thrice")),
        // The masked release (needs the final verification).
        (
            "slh_mask_output",
            unit_check && cm("verify") && cm("final-verify") && cm("mask-output"),
        ),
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
        // Each FORS tree's subtrees in a random order.
        ("slh_shuffle_subtrees", cm("shuffle-subtrees")),
        // Every level of a shuffled tree hashed again (the shuffled
        // build's: with shuffle-leaves or shuffle-subtrees).
        (
            "slh_tree_recheck",
            (cm("shuffle-leaves") || cm("shuffle-subtrees")) && cm("tree-recheck"),
        ),
        ("slh_shuffle_chains", cm("shuffle-chains")),
        ("slh_shuffle_any", shuffle_any),
        ("slh_random_delays", cm("random-delays")),
        ("slh_decode_twice", cm("decode-twice")),
        // The scan sits in the verifier, for the WOTS+C sets.
        (
            "slh_wotsc_first",
            cm("wotsc-first") && cm("verify") && (bonsai || leansphincs160 || leansphincs128),
        ),
        ("slh_memory_check", cm("memory-check")),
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
        ("slh_leansphincs160", leansphincs160),
        ("slh_leansphincs128", leansphincs128),
        ("slh_p128_24", p128_24),
        ("slh_sha2hw_sets", sha2hw_sets),
        ("slh_p128f", p128f),
        ("slh_hash_blake2s", hash_blake2s),
        // The set of FORS trees a pass has done: 64 bits where the limit
        // allows more than 32 trees (steps.rs).
        ("slh_fors64", max_k > 32),
        ("slh_stm32_hash", stm32_hash),
        // Per primitive: SLH_RUST_EXTERN=1 shares SHA-256 and Keccak (BLAKE2
        // stays the crate's: the shim through trezor-crypto's streaming API
        // is slower); SLH_RUST_EXTERN_SHA256/_KECCAK/_BLAKE2 set each.
        ("slh_extern_sha256", ext("SLH_RUST_EXTERN_SHA256", true)),
        ("slh_extern_keccak", ext("SLH_RUST_EXTERN_KECCAK", true)),
        // leanSPHINCS-160's one-block hashes on the C's Thumb-2 Keccak, as the
        // C signer takes them (slh_config.h: SLH_KECCAK_NATIVE_THASH): the
        // image's Keccak, on the device, unless SLH_KECCAK_NATIVE_THASH=0.
        (
            "slh_keccak_bi",
            ext("SLH_RUST_EXTERN_KECCAK", true)
                && leansphincs160
                && std::env::var("CARGO_CFG_TARGET_OS").is_ok_and(|os| os == "none")
                && define("SLH_KECCAK_NATIVE_THASH").is_none_or(|v| v != "0"),
        ),
        ("slh_extern_blake2", ext("SLH_RUST_EXTERN_BLAKE2", false)),
        ("slh_extern_hmac", ext("SLH_RUST_EXTERN_HMAC", true)),
        // The HASH backend's FORS-tree walk: fast builds, or small with
        // SLH_RUST_HW_FORS_TREE=1 (the C's small build has none).
        (
            "slh_hw_fors_tree",
            !small
                || f("hw-fors-tree")
                || (from_defines && rdef("SLH_RUST_HW_FORS_TREE").is_some_and(|v| v != "0")),
        ),
        // The parameter-set features only the enabled schemes need, as the
        // C's SLH_HAVE_WOTSC / _PRUNING / _BULK: with `trim` (SLH_RUST_TRIM=1)
        // the rest is not compiled and is_valid refuses such sets.
        (
            "slh_wotsc",
            !trim || bonsai || leansphincs160 || leansphincs128,
        ),
        ("slh_pruning", !trim || bonsai || leansphincs160),
        ("slh_bulk", !trim || leansphincs160),
        // The BLAKE2 compressions unrolled, each on its own: the features,
        // or with `defines` SLH_RUST_BLAKE2S_UNROLL / _BLAKE2B_UNROLL (the
        // variant's and the model's, variants.txt; the variant none: as
        // `small` had them, rolled in a small build).
        (
            "slh_blake2s_unroll",
            f("blake2s-unroll")
                || (from_defines && rdef("SLH_RUST_BLAKE2S_UNROLL").map_or(!small, |v| v != "0")),
        ),
        (
            "slh_blake2b_unroll",
            f("blake2b-unroll")
                || (from_defines && rdef("SLH_RUST_BLAKE2B_UNROLL").map_or(!small, |v| v != "0")),
        ),
        // The HASH backend's register writes straight-line (SLH_RUST_HW_UNROLL=1).
        (
            "slh_hw_unroll",
            f("hw-unroll")
                || (from_defines && rdef("SLH_RUST_HW_UNROLL").is_some_and(|v| v != "0")),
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

/// The switches the variant and the model's row of variants.txt set, in
/// order (later ones win): the variant's, then the model's. The variant:
/// `named` (SLH_RUST_VARIANT), else the model's, else smallft. The model:
/// SLH_RUST_MODEL (xtask sets it), none on the host.
fn variant_preset(named: &Option<String>) -> Vec<(String, String)> {
    println!("cargo::rerun-if-env-changed=SLH_RUST_MODEL");
    println!("cargo::rerun-if-changed=variants.txt");
    let table = include_str!("variants.txt");
    let rows: Vec<Vec<&str>> = table
        .lines()
        .map(|l| {
            l.split('#')
                .next()
                .unwrap()
                .split_whitespace()
                .collect::<Vec<_>>()
        })
        .filter(|w| !w.is_empty())
        .collect();
    let model = std::env::var("SLH_RUST_MODEL").ok();
    let model_row = model.as_deref().and_then(|m| {
        rows.iter()
            .find(|w| w[0] == "model" && w.get(1) == Some(&m))
    });
    if let (Some(m), None) = (&model, model_row) {
        panic!("variants.txt: no row for model {m}");
    }
    let variant = named
        .clone()
        .or_else(|| model_row.map(|w| w[2].to_string()))
        .unwrap_or_else(|| "smallft".to_string());
    let Some(var_row) = rows
        .iter()
        .find(|w| w[0] == "variant" && w.get(1) == Some(&variant.as_str()))
    else {
        panic!("SLH_RUST_VARIANT: no variant {variant} in variants.txt");
    };
    let pairs = |w: &[&str]| -> Vec<(String, String)> {
        w.iter()
            .map(|x| {
                let (n, v) = x
                    .split_once('=')
                    .unwrap_or_else(|| panic!("variants.txt: {x}"));
                (n.to_string(), v.to_string())
            })
            .collect()
    };
    let mut out = pairs(&var_row[3..]);
    if let Some(w) = model_row {
        out.extend(pairs(&w[3..]));
    }
    out
}
