//! Transport using the Trezor Host Protocol.

use super::{
    error::{Error, ThpChannelError},
    protocol::Link,
    ProtoMessage, Transport,
};
use crate::{
    protos::{MessageType, ThpDeviceProperties},
    thp::{crypto::RustCrypto, PairingState},
    Config,
};
use protobuf::{Enum, Message};
use std::{fmt, time::Duration};
use tracing::{debug, trace, warn};
use trezor_thp::{
    channel::{
        blocking::{self, BlockingChannel},
        Phase,
    },
    credential,
    error::TransportError,
    pairing::CredentialList,
    ChannelIO,
};

/// How long to wait for a response, the device may be waiting for the user. Afterwards, the
/// call fails with [`Error::DeviceReadTimeout`] and the channel is closed. One hour, the
/// longest allowed.
const RESPONSE_TIMEOUT: Duration = blocking::MAX_TIMEOUT;

pub(crate) type BoxedLink = Box<dyn Link + Send + Sync>;

struct ThpLink(BoxedLink);

impl blocking::Link for ThpLink {
    type Error = Error;

    fn write_packet(&mut self, packet: &[u8]) -> Result<(), Error> {
        trace!("> {}", hex::encode(packet));
        self.0.write_chunk(packet.to_vec())
    }

    fn read_packet(&mut self, timeout: Duration) -> Result<Option<Vec<u8>>, Error> {
        let packet = self.0.read_chunk(timeout)?;
        if let Some(packet) = &packet {
            trace!("< {}", hex::encode(packet));
        }
        Ok(packet)
    }
}

impl From<blocking::Error<Error>> for Error {
    fn from(error: blocking::Error<Error>) -> Self {
        match error {
            blocking::Error::Link(e) => e,
            blocking::Error::Thp(e) => e.into(),
            blocking::Error::Transport(TransportError::DeviceLocked) => {
                ThpChannelError::DeviceLocked.into()
            }
            blocking::Error::Transport(e) => ThpChannelError::DeviceError(e.as_str()).into(),
            blocking::Error::AckTimeout => ThpChannelError::AckTimeout.into(),
            blocking::Error::AllocationTimeout | blocking::Error::Timeout => {
                Error::DeviceReadTimeout
            }
            blocking::Error::InvalidDeviceProperties => {
                ThpChannelError::Protocol("invalid device properties").into()
            }
            blocking::Error::HandshakeFailed => {
                ThpChannelError::Protocol("handshake failed").into()
            }
        }
    }
}

/// Transport that uses the Trezor Host Protocol over an underlying [`Link`].
///
/// Created when connecting to a device that uses THP. Messages written through the
/// [`Transport`] interface are sent within the current session, see
/// [`crate::Trezor::new_session`].
pub struct ThpTransport {
    channel: BlockingChannel<ThpLink, RustCrypto>,
    device_properties: ThpDeviceProperties,
    host_static_privkey: [u8; 32],
    handshake_pairing_state: PairingState,
    paired: bool,
    pairing_requested: bool,
    host_name: String,
    app_name: String,
    session_id: u8,
    last_session_id: u8,
    /// The channel must not be used anymore, e.g. because pairing failed.
    closed: bool,
}

impl fmt::Debug for ThpTransport {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("ThpTransport")
            .field("channel_id", &format_args!("{:04x}", self.channel_id()))
            .field("handshake_pairing_state", &self.handshake_pairing_state)
            .field("paired", &self.paired)
            .field("encrypted_transport", &self.is_encrypted_transport())
            .field("session_id", &self.session_id)
            .finish_non_exhaustive()
    }
}

/// Protocol version from `ThpDeviceProperties`, see [`blocking::Config::protocol_version`].
fn protocol_version(device_properties: &[u8]) -> Option<(u8, u8)> {
    let device_properties = ThpDeviceProperties::parse_from_bytes(device_properties).ok()?;
    Some((
        device_properties.protocol_version_major().try_into().unwrap_or(u8::MAX),
        device_properties.protocol_version_minor().try_into().unwrap_or(u8::MAX),
    ))
}

impl ThpTransport {
    /// Allocate a new channel and perform the handshake.
    pub(crate) fn connect(link: BoxedLink, config: &Config) -> Result<Self, Error> {
        let blocking_config = blocking::Config {
            response_timeout: RESPONSE_TIMEOUT,
            try_to_unlock: config.try_to_unlock,
            protocol_version,
            ..Default::default()
        };

        // When no credential matches, a new key is used. Remember it, so that we can request
        // a credential for it.
        let mut credentials = CredentialList::<_, RustCrypto>::new(&config.credentials);
        let opening = blocking::allocate::<RustCrypto, _, _>(
            ThpLink(link),
            &mut credentials,
            blocking_config,
        )?;
        let device_properties = ThpDeviceProperties::parse_from_bytes(opening.device_properties())?;
        debug!("THP device properties: {:?}", device_properties);
        let channel = opening.handshake().map_err(blocking::Error::from)?;
        let host_static_privkey = *credentials
            .local_static_privkey()
            .ok_or(ThpChannelError::Protocol("no host static key"))?;

        let handshake_pairing_state = match channel.channel().phase() {
            Phase::PairingCredential { handshake_pairing_state } => handshake_pairing_state.into(),
            Phase::EncryptedTransport => PairingState::Paired,
        };
        debug!(
            "THP channel {:04x} established, {:?}.",
            channel.channel().channel_id(),
            handshake_pairing_state
        );

        Ok(Self {
            channel,
            device_properties,
            host_static_privkey,
            handshake_pairing_state,
            paired: handshake_pairing_state.is_paired(),
            pairing_requested: false,
            host_name: config.host_name.clone(),
            app_name: config.app_name.clone(),
            session_id: 0,
            last_session_id: 0,
            closed: false,
        })
    }

    /// Stop using the channel. Any further communication fails, a new connection needs to be
    /// established.
    pub(crate) fn close(&mut self) {
        self.closed = true;
    }

    /// Identifier of the THP channel.
    pub fn channel_id(&self) -> u16 {
        self.channel.channel().channel_id()
    }

    /// Hash of the handshake. Used during pairing.
    pub fn handshake_hash(&self) -> [u8; 32] {
        *self.channel.channel().handshake_hash()
    }

    /// Device properties received during channel allocation.
    pub fn device_properties(&self) -> &ThpDeviceProperties {
        &self.device_properties
    }

    /// Whether the device recognized the host as paired during the handshake.
    pub(crate) fn handshake_pairing_state(&self) -> PairingState {
        self.handshake_pairing_state
    }

    /// True if the host is paired, either because it provided a valid credential during the
    /// handshake, or because it has completed pairing on this channel.
    pub fn is_paired(&self) -> bool {
        self.paired
    }

    pub(crate) fn set_paired(&mut self) {
        self.paired = true;
    }

    pub(crate) fn pairing_requested(&self) -> bool {
        self.pairing_requested
    }

    pub(crate) fn set_pairing_requested(&mut self) {
        self.pairing_requested = true;
    }

    /// True if the pairing and credential phases are over and application messages can be
    /// exchanged.
    pub fn is_encrypted_transport(&self) -> bool {
        self.channel.channel().is_encrypted_transport()
    }

    /// Mark the end of the pairing and credential phases.
    pub(crate) fn end_pairing(&mut self) {
        self.channel.channel_mut().end_pairing();
    }

    /// Static public key of the host used in the handshake.
    pub fn host_static_pubkey(&self) -> [u8; 32] {
        credential::public_key::<RustCrypto>(&self.host_static_privkey)
    }

    pub(crate) fn host_static_privkey(&self) -> [u8; 32] {
        self.host_static_privkey
    }

    pub(crate) fn host_name(&self) -> &str {
        &self.host_name
    }

    pub(crate) fn app_name(&self) -> &str {
        &self.app_name
    }

    /// Session used for messages written using [`Transport::write_message`]. Session 0 is a
    /// seedless session that can be used for operations that don't require the wallet seed.
    pub(crate) fn session_id(&self) -> u8 {
        self.session_id
    }

    /// Set the session used for subsequent messages.
    pub(crate) fn set_session_id(&mut self, session_id: u8) {
        self.session_id = session_id;
    }

    /// Return a session identifier that has not been used on this channel yet. Session
    /// identifiers are reused after 255 sessions have been created, except for the current
    /// one: the device discards the previous session with the same identifier even if the new
    /// session cannot be created.
    pub(crate) fn new_session_id(&mut self) -> u8 {
        loop {
            self.last_session_id = self.last_session_id.checked_add(1).unwrap_or(1);
            if self.last_session_id != self.session_id {
                return self.last_session_id;
            }
        }
    }

    /// Send a message and wait for the device to acknowledge it.
    pub fn write_raw(
        &mut self,
        session_id: u8,
        message_type: u16,
        payload: &[u8],
    ) -> Result<(), Error> {
        trace!("THP write sid={session_id} type={message_type} len={}", payload.len());
        self.check_closed()?;
        let result = self.channel.write(session_id, message_type, payload);
        self.close_on_error(result, true)
    }

    /// Wait for a message from the device. Returns session id, message type and the payload.
    pub fn read_raw(&mut self) -> Result<(u8, u16, Vec<u8>), Error> {
        self.check_closed()?;
        let result = self.channel.read();
        let (session_id, message_type, payload) = self.close_on_error(result, false)?;
        trace!("THP read sid={session_id} type={message_type} len={}", payload.len());
        Ok((session_id, message_type, payload))
    }

    /// Close the channel if `result` is an error after which it cannot be used, so that further
    /// calls fail with [`ThpChannelError::ChannelClosed`] instead of misleading errors.
    ///
    /// Only a message rejected before it was sent, e.g. because it is too long, leaves the
    /// channel usable. `writing` tells whether `result` is from writing a message. Other errors
    /// are fatal. E.g. after a timeout, the device may still respond to the previous request.
    /// As waiting cannot be resumed, the response would be mistaken for the response to the
    /// next request.
    fn close_on_error<T>(
        &mut self,
        result: blocking::Result<T, Error>,
        writing: bool,
    ) -> Result<T, Error> {
        result.map_err(|error| {
            let channel = self.channel.channel();
            match error {
                blocking::Error::Thp(e)
                    if writing && !channel.is_failed() && channel.sending_retry().is_none() =>
                {
                    ThpChannelError::InvalidMessage(e.as_str()).into()
                }
                error => {
                    warn!("Closing THP channel after error: {error}");
                    self.close();
                    error.into()
                }
            }
        })
    }

    /// Fails with [`ThpChannelError::ChannelClosed`] if the channel was closed.
    pub(crate) fn check_closed(&self) -> Result<(), Error> {
        if self.closed {
            return Err(ThpChannelError::ChannelClosed.into());
        }
        Ok(())
    }
}

impl Transport for ThpTransport {
    fn session_begin(&mut self) -> Result<(), Error> {
        Ok(())
    }

    fn session_end(&mut self) -> Result<(), Error> {
        Ok(())
    }

    fn write_message(&mut self, message: ProtoMessage) -> Result<(), Error> {
        let message_type = message.message_type() as u16;
        self.write_raw(self.session_id, message_type, message.payload())
    }

    fn read_message(&mut self) -> Result<ProtoMessage, Error> {
        // The device responds within the session of the request. A message for another session,
        // e.g. a late response to an earlier request, is not ours. It is dropped rather than
        // kept for later, where it would be mistaken for the response to another request.
        let (message_type, payload) = loop {
            let (session_id, message_type, payload) = self.read_raw()?;
            if session_id == self.session_id {
                break (message_type, payload);
            }
            warn!(
                "Ignoring message type {message_type} for session {session_id}, expected {}.",
                self.session_id
            );
        };
        let message_type = MessageType::from_i32(message_type.into())
            .ok_or(Error::InvalidMessageType(message_type.into()))?;
        Ok(ProtoMessage(message_type, payload))
    }

    fn as_thp(&self) -> Option<&ThpTransport> {
        Some(self)
    }

    fn as_thp_mut(&mut self) -> Option<&mut ThpTransport> {
        Some(self)
    }
}
