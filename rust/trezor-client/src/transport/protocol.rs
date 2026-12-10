use super::{error::Error, thp::ThpProtocol, ProtoMessage, ProtocolVersion};
use crate::{
    protos::{failure::FailureType, Failure, MessageType},
    Config,
};
use byteorder::{BigEndian, ByteOrder};
use protobuf::{Enum, Message};
use std::{
    cmp,
    time::{Duration, Instant},
};
use tracing::{debug, warn};

/// A link represents a serial connection to send and receive byte chunks from and to a device.
///
/// Implement it to communicate with devices over a medium not supported by this crate, see
/// [`crate::client::trezor_with_link`].
pub trait Link: Send + Sync {
    fn write_chunk(&mut self, chunk: Vec<u8>) -> Result<(), Error>;

    /// Read a chunk, waiting at most `timeout`. Returns `Ok(None)` if the timeout expired.
    fn read_chunk(&mut self, timeout: Duration) -> Result<Option<Vec<u8>>, Error>;
}

pub(crate) type BoxedLink = Box<dyn Link>;

/// How long to wait for the device to respond to the protocol probe.
const PROBE_TIMEOUT: Duration = Duration::from_secs(3);

/// Packets are stale if they arrive within this time from each other before the probe.
const STALE_PACKET_TIMEOUT: Duration = Duration::from_millis(100);

/// Maximum number of stale packets to discard, in case the device keeps sending.
const MAX_STALE_PACKETS: usize = 500;

/// Discard packets the device sent before we connected, e.g. the response to a request of a
/// previous connection, so that they are not mistaken for the response to the probe.
fn discard_stale_packets<L: Link + ?Sized>(link: &mut L) -> Result<(), Error> {
    for _ in 0..MAX_STALE_PACKETS {
        match link.read_chunk(STALE_PACKET_TIMEOUT)? {
            Some(chunk) => debug!("Discarding stale packet {}.", hex::encode(chunk)),
            None => return Ok(()),
        }
    }
    warn!("The device keeps sending packets, probing anyway.");
    Ok(())
}

/// Detect whether the device communicates using the Trezor Host Protocol.
///
/// Sends a codec v1 `Cancel` message. Devices using THP reply with
/// `Failure(InvalidProtocol)`, any other response means codec v1. If there is no response
/// within the timeout, returns [`Error::DeviceReadTimeout`].
pub(crate) fn probe_thp<L: Link + ?Sized>(link: &mut L) -> Result<bool, Error> {
    discard_stale_packets(link)?;
    let mut chunk = vec![0; REPLEN];
    chunk[..3].copy_from_slice(b"?##");
    BigEndian::write_u16(&mut chunk[3..5], MessageType::MessageType_Cancel as u16);
    // Zero payload length is already in place.
    link.write_chunk(chunk)?;

    let deadline = Instant::now() + PROBE_TIMEOUT;
    let read = |link: &mut L| -> Result<Option<Vec<u8>>, Error> {
        let remaining = deadline.saturating_duration_since(Instant::now());
        if remaining.is_zero() {
            return Ok(None);
        }
        link.read_chunk(remaining)
    };
    loop {
        let Some(chunk) = read(link)? else {
            warn!("No response to protocol probe.");
            return Err(Error::DeviceReadTimeout);
        };
        if chunk.len() < 9 || &chunk[..3] != b"?##" {
            // E.g. stale THP packets retransmitted by the device.
            debug!("Ignoring unexpected packet during protocol probe.");
            continue;
        }
        let message_type = BigEndian::read_u16(&chunk[3..5]);
        let length = BigEndian::read_u32(&chunk[5..9]) as usize;
        let mut data: Vec<u8> = chunk[9..].into();
        // Consume all continuation packets so that they are not mistaken for the response to
        // the next request.
        while data.len() < length {
            match read(link)? {
                Some(chunk) if chunk.first() == Some(&b'?') => data.extend(&chunk[1..]),
                _ => break,
            }
        }
        data.truncate(length);

        let is_thp = message_type == MessageType::MessageType_Failure as u16 &&
            Failure::parse_from_bytes(&data)
                .is_ok_and(|f| f.code() == FailureType::Failure_InvalidProtocol);
        debug!("Protocol probe: device uses {}.", if is_thp { "THP" } else { "protocol v1" });
        return Ok(is_thp);
    }
}

/// The length of the chunks sent.
const REPLEN: usize = 64;

/// Protocol used to communicate with a device over a [`Link`].
pub(crate) enum Protocol {
    V1(ProtocolV1),
    // Boxed, the channel state is much larger than the link.
    Thp(Box<ThpProtocol>),
}

impl Protocol {
    /// Detect the protocol the device uses by probing it, which aborts any operation in progress
    /// on a device using protocol v1. With the Trezor Host Protocol, a channel is established,
    /// see [`ThpProtocol::connect`].
    pub(crate) fn connect(mut link: BoxedLink, config: &Config) -> Result<Self, Error> {
        if probe_thp(&mut *link)? {
            Ok(Self::Thp(Box::new(ThpProtocol::connect(link, config)?)))
        } else {
            Ok(Self::v1(link))
        }
    }

    /// Use protocol v1 without probing, e.g. for the DebugLink.
    pub(crate) fn v1(link: BoxedLink) -> Self {
        Self::V1(ProtocolV1 { link })
    }

    pub(crate) fn version(&self) -> ProtocolVersion {
        match self {
            Self::V1(_) => ProtocolVersion::V1,
            Self::Thp(_) => ProtocolVersion::Thp,
        }
    }

    /// Send a message. With the Trezor Host Protocol, it is sent within the current session.
    pub(crate) fn write(&mut self, message: ProtoMessage) -> Result<(), Error> {
        match self {
            Self::V1(protocol) => protocol.write(message),
            Self::Thp(protocol) => protocol.write(message),
        }
    }

    /// Wait for a message from the device.
    pub(crate) fn read(&mut self) -> Result<ProtoMessage, Error> {
        match self {
            Self::V1(protocol) => protocol.read(),
            Self::Thp(protocol) => protocol.read(),
        }
    }

    pub(crate) fn as_thp(&self) -> Option<&ThpProtocol> {
        match self {
            Self::Thp(protocol) => Some(protocol.as_ref()),
            Self::V1(_) => None,
        }
    }

    pub(crate) fn as_thp_mut(&mut self) -> Option<&mut ThpProtocol> {
        match self {
            Self::Thp(protocol) => Some(protocol.as_mut()),
            Self::V1(_) => None,
        }
    }
}

/// How long to wait for a response using protocol v1, the device may be waiting for the user.
/// Afterwards, the call fails with [`Error::DeviceReadTimeout`]. One hour, as with the Trezor Host
/// Protocol.
const RESPONSE_TIMEOUT: Duration = Duration::from_secs(60 * 60);

/// The original binary protocol ("codec v1").
pub(crate) struct ProtocolV1 {
    link: BoxedLink,
}

impl ProtocolV1 {
    fn write(&mut self, message: ProtoMessage) -> Result<(), Error> {
        // First generate the total payload, then write it to the transport in chunks.
        let mut data = vec![0; 8];
        data[0] = 0x23;
        data[1] = 0x23;
        BigEndian::write_u16(&mut data[2..4], message.message_type() as u16);
        BigEndian::write_u32(&mut data[4..8], message.payload().len() as u32);
        data.extend(message.into_payload());

        let mut cur: usize = 0;
        while cur < data.len() {
            let mut chunk = vec![0x3f];
            let end = cmp::min(cur + (REPLEN - 1), data.len());
            chunk.extend(&data[cur..end]);
            cur = end;
            debug_assert!(chunk.len() <= REPLEN);
            chunk.resize(REPLEN, 0);

            self.link.write_chunk(chunk)?;
        }

        Ok(())
    }

    fn read(&mut self) -> Result<ProtoMessage, Error> {
        let chunk = self.link.read_chunk(RESPONSE_TIMEOUT)?.ok_or(Error::DeviceReadTimeout)?;
        if chunk[0] != 0x3f || chunk[1] != 0x23 || chunk[2] != 0x23 {
            warn!(
                "bad magic in v1 read: {:x}{:x}{:x} instead of 0x3f2323",
                chunk[0], chunk[1], chunk[2]
            );
            return Err(Error::DeviceBadMagic);
        }
        let message_type_id = BigEndian::read_u16(&chunk[3..5]) as u32;
        let message_type = MessageType::from_i32(message_type_id as i32)
            .ok_or(Error::InvalidMessageType(message_type_id))?;
        let data_length = BigEndian::read_u32(&chunk[5..9]) as usize;
        let mut data: Vec<u8> = chunk[9..].into();

        while data.len() < data_length {
            let chunk = self.link.read_chunk(RESPONSE_TIMEOUT)?.ok_or(Error::DeviceReadTimeout)?;
            if chunk[0] != 0x3f {
                warn!("bad magic in v1 read: {:x} instead of 0x3f", chunk[0]);
                return Err(Error::DeviceBadMagic);
            }

            data.extend(&chunk[1..]);
        }

        Ok(ProtoMessage(message_type, data[0..data_length].into()))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::VecDeque;

    /// Link that returns `stale` packets right away and `responses` after the first write.
    struct MockLink {
        incoming: VecDeque<Vec<u8>>,
        responses: Vec<Vec<u8>>,
    }

    impl Link for MockLink {
        fn write_chunk(&mut self, _chunk: Vec<u8>) -> Result<(), Error> {
            self.incoming.extend(self.responses.drain(..));
            Ok(())
        }

        fn read_chunk(&mut self, _timeout: Duration) -> Result<Option<Vec<u8>>, Error> {
            Ok(self.incoming.pop_front())
        }
    }

    /// Codec v1 packet with a `Failure` message.
    fn failure(code: FailureType) -> Vec<u8> {
        let mut failure = Failure::new();
        failure.set_code(code);
        let data = failure.write_to_bytes().unwrap();
        let mut chunk = vec![0; REPLEN];
        chunk[..3].copy_from_slice(b"?##");
        BigEndian::write_u16(&mut chunk[3..5], MessageType::MessageType_Failure as u16);
        BigEndian::write_u32(&mut chunk[5..9], data.len() as u32);
        chunk[9..9 + data.len()].copy_from_slice(&data);
        chunk
    }

    fn probe(stale: Vec<Vec<u8>>, responses: Vec<Vec<u8>>) -> Result<bool, Error> {
        probe_thp(&mut MockLink { incoming: stale.into(), responses })
    }

    #[test]
    fn test_probe() {
        let thp = failure(FailureType::Failure_InvalidProtocol);
        let v1 = failure(FailureType::Failure_ActionCancelled);
        assert!(probe(vec![], vec![thp.clone()]).unwrap());
        assert!(!probe(vec![], vec![v1.clone()]).unwrap());
        // A stale response is not mistaken for the response to the probe.
        assert!(probe(vec![v1.clone()], vec![thp.clone()]).unwrap());
        assert!(!probe(vec![thp], vec![v1]).unwrap());
        // No response.
        assert!(matches!(probe(vec![], vec![]), Err(Error::DeviceReadTimeout)));
    }
}
