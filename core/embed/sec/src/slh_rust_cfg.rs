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
        ("slh_rust_shrincs", on("slh_shrincs")),
        ("slh_rust_bonsai", on("slh_bonsai")),
        ("slh_rust_leansphincs160", on("slh_leansphincs160")),
        ("slh_rust_leansphincs128", on("slh_leansphincs128")),
        ("slh_rust_p128f", on("slh_p128f")),
        // Bonsai's and leanSPHINCS-160's trees on SHA-256 (SLH_HAVE_SHA2HW_SETS=1).
        ("slh_rust_sha2hw_sets", on("slh_sha2hw_sets")),
        // Starknet L1's BLAKE2s (SLH_HASH_BLAKE2S=1 in the defines).
        ("slh_rust_blake2s", on("slh_hash_blake2s")),
        // SLH-DSA-SHAKE-128s (trezor-slh's `shake`, a cargo feature: this
        // package's slh_rust_shake turns it on).
        ("slh_rust_shake", cfg!(feature = "slh_rust_shake")),
        ("slh_rust_have_verify", on("slh_verify")),
        // SRAM2's ECC flags (sec/slh/stm32u5/slh_memory_ecc.c, built where
        // this is set: slh/build.rs).
        ("slh_rust_ecc", slh_rust_ecc()),
        ("slh_rust_hw", (hw || model) && on("slh_stm32_hash")),
        ("slh_rust_hw_model", model && on("slh_stm32_hash")),
        // SLH_RUST_HW_STATS=1: the HASH backend timed per slot (DWT).
        (
            "slh_rust_hw_stats",
            hw && on("slh_stm32_hash")
                && std::env::var("SLH_DEFINES_SECURE")
                    .is_ok_and(|d| d.split_whitespace().any(|x| x == "SLH_RUST_HW_STATS=1")),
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

/// The glue reads SRAM2's ECC flags where slh/build.rs builds
/// stm32u5/slh_memory_ecc.c: the STM32U5's secure worlds on hardware (the
/// host glue's crate has none of these features).
fn slh_rust_ecc() -> bool {
    cfg!(feature = "secure_mode")
        && cfg!(feature = "kernel_mode")
        && cfg!(feature = "mcu_stm32u5")
        && cfg!(not(feature = "emulator"))
        && !std::env::var("SLH_DEFINES_SECURE")
            .is_ok_and(|d| d.split_whitespace().any(|x| x == "SLH_MEMORY_CHECK=0"))
}

/// Writes OUT_DIR/slh_rust_gen.rs: the glue (template: sec/src/slh_rust.rs)
/// as a module, its cfgs resolved from trezor-slh's switches
/// (DEP_TREZOR_SLH_*). hw: the HASH peripheral is there; model: the engine
/// model stands in; room: the C signer's session room is shared.
fn slh_rust_generate(template: &str, hw: bool, model: bool, room: bool) {
    println!("cargo::rerun-if-changed={template}");
    let src = std::fs::read_to_string(template).unwrap();
    let defines = std::env::var("SLH_DEFINES_SECURE").unwrap_or_default();
    let def = |x: &str| defines.split_whitespace().any(|d| d == x);
    // The template's inner attributes go on the module.
    let (attrs, body) = {
        let start = src.find("#![allow(").unwrap();
        let end = start + src[start..].find(")]").unwrap() + 2;
        (
            src[start + 2..end].to_string(),
            format!("{}{}", &src[..start], &src[end..]),
        )
    };
    let mut b: String = body
        .lines()
        .filter(|l| !l.starts_with("//!"))
        .map(|l| format!("{l}\n"))
        .collect();
    let on = |c: &str| {
        std::env::var(format!("DEP_TREZOR_SLH_{}", c.to_uppercase())).is_ok_and(|v| v == "1")
    };
    let stm = on("slh_stm32_hash");
    let cfgs = [
        ("slh_rust_shrincs", on("slh_shrincs")),
        ("slh_rust_bonsai", on("slh_bonsai")),
        ("slh_rust_leansphincs160", on("slh_leansphincs160")),
        ("slh_rust_leansphincs128", on("slh_leansphincs128")),
        ("slh_rust_p128f", on("slh_p128f")),
        // Bonsai's and leanSPHINCS-160's trees on SHA-256 (SLH_HAVE_SHA2HW_SETS=1).
        ("slh_rust_sha2hw_sets", on("slh_sha2hw_sets")),
        ("slh_rust_blake2s", on("slh_hash_blake2s")),
        ("slh_rust_shake", cfg!(feature = "slh_rust_shake")),
        ("slh_rust_have_verify", on("slh_verify")),
        ("slh_rust_ecc", slh_rust_ecc()),
        ("slh_rust_hw_model", model && stm),
        (
            "slh_rust_hw_stats",
            hw && stm && def("SLH_RUST_HW_STATS=1"),
        ),
        ("slh_rust_hw", (hw || model) && stm),
        ("slh_rust_min", def("SLH_RUST_GLUE=min")),
        // The C signer's session room, shared (sec/slh/build.rs:
        // SLH_SHARED_SESSIONS; never the host glue).
        ("slh_rust_room", room),
    ];
    for (c, v) in cfgs {
        // Word-bounded: slh_rust_hw is a prefix of slh_rust_hw_model.
        let mut out = String::new();
        let mut rest = b.as_str();
        while let Some(i) = rest.find(c) {
            let after = rest[i + c.len()..].chars().next();
            let before = rest[..i].chars().last();
            let word = |ch: Option<char>| ch.is_some_and(|ch| ch.is_alphanumeric() || ch == '_');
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
    let out = format!("/// The Rust signer's glue.\n#{attrs}\npub mod slh_rust_single {{\n{b}\n}}\n");
    let dir = std::path::PathBuf::from(std::env::var("OUT_DIR").unwrap());
    std::fs::write(dir.join("slh_rust_gen.rs"), out).unwrap();
}
