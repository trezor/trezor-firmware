//! # Trezor Host Protocol
//!
//! Newer Trezor models (Trezor Safe 7) communicate using the
//! [Trezor Host Protocol](https://docs.trezor.io/trezor-firmware/common/thp/) (THP) instead of
//! the original "v1" protocol. The protocol is detected automatically when connecting to a
//! device, see [`crate::AvailableDevice::connect`].
//!
//! THP establishes an encrypted channel between the host and the device. Before the channel can
//! be used, the host application must be *paired* with the device, which requires the user to
//! confirm the connection on the device. So far, only debug firmware can be paired, see
//! [`crate::Trezor::pair_skip`].
//!
//! If the device does not respond within an hour, e.g. because the user does not confirm an
//! action, the call fails with [`crate::transport::error::Error::DeviceReadTimeout`] and the
//! channel is closed. Reconnect to continue.
//!
//! ```no_run
//! use trezor_client::{find_devices, Passphrase, Config};
//!
//! # fn main() -> trezor_client::Result<()> {
//! let config = Config::new("My App");
//! let device = find_devices(false).pop().expect("no device found");
//! let mut trezor = device.connect(&config)?;
//! if trezor.needs_pairing() {
//!     println!("Please confirm pairing on your Trezor");
//!     trezor.pair_skip()?;
//! }
//! trezor.new_session(Passphrase::Auto)?;
//! # Ok(())
//! # }
//! ```

pub(crate) mod crypto;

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
