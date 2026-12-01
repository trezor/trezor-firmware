//! CLI argument types for `cargo app-tool <cmd>`, parsed with `clap`.

use anyhow::{Result, ensure};
use cargo_metadata::Package;
use clap::{Args, Parser, Subcommand, ValueEnum};

use std::{path::Path, process};

use crate::prebuild;

/// A Trezor hardware model a modular app can be built for.
#[derive(ValueEnum, Debug, Clone, Copy, PartialEq, Eq)]
pub enum Model {
    /// Trezor Safe 5.
    #[value(name = "t3t1")]
    T3T1,
    /// Trezor Safe 7.
    #[value(name = "t3w1")]
    T3W1,
}

/// A language a modular app's UI can be built for.
#[derive(ValueEnum, Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub enum Language {
    /// English.
    #[value(name = "en")]
    EN = 0,
    /// Czech.
    #[value(name = "cs")]
    CS = 1,
    /// German.
    #[value(name = "de")]
    DE = 2,
    /// Spanish.
    #[value(name = "es")]
    ES = 3,
    /// French.
    #[value(name = "fr")]
    FR = 4,
    /// Indonesian.
    #[value(name = "id")]
    ID = 5,
    /// Portuguese.
    #[value(name = "pt")]
    PT = 6,
}

/// A CPU architecture a modular app can be built for. The emulator
/// architectures are host-only, so they are skipped on the command line
/// and resolved by [`crate::helpers::emulator_target_arch`] instead.
#[derive(ValueEnum, Debug, Clone, Copy, PartialEq, Eq)]
pub enum TargetArch {
    /// ARMv8-M (physical device).
    #[value(name = "armv8m")]
    Armv8m,
    /// Linux emulator on x86_64.
    #[value(skip)]
    LinuxX86_64,
    /// macOS emulator on Apple silicon.
    #[value(skip)]
    MacosAarch64,
}

impl TargetArch {
    /// Returns the architecture name used in artifact naming.
    pub fn name(self) -> &'static str {
        match self {
            TargetArch::Armv8m => "armv8m",
            TargetArch::LinuxX86_64 => "linux-x86_64",
            TargetArch::MacosAarch64 => "macos-aarch64",
        }
    }

    /// Returns true for host (emulator) architectures.
    pub fn is_emulator(self) -> bool {
        match self {
            TargetArch::Armv8m => false,
            TargetArch::LinuxX86_64 | TargetArch::MacosAarch64 => true,
        }
    }
}

/// How `app-tool device-test` handles UI screenshots.
#[derive(ValueEnum, Debug, Clone, Copy, PartialEq, Eq)]
pub enum UiMode {
    /// Check the screens against the app's fixtures.
    Test,
    /// Record the screens into the app's fixtures.
    Record,
}

/// Verbosity of an app's runtime logging, baked in at build time via a
/// cargo feature (see [`LogLevel::feature_name`]).
#[derive(ValueEnum, Debug, Clone, Copy, PartialEq, Eq)]
pub enum LogLevel {
    /// Only errors.
    #[value(name = "error")]
    Error,
    /// Errors and warnings.
    #[value(name = "warn")]
    Warn,
    /// Errors, warnings, and informational messages.
    #[value(name = "info")]
    Info,
    /// Everything, including debug messages.
    #[value(name = "debug")]
    Debug,
}

impl Model {
    /// Returns the cargo feature name corresponding to the model.
    pub fn feature_name(self) -> &'static str {
        match self {
            Model::T3T1 => "model_t3t1",
            Model::T3W1 => "model_t3w1",
        }
    }

    /// Returns the Rust target triple used when building firmware (i.e.
    /// non-emulator) for the model.
    pub fn target_triple(self) -> &'static str {
        match self {
            Model::T3T1 | Model::T3W1 => "thumbv8m.main-none-eabihf",
        }
    }

    /// Returns the CPU architecture of the model's firmware (i.e.
    /// non-emulator) build.
    pub fn target_arch(self) -> TargetArch {
        match self {
            Model::T3T1 | Model::T3W1 => TargetArch::Armv8m,
        }
    }

    /// Returns the model ID used in artifact/directory naming.
    pub fn model_id(self) -> &'static str {
        match self {
            Model::T3T1 => "T3T1",
            Model::T3W1 => "T3W1",
        }
    }

    /// Returns the 4-byte ASCII representation of the model ID.
    pub fn model_id_bytes(self) -> [u8; 4] {
        self.model_id().as_bytes().try_into().unwrap()
    }
}

impl Language {
    /// Returns the cargo feature name corresponding to the language.
    pub fn feature_name(self) -> &'static str {
        match self {
            Language::EN => "lang_en",
            Language::CS => "lang_cs",
            Language::DE => "lang_de",
            Language::ES => "lang_es",
            Language::FR => "lang_fr",
            Language::ID => "lang_id",
            Language::PT => "lang_pt",
        }
    }

    pub fn name(self) -> &'static str {
        match self {
            Language::EN => "en",
            Language::CS => "cs",
            Language::DE => "de",
            Language::ES => "es",
            Language::FR => "fr",
            Language::ID => "id",
            Language::PT => "pt",
        }
    }
}

impl LogLevel {
    /// Returns the cargo feature name corresponding to the log level.
    pub fn feature_name(self) -> &'static str {
        match self {
            LogLevel::Error => "log_level_error",
            LogLevel::Warn => "log_level_warn",
            LogLevel::Info => "log_level_info",
            LogLevel::Debug => "log_level_debug",
        }
    }
}

/// Top-level `app-tool` CLI, parsed from `cargo app-tool <cmd> ...`.
#[derive(Parser, Debug)]
#[command(name = "app-tool")]
#[command(about = "Build and test tool for Trezor external apps")]
pub struct Cli {
    /// The subcommand to run.
    #[command(subcommand)]
    pub command: Cmd,
}

/// A `cargo app-tool` subcommand.
#[derive(Subcommand, Debug)]
pub enum Cmd {
    /// Build a component with the specified configuration
    Build(BuildArgs),
    /// Run clippy command with the specified configuration
    Clippy(BuildArgs),
    /// Run check command with the specified configuration
    Check(BuildArgs),
    /// Display size information of the built binary
    Size(BuildArgs),
    /// Run unit tests of specified package
    Test(TestArgs),
    /// Run device tests of specified package
    DeviceTest(DeviceTestArgs),
    /// Format code
    Fmt(FmtArgs),
    /// Generate Python protobuf definitions used by device tests
    GenPy(GenPyArgs),
    /// Clean build artifacts
    Clean,
}

/// Arguments for `app-tool build`/`clippy`/`check`/`size`, i.e.
/// everything that needs a resolved feature set, profile, and (for a
/// non-emulator build) target triple. See [`BuildArgs::resolve_features`]
/// and [`BuildArgs::configure_cargo`].
#[derive(Args, Debug, Clone)]
#[command(
    override_usage = "cargo app-tool build [-p <PACKAGE>]... --model <MODEL> --lang <LANG> --log-level <LOG_LEVEL> [OPTIONS]"
)]
pub struct BuildArgs {
    /// App package(s) to build; may be repeated. Defaults to every app
    /// package in the workspace.
    #[arg(long, short = 'p')]
    pub package: Vec<String>,

    /// Build target model
    #[arg(long, short = 'm', ignore_case = true)]
    pub model: Option<Model>,

    /// Build target architecture (defaults to the model's; required when
    /// no model is given for a non-emulator build)
    #[arg(long, ignore_case = true)]
    pub arch: Option<TargetArch>,

    /// Use emulator build
    #[arg(long, short = 'e')]
    pub emulator: bool,

    /// Build target language
    #[arg(long, ignore_case = true, default_value = "en")]
    pub lang: Language,

    /// Log level for the built firmware
    #[arg(long, ignore_case = true, default_value = "info")]
    pub log_level: LogLevel,

    /// Use the `debug-fw` cargo profile instead of `release-fw`.
    #[arg(long, short = 'd', default_value = "false")]
    pub debug: bool,

    /// Enable production build
    #[arg(long, default_value = "false")]
    pub production: bool,

    /// Enable verbose output
    #[arg(long)]
    pub verbose: bool,
}

impl BuildArgs {
    /// Resolves the list of cargo features to enable based on the provided
    /// cli arguments: always the model, language, and log-level features,
    /// plus `emulator`/`debug` when those flags are set, plus `dev_keys`
    /// unless this is a `--production` build.
    pub fn resolve_features(&self) -> Result<Vec<&'static str>> {
        ensure!(
            !(self.production && self.debug),
            "--debug cannot be used in production builds"
        );

        let mut features = vec![self.lang.feature_name(), self.log_level.feature_name()];

        if let Some(model) = &self.model {
            features.push(model.feature_name());
        }

        if self.emulator {
            features.push("emulator");
        }

        if self.debug {
            features.push("debug");
        }

        if !self.production {
            features.push("dev_keys");
        }

        Ok(features)
    }

    /// Configures the cargo command with the appropriate arguments and features
    /// based on the provided cli arguments, restricted to `packages`.
    pub fn configure_cargo(&self, cmd: &mut process::Command, packages: &[Package]) -> Result<()> {
        for package in packages {
            cmd.arg("-p").arg(&*package.name);
        }

        add_features(cmd, &self.resolve_features()?);

        if self.debug {
            cmd.arg("--profile").arg("debug-fw");
        } else {
            cmd.arg("--profile")
                .arg("release-fw")
                .arg("-Zbuild-std=core,alloc");

            // The emulator `dlopen()`s the app, and on macOS a stripped dylib
            // (cargo's default for `debug = 0`) fails dyld's validation.
            if self.emulator && cfg!(target_os = "macos") {
                cmd.args(["--config", "profile.release-fw.strip=\"none\""]);
            }
        }

        if !self.emulator {
            let target = self
                .model
                .map_or(Model::T3W1.target_triple(), |m| m.target_triple());
            cmd.args(["--target", target]);
            cmd.env("CARGO_ENCODED_RUSTFLAGS", Self::resolve_rustflags()?);
        }

        if self.verbose {
            cmd.arg("--verbose");
        }

        Ok(())
    }

    /// Returns the `CARGO_ENCODED_RUSTFLAGS` value for a non-emulator build.
    fn resolve_rustflags() -> Result<String> {
        let linker_script = prebuild::prepare_linker_script()?;
        Ok(encode_rustflags(
            std::env::var("CARGO_ENCODED_RUSTFLAGS").ok(),
            std::env::var("RUSTFLAGS").ok(),
            &linker_script,
        ))
    }

    /// Returns the Rust target triple used when building firmware (i.e.
    /// non-emulator) for the model.
    pub fn target_triple(&self) -> Option<&'static str> {
        if self.emulator {
            None
        } else if let Some(model) = &self.model {
            Some(model.target_triple())
        } else {
            Some(Model::T3W1.target_triple())
        }
    }
}

/// Appends the linker flags to the caller's rustflags, encoded as cargo's
/// `CARGO_ENCODED_RUSTFLAGS` (`0x1f`-separated, so paths may contain spaces).
/// Like cargo, prefers the caller's encoded flags over `RUSTFLAGS`.
fn encode_rustflags(
    encoded: Option<String>,
    plain: Option<String>,
    linker_script: &Path,
) -> String {
    let mut flags: Vec<String> = match (encoded, plain) {
        (Some(e), _) => e
            .split('\x1f')
            .filter(|f| !f.is_empty())
            .map(String::from)
            .collect(),
        (None, Some(p)) => p.split_whitespace().map(String::from).collect(),
        (None, None) => Vec::new(),
    };
    flags.extend([
        "-C".into(),
        format!("link-arg=-T{}", linker_script.display()),
        "-C".into(),
        "link-arg=--emit-relocs".into(),
        "-C".into(),
        "link-arg=--no-dynamic-linker".into(),
    ]);
    flags.join("\x1f")
}

/// Enables exactly `features`: an app's default features would otherwise be
/// added and could override the selected language or model.
pub fn add_features(cmd: &mut process::Command, features: &[&str]) {
    cmd.args(["--no-default-features", "--features", &features.join(",")]);
}

/// Arguments for `app-tool test`.
#[derive(Args, Debug)]
#[command(
    override_usage = "cargo app-tool test [-p <PACKAGE>]... --model <MODEL> --lang <LANG> [OPTIONS]"
)]
pub struct TestArgs {
    /// App package(s) to test; may be repeated. Defaults to every app
    /// package in the workspace.
    #[arg(long, short = 'p')]
    pub package: Vec<String>,

    /// Build target model
    #[arg(long, short = 'm', ignore_case = true, default_value = "t3w1")]
    pub model: Model,

    /// Build target language
    #[arg(long, ignore_case = true, default_value = "en")]
    pub lang: Language,

    /// Test to run (defaults to all tests in the package)
    #[arg(long, short = 't', default_value = "")]
    pub test: String,
}

/// Arguments for `app-tool device-test`.
#[derive(Args, Debug)]
#[command(override_usage = "cargo app-tool device-test [-p <PACKAGE>] --model <MODEL> [OPTIONS]")]
pub struct DeviceTestArgs {
    #[command(flatten)]
    pub build: BuildArgs,

    /// Test to run (defaults to all tests in the package).
    #[arg(long, short = 't', default_value = "")]
    pub test: String,

    /// Run with UI screenshot testing; a bare `--ui` means `--ui test`.
    #[arg(long, num_args = 0..=1, default_missing_value = "test")]
    pub ui: Option<UiMode>,

    /// Language of the device UI for this test run.
    #[arg(long)]
    pub device_lang: Option<Language>,
}

/// Arguments for `app-tool gen-py`.
#[derive(Args, Debug)]
pub struct GenPyArgs {
    /// App package(s) to generate for; may be repeated. Defaults to every
    /// app package in the workspace.
    #[arg(long, short = 'p')]
    pub package: Vec<String>,
}

#[derive(Args, Debug)]
pub struct FmtArgs {
    /// App package(s) to format; may be repeated. Defaults to every app
    /// package in the workspace.
    #[arg(long, short = 'p')]
    pub package: Vec<String>,

    /// Run `cargo fmt` in check mode (does not modify files)
    #[arg(long)]
    pub check: bool,
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn model_feature_names_are_unique_and_prefixed() {
        let names = [Model::T3T1, Model::T3W1].map(Model::feature_name);
        assert_eq!(names, ["model_t3t1", "model_t3w1"]);
    }

    #[test]
    fn model_id_matches_clap_value_name() {
        // `model_id` is the uppercase ID written into the app header and is
        // maintained separately from the lowercase `#[value(name = "...")]`
        // clap attributes on `Model`'s variants -- catch the two drifting
        // apart.
        for model in [Model::T3T1, Model::T3W1] {
            let clap_name = model.to_possible_value().unwrap().get_name().to_string();
            assert!(model.model_id().eq_ignore_ascii_case(&clap_name));
        }
    }

    #[test]
    fn language_feature_names() {
        assert_eq!(Language::EN.feature_name(), "lang_en");
        assert_eq!(Language::CS.feature_name(), "lang_cs");
        assert_eq!(Language::DE.feature_name(), "lang_de");
        assert_eq!(Language::ES.feature_name(), "lang_es");
        assert_eq!(Language::FR.feature_name(), "lang_fr");
        assert_eq!(Language::ID.feature_name(), "lang_id");
        assert_eq!(Language::PT.feature_name(), "lang_pt");
    }

    #[test]
    fn log_level_feature_names() {
        assert_eq!(LogLevel::Error.feature_name(), "log_level_error");
        assert_eq!(LogLevel::Warn.feature_name(), "log_level_warn");
        assert_eq!(LogLevel::Info.feature_name(), "log_level_info");
        assert_eq!(LogLevel::Debug.feature_name(), "log_level_debug");
    }

    fn build_args(emulator: bool, debug: bool, production: bool) -> BuildArgs {
        BuildArgs {
            package: vec!["tron".into()],
            arch: None,
            model: Some(Model::T3W1),
            lang: Language::EN,
            log_level: LogLevel::Info,
            emulator,
            debug,
            production,
            verbose: false,
        }
    }

    #[test]
    fn resolve_features_always_includes_model_lang_and_log_level() {
        let features = build_args(false, false, false).resolve_features().unwrap();
        assert!(features.contains(&"model_t3w1"));
        assert!(features.contains(&"lang_en"));
        assert!(features.contains(&"log_level_info"));
    }

    #[test]
    fn resolve_features_dev_build_adds_dev_keys_not_production() {
        let features = build_args(false, false, false).resolve_features().unwrap();
        assert!(features.contains(&"dev_keys"));
        assert!(!features.contains(&"emulator"));
        assert!(!features.contains(&"debug"));
    }

    #[test]
    fn resolve_features_production_build_omits_dev_keys() {
        let features = build_args(false, false, true).resolve_features().unwrap();
        assert!(!features.contains(&"dev_keys"));
    }

    #[test]
    fn resolve_features_rejects_debug_in_production_builds() {
        let error = build_args(false, true, true)
            .resolve_features()
            .unwrap_err();
        assert!(error.to_string().contains("production"));
    }

    #[test]
    fn encode_rustflags_keeps_paths_with_spaces() {
        let flags = encode_rustflags(None, None, Path::new("/Users/Jane Doe/memory.x"));
        let flags: Vec<_> = flags.split('\x1f').collect();
        assert_eq!(flags[..2], ["-C", "link-arg=-T/Users/Jane Doe/memory.x"]);
        assert_eq!(flags.len(), 6);
    }

    #[test]
    fn encode_rustflags_keeps_caller_flags() {
        let script = Path::new("memory.x");
        // `RUSTFLAGS` is whitespace-separated
        let flags = encode_rustflags(None, Some(" -C  opt-level=s ".into()), script);
        assert!(flags.starts_with("-C\x1fopt-level=s\x1f-C\x1flink-arg=-T"));
        // the encoded variable wins, as in cargo
        let flags = encode_rustflags(
            Some("--cfg\x1fa b".into()),
            Some("-C opt-level=s".into()),
            script,
        );
        assert!(flags.starts_with("--cfg\x1fa b\x1f-C\x1flink-arg=-T"));
    }

    #[test]
    fn configure_cargo_disables_default_features() {
        let mut cmd = process::Command::new("cargo");
        build_args(true, false, false)
            .configure_cargo(&mut cmd, &[])
            .unwrap();
        let args: Vec<_> = cmd.get_args().collect();
        let i = args.iter().position(|a| *a == "--features").unwrap();
        assert_eq!(args[i - 1], "--no-default-features");
        assert!(args[i + 1].to_str().unwrap().contains("lang_en"));
    }

    #[cfg(target_os = "macos")]
    #[test]
    fn configure_cargo_macos_emulator_release_keeps_symbols() {
        for (debug, expected) in [(false, true), (true, false)] {
            let mut cmd = process::Command::new("cargo");
            build_args(true, debug, false)
                .configure_cargo(&mut cmd, &[])
                .unwrap();
            let args: Vec<_> = cmd.get_args().collect();
            let i = args.iter().position(|a| *a == "--config");
            assert_eq!(i.is_some(), expected);
            if let Some(i) = i {
                assert_eq!(args[i + 1], "profile.release-fw.strip=\"none\"");
            }
        }
    }

    #[test]
    fn resolve_features_emulator_and_debug_add_their_own_features() {
        let features = build_args(true, true, false).resolve_features().unwrap();
        assert!(features.contains(&"emulator"));
        assert!(features.contains(&"debug"));
    }
}
