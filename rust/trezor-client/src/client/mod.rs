#[cfg(feature = "bitcoin")]
mod bitcoin;
#[cfg(feature = "bitcoin")]
pub use self::bitcoin::*;

#[cfg(feature = "ethereum")]
mod ethereum;
#[cfg(feature = "ethereum")]
pub use ethereum::*;

#[cfg(feature = "solana")]
mod solana;

pub mod common;
pub use common::*;

mod thp;

use crate::{
    error::{Error, Result},
    messages::TrezorMessage,
    protos,
    protos::MessageType::*,
    transport::{ProtoMessage, Transport},
    Model,
};
use protobuf::MessageField;
use tracing::{debug, trace};

/// A Trezor client.
pub struct Trezor {
    model: Model,
    // Cached features for later inspection.
    features: Option<protos::Features>,
    transport: Box<dyn Transport>,
    pin_callback: Option<Box<PinCallback>>,
    /// Answer to the passphrase request expected while opening a wallet with protocol v1, see
    /// [`Trezor::new_session`].
    pending_passphrase: Option<Passphrase>,
}

/// Asks the user for the PIN, see [`Trezor::set_pin_callback`].
type PinCallback = dyn FnMut(PinMatrixRequestType) -> Option<String> + Send + Sync;

/// Create a new Trezor instance with the given transport.
pub fn trezor_with_transport(model: Model, transport: Box<dyn Transport>) -> Trezor {
    Trezor { model, transport, features: None, pin_callback: None, pending_passphrase: None }
}

impl Trezor {
    /// Get the model of the Trezor device.
    pub fn model(&self) -> Model {
        self.model
    }

    /// Set the callback that asks the user for the PIN when the device requests it from the host,
    /// which only the Trezor One does. Other devices ask for the PIN on the device.
    ///
    /// The callback gets the type of the request, e.g. the current or a new PIN, and returns the
    /// PIN encoded using the scrambled matrix shown on the device: each digit is replaced by its
    /// position in the matrix, numbered like a numeric keypad (7 8 9 in the top row). Return
    /// `None` to cancel, the operation then fails with [`Error::FailureResponse`].
    ///
    /// Without a callback, operations for which the device asks for the PIN fail with
    /// [`Error::UnexpectedInteractionRequest`].
    pub fn set_pin_callback(
        &mut self,
        callback: impl FnMut(PinMatrixRequestType) -> Option<String> + Send + Sync + 'static,
    ) {
        self.pin_callback = Some(Box::new(callback));
    }

    /// Features of the device, read the first time they are needed. With the Trezor Host
    /// Protocol, reading them ends the pairing phase like any other request, see
    /// [`Trezor::end_pairing`].
    pub fn features(&mut self) -> Result<&protos::Features> {
        let features = match self.features.take() {
            Some(features) => features,
            None => self.read_features()?,
        };
        Ok(self.features.insert(features))
    }

    /// Read the features of the device again, e.g. after changing its settings.
    pub fn refresh_features(&mut self) -> Result<&protos::Features> {
        let features = self.read_features()?;
        Ok(self.features.insert(features))
    }

    fn read_features(&mut self) -> Result<protos::Features> {
        self.call(protos::GetFeatures::new(), Box::new(|_, m: protos::Features| Ok(m)))?.ok()
    }

    /// Sends a message and returns the raw ProtoMessage struct that was responded by the device.
    /// This method is only exported for users that want to expand the features of this library
    /// f.e. for supporting additional coins etc.
    pub fn call_raw<S: TrezorMessage>(&mut self, message: S) -> Result<ProtoMessage> {
        self.thp_ensure_ready()?;
        let proto_msg = ProtoMessage(S::MESSAGE_TYPE, message.write_to_bytes()?);
        self.transport.write_message(proto_msg).map_err(Error::TransportSendMessage)?;
        self.transport.read_message().map_err(Error::TransportReceiveMessage)
    }

    /// Sends a message and returns the raw response, transparently handling
    /// interaction requests ([`protos::ButtonRequest`], [`protos::PassphraseRequest`])
    /// and [`protos::Failure`].
    ///
    /// Unlike [`Self::call`] it does not require the expected response type up
    /// front, so it can be used for flows where the device may reply with one of
    /// several message types (e.g. `EthereumTxRequest` or
    /// `EthereumDefinitionRequest`).
    pub(crate) fn call_raw_interactive<S: TrezorMessage>(
        &mut self,
        message: S,
    ) -> Result<ProtoMessage> {
        let mut resp = self.call_raw(message)?;
        loop {
            match resp.message_type() {
                MessageType_ButtonRequest => {
                    resp = self.call_raw(protos::ButtonAck::new())?;
                }
                MessageType_PassphraseRequest => {
                    let mut ack = protos::PassphraseAck::new();
                    ack.set_on_device(true);
                    resp = self.call_raw(ack)?;
                }
                MessageType_PinMatrixRequest => {
                    return Err(Error::UnexpectedInteractionRequest(InteractionType::PinMatrix));
                }
                MessageType_Failure => {
                    let failure = resp.into_message()?;
                    return Err(Error::FailureResponse(failure));
                }
                _ => return Ok(resp),
            }
        }
    }

    /// Sends a message without waiting for a response.
    /// Useful for fire-and-forget debug messages such as `DebugLinkDecision`, which the
    /// firmware may not reply to.
    pub fn send_message<S: TrezorMessage>(&mut self, message: S) -> Result<()> {
        self.thp_ensure_ready()?;
        let proto_msg = ProtoMessage(S::MESSAGE_TYPE, message.write_to_bytes()?);
        self.transport.write_message(proto_msg).map_err(Error::TransportSendMessage)
    }

    /// Sends a message and returns a TrezorResponse with either the expected response message,
    /// a failure or an interaction request.
    /// This method is only exported for users that want to expand the features of this library
    /// f.e. for supporting additional coins etc.
    pub fn call<'a, T, S: TrezorMessage, R: TrezorMessage>(
        &'a mut self,
        message: S,
        result_handler: Box<ResultHandler<'a, T, R>>,
    ) -> Result<TrezorResponse<'a, T, R>> {
        trace!("Sending {:?} msg: {:?}", S::MESSAGE_TYPE, message);
        let resp = self.call_raw(message)?;
        if resp.message_type() == R::MESSAGE_TYPE {
            let resp_msg = resp.into_message()?;
            trace!("Received {:?} msg: {:?}", R::MESSAGE_TYPE, resp_msg);
            Ok(TrezorResponse::Ok(result_handler(self, resp_msg)?))
        } else {
            match resp.message_type() {
                MessageType_Failure => {
                    let fail_msg = resp.into_message()?;
                    debug!("Received failure: {:?}", fail_msg);
                    Ok(TrezorResponse::Failure(fail_msg))
                }
                MessageType_ButtonRequest => {
                    let req_msg = resp.into_message()?;
                    trace!("Received ButtonRequest: {:?}", req_msg);
                    Ok(TrezorResponse::ButtonRequest(ButtonRequest {
                        message: req_msg,
                        client: self,
                        result_handler,
                    }))
                }
                MessageType_PinMatrixRequest => {
                    let req_msg: protos::PinMatrixRequest = resp.into_message()?;
                    trace!("Received PinMatrixRequest: {:?}", req_msg);
                    let Some(callback) = self.pin_callback.as_mut() else {
                        // Do not leave the device waiting for the PIN.
                        let _ = self.call_raw(protos::Cancel::new());
                        return Err(Error::UnexpectedInteractionRequest(InteractionType::PinMatrix));
                    };
                    match callback(req_msg.type_()) {
                        Some(pin) => {
                            let mut ack = protos::PinMatrixAck::new();
                            ack.set_pin(pin);
                            self.call(ack, result_handler)
                        }
                        // The device responds with a failure.
                        None => self.call(protos::Cancel::new(), result_handler),
                    }
                }
                MessageType_PassphraseRequest => {
                    let req_msg: protos::PassphraseRequest = resp.into_message()?;
                    trace!("Received PassphraseRequest: {:?}", req_msg);
                    // Only expected while opening a wallet. Otherwise, the device is using a
                    // session other than the one opened by `new_session`, e.g. because another
                    // application started a new one.
                    let Some(passphrase) = self.pending_passphrase.take() else {
                        let _ = self.call_raw(protos::Cancel::new());
                        return Err(Error::UnexpectedInteractionRequest(
                            InteractionType::Passphrase,
                        ));
                    };
                    let mut ack = protos::PassphraseAck::new();
                    match passphrase {
                        Passphrase::Host(passphrase) => ack.set_passphrase(passphrase),
                        Passphrase::OnDevice => ack.set_on_device(true),
                        _ => ack.set_passphrase(String::new()),
                    }
                    self.call(ack, result_handler)
                }
                mtype => {
                    debug!(
                        "Received unexpected msg type: {:?}; raw msg: {}",
                        mtype,
                        hex::encode(resp.into_payload())
                    );
                    Err(Error::UnexpectedMessageType(mtype))
                }
            }
        }
    }

    /// Send the `Initialize` message, which starts a new session with protocol v1.
    pub(crate) fn initialize(&mut self) -> Result<TrezorResponse<'_, Features, Features>> {
        self.call(protos::Initialize::new(), Box::new(|_, m| Ok(m)))
    }

    /// Open the wallet for `passphrase` in a new session, regardless of the protocol used by the
    /// device. Operations that need the seed, e.g. getting addresses or signing, require a
    /// session. Subsequent calls use the new session.
    ///
    /// A locked Trezor One asks for the PIN on the host, which requires a callback set by
    /// [`Trezor::set_pin_callback`].
    ///
    /// If the wallet cannot be opened, a device using protocol v1 does not use the previous
    /// session anymore. With the Trezor Host Protocol, the previous session remains in use.
    ///
    /// With protocol v1, operations fail with [`Error::UnexpectedInteractionRequest`] if the
    /// device asks for the passphrase again, e.g. because another application started a new
    /// session in the meantime. Open the wallet again in that case.
    pub fn new_session(&mut self, passphrase: Passphrase) -> Result<()> {
        if self.transport.as_thp().is_some() {
            return match passphrase.resolve(self.refresh_features()?)? {
                Passphrase::Host(passphrase) => self.thp_create_session(Some(passphrase), false),
                passphrase => self.thp_create_session(None, passphrase == Passphrase::OnDevice),
            };
        }
        let features = self.initialize()?.ok()?;
        let passphrase = passphrase.resolve(&features);
        let always_on_device = features.passphrase_always_on_device();
        self.features = Some(features);
        let passphrase = passphrase?;

        // Any request that needs the seed.
        let mut req = protos::CipherKeyValue::new();
        req.set_key("trezor-client new_session".to_owned());
        req.set_value(vec![0; 16]);
        req.set_encrypt(true);
        self.pending_passphrase = Some(passphrase.clone());
        let result = self
            .call(req, Box::new(|_, _: protos::CipheredKeyValue| Ok(())))
            .and_then(handle_interaction);
        // Taken by `call` when the device asked for the passphrase.
        let requested = self.pending_passphrase.take().is_none();
        result?;
        // Make sure the device did not open the standard wallet instead.
        if !requested && passphrase != Passphrase::Standard && !always_on_device {
            return Err(Error::Passphrase("device did not ask for the passphrase"));
        }
        Ok(())
    }

    pub fn ping(&mut self, message: &str) -> Result<TrezorResponse<'_, (), protos::Success>> {
        let mut req = protos::Ping::new();
        req.set_message(message.to_owned());
        self.call(req, Box::new(|_, _| Ok(())))
    }

    pub fn change_pin(&mut self, remove: bool) -> Result<TrezorResponse<'_, (), protos::Success>> {
        let mut req = protos::ChangePin::new();
        req.set_remove(remove);
        self.call(req, Box::new(|_, _| Ok(())))
    }

    pub fn wipe_device(&mut self) -> Result<TrezorResponse<'_, (), protos::Success>> {
        let req = protos::WipeDevice::new();
        self.call(req, Box::new(|_, _| Ok(())))
    }

    pub fn recover_device(
        &mut self,
        word_count: WordCount,
        passphrase_protection: bool,
        pin_protection: bool,
        label: String,
        dry_run: bool,
    ) -> Result<TrezorResponse<'_, (), protos::Success>> {
        let mut req = protos::RecoveryDevice::new();
        req.set_word_count(word_count as u32);
        req.set_passphrase_protection(passphrase_protection);
        req.set_pin_protection(pin_protection);
        req.set_label(label);
        req.set_enforce_wordlist(true);
        if dry_run {
            req.set_type(protos::RecoveryType::DryRun);
        } else {
            req.set_type(protos::RecoveryType::NormalRecovery);
        }
        req.set_input_method(protos::recovery_device::RecoveryDeviceInputMethod::ScrambledWords);
        //TODO(stevenroose) support languages
        req.set_language("english".to_owned());
        self.call(req, Box::new(|_, _| Ok(())))
    }

    #[allow(clippy::too_many_arguments)]
    pub fn reset_device(
        &mut self,
        strength: usize,
        passphrase_protection: bool,
        pin_protection: bool,
        label: String,
        skip_backup: bool,
        no_backup: bool,
    ) -> Result<TrezorResponse<'_, EntropyRequest<'_>, protos::EntropyRequest>> {
        let mut req = protos::ResetDevice::new();
        req.set_strength(strength as u32);
        req.set_passphrase_protection(passphrase_protection);
        req.set_pin_protection(pin_protection);
        req.set_label(label);
        req.set_skip_backup(skip_backup);
        req.set_no_backup(no_backup);
        self.call(req, Box::new(|c, _| Ok(EntropyRequest { client: c })))
    }

    pub fn backup(&mut self) -> Result<TrezorResponse<'_, (), protos::Success>> {
        let req = protos::BackupDevice::new();
        self.call(req, Box::new(|_, _| Ok(())))
    }

    //TODO(stevenroose) support U2F stuff? currently ignored all

    pub fn apply_settings(
        &mut self,
        label: Option<String>,
        use_passphrase: Option<bool>,
        homescreen: Option<Vec<u8>>,
        auto_lock_delay_ms: Option<usize>,
    ) -> Result<TrezorResponse<'_, (), protos::Success>> {
        let mut req = protos::ApplySettings::new();
        if let Some(label) = label {
            req.set_label(label);
        }
        if let Some(use_passphrase) = use_passphrase {
            req.set_use_passphrase(use_passphrase);
        }
        if let Some(homescreen) = homescreen {
            req.set_homescreen(homescreen);
        }
        if let Some(auto_lock_delay_ms) = auto_lock_delay_ms {
            req.set_auto_lock_delay_ms(auto_lock_delay_ms as u32);
        }
        self.call(req, Box::new(|_, _| Ok(())))
    }

    pub fn sign_identity(
        &mut self,
        identity: protos::IdentityType,
        digest: Vec<u8>,
        curve: String,
    ) -> Result<TrezorResponse<'_, Vec<u8>, protos::SignedIdentity>> {
        let mut req = protos::SignIdentity::new();
        req.identity = MessageField::some(identity);
        req.set_challenge_hidden(digest);
        req.set_challenge_visual("".to_owned());
        req.set_ecdsa_curve_name(curve);
        self.call(req, Box::new(|_, m| Ok(m.signature().to_owned())))
    }

    pub fn get_ecdh_session_key(
        &mut self,
        identity: protos::IdentityType,
        peer_public_key: Vec<u8>,
        curve: String,
    ) -> Result<TrezorResponse<'_, protos::ECDHSessionKey, protos::ECDHSessionKey>> {
        let mut req = protos::GetECDHSessionKey::new();
        req.identity = MessageField::some(identity);
        req.set_peer_public_key(peer_public_key);
        req.set_ecdsa_curve_name(curve);
        self.call(req, Box::new(|_, m| Ok(m)))
    }
}
