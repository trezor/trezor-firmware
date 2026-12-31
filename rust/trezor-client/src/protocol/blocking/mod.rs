//! Blocking protocols over a [`Link`], used by the client: detecting the protocol the device
//! uses, and sending and receiving messages using it.

use super::{v1, ProtoMessage};
use crate::{
    protos::{failure::FailureType, Failure, MessageType},
    transport::{error::Error, BoxedLink, Link},
    Config,
};
use protobuf::{Enum, Message};
use std::time::{Duration, Instant};
use thp::ThpProtocol;
use tracing::{debug, warn};

pub(crate) mod thp;

/// Protocol used to communicate with a device.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ProtocolVersion {
    /// The original unencrypted protocol ("codec v1").
    V1,
    /// [Trezor Host Protocol](crate::thp), used by Trezor Safe 7 and newer models.
    Thp,
}

/// How long to wait for the device to respond to the protocol probe.
const PROBE_TIMEOUT: Duration = Duration::from_secs(3);

/// Packets are stale if they arrive within this time from each other before the probe.
const STALE_PACKET_TIMEOUT: Duration = Duration::from_millis(100);

/// Maximum number of stale packets to discard, in case the device keeps sending. Twice the number
/// of reports of the longest message accepted using protocol v1.
const MAX_STALE_PACKETS: usize = 2 * v1::MAX_PAYLOAD_LEN / (v1::REPORT_LEN - 1);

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
/// Sends a codec v1 `Cancel` message, to which devices reply with a failure: devices using THP
/// with `Failure(InvalidProtocol)`, other devices use codec v1. If there is no response within the
/// timeout, returns [`Error::DeviceReadTimeout`].
fn probe_thp<L: Link + ?Sized>(link: &mut L) -> Result<bool, Error> {
    discard_stale_packets(link)?;
    for report in v1::encode(MessageType::MessageType_Cancel as u16, &[])? {
        link.write_chunk(report.to_vec())?;
    }

    let deadline = Instant::now() + PROBE_TIMEOUT;
    let mut decoder = v1::Decoder::new();
    // Whether the device sent a codec v1 message other than a failure.
    let mut other_message = false;
    loop {
        let remaining = deadline.saturating_duration_since(Instant::now());
        let report = if remaining.is_zero() { None } else { link.read_chunk(remaining)? };
        let Some(report) = report else {
            if other_message {
                debug!("Protocol probe: no failure received, device uses protocol v1.");
                return Ok(false);
            }
            warn!("No response to protocol probe.");
            return Err(Error::DeviceReadTimeout);
        };
        // All reports of the response are consumed, so that they are not mistaken for the
        // response to the next request.
        let (message_type, payload) = match decoder.decode(&report) {
            Ok(Some(message)) => message,
            Ok(None) => continue,
            Err(_) => {
                // E.g. stale THP packets retransmitted by the device.
                debug!("Ignoring unexpected packet during protocol probe.");
                continue;
            }
        };
        if message_type != MessageType::MessageType_Failure as u16 {
            // E.g. a late response to a request of a previous connection.
            debug!("Ignoring message type {message_type} during protocol probe.");
            other_message = true;
            continue;
        }
        let is_thp = Failure::parse_from_bytes(&payload)
            .is_ok_and(|f| f.code() == FailureType::Failure_InvalidProtocol);
        debug!("Protocol probe: device uses {}.", if is_thp { "THP" } else { "protocol v1" });
        return Ok(is_thp);
    }
}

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
        Self::V1(ProtocolV1 { link, resync: false })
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
/// Afterwards, the call fails with [`Error::DeviceReadTimeout`] and a late response is discarded
/// before the next request. One hour, as with the Trezor Host Protocol.
const RESPONSE_TIMEOUT: Duration = Duration::from_secs(60 * 60);

/// The original binary protocol ("codec v1") over a [`Link`], see [`v1`].
pub(crate) struct ProtocolV1 {
    link: BoxedLink,
    /// A message could not be decoded or the response timed out. Its remaining reports are
    /// discarded before the next request, so that they are not mistaken for the response.
    resync: bool,
}

impl ProtocolV1 {
    fn write(&mut self, message: ProtoMessage) -> Result<(), Error> {
        if self.resync {
            discard_stale_packets(&mut *self.link)?;
            self.resync = false;
        }
        for report in v1::encode(message.message_type() as u16, message.payload())? {
            self.link.write_chunk(report.to_vec())?;
        }
        Ok(())
    }

    fn read(&mut self) -> Result<ProtoMessage, Error> {
        let mut decoder = v1::Decoder::new();
        loop {
            let Some(report) = self.link.read_chunk(RESPONSE_TIMEOUT)? else {
                self.resync = true;
                return Err(Error::DeviceReadTimeout);
            };
            let message = decoder.decode(&report).inspect_err(|_| self.resync = true)?;
            if let Some((message_type, payload)) = message {
                let message_type = MessageType::from_i32(message_type.into())
                    .ok_or(Error::InvalidMessageType(message_type.into()))?;
                return Ok(ProtoMessage(message_type, payload));
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::VecDeque;

    /// Link that returns `stale` packets right away and `responses` after the first write. An
    /// empty packet is read as a timeout.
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
            Ok(self.incoming.pop_front().filter(|chunk| !chunk.is_empty()))
        }
    }

    /// Codec v1 packet with a `Failure` message.
    fn failure(code: FailureType) -> Vec<u8> {
        let mut failure = Failure::new();
        failure.set_code(code);
        let data = failure.write_to_bytes().unwrap();
        let mut reports = v1::encode(MessageType::MessageType_Failure as u16, &data).unwrap();
        reports.next().unwrap().to_vec()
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
        assert!(!probe(vec![thp.clone()], vec![v1]).unwrap());
        // A late response to a request of a previous connection, after the stale packets.
        let mut late = v1::encode(MessageType::MessageType_ButtonRequest as u16, &[]).unwrap();
        let late = late.next().unwrap().to_vec();
        assert!(probe(vec![], vec![late.clone(), thp]).unwrap());
        // Only a device using protocol v1 sends such a message.
        assert!(!probe(vec![], vec![late]).unwrap());
        // No response.
        assert!(matches!(probe(vec![], vec![]), Err(Error::DeviceReadTimeout)));
    }

    #[test]
    fn test_read_resync() {
        // Its continuation reports look like the start of a message.
        let too_long = vec![b'#'; v1::MAX_PAYLOAD_LEN + 1];
        let too_long = v1::encode(MessageType::MessageType_Success as u16, &too_long).unwrap();
        let incoming = too_long.map(|report| report.to_vec()).collect();
        let response = failure(FailureType::Failure_ActionCancelled);
        let link = MockLink { incoming, responses: vec![response] };
        let mut protocol = ProtocolV1 { link: Box::new(link), resync: false };
        assert!(matches!(protocol.read(), Err(Error::Codec(_))));
        // The rest of the message that is too long is discarded before the next request.
        let cancel = ProtoMessage(MessageType::MessageType_Cancel, vec![]);
        protocol.write(cancel).unwrap();
        assert_eq!(protocol.read().unwrap().message_type(), MessageType::MessageType_Failure);
    }

    #[test]
    fn test_read_timeout_resync() {
        let late = v1::encode(MessageType::MessageType_Success as u16, &[b'#'; 100]).unwrap();
        let late: Vec<_> = late.map(|report| report.to_vec()).collect();
        assert_eq!(late.len(), 2);
        let timeout = vec![];
        // The response arrives after the timeout, or only its first report arrives before it.
        for incoming in [
            vec![timeout.clone(), late[0].clone(), late[1].clone()],
            vec![late[0].clone(), timeout.clone(), late[1].clone()],
        ] {
            let response = failure(FailureType::Failure_ActionCancelled);
            let link = MockLink { incoming: incoming.into(), responses: vec![response] };
            let mut protocol = ProtocolV1 { link: Box::new(link), resync: false };
            assert!(matches!(protocol.read(), Err(Error::DeviceReadTimeout)));
            // The late response is discarded before the next request.
            let cancel = ProtoMessage(MessageType::MessageType_Cancel, vec![]);
            protocol.write(cancel).unwrap();
            assert_eq!(protocol.read().unwrap().message_type(), MessageType::MessageType_Failure);
        }
    }
}
