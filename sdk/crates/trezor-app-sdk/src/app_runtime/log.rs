// SPDX-FileCopyrightText: 2026 SatoshiLabs
// SPDX-License-Identifier: LGPL-3.0-only WITH LGPL-3.0-linking-exception

//! Logging module.
//!
//! Provides structured logging with compile-time level filtering.
//!
//! ## Usage
//!
//! Logging a static string literal compiles fine:
//! ```no_run
//! use trezor_app_sdk::info;
//! info!("Application started");
//! ```
//!
//! Passing a `String` directly will **not** compile, because `String` does not
//! implement `ufmt::uDisplay`:
//! ```compile_fail,E0277
//! use trezor_app_sdk::info;
//! let s = String::from("hello");
//! info!("value: {}", s);   // error: String does not implement uDisplay
//! ```
//!
//! Use `.as_str()` instead — `&str` implements `uDisplay`:
//! ```no_run
//! use trezor_app_sdk::info;
//! let s = String::from("hello");
//! info!("value: {}", s.as_str());  // ok: &str implements uDisplay
//! ```
//!
//! ## Compile-time filtering
//!
//! Log level is controlled at build time via the SDK's `log_level_error`,
//! `log_level_warn`, `log_level_info` and `log_level_debug` features, which an
//! app usually forwards:
//!
//! ```toml
//! # the app's Cargo.toml
//! [features]
//! log_level_info = ["trezor-app-sdk/log_level_info"]
//! ```
//!
//! Each level implies all levels above it (e.g. `log_level_info` enables `error`,
//! `warn`, and `info`), and the most verbose enabled level wins. Messages below
//! it are compiled out, but their arguments are still type-checked.
//!
//! The preferred way to set the log level is via `cargo app-tool`:
//!
//! ```bash
//! cargo app-tool build --log-level info
//! ```
//!
//! Alternatively, pass the feature flag directly to Cargo:
//!
//! ```bash
//! cargo build --features log_level_info
//! ```

use crate::traits::syslog::LogLevel;

/// The most verbose level compiled in; `None` with logging off.
const MAX_LEVEL: Option<LogLevel> = if cfg!(feature = "log_level_debug") {
    Some(LogLevel::Debug)
} else if cfg!(feature = "log_level_info") {
    Some(LogLevel::Info)
} else if cfg!(feature = "log_level_warn") {
    Some(LogLevel::Warn)
} else if cfg!(feature = "log_level_error") {
    Some(LogLevel::Error)
} else {
    None
};

/// Whether messages at `level` are compiled in.
pub(crate) const fn enabled(level: LogLevel) -> bool {
    match MAX_LEVEL {
        Some(max) => level as u8 <= max as u8,
        None => false,
    }
}

// Private helper macro — exported only so the level-specific macros can call it
// from other crates. Do not use this macro directly.
#[doc(hidden)]
#[macro_export]
macro_rules! __log {
    ($level:expr, $($args:tt)*) => {
        // evaluated at compile time, so a disabled call leaves no code
        if const { $crate::__private::log_enabled($level) } {
            $crate::__private::log($level, |mut writer| {
                use $crate::__private::ufmt;
                ufmt::uwrite!(writer, $($args)*)
            });
        }
    }
}

/// Logs a message at the **ERROR** level.
///
/// Compiled in when any `log_level_*` feature is enabled.
///
/// # Examples
///
/// ```no_run
/// use trezor_app_sdk::error;
/// error!("Something went wrong: {}", "bad state");
/// ```
///
/// Passing a `String` directly will **not** compile — use `.as_str()`:
/// ```compile_fail,E0277
/// use trezor_app_sdk::error;
/// let s = String::from("oops");
/// error!("msg: {}", s);        // error: String does not implement uDisplay
/// ```
/// ```no_run
/// use trezor_app_sdk::error;
/// let s = String::from("oops");
/// error!("msg: {}", s.as_str()); // ok
/// ```
#[macro_export]
macro_rules! error {
    ($($arg:tt)*) => {
        $crate::__log!($crate::traits::syslog::LogLevel::Error, $($arg)*)
    };
}

/// Logs a message at the **WARN** level.
///
/// Compiled in when `log_level_warn` or a lower-severity feature is enabled.
///
/// # Examples
///
/// ```no_run
/// use trezor_app_sdk::warn;
/// warn!("Unexpected value: {}", 42u32);
/// ```
///
/// Passing a `String` directly will **not** compile — use `.as_str()`:
/// ```compile_fail,E0277
/// use trezor_app_sdk::warn;
/// let s = String::from("watch out");
/// warn!("msg: {}", s);          // error: String does not implement uDisplay
/// ```
/// ```no_run
/// use trezor_app_sdk::warn;
/// let s = String::from("watch out");
/// warn!("msg: {}", s.as_str()); // ok
/// ```
#[macro_export]
macro_rules! warn {
    ($($arg:tt)*) => {
        $crate::__log!($crate::traits::syslog::LogLevel::Warn, $($arg)*)
    };
}

/// Logs a message at the **INFO** level.
///
/// Compiled in when `log_level_info` or `log_level_debug` is enabled.
///
/// # Examples
///
/// ```no_run
/// use trezor_app_sdk::info;
/// info!("Application started");
/// info!("Processed {} items", 7u32);
/// ```
///
/// Passing a `String` directly will **not** compile — use `.as_str()`:
/// ```compile_fail,E0277
/// use trezor_app_sdk::info;
/// let s = String::from("hello");
/// info!("value: {}", s);          // error: String does not implement uDisplay
/// ```
/// ```no_run
/// use trezor_app_sdk::info;
/// let s = String::from("hello");
/// info!("value: {}", s.as_str()); // ok
/// ```
#[macro_export]
macro_rules! info {
    ($($arg:tt)*) => {
        $crate::__log!($crate::traits::syslog::LogLevel::Info, $($arg)*)
    };
}

/// Logs a message at the **DEBUG** level.
///
/// Compiled in only when `log_level_debug` is enabled.
///
/// # Examples
///
/// ```no_run
/// use trezor_app_sdk::debug;
/// debug!("Entry point reached");
/// debug!("Raw bytes: {}", 0xDEu32);
/// ```
///
/// Passing a `String` directly will **not** compile — use `.as_str()`:
/// ```compile_fail,E0277
/// use trezor_app_sdk::debug;
/// let s = String::from("trace");
/// debug!("msg: {}", s);           // error: String does not implement uDisplay
/// ```
/// ```no_run
/// use trezor_app_sdk::debug;
/// let s = String::from("trace");
/// debug!("msg: {}", s.as_str());  // ok
/// ```
#[macro_export]
macro_rules! debug {
    ($($arg:tt)*) => {
        $crate::__log!($crate::traits::syslog::LogLevel::Debug, $($arg)*)
    };
}
