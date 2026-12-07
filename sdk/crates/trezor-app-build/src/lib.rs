//! Build-script helpers for Trezor apps written with `trezor-app-sdk`.
//!
//! An app calls them from its `build.rs`:
//!
//! ```no_run
//! fn main() -> anyhow::Result<()> {
//!     trezor_app_build::build_protobufs()?;
//!     trezor_app_build::build_translations()?;
//!     trezor_app_build::link()
//! }
//! ```
//!
//! [`build_protobufs`] and [`build_translations`] write Rust code into
//! `OUT_DIR`, which the app includes with
//! `include!(concat!(env!("OUT_DIR"), "/<file>.rs"))`.

mod helpers;
mod link;
mod protob;
mod translations;

pub use link::link;
pub use protob::build_protobufs;
pub use translations::build_translations;
