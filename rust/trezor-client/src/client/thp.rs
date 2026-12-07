//! Trezor Host Protocol specific functionality: pairing and sessions.

use super::{handle_interaction, Trezor};
use crate::{
    error::{Error, Result, ThpError},
    protos::{self, MessageType, ThpMessageType, ThpPairingMethod},
    thp::ThpPairingState,
    transport::{ProtocolVersion, ThpTransport},
};
use protobuf::Message;
use tracing::{debug, info};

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
    fn thp_open(&self) -> Result<&ThpTransport> {
        let transport = self.thp()?;
        transport.check_closed().map_err(Error::TransportSendMessage)?;
        Ok(transport)
    }

    /// True if the device uses the Trezor Host Protocol and the host needs to pair with it
    /// before it can be used.
    pub fn thp_needs_pairing(&self) -> bool {
        self.transport.as_thp().is_some_and(|t| !t.is_paired())
    }

    /// Whether the device recognized the host during the THP handshake.
    pub fn thp_handshake_pairing_state(&self) -> Result<ThpPairingState> {
        Ok(self.thp()?.handshake_pairing_state())
    }

    /// Pairing methods offered by the device.
    pub fn thp_pairing_methods(&self) -> Result<Vec<ThpPairingMethod>> {
        Ok(self
            .thp()?
            .device_properties()
            .pairing_methods
            .iter()
            .filter_map(|m| m.enum_value().ok())
            .collect())
    }

    /// THP channel identifier.
    pub fn thp_channel_id(&self) -> Result<u16> {
        Ok(self.thp()?.channel_id())
    }

    /// Hash of the THP handshake, which identifies the channel during pairing.
    pub fn thp_handshake_hash(&self) -> Result<[u8; 32]> {
        Ok(self.thp()?.handshake_hash())
    }

    /// Identifier of the THP session used for subsequent calls.
    pub fn thp_session_id(&self) -> Result<u8> {
        Ok(self.thp()?.session_id())
    }

    /// Use the given THP session for subsequent calls. Session 0 is a seedless session.
    pub fn thp_set_session_id(&mut self, session_id: u8) -> Result<()> {
        self.thp_mut()?.set_session_id(session_id);
        Ok(())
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
        let transport = self.thp_open()?;
        if transport.is_paired() {
            return Err(Error::Thp(ThpError::InvalidState("already paired")));
        }
        if !self.thp_pairing_methods()?.contains(&method) {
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
    pub fn thp_pair_skip(&mut self) -> Result<()> {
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

    /// End the pairing phase, after which regular messages can be sent.
    ///
    /// This is done automatically before sending the first regular message. Depending on the
    /// credential used, the user may need to confirm the connection on the device.
    pub fn thp_end_pairing(&mut self) -> Result<()> {
        let transport = self.thp_open()?;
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
            Some(t) if !t.is_encrypted_transport() => self.thp_end_pairing(),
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
    pub fn thp_create_session(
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

    /// THP replacement for `Initialize`: read features using the seedless session and, if the
    /// device is initialized, create a session for the standard wallet.
    pub(crate) fn thp_init_device(&mut self) -> Result<()> {
        self.thp_set_session_id(SEEDLESS_SESSION)?;
        if self.thp_read_features()?.initialized() {
            self.thp_create_session(None, false)?;
        }
        Ok(())
    }

    /// Read and cache features using the current session.
    pub(crate) fn thp_read_features(&mut self) -> Result<&protos::Features> {
        let features = self
            .call(protos::GetFeatures::new(), Box::new(|_, m: protos::Features| Ok(m)))?
            .ok()?;
        Ok(self.features.insert(features))
    }
}
