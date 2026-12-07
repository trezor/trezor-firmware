//! # Trezor Host Protocol
//!
//! Newer Trezor models (Trezor Safe 7) communicate using the
//! [Trezor Host Protocol](https://docs.trezor.io/trezor-firmware/common/thp/) (THP) instead of
//! the original "v1" protocol. The protocol is detected automatically when connecting to a
//! device, see [`crate::AvailableDevice::connect_with`].
//!
//! THP establishes an encrypted channel between the host and the device. Before the channel can
//! be used, the host application must be *paired* with the device, which requires the user to
//! confirm the connection on the device. So far, only debug firmware can be paired, see
//! [`crate::Trezor::thp_pair_skip`].
//!
//! If the device does not respond within an hour, e.g. because the user does not confirm an
//! action, the call fails with [`crate::transport::error::Error::DeviceReadTimeout`] and the
//! channel is closed. Reconnect to continue.
//!
//! ```no_run
//! use trezor_client::{find_devices, ThpConfig};
//!
//! # fn main() -> trezor_client::Result<()> {
//! let config = ThpConfig {
//!     app_name: "My App".to_owned(),
//!     ..Default::default()
//! };
//! let device = find_devices(false).pop().expect("no device found");
//! let mut trezor = device.connect_with(&config)?;
//! if trezor.thp_needs_pairing() {
//!     println!("Please confirm pairing on your Trezor");
//!     trezor.thp_pair_skip()?;
//! }
//! trezor.init_device(None)?;
//! # Ok(())
//! # }
//! ```

pub(crate) mod crypto;

/// Configuration of the Trezor Host Protocol connection.
///
/// Only used when the device communicates using THP, ignored otherwise.
#[derive(Clone, Debug)]
pub struct ThpConfig {
    /// Human-readable name of the application, displayed on the device during pairing.
    pub app_name: String,
    /// Human-readable name of the host computer, displayed on the device during pairing.
    /// Defaults to the host name reported by the operating system.
    pub host_name: String,
    /// If the device is locked, ask the user to unlock it when the channel is being established.
    /// When `false`, connecting to a locked device fails with
    /// [`crate::transport::error::ThpChannelError::DeviceLocked`].
    pub try_to_unlock: bool,
}

impl Default for ThpConfig {
    fn default() -> Self {
        Self {
            app_name: "trezor-client".to_owned(),
            host_name: default_host_name(),
            try_to_unlock: true,
        }
    }
}

fn default_host_name() -> String {
    hostname::get()
        .ok()
        .and_then(|name| name.into_string().ok())
        .map(|name| name.trim().to_owned())
        .filter(|name| !name.is_empty())
        .unwrap_or_else(|| "Unknown host".to_owned())
}

/// Outcome of the THP handshake: whether the device recognized the host as paired.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ThpPairingState {
    /// The host is not paired, pairing is required before the channel can be used.
    Unpaired,
    /// The host provided a valid credential. The user may need to confirm the connection on the
    /// device.
    Paired,
    /// The host provided a valid credential and no user confirmation is required.
    PairedAutoconnect,
}

impl ThpPairingState {
    pub fn is_paired(&self) -> bool {
        !matches!(self, Self::Unpaired)
    }
}

impl From<trezor_thp::channel::PairingState> for ThpPairingState {
    fn from(state: trezor_thp::channel::PairingState) -> Self {
        use trezor_thp::channel::PairingState;
        match state {
            PairingState::Unpaired => Self::Unpaired,
            PairingState::Paired => Self::Paired,
            PairingState::PairedAutoconnect => Self::PairedAutoconnect,
        }
    }
}
