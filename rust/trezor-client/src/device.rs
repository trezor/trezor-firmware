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
        write!(f, "{} (transport: {})", kind, &self.transport)
    }
}

impl AvailableDevice {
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
    let mut devices = vec![];

    #[cfg(feature = "webusb")]
    match transport::webusb::find_devices() {
        Ok(usb) => devices.extend(usb),
        Err(err) => {
            warn!("{}", Error::TransportConnect(err))
        }
    };

    match transport::udp::find_devices(None) {
        Ok(udp) => devices.extend(udp),
        Err(err) => {
            warn!("{}", Error::TransportConnect(err))
        }
    };

    devices
}

/// Try to get a single device.
/// Can error if there are multiple or no devices available.
/// For more fine-grained device selection, use `find_devices()`.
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
