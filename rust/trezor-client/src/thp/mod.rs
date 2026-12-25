//! # Trezor Host Protocol
//!
//! Newer Trezor models (Trezor Safe 7) communicate using the
//! [Trezor Host Protocol](https://docs.trezor.io/trezor-firmware/common/thp/) (THP) instead of
//! the original "v1" protocol. The protocol is detected automatically when connecting to a
//! device, see [`crate::AvailableDevice::connect`].
//!
//! THP establishes an encrypted channel between the host and the device. Before the channel can
//! be used, the host application must be *paired* with the device, which requires the user to
//! confirm the connection on the device and to rewrite a code displayed on the device into
//! the host application (see [`crate::Trezor::pair_code_entry`]). After pairing, the host can
//! request a [`PairingCredential`], which allows it to skip the pairing next time it connects.
//!
//! If the device does not respond within an hour, e.g. because the user does not confirm an
//! action, the call fails with [`crate::transport::error::Error::DeviceReadTimeout`] and the
//! channel is closed. Reconnect to continue.
//!
//! ```no_run
//! use trezor_client::{find_devices, Passphrase, Config};
//!
//! # fn main() -> trezor_client::Result<()> {
//! let config = Config {
//!     credentials: vec![/* load credentials stored from previous runs */],
//!     ..Config::new("My App")
//! };
//! let device = find_devices(false).pop().expect("no device found");
//! let mut trezor = device.connect(&config)?;
//! if trezor.needs_pairing() {
//!     println!("Please confirm pairing on your Trezor");
//!     let mut pairing = trezor.pair_code_entry()?;
//!     let code = "123456"; // ask the user for the code shown on the device
//!     pairing.send_code(code)?;
//!     let credential = trezor.request_credential(false)?;
//!     // store the credential for the next run
//! }
//! trezor.new_session(Passphrase::Auto)?;
//! # Ok(())
//! # }
//! ```

pub(crate) mod credentials;
pub(crate) mod crypto;

use std::fmt;

/// Long-term pairing credential issued by a Trezor device.
///
/// When a matching credential is provided in [`crate::Config::credentials`], the host does not
/// need to go through pairing again. The credential should be stored securely as it contains the
/// host's private key.
#[derive(Clone, PartialEq, Eq)]
pub struct PairingCredential {
    /// Static public key of the Trezor that issued the credential.
    pub trezor_static_pubkey: [u8; 32],
    /// Static private key of the host that the credential was issued for.
    pub host_static_privkey: [u8; 32],
    /// The credential itself. It is opaque to the host.
    pub credential: Vec<u8>,
}

impl fmt::Debug for PairingCredential {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("PairingCredential")
            .field("trezor_static_pubkey", &hex::encode(self.trezor_static_pubkey))
            .field("host_static_privkey", &"<redacted>")
            .field("credential", &hex::encode(&self.credential))
            .finish()
    }
}

/// Outcome of the THP handshake: whether the device recognized the host as paired.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum PairingState {
    /// The host is not paired, pairing is required before the channel can be used.
    Unpaired,
    /// The host provided a valid credential. The user may need to confirm the connection on the
    /// device.
    Paired,
    /// The host provided a valid credential and no user confirmation is required.
    PairedAutoconnect,
}

impl PairingState {
    pub(crate) fn is_paired(&self) -> bool {
        !matches!(self, Self::Unpaired)
    }
}

impl From<trezor_thp::channel::PairingState> for PairingState {
    fn from(state: trezor_thp::channel::PairingState) -> Self {
        use trezor_thp::channel::PairingState as Thp;
        match state {
            Thp::Unpaired => Self::Unpaired,
            Thp::Paired => Self::Paired,
            Thp::PairedAutoconnect => Self::PairedAutoconnect,
        }
    }
}
