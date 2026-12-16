//! Host side of a channel with blocking I/O over a C++ [`Link`](ffi::Link).

use std::time::Duration;

use cxx::UniquePtr;
use trezor_thp::{
    ChannelIO,
    channel::{
        HANDSHAKE_HASH_LEN, PRIVKEY_LEN, PUBKEY_LEN, Phase,
        blocking::{self, HandshakeError},
    },
    credential,
};

use crate::{Error, LinkError, RustCrypto, credential::CredentialList, ffi};

/// Timeouts of the C++ API in milliseconds, saturating.
fn to_ms(duration: Duration) -> u32 {
    duration.as_millis().try_into().unwrap_or(u32::MAX)
}

pub(crate) fn config_to_ffi(config: &blocking::Config) -> ffi::Config {
    ffi::Config {
        max_retransmissions: config.max_retransmissions,
        allocation_timeout_ms: to_ms(config.allocation_timeout),
        allocation_attempts: config.allocation_attempts,
        max_busy_backoff_ms: to_ms(config.max_busy_backoff),
        response_timeout_ms: to_ms(config.response_timeout),
        try_to_unlock: config.try_to_unlock,
    }
}

pub(crate) fn config_from_ffi(config: &ffi::Config) -> blocking::Config {
    let ms = |ms: u32| Duration::from_millis(ms.into());
    blocking::Config {
        max_retransmissions: config.max_retransmissions,
        allocation_timeout: ms(config.allocation_timeout_ms),
        allocation_attempts: config.allocation_attempts,
        max_busy_backoff: ms(config.max_busy_backoff_ms),
        response_timeout: ms(config.response_timeout_ms),
        try_to_unlock: config.try_to_unlock,
        ..Default::default()
    }
}

/// [`blocking::Link`] implemented in C++, never null.
pub(crate) struct CppLink(UniquePtr<ffi::Link>);

impl blocking::Link for CppLink {
    type Error = LinkError;

    fn write_packet(&mut self, packet: &[u8]) -> Result<(), LinkError> {
        self.0
            .pin_mut()
            .write_packet(packet)
            .map_err(LinkError::Exception)
    }

    fn read_packet(&mut self, timeout: Duration) -> Result<Option<Vec<u8>>, LinkError> {
        // Round up, zero would mean no timeout for some APIs, e.g. libusb.
        let timeout_ms = timeout.as_micros().div_ceil(1000).max(1);
        // The timeout is never longer than `blocking::MAX_TIMEOUT`.
        let timeout_ms = timeout_ms.try_into().unwrap_or(u32::MAX);
        let mut packet = vec![0u8; self.packet_len()];
        let len = self
            .0
            .pin_mut()
            .read_packet(&mut packet, timeout_ms)
            .map_err(LinkError::Exception)?;
        if len > packet.len() {
            return Err(LinkError::InvalidLength(len));
        }
        if len == 0 {
            return Ok(None);
        }
        packet.truncate(len);
        Ok(Some(packet))
    }

    fn packet_len(&self) -> usize {
        self.0.packet_len()
    }
}

type BlockingChannel = blocking::BlockingChannel<CppLink, RustCrypto>;

pub(crate) struct Channel {
    channel: BlockingChannel,
    device_properties: Vec<u8>,
    host_static_privkey: [u8; PRIVKEY_LEN],
    needs_pairing: bool,
}

impl Channel {
    pub(crate) fn open(
        link: UniquePtr<ffi::Link>,
        credentials: &[ffi::Credential],
        config: &ffi::Config,
    ) -> Result<Box<Self>, Error> {
        if link.is_null() {
            return Err(Error::NullPointer("link"));
        }
        let mut credentials = CredentialList::new(credentials);
        let opening = blocking::allocate::<RustCrypto, _, _>(
            CppLink(link),
            &mut credentials,
            config_from_ffi(config),
        )?;
        let device_properties = opening.device_properties().to_vec();
        let channel = opening.handshake().map_err(|e| match e {
            HandshakeError::Timeout(_) => Error::Channel(blocking::Error::Timeout),
            HandshakeError::Failed(e) => Error::Channel(e),
        })?;
        // Always set by a successful handshake.
        let host_static_privkey = credentials
            .local_static_privkey
            .ok_or(Error::Channel(blocking::Error::HandshakeFailed))?;
        let needs_pairing = match channel.channel().phase() {
            Phase::PairingCredential {
                handshake_pairing_state,
            } => !handshake_pairing_state.is_paired(),
            // Not returned by the handshake.
            Phase::EncryptedTransport => false,
        };
        Ok(Box::new(Self {
            channel,
            device_properties,
            host_static_privkey,
            needs_pairing,
        }))
    }

    pub(crate) fn device_properties(&self) -> &[u8] {
        &self.device_properties
    }

    pub(crate) fn channel_id(&self) -> u16 {
        self.channel.channel().channel_id()
    }

    pub(crate) fn handshake_hash(&self) -> [u8; HANDSHAKE_HASH_LEN] {
        *self.channel.channel().handshake_hash()
    }

    pub(crate) fn needs_pairing(&self) -> bool {
        self.needs_pairing
    }

    pub(crate) fn host_static_privkey(&self) -> [u8; PRIVKEY_LEN] {
        self.host_static_privkey
    }

    pub(crate) fn host_static_pubkey(&self) -> [u8; PUBKEY_LEN] {
        credential::public_key::<RustCrypto>(&self.host_static_privkey)
    }

    pub(crate) fn end_pairing(&mut self) {
        self.channel.channel_mut().end_pairing();
    }

    pub(crate) fn write(
        &mut self,
        session_id: u8,
        message_type: u16,
        payload: &[u8],
    ) -> Result<(), Error> {
        Ok(self.channel.write(session_id, message_type, payload)?)
    }

    pub(crate) fn read(&mut self, message: &mut ffi::Message) -> Result<bool, Error> {
        match self.channel.read() {
            Ok((session_id, message_type, payload)) => {
                *message = ffi::Message {
                    session_id,
                    message_type,
                    payload,
                };
                Ok(true)
            }
            Err(blocking::Error::Timeout) => Ok(false),
            Err(e) => Err(e.into()),
        }
    }
}
