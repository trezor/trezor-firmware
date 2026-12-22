use xbuild::{CLibrary, CompileAttrs, Result};

// The SLH signer (README.md) and its benchmark entry point. It runs in one
// world: secmon where the model has it (the kernel only forwards the
// syscall), the kernel of a model without secmon that opts in
// (slh_kernel_signer, on the HASH peripheral), else the coreapp; the
// emulator runs every set.
pub fn def_module(lib: &mut CLibrary) -> Result<()> {
    // Where the signer runs: secmon (slh_signer), the emulator, the kernel
    // (slh_kernel_signer), or the coreapp of a model without secmon. A
    // secmon or kernel-signer model's coreapp has the syscall stub; a secmon
    // model's kernel forwards the calls (syscall_verifiers.c); another
    // model's kernel has nothing of it.
    let kernel_signer = cfg!(feature = "slh_kernel_signer")
        && !cfg!(feature = "secmon_layout")
        && !cfg!(feature = "emulator");
    let in_app = !cfg!(feature = "kernel_mode")
        && !cfg!(feature = "secmon_layout")
        && !cfg!(feature = "emulator")
        && !kernel_signer;
    let in_kernel = kernel_signer && cfg!(feature = "kernel_mode");
    let signer = cfg!(feature = "slh_signer") || cfg!(feature = "emulator") || in_app || in_kernel;
    if cfg!(feature = "kernel_mode") && !signer && !cfg!(feature = "secmon_layout") {
        return Ok(());
    }
    lib.add_include("slh/inc");
    lib.add_define("USE_SLH_BENCH", Some("1"));
    // SLH_RUST=0 in SLH_DEFINES_SECURE: without it (the footprint's base).
    let rust_off = std::env::var("SLH_DEFINES_SECURE")
        .is_ok_and(|d| d.split_whitespace().any(|x| x == "SLH_RUST=0"));
    if cfg!(feature = "slh_rust") && cfg!(feature = "secure_mode") && !rust_off {
        // The Rust signer's variants in this world's dispatcher.
        if cfg!(feature = "slh_rust_multi") {
            // Several instances (SLH_RUST_MULTI=1, sec/src/slh_rust_cfg.rs).
            lib.add_define("SLH_RUST_MULTI", Some("1"));
            // slh_rust_instances.h: the instances built (sec/build.rs).
            lib.add_include(std::env::var("OUT_DIR").unwrap());
        }
        lib.add_define("SLH_RUST", Some("1"));
    }
    if kernel_signer {
        // Both worlds: the kernel runs the signer, the coreapp calls it.
        lib.add_define("USE_SLH_KERNEL_SIGNER", Some("1"));
    }
    if !signer {
        return Ok(());
    }
    if in_app {
        // Unprivileged: software backends only, no HASH peripheral, no
        // interrupt masking, no cycle counter.
        lib.add_define("SLH_IN_APP", Some("1"));
    }
    // The world the signer runs in reads the _SECURE variables (secmon, a
    // kernel signer, the coreapp of a model without secmon).
    let signer_world = cfg!(feature = "secure_mode") || in_app;

    // The world's profile (slh_config.h): its project's feature, or
    // SLH_PROFILE_SECURE / SLH_PROFILE_NONSECURE = 128s_shrincs or full.
    let profile_var = if signer_world {
        "SLH_PROFILE_SECURE"
    } else {
        "SLH_PROFILE_NONSECURE"
    };
    println!("cargo::rerun-if-env-changed={profile_var}");
    let profile = match std::env::var(profile_var) {
        Ok(p) => p,
        Err(_) if cfg!(feature = "slh_profile_128s_shrincs") => "128s_shrincs".into(),
        // The coreapp and a kernel signer as secmon.
        Err(_) if in_app || in_kernel => "128s_shrincs".into(),
        Err(_) => "full".into(),
    };
    match profile.as_str() {
        "128s_shrincs" => lib.add_define("SLH_PROFILE_128S_SHRINCS", None),
        "full" => {}
        other => color_eyre::eyre::bail!("{profile_var}: unknown SLH profile {other:?}"),
    }
    // Defines from the environment (slh_config.h): SLH_DEFINES for every
    // world, SLH_DEFINES_SECURE for the signer's, SLH_DEFINES_NONSECURE for
    // the other, e.g. SLH_DEFINES_SECURE="SLH_SMALL=1".
    let world = if signer_world {
        "SLH_DEFINES_SECURE"
    } else {
        "SLH_DEFINES_NONSECURE"
    };
    // A later definition of a name replaces an earlier one, so a variant
    // can turn off what its base turns on.
    let mut defines: Vec<(String, Option<String>)> = Vec::new();
    for var in ["SLH_DEFINES", world] {
        println!("cargo::rerun-if-env-changed={var}");
        if let Ok(defs) = std::env::var(var) {
            for def in defs.split_whitespace() {
                let (name, value) = match def.split_once('=') {
                    Some((n, v)) => (n.to_string(), Some(v.to_string())),
                    None => (def.to_string(), None),
                };
                defines.retain(|(n, _)| *n != name);
                defines.push((name, value));
            }
        }
    }
    for (name, value) in &defines {
        lib.add_define(name, value.as_deref());
    }

    // Same flags as the crypto library.
    let attrs = CompileAttrs::new()
        .with_flag("-ftrivial-auto-var-init=zero")
        .with_flag("-ffreestanding");

    const SOURCES: [&str; 12] = [
        "slh_hash.c",
        "bench/slh_bench_sha2.c",
        "bench/slh_bench_sha2_small.c",
        "slh_hash_keccak.c",
        "slh_wots.c",
        "slh_signer.c",
        "slh_shrincs.c",
        "slh_bonsai.c",
        "slh_eip8504.c",
        "slh_eip8141.c",
        "bench/slh_bench.c",
        "bench/slh_secure_bench.c",
    ];
    lib.add_sources_in_dir_with_attrs("slh", SOURCES, Some(attrs.clone()));
    if cfg!(feature = "slh_rust") && cfg!(feature = "secure_mode") {
        // The image's primitives for the Rust signer (SLH_RUST_EXTERN=1);
        // unreferenced otherwise, so not linked.
        lib.add_sources_in_dir_with_attrs("slh", ["slh_rust_prims.c"], Some(attrs.clone()));
        if cfg!(not(feature = "emulator")) {
            // The Rust signer's assembly (SLH_RUST_ASM_*); unreferenced
            // otherwise.
            lib.add_sources_in_dir("slh", ["slh_rust_asm.S"]);
        }
    }

    // Hash code that gains from -O2 builds at -O2 (fast) or -Os
    // (SLH_SMALL=1): the BLAKE2 backend here, the HASH driver below. The
    // Keccak backend spends its time in ML-DSA's permutation and gains
    // nothing.
    let define_is = |name: &str, value: &str| {
        defines
            .iter()
            .any(|(n, v)| n == name && v.as_deref() == Some(value))
    };
    let opt = if define_is("SLH_SMALL", "1") {
        "-Os"
    } else {
        "-O2"
    };
    lib.add_sources_in_dir_with_attrs(
        "slh",
        ["slh_hash_blake2.c"],
        Some(attrs.clone().with_flag(opt)),
    );

    // Local benchmarking only (eth/ORIGIN.md, not in the repository):
    // SLH_KECCAK_ETH=1 runs the SHAKE and Keccak permutation on the vendored
    // Thumb-2 Keccak-f[1600].
    if defines
        .iter()
        .any(|(n, v)| n == "SLH_KECCAK_ETH" && v.as_deref() != Some("0"))
    {
        lib.add_sources_in_dir_with_attrs("slh", ["eth/eth_keccak.c"], Some(attrs.clone()));
        if cfg!(not(feature = "emulator")) {
            lib.add_sources_in_dir("slh", ["eth/keccak_thumb2.S"]);
        }
    }

    // Where ML-DSA is linked (mldsa-native), SHAKE reuses its Keccak-f[1600]
    // instead of a second one; SLH_KECCAK_MLDSA=0 in the defines keeps
    // trezor-crypto's.
    if (cfg!(feature = "mldsa44") || cfg!(feature = "mcu_attestation"))
        && !defines
            .iter()
            .any(|(n, _)| n == "SLH_KECCAK_MLDSA" || n == "SLH_KECCAK_ETH")
    {
        lib.add_define("SLH_KECCAK_MLDSA", Some("1"));
    }

    // SLH_FAULT_STORE=1: the detection count in the Optiga's monotonic
    // counter, where the signer's world drives the Optiga.
    if define_is("SLH_FAULT_STORE", "1")
        && cfg!(feature = "secure_mode")
        && cfg!(feature = "optiga")
        && cfg!(not(feature = "emulator"))
    {
        lib.add_sources_in_dir_with_attrs("slh", ["slh_fault_store_optiga.c"], Some(attrs.clone()));
    }

    // SHA-2 on the STM32U5 HASH peripheral (privileged code only), unless
    // the defines turn it off (SLH_HASH_SHA2_HW=0: the software backends,
    // to measure them). At -Os the driver keeps loop state on the stack and
    // is slower.
    if cfg!(feature = "secure_mode")
        && cfg!(feature = "kernel_mode")
        && cfg!(feature = "hash_processor")
        && cfg!(feature = "mcu_stm32u5")
        && cfg!(not(feature = "emulator"))
        && !define_is("SLH_HASH_SHA2_HW", "0")
    {
        lib.add_define("SLH_HASH_SHA2_HW", Some("1"));
        lib.add_sources_in_dir_with_attrs(
            "slh",
            ["stm32u5/slh_hash_sha2_hw.c"],
            Some(attrs.with_flag(opt)),
        );
        if cfg!(feature = "slh_rust_multi") {
            // The small C signer next to the image's own, every global
            // renamed slh_small_* (slh/small/, SLH_SMALL=1, -Os).
            lib.add_sources_in_dir_with_attrs(
                "slh",
                [
                    "small/slh_hash.c",
                    "small/slh_bench_sha2.c",
                    "small/slh_bench_sha2_small.c",
                    "small/slh_hash_keccak.c",
                    "small/slh_wots.c",
                    "small/slh_signer.c",
                    "small/slh_shrincs.c",
                    "small/slh_bonsai.c",
                    "small/slh_eip8504.c",
                    "small/slh_eip8141.c",
                    "small/slh_bench.c",
                    "small/slh_secure_bench.c",
                    "small/slh_hash_blake2.c",
                    "small/slh_hash_sha2_hw.c",
                ],
                Some(
                    CompileAttrs::new()
                        .with_flag("-ftrivial-auto-var-init=zero")
                        .with_flag("-ffreestanding")
                        .with_flag("-Os"),
                ),
            );
        }
    }

    Ok(())
}
