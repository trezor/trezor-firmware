//! Logging through Core's system log, with [`error!`](crate::error),
//! [`warn!`](crate::warn), [`info!`](crate::info) and
//! [`debug!`](crate::debug).
//!
//! The macros take `ufmt::uwrite!` arguments: `{}` for a type that implements
//! `uDisplay`, such as `&str` and integers. A `String` does not; pass
//! `.as_str()`.
//!
//! The level is chosen at build time, by the SDK's `log_level_error`,
//! `log_level_warn`, `log_level_info` or `log_level_debug` feature; each
//! includes the levels above it. Messages below the level are compiled out,
//! their arguments still type-checked, and without any of the features
//! nothing is logged. An app forwards the features, which
//! `trezor-app-tool build --log-level <level>` enables:
//!
//! ```toml
//! [features]
//! log_level_info = ["trezor-app-sdk/log_level_info"]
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

// in a module of their own, so that rustdoc lists them only at the crate root
mod macros {
    // what the level macros expand to; exported so that they expand in apps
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

    /// Logs at the error level, compiled in with any `log_level_*` feature.
    /// See [`log`](crate::log).
    ///
    /// # Example
    ///
    /// ```
    /// use trezor_app_sdk::error;
    ///
    /// let reason = String::from("bad state");
    /// error!("signing failed: {}", reason.as_str());
    /// ```
    #[macro_export]
    macro_rules! error {
        ($($arg:tt)*) => {
            $crate::__log!($crate::traits::syslog::LogLevel::Error, $($arg)*)
        };
    }

    /// Logs at the warn level, compiled in from `log_level_warn`. See
    /// [`log`](crate::log).
    ///
    /// # Example
    ///
    /// ```
    /// use trezor_app_sdk::warn;
    ///
    /// warn!("unknown token, {} decimals assumed", 18u8);
    /// ```
    #[macro_export]
    macro_rules! warn {
        ($($arg:tt)*) => {
            $crate::__log!($crate::traits::syslog::LogLevel::Warn, $($arg)*)
        };
    }

    /// Logs at the info level, compiled in from `log_level_info`. See
    /// [`log`](crate::log).
    ///
    /// # Example
    ///
    /// ```
    /// use trezor_app_sdk::info;
    ///
    /// info!("signing {} inputs", 2u32);
    /// ```
    #[macro_export]
    macro_rules! info {
        ($($arg:tt)*) => {
            $crate::__log!($crate::traits::syslog::LogLevel::Info, $($arg)*)
        };
    }

    /// Logs at the debug level, compiled in with `log_level_debug`. See
    /// [`log`](crate::log).
    ///
    /// # Example
    ///
    /// ```
    /// use trezor_app_sdk::debug;
    ///
    /// debug!("request id {}", 7u16);
    /// ```
    #[macro_export]
    macro_rules! debug {
        ($($arg:tt)*) => {
            $crate::__log!($crate::traits::syslog::LogLevel::Debug, $($arg)*)
        };
    }
}
