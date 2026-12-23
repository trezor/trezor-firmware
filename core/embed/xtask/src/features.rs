use std::io::IsTerminal;
use std::{env, io, process};

use anyhow::{Result, bail};

use crate::options::ResolvedBuildArgs;
use crate::{config, helpers};

#[derive(Debug)]
pub struct ResolvedBuildFeatures {
    pub features: Vec<String>,
    pub target_triple: Option<String>,
    pub board_header: String,
}

/// Resolves cargo features and target triple from the provided build
/// arguments.
///
/// Option-dependent features come from the `[build-options]` table of the
/// project's project.toml; board- and model-intrinsic features come from the
/// model/board TOML configs filtered by the project's `uses` list. Only
/// features tied to build mechanics (model selection, emulator, asan) are
/// added directly here.
pub fn resolve_features(args: &ResolvedBuildArgs) -> Result<ResolvedBuildFeatures> {
    if args.production {
        if args.storage_insecure_testing_mode {
            bail!("storage_insecure_testing_mode cannot be used in production builds");
        }
        if args.disable_optiga {
            bail!("disable_optiga cannot be used in production builds");
        }
        if args.disable_tropic {
            bail!("disable_tropic cannot be used in production builds");
        }
    }

    let mut features: Vec<String> = vec![args.model.feature_name()];

    if args.emulator {
        features.push("emulator".into());
    }

    let project_config = config::ProjectConfig::load(args.project)?;

    for activated in project_config.options.resolve(args) {
        features.push(activated.feature);
    }

    let model_config = args.model.config()?;

    let board_id = args
        .board
        .clone()
        .unwrap_or_else(|| model_config.default_board.clone());

    let board_def = config::resolve_board_definition(
        &model_config,
        &board_id,
        &project_config,
        args.project,
        args.emulator,
    )?;

    // Remove features that are disabled by command-line flags.
    let mut board_features = board_def.features;
    if args.disable_optiga {
        board_features.retain(|f| f != "optiga");
    }
    if args.disable_tropic {
        board_features.retain(|f| f != "tropic");
    }
    features.extend(board_features);

    Ok(ResolvedBuildFeatures {
        features,
        target_triple: helpers::target_triple(args)?,
        board_header: board_def.board_header,
    })
}

/// Resolves `CARGO_TERM_COLOR` to `always`/`never` for the spawned Cargo.
///
/// Build scripts see only pipes (Cargo captures their output), so `xtask` -
/// the last process attached to the real terminal - decides for them; `xbuild`
/// reads the result to color C compiler diagnostics. An explicit
/// `always`/`never` in the environment is left alone (the child inherits it).
fn forward_color_choice(cmd: &mut process::Command) {
    let explicit = env::var("CARGO_TERM_COLOR").is_ok_and(|v| v == "always" || v == "never");
    if explicit {
        return;
    }

    // https://no-color.org
    let color = if env::var_os("NO_COLOR").is_some_and(|v| !v.is_empty()) {
        "never"
    // https://bixense.com/clicolors
    } else if io::stderr().is_terminal()
        || env::var_os("CLICOLOR_FORCE").is_some_and(|v| !v.is_empty() && v != "0")
    {
        "always"
    } else {
        "never"
    };

    cmd.env("CARGO_TERM_COLOR", color);
}

/// Configures a cargo command with the appropriate arguments and features.
pub fn configure_cargo(args: &ResolvedBuildArgs, cmd: &mut process::Command) -> Result<()> {
    let resolved = resolve_features(args)?;
    let mut rebuild_std = false;

    cmd.args(["--package", args.project.package_name()]);
    cmd.args(["--features", &resolved.features.join(",")]);
    cmd.args(["--profile", args.cargo_profile_name()]);
    cmd.env("TREZOR_BOARD_HEADER", &resolved.board_header);
    cmd.env("SCM_REVISION", helpers::git_revision()?);

    if args.cargo_profile_name() == "release" {
        // Required by panic-immediate-abort in the release profile
        rebuild_std = true;
    }

    if let Some(triple) = &resolved.target_triple {
        cmd.args(["--target", triple]);
    }

    if args.emit_memory_analysis {
        // See https://nnethercote.github.io/perf-book/type-sizes.html#measuring-type-sizes for more details
        // Also adds an ELF section with Rust functions' stack sizes. See:
        // - https://doc.rust-lang.org/nightly/unstable-book/compiler-flags/emit-stack-sizes.html
        // - https://blog.japaric.io/stack-analysis/
        // - https://github.com/japaric/stack-sizes/
        //
        // Use --config instead of RUSTFLAGS env so that rustflags in .cargo/config.toml
        // are not overridden (RUSTFLAGS env has higher precedence and replaces
        // them entirely).
        cmd.args([
            "--config",
            "build.rustflags=[\"-Zprint-type-sizes\", \"-Zemit-stack-sizes\"]",
        ]);
    }

    if args.emulator && args.asan {
        // -Zsanitizer=address is a rustc flag passed via RUSTFLAGS.
        //
        // Without an explicit --target, cargo compiles proc-macros and the firmware in
        // the same pass and RUSTFLAGS leaks into proc-macro crates, causing
        // "can't find crate" errors. `helpers::target_triple` therefore selects
        // the host triple for ASAN builds (passed above), which makes cargo
        // separate the host (proc-macros / build scripts) and target (firmware)
        // compilation units, so RUSTFLAGS only reaches the firmware crates.
        cmd.args([
            "--config",
            "build.rustflags=[\"-Zsanitizer=address\", \"-Clink-arg=-lgcc_s\"]",
        ]);

        // Rebuild standard library to be compiled with sanitizer instrumentation
        rebuild_std = true;
    }

    // The Rust SLH signer (benchmark builds: rust/trezor-slh in the world
    // that runs the signer, secmon, a kernel signer or the coreapp) is
    // optimized on its own, the rest of the image unchanged: SLH_RUST_OPT
    // (0, 1, 2, 3, s, z), else its variant's opt-level
    // (rust/trezor-slh/variants.txt: SLH_RUST_VARIANT in SLH_DEFINES_SECURE,
    // else the model's row, else smallft at z); the variant `none`: 3 in a
    // fast build and "s" in a small one (SLH_SMALL=1), as the C signer's -O2
    // hot paths and -Os. Its build script reads the model's row too
    // (SLH_RUST_MODEL).
    if args.benchmark {
        let defines = std::env::var("SLH_DEFINES_SECURE").unwrap_or_default();
        let define = |name: &str| {
            defines
                .split_whitespace()
                .filter_map(|d| d.split_once('='))
                .filter(|(n, _)| *n == name)
                .next_back()
                .map(|(_, v)| v.to_string())
        };
        let model = args.model.model_id();
        cmd.env("SLH_RUST_MODEL", model);
        let table = std::fs::read_to_string(
            std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
                .join("../../../rust/trezor-slh/variants.txt"),
        )?;
        let rows: Vec<Vec<&str>> = table
            .lines()
            .map(|l| {
                l.split('#')
                    .next()
                    .unwrap_or("")
                    .split_whitespace()
                    .collect::<Vec<_>>()
            })
            .filter(|w| !w.is_empty())
            .collect();
        let variant = define("SLH_RUST_VARIANT")
            .or_else(|| {
                rows.iter()
                    .find(|w| w[0] == "model" && w.get(1) == Some(&model))
                    .and_then(|w| w.get(2).map(|v| v.to_string()))
            })
            .unwrap_or_else(|| "smallft".to_string());
        let Some(variant_opt) = rows
            .iter()
            .find(|w| w[0] == "variant" && w.get(1) == Some(&variant.as_str()))
            .and_then(|w| w.get(2).map(|o| o.to_string()))
        else {
            bail!("SLH_RUST_VARIANT: no variant {variant} in rust/trezor-slh/variants.txt");
        };
        let small = define("SLH_SMALL").is_some_and(|v| v == "1");
        let opt = match std::env::var("SLH_RUST_OPT") {
            Ok(o) if !o.is_empty() => o,
            _ if variant_opt != "-" => variant_opt,
            _ => (if small { "s" } else { "3" }).to_string(),
        };
        let value = match opt.as_str() {
            "0" | "1" | "2" | "3" => opt.clone(),
            "s" | "z" => format!("\"{opt}\""),
            _ => bail!("SLH_RUST_OPT: unknown opt-level {opt:?}"),
        };
        cmd.args([
            "--config",
            &format!("profile.release.package.trezor-slh.opt-level={value}"),
        ]);
        // SLH_RUST_SHAKE=1 in SLH_DEFINES_SECURE: the Rust signer with its
        // SHAKE256 backend, for SLH-DSA-SHAKE-128s (sec's slh_rust_shake;
        // the C side reads the define).
        if define("SLH_RUST_SHAKE").is_some_and(|v| v != "0")
            && matches!(
                args.project.package_name(),
                "secmon" | "kernel" | "firmware"
            )
        {
            cmd.args(["--features", "sec/slh_rust_shake"]);
        }
        // A multi-variant image (SLH_RUST_MULTI=1): the Rust signer in
        // several configurations (sec's slh_rust_multi), each package at its
        // opt-level from SLH_RUST_PKG_OPTS ("<package>=<level> ...").
        if std::env::var("SLH_RUST_MULTI").is_ok_and(|v| v == "1") {
            if args.project.package_name() == "secmon" {
                cmd.args(["--features", "sec/slh_rust_multi"]);
            }
            let opts = std::env::var("SLH_RUST_PKG_OPTS").unwrap_or_default();
            for (pkg, level) in opts.split_whitespace().filter_map(|x| x.split_once('=')) {
                let level = match level {
                    "0" | "1" | "2" | "3" => level.to_string(),
                    "s" | "z" => format!("\"{level}\""),
                    _ => bail!("SLH_RUST_PKG_OPTS: unknown opt-level {level:?}"),
                };
                cmd.args([
                    "--config",
                    &format!("profile.release.package.{pkg}.opt-level={level}"),
                ]);
            }
        }
    }

    if args.timings {
        cmd.arg("--timings");
    }

    if args.xbuild_trace {
        // Cargo does not pass its own verbosity on to build scripts, so
        // `xbuild` reads the request from the environment instead.
        cmd.env("XBUILD_TRACE", "1");
        // `-vv`, not `-v`: Cargo relays build script output only at the second
        // verbosity level, and would otherwise discard what `xbuild` logs.
        cmd.arg("-vv");
    } else if args.verbose {
        cmd.arg("--verbose");
    }

    if rebuild_std {
        cmd.arg("-Zbuild-std=core,alloc");
    }

    forward_color_choice(cmd);

    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::args::Project;

    #[test]
    fn rejects_insecure_storage_in_production_builds() {
        let args = ResolvedBuildArgs {
            production: true,
            storage_insecure_testing_mode: true,
            ..ResolvedBuildArgs::default()
        };

        let error = resolve_features(&args).unwrap_err();
        assert!(error.to_string().contains("production"));
    }

    #[test]
    fn rejects_disable_optiga_in_production_builds() {
        let args = ResolvedBuildArgs {
            production: true,
            disable_optiga: true,
            ..ResolvedBuildArgs::default()
        };

        let error = resolve_features(&args).unwrap_err();
        assert!(error.to_string().contains("production"));
    }

    #[test]
    fn rejects_disable_tropic_in_production_builds() {
        let args = ResolvedBuildArgs {
            production: true,
            disable_tropic: true,
            ..ResolvedBuildArgs::default()
        };

        let error = resolve_features(&args).unwrap_err();
        assert!(error.to_string().contains("production"));
    }

    #[test]
    fn ignores_options_the_project_does_not_map() {
        // prodtest doesn't map `disable-animation` (the package has no such
        // feature), so the option is ignored like any other unmapped option.
        let args = ResolvedBuildArgs {
            project: Project::Prodtest,
            frozen: true,
            pyopt: true,
            disable_animation: true,
            ..ResolvedBuildArgs::default()
        };

        let features = resolve_features(&args).unwrap().features;
        assert!(!features.contains(&"disable_animation".to_string()));
    }
}
