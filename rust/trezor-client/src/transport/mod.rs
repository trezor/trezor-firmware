//! Finding devices and opening links to them.

use error::Error;
use std::{fmt, time::Duration};

pub mod error;
pub mod udp;
#[cfg(feature = "webusb")]
pub mod webusb;

/// A link represents a serial connection to send and receive byte chunks from and to a device.
///
/// Implement it to communicate with devices over a medium not supported by this crate, see
/// [`crate::client::trezor_with_link`].
pub trait Link: Send + Sync {
    fn write_chunk(&mut self, chunk: Vec<u8>) -> Result<(), Error>;

    /// Read a chunk, waiting at most `timeout`. Returns `Ok(None)` if the timeout expired.
    fn read_chunk(&mut self, timeout: Duration) -> Result<Option<Vec<u8>>, Error>;
}

pub(crate) type BoxedLink = Box<dyn Link>;

/// An available transport for a Trezor device, containing any of the different supported
/// transports.
#[derive(Clone, Debug)]
pub enum AvailableDeviceTransport {
    #[cfg(feature = "webusb")]
    WebUsb(webusb::AvailableWebUsbTransport),
    Udp(udp::AvailableUdpTransport),
}

impl fmt::Display for AvailableDeviceTransport {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            #[cfg(feature = "webusb")]
            AvailableDeviceTransport::WebUsb(ref t) => write!(f, "{}", t),
            AvailableDeviceTransport::Udp(ref t) => write!(f, "{}", t),
        }
    }
}

impl AvailableDeviceTransport {
    /// Open a link to the device.
    pub(crate) fn open_link(&self) -> Result<BoxedLink, Error> {
        match self {
            #[cfg(feature = "webusb")]
            AvailableDeviceTransport::WebUsb(t) => webusb::open_link(t),
            AvailableDeviceTransport::Udp(t) => udp::open_link(t),
        }
    }

    /// Open a link to the DebugLink of the device.
    pub(crate) fn open_debuglink(&self) -> Result<BoxedLink, Error> {
        match self {
            #[cfg(feature = "webusb")]
            AvailableDeviceTransport::WebUsb(t) => webusb::open_debuglink(t),
            AvailableDeviceTransport::Udp(t) => udp::open_debuglink(t),
        }
    }
}
