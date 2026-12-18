// SPDX-FileCopyrightText: 2026 SatoshiLabs
// SPDX-License-Identifier: LGPL-3.0-only WITH LGPL-3.0-linking-exception

use std::env;

#[derive(Default)]
pub enum Language {
    #[default]
    English,
    Czech,
    German,
    Spanish,
    French,
    Indonesian,
    Portuguese,
}

impl Language {
    pub fn from_env() -> Self {
        if env::var("CARGO_FEATURE_LANG_EN").is_ok() {
            Self::English
        } else if env::var("CARGO_FEATURE_LANG_CS").is_ok() {
            Self::Czech
        } else if env::var("CARGO_FEATURE_LANG_DE").is_ok() {
            Self::German
        } else if env::var("CARGO_FEATURE_LANG_ES").is_ok() {
            Self::Spanish
        } else if env::var("CARGO_FEATURE_LANG_FR").is_ok() {
            Self::French
        } else if env::var("CARGO_FEATURE_LANG_ID").is_ok() {
            Self::Indonesian
        } else if env::var("CARGO_FEATURE_LANG_PT").is_ok() {
            Self::Portuguese
        } else {
            Self::default()
        }
    }

    pub fn file(&self) -> String {
        let name = match self {
            Self::English => "en",
            Self::Czech => "cs",
            Self::German => "de",
            Self::Spanish => "es",
            Self::French => "fr",
            Self::Indonesian => "id",
            Self::Portuguese => "pt",
        };
        format!("translations/{}.json", name)
    }
}

fn target_os_is(os: &str) -> bool {
    env::var("CARGO_CFG_TARGET_OS").is_ok_and(|v| v == os)
}

pub fn is_linux() -> bool {
    target_os_is("linux")
}

pub fn is_macos() -> bool {
    target_os_is("macos")
}

pub fn is_unit_test() -> bool {
    env::var("CARGO_FEATURE_TEST").is_ok()
}

pub fn is_emulator() -> bool {
    env::var("CARGO_FEATURE_EMULATOR").is_ok()
}

/// Cargo directives that link an emulator app for the host; none otherwise,
/// so a plain `cargo test` links a normal executable.
pub fn host_link_directives() -> &'static [&'static str] {
    if !is_emulator() || is_unit_test() {
        &[]
    } else if is_macos() {
        // System framework for memcpy, memset, etc.
        &[
            "cargo:rustc-link-lib=System",
            "cargo:rustc-link-arg=-Wl,-export_dynamic",
        ]
    } else if is_linux() {
        // C library for __libc_start_main, memcpy, etc.
        &["cargo:rustc-link-lib=c", "cargo:rustc-link-arg=-shared"]
    } else {
        &[]
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::{Mutex, MutexGuard};

    const VARS: [&str; 10] = [
        "CARGO_FEATURE_LANG_EN",
        "CARGO_FEATURE_LANG_CS",
        "CARGO_FEATURE_LANG_DE",
        "CARGO_FEATURE_LANG_ES",
        "CARGO_FEATURE_LANG_FR",
        "CARGO_FEATURE_LANG_ID",
        "CARGO_FEATURE_LANG_PT",
        "CARGO_FEATURE_TEST",
        "CARGO_FEATURE_EMULATOR",
        "CARGO_CFG_TARGET_OS",
    ];

    /// Serializes tests that touch the process environment and clears the
    /// variables under test on both entry and exit.
    struct Env(#[allow(dead_code)] MutexGuard<'static, ()>);

    impl Env {
        fn new() -> Self {
            static LOCK: Mutex<()> = Mutex::new(());
            let guard = LOCK.lock().unwrap_or_else(|e| e.into_inner());
            Self::clear();
            Self(guard)
        }

        fn set(&self, vars: &[(&str, &str)]) {
            for (k, v) in vars {
                unsafe { env::set_var(k, v) };
            }
        }

        fn clear() {
            for k in VARS {
                unsafe { env::remove_var(k) };
            }
        }
    }

    impl Drop for Env {
        fn drop(&mut self) {
            Self::clear();
        }
    }

    #[test]
    fn language_defaults_to_english() {
        let _env = Env::new();
        assert_eq!(Language::from_env().file(), "translations/en.json");
    }

    #[test]
    fn language_from_feature() {
        let env = Env::new();
        env.set(&[("CARGO_FEATURE_LANG_CS", "1")]);
        assert_eq!(Language::from_env().file(), "translations/cs.json");
        Env::clear();
        env.set(&[("CARGO_FEATURE_LANG_EN", "1")]);
        assert_eq!(Language::from_env().file(), "translations/en.json");
        for lang in ["de", "es", "fr", "id", "pt"] {
            Env::clear();
            let var = format!("CARGO_FEATURE_LANG_{}", lang.to_uppercase());
            env.set(&[(&var, "1")]);
            assert_eq!(
                Language::from_env().file(),
                format!("translations/{lang}.json")
            );
        }
    }

    #[test]
    fn language_prefers_english_when_both_set() {
        let env = Env::new();
        env.set(&[
            ("CARGO_FEATURE_LANG_EN", "1"),
            ("CARGO_FEATURE_LANG_CS", "1"),
        ]);
        assert_eq!(Language::from_env().file(), "translations/en.json");
    }

    #[test]
    fn target_os_detection() {
        let env = Env::new();
        assert!(!is_linux());
        assert!(!is_macos());

        env.set(&[("CARGO_CFG_TARGET_OS", "linux")]);
        assert!(is_linux());
        assert!(!is_macos());

        env.set(&[("CARGO_CFG_TARGET_OS", "macos")]);
        assert!(!is_linux());
        assert!(is_macos());

        env.set(&[("CARGO_CFG_TARGET_OS", "none")]);
        assert!(!is_linux());
        assert!(!is_macos());
    }

    #[test]
    fn unit_test_feature() {
        let env = Env::new();
        assert!(!is_unit_test());
        env.set(&[("CARGO_FEATURE_TEST", "1")]);
        assert!(is_unit_test());
    }

    #[test]
    fn host_link_only_for_emulator_builds() {
        let env = Env::new();
        // plain `cargo test` on Linux
        env.set(&[("CARGO_CFG_TARGET_OS", "linux")]);
        assert!(host_link_directives().is_empty());

        env.set(&[("CARGO_FEATURE_EMULATOR", "1")]);
        assert!(host_link_directives().contains(&"cargo:rustc-link-arg=-shared"));

        env.set(&[("CARGO_FEATURE_TEST", "1")]);
        assert!(host_link_directives().is_empty());
    }
}
