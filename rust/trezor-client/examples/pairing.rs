//! Pair with a device that uses the Trezor Host Protocol and store the pairing credential, so that
//! the next run connects without pairing. The other examples pair the same way when needed, see
//! `common/mod.rs`.
//!
//! Usage: `cargo run --example pairing`

mod common;

use trezor_client::ProtocolVersion;

fn main() -> Result<(), trezor_client::Error> {
    tracing_subscriber::fmt().with_max_level(tracing::Level::INFO).init();

    let mut trezor = common::connect()?;
    if trezor.protocol_version() != ProtocolVersion::Thp {
        println!("The device does not use the Trezor Host Protocol, no pairing needed.");
    }
    let features = trezor.features()?;
    println!("Connected to {} ({}).", features.model(), features.label());
    Ok(())
}
