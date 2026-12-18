//! Configuration of the connection to a device.

use crate::thp::PairingCredential;

/// Configuration of the connection to a device, see [`Config::new`].
///
/// So far only used with devices that communicate using the [Trezor Host Protocol](crate::thp),
/// e.g. to show the names of the application and of the host during pairing.
#[derive(Clone, Debug)]
pub struct Config {
    /// Human-readable name of the application, displayed on the device during pairing.
    pub app_name: String,
    /// Human-readable name of the host computer, displayed on the device during pairing.
    /// Defaults to the host name reported by the operating system.
    pub host_name: String,
    /// Pairing credentials obtained during previous connections, see
    /// [`crate::Trezor::request_credential`]. The matching credential (if any) is selected
    /// automatically, the last one if several match the device.
    pub credentials: Vec<PairingCredential>,
    /// If the device is locked, ask the user to unlock it when the channel is being established.
    /// When `false`, connecting to a locked device fails with
    /// [`crate::transport::error::ThpChannelError::DeviceLocked`].
    pub try_to_unlock: bool,
}

impl Config {
    /// Configuration for the application called `app_name`, without credentials, unlocking the
    /// device if needed.
    pub fn new(app_name: impl Into<String>) -> Self {
        Self {
            app_name: app_name.into(),
            host_name: default_host_name(),
            credentials: Vec::new(),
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
