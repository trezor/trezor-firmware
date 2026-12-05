//! The UI and progress IPC messages between the app task and Core,
//! serialized with [`rkyv`].
//!
//! They mirror the SDK's `trezor_app_sdk::traits::ui` structs on purpose:
//! - the SDK structs are the app ABI: they evolve with SDK/ABI versions and
//!   must stay stable for apps already built;
//! - these structs are the IPC format: they evolve with the firmware, which
//!   builds both ends, and apps never see them;
//! - one shared set would tie the IPC format to the much stabler ABI and put
//!   `rkyv` back into the SDK; the two sets will drift, which is fine.
//!
//! `crate::ui` converts the SDK structs into these; Core reads them straight
//! off the archived form (`trezor_lib::ui::api::modui_micropython`), so the
//! fields are `pub`. The ABI's `Reserved` variants have no mirror: an app that
//! sends one is refused before anything crosses.

use rkyv::boxed::{ArchivedBox, BoxResolver};
use rkyv::rancor::Fallible;
use rkyv::ser::Writer;
use rkyv::{Archive, Deserialize, Place, Serialize, SerializeUnsized};
// The limits an app's request keeps to, which Core lays it out by.
pub use trezor_app_sdk::traits::ui::{MAX_MENU_ENTRIES, MAX_STREAMED_FIELDS};
use ufmt::derive::uDebug;

/// A borrowed string slice wrapper, serialized as a relative pointer via rkyv.
/// Used instead of `&str` because rkyv cannot serialize `&str` directly.
#[derive(Copy, Clone, Default, PartialEq, Eq)]
pub struct StrSlice<'a> {
    inner: &'a str,
}

impl<'a> StrSlice<'a> {
    /// Borrows `s`.
    pub fn new(s: &'a str) -> Self {
        Self { inner: s }
    }

    /// The borrowed string.
    pub fn as_str(&self) -> &'a str {
        self.inner
    }
}

// Manual uDebug: ufmt deliberately doesn't implement uDebug for `str` (it
// would need panic-prone char-escaping logic), so this just writes the raw
// contents, matching ufmt's own `uDisplay for str` behavior.
impl<'a> ufmt::uDebug for StrSlice<'a> {
    fn fmt<W: ?Sized>(&self, f: &mut ufmt::Formatter<'_, W>) -> Result<(), W::Error>
    where
        W: ufmt::uWrite,
    {
        f.write_str(self.inner)
    }
}

impl<'a> From<&'a str> for StrSlice<'a> {
    fn from(s: &'a str) -> Self {
        Self::new(s)
    }
}

// The archived form of StrSlice is rkyv's own ArchivedBox<str> — a
// #[repr(transparent)] RelPtr<str> wrapper that already carries a correct
// CheckBytes/Verify impl, so archived StrSlice values can be read via safe,
// validated rkyv::access instead of access_unchecked.
impl<'a> Archive for StrSlice<'a> {
    type Archived = ArchivedBox<str>;
    type Resolver = BoxResolver;

    fn resolve(&self, resolver: Self::Resolver, out: Place<Self::Archived>) {
        ArchivedBox::resolve_from_ref(self.inner, resolver, out)
    }
}

// We restrict our serializer types with Writer because we need its
// capabilities to serialize the inner string. For other types, we might
// need more or less restrictive bounds on the type of S.
impl<'a, S: Fallible + Writer + ?Sized> Serialize<S> for StrSlice<'a> {
    fn serialize(&self, serializer: &mut S) -> Result<Self::Resolver, S::Error> {
        ArchivedBox::serialize_from_ref(self.inner, serializer)
    }
}

/// A borrowed slice wrapper, serialized as a relative pointer via rkyv.
/// Used instead of `&[T]` for the same reason as [`StrSlice`].
pub struct Slice<'a, T: Archive> {
    inner: &'a [T],
}

// Manual Copy/Clone: `Slice` only ever copies the borrowed `&'a [T]` itself,
// never the elements, so it shouldn't require `T: Copy`/`T: Clone` the way a
// derive would.
impl<'a, T: Archive> Copy for Slice<'a, T> {}

impl<'a, T: Archive> Clone for Slice<'a, T> {
    fn clone(&self) -> Self {
        *self
    }
}

impl<'a, T: Archive + ufmt::uDebug> ufmt::uDebug for Slice<'a, T> {
    fn fmt<W: ?Sized>(&self, f: &mut ufmt::Formatter<'_, W>) -> Result<(), W::Error>
    where
        W: ufmt::uWrite,
    {
        self.inner.fmt(f)
    }
}

impl<'a, T: Archive + PartialEq> PartialEq for Slice<'a, T> {
    fn eq(&self, other: &Self) -> bool {
        self.inner == other.inner
    }
}

impl<'a, T: Archive + Eq> Eq for Slice<'a, T> {}

impl<'a, T: Archive> Slice<'a, T> {
    /// Borrows `s`.
    pub fn new(s: &'a [T]) -> Self {
        Self { inner: s }
    }

    /// The borrowed slice.
    pub fn as_slice(&self) -> &'a [T] {
        self.inner
    }

    /// Number of elements.
    pub fn len(&self) -> usize {
        self.inner.len()
    }

    /// Whether there are no elements.
    pub fn is_empty(&self) -> bool {
        self.inner.is_empty()
    }

    /// The element at `index`, if any.
    pub fn get(&self, index: usize) -> Option<&T> {
        self.inner.get(index)
    }
}

impl<'a, T: Archive> From<&'a [T]> for Slice<'a, T> {
    fn from(s: &'a [T]) -> Self {
        Self::new(s)
    }
}

// The archived form of Slice<T> is rkyv's own ArchivedBox<[T::Archived]> —
// same rationale as StrSlice above: reuses rkyv's existing CheckBytes/Verify
// impl for unsized RelPtr pointees instead of hand-rolling one.
impl<'a, T: Archive> Archive for Slice<'a, T> {
    type Archived = ArchivedBox<[T::Archived]>;
    type Resolver = BoxResolver;

    fn resolve(&self, resolver: Self::Resolver, out: Place<Self::Archived>) {
        ArchivedBox::resolve_from_ref(self.inner, resolver, out)
    }
}

impl<'a, T: Archive, S: Fallible + Writer + ?Sized> Serialize<S> for Slice<'a, T>
where
    [T]: SerializeUnsized<S>,
{
    fn serialize(&self, serializer: &mut S) -> Result<Self::Resolver, S::Error> {
        ArchivedBox::serialize_from_ref(self.inner, serializer)
    }
}

/// One fact of a [`ReviewRequest`] or of one of its extras.
///
/// A `TextSource` carries only its length: Core asks the app's task for the
/// text in chunks, see [`UiChunkRequest`].
#[derive(uDebug, Copy, Clone, PartialEq, Eq, Archive, Serialize)]
pub enum WireField<'a> {
    /// Words or a number, shown as written.
    Text {
        /// The name above the value.
        label: StrSlice<'a>,
        /// The value.
        value: StrSlice<'a>,
    },
    /// A sum formatted by the app, with its ticker kept apart.
    Amount {
        /// The name above the value.
        label: StrSlice<'a>,
        /// The number.
        value: StrSlice<'a>,
        /// The unit.
        ticker: StrSlice<'a>,
    },
    /// Something compared character by character.
    Address {
        /// The name above the value.
        label: StrSlice<'a>,
        /// The value.
        value: StrSlice<'a>,
    },
    /// Text Core pulls from the app while the person pages.
    TextSource {
        /// The name above the value.
        label: StrSlice<'a>,
        /// The text's length in UTF-8 bytes.
        len: u32,
    },
    /// A sentence with no label.
    Note {
        /// The sentence.
        text: StrSlice<'a>,
    },
    /// A caution row.
    Warning {
        /// The sentence.
        text: StrSlice<'a>,
    },
}

/// A menu entry of a review and the facts it shows.
#[derive(uDebug, Copy, Clone, PartialEq, Eq, Archive, Serialize)]
pub struct WireExtra<'a> {
    /// The menu entry's label.
    pub label: StrSlice<'a>,
    /// The facts shown when the entry is picked.
    pub fields: Slice<'a, WireField<'a>>,
}

/// How the person answers a review.
#[derive(uDebug, Copy, Clone, PartialEq, Eq, Archive, Serialize)]
#[repr(u8)]
pub enum Answer {
    /// A step: a tap.
    Confirm,
    /// The strong yes.
    Strong,
    /// Going on is risky.
    Danger,
    /// The short version, with "Show all" in the menu.
    Details,
}

impl Answer {
    /// How many extras a review with this answer may offer, as the SDK's
    /// `Answer::max_extras` says.
    pub const fn max_extras(self) -> usize {
        use trezor_app_sdk::traits::ui::Answer as Abi;
        match self {
            Self::Confirm => Abi::Confirm,
            Self::Strong => Abi::Strong,
            Self::Danger => Abi::Danger,
            Self::Details => Abi::Details,
        }
        .max_extras()
    }
}

impl TryFrom<u8> for Answer {
    type Error = ();

    fn try_from(value: u8) -> Result<Self, ()> {
        match value {
            0 => Ok(Self::Confirm),
            1 => Ok(Self::Strong),
            2 => Ok(Self::Danger),
            3 => Ok(Self::Details),
            _ => Err(()),
        }
    }
}

/// Facts to read, then answer as `answer` says.
#[derive(uDebug, Copy, Clone, PartialEq, Eq, Archive, Serialize)]
pub struct ReviewRequest<'a> {
    /// The step's name, relative to the app.
    pub step: StrSlice<'a>,
    /// The screen title.
    pub title: StrSlice<'a>,
    /// The facts to read.
    pub fields: Slice<'a, WireField<'a>>,
    /// The extras the menu offers.
    pub extras: Slice<'a, WireExtra<'a>>,
    /// How the person answers.
    pub answer: Answer,
}

/// An address or public key of the person's own.
#[derive(uDebug, Copy, Clone, PartialEq, Eq, Archive, Serialize)]
pub struct VerifyRequest<'a> {
    /// The step's name, relative to the app.
    pub step: StrSlice<'a>,
    /// The address or public key.
    pub value: StrSlice<'a>,
    /// The account it belongs to.
    pub account: Option<StrSlice<'a>>,
    /// Its derivation path.
    pub path: Option<StrSlice<'a>>,
}

/// The end of a flow.
#[derive(uDebug, Copy, Clone, PartialEq, Eq, Archive, Serialize)]
pub struct DoneRequest<'a> {
    /// The step's name, relative to the app.
    pub step: StrSlice<'a>,
    /// What was done.
    pub text: StrSlice<'a>,
}

/// One UI request, as it crosses IPC.
#[derive(uDebug, Copy, Clone, PartialEq, Eq, Archive, Serialize)]
pub enum TrezorUiEnum<'a> {
    /// Facts to read and answer.
    Review(ReviewRequest<'a>),
    /// An address of the person's own to check.
    VerifyAddress(VerifyRequest<'a>),
    /// A public key of the person's own to check.
    VerifyPubkey(VerifyRequest<'a>),
    /// The end of a flow.
    Done(DoneRequest<'a>),
}

/// How the person decided a request; Core's reply to [`UI_MSG_DECISION`].
#[derive(uDebug, Copy, Clone, PartialEq, Eq, Archive, Serialize, Deserialize)]
#[repr(u8)]
pub enum TrezorUiResult {
    /// Confirmed.
    Confirmed = 0,
    /// Refused, or left without answering.
    Cancelled = 1,
    /// The person asked to see details.
    ShowDetails = 2,
}

impl TryFrom<u8> for TrezorUiResult {
    type Error = ();

    fn try_from(value: u8) -> Result<Self, ()> {
        match value {
            0 => Ok(Self::Confirmed),
            1 => Ok(Self::Cancelled),
            2 => Ok(Self::ShowDetails),
            _ => Err(()),
        }
    }
}

/// The whole state of a progress bar.
#[derive(uDebug, Copy, Clone, PartialEq, Eq, Archive, Serialize)]
pub struct Progress<'a> {
    /// What the work is.
    pub label: StrSlice<'a>,
    /// How much of the work is done.
    pub done: u32,
    /// How much work there is; `0` means not known.
    pub total: u32,
}

// Message ids on the UI service. A decision is the request's own id; a chunk
// request has its own so that neither is mistaken for a decision. Each chunk
// request is answered with the chunk itself, or with the chunk-failed id when
// the app cannot produce it, so the two alternate until Core sends the
// decision.

/// The id of a request, and of Core's decision on it.
pub const UI_MSG_DECISION: u16 = 0;
/// The id of Core's [`UiChunkRequest`], and of the app's chunk that answers it.
pub const UI_MSG_CHUNK: u16 = 1;
/// The id of the app's answer when its source could not produce a chunk.
pub const UI_MSG_CHUNK_FAILED: u16 = 2;

/// One chunk of a `TextSource` field, as Core asks the app's task for it.
///
/// `field` is the field's flat index: the request's own facts first, then each
/// extra's facts in order. The app answers with the bytes themselves.
#[derive(uDebug, Copy, Clone, PartialEq, Eq, Archive, Serialize, Deserialize)]
pub struct UiChunkRequest {
    /// The field's flat index.
    pub field: u16,
    /// Where the chunk starts.
    pub offset: u32,
    /// How many bytes to read.
    pub len: u32,
}

/// The id of a [`Progress`] on the progress service, and of Core's reply.
pub const PROGRESS_MSG: u16 = 0;
