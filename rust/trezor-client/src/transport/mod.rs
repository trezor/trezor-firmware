use crate::protos::MessageType;
use protocol::BoxedLink;
use std::fmt;

pub mod error;
pub(crate) mod protocol;
pub(crate) mod thp;
pub mod udp;
pub mod webusb;

pub use protocol::Link;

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

impl AvailableDeviceTransport {
    /// Open a link to the device.
    pub(crate) fn open_link(&self) -> Result<BoxedLink, error::Error> {
        match self {
            AvailableDeviceTransport::WebUsb(t) => webusb::open_link(t),
            AvailableDeviceTransport::Udp(t) => udp::open_link(t),
        }
    }

    /// Open a link to the DebugLink of the device.
    pub(crate) fn open_debuglink(&self) -> Result<BoxedLink, error::Error> {
        match self {
            AvailableDeviceTransport::WebUsb(t) => webusb::open_debuglink(t),
            AvailableDeviceTransport::Udp(t) => udp::open_debuglink(t),
        }
    }
}

/// A protobuf message accompanied by the message type.  This type is used to pass messages to the
/// device and to contain messages received from the device.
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
