use xbuild::{CLibrary, CompileAttrs, Result};

// The SLH signer's benchmark entry point and what the signer
// (rust/trezor-slh, behind sec/src/slh_rust.rs) takes from the image. The
// signer runs in one world: secmon where the model has it (the kernel only
// forwards the syscall), the kernel of a model without secmon that opts in
// (slh_kernel_signer, on the HASH peripheral), else the coreapp. A secmon or
// kernel-signer model's coreapp has the syscall stub; a secmon model's
// kernel forwards the calls (syscall_verifiers.c); another model's kernel
// has nothing of it.
// (kernel_signer, in_app, signer: this world runs it)
fn worlds() -> (bool, bool, bool) {
    let kernel_signer = cfg!(feature = "slh_kernel_signer")
        && !cfg!(feature = "secmon_layout")
        && !cfg!(feature = "emulator");
    let in_app = !cfg!(feature = "kernel_mode")
        && !cfg!(feature = "secmon_layout")
        && !cfg!(feature = "emulator")
        && !kernel_signer;
    let in_kernel = kernel_signer && cfg!(feature = "kernel_mode");
    let signer = cfg!(feature = "slh_signer") || cfg!(feature = "emulator") || in_app || in_kernel;
    (kernel_signer, in_app, signer)
}

/// Whether this build has the signer (`slh_rust`): in the world that runs
/// it on a device (secmon, a kernel signer, the coreapp of a model with
/// neither), unless SLH_RUST=0 in SLH_DEFINES_SECURE (the footprint's base).
/// Every benchmark build has the feature; the worlds that only call the
/// signer, and the emulator, leave the glue out (sec/build.rs:
/// `slh_rust_off`), and the benchmark there offers nothing.
pub fn rust_here() -> bool {
    let rust_off = std::env::var("SLH_DEFINES_SECURE")
        .is_ok_and(|d| d.split_whitespace().any(|x| x == "SLH_RUST=0"));
    cfg!(feature = "slh_rust") && worlds().2 && !cfg!(feature = "emulator") && !rust_off
}

pub fn def_module(lib: &mut CLibrary) -> Result<()> {
    let (kernel_signer, in_app, signer) = worlds();
    if cfg!(feature = "kernel_mode") && !signer && !cfg!(feature = "secmon_layout") {
        return Ok(());
    }
    lib.add_include("slh/inc");
    lib.add_define("USE_SLH_BENCH", Some("1"));
    if rust_here() {
        // The signer is in this world: its dispatcher.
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
        // Unprivileged: no HASH peripheral, no system timer.
        lib.add_define("SLH_IN_APP", Some("1"));
    }
    // The world the signer runs in reads the _SECURE variables (secmon, a
    // kernel signer, the coreapp of a model without secmon).
    let signer_world = cfg!(feature = "secure_mode") || in_app;
    // Defines from the environment: SLH_DEFINES for every world,
    // SLH_DEFINES_SECURE for the signer's (the signer's own build reads it
    // too: rust/trezor-slh/build.rs), SLH_DEFINES_NONSECURE for the other,
    // e.g. SLH_DEFINES_SECURE="SLH_HAVE_BONSAI=1".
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
                // headers follow them in every library that includes them),
                // so anything else would reach every downstream C library
                // (PRODUCTION=0, say).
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

    // Same flags as the crypto library.
    let attrs = CompileAttrs::new()
        .with_flag("-ftrivial-auto-var-init=zero")
        .with_flag("-ffreestanding");

    // The benchmark's entry point; without the signer (the emulator,
    // SLH_RUST=0) it offers nothing and that is all of it.
    lib.add_sources_in_dir_with_attrs("slh", ["bench/slh_secure_bench.c"], Some(attrs.clone()));
    if !rust_here() {
        return Ok(());
    }
    // The image's primitives for the signer (SLH_RUST_EXTERN=1; unreferenced
    // otherwise, so not linked): trezor-crypto's compressions, and the
    // Keccak-f[1600] below.
    lib.add_sources_in_dir_with_attrs(
        "slh",
        ["slh_rust_prims.c", "slh_keccak.c"],
        Some(attrs.clone()),
    );

    let define_is = |name: &str, value: &str| {
        defines
            .iter()
            .any(|(n, v)| n == name && v.as_deref() == Some(value))
    };
    // The Keccak assembly's C wrappers at -O2, or -Os in a small build.
    let opt = if define_is("SLH_SMALL", "1") {
        "-Os"
    } else {
        "-O2"
    };

    // The Keccak-f[1600] implementations (slh_keccak.c): the build's
    // choice, and with SLH_KECCAK_RUNTIME=1 (benchmark builds) every one
    // available, selectable by variant. The default is mldsa-native's
    // permutation, the fastest measured (Safe 7, leanSPHINCS-160 signing:
    // 10.9 s, against 12.3 s for the XKCP and hardware-wallet-benchmark
    // assembly and 16.9 s for trezor-crypto's): where ML-DSA is linked, the
    // signer reuses ML-DSA's; elsewhere the permutation is compiled alone
    // (3.5 KB). A define names another (SLH_KECCAK_MLDSA=0:
    // trezor-crypto's).
    let runtime = define_is("SLH_KECCAK_RUNTIME", "1");
    let device = cfg!(not(feature = "emulator"));
    let mldsa_linked = cfg!(feature = "mldsa44") || cfg!(feature = "mcu_attestation");
    let chosen = defines
        .iter()
        .any(|(n, _)| n == "SLH_KECCAK_MLDSA" || n == "SLH_KECCAK_XKCP" || n == "SLH_KECCAK_ETH");
    let perm_mldsa = !chosen || define_is("SLH_KECCAK_MLDSA", "1");
    if perm_mldsa {
        lib.add_define("SLH_KECCAK_PERM_MLDSA", Some("1"));
    }
    // mldsa-native's permutation where ML-DSA is not linked: compiled alone
    // under ML-DSA's names.
    let mldsa_alone = !mldsa_linked && (perm_mldsa || runtime);
    if mldsa_alone {
        const MLDSA: &str = "../../vendor/mldsa-native/mldsa";
        lib.add_sources_in_dir_with_attrs(
            MLDSA,
            ["src/fips202/keccakf1600.c"],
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
    // leanSPHINCS-160 (rust/trezor-slh/build.rs: slh_keccak_bi), the linker
    // drops them elsewhere.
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

    // SRAM2's ECC flags over each operation of the signer (slh_memory_begin
    // and the rest, called by the glue: slh_rust_cfg.rs, slh_rust_ecc): the
    // secure worlds on the STM32U5, where RAMCFG is reachable.
    if cfg!(feature = "secure_mode")
        && cfg!(feature = "kernel_mode")
        && cfg!(feature = "mcu_stm32u5")
        && cfg!(not(feature = "emulator"))
        && !define_is("SLH_MEMORY_CHECK", "0")
    {
        lib.add_sources_in_dir_with_attrs("slh", ["stm32u5/slh_memory_ecc.c"], Some(attrs.clone()));
    }

    // SHA-2 on the STM32U5 HASH peripheral (privileged code only: the
    // signer's backend, hash::stm32_hash), unless the defines turn it off
    // (SLH_HASH_SHA2_HW=0: the software backend, to measure it). The define
    // tells the dispatcher to provide the peripheral's clock, and the HASH
    // driver that the signer drives the engine (hash_processor.c).
    if cfg!(feature = "secure_mode")
        && cfg!(feature = "kernel_mode")
        && cfg!(feature = "hash_processor")
        && cfg!(feature = "mcu_stm32u5")
        && cfg!(not(feature = "emulator"))
        && !define_is("SLH_HASH_SHA2_HW", "0")
    {
        lib.add_define("SLH_HASH_SHA2_HW", Some("1"));
    }

    Ok(())
}
