use xbuild::{CLibrary, CompileAttrs, Result};

// SPHINCS-family signer (SLH-DSA) with pluggable hash backends, and the
// benchmark entry point the firmware's benchmark app reaches through a
// syscall (and an smcall on secmon models).
//
// A signer runs in the kernel and in secmon, each built with its own
// profile (slh_config.h): secmon "128s_shrincs", the kernel
// "all_but_128f", the emulator every set; the kernel hands secmon what it
// lacks. The HASH-peripheral backends only where the secure world is:
// secmon, the kernel of a model without secmon. The coreapp gets the
// header and the syscall stub.
pub fn def_module(lib: &mut CLibrary) -> Result<()> {
    lib.add_include("slh/inc");
    lib.add_define("USE_SLH_BENCH", Some("1"));

    if !cfg!(feature = "secure_mode") && !cfg!(feature = "kernel_mode") {
        return Ok(());
    }

    // The world's profile (slh_config.h): its project's feature, or
    // SLH_PROFILE_SECURE / SLH_PROFILE_NONSECURE = 128s_shrincs,
    // all_but_128f or full. E.g. a kernel as specialised as secmon
    // (128s_shrincs), to compare the same code in SRAM5 and SRAM2.
    let profile_var = if cfg!(feature = "secure_mode") {
        "SLH_PROFILE_SECURE"
    } else {
        "SLH_PROFILE_NONSECURE"
    };
    println!("cargo::rerun-if-env-changed={profile_var}");
    let profile = match std::env::var(profile_var) {
        Ok(p) => p,
        Err(_) if cfg!(feature = "slh_profile_128s_shrincs") => "128s_shrincs".into(),
        Err(_) if cfg!(feature = "slh_profile_all_but_128f") => "all_but_128f".into(),
        Err(_) => "full".into(),
    };
    match profile.as_str() {
        "128s_shrincs" => lib.add_define("SLH_PROFILE_128S_SHRINCS", None),
        "all_but_128f" => lib.add_define("SLH_PROFILE_ALL_BUT_128F", None),
        "full" => {}
        other => color_eyre::eyre::bail!("{profile_var}: unknown SLH profile {other:?}"),
    }

    // Experiments (core/tools/slh_experiments.py): extra defines from the
    // environment, e.g. SLH_DEFINES_SECURE="SLH_MAX_N=20 SLH_HAVE_DRAFTS=1"
    // for the secure world only (secmon, or the kernel of a model without
    // secmon); SLH_DEFINES for both. See slh_config.h.
    let world = if cfg!(feature = "secure_mode") {
        "SLH_DEFINES_SECURE"
    } else {
        "SLH_DEFINES_NONSECURE"
    };
    // The HASH digests in C unless SLH_HW_C=0 (slh_hash_sha2_hw.c).
    let mut hw_in_c = true;
    for var in ["SLH_DEFINES", world] {
        println!("cargo::rerun-if-env-changed={var}");
        if let Ok(defs) = std::env::var(var) {
            for def in defs.split_whitespace() {
                match def.split_once('=') {
                    Some((name, value)) => {
                        if name == "SLH_HW_C" {
                            hw_in_c = value != "0";
                        }
                        lib.add_define(name, Some(value))
                    }
                    None => lib.add_define(def, None),
                }
            }
        }
    }

    // Same flags as the crypto library.
    let attrs = CompileAttrs::new()
        .with_flag("-ftrivial-auto-var-init=zero")
        .with_flag("-ffreestanding");

    lib.add_sources_in_dir_with_attrs(
        "slh",
        [
            "slh_hash.c",
            "slh_hash_sha2.c",
            "slh_hash_keccak.c",
            "slh_hash_blake2.c",
            "slh_wots.c",
            "slh_sign.c",
            "slh_shrincs.c",
            "bench/slh_bench.c",
            "bench/slh_secure_bench.c",
        ],
        Some(attrs.clone()),
    );

    // SHA-2 on the STM32U5 HASH peripheral, C driver and Thumb-2 digests.
    if cfg!(feature = "secure_mode")
        && cfg!(feature = "hash_processor")
        && cfg!(feature = "mcu_stm32u5")
        && cfg!(not(feature = "emulator"))
    {
        lib.add_define("SLH_HASH_SHA2_HW", Some("1"));
        // The digests in C (slh_hash_sha2_hw.c), or with SLH_HW_C=0 in
        // assembly (slh_hw_chain_thumb2.S). The driver builds at -O2: at the
        // firmware's -Os the C keeps loop state on the stack and is 16 to
        // 30% slower. SLH_HW_CFLAGS replaces the -O2 (empty: -Os).
        if !hw_in_c {
            lib.add_sources_in_dir("slh", ["stm32u5/slh_hw_chain_thumb2.S"]);
        }
        println!("cargo::rerun-if-env-changed=SLH_HW_CFLAGS");
        let hw_flags = std::env::var("SLH_HW_CFLAGS").unwrap_or_else(|_| "-O2".into());
        let mut hw_attrs = attrs;
        for flag in hw_flags.split_whitespace() {
            hw_attrs = hw_attrs.with_flag(flag);
        }
        lib.add_sources_in_dir_with_attrs("slh", ["stm32u5/slh_hash_sha2_hw.c"], Some(hw_attrs));
        lib.add_sources_in_dir("slh", ["tests/slh_hw_context_probe.c"]);
    }

    Ok(())
}
