// SPDX-FileCopyrightText: 2026 SatoshiLabs
// SPDX-License-Identifier: LGPL-3.0-only WITH LGPL-3.0-linking-exception

//! # Trezor App SDK
//!
//! A `no_std` SDK for developing Trezor applications in Rust.
//!
//! ## Features
//!
//! - `app`: Enables full app runtime (heap allocation, IPC, UI, crypto, etc.)
//!   Required for extapps / standalone app binaries. Needs a nightly
//!   toolchain (`extern_item_impls`, for the [`macro@app`] entry point).
//! - `high_trust`: Enables the `high_trust` module, the API for apps signed into
//!   ring 0 or 1 (implies `app`)
//! - `debug`: Enables debug logging and richer error context
//! - `test`: Enables std-based testing utilities
//! - `nightly`: Enables unstable (nightly-only) language/library features
//!   used by the default panic/abort machinery. Default-enabled;
//!   disable on stable toolchains to fall back to stable-compatible
//!   implementations.
//!
//! Without `app`, only `traits` (the ABI shared with Core) is available —
//! what Core's side of the API needs. The app-facing API lives in
//! [`app_runtime`] and is re-exported at the crate root.

#![cfg_attr(not(test), no_std)]
#![allow(internal_features)]
#![allow(dead_code)]
#![cfg_attr(
    all(
        feature = "debug",
        not(feature = "test"),
        feature = "nightly",
        not(target_os = "none")
    ),
    feature(lang_items)
)]
#![cfg_attr(feature = "app", feature(extern_item_impls))]
// newer nightlies mark `extern_item_impls` incomplete; `app` is built on it
#![cfg_attr(feature = "app", allow(incomplete_features))]
#![warn(missing_docs)]

extern crate alloc;

/// The borrowed strings and slices the ABI types are built from.
pub mod structs;

/// The stable-ABI traits and types shared with Core.
pub mod traits;

#[cfg(feature = "app")]
/// The app runtime: the entry point, access to Core's API and the heap
/// allocator, and the app-facing API re-exported below.
pub mod app_runtime;

#[cfg(feature = "test")]
pub mod mock;

#[cfg(feature = "high_trust")]
pub use app_runtime::high_trust;
// crate-internal path of the private wire module
#[cfg(feature = "app")]
use app_runtime::wire;
#[cfg(feature = "app")]
pub use app_runtime::{
    app,
    codec::{WireDecode, WireEncode, WireRequest, wire_request},
    crypto,
    error::{self, Error, IntoAppResult, Result, ResultExt, ServiceResultExt},
    log, ui, util,
    wire::{wire_call, wire_error, wire_receive, wire_send},
};
#[cfg(feature = "app")]
pub use traits::wire::FailureKind;

/// Not public API: what the exported macros expand to, which has to be
/// reachable from the app's crate.
#[cfg(feature = "app")]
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
