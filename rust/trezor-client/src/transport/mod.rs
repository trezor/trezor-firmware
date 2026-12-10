use super::{AvailableDevice, Model};
use crate::{protos::MessageType, Config};
use std::fmt;

pub mod error;
pub mod protocol;
pub mod thp;
pub mod udp;
pub mod webusb;

pub use thp::ThpTransport;

/// Protocol used to communicate with a device.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ProtocolVersion {
    /// The original unencrypted protocol ("codec v1").
    V1,
    /// [Trezor Host Protocol](crate::thp), used by Trezor Safe 7 and newer models.
    Thp,
}

/// An available transport for a Trezor device, containing any of the different supported
/// transports.
#[derive(Clone, Debug)]
pub enum AvailableDeviceTransport {
    WebUsb(webusb::AvailableWebUsbTransport),
    Udp(udp::AvailableUdpTransport),
}

impl fmt::Display for AvailableDeviceTransport {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            AvailableDeviceTransport::WebUsb(ref t) => write!(f, "{}", t),
            AvailableDeviceTransport::Udp(ref t) => write!(f, "{}", t),
        }
    }
}

/// A protobuf message accompanied by the message type.  This type is used to pass messages over the
/// transport and used to contain messages received from the transport.
pub struct ProtoMessage(pub MessageType, pub Vec<u8>);

impl ProtoMessage {
    pub fn new(mt: MessageType, payload: Vec<u8>) -> ProtoMessage {
        ProtoMessage(mt, payload)
    }
    pub fn message_type(&self) -> MessageType {
        self.0
    }
    pub fn payload(&self) -> &[u8] {
        &self.1
    }
    pub fn into_payload(self) -> Vec<u8> {
        self.1
    }

    /// Take the payload from the ProtoMessage and parse it to a protobuf message.
    pub fn into_message<M: protobuf::Message>(self) -> Result<M, protobuf::Error> {
        protobuf::Message::parse_from_bytes(&self.into_payload())
    }
}

/// The transport interface that is implemented by the different ways to communicate with a Trezor
/// device.
pub trait Transport: Sync + Send {
    fn session_begin(&mut self) -> Result<(), error::Error>;
    fn session_end(&mut self) -> Result<(), error::Error>;

    fn write_message(&mut self, message: ProtoMessage) -> Result<(), error::Error>;
    fn read_message(&mut self) -> Result<ProtoMessage, error::Error>;

    /// Returns the THP transport if the device communicates using the Trezor Host Protocol.
    fn as_thp(&self) -> Option<&ThpTransport> {
        None
    }

    /// Returns the THP transport if the device communicates using the Trezor Host Protocol.
    fn as_thp_mut(&mut self) -> Option<&mut ThpTransport> {
        None
    }

    /// Protocol used by this transport.
    fn protocol_version(&self) -> ProtocolVersion {
        match self.as_thp() {
            Some(_) => ProtocolVersion::Thp,
            None => ProtocolVersion::V1,
        }
    }
}

/// A delegation method to connect an available device transport.  It delegates to the different
/// transport types.
///
/// To detect the protocol, a `Cancel` message is sent to the device. On a device using protocol
/// v1, this aborts any operation in progress.
pub fn connect(
    available_device: &AvailableDevice,
    config: &Config,
) -> Result<Box<dyn Transport>, error::Error> {
    match available_device.transport {
        AvailableDeviceTransport::WebUsb(_) => {
            webusb::WebUsbTransport::connect(available_device, config)
        }
        AvailableDeviceTransport::Udp(_) => udp::UdpTransport::connect(available_device, config),
    }
}

/// Connect to the DebugLink of an available device, which always uses protocol v1.
pub fn connect_debuglink(
    available_device: &AvailableDevice,
) -> Result<Box<dyn Transport>, error::Error> {
    match available_device.transport {
        AvailableDeviceTransport::WebUsb(_) => {
            webusb::WebUsbTransport::connect_debuglink(available_device)
        }
        AvailableDeviceTransport::Udp(_) => udp::UdpTransport::connect_debuglink(available_device),
    }
}

/// Create a transport for the protocol the device uses, which is detected by probing the device.
/// This aborts any operation in progress on a device using protocol v1.
fn protocol_transport<L, T>(
    mut link: L,
    config: &Config,
    v1_transport: impl FnOnce(L) -> T,
) -> Result<Box<dyn Transport>, error::Error>
where
    L: protocol::Link + Send + Sync + 'static,
    T: Transport + 'static,
{
    if !protocol::probe_thp(&mut link)? {
        return Ok(Box::new(v1_transport(link)));
    }
    Ok(Box::new(ThpTransport::connect(Box::new(link), config)?))
}

// A collection of transport-global constants.
mod constants {
    pub(crate) const DEV_TREZOR_LEGACY: (u16, u16) = (0x534C, 0x0001);
    pub(crate) const DEV_TREZOR: (u16, u16) = (0x1209, 0x53C1);
    pub(crate) const DEV_TREZOR_BOOTLOADER: (u16, u16) = (0x1209, 0x53C0);
}

/// Derive the Trezor model from the USB device.
pub(crate) fn derive_model(dev_id: (u16, u16)) -> Option<Model> {
    match dev_id {
        constants::DEV_TREZOR_LEGACY => Some(Model::TrezorLegacy),
        constants::DEV_TREZOR => Some(Model::Trezor),
        constants::DEV_TREZOR_BOOTLOADER => Some(Model::TrezorBootloader),
        _ => None,
    }
}
