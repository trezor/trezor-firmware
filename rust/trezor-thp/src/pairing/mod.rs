//! Host side of the pairing methods.
//!
//! Requires the `pairing_code` feature.
//!
//! Encoding and exchanging the protobuf messages is left to the application, see the
//! [pairing phase] section of the specification for the message flow. Credentials requested
//! after pairing are used in the handshake by a [`CredentialStore`](crate::credential::CredentialStore).
//!
//! [pairing phase]: https://docs.trezor.io/trezor-firmware/common/thp/specification.html#pairing-phase

pub mod code_entry;
#[cfg(feature = "pairing_code_elligator2")]
mod elligator2;
