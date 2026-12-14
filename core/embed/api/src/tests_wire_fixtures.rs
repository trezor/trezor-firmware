//! The wire of the UI and progress messages, as this crate serializes the SDK's
//! request types.
//!
//! `print_decoder_fixtures` prints the requests that core's decoder test reads:
//! `core/tests/test_trezormodui.py` keeps them as hex. The wire is
//! firmware-internal (this crate writes it on the app's task, core reads it),
//! so the bytes are not pinned here; regenerate them when a wire type in
//! `structs` changes:
//!
//! ```sh
//! cd core/embed
//! SCM_REVISION=$(git rev-parse HEAD) cargo test --package api --features test \
//!     -- --ignored --nocapture print_decoder_fixtures
//! ```

use std::string::String;
use std::vec::Vec;
use std::{format, println};

use rkyv::Serialize;
use rkyv::api::high::HighSerializer;
use rkyv::rancor::Failure;
use rkyv::ser::allocator::ArenaHandle;
use rkyv::util::AlignedVec;
use rkyv::with::With;
use stabby::slice::Slice;
use stabby::str::Str;
use trezor_app_sdk::Result;
use trezor_app_sdk::traits::ui::{
    Answer, DoneRequest, ProgressV1, ReviewRequest, TrezorUiEnumV1, TrezorUiResultV1, VerifyRequest,
};
use trezor_app_sdk::ui::{Extra, Field, TextSource};

use crate::structs::{ArchivedUiRequest, ProgressDef, UiChunkRequest, UiRequestDef, UiResultDef};

/// A source that is never read: only its length crosses.
struct Unread;

impl TextSource for Unread {
    fn read(&self, _offset: u32, _buf: &mut [u8]) -> Result<()> {
        Ok(())
    }
}

fn to_bytes<T>(value: &T) -> AlignedVec
where
    T: for<'a> Serialize<HighSerializer<AlignedVec, ArenaHandle<'a>, Failure>>,
{
    rkyv::to_bytes::<Failure>(value).unwrap()
}

fn request(request: &TrezorUiEnumV1<'_>) -> AlignedVec {
    to_bytes(With::<_, UiRequestDef>::cast(request))
}

fn print(name: &str, bytes: &[u8]) {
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
fn a_request_does_not_grow_with_its_text() {
    fn size(len: u32) -> usize {
        let source = Unread;
        let fields = [Field::text_source("a", len, &source)];
        request(&TrezorUiEnumV1::Review(ReviewRequest {
            step: "s".into(),
            title: "t".into(),
            fields: Slice::new(&fields),
            extras: Slice::new(&[]),
            answer: Answer::Confirm,
        }))
        .len()
    }

    assert_eq!(size(4), size(1024));
    assert!(size(1024) < 128);
}

#[test]
fn a_verify_request_keeps_its_account_and_path() {
    let bytes = request(&TrezorUiEnumV1::VerifyAddress(VerifyRequest {
        step: "address".into(),
        value: "TR7NHqje".into(),
        account: Some(Str::new("Account 1")).into(),
        path: stabby::option::Option::None(),
    }));
    let archived = rkyv::access::<ArchivedUiRequest, Failure>(&bytes).unwrap();
    let ArchivedUiRequest::VerifyAddress(verify) = archived else {
        panic!("not a VerifyAddress");
    };
    assert_eq!(verify.account.as_ref().map(|s| &**s), Some("Account 1"));
    assert!(verify.path.is_none());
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
    print(
        "REVIEW",
        &request(&TrezorUiEnumV1::Review(ReviewRequest {
            step: "send".into(),
            title: "Send".into(),
            fields: Slice::new(&fields),
            extras: Slice::new(&extras),
            answer: Answer::Strong,
        })),
    );

    let reserved = [Field::RESERVED];
    print(
        "REVIEW_RESERVED_FIELD",
        &request(&TrezorUiEnumV1::Review(ReviewRequest {
            step: "send".into(),
            title: "Send".into(),
            fields: Slice::new(&reserved),
            extras: Slice::new(&[]),
            answer: Answer::Confirm,
        })),
    );

    print(
        "VERIFY_ADDRESS",
        &request(&TrezorUiEnumV1::VerifyAddress(VerifyRequest {
            step: "address".into(),
            value: "TR7NHqje".into(),
            account: Some(Str::new("Account 1")).into(),
            path: Some(Str::new("m/44h/195h/0h")).into(),
        })),
    );
    print(
        "VERIFY_PUBKEY",
        &request(&TrezorUiEnumV1::VerifyPubkey(VerifyRequest {
            step: "pubkey".into(),
            value: "xpub6abc".into(),
            account: stabby::option::Option::None(),
            path: stabby::option::Option::None(),
        })),
    );
    print(
        "DONE",
        &request(&TrezorUiEnumV1::Done(DoneRequest {
            step: "done".into(),
            text: "Signed".into(),
        })),
    );
    print(
        "RESERVED_REQUEST",
        &request(&TrezorUiEnumV1::Reserved([0; 16])),
    );

    let progress = ProgressV1 {
        label: "Signing".into(),
        done: 3,
        total: 8,
    };
    print(
        "PROGRESS",
        &to_bytes(With::<_, ProgressDef>::cast(&progress)),
    );

    for (name, result) in [
        ("RESULT_CONFIRMED", TrezorUiResultV1::Confirmed),
        ("RESULT_CANCELLED", TrezorUiResultV1::Cancelled),
        ("RESULT_SHOW_DETAILS", TrezorUiResultV1::ShowDetails),
    ] {
        print(name, &to_bytes(With::<_, UiResultDef>::cast(&result)));
    }
    print(
        "CHUNK_REQUEST",
        &to_bytes(&UiChunkRequest {
            field: 3,
            offset: 767,
            len: 768,
        }),
    );
}
