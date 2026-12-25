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
    button_callback: Option<Box<ButtonCallback>>,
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

/// Tells the user to confirm an action on the device, see [`Trezor::set_button_callback`].
type ButtonCallback = dyn FnMut(&protos::ButtonRequest) + Send + Sync;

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
        button_callback: None,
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

    /// Set the callback that is called when the user needs to confirm an action on the device,
    /// e.g. to tell the user to look at the device. The operation continues when the user
    /// responds on the device, which may take a while. Without a callback, the user is not
    /// told.
    pub fn set_button_callback(
        &mut self,
        callback: impl FnMut(&protos::ButtonRequest) + Send + Sync + 'static,
    ) {
        self.button_callback = Some(Box::new(callback));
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
        self.call(protos::GetFeatures::new())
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

    /// Send `message` and return the response `R` of the device. Interaction that the device asks
    /// for on the way is handled: button requests are acknowledged and passed to the callback
    /// set by [`Trezor::set_button_callback`], the PIN is asked for by the callback set by
    /// [`Trezor::set_pin_callback`] and the passphrase is sent while opening a wallet, see
    /// [`Trezor::new_session`]. A failure is returned as [`Error::FailureResponse`].
    ///
    /// This method is only exported for users that want to expand the features of this library
    /// f.e. for supporting additional coins etc.
    pub fn call<S: TrezorMessage, R: TrezorMessage>(&mut self, message: S) -> Result<R> {
        trace!("Sending {:?} msg: {:?}", S::MESSAGE_TYPE, message);
        let mut resp = self.call_raw(message)?;
        loop {
            let parsed = Response::<R>::parse(resp.message_type() as u16, resp.payload())?;
            trace!("Received {:?}", parsed);
            resp = match parsed {
                Response::Ok(message) => return Ok(message),
                Response::Failure(failure) => {
                    debug!("Received failure: {:?}", failure);
                    return Err(Error::FailureResponse(failure));
                }
                Response::ButtonRequest(request) => {
                    // Like trezorlib, let the device continue before telling the user.
                    self.send_message(protos::ButtonAck::new())?;
                    if let Some(callback) = self.button_callback.as_mut() {
                        callback(&request);
                    }
                    self.protocol.read().map_err(Error::TransportReceiveMessage)?
                }
                Response::PinMatrixRequest(request) => {
                    let Some(callback) = self.pin_callback.as_mut() else {
                        // Do not leave the device waiting for the PIN.
                        let _ = self.call_raw(protos::Cancel::new());
                        return Err(Error::UnexpectedInteractionRequest(InteractionType::PinMatrix));
                    };
                    match callback(request.type_()) {
                        Some(pin) => self.call_raw(requests::pin_matrix_ack(pin))?,
                        // The device responds with a failure.
                        None => self.call_raw(protos::Cancel::new())?,
                    }
                }
                Response::PassphraseRequest(_) => {
                    // Only expected while opening a wallet. Otherwise, the device is using a
                    // session other than the one opened by `new_session`, e.g. because another
                    // application started a new one.
                    let Some(passphrase) = self.pending_passphrase.take() else {
                        let _ = self.call_raw(protos::Cancel::new());
                        return Err(Error::UnexpectedInteractionRequest(
                            InteractionType::Passphrase,
                        ));
                    };
                    self.call_raw(requests::passphrase_ack(&passphrase))?
                }
            };
        }
    }

    /// Send `message`, to which the device responds with `Success`.
    pub(crate) fn call_success<S: TrezorMessage>(&mut self, message: S) -> Result<()> {
        self.call::<_, protos::Success>(message).map(drop)
    }

    /// Send the `Initialize` message, which starts a new session with protocol v1.
    pub(crate) fn initialize(&mut self) -> Result<Features> {
        self.call(protos::Initialize::new())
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
        let features = self.initialize()?;
        let passphrase = passphrase.resolve(&features);
        let always_on_device = features.passphrase_always_on_device();
        self.features = Some(features);
        let passphrase = passphrase?;

        // The fingerprint needs the seed, so this opens the wallet, like trezorlib does.
        self.pending_passphrase = Some(passphrase.clone());
        let result = self.call(requests::get_root_fingerprint());
        // Taken by `call` when the device asked for the passphrase.
        let requested = self.pending_passphrase.take().is_none();
        let fingerprint = responses::root_fingerprint(&result?);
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
        let fingerprint =
            responses::root_fingerprint(&self.call(requests::get_root_fingerprint())?);
        self.root_fingerprint = Some(fingerprint);
        Ok(fingerprint)
    }

    pub fn ping(&mut self, message: &str) -> Result<()> {
        let mut req = protos::Ping::new();
        req.set_message(message.to_owned());
        self.call_success(req)
    }

    pub fn change_pin(&mut self, remove: bool) -> Result<()> {
        let mut req = protos::ChangePin::new();
        req.set_remove(remove);
        self.call_success(req)
    }

    pub fn wipe_device(&mut self) -> Result<()> {
        self.call_success(protos::WipeDevice::new())
    }

    pub fn recover_device(
        &mut self,
        word_count: WordCount,
        passphrase_protection: bool,
        pin_protection: bool,
        label: String,
        dry_run: bool,
    ) -> Result<()> {
        let req = requests::recover_device(
            word_count,
            passphrase_protection,
            pin_protection,
            label,
            dry_run,
        );
        self.call_success(req)
    }

    /// Create a new wallet. The device also uses `entropy` from the host to generate the seed,
    /// which must be at least `strength` bits long.
    #[allow(clippy::too_many_arguments)]
    pub fn reset_device(
        &mut self,
        strength: u32,
        passphrase_protection: bool,
        pin_protection: bool,
        label: String,
        skip_backup: bool,
        no_backup: bool,
        entropy: Vec<u8>,
    ) -> Result<()> {
        let req = requests::reset_device(
            strength,
            passphrase_protection,
            pin_protection,
            label,
            skip_backup,
            no_backup,
        );
        self.call::<_, protos::EntropyRequest>(req)?;
        self.call_success(requests::entropy_ack(entropy))
    }

    pub fn backup(&mut self) -> Result<()> {
        self.call_success(protos::BackupDevice::new())
    }

    //TODO(stevenroose) support U2F stuff? currently ignored all

    pub fn apply_settings(
        &mut self,
        label: Option<String>,
        use_passphrase: Option<bool>,
        homescreen: Option<Vec<u8>>,
        auto_lock_delay_ms: Option<u32>,
    ) -> Result<()> {
        let req = requests::apply_settings(label, use_passphrase, homescreen, auto_lock_delay_ms);
        self.call_success(req)
    }

    pub fn sign_identity(
        &mut self,
        identity: protos::IdentityType,
        digest: Vec<u8>,
        curve: String,
    ) -> Result<Vec<u8>> {
        let mut req = protos::SignIdentity::new();
        req.identity = MessageField::some(identity);
        req.set_challenge_hidden(digest);
        req.set_challenge_visual("".to_owned());
        req.set_ecdsa_curve_name(curve);
        let identity: protos::SignedIdentity = self.call(req)?;
        Ok(identity.signature().to_owned())
    }

    pub fn get_ecdh_session_key(
        &mut self,
        identity: protos::IdentityType,
        peer_public_key: Vec<u8>,
        curve: String,
    ) -> Result<protos::ECDHSessionKey> {
        let mut req = protos::GetECDHSessionKey::new();
        req.identity = MessageField::some(identity);
        req.set_peer_public_key(peer_public_key);
        req.set_ecdsa_curve_name(curve);
        self.call(req)
    }
}
