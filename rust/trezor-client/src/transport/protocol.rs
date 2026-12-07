use crate::{
    protos::{failure::FailureType, Failure, MessageType},
    transport::{error::Error, ProtoMessage},
};
use byteorder::{BigEndian, ByteOrder};
use protobuf::{Enum, Message};
use std::{
    cmp,
    time::{Duration, Instant},
};
use tracing::{debug, warn};

/// A link represents a serial connection to send and receive byte chunks from and to a device.
pub trait Link {
    fn write_chunk(&mut self, chunk: Vec<u8>) -> Result<(), Error>;

    /// Read a chunk, waiting at most `timeout`. Returns `Ok(None)` if the timeout expired.
    fn read_chunk(&mut self, timeout: Duration) -> Result<Option<Vec<u8>>, Error>;
}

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

/// A protocol is used to encode messages in chunks that can be sent to the device and to parse
/// chunks into messages.
pub trait Protocol {
    fn session_begin(&mut self) -> Result<(), Error>;
    fn session_end(&mut self) -> Result<(), Error>;
    fn write(&mut self, message: ProtoMessage) -> Result<(), Error>;
    fn read(&mut self) -> Result<ProtoMessage, Error>;
}

/// The length of the chunks sent.
const REPLEN: usize = 64;

/// V2 of the binary protocol.
/// This version is currently not in use by any device and is subject to change.
#[allow(dead_code)]
pub struct ProtocolV2<L: Link> {
    pub link: L,
    pub session_id: u32,
}

impl<L: Link> Protocol for ProtocolV2<L> {
    fn session_begin(&mut self) -> Result<(), Error> {
        let mut chunk = vec![0; REPLEN];
        chunk[0] = 0x03;
        self.link.write_chunk(chunk)?;
        let resp = self.link.read_chunk(RESPONSE_TIMEOUT)?.ok_or(Error::DeviceReadTimeout)?;
        if resp[0] != 0x03 {
            println!("bad magic in v2 session_begin: {:x} instead of 0x03", resp[0]);
            return Err(Error::DeviceBadMagic);
        }
        self.session_id = BigEndian::read_u32(&resp[1..5]);
        Ok(())
    }

    fn session_end(&mut self) -> Result<(), Error> {
        assert!(self.session_id != 0);
        let mut chunk = vec![0; REPLEN];
        chunk[0] = 0x04;
        BigEndian::write_u32(&mut chunk[1..5], self.session_id);
        self.link.write_chunk(chunk)?;
        let resp = self.link.read_chunk(RESPONSE_TIMEOUT)?.ok_or(Error::DeviceReadTimeout)?;
        if resp[0] != 0x04 {
            println!("bad magic in v2 session_end: {:x} instead of 0x04", resp[0]);
            return Err(Error::DeviceBadMagic);
        }
        self.session_id = 0;
        Ok(())
    }

    fn write(&mut self, message: ProtoMessage) -> Result<(), Error> {
        assert!(self.session_id != 0);

        // First generate the total payload, then write it to the transport in chunks.
        let mut data = vec![0; 8];
        BigEndian::write_u32(&mut data[0..4], message.message_type() as u32);
        BigEndian::write_u32(&mut data[4..8], message.payload().len() as u32);
        data.extend(message.into_payload());

        let mut cur: usize = 0;
        let mut seq: isize = -1;
        while cur < data.len() {
            // Build header.
            let mut chunk = if seq < 0 {
                let mut header = vec![0; 5];
                header[0] = 0x01;
                BigEndian::write_u32(&mut header[1..5], self.session_id);
                header
            } else {
                let mut header = vec![0; 9];
                header[0] = 0x01;
                BigEndian::write_u32(&mut header[1..5], self.session_id);
                BigEndian::write_u32(&mut header[5..9], seq as u32);
                header
            };
            seq += 1;

            // Fill remainder.
            let end = cmp::min(cur + (REPLEN - chunk.len()), data.len());
            chunk.extend(&data[cur..end]);
            cur = end;
            debug_assert!(chunk.len() <= REPLEN);
            chunk.resize(REPLEN, 0);

            self.link.write_chunk(chunk)?;
        }

        Ok(())
    }

    fn read(&mut self) -> Result<ProtoMessage, Error> {
        debug_assert!(self.session_id != 0);

        let chunk = self.link.read_chunk(RESPONSE_TIMEOUT)?.ok_or(Error::DeviceReadTimeout)?;
        if chunk[0] != 0x01 {
            println!("bad magic in v2 read: {:x} instead of 0x01", chunk[0]);
            return Err(Error::DeviceBadMagic);
        }
        if BigEndian::read_u32(&chunk[1..5]) != self.session_id {
            return Err(Error::DeviceBadSessionId);
        }
        let message_type_id = BigEndian::read_u32(&chunk[5..9]);
        let message_type = MessageType::from_i32(message_type_id as i32)
            .ok_or(Error::InvalidMessageType(message_type_id))?;
        let data_length = BigEndian::read_u32(&chunk[9..13]) as usize;

        let mut data: Vec<u8> = chunk[13..].into();
        let mut seq = 0;
        while data.len() < data_length {
            let chunk = self.link.read_chunk(RESPONSE_TIMEOUT)?.ok_or(Error::DeviceReadTimeout)?;
            if chunk[0] != 0x02 {
                println!("bad magic in v2 session_begin: {:x} instead of 0x02", chunk[0]);
                return Err(Error::DeviceBadMagic);
            }
            if BigEndian::read_u32(&chunk[1..5]) != self.session_id {
                return Err(Error::DeviceBadSessionId);
            }
            if BigEndian::read_u32(&chunk[5..9]) != seq as u32 {
                return Err(Error::DeviceUnexpectedSequenceNumber);
            }
            seq += 1;

            data.extend(&chunk[9..]);
        }

        Ok(ProtoMessage(message_type, data[0..data_length].into()))
    }
}

/// How long to wait for a response using protocol v1, the device may be waiting for the user.
/// Afterwards, the call fails with [`Error::DeviceReadTimeout`]. One hour, as with the Trezor Host
/// Protocol.
const RESPONSE_TIMEOUT: Duration = Duration::from_secs(60 * 60);

/// The original binary protocol.
pub struct ProtocolV1<L: Link> {
    pub link: L,
}

impl<L: Link> Protocol for ProtocolV1<L> {
    fn session_begin(&mut self) -> Result<(), Error> {
        Ok(()) // no sessions
    }

    fn session_end(&mut self) -> Result<(), Error> {
        Ok(()) // no sessions
    }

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
            println!(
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
                println!("bad magic in v1 read: {:x} instead of 0x3f", chunk[0]);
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
