//! Finding devices and connecting to them.

use crate::{
    client::{self, Trezor},
    error::{Error, Result},
    protocol::Protocol,
    transport::{self, AvailableDeviceTransport},
    Config,
};
use std::fmt;
use tracing::{debug, warn};

/// A device found by the `find_devices()` method.  It can be connected to using the `connect()`
/// method. The model of the device is reported in its features, see [`Trezor::features`].
#[derive(Clone, Debug)]
pub struct AvailableDevice {
    pub(crate) transport: AvailableDeviceTransport,
}

impl fmt::Display for AvailableDevice {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let kind = if self.is_emulator() {
            "Trezor Emulator"
        } else if self.in_bootloader() {
            "Trezor (bootloader)"
        } else {
            "Trezor"
        };
        write!(f, "{} ({})", kind, self.path())
    }
}

impl AvailableDevice {
    /// Path of the device, e.g. `webusb:001:4` or `udp:127.0.0.1:21324`, in the same format as in
    /// trezorlib, see [`find_devices`].
    pub fn path(&self) -> String {
        self.transport.to_string()
    }

    /// True if the device is the emulator, which is connected over UDP.
    pub fn is_emulator(&self) -> bool {
        matches!(self.transport, AvailableDeviceTransport::Udp(_))
    }

    /// True if the device is in bootloader mode. Not detected for the emulator.
    pub fn in_bootloader(&self) -> bool {
        match &self.transport {
            #[cfg(feature = "webusb")]
            AvailableDeviceTransport::WebUsb(t) => t.bootloader,
            _ => false,
        }
    }

    /// Connect to the device.
    ///
    /// To detect the protocol, a `Cancel` message is sent to the device. On a device using
    /// protocol v1, this aborts any operation in progress, e.g. one started by another
    /// application.
    ///
    /// For THP devices, this allocates a new channel and performs the handshake, using a
    /// matching credential from `config` if there is one. If the device is locked, the user
    /// may be asked to unlock it, see [`Config::try_to_unlock`].
    pub fn connect(self, config: &Config) -> Result<Trezor> {
        let link = self.transport.open_link().map_err(Error::TransportConnect)?;
        let protocol = Protocol::connect(link, config).map_err(Error::TransportConnect)?;
        Ok(client::new_trezor(Some(self), protocol))
    }

    /// Connect to the DebugLink of the device, which is available on the emulator and on
    /// devices with debug firmware. It can be used together with a connection made by
    /// [`AvailableDevice::connect`].
    ///
    /// The DebugLink always uses protocol v1 and does not require pairing.
    pub fn connect_debuglink(&self) -> Result<Trezor> {
        let link = self.transport.open_debuglink().map_err(Error::TransportConnect)?;
        Ok(client::new_trezor(Some(self.clone()), Protocol::v1(link)))
    }
}

/// Search for all available devices.
pub fn find_devices() -> Vec<AvailableDevice> {
    find_devices_by_path(None)
}

/// Search for available devices like [`find_devices`], but if `path` is given, only the device
/// whose [`AvailableDevice::path`] equals it is returned, or if there is none, the devices whose
/// path starts with it.
/// For example, `udp:127.0.0.1:31024` selects the emulator listening on that port, `webusb` any
/// device connected over USB.
pub fn find_devices_by_path(path: Option<&str>) -> Vec<AvailableDevice> {
    // Whether devices with the given path prefix can match `path`.
    let search =
        |prefix: &str| path.is_none_or(|path| path.starts_with(prefix) || prefix.starts_with(path));
    let mut devices = vec![];

    #[cfg(feature = "webusb")]
    if search("webusb") {
        match transport::webusb::find_devices() {
            Ok(usb) => devices.extend(usb),
            Err(err) => warn!("{}", Error::TransportConnect(err)),
        }
    }

    if search("udp") {
        let mut udp = vec![];
        for address in udp_addresses(path) {
            match transport::udp::find_devices(address) {
                Ok(found) => udp.extend(found),
                Err(err) => warn!("{}", Error::TransportConnect(err)),
            }
        }
        // E.g. `udp:127.0.0.1` names the default address.
        udp.dedup_by(|a, b| a.path() == b.path());
        devices.extend(udp);
    }

    if let Some(path) = path {
        // E.g. `webusb:001:1` selects that device, not `webusb:001:10`.
        let exact = devices.iter().any(|device| device.path() == path);
        devices.retain(|device| match exact {
            true => device.path() == path,
            false => device.path().starts_with(path),
        });
    }
    devices
}

/// The addresses of the emulators that `path` can select, see [`find_devices_by_path`]: the one
/// in `path`, e.g. `udp:127.0.0.1:31024`, and the default one (`None`) if its path starts with
/// `path`, e.g. `udp:` or `udp:127.0.0.1:2132`.
fn udp_addresses(path: Option<&str>) -> Vec<Option<&str>> {
    let address = path.and_then(|path| path.strip_prefix("udp:")).filter(|a| !a.is_empty());
    let default = path.is_none_or(|path| transport::udp::default_path().starts_with(path));
    address.map(Some).into_iter().chain(default.then_some(None)).collect()
}

/// Try to get a single device, see [`find_devices`] for the devices it considers.
/// Can error if there are multiple or no devices available.
pub fn unique(config: &Config) -> Result<Trezor> {
    let mut devices = find_devices();
    match devices.len() {
        0 => Err(Error::NoDeviceFound),
        1 => Ok(devices.remove(0).connect(config)?),
        _ => {
            debug!("Trezor devices found: {:?}", devices);
            Err(Error::DeviceNotUnique)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_udp_addresses() {
        assert_eq!(udp_addresses(None), [None]);
        assert_eq!(udp_addresses(Some("udp")), [None]);
        assert_eq!(udp_addresses(Some("udp:")), [None]);
        let address = |a| udp_addresses(Some(a));
        assert_eq!(address("udp:127.0.0.1:2132"), [Some("127.0.0.1:2132"), None]);
        assert_eq!(address("udp:127.0.0.1:21324"), [Some("127.0.0.1:21324"), None]);
        assert_eq!(address("udp:127.0.0.1:31024"), [Some("127.0.0.1:31024")]);
        assert_eq!(address("udp:localhost"), [Some("localhost")]);
    }
}
