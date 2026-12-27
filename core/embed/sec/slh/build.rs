use xbuild::{CLibrary, CompileAttrs, Result};

// The SLH signer (README.md) and its benchmark entry point. It runs in one
// world: secmon where the model has it (the kernel only forwards the
// syscall), the kernel of a model without secmon that opts in
// (slh_kernel_signer, on the HASH peripheral), else the coreapp; the
// emulator runs every set.
// Where the signer runs: secmon (slh_signer), the emulator, the kernel
// (slh_kernel_signer), or the coreapp of a model without secmon. A
// secmon or kernel-signer model's coreapp has the syscall stub; a secmon
// model's kernel forwards the calls (syscall_verifiers.c); another
// model's kernel has nothing of it.
// (kernel_signer, in_app, in_kernel, signer: this world runs it)
fn worlds() -> (bool, bool, bool, bool) {
    let kernel_signer = cfg!(feature = "slh_kernel_signer")
        && !cfg!(feature = "secmon_layout")
        && !cfg!(feature = "emulator");
    let in_app = !cfg!(feature = "kernel_mode")
        && !cfg!(feature = "secmon_layout")
        && !cfg!(feature = "emulator")
        && !kernel_signer;
    let in_kernel = kernel_signer && cfg!(feature = "kernel_mode");
    let signer = cfg!(feature = "slh_signer") || cfg!(feature = "emulator") || in_app || in_kernel;
    (kernel_signer, in_app, in_kernel, signer)
}

/// Whether this build has the Rust signer next to the C one (`slh_rust`):
/// in the world that runs the signer on a device (secmon, a kernel signer,
/// the coreapp of a model with neither), unless SLH_RUST=0 in
/// SLH_DEFINES_SECURE (the footprint's base). Every benchmark build has the
/// feature; the worlds that only call the signer, and the emulator, leave
/// the glue out (sec/build.rs: `slh_rust_off`).
pub fn rust_here() -> bool {
    let rust_off = std::env::var("SLH_DEFINES_SECURE")
        .is_ok_and(|d| d.split_whitespace().any(|x| x == "SLH_RUST=0"));
    cfg!(feature = "slh_rust") && worlds().3 && !cfg!(feature = "emulator") && !rust_off
}

/// Whether the C sessions and the Rust signer's share one room
/// (SLH_SHARED_SESSIONS): an image with the Rust signer.
pub fn rust_room() -> bool {
    rust_here()
}

pub fn def_module(lib: &mut CLibrary) -> Result<()> {
    let (kernel_signer, in_app, in_kernel, signer) = worlds();
    if cfg!(feature = "kernel_mode") && !signer && !cfg!(feature = "secmon_layout") {
        return Ok(());
    }
    lib.add_include("slh/inc");
    lib.add_define("USE_SLH_BENCH", Some("1"));
    if rust_here() {
        // The Rust signer's variants in this world's dispatcher.
        lib.add_define("SLH_RUST", Some("1"));
        if rust_room() {
            // One room for the C sessions and the Rust signer's, defined by
            // the glue (sec/src/slh_rust.rs) with the C sessions' size from
            // these bindings.
            lib.add_define("SLH_SHARED_SESSIONS", Some("1"));
            lib.add_rust_bindings_ex("slh_sessions", |builder| {
                Ok(builder
                    .header("slh/bench/slh_secure_sessions.h")
                    .allowlist_type("slh_c_sessions")
                    .opaque_type("slh_c_sessions"))
            })?;
        }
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
                // Only the signer's own switches: the defines are public (the
                // headers' sizes follow them in every library that includes
                // them), so anything else would reach every downstream C
                // library (PRODUCTION=0, say).
                if !name.starts_with("SLH_") {
                    color_eyre::eyre::bail!("{var}: {name} is not an SLH_ define");
                }
                defines.retain(|(n, _)| *n != name);
                defines.push((name, value));
            }
        }
    }
    for (name, value) in &defines {
        lib.add_define(name, value.as_deref());
    }

    // Same flags as the crypto library; on the device no FP registers: with
    // FPCCR.TS clear a non-secure interrupt that preempts a step sees S0-S31
    // unchanged, and GCC otherwise uses d8 as a 64-bit temporary (gaps.md,
    // G20: only the public tree index today, nothing tomorrow).
    let mut attrs = CompileAttrs::new()
        .with_flag("-ftrivial-auto-var-init=zero")
        .with_flag("-ffreestanding");
    if !cfg!(feature = "emulator") {
        attrs = attrs.with_flag("-mgeneral-regs-only");
    }

    const SOURCES: [&str; 12] = [
        "slh_hash.c",
        "bench/slh_bench_sha2.c",
        "bench/slh_bench_sha2_small.c",
        "slh_hash_keccak.c",
        "slh_wots.c",
        "slh_signer.c",
        "slh_shrincs.c",
        "slh_bonsai.c",
        "slh_leansphincs128.c",
        "slh_leansphincs160.c",
        "bench/slh_bench.c",
        "bench/slh_secure_bench.c",
    ];
    lib.add_sources_in_dir_with_attrs("slh", SOURCES, Some(attrs.clone()));
    if rust_here() {
        // The image's primitives for the Rust signer (SLH_RUST_EXTERN=1);
        // unreferenced otherwise, so not linked.
        lib.add_sources_in_dir_with_attrs("slh", ["slh_rust_prims.c"], Some(attrs.clone()));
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

    // The Keccak-f[1600] implementations (slh_hash_keccak.c): the build's
    // choice, and with SLH_KECCAK_RUNTIME=1 (benchmark builds) every one
    // available, selectable by variant. The default is mldsa-native's
    // permutation, the fastest measured (Safe 7, leanSPHINCS-160 signing:
    // 10.9 s, against 12.3 s for the XKCP and hardware-wallet-benchmark
    // assembly and 16.9 s for trezor-crypto's): where ML-DSA is linked,
    // SHAKE and Keccak reuse ML-DSA's (SLH_KECCAK_MLDSA=1, SHAKE through
    // its sponge too); elsewhere its permutation is compiled alone (3.5 KB).
    // A define names another (SLH_KECCAK_MLDSA=0: trezor-crypto's).
    let runtime = define_is("SLH_KECCAK_RUNTIME", "1");
    let device = cfg!(not(feature = "emulator"));
    let mldsa_linked = cfg!(feature = "mldsa44") || cfg!(feature = "mcu_attestation");
    let chosen = defines
        .iter()
        .any(|(n, _)| n == "SLH_KECCAK_MLDSA" || n == "SLH_KECCAK_XKCP" || n == "SLH_KECCAK_ETH");
    if mldsa_linked && !chosen {
        lib.add_define("SLH_KECCAK_MLDSA", Some("1"));
    }
    let perm_mldsa = !chosen || define_is("SLH_KECCAK_MLDSA", "1");
    if perm_mldsa {
        lib.add_define("SLH_KECCAK_PERM_MLDSA", Some("1"));
    }
    // mldsa-native's permutation where ML-DSA is not linked: compiled alone
    // under ML-DSA's names, with its SHAKE when the SHAKE backend is to use
    // it (SLH_KECCAK_MLDSA=1).
    let mldsa_alone = !mldsa_linked && (perm_mldsa || runtime);
    if mldsa_alone {
        const MLDSA: &str = "../../vendor/mldsa-native/mldsa";
        let mut srcs = vec!["src/fips202/keccakf1600.c"];
        if define_is("SLH_KECCAK_MLDSA", "1") {
            srcs.push("src/fips202/fips202.c");
        }
        lib.add_sources_in_dir_with_attrs(
            MLDSA,
            srcs,
            Some(
                attrs
                    .clone()
                    .with_include(MLDSA)
                    .with_flag("-DMLD_CONFIG_NAMESPACE_PREFIX=mldsa")
                    .with_flag("-DMLD_CONFIG_NO_RANDOMIZED_API=1")
                    .with_flag("-DMLD_CONFIG_REDUCE_RAM=1")
                    .with_flag("-O2"),
            ),
        );
    }
    if mldsa_linked || mldsa_alone {
        lib.add_define("SLH_KECCAK_HAVE_MLDSA", Some("1"));
    }
    // XKCP's ARMv7-M assembly (xkcp/, public domain), on the device only.
    let xkcp = device && (define_is("SLH_KECCAK_XKCP", "1") || runtime);
    // leanSPHINCS-160's one-block F, H and WOTS+C hashes on a bit-interleaved
    // Thumb-2 Keccak (slh_keccak_bi_thumb2.S), on the device unless
    // SLH_KECCAK_NATIVE_THASH=0; the signer takes them where the build has
    // leanSPHINCS-160 (slh_config.h), the linker drops them elsewhere.
    let native_thash = device && !define_is("SLH_KECCAK_NATIVE_THASH", "0");
    if xkcp || native_thash {
        // The lane interleaving both use (XKCP's, CC0).
        lib.add_sources_in_dir_with_attrs(
            "slh",
            ["slh_keccak_xkcp.c"],
            Some(attrs.clone().with_flag(opt)),
        );
    }
    if xkcp {
        lib.add_sources_in_dir_with_attrs(
            "slh",
            ["xkcp/KeccakP-1600-armv7m-24rounds.s"],
            Some(attrs.clone().with_flag(opt)),
        );
        lib.add_define("SLH_KECCAK_HAVE_XKCP", Some("1"));
    }
    if native_thash {
        lib.add_sources_in_dir_with_attrs(
            "slh",
            ["slh_keccak_bi_thumb2.S"],
            Some(attrs.clone().with_flag(opt)),
        );
        lib.add_define("SLH_KECCAK_HAVE_BI", Some("1"));
    }
    // hardware-wallet-benchmark's Thumb-2 Keccak (eth/: no licence, not in
    // the repository; eth/fetch.sh downloads it), on the device only.
    if device && (define_is("SLH_KECCAK_ETH", "1") || runtime) {
        println!("cargo::rerun-if-changed=slh/eth/keccak.c");
        if std::path::Path::new("slh/eth/keccak.c").exists() {
            lib.add_sources_in_dir_with_attrs(
                "slh",
                ["eth/eth_keccak.c", "eth/keccak_thumb2.S"],
                Some(attrs.clone().with_flag(opt).with_flag("-w")),
            );
            lib.add_define("SLH_KECCAK_HAVE_ETH", Some("1"));
        } else if define_is("SLH_KECCAK_ETH", "1") {
            panic!("SLH_KECCAK_ETH=1: run core/embed/sec/slh/eth/fetch.sh first");
        } else {
            println!("cargo::warning=SLH_KECCAK_RUNTIME: no eth/ Keccak (eth/fetch.sh)");
        }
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

    // SRAM2's ECC flags over a signature (slh_memory_begin and
    // slh_memory_errors; weak no-ops elsewhere): the secure worlds on the
    // STM32U5, where RAMCFG is reachable.
    if cfg!(feature = "secure_mode")
        && cfg!(feature = "kernel_mode")
        && cfg!(feature = "mcu_stm32u5")
        && cfg!(not(feature = "emulator"))
        && !define_is("SLH_MEMORY_CHECK", "0")
    {
        lib.add_sources_in_dir_with_attrs("slh", ["stm32u5/slh_memory_ecc.c"], Some(attrs.clone()));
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
    }

    Ok(())
}
