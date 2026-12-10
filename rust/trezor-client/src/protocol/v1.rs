//! The original binary protocol ("codec v1").

use super::{ProtoMessage, REPLEN};
use crate::{
    protos::MessageType,
    transport::{error::Error, BoxedLink},
};
use byteorder::{BigEndian, ByteOrder};
use protobuf::Enum;
use std::{cmp, time::Duration};
use tracing::warn;

/// How long to wait for a response using protocol v1, the device may be waiting for the user.
/// Afterwards, the call fails with [`Error::DeviceReadTimeout`]. One hour, as with the Trezor Host
/// Protocol.
const RESPONSE_TIMEOUT: Duration = Duration::from_secs(60 * 60);

/// The original binary protocol ("codec v1").
pub(crate) struct ProtocolV1 {
    link: BoxedLink,
}

impl ProtocolV1 {
    pub(crate) fn new(link: BoxedLink) -> Self {
        Self { link }
    }

    pub(crate) fn write(&mut self, message: ProtoMessage) -> Result<(), Error> {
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

    pub(crate) fn read(&mut self) -> Result<ProtoMessage, Error> {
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
