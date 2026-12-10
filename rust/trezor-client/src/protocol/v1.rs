//! Encoding and decoding of messages using the original binary protocol ("codec v1").
//!
//! A message is sent in reports of [`REPORT_LEN`] bytes. The initial report starts with `?##`,
//! the message type (big-endian `u16`) and the length of the payload (big-endian `u32`),
//! continuation reports start with `?`. The rest of the reports carries the payload, the last
//! report is padded with zeros.
//!
//! This module does no I/O, so it can be used with any transport: the caller sends the reports
//! produced by [`encode`] and passes the received reports to a [`Decoder`].
//!
//! ```
//! use trezor_client::protocol::v1::{encode, Decoder};
//!
//! let mut decoder = Decoder::new();
//! let mut message = None;
//! for report in encode(17, b"hello")? { // Ping
//!     message = decoder.decode(&report)?;
//! }
//! assert_eq!(message, Some((17, b"hello".to_vec())));
//! # Ok::<(), trezor_client::protocol::v1::CodecError>(())
//! ```
//!
//! Applications that pass whole messages between their protocol logic and their transport can
//! use *frames*: the message type, the length of the payload and the payload, i.e. what the
//! reports carry after `?##` and `?`. They can build frames using [`frame_header`], split them
//! into reports using [`encode_frame`], assemble the received frames in their own buffers using
//! [`decode_into`] and parse them using [`parse_frame`], without copying the payload:
//!
//! ```
//! use trezor_client::protocol::v1::{decode_into, encode_frame, frame_header, parse_frame};
//!
//! let mut frame = frame_header(17, 5)?.to_vec();
//! frame.extend_from_slice(b"hello");
//!
//! let mut received = Vec::new();
//! for report in encode_frame(&frame)? {
//!     if decode_into(&report, &mut received)? {
//!         break;
//!     }
//! }
//! assert_eq!(parse_frame(&received)?, (17, &b"hello"[..]));
//! # Ok::<(), trezor_client::protocol::v1::CodecError>(())
//! ```

use std::iter::FusedIterator;

/// Length of a report sent to the device.
pub const REPORT_LEN: usize = 64;

/// Length of the header of a frame: the message type and the length of the payload.
pub const FRAME_HEADER_LEN: usize = 6;

/// Maximum length of the payload of a received message. A longer message is rejected when its
/// first report is received. Messages sent by Trezor devices are much shorter.
pub const MAX_PAYLOAD_LEN: usize = 64 * 1024;

/// Start of the initial report of a message, followed by the header of the frame.
const INIT_MAGIC: [u8; 3] = *b"?##";

/// Length of the header of the initial report of a message.
const INIT_HEADER_LEN: usize = INIT_MAGIC.len() + FRAME_HEADER_LEN;

/// Start of a continuation report.
const CONT_MAGIC: u8 = b'?';

/// Error encoding or decoding a message.
#[derive(Clone, Debug, PartialEq, Eq, thiserror::Error)]
pub enum CodecError {
    /// A report does not start with the expected magic bytes, or a frame is shorter than its
    /// header.
    #[error("invalid report or frame header")]
    InvalidHeader,
    /// The initial report of a message is too short to contain its header.
    #[error("report of {0} bytes is too short")]
    ShortReport(usize),
    /// The length of a frame does not match the length of the payload in its header.
    #[error("frame of {len} bytes, expected {expected} bytes")]
    InvalidFrameLength { len: usize, expected: usize },
    /// The payload of a message is longer than allowed.
    #[error("payload of {len} bytes exceeds the limit of {max} bytes")]
    PayloadTooLarge { len: usize, max: usize },
    /// Memory for a received frame of `len` bytes could not be allocated.
    #[error("cannot allocate {len} bytes for a frame")]
    OutOfMemory { len: usize },
}

/// Header of the frame of a message, to be followed by the payload of `payload_len` bytes.
///
/// Fails if the payload is too long for its length to be encoded.
pub fn frame_header(
    message_type: u16,
    payload_len: usize,
) -> Result<[u8; FRAME_HEADER_LEN], CodecError> {
    let len = u32::try_from(payload_len)
        .map_err(|_| CodecError::PayloadTooLarge { len: payload_len, max: u32::MAX as usize })?;
    let mut header = [0; FRAME_HEADER_LEN];
    header[..2].copy_from_slice(&message_type.to_be_bytes());
    header[2..].copy_from_slice(&len.to_be_bytes());
    Ok(header)
}

/// Message type and payload length from the header of a frame.
fn parse_header(header: &[u8; FRAME_HEADER_LEN]) -> (u16, usize) {
    let [t0, t1, l0, l1, l2, l3] = *header;
    let len = u32::from_be_bytes([l0, l1, l2, l3]);
    (u16::from_be_bytes([t0, t1]), usize::try_from(len).unwrap_or(usize::MAX))
}

/// Parse a frame into the message type and the payload.
///
/// Fails if the frame is shorter than its header, or if its length does not match the length of
/// the payload in the header.
pub fn parse_frame(frame: &[u8]) -> Result<(u16, &[u8]), CodecError> {
    let (header, payload) = frame.split_first_chunk().ok_or(CodecError::InvalidHeader)?;
    let (message_type, len) = parse_header(header);
    if payload.len() != len {
        let expected = FRAME_HEADER_LEN.saturating_add(len);
        return Err(CodecError::InvalidFrameLength { len: frame.len(), expected });
    }
    Ok((message_type, payload))
}

/// Encode a message into reports of [`REPORT_LEN`] bytes, to be sent in order.
///
/// Fails if the payload is too long for its length to be encoded.
pub fn encode(message_type: u16, payload: &[u8]) -> Result<Reports<'_>, CodecError> {
    Ok(Reports { header: Some(frame_header(message_type, payload.len())?), payload })
}

/// Split a frame into reports of [`REPORT_LEN`] bytes, to be sent in order.
///
/// Fails if the frame is invalid, see [`parse_frame`].
pub fn encode_frame(frame: &[u8]) -> Result<Reports<'_>, CodecError> {
    let (message_type, payload) = parse_frame(frame)?;
    encode(message_type, payload)
}

/// Reports of a message, see [`encode`].
#[derive(Clone, Debug)]
pub struct Reports<'a> {
    /// The header of the frame, until the initial report is produced.
    header: Option<[u8; FRAME_HEADER_LEN]>,
    /// The part of the payload not yet in a report.
    payload: &'a [u8],
}

impl Iterator for Reports<'_> {
    type Item = [u8; REPORT_LEN];

    fn next(&mut self) -> Option<Self::Item> {
        let mut report = [0; REPORT_LEN];
        let start = if let Some(header) = self.header.take() {
            report[..INIT_MAGIC.len()].copy_from_slice(&INIT_MAGIC);
            report[INIT_MAGIC.len()..INIT_HEADER_LEN].copy_from_slice(&header);
            INIT_HEADER_LEN
        } else if self.payload.is_empty() {
            return None;
        } else {
            report[0] = CONT_MAGIC;
            1
        };
        let (part, rest) = self.payload.split_at(self.payload.len().min(REPORT_LEN - start));
        report[start..start + part.len()].copy_from_slice(part);
        self.payload = rest;
        Some(report)
    }

    fn size_hint(&self) -> (usize, Option<usize>) {
        let (initial, rest) = match self.header {
            Some(_) => (1, self.payload.len().saturating_sub(REPORT_LEN - INIT_HEADER_LEN)),
            None => (0, self.payload.len()),
        };
        let reports = initial + rest.div_ceil(REPORT_LEN - 1);
        (reports, Some(reports))
    }
}

impl ExactSizeIterator for Reports<'_> {}

impl FusedIterator for Reports<'_> {}

/// Append the part of a frame in a received report to `frame`. Returns `true` once the frame is
/// complete, see [`parse_frame`].
///
/// Pass an empty `frame` with the initial report of a message. The memory for the whole frame is
/// reserved then, so that the failure to allocate it is reported as
/// [`CodecError::OutOfMemory`] instead of aborting the program.
///
/// Fails if the report does not start or continue the frame, if the payload is longer than
/// [`MAX_PAYLOAD_LEN`], or if the memory cannot be allocated. `frame` is left unchanged then,
/// clear it to receive the next message. Reports may be longer than [`REPORT_LEN`], bytes after
/// the end of the frame are ignored.
pub fn decode_into(report: &[u8], frame: &mut Vec<u8>) -> Result<bool, CodecError> {
    let (data, header) = if frame.is_empty() {
        // The initial report contains the whole header of the frame.
        let data = report.strip_prefix(&INIT_MAGIC).ok_or(CodecError::InvalidHeader)?;
        (data, data)
    } else {
        let data = report.strip_prefix(&[CONT_MAGIC]).ok_or(CodecError::InvalidHeader)?;
        (data, frame.as_slice())
    };
    let header = header.first_chunk().ok_or(CodecError::ShortReport(report.len()))?;
    let (_, len) = parse_header(header);
    if len > MAX_PAYLOAD_LEN {
        return Err(CodecError::PayloadTooLarge { len, max: MAX_PAYLOAD_LEN });
    }
    let frame_len = FRAME_HEADER_LEN + len;
    let missing = frame_len.saturating_sub(frame.len());
    // A no-op after the first report.
    frame.try_reserve_exact(missing).map_err(|_| CodecError::OutOfMemory { len: frame_len })?;
    frame.extend_from_slice(&data[..data.len().min(missing)]);
    Ok(frame.len() >= frame_len)
}

/// Incremental decoder of messages received as reports, see also [`decode_into`].
#[derive(Debug, Default)]
pub struct Decoder {
    frame: Vec<u8>,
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
        match decode_into(report, &mut self.frame) {
            Ok(false) => Ok(None),
            Ok(true) => {
                let mut payload = std::mem::take(&mut self.frame);
                let (message_type, _) = parse_frame(&payload)?;
                payload.drain(..FRAME_HEADER_LEN);
                Ok(Some((message_type, payload)))
            }
            Err(err) => {
                self.reset();
                Err(err)
            }
        }
    }

    /// Discard the partially received message, if any.
    pub fn reset(&mut self) {
        self.frame.clear();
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
            let count = 1 + len.saturating_sub(55).div_ceil(63);
            assert_eq!(reports.len(), count);
            let reports: Vec<_> = reports.collect();
            assert_eq!(reports.len(), count);
            let mut decoder = Decoder::new();
            assert_eq!(decode_all(&mut decoder, &reports), Some((0x1234, payload.clone())));

            // The same using frames.
            let mut frame = frame_header(0x1234, len).unwrap().to_vec();
            frame.extend_from_slice(&payload);
            assert!(encode_frame(&frame).unwrap().eq(reports.iter().copied()));
            let mut received = Vec::new();
            for (i, report) in reports.iter().enumerate() {
                assert_eq!(decode_into(report, &mut received), Ok(i == count - 1));
                // The whole frame is allocated when the first report is received.
                assert!(received.capacity() >= frame.len());
            }
            assert_eq!(received, frame);
            assert_eq!(parse_frame(&received), Ok((0x1234, &payload[..])));
        }

        // A continuation report may start with `?##`.
        let reports: Vec<_> = encode(17, &[b'#'; 60]).unwrap().collect();
        assert_eq!(reports[1][..3], *b"?##");
        let mut decoder = Decoder::new();
        assert_eq!(decode_all(&mut decoder, &reports), Some((17, vec![b'#'; 60])));
    }

    #[test]
    fn test_encode() {
        let reports: Vec<_> = encode(17, b"hi").unwrap().collect();
        let mut expected = [0; REPORT_LEN];
        expected[..11].copy_from_slice(b"?##\x00\x11\x00\x00\x00\x02hi");
        assert_eq!(reports, vec![expected]);

        // The initial report carries 55 bytes of the payload, continuation reports 63 bytes.
        let payload: Vec<u8> = (0..60).collect();
        let reports: Vec<_> = encode(17, &payload).unwrap().collect();
        assert_eq!(reports.len(), 2);
        assert_eq!(reports[0][..9], *b"?##\x00\x11\x00\x00\x00\x3c");
        assert_eq!(reports[0][9..], payload[..55]);
        assert_eq!(reports[1][0], b'?');
        assert_eq!(reports[1][1..6], payload[55..]);
        assert!(reports[1][6..].iter().all(|&b| b == 0));
    }

    #[test]
    fn test_frames() {
        assert_eq!(frame_header(17, 2), Ok(*b"\x00\x11\x00\x00\x00\x02"));
        assert_eq!(parse_frame(b"\x00\x11\x00\x00\x00\x02hi"), Ok((17, &b"hi"[..])));
        assert_eq!(parse_frame(b"\x00\x11\x00\x00\x00\x00"), Ok((17, &b""[..])));
        assert_eq!(parse_frame(b"\x00\x11\x00"), Err(CodecError::InvalidHeader));
        let invalid_length = |len, expected| Err(CodecError::InvalidFrameLength { len, expected });
        assert_eq!(parse_frame(b"\x00\x11\x00\x00\x00\x02h"), invalid_length(7, 8));
        assert_eq!(parse_frame(b"\x00\x11\x00\x00\x00\x02hi!"), invalid_length(9, 8));
        assert_eq!(encode_frame(b"\x00\x11\x00\x00\x00\x03hi").err(), invalid_length(8, 9).err());
    }

    #[test]
    fn test_decode_errors() {
        let mut decoder = Decoder::new();
        let reports: Vec<_> = encode(1, &vec![7; MAX_PAYLOAD_LEN + 1]).unwrap().collect();
        assert_eq!(
            decoder.decode(&reports[0]),
            Err(CodecError::PayloadTooLarge { len: MAX_PAYLOAD_LEN + 1, max: MAX_PAYLOAD_LEN })
        );
        // A continuation report without a message in progress.
        assert_eq!(decoder.decode(&reports[1]), Err(CodecError::InvalidHeader));
        assert_eq!(decoder.decode(b"?##\x00"), Err(CodecError::ShortReport(4)));

        // An invalid report discards the message in progress, the next message is decoded.
        let reports: Vec<_> = encode(2, &[7; 80]).unwrap().collect();
        assert_eq!(decoder.decode(&reports[0]), Ok(None));
        assert_eq!(decoder.decode(&[0; REPORT_LEN]), Err(CodecError::InvalidHeader));
        assert_eq!(decode_all(&mut decoder, &reports), Some((2, vec![7; 80])));

        // A frame is left unchanged by an invalid report.
        let mut frame = Vec::new();
        assert_eq!(decode_into(&reports[0], &mut frame), Ok(false));
        let partial = frame.clone();
        assert_eq!(decode_into(&[0; REPORT_LEN], &mut frame), Err(CodecError::InvalidHeader));
        assert_eq!(frame, partial);
    }

    #[test]
    fn test_decode_long_reports() {
        // E.g. a transport with larger packets, padding after the payload is ignored.
        let mut report = b"?##\x00\x05\x00\x00\x00\x03abc".to_vec();
        report.resize(200, 0xff);
        assert_eq!(Decoder::new().decode(&report), Ok(Some((5, b"abc".to_vec()))));
    }
}
