//! # Error Handling

/// Trezor error.
#[derive(Debug, thiserror::Error)]
pub enum Error {
    /// [rusb] error.
    #[error(transparent)]
    Usb(#[from] rusb::Error),

    /// [std::io] error.
    #[error(transparent)]
    IO(#[from] std::io::Error),

    /// The device to connect to was not found.
    #[error("the device to connect to was not found")]
    DeviceNotFound,

    /// The device is no longer available.
    #[error("the device is no longer available")]
    DeviceDisconnected,

    /// The device produced a data chunk of unexpected size.
    #[error("the device produced a data chunk of unexpected size")]
    UnexpectedChunkSizeFromDevice(usize),

    /// Timeout expired while reading from device.
    #[error("timeout expired while reading from device")]
    DeviceReadTimeout,

    /// The device sent a chunk with a wrong magic value.
    #[error("the device sent a chunk with a wrong magic value")]
    DeviceBadMagic,

    /// The device sent a message with a wrong session id.
    #[error("the device sent a message with a wrong session id")]
    DeviceBadSessionId,

    /// The device sent an unexpected sequence number.
    #[error("the device sent an unexpected sequence number")]
    DeviceUnexpectedSequenceNumber,

    /// Received a non-existing message type from the device.
    #[error("received a non-existing message type from the device")]
    InvalidMessageType(u32),

    /// Unable to determine device serial number.
    #[error("unable to determine device serial number")]
    NoDeviceSerial,

    /// Error reading or writing protobuf messages.
    #[error(transparent)]
    Protobuf(#[from] protobuf::Error),

    /// Error of the Trezor Host Protocol channel.
    #[error(transparent)]
    Thp(#[from] ThpChannelError),
}

/// Error of the Trezor Host Protocol channel, see [`Error::Thp`].
#[derive(Debug, thiserror::Error)]
#[non_exhaustive]
pub enum ThpChannelError {
    /// The device did not acknowledge a message despite retransmissions.
    #[error("timeout expired while waiting for the device to acknowledge a message")]
    AckTimeout,

    /// The device is locked and the channel cannot be established, see
    /// [`crate::ThpConfig::try_to_unlock`].
    #[error("the device is locked")]
    DeviceLocked,

    /// The device reported an error. The channel can no longer be used.
    #[error("the device reported a THP transport error: {0}")]
    DeviceError(&'static str),

    /// Malformed or unexpected data from the device, or a failed cryptographic operation.
    #[error("THP protocol error: {0}")]
    Protocol(&'static str),

    /// The message cannot be sent, e.g. because it is too long. The channel remains usable.
    #[error("the message cannot be sent over THP: {0}")]
    InvalidMessage(&'static str),

    /// The channel was closed, e.g. because pairing failed. Reconnect to the device.
    #[error("the THP channel was closed, reconnect to the device")]
    ChannelClosed,
}

impl From<trezor_thp::Error> for Error {
    fn from(error: trezor_thp::Error) -> Self {
        ThpChannelError::Protocol(error.as_str()).into()
    }
}
