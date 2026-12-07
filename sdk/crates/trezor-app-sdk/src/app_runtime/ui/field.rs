//! One fact for the person to read. The public docs live on [`Field`].
//!
//! A fact is what it is, never how it looks: the constructor names the kind of
//! value, and core decides the styling, the grouping and the paging of that kind
//! on every model. Nothing here holds behaviour.

use stabby::slice::SliceMut;

use crate::traits::ui::{MAX_STREAMED_FIELDS, Source, SourceRef, WireField};
use crate::traits::util::FastResult;
use crate::ui::call::set_source_error;
use crate::{Error, Result};

/// One thing the person reads: a label and a value, or a sentence on its own.
///
/// What a fact *is* decides how it looks, on every model; the app never picks a
/// style. A list of facts can mix all six kinds, a warning included.
///
/// | Constructor | For | Example |
/// |---|---|---|
/// | [`text`](Field::text) | Words or a number, shown as written. | `Field::text("Resource", "Energy")` |
/// | [`amount`](Field::amount) | A sum, formatted by the app, and its unit. | `Field::amount("Amount", "1.5", "TRX")` |
/// | [`address`](Field::address) | Something compared character by character. | `Field::address("Recipient", &to)` |
/// | [`text_source`](Field::text_source) | Long text the app hands out while core pages it. | `Field::text_source("Message", len, &source)` |
/// | [`note`](Field::note) | A sentence with no label: a question or an explanation. | `Field::note("Allow access to your balance?")` |
/// | [`warning`](Field::warning) | A sentence to weigh before confirming. | `Field::warning("This address is not yours.")` |
///
/// # Example
///
/// ```
/// use trezor_app_sdk::ui::Field;
///
/// let facts = [
///     Field::address("Recipient", "TRX..."),
///     Field::amount("Amount", "1,000", "TRX"),
///     Field::text("Resource", "Energy"),
/// ];
/// ```
pub type Field<'a> = WireField<'a>;

/// The text of a [`text_source`](Field::text_source) field, which core reads
/// while the person pages.
///
/// - Core reads from offset 0, in contiguous ranges, each once, so a source may
///   hash what it hands out. It stops at the end or when the person refuses.
/// - The bytes are UTF-8; a range may end inside a character.
/// - `read` runs inside the review's call to core, so it must not call core or
///   the host: a wire, crypto or UI call from it stops the app. The text has to
///   come from the app itself.
/// - `read` takes `&self` so that a [`Field`] stays `Copy`; keep state in a
///   `Cell` or `RefCell`.
pub trait TextSource {
    /// Fills all of `buf` with the UTF-8 bytes starting at `offset`.
    fn read(&self, offset: u32, buf: &mut [u8]) -> Result<()>;
}

impl<T: TextSource + ?Sized> TextSource for &T {
    fn read(&self, offset: u32, buf: &mut [u8]) -> Result<()> {
        (**self).read(offset, buf)
    }
}

// What core calls: every app source, in the ABI-stable form. The error itself
// stays in the app, kept for the answer of the call that is running.
impl<T: TextSource> Source for T {
    extern "C" fn read<'a>(&self, offset: u32, mut buf: SliceMut<'a, u8>) -> FastResult<(), ()> {
        TextSource::read(self, offset, &mut buf)
            .map_err(set_source_error)
            .into()
    }
}

impl<'a> Field<'a> {
    /// Words or a number, shown as written.
    ///
    /// Use it for anything the person reads rather than compares: a resource
    /// name, a memo, a count.
    ///
    /// # Example
    ///
    /// ```
    /// use trezor_app_sdk::ui::Field;
    ///
    /// let resource = Field::text("Resource", "Energy");
    /// ```
    pub fn text(label: &'a str, value: &'a str) -> Self {
        WireField::Text {
            label: label.into(),
            value: value.into(),
        }
    }

    /// A sum, and the ticker of what it counts: `"1.5"` and `"TRX"`.
    ///
    /// Core does not do the arithmetic or pick the unit; the app writes the
    /// number as the person should read it, sign included (`"-1,000"`), and
    /// names its ticker apart. How the two are drawn together is core's.
    ///
    /// # Example
    ///
    /// ```
    /// use trezor_app_sdk::ui::Field;
    ///
    /// let amount = Field::amount("Amount", "1.5", "TRX");
    /// ```
    pub fn amount(label: &'a str, value: &'a str, ticker: &'a str) -> Self {
        WireField::Amount {
            label: label.into(),
            value: value.into(),
            ticker: ticker.into(),
        }
    }

    /// Something compared character by character: an address, a key, a
    /// contract id.
    ///
    /// Core groups it into chunks and draws it fixed-width, so the person can
    /// compare it against the host's copy without losing their place.
    ///
    /// # Example
    ///
    /// ```
    /// use trezor_app_sdk::ui::Field;
    ///
    /// let recipient = Field::address("Recipient", "TRX...");
    /// ```
    pub fn address(label: &'a str, value: &'a str) -> Self {
        WireField::Address {
            label: label.into(),
            value: value.into(),
        }
    }

    /// Long text that core pulls from `source` while the person pages, such as a
    /// message to sign; `len` is its length in UTF-8 bytes.
    ///
    /// At most one per list of facts, and never in an extra, or the answer is
    /// [`Error::DataError`]. If `read` fails, the review ends with its error.
    ///
    /// # Example
    ///
    /// ```
    /// use core::cell::RefCell;
    /// use trezor_app_sdk::crypto::{self, BoxedHasher, HasherExt, HashingAlgorithm};
    /// use trezor_app_sdk::ui::{self, Field, TextSource};
    /// use trezor_app_sdk::{Error, Result};
    ///
    /// /// A message handed out range by range, hashed on the way out.
    /// struct Message<'a> {
    ///     text: &'a str,
    ///     hasher: RefCell<BoxedHasher>,
    /// }
    ///
    /// impl TextSource for Message<'_> {
    ///     fn read(&self, offset: u32, buf: &mut [u8]) -> Result<()> {
    ///         let start = offset as usize;
    ///         let bytes = self.text.as_bytes().get(start..start + buf.len());
    ///         buf.copy_from_slice(bytes.ok_or(Error::DataError("out of text"))?);
    ///         self.hasher.borrow_mut().update(buf);
    ///         Ok(())
    ///     }
    /// }
    ///
    /// fn confirm_message(text: &str) -> Result<impl AsRef<[u8]>> {
    ///     let message = Message {
    ///         text,
    ///         hasher: RefCell::new(crypto::get_hasher(HashingAlgorithm::Sha256)),
    ///     };
    ///     let field = Field::text_source("Message", text.len() as u32, &message);
    ///     ui::review("message", "Sign message", &[field]).confirm()?;
    ///     Ok(message.hasher.into_inner().finalize())
    /// }
    /// # trezor_app_sdk::mock::sdk_init();
    /// # assert!(matches!(confirm_message("Hello"), Err(e) if e.is_stopped()));
    /// ```
    pub fn text_source<S: TextSource + 'a>(label: &'a str, len: u32, source: &'a S) -> Self {
        WireField::TextSource {
            label: label.into(),
            len,
            source: SourceRef::new(source.into()),
        }
    }

    /// A sentence with no label: a question or an explanation.
    ///
    /// Core draws it as a paragraph of its own, without a key to its left.
    ///
    /// # Example
    ///
    /// ```
    /// use trezor_app_sdk::ui::Field;
    ///
    /// let question = Field::note("Allow access to your balance?");
    /// ```
    pub fn note(text: &'a str) -> Self {
        WireField::Note { text: text.into() }
    }

    /// A sentence to weigh before confirming, such as what makes this decision
    /// risky; not for ordinary guidance. Put it before the facts it is about: the
    /// last fact is where the person confirms.
    ///
    /// # Example
    ///
    /// ```
    /// use trezor_app_sdk::ui::Field;
    ///
    /// let caution = Field::warning("This address is not yours.");
    /// ```
    pub fn warning(text: &'a str) -> Self {
        WireField::Warning { text: text.into() }
    }
}

/// Checks one list of facts before it is sent: at most
/// [`MAX_STREAMED_FIELDS`] streamed fields, such as a
/// [`text_source`](Field::text_source).
///
/// What they stream is not limited: core pulls it from the app, so the request
/// only carries its length.
pub(crate) fn check_fields(fields: &[WireField<'_>]) -> Result<()> {
    if fields.iter().filter(|field| field.is_streamed()).count() > MAX_STREAMED_FIELDS {
        return Err(Error::DataError("too many streamed fields"));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The text a source hands out, range by range.
    struct Text(&'static str);

    impl TextSource for Text {
        fn read(&self, offset: u32, buf: &mut [u8]) -> Result<()> {
            let start = offset as usize;
            let bytes = self.0.as_bytes().get(start..start + buf.len());
            buf.copy_from_slice(bytes.ok_or(Error::DataError("out of text"))?);
            Ok(())
        }
    }

    #[test]
    fn a_text_source_reads_through_the_abi() {
        let source = Text("hello");
        let field = Field::text_source("a", 5, &source);
        let WireField::TextSource { len, source, .. } = field else {
            panic!("not a text source");
        };
        assert_eq!(len, 5);
        let mut buf = [0u8; 3];
        assert!(source.read(1, &mut buf));
        assert_eq!(&buf, b"ell");
        assert!(!source.read(4, &mut buf));
    }
}
