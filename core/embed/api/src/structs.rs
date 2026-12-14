//! The IPC messages between the app task and Core, serialized with [`rkyv`].
//!
//! The crypto messages are this crate's own types, built on [`StrSlice`] and
//! [`Slice`] below.
//!
//! The UI and progress messages are the SDK's own request types, from
//! `trezor_app_sdk::traits::ui`, serialized as the app built them: no copy, no
//! conversion. The SDK keeps them stabby only, since they are the app ABI. How
//! they look on the wire is decided here instead, by an rkyv remote
//! definition for each (`…Def`): it names the fields that travel, and
//! `Archived…` is what Core reads. So the wire is firmware-internal (the
//! firmware builds both ends) and is free to change without touching the ABI.
//! A field or kind added to an SDK type travels only once its definition here
//! names it: until then a field stays behind, and a kind arrives as `Unknown`,
//! which Core refuses.

use core::marker::PhantomData;

use rkyv::boxed::{ArchivedBox, BoxResolver};
use rkyv::option::ArchivedOption;
use rkyv::rancor::Fallible;
use rkyv::ser::Writer;
use rkyv::with::{ArchiveWith, SerializeWith};
use rkyv::{Archive, Deserialize, Place, Serialize, SerializeUnsized};
use stabby::IStable;
use trezor_app_sdk::traits::ui as app;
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

// ============================================================================
// UI and progress: how the SDK's request types travel
// ============================================================================

/// Archives an SDK string, a [`stabby::str::Str`], as rkyv's own
/// `ArchivedBox<str>`, as [`StrSlice`] does.
pub struct Str;

impl<'a> ArchiveWith<stabby::str::Str<'a>> for Str {
    type Archived = ArchivedBox<str>;
    type Resolver = BoxResolver;

    fn resolve_with(
        field: &stabby::str::Str<'a>,
        resolver: Self::Resolver,
        out: Place<Self::Archived>,
    ) {
        ArchivedBox::resolve_from_ref(field.as_str(), resolver, out)
    }
}

impl<'a, S: Fallible + Writer + ?Sized> SerializeWith<stabby::str::Str<'a>, S> for Str {
    fn serialize_with(
        field: &stabby::str::Str<'a>,
        serializer: &mut S,
    ) -> Result<Self::Resolver, S::Error> {
        ArchivedBox::serialize_from_ref(field.as_str(), serializer)
    }
}

/// Archives an SDK optional string, a [`stabby::option::Option`] of
/// [`stabby::str::Str`], as `Option<ArchivedBox<str>>` would.
pub struct OptStr;

impl<'a> ArchiveWith<stabby::option::Option<stabby::str::Str<'a>>> for OptStr {
    type Archived = ArchivedOption<ArchivedBox<str>>;
    type Resolver = Option<BoxResolver>;

    fn resolve_with(
        field: &stabby::option::Option<stabby::str::Str<'a>>,
        resolver: Self::Resolver,
        out: Place<Self::Archived>,
    ) {
        field
            .as_ref()
            .map(|s| StrSlice::new(s.as_str()))
            .resolve(resolver, out)
    }
}

impl<'a, S: Fallible + Writer + ?Sized>
    SerializeWith<stabby::option::Option<stabby::str::Str<'a>>, S> for OptStr
{
    fn serialize_with(
        field: &stabby::option::Option<stabby::str::Str<'a>>,
        serializer: &mut S,
    ) -> Result<Self::Resolver, S::Error> {
        field
            .as_ref()
            .map(|s| StrSlice::new(s.as_str()))
            .serialize(serializer)
    }
}

/// One element of an SDK slice, archived through its remote definition `D`.
///
/// `repr(transparent)` over `T`, so a `&[T]` is also a `&[Via<T, D>]`, and the
/// slice is serialized in place, without a copy.
#[repr(transparent)]
struct Via<T, D>(T, PhantomData<D>);

impl<T, D> Via<T, D> {
    fn slice(slice: &[T]) -> &[Self] {
        // SAFETY: `Via<T, D>` is `repr(transparent)` over `T` (`PhantomData`
        // is zero-sized), so both slices have the same layout and length.
        unsafe { &*(slice as *const [T] as *const [Self]) }
    }
}

impl<T, D: ArchiveWith<T>> Archive for Via<T, D> {
    type Archived = D::Archived;
    type Resolver = D::Resolver;

    fn resolve(&self, resolver: Self::Resolver, out: Place<Self::Archived>) {
        D::resolve_with(&self.0, resolver, out)
    }
}

impl<T, D: SerializeWith<T, S>, S: Fallible + ?Sized> Serialize<S> for Via<T, D> {
    fn serialize(&self, serializer: &mut S) -> Result<Self::Resolver, S::Error> {
        D::serialize_with(&self.0, serializer)
    }
}

/// Archives an SDK slice, a [`stabby::slice::Slice`], as rkyv's own
/// `ArchivedBox<[_]>`, as [`Slice`] does, each element through its remote
/// definition `D`.
pub struct SliceOf<D>(PhantomData<D>);

impl<'a, T: IStable, D: ArchiveWith<T>> ArchiveWith<stabby::slice::Slice<'a, T>> for SliceOf<D> {
    type Archived = ArchivedBox<[D::Archived]>;
    type Resolver = BoxResolver;

    fn resolve_with(
        field: &stabby::slice::Slice<'a, T>,
        resolver: Self::Resolver,
        out: Place<Self::Archived>,
    ) {
        ArchivedBox::resolve_from_ref(Via::<T, D>::slice(field.as_slice()), resolver, out)
    }
}

impl<'a, T: IStable, D: ArchiveWith<T>, S: Fallible + Writer + ?Sized>
    SerializeWith<stabby::slice::Slice<'a, T>, S> for SliceOf<D>
where
    [Via<T, D>]: SerializeUnsized<S>,
{
    fn serialize_with(
        field: &stabby::slice::Slice<'a, T>,
        serializer: &mut S,
    ) -> Result<Self::Resolver, S::Error> {
        ArchivedBox::serialize_from_ref(Via::<T, D>::slice(field.as_slice()), serializer)
    }
}

// What the app and core share, for core to read through this crate: it has
// no dependency of its own on the SDK.
pub use app::{Answer, MAX_MENU_ENTRIES, MAX_STREAMED_FIELDS, TrezorUiResultV1};

/// How an [`app::WireField`] travels. A `TextSource` sends its label and
/// length; its source points into the app's memory and stays behind, and Core
/// pulls the text through it while the person pages.
#[derive(Archive, Serialize)]
#[rkyv(remote = app::WireField<'a>, archived = ArchivedWireField)]
pub enum WireFieldDef<'a> {
    /// See [`app::WireField::Text`].
    Text {
        #[rkyv(with = Str)]
        label: stabby::str::Str<'a>,
        #[rkyv(with = Str)]
        value: stabby::str::Str<'a>,
    },
    /// See [`app::WireField::Amount`].
    Amount {
        #[rkyv(with = Str)]
        label: stabby::str::Str<'a>,
        #[rkyv(with = Str)]
        value: stabby::str::Str<'a>,
        #[rkyv(with = Str)]
        ticker: stabby::str::Str<'a>,
    },
    /// See [`app::WireField::Address`].
    Address {
        #[rkyv(with = Str)]
        label: stabby::str::Str<'a>,
        #[rkyv(with = Str)]
        value: stabby::str::Str<'a>,
    },
    /// See [`app::WireField::TextSource`].
    TextSource {
        #[rkyv(with = Str)]
        label: stabby::str::Str<'a>,
        len: u32,
    },
    /// See [`app::WireField::Note`].
    Note {
        #[rkyv(with = Str)]
        text: stabby::str::Str<'a>,
    },
    /// See [`app::WireField::Warning`].
    Warning {
        #[rkyv(with = Str)]
        text: stabby::str::Str<'a>,
    },
    /// Any kind this firmware does not know, such as `Reserved`, which no app
    /// can build. Core refuses it.
    #[rkyv(other)]
    Unknown,
}

/// How an [`app::WireExtra`] travels. Its fields are private to the SDK, so
/// they are read through its getters.
#[derive(Archive, Serialize)]
#[rkyv(remote = app::WireExtra<'a>, archived = ArchivedWireExtra)]
pub struct WireExtraDef<'a> {
    /// The menu entry's label.
    #[rkyv(getter = app::WireExtra::label, with = Str)]
    pub label: stabby::str::Str<'a>,
    /// The facts shown when the entry is picked.
    #[rkyv(getter = app::WireExtra::fields, with = SliceOf<WireFieldDef<'a>>)]
    pub fields: stabby::slice::Slice<'a, app::WireField<'a>>,
}

/// How an [`app::Answer`] travels.
#[derive(Archive, Serialize)]
#[rkyv(remote = app::Answer, archived = ArchivedAnswer)]
pub enum AnswerDef {
    /// See [`app::Answer::Confirm`].
    Confirm,
    /// See [`app::Answer::Strong`].
    Strong,
    /// See [`app::Answer::Danger`].
    Danger,
    /// See [`app::Answer::Details`].
    Details,
}

impl ArchivedAnswer {
    /// The answer, as the SDK names it.
    pub fn get(&self) -> app::Answer {
        match self {
            Self::Confirm => app::Answer::Confirm,
            Self::Strong => app::Answer::Strong,
            Self::Danger => app::Answer::Danger,
            Self::Details => app::Answer::Details,
        }
    }
}

/// How an [`app::ReviewRequest`] travels.
#[derive(Archive, Serialize)]
#[rkyv(remote = app::ReviewRequest<'a>, archived = ArchivedReviewRequest)]
pub struct ReviewRequestDef<'a> {
    /// The step's name, relative to the app.
    #[rkyv(with = Str)]
    pub step: stabby::str::Str<'a>,
    /// The screen title.
    #[rkyv(with = Str)]
    pub title: stabby::str::Str<'a>,
    /// The facts to read.
    #[rkyv(with = SliceOf<WireFieldDef<'a>>)]
    pub fields: stabby::slice::Slice<'a, app::WireField<'a>>,
    /// The extras the menu offers.
    #[rkyv(with = SliceOf<WireExtraDef<'a>>)]
    pub extras: stabby::slice::Slice<'a, app::WireExtra<'a>>,
    /// How the person answers.
    #[rkyv(with = AnswerDef)]
    pub answer: app::Answer,
}

/// How an [`app::VerifyRequest`] travels.
#[derive(Archive, Serialize)]
#[rkyv(remote = app::VerifyRequest<'a>, archived = ArchivedVerifyRequest)]
pub struct VerifyRequestDef<'a> {
    /// The step's name, relative to the app.
    #[rkyv(with = Str)]
    pub step: stabby::str::Str<'a>,
    /// The address or public key.
    #[rkyv(with = Str)]
    pub value: stabby::str::Str<'a>,
    /// The account it belongs to.
    #[rkyv(with = OptStr)]
    pub account: stabby::option::Option<stabby::str::Str<'a>>,
    /// Its derivation path.
    #[rkyv(with = OptStr)]
    pub path: stabby::option::Option<stabby::str::Str<'a>>,
}

/// How an [`app::DoneRequest`] travels.
#[derive(Archive, Serialize)]
#[rkyv(remote = app::DoneRequest<'a>, archived = ArchivedDoneRequest)]
pub struct DoneRequestDef<'a> {
    /// The step's name, relative to the app.
    #[rkyv(with = Str)]
    pub step: stabby::str::Str<'a>,
    /// What was done.
    #[rkyv(with = Str)]
    pub text: stabby::str::Str<'a>,
}

/// How an [`app::TrezorUiEnumV1`] travels: the message a UI request sends.
#[derive(Archive, Serialize)]
#[rkyv(remote = app::TrezorUiEnumV1<'a>, archived = ArchivedUiRequest)]
pub enum UiRequestDef<'a> {
    /// See [`app::TrezorUiEnumV1::Review`].
    Review(#[rkyv(with = ReviewRequestDef<'a>)] app::ReviewRequest<'a>),
    /// See [`app::TrezorUiEnumV1::VerifyAddress`].
    VerifyAddress(#[rkyv(with = VerifyRequestDef<'a>)] app::VerifyRequest<'a>),
    /// See [`app::TrezorUiEnumV1::VerifyPubkey`].
    VerifyPubkey(#[rkyv(with = VerifyRequestDef<'a>)] app::VerifyRequest<'a>),
    /// See [`app::TrezorUiEnumV1::Done`].
    Done(#[rkyv(with = DoneRequestDef<'a>)] app::DoneRequest<'a>),
    /// Any request this firmware does not know, such as `Reserved`, which no
    /// app can build. Core refuses it.
    #[rkyv(other)]
    Unknown,
}

/// How an [`app::TrezorUiResultV1`] travels: Core's decision on a request.
#[derive(Archive, Serialize)]
#[rkyv(remote = app::TrezorUiResultV1, archived = ArchivedUiResult)]
pub enum UiResultDef {
    /// See [`app::TrezorUiResultV1::Confirmed`].
    Confirmed,
    /// See [`app::TrezorUiResultV1::Cancelled`].
    Cancelled,
    /// See [`app::TrezorUiResultV1::ShowDetails`].
    ShowDetails,
}

impl ArchivedUiResult {
    /// The decision, as the SDK names it.
    pub fn get(&self) -> app::TrezorUiResultV1 {
        match self {
            Self::Confirmed => app::TrezorUiResultV1::Confirmed,
            Self::Cancelled => app::TrezorUiResultV1::Cancelled,
            Self::ShowDetails => app::TrezorUiResultV1::ShowDetails,
        }
    }
}

/// How an [`app::ProgressV1`] travels: the message a progress update sends.
#[derive(Archive, Serialize)]
#[rkyv(remote = app::ProgressV1<'a>, archived = ArchivedProgress)]
pub struct ProgressDef<'a> {
    /// What the work is.
    #[rkyv(with = Str)]
    pub label: stabby::str::Str<'a>,
    /// How much of the work is done.
    pub done: u32,
    /// How much work there is; `0` means not known.
    pub total: u32,
}

// Message ids on the UI service. A decision is the request's own id; a chunk
// request has its own so that neither is mistaken for a decision. Each chunk
// request is answered with the chunk itself, or with the chunk-failed id when
// the app cannot produce it, so the two alternate until core sends the
// decision.

/// The id of a request, and of core's decision on it.
pub const UI_MSG_DECISION: u16 = 0;
/// The id of core's [`UiChunkRequest`], and of the app's chunk that answers it.
pub const UI_MSG_CHUNK: u16 = 1;
/// The id of the app's answer when its source could not produce a chunk.
pub const UI_MSG_CHUNK_FAILED: u16 = 2;

/// The id of a progress update on the progress service, and of core's reply.
pub const PROGRESS_MSG: u16 = 0;

/// One chunk of a `TextSource` field, as core asks the app for it.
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
