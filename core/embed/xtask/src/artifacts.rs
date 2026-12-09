use std::fs;
use std::os::unix;
use std::path::{Path, PathBuf};

use anyhow::{Context, Result, ensure};
use owo_colors::OwoColorize;

use crate::args::Project;
use crate::helpers;
use crate::options::ResolvedBuildArgs;

/// Returns whether a filesystem entry exists without following symlinks, so
/// broken symlinks are still treated as present and can be replaced.
fn path_entry_exists(path: &Path) -> Result<bool> {
    match fs::symlink_metadata(path) {
        Ok(_) => Ok(true),
        Err(err) if err.kind() == std::io::ErrorKind::NotFound => Ok(false),
        Err(err) => {
            Err(err).with_context(|| format!("Failed to read metadata for `{}`", path.display()))
        }
    }
}

/// Copies `src` to `dst` if `src` exists and is newer than `dst`.
fn copy_if_newer(src: &Path, dst: &Path) -> Result<bool> {
    if !path_entry_exists(src)? {
        return Ok(false);
    }

    if src.symlink_metadata()?.file_type().is_symlink() {
        let target = fs::read_link(src)?;
        if path_entry_exists(dst)? {
            fs::remove_file(dst).with_context(|| {
                format!("Failed to remove existing symlink `{}`", dst.display())
            })?;
        }
        unix::fs::symlink(&target, dst).with_context(|| {
            format!(
                "Failed to create symlink `{}` -> `{}`",
                dst.display(),
                target.display()
            )
        })?;
        return Ok(true);
    }

    if path_entry_exists(dst)? {
        let src_modified = src
            .metadata()
            .and_then(|m| m.modified())
            .context("Failed to read source mtime")?;
        let dst_modified = dst
            .metadata()
            .and_then(|m| m.modified())
            .context("Failed to read destination mtime")?;
        if src_modified <= dst_modified {
            return Ok(false);
        }
    }

    // Replace rather than overwrite: an emulator still running from `dst`
    // keeps its file, instead of failing the copy with ETXTBSY
    if path_entry_exists(dst)? {
        fs::remove_file(dst).with_context(|| format!("Failed to remove `{}`", dst.display()))?;
    }
    fs::copy(src, dst)
        .with_context(|| format!("Failed to copy `{}` -> `{}`", src.display(), dst.display()))?;
    Ok(true)
}

/// Suffix of the ARM emulator's artifacts (`firmware-emu-arm`)
const ARM_EMU_SUFFIX: &str = "-arm";

/// Name of the ARM coreapp ELF next to the ARM emulator executable, where
/// `emu.py` looks for it (and passes it as `TREZOR_ARM_COREAPP`)
const ARM_COREAPP_NAME: &str = "arm-emu-coreapp.elf";

/// Path of the ARM coreapp ELF in `build/artifacts/{MODEL_ID}/`.
fn arm_coreapp_path(args: &ResolvedBuildArgs) -> Result<PathBuf> {
    Ok(helpers::build_dir()?
        .join("artifacts")
        .join(args.model.model_id())
        .join(ARM_COREAPP_NAME))
}

/// Copies the ELF of the ARM firmware build `args` next to the ARM emulator
/// in `build/artifacts/{MODEL_ID}/`.
pub fn collect_arm_coreapp(args: &ResolvedBuildArgs) -> Result<()> {
    let elf = helpers::elf_path(args)?;
    ensure!(elf.exists(), "ARM coreapp `{}` not found", elf.display());
    copy_if_newer(&elf, &arm_coreapp_path(args)?)?;
    Ok(())
}

/// Warns when an ARM emulator build reuses an ARM coreapp
/// (`--skip-arm-coreapp`) that was never built for the model.
pub fn check_arm_coreapp(args: &ResolvedBuildArgs) -> Result<()> {
    let coreapp = arm_coreapp_path(args)?;
    if !coreapp.exists() {
        println!(
            "{}",
            format!(
                "No ARM coreapp `{}` to reuse: build without --skip-arm-coreapp, \
                 or set TREZOR_ARM_COREAPP when running the emulator",
                coreapp.display()
            )
            .yellow()
            .bold()
        );
    }
    Ok(())
}

/// Removes the ARM emulator (`{name}-arm`, its compile commands and its
/// coreapp) from `artifact_dir`.
fn remove_arm_emu(artifact_dir: &Path, name: &str) -> Result<()> {
    for file in [
        format!("{name}{ARM_EMU_SUFFIX}"),
        format!("{name}{ARM_EMU_SUFFIX}.cc.json"),
        ARM_COREAPP_NAME.to_owned(),
    ] {
        let path = artifact_dir.join(file);
        if path_entry_exists(&path)? {
            fs::remove_file(&path)
                .with_context(|| format!("Failed to remove `{}`", path.display()))?;
        }
    }
    Ok(())
}

/// Collects build artifacts into `build/artifacts/{MODEL_ID}/`.
/// When `is_dependency` is true, the `.bin` file is skipped (only ELF, MAP,
/// and compile_commands are collected).
pub fn collect_artifacts(args: &ResolvedBuildArgs, is_dependency: bool) -> Result<()> {
    let artifact_dir = helpers::build_dir()?
        .join("artifacts")
        .join(args.model.model_id());

    helpers::ensure_directory(&artifact_dir)?;

    let mut name = args.project.artifact_name(args.emulator);
    if args.arm_emu {
        name.push_str(ARM_EMU_SUFFIX);
    } else if args.emulator && args.project == Project::Firmware {
        // `emu.py` runs the ARM emulator when present: a host emulator build
        // replaces it
        remove_arm_emu(&artifact_dir, &name)?;
    }
    let binary_name = args.project.binary_name();
    let profile_dir = helpers::profile_dir(args)?;
    let elf = helpers::elf_path(args)?;
    ensure!(
        elf.exists(),
        "Built binary `{}` not found, cannot collect artifacts",
        elf.display()
    );
    let package = args.project.package_name();
    let compile_commands = profile_dir.join(format!("{package}.cc.json"));

    let elf_ext = if args.emulator { "" } else { ".elf" };

    let mut artifacts: Vec<(PathBuf, String)> = vec![
        (elf.clone(), format!("{name}{elf_ext}")),
        (compile_commands, format!("{name}.cc.json")),
    ];

    if !args.emulator {
        if !is_dependency {
            let ubin = elf.with_extension("ubin");
            let bin = elf.with_extension("bin");
            // Prefer .ubin (firmware on T2T1/T2B1), fall back to .bin
            let bin_src = if ubin.exists() { ubin } else { bin };

            artifacts.push((bin_src, format!("{name}.bin")));

            if args.project == Project::Secmon {
                let filename = "secmon_api.o";
                artifacts.push((elf.with_file_name(filename), filename.to_owned()));
            }
        }
        artifacts.push((
            profile_dir.join(format!("{binary_name}.map")),
            format!("{name}.map"),
        ));
    } else {
        let mpy_files = "mpy-files";
        artifacts.push((profile_dir.join(mpy_files), mpy_files.to_string()));
    }

    for (src, dst_name) in &artifacts {
        let dst = artifact_dir.join(dst_name);
        copy_if_newer(src, &dst)?;
    }

    update_latest_symlink(&artifact_dir)?;

    Ok(())
}

fn update_latest_symlink(artifact_dir: &Path) -> Result<()> {
    let latest_symlink = artifact_dir
        .parent()
        .context("Failed to get artifact parent directory")?
        .join("latest");

    if path_entry_exists(&latest_symlink)? {
        fs::remove_file(&latest_symlink).with_context(|| {
            format!(
                "Failed to remove existing symlink `{}`",
                latest_symlink.display()
            )
        })?;
    }

    std::os::unix::fs::symlink(artifact_dir, &latest_symlink).with_context(|| {
        format!(
            "Failed to create symlink `{}` -> `{}`",
            latest_symlink.display(),
            artifact_dir.display()
        )
    })?;

    Ok(())
}
