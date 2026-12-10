use crate::{
    error::{Error, Result},
    messages::TrezorMessage,
    protos, requests,
    responses::InteractionType,
    Trezor,
};
use std::fmt;

// Some types with raw protos that we use in the public interface so they have to be exported.
pub use protos::{
    button_request::ButtonRequestType, pin_matrix_request::PinMatrixRequestType, Features,
};

#[cfg(feature = "bitcoin")]
pub use protos::InputScriptType;

//TODO(stevenroose) should this be FnOnce and put in an FnBox?
/// Function to be passed to the `Trezor.call` method to process the Trezor response message into a
/// general-purpose type.
pub type ResultHandler<'a, T, R> = dyn Fn(&'a mut Trezor, R) -> Result<T>;

/// A button request message sent by the device.
pub struct ButtonRequest<'a, T, R: TrezorMessage> {
    pub message: protos::ButtonRequest,
    pub client: &'a mut Trezor,
    pub result_handler: Box<ResultHandler<'a, T, R>>,
}

impl<'a, T, R: TrezorMessage> fmt::Debug for ButtonRequest<'a, T, R> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        fmt::Debug::fmt(&self.message, f)
    }
}

impl<'a, T, R: TrezorMessage> ButtonRequest<'a, T, R> {
    /// The type of button request.
    pub fn request_type(&self) -> ButtonRequestType {
        self.message.code()
    }

    /// Ack the request and get the next message from the device.
    pub fn ack(self) -> Result<TrezorResponse<'a, T, R>> {
        self.client.call(protos::ButtonAck::new(), self.result_handler)
    }
}

/// A response from a Trezor device.  On every message exchange, instead of the expected/desired
/// response, the Trezor can ask for some user interaction, or can send a failure.
#[derive(Debug)]
pub enum TrezorResponse<'a, T, R: TrezorMessage> {
    Ok(T),
    Failure(protos::Failure),
    ButtonRequest(ButtonRequest<'a, T, R>),
}

impl<'a, T, R: TrezorMessage> fmt::Display for TrezorResponse<'a, T, R> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            // TODO(stevenroose) should we make T: Debug?
            TrezorResponse::Ok(ref _m) => f.write_str("Ok"),
            TrezorResponse::Failure(ref m) => write!(f, "Failure: {:?}", m),
            TrezorResponse::ButtonRequest(ref r) => write!(f, "ButtonRequest: {:?}", r),
        }
    }
}

impl<'a, T, R: TrezorMessage> TrezorResponse<'a, T, R> {
    /// Get the actual `Ok` response value or an error if not `Ok`.
    pub fn ok(self) -> Result<T> {
        match self {
            TrezorResponse::Ok(m) => Ok(m),
            TrezorResponse::Failure(m) => Err(Error::FailureResponse(m)),
            TrezorResponse::ButtonRequest(_) => {
                Err(Error::UnexpectedInteractionRequest(InteractionType::Button))
            }
        }
    }

    /// Get the button request object or an error if not `ButtonRequest`.
    pub fn button_request(self) -> Result<ButtonRequest<'a, T, R>> {
        match self {
            TrezorResponse::ButtonRequest(r) => Ok(r),
            TrezorResponse::Ok(_) => Err(Error::UnexpectedMessageType(R::MESSAGE_TYPE)),
            TrezorResponse::Failure(m) => Err(Error::FailureResponse(m)),
        }
    }
}

pub fn handle_interaction<T, R: TrezorMessage>(resp: TrezorResponse<'_, T, R>) -> Result<T> {
    match resp {
        TrezorResponse::Ok(res) => Ok(res),
        TrezorResponse::Failure(_) => resp.ok(), // assering ok() returns the failure error
        TrezorResponse::ButtonRequest(req) => handle_interaction(req.ack()?),
    }
}

/// When resetting the device, it will ask for entropy to aid key generation.
pub struct EntropyRequest<'a> {
    pub client: &'a mut Trezor,
}

impl<'a> EntropyRequest<'a> {
    /// Provide exactly 32 bytes or entropy.
    pub fn ack_entropy(self, entropy: Vec<u8>) -> Result<TrezorResponse<'a, (), protos::Success>> {
        self.client.call(requests::entropy_ack(entropy)?, Box::new(|_, _| Ok(())))
    }
}
