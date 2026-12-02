//! Prints the requests that core's decoder test reads, as the firmware
//! serializes them: `core/tests/test_trezormodui.py` keeps them as hex.
//!
//! The wire is firmware-internal (the firmware's half on the app's task writes
//! it, core reads it), so the bytes are not pinned here; regenerate them when
//! a wire type changes:
//!
//! ```sh
//! cargo test --features test --lib traits::ui::tests_wire_fixtures -- --ignored --nocapture
//! ```

use std::string::String;
use std::vec::Vec;
use std::{format, println};

use rkyv::Serialize;
use rkyv::api::high::HighSerializer;
use rkyv::rancor::Failure;
use rkyv::ser::allocator::ArenaHandle;
use rkyv::util::AlignedVec;

use super::{
    Answer, Direction, DoneRequest, ProgressV1, ReviewRequest, SourceRef, TrezorUiEnumV1,
    TrezorUiResultV1, UiChunk, UiChunkRequest, VerifyRequest, WireExtra, WireField,
};
use crate::Result;
use crate::modui::TextSource;
use crate::structs::{OptStrSlice, Slice};

/// A source that is never read: only its length crosses.
struct Unread;

impl TextSource for Unread {
    fn read<'a>(
        &self,
        _offset: usize,
        _max_bytes: usize,
        _direction: Direction,
    ) -> Result<UiChunk<'a>> {
        unreachable!()
    }
}

fn print<T>(name: &str, value: &T)
where
    T: for<'a> Serialize<HighSerializer<AlignedVec, ArenaHandle<'a>, Failure>>,
{
    let bytes = rkyv::to_bytes::<Failure>(value).unwrap();
    let hex: String = bytes.iter().map(|byte| format!("{byte:02x}")).collect();
    let lines: Vec<String> = hex
        .as_bytes()
        .chunks(64)
        .map(|line| format!("    \"{}\"", core::str::from_utf8(line).unwrap()))
        .collect();
    match lines.as_slice() {
        [line] => println!("{name} = bytes.fromhex({})", line.trim_start()),
        lines => println!("{name} = bytes.fromhex(\n{}\n)", lines.join("\n")),
    }
}

#[test]
#[ignore = "prints the fixtures of core's decoder test"]
fn print_decoder_fixtures() {
    let source = Unread;
    let fields = [
        WireField::Text {
            label: "Resource".into(),
            value: "Energy".into(),
        },
        WireField::Amount {
            label: "Amount".into(),
            value: "1.5".into(),
            ticker: "TRX".into(),
        },
        WireField::Address {
            label: "To".into(),
            value: "TR7NHqje".into(),
        },
        WireField::TextSource {
            label: "Message".into(),
            len: 1025,
            source: SourceRef::new((&source).into()),
        },
        WireField::Note {
            text: "Check it".into(),
        },
        WireField::Warning {
            text: "Unknown".into(),
        },
    ];
    let more = [WireField::Text {
        label: "Fee".into(),
        value: "0.1".into(),
    }];
    let extras = [WireExtra {
        label: "Fee details".into(),
        fields: Slice::new(&more),
    }];
    print(
        "REVIEW",
        &TrezorUiEnumV1::Review(ReviewRequest {
            step: "send".into(),
            title: "Send".into(),
            fields: Slice::new(&fields),
            extras: Slice::new(&extras),
            answer: Answer::Strong,
        }),
    );

    let reserved = [WireField::Reserved([0; 8])];
    print(
        "REVIEW_RESERVED_FIELD",
        &TrezorUiEnumV1::Review(ReviewRequest {
            step: "send".into(),
            title: "Send".into(),
            fields: Slice::new(&reserved),
            extras: Slice::new(&[]),
            answer: Answer::Confirm,
        }),
    );

    print(
        "VERIFY_ADDRESS",
        &TrezorUiEnumV1::VerifyAddress(VerifyRequest {
            step: "address".into(),
            value: "TR7NHqje".into(),
            account: Some("Account 1").into(),
            path: Some("m/44h/195h/0h").into(),
        }),
    );
    print(
        "VERIFY_PUBKEY",
        &TrezorUiEnumV1::VerifyPubkey(VerifyRequest {
            step: "pubkey".into(),
            value: "xpub6abc".into(),
            account: OptStrSlice::NONE,
            path: OptStrSlice::NONE,
        }),
    );
    print(
        "DONE",
        &TrezorUiEnumV1::Done(DoneRequest {
            step: "done".into(),
            text: "Signed".into(),
        }),
    );
    print("RESERVED_REQUEST", &TrezorUiEnumV1::Reserved([0; 16]));

    print(
        "PROGRESS",
        &ProgressV1 {
            label: "Signing".into(),
            done: 3,
            total: 8,
        },
    );

    print("RESULT_CONFIRMED", &TrezorUiResultV1::Confirmed);
    print("RESULT_CANCELLED", &TrezorUiResultV1::Cancelled);
    print("RESULT_SHOW_DETAILS", &TrezorUiResultV1::ShowDetails);
    print(
        "CHUNK_REQUEST",
        &UiChunkRequest {
            field: 3,
            offset: 767,
            max_bytes: 768,
            direction: Direction::Forward,
        },
    );
}
