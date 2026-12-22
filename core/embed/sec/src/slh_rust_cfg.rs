// The Rust SLH signer glue's cfgs (sec/src/slh_rust.rs), from trezor-slh's
// switches (its build script's DEP_TREZOR_SLH_* metadata): included by
// sec/build.rs and the host glue's (sec/slh/tests/rust_glue/build.rs).
// hw: the HASH peripheral is there; model: the engine model stands in.
fn slh_rust_cfgs(hw: bool, model: bool) {
    println!("cargo::rerun-if-env-changed=SLH_DEFINES_SECURE");
    let on = |name: &str| {
        std::env::var(format!("DEP_TREZOR_SLH_{}", name.to_uppercase())).is_ok_and(|v| v == "1")
    };
    let cfgs = [
        (
            "slh_rust_xxl",
            std::env::var("DEP_TREZOR_SLH_SLH_DYN").is_ok_and(|v| v == "0"),
        ),
        ("slh_rust_shrincs", on("slh_shrincs")),
        ("slh_rust_bonsai", on("slh_bonsai")),
        ("slh_rust_eip8141", on("slh_eip8141")),
        ("slh_rust_eip8504", on("slh_eip8504")),
        ("slh_rust_have_verify", on("slh_verify")),
        ("slh_rust_hw", (hw || model) && on("slh_stm32_hash")),
        ("slh_rust_hw_model", model && on("slh_stm32_hash")),
        // SLH_RUST_HW_STATS=1: the HASH backend timed per slot (DWT).
        (
            "slh_rust_hw_stats",
            hw && on("slh_stm32_hash")
                && std::env::var("SLH_DEFINES_SECURE")
                    .is_ok_and(|d| d.split_whitespace().any(|x| x == "SLH_RUST_HW_STATS=1")),
        ),
        // SLH_RUST_ASM_WOTS=1 (or SLH_RUST_ASM=1): the HASH backend's WOTS
        // chains in assembly (sec/slh/slh_rust_asm.S), on the device.
        (
            "slh_rust_asm_wots",
            hw && on("slh_stm32_hash")
                && std::env::var("SLH_DEFINES_SECURE").is_ok_and(|d| {
                    d.split_whitespace()
                        .any(|x| x == "SLH_RUST_ASM_WOTS=1" || x == "SLH_RUST_ASM=1")
                }),
        ),
        // SLH_RUST_GLUE=min: a production-shaped glue (keygen, stepped
        // signing, verify), the rest refused, to measure the signer alone.
        (
            "slh_rust_min",
            std::env::var("SLH_DEFINES_SECURE")
                .is_ok_and(|d| d.split_whitespace().any(|x| x == "SLH_RUST_GLUE=min")),
        ),
        // SLH_RUST=0 in SLH_DEFINES_SECURE: the benchmark build without the
        // Rust signer (its footprint's base; slh/build.rs drops SLH_RUST).
        (
            "slh_rust_off",
            std::env::var("SLH_DEFINES_SECURE")
                .is_ok_and(|d| d.split_whitespace().any(|x| x == "SLH_RUST=0")),
        ),
    ];
    for (name, set) in cfgs {
        println!("cargo::rustc-check-cfg=cfg({name})");
        if set {
            println!("cargo::rustc-cfg={name}");
        }
    }
}

// The glue instances of a multi-variant benchmark image (SLH_RUST_MULTI=1:
// sec's slh_rust_multi): (name, trezor-slh package, its links key, asm,
// stats). The C side lists the same names in this order
// (slh_secure_bench.c, SLH_RUST_INSTANCES; core/src/apps/benchmark/slh.py).
const SLH_RUST_MULTI: &[(&str, &str, &str, bool, bool)] = &[
    ("lean", "trezor_slh_lean", "TREZOR_SLH_LEAN", false, false),
    ("ext", "trezor_slh_ext", "TREZOR_SLH_EXT", false, false),
    ("ext-asm", "trezor_slh_ext", "TREZOR_SLH_EXT", true, false),
    ("hotz", "trezor_slh_hotz", "TREZOR_SLH_HOTZ", false, false),
    ("o2", "trezor_slh_o2", "TREZOR_SLH_O2", false, false),
    (
        "smallft",
        "trezor_slh_smallft",
        "TREZOR_SLH_SMALLFT",
        false,
        false,
    ),
    (
        "smallft-asm",
        "trezor_slh_smallft",
        "TREZOR_SLH_SMALLFT",
        true,
        false,
    ),
    ("xxl", "trezor_slh_xxl", "TREZOR_SLH_XXL", false, false),
    ("ext-stats", "trezor_slh_ext", "TREZOR_SLH_EXT", false, true),
    (
        "smallft-stats",
        "trezor_slh_smallft",
        "TREZOR_SLH_SMALLFT",
        false,
        true,
    ),
    (
        "smallft-asm-cut",
        "trezor_slh_smallft_cut",
        "TREZOR_SLH_SMALLFT_CUT",
        true,
        false,
    ),
    (
        "ext-asm-cut",
        "trezor_slh_ext_cut",
        "TREZOR_SLH_EXT_CUT",
        true,
        false,
    ),
    (
        "hotz-asm-cut",
        "trezor_slh_hotz_cut",
        "TREZOR_SLH_HOTZ_CUT",
        true,
        false,
    ),
];

/// The instances an image builds: SLH_RUST_MULTI_SET (names, comma
/// separated), else the first ten (the rs9 set).
fn slh_rust_multi_set() -> Vec<usize> {
    println!("cargo::rerun-if-env-changed=SLH_RUST_MULTI_SET");
    match std::env::var("SLH_RUST_MULTI_SET") {
        Ok(set) if !set.is_empty() => set
            .split(',')
            .map(|n| {
                SLH_RUST_MULTI
                    .iter()
                    .position(|i| i.0 == n.trim())
                    .unwrap_or_else(|| panic!("SLH_RUST_MULTI_SET: no instance {n}"))
            })
            .collect(),
        _ => (0..10).collect(),
    }
}

/// Writes OUT_DIR/slh_rust_gen.rs: the glue (template: sec/src/slh_rust.rs)
/// as one module per instance, its cfgs resolved from the instance's
/// trezor-slh switches (DEP_<links>_*), its table exported as SLH_RUST_VT
/// (one instance) or SLH_RUST_VT_<n> (multi). hw: the HASH peripheral is
/// there; model: the engine model stands in.
fn slh_rust_generate(template: &str, hw: bool, model: bool, multi: bool) {
    println!("cargo::rerun-if-changed={template}");
    let src = std::fs::read_to_string(template).unwrap();
    let defines = std::env::var("SLH_DEFINES_SECURE").unwrap_or_default();
    let def = |x: &str| defines.split_whitespace().any(|d| d == x);
    // The template's inner attributes go on each module.
    let (attrs, body) = {
        let start = src.find("#![allow(").unwrap();
        let end = start + src[start..].find(")]").unwrap() + 2;
        (
            src[start + 2..end].to_string(),
            format!("{}{}", &src[..start], &src[end..]),
        )
    };
    let body: String = body
        .replace("#[unsafe(no_mangle)]\n", "")
        .lines()
        .filter(|l| !l.starts_with("//!"))
        .map(|l| format!("{l}\n"))
        .collect();
    let one = |n: usize, name: &str, krate: &str, links: &str, asm: bool, stats: bool| {
        let on = |c: &str| {
            std::env::var(format!("DEP_{links}_{}", c.to_uppercase())).is_ok_and(|v| v == "1")
        };
        let stm = on("slh_stm32_hash");
        let cfgs = [
            (
                "slh_rust_xxl",
                std::env::var(format!("DEP_{links}_SLH_DYN")).is_ok_and(|v| v == "0"),
            ),
            ("slh_rust_shrincs", on("slh_shrincs")),
            ("slh_rust_bonsai", on("slh_bonsai")),
            ("slh_rust_eip8141", on("slh_eip8141")),
            ("slh_rust_eip8504", on("slh_eip8504")),
            ("slh_rust_have_verify", on("slh_verify")),
            ("slh_rust_hw_model", model && stm),
            (
                "slh_rust_hw_stats",
                hw && stm && (stats || (!multi && def("SLH_RUST_HW_STATS=1"))),
            ),
            ("slh_rust_hw", (hw || model) && stm),
            (
                "slh_rust_asm_wots",
                hw && stm
                    && (asm || (!multi && (def("SLH_RUST_ASM_WOTS=1") || def("SLH_RUST_ASM=1")))),
            ),
            ("slh_rust_min", !multi && def("SLH_RUST_GLUE=min")),
        ];
        let mut b = body.clone();
        for (c, v) in cfgs {
            // Word-bounded: slh_rust_hw is a prefix of slh_rust_hw_model.
            let mut out = String::new();
            let mut rest = b.as_str();
            while let Some(i) = rest.find(c) {
                let after = rest[i + c.len()..].chars().next();
                let before = rest[..i].chars().last();
                let word =
                    |ch: Option<char>| ch.is_some_and(|ch| ch.is_alphanumeric() || ch == '_');
                out.push_str(&rest[..i]);
                if word(after) || word(before) {
                    out.push_str(c);
                } else {
                    out.push_str(if v { "all()" } else { "any()" });
                }
                rest = &rest[i + c.len()..];
            }
            out.push_str(rest);
            b = out;
        }
        let vt = if multi {
            format!("SLH_RUST_VT_{}", n)
        } else {
            "SLH_RUST_VT".to_string()
        };
        b = b.replace("SLH_RUST_VT_INSTANCE", &vt).replace(
            "const INSTANCE_ID: u32 = 1;",
            &format!("const INSTANCE_ID: u32 = {};", n + 1),
        );
        // The instance's package for every path (nested modules included).
        let alias = String::new();
        if krate != "trezor_slh" {
            b = b.replace("trezor_slh::", &format!("{krate}::"));
        }
        format!("/// The Rust signer instance {name}.\n#{attrs}\npub mod slh_rust_{} {{\n{alias}{b}\n}}\n", name.replace('-', "_"))
    };
    let mut out = String::new();
    // The C side's list of the instances built (slh_rust_instances.h).
    let mut have = String::from("// Generated by sec/build.rs (slh_rust_cfg.rs).\n");
    if multi {
        for n in slh_rust_multi_set() {
            let (name, krate, links, asm, stats) = SLH_RUST_MULTI[n];
            out.push_str(&one(n, name, krate, links, asm, stats));
            have.push_str(&format!("#define SLH_RUST_HAVE_{n} 1\n"));
        }
    } else {
        out.push_str(&one(0, "single", "trezor_slh", "TREZOR_SLH", false, false));
    }
    let dir = std::path::PathBuf::from(std::env::var("OUT_DIR").unwrap());
    std::fs::write(dir.join("slh_rust_gen.rs"), out).unwrap();
    std::fs::write(dir.join("slh_rust_instances.h"), &have).unwrap();
    // The host tests' copy at a fixed place (their C compile includes it).
    println!("cargo::rerun-if-env-changed=SLH_RUST_INSTANCES_COPY");
    if let Ok(copy) = std::env::var("SLH_RUST_INSTANCES_COPY") {
        std::fs::write(copy, &have).unwrap();
    }
}
