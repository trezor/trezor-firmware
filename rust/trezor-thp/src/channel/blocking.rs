//! Blocking I/O for the host side of a channel.
//!
//! Consumes a [`Link`] that sends and receives packets: writes outgoing packets, handles
//! acknowledgements and retransmits, backs off when the device is busy.
//!
//! Opening a channel:
//!
//! ```ignore
//! let config = blocking::Config::default();
//! let opening = blocking::allocate::<MyBackend, _, _>(link, &mut cred_store, config)?;
//! let mut channel = opening.handshake()?;
//! // pairing and credential phase using channel.write() and channel.read()
//! ```
//!
//! Waiting for a response from the device, which may be waiting for the user, is limited by
//! [`Config::response_timeout`]. The resulting timeout is not fatal, the call can be repeated
//! to continue waiting. A short timeout can be used to check whether the application wants to
//! stop waiting.

use std::{
    collections::VecDeque,
    fmt, thread,
    time::{Duration, Instant},
    vec::Vec,
};

use crate::{
    Backend, ChannelIO, Error as ThpError,
    channel::{
        PacketInResult,
        buffered::{Buffered, ChannelExt},
        host::{Channel, ChannelOpen, Mux},
        retransmit_after_ms,
    },
    credential::CredentialStore,
    error::TransportError,
};

/// Packet-oriented connection to the device, e.g. USB or UDP.
pub trait Link {
    type Error;

    /// Send a packet.
    fn write_packet(&mut self, packet: &[u8]) -> core::result::Result<(), Self::Error>;

    /// Receive a packet, waiting at most `timeout`, which is never longer than [`MAX_TIMEOUT`].
    /// Returns `Ok(None)` if the timeout expired.
    fn read_packet(
        &mut self,
        timeout: Duration,
    ) -> core::result::Result<Option<Vec<u8>>, Self::Error>;

    /// Length of the packets. Defaults to 64 bytes, the packet length of USB and UDP.
    fn packet_len(&self) -> usize {
        64
    }
}

/// Longest allowed timeout, see [`Config`]. Links therefore need not support long timeouts,
/// e.g. libusb overflows after 49 days.
pub const MAX_TIMEOUT: Duration = Duration::from_secs(60 * 60);

#[derive(Clone, Debug)]
pub struct Config {
    /// Maximum number of retransmissions of a message before giving up. Should not exceed
    /// [`MAX_RETRANSMISSION_COUNT`](super::MAX_RETRANSMISSION_COUNT).
    pub max_retransmissions: u8,
    /// How long to wait for the channel allocation response before sending another request.
    /// At most [`MAX_TIMEOUT`].
    pub allocation_timeout: Duration,
    /// How many times to send the channel allocation request.
    pub allocation_attempts: u8,
    /// Maximum time to wait before retransmitting when the device reports it is busy.
    pub max_busy_backoff: Duration,
    /// How long to wait for a response from the device before returning [`Error::Timeout`].
    /// The device may be waiting for the user, e.g. to unlock it or to confirm an action.
    /// At most [`MAX_TIMEOUT`]. Applications that want to allow cancelling such requests
    /// should set this to a sub-second value and run [`ChannelOpening::handshake`] and
    /// [`BlockingChannel::read`] in a loop.
    pub response_timeout: Duration,
    /// If the device is locked, ask the user to unlock it during the handshake. Otherwise the
    /// handshake fails with [`TransportError::DeviceLocked`].
    pub try_to_unlock: bool,
    /// Get the protocol version (major, minor) from the device's `ThpDeviceProperties` protobuf
    /// message, which this crate does not decode, see
    /// [`ChannelOpen::set_device_protocol_version`]. Returning `None`, e.g. because the message
    /// is malformed or the device is not supported, cancels [`allocate`].
    ///
    /// The default returns version 2.1, which only very old firmware does not support. Return
    /// the actual version to support such firmware.
    pub protocol_version: fn(&[u8]) -> Option<(u8, u8)>,
}

impl Default for Config {
    fn default() -> Self {
        Self {
            max_retransmissions: 20,
            allocation_timeout: Duration::from_secs(1),
            allocation_attempts: 5,
            max_busy_backoff: Duration::from_millis(500),
            response_timeout: Duration::from_secs(10 * 60),
            try_to_unlock: true,
            protocol_version: |_| Some((2, 1)),
        }
    }
}

/// Error of the blocking operations.
#[derive(Debug)]
pub enum Error<E> {
    /// Error of the underlying [`Link`].
    Link(E),
    /// Channel error. The channel should not be used after [`ThpError::UnexpectedInput`] or
    /// [`ThpError::CryptoError`].
    Thp(ThpError),
    /// The device reported a transport error. The channel can no longer be used.
    Transport(TransportError),
    /// The device did not acknowledge a message despite retransmissions.
    AckTimeout,
    /// The device did not respond to the channel allocation request.
    AllocationTimeout,
    /// The handshake failed.
    HandshakeFailed,
    /// [`Config::protocol_version`] rejected the device properties.
    InvalidDeviceProperties,
    /// The device did not respond within [`Config::response_timeout`]. Not fatal: the channel
    /// is unchanged and the call can be repeated to continue waiting.
    Timeout,
}

impl<E> From<ThpError> for Error<E> {
    fn from(error: ThpError) -> Self {
        Self::Thp(error)
    }
}

impl<E: fmt::Display> fmt::Display for Error<E> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Link(e) => write!(f, "link error: {e}"),
            Self::Thp(e) => write!(f, "THP error: {e}"),
            Self::Transport(e) => write!(f, "THP transport error: {e}"),
            Self::AckTimeout => f.write_str("device did not acknowledge the message"),
            Self::AllocationTimeout => f.write_str("device did not allocate a channel"),
            Self::HandshakeFailed => f.write_str("handshake failed"),
            Self::InvalidDeviceProperties => f.write_str("invalid device properties"),
            Self::Timeout => f.write_str("device did not respond in time"),
        }
    }
}

impl<E: fmt::Debug + fmt::Display> std::error::Error for Error<E> {}

pub type Result<T, E> = core::result::Result<T, Error<E>>;

/// Write all packets the channel has ready.
fn flush<L: Link + ?Sized, C: ChannelIO>(
    link: &mut L,
    channel: &mut Buffered<C>,
) -> Result<(), L::Error> {
    while channel.packet_out_ready() {
        match channel.packet_out() {
            Ok(packet) => {
                log::trace!("> {:02x?}", packet);
                link.write_packet(&packet).map_err(Error::Link)?;
            }
            Err(ThpError::NotReady) => break,
            Err(e) => return Err(e.into()),
        }
    }
    Ok(())
}

#[derive(Clone, Copy)]
enum Received {
    /// No packet arrived before the timeout.
    Nothing,
    /// A packet that acknowledged the message being sent.
    Ack,
    /// The device is busy, the message being sent needs to be retransmitted.
    Busy,
    /// Any other packet, including packets ignored by the channel.
    Other,
}

/// Read a packet and pass it to the channel.
fn receive<L: Link + ?Sized, C: ChannelIO>(
    link: &mut L,
    channel: &mut Buffered<C>,
    timeout: Duration,
) -> Result<Received, L::Error> {
    let Some(packet) = link.read_packet(timeout).map_err(Error::Link)? else {
        return Ok(Received::Nothing);
    };
    log::trace!("< {:02x?}", packet);
    match channel.packet_in(&packet) {
        pir if pir.got_ack() => return Ok(Received::Ack),
        PacketInResult::Failed { error } => return Err(error.into()),
        PacketInResult::TransportError {
            error: TransportError::TransportBusy,
        } => return Ok(Received::Busy),
        PacketInResult::TransportError { error } => return Err(Error::Transport(error)),
        _ => {}
    }
    Ok(Received::Other)
}

/// Point in time after which waiting is given up.
struct Deadline(Instant);

impl Deadline {
    /// `timeout` from now. Fails with [`ThpError::UnexpectedInput`] if the timeout is longer
    /// than [`MAX_TIMEOUT`].
    fn after<E>(timeout: Duration) -> Result<Self, E> {
        if timeout > MAX_TIMEOUT {
            return Err(ThpError::unexpected_input().into());
        }
        Ok(Self(Instant::now() + timeout))
    }

    /// How long to wait for the next packet, `None` if the deadline has passed.
    fn next_wait(&self) -> Option<Duration> {
        let remaining = self.0.saturating_duration_since(Instant::now());
        (!remaining.is_zero()).then_some(remaining)
    }
}

/// Receive a packet while waiting for the acknowledgement of the message being sent, and
/// retransmit the message if the acknowledgement does not arrive in time, or after a random
/// delay if the device is busy. Instead of retransmitting more than
/// [`Config::max_retransmissions`] times, fails with [`Error::AckTimeout`], or with
/// [`Error::Transport`] if the device is still busy.
///
/// `ack_deadline` is the time by which the current transmission, number `retry`, has to be
/// acknowledged. Pass `None` for a new message, the deadline is set when waiting starts. It is
/// cleared when the transmission ends, i.e. when it is acknowledged or the message is
/// retransmitted. Other packets, e.g. for other channels, don't postpone the deadline.
fn wait_for_ack<L: Link + ?Sized, C: ChannelIO, B: Backend>(
    link: &mut L,
    channel: &mut Buffered<C>,
    ack_deadline: &mut Option<Instant>,
    retry: u8,
    config: &Config,
) -> Result<(), L::Error> {
    let deadline = *ack_deadline.get_or_insert_with(|| {
        Instant::now() + Duration::from_millis(retransmit_after_ms(retry).into())
    });
    let remaining = deadline.saturating_duration_since(Instant::now());
    let received = if remaining.is_zero() {
        Received::Nothing
    } else {
        receive(link, channel, remaining)?
    };
    match received {
        Received::Nothing if retry >= config.max_retransmissions => return Err(Error::AckTimeout),
        Received::Busy if retry >= config.max_retransmissions => {
            return Err(Error::Transport(TransportError::TransportBusy));
        }
        Received::Nothing => {
            channel.message_retransmit()?;
            *ack_deadline = None;
        }
        Received::Busy => {
            let mut random = [0u8; 4];
            B::random_bytes(&mut random);
            let max_ms = config.max_busy_backoff.as_millis().max(1) as u64;
            let backoff = u64::from(u32::from_le_bytes(random)) % max_ms;
            log::debug!("Device is busy, retrying in {} ms.", backoff);
            thread::sleep(Duration::from_millis(backoff));
            channel.message_retransmit()?;
            *ack_deadline = None;
        }
        Received::Ack => *ack_deadline = None,
        Received::Other => {}
    }
    Ok(())
}

/// Allocate a new channel on `link`. Continue with [`ChannelOpening::handshake`].
pub fn allocate<B: Backend, L: Link, C: CredentialStore>(
    mut link: L,
    cred_store: C,
    config: Config,
) -> Result<ChannelOpening<L, C, B>, L::Error> {
    let mut mux = Mux::<B>::new().into_buffered();
    mux.set_packet_len(link.packet_len());
    for attempt in 1..=config.allocation_attempts {
        log::debug!("Requesting channel, attempt {}.", attempt);
        mux.request_channel(config.try_to_unlock);
        flush(&mut link, &mut mux)?;
        let deadline = Deadline::after(config.allocation_timeout)?;
        while let Some(wait) = deadline.next_wait() {
            receive(&mut link, &mut mux, wait)?;
            if mux.channel_alloc_ready() {
                let mut open = mux.map(|mux| mux.complete(cred_store))?;
                let (major, minor) = (config.protocol_version)(open.device_properties())
                    .ok_or(Error::InvalidDeviceProperties)?;
                open.set_device_protocol_version(major, minor);
                return Ok(ChannelOpening { link, open, config });
            }
        }
    }
    Err(Error::AllocationTimeout)
}

/// Allocated channel waiting for the handshake, see [`allocate`].
pub struct ChannelOpening<L, C: CredentialStore, B: Backend> {
    link: L,
    open: Buffered<ChannelOpen<C, B>>,
    config: Config,
}

impl<L: Link, C: CredentialStore, B: Backend> ChannelOpening<L, C, B> {
    /// The device's `ThpDeviceProperties` protobuf message.
    pub fn device_properties(&self) -> &[u8] {
        self.open.device_properties()
    }

    /// Perform the handshake and return the channel, ready for the pairing phase or, when a
    /// pairing credential was accepted, for the credential phase.
    ///
    /// The device's response may require the user to unlock the device. If it does not arrive
    /// within [`Config::response_timeout`], [`HandshakeError::Timeout`] is returned and the
    /// handshake can be continued by calling this method on the returned value.
    pub fn handshake(
        mut self,
    ) -> core::result::Result<BlockingChannel<L, B>, HandshakeError<L, C, B>> {
        match handshake(&mut self.link, &mut self.open, &self.config) {
            Ok(()) => {}
            Err(Error::Timeout) => return Err(HandshakeError::Timeout(Box::new(self))),
            Err(e) => return Err(HandshakeError::Failed(e)),
        }
        let channel = self
            .open
            .map(|open| open.complete())
            .map_err(|e| HandshakeError::Failed(e.into()))?;
        Ok(BlockingChannel::new(self.link, channel, self.config))
    }
}

pub enum HandshakeError<L: Link, C: CredentialStore, B: Backend> {
    /// The device did not respond within [`Config::response_timeout`]. Call
    /// [`ChannelOpening::handshake`] again to continue waiting.
    Timeout(Box<ChannelOpening<L, C, B>>),
    /// The handshake failed, the channel cannot be used.
    Failed(Error<L::Error>),
}

impl<L: Link, C: CredentialStore, B: Backend> From<HandshakeError<L, C, B>> for Error<L::Error> {
    fn from(error: HandshakeError<L, C, B>) -> Self {
        match error {
            HandshakeError::Timeout(_) => Error::Timeout,
            HandshakeError::Failed(e) => e,
        }
    }
}

impl<L: Link, C: CredentialStore, B: Backend> fmt::Debug for HandshakeError<L, C, B>
where
    L::Error: fmt::Debug,
{
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Timeout(_) => f.debug_tuple("Timeout").finish_non_exhaustive(),
            Self::Failed(e) => f.debug_tuple("Failed").field(e).finish(),
        }
    }
}

impl<L: Link, C: CredentialStore, B: Backend> fmt::Display for HandshakeError<L, C, B>
where
    L::Error: fmt::Display,
{
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Timeout(_) => fmt::Display::fmt(&Error::<L::Error>::Timeout, f),
            Self::Failed(e) => fmt::Display::fmt(e, f),
        }
    }
}

impl<L: Link, C: CredentialStore, B: Backend> std::error::Error for HandshakeError<L, C, B> where
    L::Error: fmt::Debug + fmt::Display
{
}

/// Perform the handshake until [`ChannelOpen::handshake_done`]. Returns [`Error::Timeout`] if
/// the device does not respond within [`Config::response_timeout`], the handshake can be
/// continued by calling the function again.
fn handshake<L: Link, C: CredentialStore, B: Backend>(
    link: &mut L,
    open: &mut Buffered<ChannelOpen<C, B>>,
    config: &Config,
) -> Result<(), L::Error> {
    log::debug!("[{:04x}] Performing handshake.", open.channel_id());
    let deadline = Deadline::after(config.response_timeout)?;
    let mut ack_deadline = None;
    loop {
        flush(link, open)?;
        if open.handshake_done() {
            return Ok(());
        }
        if open.handshake_failed() {
            return Err(Error::HandshakeFailed);
        }
        match open.sending_retry() {
            Some(retry) => wait_for_ack::<_, _, B>(link, open, &mut ack_deadline, retry, config)?,
            // Our message was acknowledged, wait for the response.
            None => {
                let Some(wait) = deadline.next_wait() else {
                    return Err(Error::Timeout);
                };
                receive(link, open, wait)?;
            }
        }
    }
}

/// Application message: session id, message type and the payload.
pub type AppMsg = (u8, u16, Vec<u8>);

/// Channel with established secure layer and blocking [`write`](BlockingChannel::write) and
/// [`read`](BlockingChannel::read).
pub struct BlockingChannel<L, B: Backend> {
    link: L,
    channel: Buffered<Channel<B>>,
    config: Config,
    /// Messages received while waiting for an acknowledgement.
    received: VecDeque<AppMsg>,
}

impl<L: Link, B: Backend> BlockingChannel<L, B> {
    fn new(link: L, channel: Buffered<Channel<B>>, config: Config) -> Self {
        Self {
            link,
            channel,
            config,
            received: VecDeque::new(),
        }
    }

    /// The underlying channel, e.g. to get the handshake hash.
    pub fn channel(&self) -> &Buffered<Channel<B>> {
        &self.channel
    }

    /// The underlying channel, e.g. to call [`Channel::end_pairing`].
    pub fn channel_mut(&mut self) -> &mut Buffered<Channel<B>> {
        &mut self.channel
    }

    pub fn link(&self) -> &L {
        &self.link
    }

    pub fn link_mut(&mut self) -> &mut L {
        &mut self.link
    }

    fn check_failed(&self) -> Result<(), L::Error> {
        if self.channel.is_failed() {
            return Err(ThpError::unexpected_input().into());
        }
        Ok(())
    }

    /// Send a message and wait until the device acknowledges it.
    ///
    /// If the device sends a message in the meantime without acknowledging ours, e.g. a failure
    /// after the user cancelled an operation on the device, the message is acknowledged and
    /// returned by the next [`read`](Self::read). This requires protocol version 2.1, see
    /// [`Config::protocol_version`].
    pub fn write(
        &mut self,
        session_id: u8,
        message_type: u16,
        payload: &[u8],
    ) -> Result<(), L::Error> {
        self.check_failed()?;
        self.channel.message_in(session_id, message_type, payload)?;
        let mut ack_deadline = None;
        loop {
            self.check_failed()?;
            flush(&mut self.link, &mut self.channel)?;
            if self.channel.message_in_ready() {
                return Ok(());
            }
            let retry = self.channel.sending_retry().unwrap_or(0);
            wait_for_ack::<_, _, B>(
                &mut self.link,
                &mut self.channel,
                &mut ack_deadline,
                retry,
                &self.config,
            )?;
            if !self.channel.message_in_ready() && self.channel.message_out_ready() {
                // Both sides are waiting for an acknowledgement. Pick up the message so that it
                // gets acknowledged, otherwise neither side would make progress.
                let message = self.channel.message_out()?;
                log::debug!(
                    "Received message type {} while sending, queueing it.",
                    message.1
                );
                self.received.push_back(message);
            }
        }
    }

    /// Wait for a message from the device, which may take long if the user is interacting with
    /// the device. If no message arrives within [`Config::response_timeout`], returns
    /// [`Error::Timeout`] and the call can be repeated to continue waiting.
    pub fn read(&mut self) -> Result<AppMsg, L::Error> {
        if let Some(message) = self.received.pop_front() {
            return Ok(message);
        }
        let deadline = Deadline::after(self.config.response_timeout)?;
        loop {
            self.check_failed()?;
            flush(&mut self.link, &mut self.channel)?;
            if self.channel.message_out_ready() {
                break;
            }
            let Some(wait) = deadline.next_wait() else {
                return Err(Error::Timeout);
            };
            receive(&mut self.link, &mut self.channel, wait)?;
        }
        let message = self.channel.message_out()?;
        // Acknowledge the message.
        flush(&mut self.link, &mut self.channel)?;
        Ok(message)
    }
}
