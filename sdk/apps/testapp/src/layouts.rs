//! One handler per modui endpoint: build the parameters from the request, call
//! the endpoint, and hand its answer back.

use core::cell::{Cell, RefCell};
use core::fmt::Write as _;
use core::str;

use trezor_app_sdk::crypto::{self as sdk, HasherExt, HashingAlgorithm};
use trezor_app_sdk::modui::{self, Details, Extra, Field, TextSource};
use trezor_app_sdk::traits::crypto::BoxedHasher;
use trezor_app_sdk::{Error, Result, WireDecode, WireEncode, wire_call};

use crate::ProstCodec;
use crate::alloc_types::{String, Vec};
use crate::proto::messages::MessageType;
use crate::proto::testapp::{self as wire, ui_result::Reply};

// ============================================================================
// Handlers
// ============================================================================

pub fn review(m: wire::Review) -> Result<wire::UiResult> {
    let own_texts = texts(&m.fields)?;
    let fields = fields(&m.fields, &own_texts)?;
    let extra_texts = m
        .extras
        .iter()
        .map(|extra| texts(&extra.fields))
        .collect::<Result<Vec<_>>>()?;
    let extras = Extras::new(&m.extras, &extra_texts)?;
    let offered = extras.as_slice();
    let review = modui::review(&m.step, &m.title, &fields).extras(&offered);
    match m.answer() {
        wire::Answer::Confirm => decided(review.confirm()),
        wire::Answer::Strong => decided(review.confirm_strong()),
        wire::Answer::Danger => decided(review.confirm_danger()),
        wire::Answer::Details => match review.details() {
            Ok(Details::Show) => answer(Reply::ShowDetails),
            Ok(Details::Skip) => answer(Reply::Confirmed),
            Err(e) => decided(Err(e)),
        },
    }
}

pub fn summary(m: wire::Summary) -> Result<wire::UiResult> {
    let account_texts = m.account.as_ref().map(|e| texts(&e.fields)).transpose()?;
    let fee_info_texts = m.fee_info.as_ref().map(|e| texts(&e.fields)).transpose()?;
    let account = m
        .account
        .as_ref()
        .zip(account_texts.as_deref())
        .map(|(e, t)| fields(&e.fields, t))
        .transpose()?;
    let fee_info = m
        .fee_info
        .as_ref()
        .zip(fee_info_texts.as_deref())
        .map(|(e, t)| fields(&e.fields, t))
        .transpose()?;
    let mut summary = modui::summary(&m.step, &m.title);
    if let Some(amount) = &m.amount {
        summary = summary.amount(&amount.label, &amount.value, &amount.ticker);
    }
    if let Some(fee) = &m.fee {
        summary = summary.fee(&fee.label, &fee.value, &fee.ticker);
    }
    if let (Some(extra), Some(fields)) = (&m.account, &account) {
        summary = summary.account(&extra.label, fields);
    }
    if let (Some(extra), Some(fields)) = (&m.fee_info, &fee_info) {
        summary = summary.fee_info(&extra.label, fields);
    }
    decided(summary.confirm_strong())
}

pub fn verify_address(m: wire::VerifyAddress) -> Result<wire::UiResult> {
    decided(modui::verify_address(
        &m.step,
        &m.value,
        m.account.as_deref(),
        m.path.as_deref(),
    ))
}

pub fn verify_pubkey(m: wire::VerifyPubkey) -> Result<wire::UiResult> {
    decided(modui::verify_pubkey(
        &m.step,
        &m.value,
        m.account.as_deref(),
        m.path.as_deref(),
    ))
}

pub fn done(m: wire::Done) -> Result<wire::UiResult> {
    modui::done(&m.step, &m.text);
    answer(Reply::Confirmed)
}

/// Shows text the app generates as core asks for it, hashed on the way out,
/// then a final review of the hash and of how many reads it took.
///
/// `fail_at` makes the k-th read (1-based) fail, so that the host sees the
/// source's own error rather than a cancel.
pub fn stream_data(m: wire::StreamData) -> Result<wire::UiResult> {
    let source = StreamSource {
        reads: Cell::new(0),
        fail_at: m.fail_at,
        hasher: RefCell::new(sdk::get_hasher(HashingAlgorithm::Sha256)),
    };
    decided(show_stream(&m, source))
}

/// Shows the stream, then reports what the app read out of it.
fn show_stream(m: &wire::StreamData, source: StreamSource) -> Result<()> {
    let facts = [Field::text_source("Input data", m.length, &source)];
    modui::review(&m.step, &m.title, &facts).confirm()?;

    let mut reads = String::new();
    let _ = write!(reads, "{}", source.reads.get());
    let digest = source.hasher.into_inner().finalize();
    let mut hash = String::new();
    for byte in digest.as_ref() {
        let _ = write!(hash, "{:02x}", byte);
    }
    let facts = [Field::text("Hash", &hash), Field::text("Reads", &reads)];
    modui::review("summary", "Signed", &facts).confirm_strong()
}

/// Text the app generates while core pulls it, hashed on the way out.
///
/// The byte at offset `i` is a space when `i % 9 == 8` and the letter
/// `b'a' + i % 26` otherwise, so a host can predict every one of them and the
/// words are short enough to wrap without breaking.
struct StreamSource {
    reads: Cell<u32>,
    fail_at: Option<u32>,
    hasher: RefCell<BoxedHasher>,
}

impl TextSource for StreamSource {
    fn read(&self, offset: u32, buf: &mut [u8]) -> Result<()> {
        let read = self.reads.get() + 1;
        self.reads.set(read);
        if self.fail_at == Some(read) {
            return Err(Error::ValueError("the stream failed"));
        }
        for (i, byte) in buf.iter_mut().enumerate() {
            let at = offset as usize + i;
            *byte = if at % 9 == 8 {
                b' '
            } else {
                b'a' + (at % 26) as u8
            };
        }
        self.hasher.borrow_mut().update(buf);
        Ok(())
    }
}

/// Runs a progress for as long as the host keeps it going: each tick asks the
/// host what next, and the progress ends when the host says so. Every change
/// sends the whole bar again; a review in between covers it, and the next
/// [`modui::progress`] call brings it back.
pub fn show_progress(m: wire::ShowProgress) -> Result<wire::UiResult> {
    let mut label = m.label;
    let total = m.total.unwrap_or(0);
    let mut done = 0u32;
    modui::progress(&label, done, total)?;
    loop {
        let tick = ProstCodec::encode(&wire::ProgressTick {});
        let (id, data) = wire_call(MessageType::ProgressTick as u16, &tick)?;
        let data = data.as_ref();
        match (id as i32).try_into() {
            Ok(MessageType::ProgressStep) => {
                let step: wire::ProgressStep = ProstCodec::decode(data)?;
                done = done.saturating_add(step.units());
            }
            Ok(MessageType::ProgressLabel) => {
                let next: wire::ProgressLabel = ProstCodec::decode(data)?;
                label = next.label;
            }
            Ok(MessageType::ProgressReview) => {
                let review: wire::ProgressReview = ProstCodec::decode(data)?;
                modui::review(&review.step, &review.title, &[]).confirm()?;
            }
            Ok(MessageType::ProgressEnd) => {
                let _: wire::ProgressEnd = ProstCodec::decode(data)?;
                // A progress asks nothing; it answers only that it ran.
                return answer(Reply::Confirmed);
            }
            _ => return Err(Error::InvalidMessage),
        }
        modui::progress(&label, done, total)?;
    }
}

// ============================================================================
// Conversions
// ============================================================================

/// A fact's text, which a `TextSource` field hands out as core pulls it.
struct Text<'a>(&'a str);

impl TextSource for Text<'_> {
    fn read(&self, offset: u32, buf: &mut [u8]) -> Result<()> {
        let start = offset as usize;
        let bytes = self.0.as_bytes().get(start..start + buf.len());
        buf.copy_from_slice(bytes.ok_or(Error::InvalidArgument)?);
        Ok(())
    }
}

/// The text of every fact, kept alive while the facts borrow it. Every kind
/// must carry UTF-8; anything else is refused before the layout is called.
fn texts(items: &[wire::Field]) -> Result<Vec<Text<'_>>> {
    items
        .iter()
        .map(|f| {
            Ok(Text(
                str::from_utf8(&f.value).map_err(|_| Error::InvalidArgument)?,
            ))
        })
        .collect()
}

/// One wire fact as a [`Field`]. Every kind but a note and a warning must carry
/// a label.
fn field<'a>(f: &'a wire::Field, text: &'a Text<'a>) -> Result<Field<'a>> {
    Ok(match f.kind() {
        wire::FieldKind::Text => Field::text(label(f)?, text.0),
        wire::FieldKind::Amount => Field::amount(label(f)?, text.0, f.ticker()),
        wire::FieldKind::Address => Field::address(label(f)?, text.0),
        wire::FieldKind::TextSource => {
            let len = u32::try_from(text.0.len()).map_err(|_| Error::InvalidArgument)?;
            Field::text_source(label(f)?, len, text)
        }
        wire::FieldKind::Note => Field::note(text.0),
        wire::FieldKind::Warning => Field::warning(text.0),
    })
}

fn fields<'a>(items: &'a [wire::Field], texts: &'a [Text<'a>]) -> Result<Vec<Field<'a>>> {
    items.iter().zip(texts).map(|(f, t)| field(f, t)).collect()
}

fn label(f: &wire::Field) -> Result<&str> {
    f.label.as_deref().ok_or(Error::InvalidArgument)
}

/// The extras of one review, kept alive while the review borrows them.
struct Extras<'a> {
    labels: Vec<&'a str>,
    fields: Vec<Vec<Field<'a>>>,
}

impl<'a> Extras<'a> {
    fn new(items: &'a [wire::Extra], texts: &'a [Vec<Text<'a>>]) -> Result<Self> {
        Ok(Self {
            labels: items.iter().map(|item| item.label.as_str()).collect(),
            fields: items
                .iter()
                .zip(texts)
                .map(|(item, texts)| fields(&item.fields, texts))
                .collect::<Result<_>>()?,
        })
    }

    /// One [`Extra`] per menu entry, borrowing the facts kept in `self`.
    fn as_slice(&self) -> Vec<Extra<'_>> {
        self.labels
            .iter()
            .zip(&self.fields)
            .map(|(&label, facts)| Extra::new(label, facts))
            .collect()
    }
}

/// An endpoint's answer, as the host receives it. A cancel is a reply on this
/// wire; any other error, such as a request the layout refuses, stays an
/// error and reaches the host as a `Failure`.
pub(crate) fn decided(outcome: Result<()>) -> Result<wire::UiResult> {
    match outcome {
        Ok(()) => answer(Reply::Confirmed),
        Err(Error::Cancelled) => answer(Reply::Cancelled),
        Err(e) => Err(e),
    }
}

pub(crate) fn answer(reply: Reply) -> Result<wire::UiResult> {
    Ok(wire::UiResult {
        reply: reply as i32,
    })
}
