//! Prints the requests that core's decoder test reads, as the firmware
//! serializes them: `core/tests/test_trezormodui.py` keeps them as hex.
//!
//! The wire is firmware-internal (this crate writes it on the app's task, core
//! reads it), so the bytes are not pinned here; regenerate them when a wire
//! type in `crate::structs` changes:
//!
//! ```sh
//! cd core/embed && SCM_REVISION=x cargo test -p api --features test -- --ignored --nocapture tests_wire_fixtures
//! ```

use std::string::String;
use std::vec::Vec;
use std::{format, println};

use rkyv::Serialize;
use rkyv::api::high::HighSerializer;
use rkyv::rancor::Failure;
use rkyv::ser::allocator::ArenaHandle;
use rkyv::util::AlignedVec;
use trezor_app_sdk::modui::{Extra, Field};
use trezor_app_sdk::structs::OptStrSlice;
use trezor_app_sdk::traits::ui::{
    Answer as AbiAnswer, DoneRequest as AbiDone, ReviewRequest as AbiReview,
    VerifyRequest as AbiVerify,
};

use super::tests::Unread;
use super::*;
use crate::structs::{ArchivedTrezorUiEnum, ArchivedWireField};

fn print_bytes(name: &str, bytes: &[u8]) {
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

fn print<T>(name: &str, value: &T)
where
    T: for<'a> Serialize<HighSerializer<AlignedVec, ArenaHandle<'a>, Failure>>,
{
    print_bytes(name, &to_bytes(value).unwrap());
}

/// `bytes` with the variant tag at `offset` set to one no variant has.
fn unknown_tag(mut bytes: AlignedVec, offset: usize) -> AlignedVec {
    bytes[offset] = 0xff;
    bytes
}

#[test]
#[ignore = "prints the fixtures of core's decoder test"]
fn print_decoder_fixtures() {
    let source = Unread;
    let fields = [
        Field::text("Resource", "Energy"),
        Field::amount("Amount", "1.5", "TRX"),
        Field::address("To", "TR7NHqje"),
        Field::text_source("Message", 1025, &source),
        Field::note("Check it"),
        Field::warning("Unknown"),
    ];
    let more = [Field::text("Fee", "0.1")];
    let extras = [Extra::new("Fee details", &more)];
    let review = TrezorUiEnumV1::Review(AbiReview {
        step: "send".into(),
        title: "Send".into(),
        fields: fields.as_slice().into(),
        extras: extras.as_slice().into(),
        answer: AbiAnswer::Strong,
    });
    print_bytes("REVIEW", &serialize(&review).ok().unwrap());

    // a review whose one fact is of a kind core doesn't know
    let note = [Field::note("Check it")];
    let review = TrezorUiEnumV1::Review(AbiReview {
        step: "send".into(),
        title: "Send".into(),
        fields: note.as_slice().into(),
        extras: [].as_slice().into(),
        answer: AbiAnswer::Confirm,
    });
    let bytes = serialize(&review).ok().unwrap();
    let ArchivedTrezorUiEnum::Review(archived) =
        rkyv::access::<ArchivedTrezorUiEnum, Failure>(&bytes).unwrap()
    else {
        panic!("not a review");
    };
    let field: *const ArchivedWireField = &archived.fields.as_ref()[0];
    let offset = field as usize - bytes.as_ptr() as usize;
    print_bytes("REVIEW_UNKNOWN_FIELD", &unknown_tag(bytes, offset));

    print_bytes(
        "VERIFY_ADDRESS",
        &serialize(&TrezorUiEnumV1::VerifyAddress(AbiVerify {
            step: "address".into(),
            value: "TR7NHqje".into(),
            account: Some("Account 1").into(),
            path: Some("m/44h/195h/0h").into(),
        }))
        .ok()
        .unwrap(),
    );
    print_bytes(
        "VERIFY_PUBKEY",
        &serialize(&TrezorUiEnumV1::VerifyPubkey(AbiVerify {
            step: "pubkey".into(),
            value: "xpub6abc".into(),
            account: OptStrSlice::NONE,
            path: OptStrSlice::NONE,
        }))
        .ok()
        .unwrap(),
    );
    let done = serialize(&TrezorUiEnumV1::Done(AbiDone {
        step: "done".into(),
        text: "Signed".into(),
    }))
    .ok()
    .unwrap();
    print_bytes("DONE", &done);

    // a request of a kind core doesn't know: the root, and so its tag, is last
    let root = done.len() - core::mem::size_of::<ArchivedTrezorUiEnum>();
    print_bytes("UNKNOWN_REQUEST", &unknown_tag(done, root));

    print(
        "PROGRESS",
        &Progress {
            label: "Signing".into(),
            done: 3,
            total: 8,
        },
    );

    print("RESULT_CONFIRMED", &TrezorUiResult::Confirmed);
    print("RESULT_CANCELLED", &TrezorUiResult::Cancelled);
    print("RESULT_SHOW_DETAILS", &TrezorUiResult::ShowDetails);
    print(
        "CHUNK_REQUEST",
        &UiChunkRequest {
            field: 3,
            offset: 767,
            len: 768,
        },
    );
}
