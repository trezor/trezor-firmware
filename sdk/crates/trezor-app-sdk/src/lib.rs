//! # Trezor App SDK
//!
//! A `no_std` SDK for developing Trezor applications in Rust.
//!
//! ## Features
//!
//! - `app_runtime`: Enables the app-facing API (IPC, UI, crypto, etc.) and
//!                  [`run`]. Required for every app, standalone or built into
//!                  firmware.
//! - `standalone`: Installs the [`app_runtime::standalone`] runtime hooks
//!                 (entry point, heap allocator, panic handler) for apps using
//!                 `#[trezor_app_sdk::app]` (implies `app_runtime`). Needs a
//!                 nightly toolchain (`extern_item_impls`, for the [`macro@app`]
//!                 entry point).
//! - `high_trust`: Enables the `high_trust` module, the API for apps signed into
//!                 ring 0 or 1 (implies `app_runtime`)
//! - `debug`: Enables debug logging and richer error context
//! - `test`: Enables std-based testing utilities
//! - `nightly`: Enables unstable (nightly-only) language/library features
//!              used by the default panic/abort machinery. Default-enabled;
//!              disable on stable toolchains to fall back to stable-compatible
//!              implementations.
//!
//! Without `app_runtime`, only `structs`, `traits` (the ABI shared with Core)
//! and [`AppDescriptor`] are available — what Core's side of the API needs.
//! The app-facing API lives in [`app_runtime`] and is re-exported at the
//! crate root.

#![cfg_attr(not(feature = "test"), no_std)]
#![allow(internal_features)]
#![allow(dead_code)]
#![cfg_attr(
    all(
        feature = "standalone",
        feature = "debug",
        not(feature = "test"),
        feature = "nightly"
    ),
    feature(lang_items)
)]
#![cfg_attr(feature = "standalone", feature(extern_item_impls))]
// newer nightlies mark `extern_item_impls` incomplete; `standalone` is built on it
#![cfg_attr(feature = "standalone", allow(incomplete_features))]
#![warn(missing_docs)]

extern crate alloc;

/// The borrowed strings and slices the ABI types are built from.
pub mod structs;
// Always available: Core's registry of built-in apps reads the descriptor
mod app_descriptor;
pub use app_descriptor::AppDescriptor;

/// The stable-ABI traits and types shared with Core.
pub mod traits;

#[cfg(feature = "app_runtime")]
/// The app runtime: [`run`], access to Core's API, and the app-facing API
/// re-exported below.
pub mod app_runtime;

#[cfg(feature = "app_runtime")]
pub mod modui;

#[cfg(feature = "test")]
pub mod mock;

#[cfg(feature = "high_trust")]
pub use app_runtime::high_trust;
#[cfg(feature = "standalone")]
pub use app_runtime::standalone::app;
// crate-internal path of the private wire module
#[cfg(feature = "app_runtime")]
use app_runtime::wire;
#[cfg(feature = "app_runtime")]
pub use app_runtime::{
    codec::{WireDecode, WireEncode, WireRequest, wire_request},
    crypto,
    error::{self, Error, IntoAppResult, Result, ResultExt, ServiceResultExt},
    log, run, util,
    wire::{wire_call, wire_error, wire_receive, wire_send},
};
#[cfg(feature = "app_runtime")]
pub use traits::wire::FailureKind;

/// Not public API: what the exported macros expand to, which has to be
/// reachable from the app's crate.
#[cfg(feature = "app_runtime")]
#[doc(hidden)]
pub mod __private {
    // `ufmt::uwrite!` expands to `ufmt::` paths, so apps need no `ufmt`
    // dependency of their own
    pub use ufmt;

    pub use crate::app_runtime::print::log;

    /// Whether messages at `level` are compiled in, see [`crate::log`].
    pub const fn log_enabled(level: crate::traits::syslog::LogLevel) -> bool {
        crate::app_runtime::log::enabled(level)
    }
}
