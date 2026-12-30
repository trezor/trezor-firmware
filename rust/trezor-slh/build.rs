//! The effective build switches, derived from the features and, in the
//! firmware's build, from its defines (src/config.rs documents them).

fn main() {
    let f = |name: &str| {
        let var = format!("CARGO_FEATURE_{}", name.to_uppercase().replace('-', "_"));
        std::env::var_os(var).is_some()
    };
    // The firmware's build configures the signer by defines
    // (SLH_DEFINES_SECURE, read by core/embed/sec/slh/build.rs too):
    // SLH_SMALL=1 is `small`, SLH_MAX_* set the limits.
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
    // A countermeasure this signer does not have must not be asked for: a
    // build that names one stops, so none is believed on that is not there.
    for gone in [
        "SLH_REDUNDANCY",
        "SLH_FINAL_VERIFY",
        "SLH_MASK_OUTPUT",
        "SLH_WOTSC_FIRST",
        "SLH_FAULT_HARDENING",
        "SLH_HARDEN_INFECT",
        "SLH_HARDEN_COUNTS",
        "SLH_HARDEN_COPY",
        "SLH_HARDEN_POISON",
        "SLH_HARDEN_LOCKOUT",
        "SLH_COUNT_REFUSALS",
        "SLH_FAULT_STORE",
        "SLH_SHUFFLE_FORS",
        "SLH_SHUFFLE_WOTS",
        "SLH_SHUFFLE_LEAVES",
        "SLH_SHUFFLE_CHAINS",
        "SLH_SHUFFLE_SUBTREES",
        "SLH_TREE_RECHECK",
        "SLH_RANDOM_DELAYS",
    ] {
        assert!(
            define(gone).is_none(),
            "{gone}: this signer has no such switch (src/config.rs lists them)"
        );
    }
    // The firmware's signer (with `defines`): a variant and the model's row
    // of variants.txt fill in the SLH_RUST_* switches the defines leave
    // unset (that file says how; default smallft, whatever SLH_SMALL).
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
    // The firmware's defaults: the limits of 128s and SHRINCS (n 16, d 7,
    // k 14, heights 13, 35 chains) unless SLH_PROFILE_SECURE=full; the
    // defines above override them.
    let profile = f("defines") && std::env::var("SLH_PROFILE_SECURE").map_or(true, |p| p != "full");
    let pick = |full: usize, prof: usize| if profile { prof } else { full };
    // The full limits cover the four schemes (128s, SHRINCS, Bonsai,
    // leanSPHINCS-160); the profile's 128s and SHRINCS.
    let n = limit("SLH_MAX_N", pick(20, 16));
    let max_d = limit("SLH_MAX_D", 7);
    let max_k = limit("SLH_MAX_K", pick(18, 14));
    // The schemes and the HASH peripheral backend: the features, or with
    // `defines` the firmware's switches.
    let from_defines = f("defines");
    println!("cargo::rerun-if-env-changed=SLH_PROFILE_SECURE");
    let full = std::env::var("SLH_PROFILE_SECURE").is_ok_and(|p| p == "full");
    let have = |feature: &str, name: &str, default: bool| {
        f(feature) || (from_defines && define(name).map_or(default, |v| v != "0"))
    };
    let shrincs = have("shrincs", "SLH_HAVE_SHRINCS", true);
    let bonsai = have("bonsai", "SLH_HAVE_BONSAI", false);
    let leansphincs160 = have("leansphincs160", "SLH_HAVE_LEANSPHINCS160", full);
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
    // SK.seed and SK.prf: n bytes, 32 in leanSPHINCS-160 (the full limits
    // cover it whatever the features).
    let sk = if leansphincs160 || n > 16 { 32 } else { n };
    let out = std::path::Path::new(&std::env::var("OUT_DIR").unwrap()).join("limits.rs");
    std::fs::write(
        out,
        format!(
            "/// Largest hash output n.\npub const MAX_N: usize = {n};\n\
             /// Largest SK.seed / SK.prf (leanSPHINCS: 32 bytes).\npub const MAX_SK: usize = {sk};\n\
             /// Most hypertree layers (128s: 7).\npub const MAX_D: usize = {max_d};\n\
             /// Most FORS trees (Bonsai: 18).\n\
             pub const MAX_K: usize = {max_k};\n\
             /// Largest tree height, hypertree layer or FORS (leanSPHINCS-160: 20).\n\
             pub const MAX_TREE_H: usize = {};\n\
             /// Most WOTS chains (Bonsai: 53).\npub const MAX_WOTS_LEN: usize = {};\n\
             /// Bytes of each unit's SHA-256 the redundant computation keeps\n\
             /// (SLH_UNIT_SHA_LEN; lib.rs says why 8).\n\
             pub const UNIT_SHA_LEN: usize = {};\n",
            limit("SLH_MAX_TREE_H", pick(20, 13)),
            limit("SLH_MAX_WOTS_LEN", pick(53, 35)),
            limit("SLH_UNIT_SHA_LEN", 8),
        ),
    )
    .unwrap();
    // A production build (the firmware's `production`) signs redundantly
    // only: require-redundant defaults to on, and lib.rs stops a build that
    // has it off or has no redundancy.
    let production = f("production");
    // The countermeasures: the features, or with `defines` the firmware's
    // switches (src/config.rs lists the names and defaults).
    let cm = |feature: &str| -> bool {
        let (name, default) = match feature {
            "verify" => ("SLH_HAVE_VERIFY", true),
            "redundant" => ("SLH_HAVE_REDUNDANT", true),
            "require-redundant" => ("SLH_REQUIRE_REDUNDANT", production),
            "r-twice" => ("SLH_R_TWICE", true),
            "r-thrice" => ("SLH_R_THRICE", true),
            "decode-twice" => ("SLH_DECODE_TWICE", true),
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
    // R derived again where a set it matters for is built (a small
    // hypertree: Bonsai, leanSPHINCS-160).
    let r_twice = redundant && cm("r-twice") && (bonsai || leansphincs160);
    let cfgs = [
        ("slh_small", small),
        ("slh_verify", cm("verify")),
        ("slh_redundant", redundant),
        ("slh_require_redundant", cm("require-redundant")),
        ("slh_production", production),
        ("slh_r_twice", r_twice),
        // A third time in pass 2's first step (its inputs are r-twice's).
        ("slh_r_thrice", r_twice && cm("r-thrice")),
        ("slh_decode_twice", cm("decode-twice")),
        ("slh_memory_check", cm("memory-check")),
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
        ("slh_stm32_hash", stm32_hash),
        // Per primitive: SLH_RUST_EXTERN=1 shares SHA-256 and Keccak (BLAKE2
        // stays the crate's: the shim through trezor-crypto's streaming API
        // is slower); SLH_RUST_EXTERN_SHA256/_KECCAK/_BLAKE2 set each.
        ("slh_extern_sha256", ext("SLH_RUST_EXTERN_SHA256", true)),
        ("slh_extern_keccak", ext("SLH_RUST_EXTERN_KECCAK", true)),
        // leanSPHINCS-160's one-block hashes on the image's Thumb-2 Keccak, on
        // the device, unless SLH_KECCAK_NATIVE_THASH=0.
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
        // SLH_RUST_HW_FORS_TREE=1.
        (
            "slh_hw_fors_tree",
            !small
                || f("hw-fors-tree")
                || (from_defines && rdef("SLH_RUST_HW_FORS_TREE").is_some_and(|v| v != "0")),
        ),
        // The parameter-set features only the enabled schemes need: with
        // `trim` (SLH_RUST_TRIM=1) the rest is not compiled and is_valid
        // refuses such sets.
        ("slh_wotsc", !trim || bonsai || leansphincs160),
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
