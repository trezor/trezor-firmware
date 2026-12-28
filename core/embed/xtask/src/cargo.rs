use std::process;

use anyhow::{Context, Result, ensure};
use owo_colors::OwoColorize;

use crate::args::{BuildArgs, Project, TestArgs};
use crate::options::ResolvedBuildArgs;
use crate::{artifacts, features, helpers, memusage, postbuild, prebuild};

pub fn build(args: BuildArgs) -> Result<()> {
    let resolved_args = ResolvedBuildArgs::from_build_args(&args)?;

    let arm_coreapp_args = arm_coreapp_to_build(&resolved_args)?;
    if resolved_args.skip_arm_coreapp {
        artifacts::check_arm_coreapp(&resolved_args)?;
    }
    if let Some(arm_args) = &arm_coreapp_args {
        build_impl(arm_args.clone(), false)?;
    }

    build_impl(resolved_args.clone(), false)?;

    if let Some(arm_args) = &arm_coreapp_args {
        artifacts::collect_arm_coreapp(arm_args)?;
    }

    if resolved_args.storage_insecure_testing_mode {
        println!(
            "{}",
            "STORAGE_INSECURE_TESTING_MODE enabled, DO NOT USE"
                .yellow()
                .bold()
        );
    }

    Ok(())
}

pub fn clippy(args: BuildArgs) -> Result<()> {
    let resolved_args = ResolvedBuildArgs::from_build_args(&args)?;
    run_cargo_subcommand("clippy", &resolved_args)
}

pub fn check(args: BuildArgs) -> Result<()> {
    let resolved_args = ResolvedBuildArgs::from_build_args(&args)?;
    run_cargo_subcommand("check", &resolved_args)
}

pub fn test(args: TestArgs) -> Result<()> {
    for package in &args.packages {
        let mut cmd = process::Command::new("cargo");

        if args.miri {
            cmd.arg("miri");
        }
        cmd.arg("test")
            .args(["--package", package])
            .args(["--features", "test"])
            .args(
                args.features
                    .iter()
                    .flat_map(|f| ["--features", f.as_str()]),
            )
            .arg("--")
            .arg("--test-threads=1")
            .arg("--nocapture")
            .args(args.filter.iter())
            .env("SCM_REVISION", helpers::git_revision()?)
            .current_dir(helpers::workspace_dir()?);

        println!("xtask: Running test on `{}`", &package);
        println!("{}", command_args_to_string(&cmd).bold().dimmed());

        let status = cmd.status().context("Failed to spawn `cargo test`")?;

        ensure!(
            status.success(),
            "`cargo test` failed with status: {status}"
        );
    }

    Ok(())
}

pub fn clean() -> Result<()> {
    let status = process::Command::new("cargo")
        .arg("clean")
        .current_dir(helpers::workspace_dir()?)
        .status()
        .context("Failed to spawn `cargo clean`")?;

    ensure!(
        status.success(),
        "`cargo clean` failed with status: {status}",
    );

    Ok(())
}

pub fn fmt() -> Result<()> {
    let status = process::Command::new("cargo")
        .arg("fmt")
        .current_dir(helpers::workspace_dir()?)
        .status()
        .context("Failed to spawn `cargo fmt`")?;

    ensure!(status.success(), "`cargo fmt` failed with status: {status}",);

    Ok(())
}

/// The ARM firmware to build with `args`: an ARM emulator runs its coreapp,
/// built here too so that it always matches the emulator, unless
/// `--skip-arm-coreapp` reuses the one built before.
fn arm_coreapp_to_build(args: &ResolvedBuildArgs) -> Result<Option<ResolvedBuildArgs>> {
    ensure!(
        args.arm_emu || !args.skip_arm_coreapp,
        "--skip-arm-coreapp needs --arm-emu"
    );
    Ok((args.arm_emu && !args.skip_arm_coreapp).then(|| arm_coreapp_args(args)))
}

/// Build arguments of the ARM firmware whose coreapp an ARM emulator build
/// runs: the emulator's options, but for the device, so with the Python
/// frozen in (a device coreapp has no filesystem) and without the
/// emulator-only ASAN and debug profile. It only ever runs in the emulator,
/// so it is a devel build (as app loading on devices needs, for now).
///
/// `arm_emu` stays set: on a device build, it marks the build behind an ARM
/// emulator, which publishes only the coreapp (see `collect_arm_coreapp()`),
/// none of the device's artifacts.
fn arm_coreapp_args(args: &ResolvedBuildArgs) -> ResolvedBuildArgs {
    ResolvedBuildArgs {
        emulator: false,
        frozen: true,
        asan: false,
        debug: false,
        bootloader_devel: !args.production,
        ..args.clone()
    }
}

/// The project `args` embeds, to build first: none for emulators, which have
/// no separate kernel, nor for the ARM firmware behind an ARM emulator, which
/// embeds no kernel (the emulator's kernel is native).
fn dependency_to_build(args: &ResolvedBuildArgs) -> Result<Option<Project>> {
    if args.emulator || args.arm_emu {
        return Ok(None);
    }
    args.project.dependency(args.model)
}

fn build_impl(args: ResolvedBuildArgs, is_dependency: bool) -> Result<()> {
    // Recursively build dependencies (Firmware -> Kernel -> Secmon)
    if let Some(dependency) = dependency_to_build(&args)? {
        build_impl(
            ResolvedBuildArgs {
                project: dependency,
                ..args.clone()
            },
            true,
        )?;
    }

    // Prebuild steps
    if matches!(args.project, Project::Firmware) {
        prebuild::update_templates()?;
        prebuild::update_translations()?;
    }

    // Build the project
    run_cargo_subcommand("build", &args)?;

    let elf = helpers::elf_path(&args)?;

    if !args.emulator {
        let use_dev_keys = args.bootloader_devel || !args.production;

        let model_config = args.model.config()?;

        // For hardware targets, we need to convert the ELF file into a raw
        // binary before signing it.
        let bin = postbuild::elf_to_bin(&elf, args.project, &model_config, use_dev_keys)?;

        // Sign the binary except for those that don't have headers
        if !matches!(args.project, Project::Boardloader | Project::Kernel) {
            postbuild::sign_binary(&bin, args.project, &model_config, use_dev_keys)?;
        }

        if args.project == Project::Firmware {
            let firwmare_cc_json = bin.with_extension("cc.json");
            let kernel_cc_json = bin.with_file_name("kernel").with_extension("cc.json");
            let secmon_cc_json = bin.with_file_name("secmon").with_extension("cc.json");

            postbuild::merge_compile_commands(
                &[&secmon_cc_json, &kernel_cc_json, &firwmare_cc_json],
                &firwmare_cc_json,
            )?;
        }

        let is_kernel = matches!(args.project, Project::Kernel);
        let is_secmon = matches!(args.project, Project::Secmon);
        // Copy the final binary to the `pub` directory
        if !(is_kernel || (is_secmon && is_dependency) || args.arm_emu) {
            let version_file = helpers::get_version_file(args.project)?;
            let infix =
                (matches!(args.project, Project::Firmware) && args.btc_only).then_some("btconly");
            postbuild::publish_artifact(
                &bin,
                args.project,
                args.model,
                &version_file,
                None,
                infix,
            )?;
        }
    }

    // Copy build artifacts (ELF, map files) to the `artifacts` directory
    // (not of the ARM firmware behind an ARM emulator, see above)
    if args.emulator || !args.arm_emu {
        artifacts::collect_artifacts(&args, is_dependency)?;
    }

    // Print memory usage
    if !args.emulator && !is_dependency {
        let mapfile = elf
            .with_file_name(args.project.binary_name())
            .with_extension("map");
        memusage::print_memusage(&mapfile)?;
    }

    Ok(())
}

fn run_cargo_subcommand(subcommand: &str, args: &ResolvedBuildArgs) -> Result<()> {
    let mut cmd = process::Command::new("cargo");

    cmd.arg(subcommand).current_dir(helpers::workspace_dir()?);

    features::configure_cargo(args, &mut cmd)
        .context(format!("Failed to construct {} command", subcommand))?;

    let project_name = format!("{:?}", args.project).to_lowercase();
    println!("xtask: Running {} on `{}`", subcommand, project_name);
    println!("{}", command_args_to_string(&cmd).bold().dimmed());

    let status = cmd
        .status()
        .context(format!("Failed to spawn `cargo {}`", subcommand))?;

    ensure!(
        status.success(),
        "`cargo {subcommand}` failed with status: {status}"
    );

    Ok(())
}

fn command_args_to_string(cmd: &process::Command) -> String {
    let mut parts = vec![cmd.get_program().to_string_lossy().into_owned()];
    parts.extend(cmd.get_args().map(|arg| arg.to_string_lossy().into_owned()));
    parts.join(" ")
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::args::Model;

    fn firmware(emulator: bool, arm_emu: bool) -> ResolvedBuildArgs {
        ResolvedBuildArgs {
            project: Project::Firmware,
            model: Model::T3W1,
            emulator,
            arm_emu,
            ..ResolvedBuildArgs::default()
        }
    }

    #[test]
    fn arm_emu_builds_its_coreapp_unless_skipped() {
        assert!(
            arm_coreapp_to_build(&firmware(true, false))
                .unwrap()
                .is_none()
        );

        let coreapp = arm_coreapp_to_build(&firmware(true, true))
            .unwrap()
            .unwrap();
        assert!(coreapp.arm_emu && !coreapp.emulator);

        let skipped = ResolvedBuildArgs {
            skip_arm_coreapp: true,
            ..firmware(true, true)
        };
        assert!(arm_coreapp_to_build(&skipped).unwrap().is_none());

        let without_arm_emu = ResolvedBuildArgs {
            skip_arm_coreapp: true,
            ..firmware(true, false)
        };
        assert!(arm_coreapp_to_build(&without_arm_emu).is_err());
    }

    #[test]
    fn arm_coreapp_embeds_no_kernel() {
        // a device firmware embeds the kernel, the ARM emulator's doesn't
        assert_eq!(
            dependency_to_build(&firmware(false, false)).unwrap(),
            Some(Project::Kernel)
        );
        let coreapp = arm_coreapp_args(&firmware(true, true));
        assert_eq!(dependency_to_build(&coreapp).unwrap(), None);
        assert_eq!(dependency_to_build(&firmware(true, true)).unwrap(), None);
    }
}
