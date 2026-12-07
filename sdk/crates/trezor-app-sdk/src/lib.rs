//! The `no_std` library for writing Trezor apps: programs that Trezor Core
//! loads from the device's storage and runs in a task of their own.
//!
//! Core holds the seed, draws the screens and talks to the host; an app asks
//! for these through this crate. Hashing, signature checks and encoding run
//! in the app itself.
//!
//! > **Work in progress:** the API can change in any release until 1.0.
//!
//! # A minimal app
//!
//! An app crate is `#![no_std]` and `#![no_main]`, and has exactly one
//! [`#[app]`](macro@app) function. Core starts the app for a host message
//! meant for it; the app reads the message, answers it and returns:
//!
//! ```
//! # extern crate alloc;
//! use trezor_app_sdk::ui::{self, Field};
//! use trezor_app_sdk::{Error, Result, ResultExt, wire_receive, wire_send};
//!
//! const MSG_PING: u16 = 1;
//! const MSG_PONG: u16 = 2;
//!
//! #[cfg(not(test))]
//! # // the doctest links the SDK's own entry point (`test` feature)
//! # /*
//! #[trezor_app_sdk::app]
//! # */
//! fn app() -> Result<()> {
//!     let (id, data) = wire_receive().c()?;
//!     if id != MSG_PING {
//!         return Err(Error::InvalidMessage);
//!     }
//!     let text = core::str::from_utf8(data.as_ref()).map_err(|_| Error::InvalidMessage)?;
//!     ui::review("ping", "Ping", &[Field::text("Message", text)]).confirm()?;
//!     wire_send(MSG_PONG, data.as_ref())
//! }
//! # fn main() {
//! #     trezor_app_sdk::mock::sdk_init();
//! #     assert!(app().is_err());
//! # }
//! ```
//!
//! The crate's README shows the rest of the project: the `Cargo.toml`
//! manifest, `build.rs`, and how `trezor-app-tool` builds and tests the app.
//!
//! # Contents
//!
//! | Topic | Items |
//! | ----- | ----- |
//! | Host messages | [`wire_receive`], [`wire_send`], [`wire_call`], [`wire_error`]; typed messages with [`WireDecode`], [`WireEncode`], [`wire_handler!`] and [`wire_request`] |
//! | Screens | [`ui`]: reviews, summaries, address checks and progress |
//! | Keys and crypto | [`crypto`]; private keys and randomness for high-trust apps in `high_trust` (`high_trust` feature) |
//! | Errors | [`Error`], [`Result`] and [`ResultExt`] |
//! | Logging | [`error!`], [`warn!`], [`info!`] and [`debug!`], see [`log`] |
//! | Time | [`util::Timeout`] and [`util::systick_ms`] |
//! | Unit tests | [`mock`]: Core's services on the host (`test` feature) |
//!
//! # Features
//!
//! | Feature | Effect |
//! | ------- | ------ |
//! | `app` (default) | Everything an app needs; without it, the crate only holds the ABI shared with Core |
//! | `nightly` (default) | Nightly-only features of the panic and abort machinery; disable on a stable toolchain |
//! | `log_level_error`, `_warn`, `_info`, `_debug` | Compile in log output up to that level; without any, logging is compiled out |
//! | `debug` | Error context through [`ResultExt`] and file/line panic messages, at the cost of binary size |
//! | `high_trust` | The `high_trust` module, for apps signed into ring 0 or 1; implies `app` |
//! | `test` | [`mock`] implementations of Core's services for host-side unit tests; implies `app` |
//!
//! An app needs a nightly toolchain either way: [`macro@app`] is built on
//! `extern_item_impls`.

#![cfg_attr(not(feature = "test"), no_std)]
#![allow(internal_features)]
#![allow(dead_code)]
#![cfg_attr(
    all(feature = "debug", not(feature = "test"), feature = "nightly"),
    feature(lang_items)
)]
#![cfg_attr(feature = "app", feature(extern_item_impls))]
// newer nightlies mark `extern_item_impls` incomplete; `app` is built on it
#![cfg_attr(feature = "app", allow(incomplete_features))]
#![warn(missing_docs)]
// feature badges on docs.rs
#![cfg_attr(docsrs, feature(doc_cfg))]

extern crate alloc;

/// The borrowed strings and slices the ABI types are built from.
#[doc(hidden)]
pub mod structs;

/// The stable-ABI traits and types shared with Core.
#[doc(hidden)]
pub mod traits;

#[cfg(feature = "app")]
/// The app runtime: the entry point, access to Core's API and the heap
/// allocator, and the app-facing API re-exported below.
#[doc(hidden)]
pub mod app_runtime;

#[cfg(feature = "test")]
pub mod mock;

#[cfg(doctest)]
mod compile_fail;

// its items are at the root
#[cfg(feature = "app")]
#[doc(hidden)]
pub use app_runtime::error;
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
    error::{Error, IntoAppResult, Result, ResultExt, ServiceResultExt},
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
