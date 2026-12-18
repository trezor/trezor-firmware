use xbuild::{CLibrary, CompileAttrs, Result};

// SPHINCS-family signer (SLH-DSA) with pluggable hash backends, and the
// benchmark entry point the firmware's benchmark app reaches through a
// syscall (and an smcall on secmon models).
//
// The signer runs only in secmon (profile "128s_shrincs", slh_config.h),
// built where the sec crate has the slh_signer feature; the emulator, one
// world, runs every set. The kernel has no signer: it gets the header and
// forwards the syscall to secmon. The coreapp gets the header and the
// syscall stub.
pub fn def_module(lib: &mut CLibrary) -> Result<()> {
    // Where the signer runs: secmon (slh_signer), the emulator, or the
    // coreapp of a model without secmon. A secmon model's kernel only
    // forwards the calls (syscall_verifiers.c) and its coreapp has the
    // syscall stub; another model's kernel has nothing of it.
    let in_app = !cfg!(feature = "kernel_mode")
        && !cfg!(feature = "secmon_layout")
        && !cfg!(feature = "emulator");
    let signer = cfg!(feature = "slh_signer") || cfg!(feature = "emulator") || in_app;
    if cfg!(feature = "kernel_mode") && !signer && !cfg!(feature = "secmon_layout") {
        return Ok(());
    }
    lib.add_include("slh/inc");
    lib.add_define("USE_SLH_BENCH", Some("1"));
    if !signer {
        return Ok(());
    }
    if in_app {
        // Unprivileged: software backends only, no HASH peripheral, no
        // interrupt masking, no cycle counter.
        lib.add_define("SLH_IN_APP", Some("1"));
    }
    // The world the signer runs in reads the _SECURE variables (secmon, the
    // coreapp of a model without secmon).
    let signer_world = cfg!(feature = "secure_mode") || in_app;

    // The world's profile (slh_config.h): its project's feature, or
    // SLH_PROFILE_SECURE / SLH_PROFILE_NONSECURE = 128s_shrincs,
    // all_but_128f or full. E.g. a kernel as specialised as secmon
    // (128s_shrincs), to compare the same code in SRAM5 and SRAM2.
    let profile_var = if signer_world {
        "SLH_PROFILE_SECURE"
    } else {
        "SLH_PROFILE_NONSECURE"
    };
    println!("cargo::rerun-if-env-changed={profile_var}");
    let profile = match std::env::var(profile_var) {
        Ok(p) => p,
        Err(_) if cfg!(feature = "slh_profile_128s_shrincs") => "128s_shrincs".into(),
        Err(_) if cfg!(feature = "slh_profile_all_but_128f") => "all_but_128f".into(),
        // The coreapp as secmon: the full profile's cycle profile needs the
        // privileged cycle counter.
        Err(_) if in_app => "128s_shrincs".into(),
        Err(_) => "full".into(),
    };
    match profile.as_str() {
        "128s_shrincs" => lib.add_define("SLH_PROFILE_128S_SHRINCS", None),
        "all_but_128f" => lib.add_define("SLH_PROFILE_ALL_BUT_128F", None),
        "full" => {}
        other => color_eyre::eyre::bail!("{profile_var}: unknown SLH profile {other:?}"),
    }
    // Every SLH define of this world, undone in the kernel instances.
    let mut world_defines: Vec<String> = vec![
        "SLH_PROFILE_128S_SHRINCS".into(),
        "SLH_PROFILE_ALL_BUT_128F".into(),
    ];

    // Experiments (core/tools/slh_experiments.py): extra defines from the
    // environment, e.g. SLH_DEFINES_SECURE="SLH_MAX_N=20 SLH_HAVE_DRAFTS=1"
    // for the secure world only (secmon, or the kernel of a model without
    // secmon); SLH_DEFINES for both. See slh_config.h.
    let world = if signer_world {
        "SLH_DEFINES_SECURE"
    } else {
        "SLH_DEFINES_NONSECURE"
    };
    // The HASH digests in C unless SLH_HW_C=0 (slh_hash_sha2_hw.c).
    // A later definition of a name replaces an earlier one, so a variant
    // can turn off what its base turns on.
    let mut hw_in_c = true;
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
        world_defines.push(name.clone());
        if name == "SLH_HW_C" {
            hw_in_c = value.as_deref() != Some("0");
        }
        lib.add_define(name, value.as_deref());
    }

    // Same flags as the crypto library.
    let attrs = CompileAttrs::new()
        .with_flag("-ftrivial-auto-var-init=zero")
        .with_flag("-ffreestanding");

    const SOURCES: [&str; 9] = [
        "slh_hash.c",
        "bench/slh_bench_sha2.c",
        "slh_hash_keccak.c",
        "slh_hash_blake2.c",
        "slh_wots.c",
        "slh_sign.c",
        "slh_shrincs.c",
        "bench/slh_bench.c",
        "bench/slh_secure_bench.c",
    ];
    lib.add_sources_in_dir_with_attrs("slh", SOURCES, Some(attrs.clone()));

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

    // Measurements: narrowly parametrized copies of the signer in the
    // kernel beside the generic one (slh_kernel_instances), e.g.
    // SLH_KERNEL_INSTANCES="128s:SLH_MAX_D=7 ...;bonsai:SLH_MAX_N=20 ...",
    // instance i (from 1, in this order) reached with i in the benchmark
    // operation's SLH_SECURE_INSTANCE_MASK bits.
    println!("cargo::rerun-if-env-changed=SLH_KERNEL_INSTANCES");
    if let Ok(spec) = std::env::var("SLH_KERNEL_INSTANCES") {
        if !cfg!(feature = "secure_mode") || cfg!(feature = "emulator") {
            slh_kernel_instances(lib, &spec, &world_defines, &attrs, &SOURCES)?;
        }
    }

    // SHA-2 on the STM32U5 HASH peripheral, C driver and Thumb-2 digests
    // (privileged code only).
    if cfg!(feature = "secure_mode")
        && cfg!(feature = "kernel_mode")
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
        lib.add_sources_in_dir_with_attrs(
            "slh",
            ["stm32u5/slh_hash_sha2_hw.c"],
            Some(hw_attrs.clone()),
        );
        // The context restore (sha2-hw-ctx, -exact): benchmark code.
        lib.add_sources_in_dir_with_attrs("slh", ["bench/slh_bench_sha2_hw_ctx.c"], Some(hw_attrs));
        lib.add_sources_in_dir("slh", ["tests/slh_hw_context_probe.c"]);
    }

    Ok(())
}

// The identifiers the SLH sources define or use with the slh_ or shrincs_
// prefix (not macros), renamed per instance so its copy links beside the
// generic signer.
fn slh_identifiers(dir: &std::path::Path) -> Result<Vec<String>> {
    use std::collections::BTreeSet;
    let mut files = vec![];
    for sub in ["", "bench", "inc/sec"] {
        for entry in std::fs::read_dir(dir.join(sub))? {
            let path = entry?.path();
            let ext = path.extension().and_then(|e| e.to_str()).unwrap_or("");
            if ext == "c" || ext == "h" {
                files.push(path);
            }
        }
    }
    let (mut ids, mut macros) = (BTreeSet::new(), BTreeSet::new());
    for path in files {
        let text = std::fs::read_to_string(&path)?;
        for line in text.lines() {
            let t = line.trim_start();
            if let Some(rest) = t.strip_prefix("#define") {
                let name: String = rest
                    .trim_start()
                    .chars()
                    .take_while(|c| c.is_ascii_alphanumeric() || *c == '_')
                    .collect();
                macros.insert(name);
            }
        }
        let bytes = text.as_bytes();
        let mut i = 0;
        while i < bytes.len() {
            let c = bytes[i];
            if c.is_ascii_alphabetic() || c == b'_' {
                let start = i;
                while i < bytes.len() && (bytes[i].is_ascii_alphanumeric() || bytes[i] == b'_') {
                    i += 1;
                }
                let word = &text[start..i];
                if word.starts_with("slh_") || word.starts_with("shrincs_") {
                    ids.insert(word.to_string());
                }
            } else {
                i += 1;
            }
        }
    }
    Ok(ids.into_iter().filter(|id| !macros.contains(id)).collect())
}

fn slh_kernel_instances(
    lib: &mut CLibrary,
    spec: &str,
    world_defines: &[String],
    attrs: &CompileAttrs,
    sources: &[&str],
) -> Result<()> {
    use std::fmt::Write as _;
    let dir = std::path::PathBuf::from(std::env::var("CARGO_MANIFEST_DIR")?).join("slh");
    let out = std::path::PathBuf::from(std::env::var("OUT_DIR")?).join("slh_instances");
    std::fs::create_dir_all(&out)?;
    let ids = slh_identifiers(&dir)?;
    let mut dispatch = String::from(
        "// Generated by sec/slh/build.rs: the kernel's SLH instances.\n\
         #include <stddef.h>\n#include <stdint.h>\n#include <sec/slh_secure_bench.h>\n",
    );
    let mut cases = String::new();
    for (index, item) in spec.split(';').filter(|s| !s.trim().is_empty()).enumerate() {
        let (name, defs) = item.split_once(':').unwrap_or((item, ""));
        if defs.trim() == "-" {
            continue; // a copy left out of this build; the numbers stay
        }
        let tag: String = name
            .chars()
            .map(|c| if c.is_ascii_alphanumeric() { c } else { '_' })
            .collect();
        let suffix = format!("__i{}_{tag}", index + 1);
        let mut head = format!("// Instance {} ({name}), generated.\n", index + 1);
        let mut undefs: Vec<&str> = world_defines.iter().map(String::as_str).collect();
        undefs.push("SLH_BENCH_PARAMS");
        for def in defs.split_whitespace() {
            undefs.push(def.split('=').next().unwrap_or(def));
        }
        for name in undefs {
            writeln!(head, "#undef {name}")?;
        }
        writeln!(head, "#define SLH_PROFILE_128S_SHRINCS")?;
        writeln!(head, "#define SLH_HASH_KECCAK 0")?;
        writeln!(head, "#define SLH_INSTANCE {}", index + 1)?;
        for def in defs.split_whitespace() {
            match def.split_once('=') {
                Some((n, v)) => writeln!(head, "#undef {n}\n#define {n} {v}")?,
                None => writeln!(head, "#define {def}")?,
            }
        }
        for id in &ids {
            writeln!(head, "#define {id} {id}{suffix}")?;
        }
        for src in sources {
            let wrapper = out.join(format!("i{}_{}", index + 1, src.replace('/', "_")));
            let body = format!("{head}#include \"{}\"\n", dir.join(src).display());
            if std::fs::read_to_string(&wrapper).ok().as_deref() != Some(body.as_str()) {
                std::fs::write(&wrapper, body)?;
            }
            lib.add_source_with_attrs(&wrapper, Some(attrs.clone()));
        }
        writeln!(
            dispatch,
            "uint32_t slh_bench_local{suffix}(uint32_t, uint32_t, uint32_t, uint8_t *, size_t);"
        )?;
        writeln!(
            cases,
            "    case {}: return slh_bench_local{suffix}(op, variant, params, work, len);",
            index + 1
        )?;
    }
    write!(
        dispatch,
        "\nuint32_t slh_bench_instance(uint32_t op, uint32_t variant, uint32_t params,\n\
         \x20                           uint8_t *work, size_t len) {{\n\
         \x20 uint32_t index = (op & SLH_SECURE_INSTANCE_MASK) >> SLH_SECURE_INSTANCE_SHIFT;\n\
         \x20 op &= ~SLH_SECURE_INSTANCE_MASK;\n\
         \x20 switch (index) {{\n{cases}    default: return 0;\n  }}\n}}\n"
    )?;
    let dispatcher = out.join("slh_instances.c");
    if std::fs::read_to_string(&dispatcher).ok().as_deref() != Some(dispatch.as_str()) {
        std::fs::write(&dispatcher, &dispatch)?;
    }
    lib.add_source_with_attrs(&dispatcher, Some(attrs.clone()));
    lib.add_define("SLH_KERNEL_INSTANCES", Some("1"));
    Ok(())
}
