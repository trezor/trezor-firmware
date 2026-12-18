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
pub use thp::CodeEntryPairing;

use crate::{
    error::{Error, Result},
    messages::TrezorMessage,
    protocol::{ProtoMessage, Protocol},
    protos, requests,
    responses::{self, InteractionType, Response},
    transport::Link,
    AvailableDevice, Config, Passphrase, WordCount,
};
use protobuf::MessageField;
use tracing::{debug, trace};

/// A Trezor client.
pub struct Trezor {
    /// The device this client is connected to, if it was found by [`crate::find_devices`].
    device: Option<AvailableDevice>,
    // Cached features for later inspection.
    features: Option<protos::Features>,
    protocol: Protocol,
    pin_callback: Option<Box<PinCallback>>,
    /// Answer to the passphrase request expected while opening a wallet with protocol v1, see
    /// [`Trezor::new_session`].
    pending_passphrase: Option<Passphrase>,
    /// The fingerprint of the root key of the wallet in the current session, see
    /// [`Trezor::root_fingerprint`].
    root_fingerprint: Option<[u8; 4]>,
}

/// Whether sending a message of `message_type` may change the wallet used by the next requests, by
/// starting or ending a session or by changing the seed, see [`Trezor::root_fingerprint`].
fn changes_wallet(message_type: protos::MessageType) -> bool {
    use protos::MessageType::*;
    matches!(
        message_type,
        MessageType_Initialize |
            MessageType_EndSession |
            MessageType_ThpCreateNewSession |
            MessageType_WipeDevice |
            MessageType_LoadDevice |
            MessageType_ResetDevice |
            MessageType_RecoveryDevice
    )
}

/// Asks the user for the PIN, see [`Trezor::set_pin_callback`].
type PinCallback = dyn FnMut(PinMatrixRequestType) -> Option<String> + Send + Sync;

/// Connect to a device over a custom [`Link`], e.g. over a medium not supported by this crate.
///
/// Like [`AvailableDevice::connect`], this detects the protocol the device uses and, for THP
/// devices, establishes the channel using `config`.
pub fn trezor_with_link(link: Box<dyn Link>, config: &Config) -> Result<Trezor> {
    let protocol = Protocol::connect(link, config).map_err(Error::TransportConnect)?;
    Ok(new_trezor(None, protocol))
}

pub(crate) fn new_trezor(device: Option<AvailableDevice>, protocol: Protocol) -> Trezor {
    Trezor {
        device,
        protocol,
        features: None,
        pin_callback: None,
        pending_passphrase: None,
        root_fingerprint: None,
    }
}

impl Trezor {
    /// Connect to the DebugLink of the device, see [`AvailableDevice::connect_debuglink`].
    /// Fails with [`Error::DebugLinkUnavailable`] if the client was not created by
    /// connecting to a device found by [`crate::find_devices`].
    pub fn debuglink(&self) -> Result<Trezor> {
        self.device.as_ref().ok_or(Error::DebugLinkUnavailable)?.connect_debuglink()
    }

    /// Set the callback that asks the user for the PIN when the device requests it from the host,
    /// which only the Trezor One does. Other devices ask for the PIN on the device.
    ///
    /// The callback gets the type of the request, e.g. the current or a new PIN, and returns the
    /// PIN encoded using the scrambled matrix shown on the device: each digit is replaced by its
    /// position in the matrix, numbered like a numeric keypad (7 8 9 in the top row). Return
    /// `None` to cancel, the device then responds with [`TrezorResponse::Failure`], which
    /// [`TrezorResponse::ok`] turns into [`Error::FailureResponse`].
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
        self.send_message(message)?;
        self.protocol.read().map_err(Error::TransportReceiveMessage)
    }

    /// Sends a message without waiting for a response.
    /// Useful for fire-and-forget debug messages such as `DebugLinkDecision`, which the
    /// firmware may not reply to.
    pub fn send_message<S: TrezorMessage>(&mut self, message: S) -> Result<()> {
        self.thp_ensure_ready()?;
        if changes_wallet(S::MESSAGE_TYPE) {
            // Also if the request fails, e.g. `Initialize` ends the session anyway.
            self.root_fingerprint = None;
        }
        let proto_msg = ProtoMessage(S::MESSAGE_TYPE, message.write_to_bytes()?);
        self.protocol.write(proto_msg).map_err(Error::TransportSendMessage)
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
        let resp = Response::<R>::parse(resp.message_type() as u16, resp.payload())?;
        trace!("Received {:?}", resp);
        match resp {
            Response::Ok(message) => Ok(TrezorResponse::Ok(result_handler(self, message)?)),
            Response::Failure(failure) => {
                debug!("Received failure: {:?}", failure);
                Ok(TrezorResponse::Failure(failure))
            }
            Response::ButtonRequest(message) => Ok(TrezorResponse::ButtonRequest(ButtonRequest {
                message,
                client: self,
                result_handler,
            })),
            Response::PinMatrixRequest(request) => {
                let Some(callback) = self.pin_callback.as_mut() else {
                    // Do not leave the device waiting for the PIN.
                    let _ = self.call_raw(protos::Cancel::new());
                    return Err(Error::UnexpectedInteractionRequest(InteractionType::PinMatrix));
                };
                match callback(request.type_()) {
                    Some(pin) => self.call(requests::pin_matrix_ack(pin), result_handler),
                    // The device responds with a failure.
                    None => self.call(protos::Cancel::new(), result_handler),
                }
            }
            Response::PassphraseRequest(_) => {
                // Only expected while opening a wallet. Otherwise, the device is using a
                // session other than the one opened by `new_session`, e.g. because another
                // application started a new one.
                let Some(passphrase) = self.pending_passphrase.take() else {
                    let _ = self.call_raw(protos::Cancel::new());
                    return Err(Error::UnexpectedInteractionRequest(InteractionType::Passphrase));
                };
                self.call(requests::passphrase_ack(&passphrase), result_handler)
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
        if self.protocol.as_thp().is_some() {
            return match passphrase.resolve(self.refresh_features()?)? {
                Passphrase::Host(passphrase) => self.thp_create_session(Some(passphrase), false),
                passphrase => self.thp_create_session(None, passphrase == Passphrase::OnDevice),
            };
        }
        self.root_fingerprint = None;
        let features = self.initialize()?.ok()?;
        let passphrase = passphrase.resolve(&features);
        let always_on_device = features.passphrase_always_on_device();
        self.features = Some(features);
        let passphrase = passphrase?;

        // The fingerprint needs the seed, so this opens the wallet, like trezorlib does.
        self.pending_passphrase = Some(passphrase.clone());
        let result = self
            .call(
                requests::get_root_fingerprint(),
                Box::new(|_, key| Ok(responses::root_fingerprint(&key))),
            )
            .and_then(handle_interaction);
        // Taken by `call` when the device asked for the passphrase.
        let requested = self.pending_passphrase.take().is_none();
        let fingerprint = result?;
        // Make sure the device did not open the standard wallet instead.
        if !requested && passphrase != Passphrase::Standard && !always_on_device {
            return Err(Error::Passphrase("device did not ask for the passphrase"));
        }
        self.root_fingerprint = Some(fingerprint);
        Ok(())
    }

    /// The fingerprint of the root key of the wallet in the current session, as in the key
    /// origins of a PSBT. Asked for once per session, with protocol v1 already by
    /// [`Trezor::new_session`].
    pub fn root_fingerprint(&mut self) -> Result<[u8; 4]> {
        if let Some(fingerprint) = self.root_fingerprint {
            return Ok(fingerprint);
        }
        let fingerprint = self
            .call(
                requests::get_root_fingerprint(),
                Box::new(|_, key| Ok(responses::root_fingerprint(&key))),
            )?
            .ok()?;
        self.root_fingerprint = Some(fingerprint);
        Ok(fingerprint)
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
        // The wallet of the current session goes away.
        self.root_fingerprint = None;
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
        // The wallet of the current session may change.
        self.root_fingerprint = None;
        let req = requests::recover_device(
            word_count,
            passphrase_protection,
            pin_protection,
            label,
            dry_run,
        );
        self.call(req, Box::new(|_, _| Ok(())))
    }

    #[allow(clippy::too_many_arguments)]
    pub fn reset_device(
        &mut self,
        strength: u32,
        passphrase_protection: bool,
        pin_protection: bool,
        label: String,
        skip_backup: bool,
        no_backup: bool,
    ) -> Result<TrezorResponse<'_, EntropyRequest<'_>, protos::EntropyRequest>> {
        // The wallet of the current session changes.
        self.root_fingerprint = None;
        let req = requests::reset_device(
            strength,
            passphrase_protection,
            pin_protection,
            label,
            skip_backup,
            no_backup,
        );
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
        auto_lock_delay_ms: Option<u32>,
    ) -> Result<TrezorResponse<'_, (), protos::Success>> {
        let req = requests::apply_settings(label, use_passphrase, homescreen, auto_lock_delay_ms);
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
