//! # Error Handling

#[cfg(feature = "client")]
use crate::transport::error::Error as TransportError;
use crate::{protos, responses::InteractionType};

/// Trezor result type. Aliased to [`std::result::Result`] with the error type
/// set to [`Error`].
pub type Result<T, E = Error> = std::result::Result<T, E>;

/// Trezor error.
#[derive(Debug, thiserror::Error)]
pub enum Error {
    #[cfg(feature = "client")]
    /// Less than one device was plugged in.
    #[error("Trezor device not found")]
    NoDeviceFound,
    #[cfg(feature = "client")]
    /// More than one device was plugged in.
    #[error("multiple Trezor devices found")]
    DeviceNotUnique,
    #[cfg(feature = "client")]
    /// The DebugLink of the device is unknown, see [`crate::Trezor::debuglink`].
    #[error("DebugLink not available")]
    DebugLinkUnavailable,
    /// The device returned an invalid signature.
    #[error("device returned invalid signature")]
    MalformedSignature,
    #[cfg(feature = "client")]
    /// Transport error connecting to device.
    #[error("transport connect: {0}")]
    TransportConnect(#[source] TransportError),
    #[cfg(feature = "client")]
    /// Transport error while sending a message.
    #[error("transport sending message: {0}")]
    TransportSendMessage(#[source] TransportError),
    #[cfg(feature = "client")]
    /// Transport error while receiving a message.
    #[error("transport receiving message: {0}")]
    TransportReceiveMessage(#[source] TransportError),
    /// Received an unexpected message type from the device.
    #[error("received unexpected message type: {0:?}")]
    UnexpectedMessageType(protos::MessageType),
    /// Received a message of an unknown type from the device.
    #[error("received unknown message type: {0}")]
    InvalidMessageType(u16),
    /// Error reading or writing protobuf messages.
    #[error(transparent)]
    Protobuf(#[from] protobuf::Error),
    /// A failure message was returned by the device.
    #[error("failure received: code={:?} message=\"{}\"", .0.code(), .0.message())]
    FailureResponse(protos::Failure),
    /// An unexpected interaction request was returned by the device.
    #[error("unexpected interaction request: {0:?}")]
    UnexpectedInteractionRequest(InteractionType),
    /// The device referenced a non-existing input or output index.
    #[error("device referenced non-existing input or output index: {0}")]
    TxRequestInvalidIndex(usize),

    /// User provided invalid PSBT.
    #[error("invalid PSBT: {0}")]
    InvalidPsbt(String),

    /// The requested wallet cannot be opened with the passphrase settings of the device, see
    /// [`crate::requests::Passphrase::resolve`].
    #[error("cannot open the wallet: {0}")]
    Passphrase(&'static str),

    #[cfg(feature = "client")]
    /// Trezor Host Protocol error. Errors of the THP channel itself are reported as transport
    /// errors, see [`crate::transport::error::ThpChannelError`].
    #[error(transparent)]
    Thp(#[from] ThpError),

    // bitcoin
    /// Error in Base58 decoding
    #[cfg(feature = "bitcoin")]
    #[error(transparent)]
    Base58(#[from] bitcoin::base58::Error),
    /// The device referenced an unknown TXID.
    #[cfg(feature = "bitcoin")]
    #[error("device referenced unknown TXID: {0}")]
    TxRequestUnknownTxid(bitcoin::hashes::sha256d::Hash),
    /// The PSBT is missing the full tx for given input.
    #[cfg(feature = "bitcoin")]
    #[error("PSBT missing input tx: {0}")]
    PsbtMissingInputTx(bitcoin::hashes::sha256d::Hash),
    /// Device produced invalid TxRequest message.
    #[cfg(feature = "bitcoin")]
    #[error("malformed TxRequest: {0:?}")]
    MalformedTxRequest(protos::TxRequest),
    /// The device cannot sign a transaction with this script.
    #[cfg(feature = "bitcoin")]
    #[error("unsupported script: {0}")]
    UnsupportedScript(bitcoin::ScriptBuf),
    /// The device did not provide a valid signature of the PSBT input with this index, e.g.
    /// because the PSBT does not describe the input or the output it spends consistently.
    #[cfg(feature = "bitcoin")]
    #[error("no valid signature of input {0}")]
    InvalidSignature(usize),
    /// Error encoding/decoding a Bitcoin data structure.
    #[cfg(feature = "bitcoin")]
    #[error(transparent)]
    BitcoinEncode(#[from] bitcoin::consensus::encode::Error),
    /// Elliptic curve crypto error.
    #[cfg(feature = "bitcoin")]
    #[error(transparent)]
    Secp256k1(#[from] bitcoin::secp256k1::Error),
    /// Bip32 error.
    #[cfg(feature = "bitcoin")]
    #[error(transparent)]
    Bip32(#[from] bitcoin::bip32::Error),
    /// Address error.
    #[cfg(feature = "bitcoin")]
    #[error(transparent)]
    Address(#[from] bitcoin::address::ParseError),
}

#[cfg(feature = "client")]
/// Trezor Host Protocol error, see [`Error::Thp`].
#[derive(Debug, thiserror::Error)]
#[non_exhaustive]
pub enum ThpError {
    /// The operation requires a device that uses the Trezor Host Protocol.
    #[error("operation requires a device using the Trezor Host Protocol")]
    NotThpDevice,
    /// The host must be paired with the device before using it.
    #[error("the host is not paired with the device")]
    NotPaired,
    /// The device does not offer the requested pairing method.
    #[error("pairing method not supported by the device: {0:?}")]
    PairingMethodNotSupported(protos::ThpPairingMethod),
    /// The operation is not possible in the current phase of the THP channel.
    #[error("invalid THP channel state: {0}")]
    InvalidState(&'static str),
    /// Pairing code entered by the user has invalid format.
    #[error("pairing code must consist of 6 digits")]
    InvalidCode,
    /// Verification of the pairing failed, the connection may be under attack. The channel is
    /// closed.
    #[error("THP pairing verification failed: {0}")]
    PairingVerification(&'static str),
    /// Received a message with invalid contents.
    #[error("received invalid THP message: {0}")]
    InvalidMessage(&'static str),
    /// Received an unexpected message type during pairing.
    #[error("received unexpected message type during pairing: {0}")]
    UnexpectedMessageType(u16),
}
