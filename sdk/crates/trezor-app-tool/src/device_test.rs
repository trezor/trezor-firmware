//! Runs an app's Python device-test suite (pytest) against an already-running
//! Trezor emulator or physical device, loading an already-built artifact or
//! using the app built into the device's firmware.

use crate::{
    args::{DeviceTestArgs, UiMode},
    cargo, helpers, pygen,
};
use anyhow::{Context, Result, bail};
use cargo_metadata::Package;
use std::process;

/// Runs `pytest` against the app in artifacts folder, or with `--builtin`
/// against the app the device's firmware has built in (nothing is built).
/// Requires a Trezor emulator or physical device to already be
/// running and reachable; this does not start one itself.
pub fn test(args: DeviceTestArgs) -> Result<()> {
    if args.builtin {
        let packages = helpers::selected_packages(&args.build.package)?;
        helpers::ensure_apps(&packages)?;
        for package in &packages {
            let app_arg = format!("--builtin-app={}", helpers::app_id(package)?);
            test_package(package, &app_arg, &args)?;
        }
        return Ok(());
    }

    let packages = cargo::build_packages(&args.build)?;

    for (package, app_path) in &packages {
        let app_arg = format!("--app={}", app_path.display());
        test_package(package, &app_arg, &args)?;
    }

    Ok(())
}

/// `app_arg` tells the test suite which app to test: `--app=<tapp>` or
/// `--builtin-app=<id>`.
fn test_package(package: &Package, app_arg: &str, args: &DeviceTestArgs) -> Result<()> {
    let lang = args.device_lang.unwrap_or(args.build.lang);

    let package_dir = helpers::package_dir(package)?;
    pygen::generate(package_dir)?;

    let mut cmd = process::Command::new("uv");
    cmd.args([
        "run",
        "pytest",
        app_arg,
        "--verbose",
        &format!("--lang={}", lang.name()),
        args.test.as_str(),
    ]);

    cmd.args(ui_args(args.ui));

    cmd.current_dir(package_dir);

    println!("app-tool: Running device tests");
    println!("\x1b[1;90m{}\x1b[0m", helpers::command_args_to_string(&cmd));

    let status = cmd.status().context("Failed to spawn `pytest`")?;
    check_pytest_status(status.code())
}

/// Maps the pytest exit code to a result; only 0 (all tests passed) is success.
fn check_pytest_status(code: Option<i32>) -> Result<()> {
    match code {
        Some(0) => Ok(()),
        Some(1) => bail!("Device tests failed"),
        Some(code) => bail!("pytest exited with code {code}"),
        // e.g. killed by a signal
        None => bail!("pytest did not exit normally"),
    }
}

/// Pytest flags for UI screenshot testing, as in Core's `test_emu_ui*` targets.
fn ui_args(ui: Option<UiMode>) -> &'static [&'static str] {
    match ui {
        None => &[],
        Some(UiMode::Test) => &["--ui=test", "--ui-check-missing", "--do-master-diff"],
        Some(UiMode::Record) => &["--ui=record", "--ui-check-missing", "--do-master-diff"],
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::args::{Cli, Cmd};

    #[test]
    fn pytest_status_only_zero_is_success() {
        assert!(check_pytest_status(Some(0)).is_ok());
        let error = check_pytest_status(Some(1)).unwrap_err();
        assert!(error.to_string().contains("Device tests failed"));
        assert!(check_pytest_status(Some(2)).is_err());
        assert!(check_pytest_status(None).is_err());
    }
    use clap::Parser;

    fn parse(args: &[&str]) -> DeviceTestArgs {
        let cli = Cli::try_parse_from([&["app-tool", "device-test"], args].concat()).unwrap();
        match cli.command {
            Cmd::DeviceTest(args) => args,
            _ => unreachable!(),
        }
    }

    fn parse_ui(args: &[&str]) -> Option<UiMode> {
        parse(args).ui
    }

    #[test]
    fn builtin_is_off_by_default() {
        assert!(!parse(&[]).builtin);
        assert!(parse(&["--builtin"]).builtin);
        assert!(parse(&["--builtin", "-p", "tron", "--lang", "en"]).builtin);
    }

    #[test]
    fn bare_ui_means_test() {
        assert_eq!(parse_ui(&[]), None);
        assert_eq!(parse_ui(&["--ui"]), Some(UiMode::Test));
        assert_eq!(parse_ui(&["--ui", "test"]), Some(UiMode::Test));
        assert_eq!(parse_ui(&["--ui=record"]), Some(UiMode::Record));
        assert_eq!(parse_ui(&["--ui", "--lang", "en"]), Some(UiMode::Test));
    }

    #[test]
    fn ui_args_per_mode() {
        assert!(ui_args(None).is_empty());
        assert_eq!(
            ui_args(Some(UiMode::Test)),
            ["--ui=test", "--ui-check-missing", "--do-master-diff"]
        );
        assert_eq!(
            ui_args(Some(UiMode::Record)),
            ["--ui=record", "--ui-check-missing", "--do-master-diff"]
        );
    }
}
