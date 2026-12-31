//! Parsers of responses received from the device, without doing any I/O.
//!
//! The client parses the responses using these functions. Applications that handle the
//! communication with the device themselves can decode the messages using [`crate::protocol::v1`]
//! and build the requests using [`crate::requests`].

use crate::{
    error::{Error, Result},
    protos::{self, MessageType},
    TrezorMessage,
};
use protobuf::{Enum, Message};

/// The different types of user interactions the Trezor device can request.
#[derive(PartialEq, Eq, Clone, Debug)]
pub enum InteractionType {
    Button,
    PinMatrix,
    Passphrase,
}

/// Response to a request: the expected message `R`, a failure, or a request for an interaction,
/// which needs to be answered before the device sends the next response.
#[derive(Debug)]
pub enum Response<R> {
    /// The expected message.
    Ok(R),
    /// The request failed, e.g. because the user cancelled the action on the device.
    Failure(protos::Failure),
    /// The user needs to confirm an action on the device, answer with `ButtonAck`.
    ButtonRequest(protos::ButtonRequest),
    /// The Trezor One asks for the PIN, answer with [`crate::requests::pin_matrix_ack`] or
    /// `Cancel`.
    PinMatrixRequest(protos::PinMatrixRequest),
    /// The device asks for the passphrase while opening a wallet with protocol v1, answer with
    /// [`crate::requests::passphrase_ack`].
    PassphraseRequest(protos::PassphraseRequest),
}

impl<R: TrezorMessage> Response<R> {
    /// Parse a message received from the device, e.g. decoded by
    /// [`crate::protocol::v1::Decoder`] or [`crate::protocol::v1::parse_frame`]. Fails with
    /// [`Error::InvalidMessageType`] if the message type is unknown, and with
    /// [`Error::UnexpectedMessageType`] if the message is none of the messages above.
    pub fn parse(message_type: u16, payload: &[u8]) -> Result<Self> {
        let message_type = MessageType::from_i32(message_type.into())
            .ok_or(Error::InvalidMessageType(message_type))?;
        if message_type == R::MESSAGE_TYPE {
            return Ok(Self::Ok(R::parse_from_bytes(payload)?));
        }
        Ok(match message_type {
            MessageType::MessageType_Failure => {
                Self::Failure(protos::Failure::parse_from_bytes(payload)?)
            }
            MessageType::MessageType_ButtonRequest => {
                Self::ButtonRequest(protos::ButtonRequest::parse_from_bytes(payload)?)
            }
            MessageType::MessageType_PinMatrixRequest => {
                Self::PinMatrixRequest(protos::PinMatrixRequest::parse_from_bytes(payload)?)
            }
            MessageType::MessageType_PassphraseRequest => {
                Self::PassphraseRequest(protos::PassphraseRequest::parse_from_bytes(payload)?)
            }
            message_type => return Err(Error::UnexpectedMessageType(message_type)),
        })
    }

    /// The expected message, or an error if the request failed or the device asks for an
    /// interaction.
    pub fn ok(self) -> Result<R> {
        let interaction = match self {
            Response::Ok(message) => return Ok(message),
            Response::Failure(failure) => return Err(Error::FailureResponse(failure)),
            Response::ButtonRequest(_) => InteractionType::Button,
            Response::PinMatrixRequest(_) => InteractionType::PinMatrix,
            Response::PassphraseRequest(_) => InteractionType::Passphrase,
        };
        Err(Error::UnexpectedInteractionRequest(interaction))
    }
}

/// The fingerprint of the root key of the wallet in a response to
/// [`crate::requests::get_root_fingerprint`], as in the key origins of a PSBT.
pub fn root_fingerprint(response: &protos::PublicKey) -> [u8; 4] {
    // The parent fingerprint of `m/0'`.
    response.node.fingerprint().to_be_bytes()
}

#[cfg(feature = "bitcoin")]
pub use self::bitcoin::*;

#[cfg(feature = "bitcoin")]
mod bitcoin {
    use crate::{error::Result, protos, utils};
    use bitcoin::{
        address::NetworkUnchecked, bip32::Xpub, network::Network,
        secp256k1::ecdsa::RecoverableSignature, Address,
    };

    /// The extended public key in a response to `GetPublicKey`.
    pub fn public_key(response: &protos::PublicKey) -> Result<Xpub> {
        Ok(response.xpub().parse()?)
    }

    /// The address in a response to `GetAddress`.
    pub fn address(response: &protos::Address, network: Network) -> Result<Address> {
        parse_address(response.address(), network)
    }

    /// The address and the signature in a response to `SignMessage`.
    pub fn message_signature(
        response: &protos::MessageSignature,
        network: Network,
    ) -> Result<(Address, RecoverableSignature)> {
        let address = parse_address(response.address(), network)?;
        let signature = utils::parse_recoverable_signature(response.signature())?;
        Ok((address, signature))
    }

    fn parse_address(address: &str, network: Network) -> Result<Address> {
        Ok(address.parse::<Address<NetworkUnchecked>>()?.require_network(network)?)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Parse `message` as a response to a request expecting `Success`.
    fn parse<M: TrezorMessage>(message: &M) -> Result<Response<protos::Success>> {
        Response::parse(M::MESSAGE_TYPE as u16, &message.write_to_bytes().unwrap())
    }

    #[test]
    fn test_parse() {
        let mut success = protos::Success::new();
        success.set_message("ok".to_owned());
        let response = parse(&success).unwrap();
        assert!(matches!(response, Response::Ok(ref m) if m.message() == "ok"));
        assert_eq!(response.ok().unwrap(), success);

        let mut failure = protos::Failure::new();
        failure.set_code(protos::failure::FailureType::Failure_ActionCancelled);
        let response = parse(&failure).unwrap();
        assert!(matches!(response, Response::Failure(ref f) if *f == failure));
        assert!(matches!(response.ok(), Err(Error::FailureResponse(_))));

        let response = parse(&protos::ButtonRequest::new()).unwrap();
        assert!(matches!(response, Response::ButtonRequest(_)));
        let response = parse(&protos::PinMatrixRequest::new()).unwrap();
        assert!(matches!(response, Response::PinMatrixRequest(_)));
        let response = parse(&protos::PassphraseRequest::new()).unwrap();
        assert!(matches!(response, Response::PassphraseRequest(_)));

        assert!(matches!(
            parse(&protos::GetFeatures::new()),
            Err(Error::UnexpectedMessageType(MessageType::MessageType_GetFeatures))
        ));
        assert!(matches!(
            Response::<protos::Success>::parse(0xffff, &[]),
            Err(Error::InvalidMessageType(0xffff))
        ));
        assert!(matches!(
            Response::<protos::Success>::parse(MessageType::MessageType_Success as u16, &[0xff]),
            Err(Error::Protobuf(_))
        ));
    }

    #[cfg(feature = "bitcoin")]
    #[test]
    fn test_bitcoin() {
        use ::bitcoin::Network;

        let mut response = protos::Address::new();
        response.set_address("tb1qw508d6qejxtdg4y5r3zarvary0c5xw7kxpjzsx".to_owned());
        let parsed = address(&response, Network::Testnet).unwrap();
        assert_eq!(parsed.to_string(), response.address());
        assert!(matches!(address(&response, Network::Bitcoin), Err(Error::Address(_))));
        response.set_address("invalid".to_owned());
        assert!(matches!(address(&response, Network::Testnet), Err(Error::Address(_))));

        let mut response = protos::PublicKey::new();
        response.set_xpub("invalid".to_owned());
        assert!(matches!(public_key(&response), Err(Error::Bip32(_))));

        let mut response = protos::MessageSignature::new();
        response.set_address("1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa".to_owned());
        let mut signature = vec![1; 65];
        signature[0] = 32; // compressed key, recovery ID 1
        response.set_signature(signature);
        let (_, signature) = message_signature(&response, Network::Bitcoin).unwrap();
        assert_eq!(signature.serialize_compact().0.to_i32(), 1);
        response.set_signature(vec![1; 64]);
        assert!(matches!(message_signature(&response, Network::Bitcoin), Err(Error::Secp256k1(_))));
    }
}
