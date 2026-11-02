//! Implements [`trezor_app_sdk::traits::ui`]'s `UiV1` on top of
//! [`crate::wire::ipc_call`]. `ui_call_v1` takes the request exactly as the app
//! built it, serializes it, sends it to Core's UI service and returns the
//! reply. `progress_v1` does the same for the progress service. There is
//! nothing to convert: each SDK type is serialized as it is, the way its remote
//! definition in [`crate::structs`] says.
//!
//! A `TextSource` field travels as its length alone, so Core pulls the text
//! from the app while the person pages: `ui_call_v1` answers Core's chunk
//! requests from the request's own source, and returns only the final decision.
//! A chunk is at most the length Core asks for and always ends on a whole
//! character: the bytes of a character cut off at its end are kept here and
//! sent first in the next chunk, so Core never sees half a character and the
//! source still hands out each range once, in order. A source that cannot
//! produce a range answers with the chunk-failed id instead, and Core stops the
//! layout.
//!
//! This runs on the app's task but is part of the firmware, so anything an
//! app would otherwise carry in its own binary belongs here or in core.

use rkyv::api::high::{HighDeserializer, HighValidator};
use rkyv::bytecheck::CheckBytes;
use rkyv::rancor::Failure;
use rkyv::with::With;
use rkyv::{Archive, Deserialize};
use trezor_app_sdk::traits::ui::{
    ProgressV1, SourceRef, TrezorUiEnumV1, TrezorUiResultV1, UiV1, WireField,
};
use trezor_app_sdk::traits::util::{ServiceResult, TIMEOUT_MAX};

use crate::structs::{
    ArchivedUiResult, PROGRESS_MSG, ProgressDef, UI_MSG_CHUNK, UI_MSG_CHUNK_FAILED,
    UI_MSG_DECISION, UiChunkRequest, UiRequestDef,
};
use crate::wire::{CallError, CoreIpcService, call_failed, ipc_call, to_bytes};

/// Reads one of core's UI messages.
fn decode<T: Archive>(data: &[u8], what: &str) -> Result<T, CallError>
where
    T::Archived:
        for<'a> CheckBytes<HighValidator<'a, Failure>> + Deserialize<T, HighDeserializer<Failure>>,
{
    rkyv::from_bytes::<T, Failure>(data).map_err(|_| call_failed(what))
}

/// The source of the `TextSource` field at flat index `index`, if there is one.
///
/// The index counts the review's own fields first, then each extra's fields in
/// order — every field counts, whatever its kind, and only a `TextSource` field
/// has text to give.
fn text_source<'a>(request: &TrezorUiEnumV1<'a>, index: u16) -> Option<SourceRef<'a>> {
    let TrezorUiEnumV1::Review(review) = request else {
        return None;
    };
    let extras = review.extras.as_slice().iter();
    review
        .fields
        .as_slice()
        .iter()
        .chain(extras.flat_map(|extra| extra.fields().as_slice()))
        .nth(index as usize)
        .and_then(|field| match field {
            WireField::TextSource { source, .. } => Some(*source),
            _ => None,
        })
}

/// Where a request's text source stands between Core's chunk requests: the
/// field being read, where the next chunk must start, and the bytes of a
/// character the last chunk cut off, which the source has already handed out.
#[derive(Default)]
struct Stream {
    field: Option<u16>,
    offset: u32,
    leftover: [u8; 3],
    leftover_len: usize,
}

impl Stream {
    /// Fills `chunk` for `asked` and returns how much of it to send: up to the
    /// last whole character. `None` when the source failed. A request that is
    /// not the next one in order is Core's mistake, and fails the call.
    fn next(
        &mut self,
        asked: UiChunkRequest,
        source: SourceRef<'_>,
        chunk: &mut alloc::vec::Vec<u8>,
    ) -> Result<Option<usize>, CallError> {
        if self.field != Some(asked.field) {
            *self = Self {
                field: Some(asked.field),
                ..Self::default()
            };
        }
        let len = asked.len as usize;
        let kept = self.leftover_len;
        if asked.offset != self.offset || len < kept {
            return Err(call_failed("UI chunk request out of order"));
        }
        chunk.resize(len, 0);
        chunk[..kept].copy_from_slice(&self.leftover[..kept]);
        if len > kept && !source.read(asked.offset + kept as u32, &mut chunk[kept..]) {
            return Ok(None);
        }
        let whole = whole_chars(chunk);
        self.leftover_len = len - whole;
        self.leftover[..self.leftover_len].copy_from_slice(&chunk[whole..]);
        self.offset = asked.offset + whole as u32;
        Ok(Some(whole))
    }
}

/// How many of `bytes` to keep so that they do not end inside a UTF-8
/// character: all of them, or all but the 1 to 3 bytes of a character that
/// starts near the end and does not finish. Anything that is not UTF-8 is left
/// whole, for Core to refuse.
fn whole_chars(bytes: &[u8]) -> usize {
    let len = bytes.len();
    for back in 1..=len.min(4) {
        let byte = bytes[len - back];
        // A continuation byte is `10xx_xxxx`; any other byte starts a character.
        if byte & 0xC0 == 0x80 {
            continue;
        }
        let width = match byte {
            0x00..=0x7F => 1,
            0xF0.. => 4,
            0xE0.. => 3,
            _ => 2,
        };
        return if back < width { len - back } else { len };
    }
    len
}

/// Reads core's decision on a request.
fn decision(data: &[u8]) -> Result<TrezorUiResultV1, CallError> {
    rkyv::access::<ArchivedUiResult, Failure>(data)
        .map(ArchivedUiResult::get)
        .map_err(|_| call_failed("failed to decode UI response"))
}

/// Serializes `request`, sends it to Core's UI service and waits for the
/// request's final answer, answering Core's chunk requests on the way.
fn ui_request(request: TrezorUiEnumV1) -> Result<TrezorUiResultV1, CallError> {
    let bytes = to_bytes(With::<_, UiRequestDef>::cast(&request))
        .map_err(|_| call_failed("failed to serialize UI request"))?;
    let ui = CoreIpcService::Ui.into();
    let (mut id, mut data) = ipc_call(ui, UI_MSG_DECISION, &bytes, TIMEOUT_MAX)?;
    let mut chunk = alloc::vec::Vec::new();
    let mut stream = Stream::default();
    loop {
        match id {
            UI_MSG_DECISION => return decision(&data),
            UI_MSG_CHUNK => {
                let asked: UiChunkRequest = decode(&data, "failed to decode UI chunk request")?;
                let source = text_source(&request, asked.field)
                    .ok_or_else(|| call_failed("UI chunk request names no text source"))?;
                // The source runs inside this call: an `ipc_call` from it would
                // be a second call in flight, and Core stops the app for it.
                // A source that cannot produce the range answers with the
                // chunk-failed id; core stops the layout, and its next message
                // is the cancel.
                let (reply, payload): (u16, &[u8]) = match stream.next(asked, source, &mut chunk)? {
                    Some(whole) => (UI_MSG_CHUNK, &chunk[..whole]),
                    None => (UI_MSG_CHUNK_FAILED, &[]),
                };
                (id, data) = ipc_call(ui, reply, payload, TIMEOUT_MAX)?;
            }
            _ => return Err(call_failed("unexpected UI message")),
        }
    }
}

/// Sends one progress state to Core's progress service.
fn progress_request(progress: &ProgressV1) -> Result<(), CallError> {
    let bytes = to_bytes(With::<_, ProgressDef>::cast(progress))
        .map_err(|_| call_failed("failed to serialize progress request"))?;
    ipc_call(
        CoreIpcService::Progress.into(),
        PROGRESS_MSG,
        &bytes,
        TIMEOUT_MAX,
    )?;
    Ok(())
}

pub struct TrezorUiV1Impl;

impl UiV1 for TrezorUiV1Impl {
    extern "C" fn ui_call_v1<'a>(
        &self,
        request: TrezorUiEnumV1<'a>,
    ) -> ServiceResult<TrezorUiResultV1> {
        ui_request(request).into()
    }

    extern "C" fn progress_v1<'a>(&self, progress: ProgressV1<'a>) -> ServiceResult<()> {
        progress_request(&progress).into()
    }
}
