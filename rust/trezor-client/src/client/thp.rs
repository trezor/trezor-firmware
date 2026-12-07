//! Trezor Host Protocol specific functionality: pairing, credentials and sessions.

use super::{handle_interaction, Trezor};
use crate::{
    error::{Error, Result, ThpError},
    protos::{self, MessageType, ThpMessageType, ThpPairingMethod},
    thp::{crypto::RustCrypto, PairingCredential},
    transport::{ProtocolVersion, ThpTransport},
};
use protobuf::Message;
use std::fmt;
use tracing::{debug, info};
use trezor_thp::pairing::code_entry::{self, CodeEntry};

/// Message types used during pairing. `ThpMessageType` is a separate enum from `MessageType`,
/// shared values (e.g. `ButtonRequest`) are the same.
fn thp_type(t: ThpMessageType) -> u16 {
    t as u16
}

/// Session used for pairing and for management operations that don't need the seed.
const SEEDLESS_SESSION: u8 = 0;

impl Trezor {
    /// Protocol used to communicate with the device.
    pub fn protocol_version(&self) -> ProtocolVersion {
        self.transport.protocol_version()
    }

    fn thp(&self) -> Result<&ThpTransport> {
        self.transport.as_thp().ok_or(Error::Thp(ThpError::NotThpDevice))
    }

    fn thp_mut(&mut self) -> Result<&mut ThpTransport> {
        self.transport.as_thp_mut().ok_or(Error::Thp(ThpError::NotThpDevice))
    }

    /// Like [`Trezor::thp`], but fails if the channel was closed. Used by operations that
    /// communicate with the device, so that they report a closed channel rather than a state
    /// error.
    fn thp_ensure_open(&self) -> Result<&ThpTransport> {
        let transport = self.thp()?;
        transport.check_closed().map_err(Error::TransportSendMessage)?;
        Ok(transport)
    }

    /// True if the host needs to pair with the device before it can be used, see
    /// [`Trezor::pair_code_entry`]. Only devices using the Trezor Host Protocol require pairing.
    pub fn needs_pairing(&self) -> bool {
        self.transport.as_thp().is_some_and(|t| !t.is_paired())
    }

    /// Pairing methods offered by the device, none if it does not use the Trezor Host Protocol.
    pub fn pairing_methods(&self) -> Vec<ThpPairingMethod> {
        let Some(transport) = self.transport.as_thp() else {
            return Vec::new();
        };
        transport
            .device_properties()
            .pairing_methods
            .iter()
            .filter_map(|m| m.enum_value().ok())
            .collect()
    }

    /// THP channel identifier, used by tests to get the pairing code from the debug link.
    #[cfg(test)]
    pub(crate) fn thp_channel_id(&self) -> Result<u16> {
        Ok(self.thp()?.channel_id())
    }

    /// Hash of the THP handshake, which identifies the channel during pairing.
    pub fn thp_handshake_hash(&self) -> Result<[u8; 32]> {
        Ok(self.thp()?.handshake_hash())
    }

    /// Send a pairing phase message and wait for the expected response. Button requests are
    /// acknowledged automatically.
    ///
    /// If anything goes wrong, the channel is closed as the pairing cannot continue and the
    /// device may send further responses that would be mistaken for responses to later
    /// messages.
    fn thp_pairing_call<R: Message>(
        &mut self,
        message_type: ThpMessageType,
        message: &impl Message,
        expected: ThpMessageType,
    ) -> Result<R> {
        let result = self.thp_pairing_call_inner(message_type, message, expected);
        if result.is_err() {
            if let Some(transport) = self.transport.as_thp_mut() {
                debug!("Closing THP channel after failed pairing call.");
                transport.close();
            }
        }
        result
    }

    /// Pairing verification failed, close the channel.
    fn thp_abort_pairing(&mut self, reason: &'static str) -> Error {
        if let Some(transport) = self.transport.as_thp_mut() {
            transport.close();
        }
        Error::Thp(ThpError::PairingVerification(reason))
    }

    fn thp_pairing_call_inner<R: Message>(
        &mut self,
        message_type: ThpMessageType,
        message: &impl Message,
        expected: ThpMessageType,
    ) -> Result<R> {
        let payload = message.write_to_bytes()?;
        let transport = self.thp_mut()?;
        debug!("Sending {:?}.", message_type);
        transport
            .write_raw(SEEDLESS_SESSION, thp_type(message_type), &payload)
            .map_err(Error::TransportSendMessage)?;
        loop {
            let (_, response_type, response) =
                transport.read_raw().map_err(Error::TransportReceiveMessage)?;
            if response_type == thp_type(expected) {
                debug!("Received {:?}.", expected);
                return Ok(R::parse_from_bytes(&response)?);
            } else if response_type == thp_type(ThpMessageType::ThpMessageType_ButtonRequest) {
                info!("Waiting for confirmation on the device.");
                transport
                    .write_raw(
                        SEEDLESS_SESSION,
                        thp_type(ThpMessageType::ThpMessageType_ButtonAck),
                        &[],
                    )
                    .map_err(Error::TransportSendMessage)?;
            } else if response_type == MessageType::MessageType_Failure as u16 {
                let failure = protos::Failure::parse_from_bytes(&response)?;
                debug!("Received failure: {:?}", failure);
                return Err(Error::FailureResponse(failure));
            } else {
                return Err(Error::Thp(ThpError::UnexpectedMessageType(response_type)));
            }
        }
    }

    /// Check that pairing using `method` is possible and ask the device for permission to pair.
    /// The user needs to confirm it on the device.
    fn thp_start_pairing(&mut self, method: ThpPairingMethod) -> Result<()> {
        let transport = self.thp_ensure_open()?;
        if transport.is_paired() {
            return Err(Error::Thp(ThpError::InvalidState("already paired")));
        }
        if !self.pairing_methods().contains(&method) {
            return Err(Error::Thp(ThpError::PairingMethodNotSupported(method)));
        }
        if transport.pairing_requested() {
            // The device does not allow selecting the pairing method again.
            return Err(Error::Thp(ThpError::InvalidState("pairing already started")));
        }
        let mut request = protos::ThpPairingRequest::new();
        request.set_host_name(transport.host_name().to_owned());
        request.set_app_name(transport.app_name().to_owned());
        let _: protos::ThpPairingRequestApproved = self.thp_pairing_call(
            ThpMessageType::ThpMessageType_ThpPairingRequest,
            &request,
            ThpMessageType::ThpMessageType_ThpPairingRequestApproved,
        )?;
        self.thp_mut()?.set_pairing_requested();
        Ok(())
    }

    /// Pair without any verification. Only available on debug firmware.
    ///
    /// The user needs to confirm pairing on the device. Unlike other pairing methods, this one
    /// immediately ends the pairing phase, so it is not possible to request a credential
    /// afterwards.
    pub fn pair_skip(&mut self) -> Result<()> {
        self.thp_start_pairing(ThpPairingMethod::SkipPairing)?;
        let mut select = protos::ThpSelectMethod::new();
        select.set_selected_pairing_method(ThpPairingMethod::SkipPairing);
        let _: protos::ThpEndResponse = self.thp_pairing_call(
            ThpMessageType::ThpMessageType_ThpSelectMethod,
            &select,
            ThpMessageType::ThpMessageType_ThpEndResponse,
        )?;
        let transport = self.thp_mut()?;
        transport.set_paired();
        transport.end_pairing();
        Ok(())
    }

    /// Start pairing using the code entry method.
    ///
    /// The user first needs to confirm pairing on the device, then the device displays a
    /// 6-digit code. The code needs to be passed to [`CodeEntryPairing::send_code`].
    ///
    /// Pairing can only be started once per connection, reconnect to start it again.
    pub fn pair_code_entry(&mut self) -> Result<CodeEntryPairing<'_>> {
        self.thp_start_pairing(ThpPairingMethod::CodeEntry)?;
        let mut select = protos::ThpSelectMethod::new();
        select.set_selected_pairing_method(ThpPairingMethod::CodeEntry);
        let commitment: protos::ThpCodeEntryCommitment = self.thp_pairing_call(
            ThpMessageType::ThpMessageType_ThpSelectMethod,
            &select,
            ThpMessageType::ThpMessageType_ThpCodeEntryCommitment,
        )?;

        let handshake_hash = self.thp()?.handshake_hash();
        let Ok(mut code_entry) = CodeEntry::new(&handshake_hash, commitment.commitment()) else {
            return Err(self.thp_abort_pairing("invalid commitment length"));
        };
        let mut request = protos::ThpCodeEntryChallenge::new();
        request.set_challenge(code_entry.challenge().to_vec());
        let cpace_trezor: protos::ThpCodeEntryCpaceTrezor = self.thp_pairing_call(
            ThpMessageType::ThpMessageType_ThpCodeEntryChallenge,
            &request,
            ThpMessageType::ThpMessageType_ThpCodeEntryCpaceTrezor,
        )?;
        if code_entry.set_cpace_trezor_public_key(cpace_trezor.cpace_trezor_public_key()).is_err() {
            return Err(self.thp_abort_pairing("invalid CPace public key length"));
        }

        Ok(CodeEntryPairing { client: self, code_entry })
    }

    /// Request a pairing credential, which allows connecting without pairing next time. Pass
    /// the credential in [`crate::Config::credentials`].
    ///
    /// Must be called after pairing, or after connecting with a valid credential, before any
    /// other operation ends the pairing phase. An `autoconnect` credential allows connecting
    /// without confirmation on the device; it can only be requested when the host connected
    /// using a credential.
    pub fn request_credential(&mut self, autoconnect: bool) -> Result<PairingCredential> {
        let transport = self.thp_ensure_open()?;
        if !transport.is_paired() {
            return Err(Error::Thp(ThpError::NotPaired));
        }
        if transport.is_encrypted_transport() {
            return Err(Error::Thp(ThpError::InvalidState("pairing phase has already ended")));
        }
        if autoconnect && !transport.handshake_pairing_state().is_paired() {
            // The device refuses it, see the method documentation.
            return Err(Error::Thp(ThpError::InvalidState(
                "autoconnect credential requires connecting with a credential",
            )));
        }
        let host_static_privkey = transport.host_static_privkey();
        let mut request = protos::ThpCredentialRequest::new();
        request.set_host_static_public_key(transport.host_static_pubkey().to_vec());
        request.set_autoconnect(autoconnect);
        let response: protos::ThpCredentialResponse = self.thp_pairing_call(
            ThpMessageType::ThpMessageType_ThpCredentialRequest,
            &request,
            ThpMessageType::ThpMessageType_ThpCredentialResponse,
        )?;
        let Ok(trezor_static_pubkey) = response.trezor_static_public_key().try_into() else {
            return Err(Error::Thp(ThpError::InvalidMessage(
                "invalid Trezor static public key length",
            )));
        };
        Ok(PairingCredential {
            trezor_static_pubkey,
            host_static_privkey,
            credential: response.credential().to_vec(),
        })
    }

    /// End the pairing phase, after which regular messages can be sent. Does nothing for
    /// devices that do not require pairing.
    ///
    /// This is done automatically before sending the first regular message. Depending on the
    /// credential used, the user may need to confirm the connection on the device.
    pub fn end_pairing(&mut self) -> Result<()> {
        if self.transport.as_thp().is_none() {
            return Ok(());
        }
        let transport = self.thp_ensure_open()?;
        if transport.is_encrypted_transport() {
            return Ok(());
        }
        if !transport.is_paired() {
            return Err(Error::Thp(ThpError::NotPaired));
        }
        let _: protos::ThpEndResponse = self.thp_pairing_call(
            ThpMessageType::ThpMessageType_ThpEndRequest,
            &protos::ThpEndRequest::new(),
            ThpMessageType::ThpMessageType_ThpEndResponse,
        )?;
        self.thp_mut()?.end_pairing();
        Ok(())
    }

    /// If THP is used, make sure the channel is ready for regular messages.
    pub(crate) fn thp_ensure_ready(&mut self) -> Result<()> {
        match self.transport.as_thp() {
            Some(t) if !t.is_encrypted_transport() => self.end_pairing(),
            _ => Ok(()),
        }
    }

    /// Create a new THP session and use it for subsequent calls. If the session cannot be
    /// created, the current session remains in use.
    ///
    /// With `passphrase` set to `None` and `on_device` set to `false`, the session opens the
    /// standard wallet (unless the device is configured to always ask for passphrase on the
    /// device). Otherwise, the passphrase is either provided by the host, or entered by the
    /// user on the device; setting both is an error. Button requests, e.g. while the user
    /// enters the passphrase on the device, are acknowledged automatically.
    pub(crate) fn thp_create_session(
        &mut self,
        passphrase: Option<String>,
        on_device: bool,
    ) -> Result<()> {
        self.thp_ensure_ready()?;
        let transport = self.thp_mut()?;
        let previous_session_id = transport.session_id();
        let session_id = transport.new_session_id();
        transport.set_session_id(session_id);
        debug!("Creating THP session {session_id}.");

        let mut request = protos::ThpCreateNewSession::new();
        if let Some(passphrase) = passphrase {
            request.set_passphrase(passphrase);
        }
        if on_device {
            request.set_on_device(true);
        }
        let result = self
            .call(request, Box::new(|_, _: protos::Success| Ok(())))
            .and_then(handle_interaction);
        if result.is_err() {
            debug!("Session {session_id} was not created, using session {previous_session_id}.");
            self.thp_mut()?.set_session_id(previous_session_id);
        }
        result
    }
}

/// Code entry pairing in progress, see [`Trezor::pair_code_entry`].
pub struct CodeEntryPairing<'a> {
    client: &'a mut Trezor,
    code_entry: CodeEntry<RustCrypto>,
}

impl fmt::Debug for CodeEntryPairing<'_> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("CodeEntryPairing").finish_non_exhaustive()
    }
}

impl CodeEntryPairing<'_> {
    /// Finish pairing with the 6-digit code displayed on the device.
    ///
    /// If the code does not have the correct format, [`ThpError::InvalidCode`] is returned
    /// without contacting the device and the method can be called again. After pairing
    /// succeeded, [`ThpError::InvalidState`] is returned.
    /// Afterwards, a credential can be requested using [`Trezor::request_credential`].
    pub fn send_code(&mut self, code: &str) -> Result<()> {
        if self.client.thp()?.is_paired() {
            // The device would reject another code, which would close the channel.
            return Err(Error::Thp(ThpError::InvalidState("already paired")));
        }
        let code = code_entry::parse_code(code).ok_or(Error::Thp(ThpError::InvalidCode))?;
        let Ok(host_tag) = self.code_entry.cpace_host_tag(code) else {
            return Err(self.client.thp_abort_pairing("invalid CPace public key"));
        };
        let mut request = protos::ThpCodeEntryCpaceHostTag::new();
        request.set_cpace_host_public_key(host_tag.cpace_host_public_key.to_vec());
        request.set_tag(host_tag.tag.to_vec());
        let secret: protos::ThpCodeEntrySecret = self.client.thp_pairing_call(
            ThpMessageType::ThpMessageType_ThpCodeEntryCpaceHostTag,
            &request,
            ThpMessageType::ThpMessageType_ThpCodeEntrySecret,
        )?;

        // Verify that the device committed to the secret before it saw our challenge, and that
        // the code was derived from this channel.
        if self.code_entry.verify_secret(secret.secret()).is_err() {
            return Err(self.client.thp_abort_pairing("secret does not match the code"));
        }
        self.client.thp_mut()?.set_paired();
        debug!("THP pairing successful.");
        Ok(())
    }
}
