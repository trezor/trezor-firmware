//! Implements [`trezor_app_sdk::traits::ui`]'s `UiV1` on top of
//! [`crate::wire::ipc_call`]. `ui_call_v1` converts the app's request into its
//! [`crate::structs`] IPC form, serializes it, sends it to Core's UI service
//! and converts the reply back. `progress_v1` does the same for the progress
//! service.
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
use rkyv::util::AlignedVec;
use rkyv::{Archive, Deserialize};
use trezor_app_sdk::structs::{OptStrSlice, StrSlice as AbiStr};
use trezor_app_sdk::traits::ui::{
    Answer as AbiAnswer, ProgressV1, SourceRef, TrezorUiEnumV1, TrezorUiResultV1, UiV1,
    VerifyRequest as AbiVerify, WireField as AbiField,
};
use trezor_app_sdk::traits::util::{ServiceResult, TIMEOUT_MAX};

use crate::structs::{
    Answer, DoneRequest, PROGRESS_MSG, Progress, ReviewRequest, Slice, StrSlice, TrezorUiEnum,
    TrezorUiResult, UI_MSG_CHUNK, UI_MSG_CHUNK_FAILED, UI_MSG_DECISION, UiChunkRequest,
    VerifyRequest, WireExtra, WireField,
};
use crate::wire::{CallError, CoreIpcService, call_failed, ipc_call, to_bytes};

fn str(s: AbiStr<'_>) -> StrSlice<'_> {
    s.as_str().into()
}

fn opt_str(s: OptStrSlice<'_>) -> Option<StrSlice<'_>> {
    s.as_str().map(Into::into)
}

fn answer(answer: AbiAnswer) -> Answer {
    match answer {
        AbiAnswer::Confirm => Answer::Confirm,
        AbiAnswer::Strong => Answer::Strong,
        AbiAnswer::Danger => Answer::Danger,
        AbiAnswer::Details => Answer::Details,
    }
}

/// The IPC form of an app's fact; a `TextSource` keeps only its length.
fn field<'a>(field: &AbiField<'a>) -> Result<WireField<'a>, CallError> {
    Ok(match *field {
        AbiField::Text { label, value, .. } => WireField::Text {
            label: str(label),
            value: str(value),
        },
        AbiField::Amount {
            label,
            value,
            ticker,
            ..
        } => WireField::Amount {
            label: str(label),
            value: str(value),
            ticker: str(ticker),
        },
        AbiField::Address { label, value, .. } => WireField::Address {
            label: str(label),
            value: str(value),
        },
        AbiField::TextSource { label, len, .. } => WireField::TextSource {
            label: str(label),
            len,
        },
        AbiField::Note { text, .. } => WireField::Note { text: str(text) },
        AbiField::Warning { text, .. } => WireField::Warning { text: str(text) },
        AbiField::Reserved { .. } => return Err(call_failed("unknown UI field kind")),
    })
}

fn fields<'a>(fields: &[AbiField<'a>]) -> Result<alloc::vec::Vec<WireField<'a>>, CallError> {
    fields.iter().map(field).collect()
}

fn verify<'a>(request: &AbiVerify<'a>) -> VerifyRequest<'a> {
    VerifyRequest {
        step: str(request.step),
        value: str(request.value),
        account: opt_str(request.account),
        path: opt_str(request.path),
    }
}

/// Converts `request` into its IPC form and serializes it.
fn serialize(request: &TrezorUiEnumV1<'_>) -> Result<AlignedVec, CallError> {
    let bytes = match request {
        TrezorUiEnumV1::Review(review) => {
            let own = fields(review.fields.as_slice())?;
            let extras = review.extras.as_slice();
            let extra_fields = extras
                .iter()
                .map(|extra| fields(extra.fields().as_slice()))
                .collect::<Result<alloc::vec::Vec<_>, _>>()?;
            let extras: alloc::vec::Vec<_> = extras
                .iter()
                .zip(&extra_fields)
                .map(|(extra, fields)| WireExtra {
                    label: str(extra.label()),
                    fields: Slice::new(fields),
                })
                .collect();
            to_bytes(&TrezorUiEnum::Review(ReviewRequest {
                step: str(review.step),
                title: str(review.title),
                fields: Slice::new(&own),
                extras: Slice::new(&extras),
                answer: answer(review.answer),
            }))
        }
        TrezorUiEnumV1::VerifyAddress(request) => {
            to_bytes(&TrezorUiEnum::VerifyAddress(verify(request)))
        }
        TrezorUiEnumV1::VerifyPubkey(request) => {
            to_bytes(&TrezorUiEnum::VerifyPubkey(verify(request)))
        }
        TrezorUiEnumV1::Done(done) => to_bytes(&TrezorUiEnum::Done(DoneRequest {
            step: str(done.step),
            text: str(done.text),
        })),
        TrezorUiEnumV1::Reserved(_) => return Err(call_failed("unknown UI request")),
    };
    bytes.map_err(|_| call_failed("failed to serialize UI request"))
}

fn decision(result: TrezorUiResult) -> TrezorUiResultV1 {
    match result {
        TrezorUiResult::Confirmed => TrezorUiResultV1::Confirmed,
        TrezorUiResult::Cancelled => TrezorUiResultV1::Cancelled,
        TrezorUiResult::ShowDetails => TrezorUiResultV1::ShowDetails,
    }
}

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
            AbiField::TextSource { source, .. } => Some(*source),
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

/// Serializes `request`, sends it to Core's UI service and waits for the
/// request's final answer, answering Core's chunk requests on the way.
fn ui_request(request: TrezorUiEnumV1) -> Result<TrezorUiResultV1, CallError> {
    let bytes = serialize(&request)?;
    let ui = CoreIpcService::Ui.into();
    let (mut id, mut data) = ipc_call(ui, UI_MSG_DECISION, &bytes, TIMEOUT_MAX)?;
    let mut chunk = alloc::vec::Vec::new();
    let mut stream = Stream::default();
    loop {
        match id {
            UI_MSG_DECISION => {
                return decode(&data, "failed to decode UI response").map(decision);
            }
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
    let progress = Progress {
        label: str(progress.label),
        done: progress.done,
        total: progress.total,
    };
    let bytes =
        to_bytes(&progress).map_err(|_| call_failed("failed to serialize progress request"))?;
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

#[cfg(test)]
mod tests_wire_fixtures;

#[cfg(test)]
mod tests {
    use trezor_app_sdk::modui::{Extra, Field, TextSource};
    use trezor_app_sdk::traits::ui::{DoneRequest as AbiDone, ReviewRequest as AbiReview};

    use super::*;
    use crate::structs::{ArchivedTrezorUiEnum, ArchivedWireField};

    /// A source that is never read: only its length crosses.
    pub(super) struct Unread;

    impl TextSource for Unread {
        fn read(&self, _offset: u32, _buf: &mut [u8]) -> trezor_app_sdk::Result<()> {
            Ok(())
        }
    }

    fn review<'a>(
        fields: &'a [AbiField<'a>],
        extras: &'a [trezor_app_sdk::traits::ui::WireExtra<'a>],
    ) -> TrezorUiEnumV1<'a> {
        TrezorUiEnumV1::Review(AbiReview {
            step: "send".into(),
            title: "Send".into(),
            fields: fields.into(),
            extras: extras.into(),
            answer: AbiAnswer::Strong,
        })
    }

    #[test]
    fn a_review_crosses_as_core_reads_it() {
        let source = Unread;
        let fields = [
            Field::text("Resource", "Energy"),
            Field::text_source("Message", 1025, &source),
        ];
        let more = [Field::amount("Fee", "0.1", "TRX")];
        let extras = [Extra::new("Fee details", &more)];
        let bytes = serialize(&review(&fields, &extras)).ok().unwrap();

        let archived = rkyv::access::<ArchivedTrezorUiEnum, Failure>(&bytes).unwrap();
        let ArchivedTrezorUiEnum::Review(review) = archived else {
            panic!("not a review");
        };
        assert_eq!(review.title.as_ref(), "Send");
        assert!(matches!(
            review.answer,
            crate::structs::ArchivedAnswer::Strong
        ));
        let [text, streamed] = review.fields.as_ref() else {
            panic!("not two fields");
        };
        assert!(
            matches!(text, ArchivedWireField::Text { label, value } if label.as_ref() == "Resource" && value.as_ref() == "Energy")
        );
        assert!(
            matches!(streamed, ArchivedWireField::TextSource { label, len } if label.as_ref() == "Message" && *len == 1025)
        );
        let [extra] = review.extras.as_ref() else {
            panic!("not one extra");
        };
        assert_eq!(extra.label.as_ref(), "Fee details");
        assert!(matches!(
            extra.fields.as_ref(),
            [ArchivedWireField::Amount { ticker, .. }] if ticker.as_ref() == "TRX"
        ));
    }

    #[test]
    fn the_request_does_not_grow_with_the_text() {
        fn size(len: u32) -> usize {
            let source = Unread;
            let fields = [Field::text_source("a", len, &source)];
            serialize(&review(&fields, &[])).ok().unwrap().len()
        }

        assert_eq!(size(4), size(1024));
        assert!(size(1024) < 128);
    }

    #[test]
    fn a_done_crosses_as_core_reads_it() {
        let done = TrezorUiEnumV1::Done(AbiDone {
            step: "done".into(),
            text: "Signed".into(),
        });
        let bytes = serialize(&done).ok().unwrap();
        let archived = rkyv::access::<ArchivedTrezorUiEnum, Failure>(&bytes).unwrap();
        assert!(
            matches!(archived, ArchivedTrezorUiEnum::Done(done) if done.text.as_ref() == "Signed")
        );
    }

    #[test]
    fn a_reserved_request_does_not_cross() {
        assert!(serialize(&TrezorUiEnumV1::Reserved([0; 16])).is_err());
    }
}
