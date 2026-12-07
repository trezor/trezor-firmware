#[cfg(feature = "use_std")]
pub mod blocking;
#[cfg(feature = "use_std")]
pub mod buffered;
pub mod device;
pub mod host;
mod noise;
#[cfg(test)]
pub(crate) mod test;

use crate::{
    Error, Role,
    alternating_bit::{ChannelSync, SyncBits},
    crc32::CHECKSUM_LEN,
    error::{Result, TransportError},
    fragment::{Fragmenter, Reassembler},
    header::{BROADCAST_CHANNEL_ID, Header, NONCE_LEN, parse_cb_channel, parse_u16},
    util::max,
};

use core::num::NonZeroU16;

use noise::NoiseCiphers;
pub use noise::{
    Backend, Cipher, DH, HANDSHAKE_HASH_LEN, Hash, PRIVKEY_LEN, PUBKEY_LEN, TAG_LEN, U8Array,
};

pub const MAX_DEVICE_PROPERTIES_LEN: usize = 64;
pub const MAX_CREDENTIAL_LEN: usize = 128;

// Size of internal buffer needed when opening a channel: host-to-device direction.
const HANDSHAKE_BUFFER_HTD_LEN: usize =
    PUBKEY_LEN + MAX_CREDENTIAL_LEN + 2 * TAG_LEN + CHECKSUM_LEN; // HandshakeCompletionRequest

const MAX_ALLOC_RESPONSE_LEN: usize =
    (NONCE_LEN as usize) + 2 + MAX_DEVICE_PROPERTIES_LEN + CHECKSUM_LEN;
// Size of internal buffer needed when opening a channel: device-to-host direction.
const HANDSHAKE_BUFFER_DTH_LEN: usize = max(
    MAX_ALLOC_RESPONSE_LEN,                      // ChannelAllocationResponse
    2 * PUBKEY_LEN + 2 * TAG_LEN + CHECKSUM_LEN, // HandshakeInitiationResponse
);

pub const APP_HEADER_LEN: usize = 3; // session id (1) + message type (2)

/// Required size of the send buffer in addition to serialized message length.
/// Session ID (1B) + message type (2B) + AEAD tag (16B).
pub const SEND_BUFFER_OVERHEAD: usize = APP_HEADER_LEN + TAG_LEN;

/// Used during channel allocation on broadcast channel.
#[derive(Copy, Clone, PartialEq, Eq)]
struct Nonce([u8; NONCE_LEN as _]);

impl Nonce {
    pub const LEN: usize = NONCE_LEN as _;

    pub fn random<B: Backend>() -> Self {
        let mut bytes = [0u8; Self::LEN];
        B::random_bytes(&mut bytes);
        Self(bytes)
    }

    pub fn parse(bytes: &[u8]) -> Result<(Self, &[u8])> {
        bytes
            .split_first_chunk::<{ Nonce::LEN }>()
            .map(|(n, p)| (Nonce(*n), p))
            .ok_or_else(Error::malformed_data)
    }

    pub fn as_slice(&self) -> &[u8] {
        &self.0
    }
}

/// Sent by device after successful handshake to indicate whether pairing is required.
#[repr(u8)]
#[cfg_attr(feature = "use_std", derive(Debug))]
#[derive(Copy, Clone, PartialEq, Eq)]
pub enum PairingState {
    Unpaired = 0,
    Paired = 1,
    PairedAutoconnect = 2,
}

impl PairingState {
    pub fn is_paired(&self) -> bool {
        !matches!(self, Self::Unpaired)
    }
}

impl TryFrom<&[u8]> for PairingState {
    type Error = Error;

    fn try_from(bytes: &[u8]) -> Result<Self> {
        Ok(match bytes {
            [n] => PairingState::try_from(*n)?,
            _ => return Err(Error::malformed_data()),
        })
    }
}

impl TryFrom<u8> for PairingState {
    type Error = Error;

    fn try_from(val: u8) -> Result<Self> {
        Ok(match val {
            0 => Self::Unpaired,
            1 => Self::Paired,
            2 => Self::PairedAutoconnect,
            _ => return Err(Error::malformed_data()),
        })
    }
}

impl From<PairingState> for u8 {
    fn from(pairing_state: PairingState) -> Self {
        pairing_state as u8
    }
}

/// Is the channel currently sending a message?
enum SendState<R: Role> {
    /// Ready to send.
    Idle,
    /// In the process of sending a message, or waiting for ACK.
    Sending {
        fragmenter: Fragmenter<R>,
        retry: u8,
    },
    /// About to send Transport error, these are not ACKed.
    /// Transitions to Failed afterwards unless the error is recoverable.
    SendingError { error: TransportError },
    /// Channel is inoperable.
    Failed,
}

/// Is the channel currently receiving a message?
enum ReceiveState<R: Role> {
    /// Ready to receive.
    Idle,
    /// In the process of receiving a message, or waiting for the consumer to pick up
    /// an assembled message.
    Receiving { reassembler: Reassembler<R> },
    /// Channel is inoperable.
    Failed,
}

/// Whether pairing and credential phase has finished.
///
/// After channel is allocated, it goes through several phases until application
/// messages can be securely exchanged.
/// 1. Handshake phase
/// 2. Pairing phase
/// 3. Credential phase
/// 4. Encrypted transport phase
///
/// Channel in handshake phase has distinct type ([`host::ChannelOpen`] or
/// [`device::ChannelOpen`]) and a `complete()` method to obtain channel in pairing or
/// credential phase. In pairing and credential phase peers exchange protobuf messages, and by
/// exchanging `EndRequest` and `EndResponse`, transition to encrypted transport phase is
/// indicated. While application messages in encrypted transport phase can also use protobuf
/// messages, their meaning is generally different than in the other phases.
/// Application can use this enum to distinguish the context.
#[repr(u8)]
#[cfg_attr(feature = "use_std", derive(Debug))]
#[derive(Copy, Clone, PartialEq, Eq)]
pub enum Phase {
    /// Channel is in pairing or credential phase, depending on the outcome of the handshake
    /// phase.
    PairingCredential {
        handshake_pairing_state: PairingState,
    },
    /// Channel is in encrypted transport phase. Because this library doesn't understand
    /// protobuf, application must call [`Channel::end_pairing`] to indicate successful
    /// end of pairing/credential phase.
    EncryptedTransport,
}

/// THP channel with established secure layer.
///
/// There is no constructor, to obtain a channel please use [`host::Mux`]
/// or [`device::Mux`].
/// For actually sending and receiving messages please see [`ChannelIO`].
pub struct Channel<R: Role, B: Backend> {
    channel_id: u16,
    sync: ChannelSync,
    noise: Option<NoiseCiphers<B>>,
    send_ack: Option<SyncBits>,
    send_state: SendState<R>,
    receive_state: ReceiveState<R>,
    phase: Phase,
}

impl<R: Role, B: Backend> Channel<R, B> {
    fn new(channel_id: u16) -> Self {
        Self {
            channel_id,
            sync: ChannelSync::new(),
            noise: None,
            send_ack: None,
            send_state: SendState::Idle,
            receive_state: ReceiveState::Idle,
            // ChannelOpen must set this when returning Channel.
            // Use the least privileged value as a default.
            phase: Phase::PairingCredential {
                handshake_pairing_state: PairingState::Unpaired,
            },
        }
    }

    fn noise(&mut self) -> Result<&mut NoiseCiphers<B>> {
        self.noise.as_mut().ok_or_else(Error::unexpected_input)
    }

    pub fn handshake_hash(&self) -> &[u8; HANDSHAKE_HASH_LEN] {
        self.noise.as_ref().unwrap().handshake_hash()
    }

    /// Returns channel establishment state.
    pub fn phase(&self) -> Phase {
        self.phase
    }

    /// True if pairing/credential phase has finished and channel can be used to exchange
    /// application messages.
    pub fn is_encrypted_transport(&self) -> bool {
        matches!(self.phase, Phase::EncryptedTransport)
    }

    /// Application should call this whenever transitioning to the encrypted transport
    /// state.
    pub fn end_pairing(&mut self) {
        self.phase = Phase::EncryptedTransport;
    }

    pub fn remote_static_pubkey(&self) -> &[u8; PUBKEY_LEN] {
        self.noise.as_ref().unwrap().remote_static_pubkey()
    }

    pub fn is_failed(&self) -> bool {
        matches!(self.send_state, SendState::Failed)
            || matches!(self.receive_state, ReceiveState::Failed)
    }

    fn become_failed(&mut self) {
        self.send_state = SendState::Failed;
        self.receive_state = ReceiveState::Failed;
    }

    /// Return the retransmission attempt number (the first transmission returns 0),
    /// or `None` if the channel is currently not sending anything.
    pub fn sending_retry(&self) -> Option<u8> {
        match &self.send_state {
            SendState::Sending { retry, .. } => Some(*retry),
            _ => None,
        }
    }

    pub fn send_error(&mut self, error: TransportError) {
        self.send_state = SendState::SendingError { error };
    }

    fn raw_in_ext(
        &mut self,
        header: Header<R>,
        send_buffer: &[u8],
        override_ack_bit: bool,
    ) -> Result<()> {
        let SendState::Idle = self.send_state else {
            return Err(Error::not_ready());
        };
        let mut sb = self.sync.send_start().ok_or_else(Error::not_ready)?;
        if self.sync.is_ack_piggybacking_allowed() {
            // `sb` contains the ACK bit, cancel sending it as a message.
            self.send_ack = None;
            // Signal piggybacking support if host requested it.
            if override_ack_bit {
                sb = sb.with_ack_bit(true);
            }
        }
        let fragmenter = Fragmenter::new(header, sb, send_buffer)?;
        self.send_state = SendState::Sending {
            fragmenter,
            retry: 0,
        };
        Ok(())
    }

    fn raw_in(&mut self, header: Header<R>, send_buffer: &[u8]) -> Result<()> {
        self.raw_in_ext(header, send_buffer, false)
    }

    fn raw_out(&mut self, receive_buffer: &[u8]) -> Result<(Header<R>, usize)> {
        let ReceiveState::Receiving { reassembler, .. } = &mut self.receive_state else {
            return Err(Error::not_ready());
        };
        if !reassembler.is_done() {
            return Err(Error::not_ready());
        }
        // Possible optimization: provided receive_buffer is the same as passed to
        // `packet_in`, we're verifying the CRC for the second time, would be nice to
        // get rid of it but probably won't make things massively faster.
        let len = reassembler.verify(receive_buffer)?;
        self.send_ack = Some(self.sync.receive_acknowledge());
        let header = reassembler.header().clone();
        self.receive_state = ReceiveState::Idle;
        Ok((header, len))
    }

    fn handle_packet(
        &mut self,
        packet_buffer: &[u8],
        receive_buffer: &mut [u8],
    ) -> Result<PacketInResult> {
        let (cb, cid, _rest) = parse_cb_channel(packet_buffer)?;
        if cid != self.channel_id {
            log::warn!(
                "[{:04x}] Invalid channel {:04x}, ignoring.",
                self.channel_id,
                cid
            );
            return Err(Error::malformed_data());
        }
        if cb.is_ack() {
            self.handle_ack(packet_buffer)?;
            return Ok(PacketInResult::ack());
        } else if cb.is_error() {
            let te = self.handle_error(packet_buffer)?;
            return Ok(PacketInResult::transport_error(te));
        } else if cb.is_continuation() {
            self.handle_cont(packet_buffer, receive_buffer)?;
        } else if cb.is_handshake() || cb.is_encrypted_transport() {
            self.handle_invalid_seq(cb.sync_bits())?;
            if matches!(self.send_state, SendState::Sending { .. })
                && !self.sync.is_ack_piggybacking_allowed()
            {
                // Enforce half-duplex in 2.0.
                return Err(Error::malformed_data());
            }
            self.handle_init(packet_buffer, receive_buffer)?;
        } else {
            // Channel allocation and codec v1 are handled by Mux.
            let cb = u8::from(cb);
            log::warn!(
                "[{:04x}] Unexpected control byte 0x{:x}.",
                self.channel_id,
                cb
            );
            return Err(Error::malformed_data());
        }
        self.handle_last_packet(receive_buffer)
    }

    fn handle_ack(&mut self, packet_buffer: &[u8]) -> Result<()> {
        if matches!(self.send_state, SendState::Sending { .. }) {
            // Verify checksum.
            let _ = Reassembler::<R>::single(packet_buffer)?;
            let sb = SyncBits::try_from(packet_buffer)?;
            if self.sync.send_mark_delivered(sb) {
                self.send_state = SendState::Idle;
                return Ok(());
            } else {
                log::warn!("[{:04x}] Unexpected ACK bit.", self.channel_id);
            }
        }
        log::warn!("[{:04x}] Unexpected ACK.", self.channel_id);
        Err(Error::malformed_data())
    }

    fn handle_error(&mut self, packet_buffer: &[u8]) -> Result<TransportError> {
        if let Ok((header, payload)) = Reassembler::<R>::single(packet_buffer) {
            if header.is_error() {
                if let Ok(te) = TransportError::try_from(payload) {
                    log::error!(
                        "[{:04x}] Peer sent an error: {}.",
                        self.channel_id,
                        te.as_str()
                    );
                    if !te.is_recoverable() {
                        self.become_failed();
                    }
                    return Ok(te);
                } else {
                    log::error!(
                        "[{:04x}] Peer sent unknown error 0x{:x}.",
                        self.channel_id,
                        payload.first().unwrap_or(&0)
                    );
                }
            }
            self.become_failed();
            return Err(Error::malformed_data());
        }
        log::warn!(
            "[{:04x}] Peer sent an error with invalid CRC.",
            self.channel_id
        );
        Err(Error::malformed_data())
    }

    fn handle_cont(&mut self, packet_buffer: &[u8], receive_buffer: &mut [u8]) -> Result<()> {
        let ReceiveState::Receiving { reassembler } = &mut self.receive_state else {
            return Err(Error::malformed_data());
        };
        reassembler.update(packet_buffer, receive_buffer)
    }

    fn handle_invalid_seq(&mut self, sb: SyncBits) -> Result<()> {
        if self.sync.receive_start(sb) {
            return Ok(());
        }
        if self.sync.is_ack_piggybacking_allowed()
            && matches!(self.send_state, SendState::Sending { .. })
        {
            // ACK we sent was lost. Will be retransmitted along current outgoing message.
            log::debug!("[{:04x}] Bad seq bit, ignoring packet.", self.channel_id);
        } else if !matches!(self.receive_state, ReceiveState::Receiving { .. }) {
            // Might happen when we've sent an ACK and it got lost or delayed.
            // We end up sending reply while the other side is retransmitting.
            // NOTE: no checksum verification because we drop the continuations
            log::debug!("[{:04x}] Bad seq bit, resending last ACK.", self.channel_id);
            self.send_ack = Some(SyncBits::new().with_ack_bit(sb.seq_bit()));
        }
        Err(Error::malformed_data())
    }

    fn handle_init(&mut self, packet_buffer: &[u8], receive_buffer: &mut [u8]) -> Result<()> {
        receive_buffer.fill(0);
        let reassembler = Reassembler::new(packet_buffer, receive_buffer)?;
        self.receive_state = ReceiveState::Receiving { reassembler };
        Ok(())
    }

    fn handle_last_packet(&mut self, receive_buffer: &mut [u8]) -> Result<PacketInResult> {
        let ReceiveState::Receiving { reassembler } = &self.receive_state else {
            return Err(Error::unexpected_input());
        };
        let mut message_ready = false;
        let mut ack_received = false;
        if reassembler.is_done() {
            if let Err(e) = reassembler.verify(receive_buffer) {
                log::warn!(
                    "[{:04x}] Reassembled message with invalid checksum.",
                    self.channel_id
                );
                self.receive_state = ReceiveState::Idle;
                return Err(e);
            }
            message_ready = true;
            if matches!(self.send_state, SendState::Sending { .. })
                && self.sync.is_ack_piggybacking_allowed()
                && !self.sync.can_send()
            {
                if self.sync.send_mark_delivered(reassembler.sync_bits()) {
                    ack_received = true;
                    self.send_state = SendState::Idle;
                } else {
                    log::warn!("[{:04x}] Unexpected ACK bit.", self.channel_id);
                }
            }
        }
        let pir = PacketInResult::Accepted {
            ack_received,
            message_ready,
            pong: false,
            buffer_size: self.check_buffer_len(receive_buffer),
        };
        Ok(pir)
    }

    fn check_buffer_len(&self, receive_buffer: &[u8]) -> Option<NonZeroU16> {
        let ReceiveState::Receiving { reassembler } = &self.receive_state else {
            return None;
        };
        let payload_len = reassembler.header().payload_len();
        let enlarge = (usize::from(payload_len) > receive_buffer.len())
            .then_some(payload_len)
            .and_then(NonZeroU16::new);
        if enlarge.is_some() {
            log::debug!(
                "Message is larger ({}) than receive buffer ({}), requesting reallocation.",
                payload_len,
                receive_buffer.len()
            );
        }
        enlarge
    }
}

/// Whether channel state changed after calling [`ChannelIO::packet_in`].
#[cfg_attr(feature = "use_std", derive(Debug))]
#[derive(PartialEq, Eq)]
#[non_exhaustive]
pub enum PacketInResult {
    /// Channel ingested the packet and updated its state.
    Accepted {
        /// True if the packet contained valid ACK and channel is ready to send next message.
        ack_received: bool,
        /// If true the event loop should schedule calling [`ChannelIO::message_out`].
        message_ready: bool,
        /// True if the packet was a valid keep-alive reply ("PONG") message.
        pong: bool,
        /// If Some, initiation packet was received for message that is larger than the current
        /// receive buffer. Resize it (keep the initial part) or destroy the channel.
        /// Please note the size is returned before checksum verification and can be unusually
        /// large in presence of bit errors.
        buffer_size: Option<NonZeroU16>,
    },
    /// Peer sent a `TRANSPORT_ERROR` message.
    TransportError {
        /// Error sent by the peer.
        error: TransportError,
    },
    /// Channel cannot process the packet, possibly because it was damaged in transit.
    /// Channel remains usable after this error.
    Ignored { error: Error },
    /// Channel became inoperable due to this packet. Event loop should destroy it.
    Failed { error: Error },
    /// This packet is addressed to different channel. Event loop should look up the channel
    /// by its ID and call its [`ChannelIO::packet_in`].
    /// Only [`device::Mux`] and [`host::Mux`] return this variant.
    Route {
        /// Channel id of the destination. Never a broadcast.
        channel_id: u16,
        /// If Some, initiation packet was received for message with the given payload length.
        /// Make sure you're calling [`ChannelIO::packet_in`] with receive buffer at least as large.
        /// Please note the size is returned before checksum verification and can be unusually
        /// large in presence of bit errors.
        /// In particular, this is `None` for ACK messages, continuations and transport errors.
        // NOTE: would be neat to get PacketInResult to fit in 32bit word but how? Buffer size can
        // be e.g. 12 bit integer denoting 16-byte blocks but not sure how to pack it. The buffer
        // size in `Accepted` is not very important and can probably be turned into a bool.
        buffer_size: Option<NonZeroU16>,
    },
    /// Channel allocation request/response was received. Event loop should call
    /// `channel_alloc` to create new channel object. Only [`device::Mux`] and [`host::Mux`]
    /// return this variant. There is no queue, do it before processing the next packet.
    ///
    /// On the device side, application is responsible for allocating unique ids. It can use
    /// [`device::ChannelIdAllocator`] but still must check the result for uniqueness.
    ChannelAllocation,
    /// Call [`device::ChannelOpen::set_static_key`] or [`device::ChannelOpen::send_device_locked`].
    /// Only [`device::ChannelOpen`] returns this variant.
    HandshakeKeyRequired { try_to_unlock: bool },
}

impl PacketInResult {
    const fn accept(message_ready: bool) -> Self {
        Self::Accepted {
            ack_received: false,
            message_ready,
            pong: false,
            buffer_size: None,
        }
    }

    const fn ignore(error: Error) -> Self {
        Self::Ignored { error }
    }

    const fn ack() -> Self {
        Self::Accepted {
            ack_received: true,
            message_ready: false,
            pong: false,
            buffer_size: None,
        }
    }

    const fn transport_error(e: TransportError) -> Self {
        Self::TransportError { error: e }
    }

    const fn route(channel_id: u16, payload_len: Option<u16>) -> Self {
        let buffer_size = match payload_len {
            // Using larger buffer should be safe. Empty messages are valid on the transport
            // layer but they will fail the minimum app header length check anyway.
            Some(0) => Some(NonZeroU16::new(1).unwrap()),
            Some(n) => Some(NonZeroU16::new(n).unwrap()),
            None => None,
        };
        Self::Route {
            channel_id,
            buffer_size,
        }
    }

    const fn fail(error: Error) -> Self {
        Self::Failed { error }
    }

    const fn channel_allocation() -> Self {
        Self::ChannelAllocation
    }

    const fn pong() -> Self {
        Self::Accepted {
            ack_received: false,
            message_ready: false,
            pong: true,
            buffer_size: None,
        }
    }

    /// True if the received packet was valid ACK.
    pub const fn got_ack(&self) -> bool {
        match self {
            Self::Accepted { ack_received, .. } => *ack_received,
            _ => false,
        }
    }

    /// True if the received packet was the last fragment of incoming message.
    /// Event loop should call [`ChannelIO::message_out`]. The message is
    /// not guaranteed to be valid.
    pub const fn got_message(&self) -> bool {
        matches!(
            self,
            Self::Accepted {
                message_ready: true,
                ..
            }
        )
    }

    pub const fn got_channel(&self) -> bool {
        matches!(self, Self::ChannelAllocation)
    }

    pub const fn got_pong(&self) -> bool {
        matches!(self, Self::Accepted { pong: true, .. })
    }

    pub const fn got_transport_error(&self) -> bool {
        matches!(self, Self::TransportError { .. })
    }

    pub fn check_failed(self) -> Result<Self> {
        if let Self::Failed { error: e } = self {
            return Err(e);
        }
        Ok(self)
    }

    // Fold Result<PacketInResult> into PacketInResult, separating fatal and nonfatal errors.
    fn from_result(res: Result<Self>) -> Self {
        match res {
            Err(e)
                if matches!(
                    e,
                    Error::MalformedData | Error::InvalidChecksum | Error::NotReady
                ) =>
            {
                Self::ignore(e)
            }
            Err(e) => Self::fail(e),
            Ok(x) => x,
        }
    }
}

/// Trait for communicating over THP channel.
///
/// As we have distinct types for channels in different phases of being established,
/// they share this trait for doing I/O.
///
/// A channel is an object that consumes (USB, BLE, UDP) packets and produces application
/// messages (usually protobuf encoded), and also consumes such messages to produce packets.
/// It also needs to be notified when a messages takes too long to send and should to be
/// retransmitted.
///
/// To give the application freedom in handling precious buffers used during message
/// fragmentation and reassembly, channel does not keep ownership of them, instead they need
/// to be passed along every call. You can wrap the channel in `buffered::Buffered` (feature
/// `use_std`) to handle the buffers for you.
pub trait ChannelIO {
    /// Pass incoming packet into a channel.
    ///
    /// Please note the caller should first check whether channel ID matches.
    ///
    /// If [`PacketInResult::got_message()`] of the returned value evaluates to true the application
    /// should call [`ChannelIO::message_out`]. If that succeeds, an ACK will be queued and
    /// [`ChannelIO::packet_out`] should be called.
    fn packet_in(&mut self, packet_buffer: &[u8], receive_buffer: &mut [u8]) -> PacketInResult;

    /// Is channel ready to accept incoming packet?
    ///
    /// Only provided for completeness as the channel is always ready to drop unexpected packets.
    fn packet_in_ready(&self) -> bool {
        true
    }

    /// Write outgoing packet to `packet_buffer`. Returns [`Error::NotReady`] if there isn't one.
    fn packet_out(&mut self, packet_buffer: &mut [u8], send_buffer: &[u8]) -> Result<()>;

    /// Is channel ready to send a packet?
    fn packet_out_ready(&self) -> bool;

    /// Submit prepared send buffer to encrypt and fragment into packets.
    ///
    /// The message including the application header (session id, message type) is passed in
    /// `send_buffer`, occupying first `plaintext_len` bytes. There must be at least 16 more
    /// bytes in the buffer for the authentication tag.
    ///
    /// Instead of this function you can use [`Self::message_in_from`] to prepare the send
    /// buffer for you.
    ///
    /// Returns [`Error::NotReady`] if the channel hasn't finished sending the previous message
    /// (did not send all fragments or did not receive valid ACK), or if the channel is
    /// currently receiving.
    fn message_in(&mut self, plaintext_len: usize, send_buffer: &mut [u8]) -> Result<()>;

    /// Is channel ready to send next message?
    ///
    /// After calling [`Self::message_in`] this method returns `false` until valid ACK is received
    /// from the other side.
    fn message_in_ready(&self) -> bool;

    /// Pick up reassembled and decrypted message. The channel will send ACK packet afterwards.
    ///
    /// Returns [`Error::NotReady`] if there is no reassembled message.
    fn message_out<'a>(&mut self, receive_buffer: &'a mut [u8]) -> Result<(u8, u16, &'a [u8])>;

    /// Is there a reassembled incoming message ready?
    ///
    /// You can use [`PacketInResult::got_message`] instead of this method.
    ///
    /// Please note the incoming message may not be valid.
    fn message_out_ready(&self) -> bool; // unused

    /// Retransmit message previously submitted using [`Self::message_in`]. Does nothing if
    /// ACK was already received.
    /// The library does not limit the number of retries - application needs to decide when
    /// to abandon the channel.
    fn message_retransmit(&mut self) -> Result<()>;

    /// Submit message for channel to encrypt and fragment into packets.
    ///
    /// The length of `send_buffer` must be at least [`SEND_BUFFER_OVERHEAD`] more than
    /// the message length.
    ///
    /// Returns [`Error::NotReady`] if the channel hasn't finished sending the previous message
    /// (did not send all fragments or did not receive valid ACK), or if the channel is
    /// currently receiving.
    fn message_in_from(
        &mut self,
        session_id: u8,
        message_type: u16,
        message: &[u8],
        send_buffer: &mut [u8],
    ) -> Result<()> {
        if !self.message_in_ready() {
            return Err(Error::not_ready());
        }
        let plaintext_len = message.len() + APP_HEADER_LEN;
        if send_buffer.len() < plaintext_len {
            return Err(Error::insufficient_buffer());
        }
        send_buffer[0] = session_id;
        send_buffer[1..3].copy_from_slice(&message_type.to_be_bytes());
        send_buffer[3..plaintext_len].copy_from_slice(message);
        self.message_in(plaintext_len, send_buffer)
    }

    /// Get channel identifier, or `BROADCAST_CHANNEL_ID` for muxes.
    fn channel_id(&self) -> u16;
}

impl<R: Role, B: Backend> ChannelIO for Channel<R, B> {
    fn packet_in(&mut self, packet_buffer: &[u8], receive_buffer: &mut [u8]) -> PacketInResult {
        if self.is_failed() {
            return PacketInResult::fail(Error::unexpected_input());
        }
        let res = PacketInResult::from_result(self.handle_packet(packet_buffer, receive_buffer));
        if let PacketInResult::Failed { .. } = res {
            self.become_failed();
        }
        res
    }

    fn packet_out(&mut self, packet_buffer: &mut [u8], send_buffer: &[u8]) -> Result<()> {
        // Send pending ACK, even if Failed.
        if let Some(sb) = self.send_ack.take() {
            let header = Header::<R>::new_ack(self.channel_id)?;
            Fragmenter::single(header, sb, &[], packet_buffer)?;
            return Ok(());
        }
        if let SendState::SendingError { error } = self.send_state {
            let header = Header::<R>::new_error(self.channel_id)?;
            Fragmenter::single(header, SyncBits::new(), &[error.into()], packet_buffer)?;
            if error.is_recoverable() {
                self.send_state = SendState::Idle;
            } else {
                self.become_failed();
            }
            return Ok(());
        }
        let SendState::Sending { fragmenter, .. } = &mut self.send_state else {
            return Err(Error::not_ready());
        };
        let written = fragmenter.next(send_buffer, packet_buffer)?;
        if !written {
            return Err(Error::not_ready());
        }
        if fragmenter.is_done() {
            if fragmenter.header().channel_id() == BROADCAST_CHANNEL_ID {
                // This is a special case for `channel_allocation_response` which is the only
                // message sent through Channel (by `device::ChannelOpen`) but does not
                // wait for ACK because as it is sent on broadcast channel.
                self.send_state = SendState::Idle;
            } else {
                self.sync.send_finish();
            }
        }
        Ok(())
    }

    fn packet_out_ready(&self) -> bool {
        match &self.send_state {
            _ if self.send_ack.is_some() => true,
            SendState::SendingError { .. } => true,
            SendState::Sending { fragmenter, .. } => !fragmenter.is_done(),
            _ => false,
        }
    }

    fn message_in(&mut self, plaintext_len: usize, send_buffer: &mut [u8]) -> Result<()> {
        if !self.message_in_ready() {
            return Err(Error::not_ready());
        }
        let encrypted_len = plaintext_len + TAG_LEN;
        if send_buffer.len() < encrypted_len {
            return Err(Error::insufficient_buffer());
        }
        // Validate length before encrypting, failed encryption would desynchronize the nonce.
        let header = Header::new_encrypted(self.channel_id, &send_buffer[..encrypted_len])?;
        self.noise()?.encrypt(send_buffer, plaintext_len)?;
        self.raw_in(header, send_buffer)
    }

    fn message_in_ready(&self) -> bool {
        matches!(self.send_state, SendState::Idle)
            && !matches!(self.receive_state, ReceiveState::Failed)
    }

    fn message_out<'a>(&mut self, receive_buffer: &'a mut [u8]) -> Result<(u8, u16, &'a [u8])> {
        let (header, len) = self.raw_out(receive_buffer)?;
        let receive_buffer = &mut receive_buffer[..len];

        if !header.is_encrypted() {
            log::error!(
                "[{:04x}] Invalid message type, expecting EncryptedTransport.",
                self.channel_id
            );
            return Err(Error::malformed_data());
        }

        let receive_buffer = match self.noise()?.decrypt(receive_buffer) {
            Ok(plaintext_len) => &receive_buffer[..plaintext_len],
            Err(e) => {
                if R::is_host() {
                    log::error!("[{:04x}] Decryption failed.", self.channel_id);
                    self.become_failed();
                } else {
                    log::error!(
                        "[{:04x}] Decryption failed, sending DECRYPTION_FAILED.",
                        self.channel_id
                    );
                    self.send_error(TransportError::DecryptionFailed);
                }
                return Err(e);
            }
        };
        if receive_buffer.len() < APP_HEADER_LEN {
            log::error!("[{:04x}] Incoming message too short.", self.channel_id);
            // fails on the next two lines
        }
        let (session_id, rest) = receive_buffer
            .split_first()
            .ok_or_else(Error::malformed_data)?;
        let (message_type, rest) = parse_u16(rest)?;
        Ok((*session_id, message_type, rest))
    }

    fn message_out_ready(&self) -> bool {
        match &self.receive_state {
            ReceiveState::Receiving { reassembler } => reassembler.is_done(),
            _ => false,
        }
    }

    fn message_retransmit(&mut self) -> Result<()> {
        let SendState::Sending { fragmenter, retry } = &mut self.send_state else {
            log::warn!("[{:04x}] Nothing to retransmit.", self.channel_id);
            return Ok(());
        };
        *retry = retry.saturating_add(1);
        if !fragmenter.is_done() {
            log::warn!(
                "[{:04x}] Not retransmitting before all fragments are sent.",
                self.channel_id
            );
            return Ok(());
        }
        log::debug!(
            "[{:04x}] Retransmitting message, retry {}.",
            self.channel_id,
            retry
        );
        fragmenter.reset();
        Ok(())
    }

    fn channel_id(&self) -> u16 {
        self.channel_id
    }
}

/// The maximum number of transport payload retransmissions that the sender should attempt.
/// Defined in the specification, applications are free to use lower number.
pub const MAX_RETRANSMISSION_COUNT: u8 = 50;

/// Returns how many milliseconds to wait for an ACK for a given retransmission attempt.
/// First timeout (0th retry) is after 200ms till ~3.52s.
///
/// Taken from the original micropython implementation - not part of the specification,
/// you are free to use different function. It is recommended to measure the duration between
/// sending last packet and receiving an ACK ("ack_latency") and add it to this number.
pub fn retransmit_after_ms(retry: u8) -> u32 {
    let retry: u32 = retry.min(MAX_RETRANSMISSION_COUNT - 1).into();

    10300 - 1010000 / retry.saturating_add(100)
}
