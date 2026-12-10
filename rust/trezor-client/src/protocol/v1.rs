//! Encoding and decoding of messages using the original binary protocol ("codec v1").
//!
//! A message is sent as a sequence of reports of [`REPORT_LEN`] bytes. The first report starts
//! with `?##`, the message type (big-endian `u16`) and the length of the payload (big-endian
//! `u32`), followed by the beginning of the payload. Each continuation report starts with `?`,
//! followed by the next part of the payload. The last report is padded with zeros.
//!
//! This module does no I/O, so it can be used with any transport: the caller sends the reports
//! produced by [`encode`] and passes the received reports to a [`Decoder`]. Message types are
//! raw numbers, see [`crate::protos::MessageType`] for the values used by Trezor devices.
//!
//! ```
//! use trezor_client::protocol::v1::{encode, Decoder};
//!
//! let reports = encode(17, b"hello")?; // Ping
//! let mut decoder = Decoder::new();
//! let mut message = None;
//! for report in &reports {
//!     message = decoder.decode(report)?;
//! }
//! assert_eq!(message, Some((17, b"hello".to_vec())));
//! # Ok::<(), trezor_client::protocol::v1::CodecError>(())
//! ```

/// Length of a report sent to the device.
pub const REPORT_LEN: usize = 64;

/// Maximum length of the payload of a received message. A longer message is rejected when its
/// first report is received. Messages sent by Trezor devices are much shorter.
pub const MAX_PAYLOAD_LEN: usize = 64 * 1024;

/// Start of the first report of a message.
const MAGIC: &[u8; 3] = b"?##";

/// Start of a continuation report.
const CONTINUATION_MAGIC: u8 = b'?';

/// Length of the header of the first report: magic, message type and payload length.
const HEADER_LEN: usize = MAGIC.len() + 2 + 4;

/// Error encoding or decoding a message.
#[derive(Clone, Debug, PartialEq, Eq, thiserror::Error)]
pub enum CodecError {
    /// A received report does not start with the expected magic bytes.
    #[error("invalid report header")]
    InvalidHeader,
    /// The first received report of a message is too short to contain the header.
    #[error("report of {0} bytes is too short")]
    ShortReport(usize),
    /// The payload of a message is longer than allowed.
    #[error("payload of {len} bytes exceeds the limit of {max} bytes")]
    PayloadTooLarge { len: usize, max: usize },
}

/// Encode a message into reports of [`REPORT_LEN`] bytes, to be sent in order.
///
/// Fails if the payload is too long for its length to be encoded.
pub fn encode(message_type: u16, payload: &[u8]) -> Result<Vec<[u8; REPORT_LEN]>, CodecError> {
    let len = u32::try_from(payload.len())
        .map_err(|_| CodecError::PayloadTooLarge { len: payload.len(), max: u32::MAX as usize })?;
    let (start, rest) = payload.split_at(payload.len().min(REPORT_LEN - HEADER_LEN));

    let mut first = [0; REPORT_LEN];
    first[..MAGIC.len()].copy_from_slice(MAGIC);
    first[3..5].copy_from_slice(&message_type.to_be_bytes());
    first[5..HEADER_LEN].copy_from_slice(&len.to_be_bytes());
    first[HEADER_LEN..HEADER_LEN + start.len()].copy_from_slice(start);

    let mut reports = vec![first];
    for part in rest.chunks(REPORT_LEN - 1) {
        let mut report = [0; REPORT_LEN];
        report[0] = CONTINUATION_MAGIC;
        report[1..1 + part.len()].copy_from_slice(part);
        reports.push(report);
    }
    Ok(reports)
}

/// Incremental decoder of messages received as reports.
#[derive(Debug, Default)]
pub struct Decoder {
    partial: Option<PartialMessage>,
}

#[derive(Debug)]
struct PartialMessage {
    message_type: u16,
    len: usize,
    payload: Vec<u8>,
}

impl Decoder {
    /// Create a decoder of messages whose payload is at most [`MAX_PAYLOAD_LEN`] bytes long.
    pub fn new() -> Self {
        Self::default()
    }

    /// Process a received report. Returns the message type and the payload once the last report
    /// of a message is processed, `None` while more reports are needed.
    ///
    /// Reports may be longer than [`REPORT_LEN`], bytes after the end of the payload are ignored.
    /// After an error, the partially received message is discarded and the next report is
    /// expected to start a new message.
    pub fn decode(&mut self, report: &[u8]) -> Result<Option<(u16, Vec<u8>)>, CodecError> {
        let result = self.decode_report(report);
        if result.is_err() {
            self.reset();
        }
        result
    }

    /// Discard the partially received message, if any.
    pub fn reset(&mut self) {
        self.partial = None;
    }

    fn decode_report(&mut self, report: &[u8]) -> Result<Option<(u16, Vec<u8>)>, CodecError> {
        let (partial, data) = match self.partial.take() {
            None => {
                if !report.starts_with(MAGIC) {
                    return Err(CodecError::InvalidHeader);
                }
                if report.len() < HEADER_LEN {
                    return Err(CodecError::ShortReport(report.len()));
                }
                let message_type = u16::from_be_bytes([report[3], report[4]]);
                let len = u32::from_be_bytes([report[5], report[6], report[7], report[8]]);
                let len = usize::try_from(len).unwrap_or(usize::MAX);
                if len > MAX_PAYLOAD_LEN {
                    return Err(CodecError::PayloadTooLarge { len, max: MAX_PAYLOAD_LEN });
                }
                let partial = PartialMessage { message_type, len, payload: Vec::new() };
                (partial, &report[HEADER_LEN..])
            }
            Some(partial) => {
                if report.first() != Some(&CONTINUATION_MAGIC) {
                    return Err(CodecError::InvalidHeader);
                }
                (partial, &report[1..])
            }
        };
        let mut partial = partial;
        let missing = partial.len - partial.payload.len();
        partial.payload.extend_from_slice(&data[..data.len().min(missing)]);
        if partial.payload.len() < partial.len {
            self.partial = Some(partial);
            return Ok(None);
        }
        Ok(Some((partial.message_type, partial.payload)))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn decode_all(decoder: &mut Decoder, reports: &[[u8; REPORT_LEN]]) -> Option<(u16, Vec<u8>)> {
        let (last, rest) = reports.split_last().unwrap();
        for report in rest {
            assert_eq!(decoder.decode(report).unwrap(), None);
        }
        decoder.decode(last).unwrap()
    }

    #[test]
    fn test_roundtrip() {
        for len in [0usize, 1, 55, 56, 118, 119, 1000] {
            let payload: Vec<u8> = (0..len).map(|i| i as u8).collect();
            let reports = encode(0x1234, &payload).unwrap();
            assert_eq!(reports.len(), 1 + len.saturating_sub(55).div_ceil(63));
            let mut decoder = Decoder::new();
            assert_eq!(decode_all(&mut decoder, &reports), Some((0x1234, payload)));
        }
    }

    #[test]
    fn test_encode() {
        let reports = encode(17, b"hi").unwrap();
        let mut expected = [0; REPORT_LEN];
        expected[..11].copy_from_slice(b"?##\x00\x11\x00\x00\x00\x02hi");
        assert_eq!(reports, vec![expected]);
    }

    #[test]
    fn test_decode_errors() {
        let mut decoder = Decoder::new();
        let reports = encode(1, &vec![7; MAX_PAYLOAD_LEN + 1]).unwrap();
        assert_eq!(
            decoder.decode(&reports[0]),
            Err(CodecError::PayloadTooLarge { len: MAX_PAYLOAD_LEN + 1, max: MAX_PAYLOAD_LEN })
        );
        // A continuation report without a message in progress.
        assert_eq!(decoder.decode(&reports[1]), Err(CodecError::InvalidHeader));
        assert_eq!(decoder.decode(b"?##\x00"), Err(CodecError::ShortReport(4)));

        // An invalid report discards the message in progress, the next message is decoded.
        let reports = encode(2, &[7; 80]).unwrap();
        assert_eq!(decoder.decode(&reports[0]), Ok(None));
        assert_eq!(decoder.decode(&[0; REPORT_LEN]), Err(CodecError::InvalidHeader));
        assert_eq!(decode_all(&mut decoder, &reports), Some((2, vec![7; 80])));
    }

    #[test]
    fn test_decode_long_reports() {
        // E.g. a transport with larger packets, padding after the payload is ignored.
        let mut report = b"?##\x00\x05\x00\x00\x00\x03abc".to_vec();
        report.resize(200, 0xff);
        assert_eq!(Decoder::new().decode(&report), Ok(Some((5, b"abc".to_vec()))));
    }
}
