//! Protocols used to exchange messages with a device.
//!
//! [`v1`] encodes and decodes messages of the original protocol without doing any I/O, e.g. for
//! applications that handle communication with the device themselves.

use crate::protos::MessageType;

#[cfg(feature = "client")]
pub(crate) mod blocking;
pub mod v1;

#[cfg(feature = "client")]
pub(crate) use blocking::Protocol;
#[cfg(feature = "client")]
pub use blocking::ProtocolVersion;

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
