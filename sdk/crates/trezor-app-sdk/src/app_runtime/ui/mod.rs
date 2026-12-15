//! Screens: one call per decision the app asks of the person holding the
//! device.
//!
//! The app says what each screen asks and in which order; Core decides how it
//! looks and behaves on each model.
//!
//! | Function | Shows |
//! |---|---|
//! | [`review`] | facts to read before an answer, with extras in its menu |
//! | [`summary`] | a transfer's amount and fee, as the last yes before signing |
//! | [`verify_address`], [`verify_pubkey`] | an address or key of the person's own, to check against the host |
//! | [`done`] | the end of the flow |
//! | [`progress`], [`Progress`] | a progress bar while the app works |
//!
//! Their content is [`Field`]s: a constructor says what a value is, such as an
//! address or an amount, and Core decides how that looks.
//!
//! # Outcomes
//!
//! A screen that asks returns when the person answers: `Ok` for a yes, and
//! `Err(`[`Error::Cancelled`](crate::Error::Cancelled)`)` when they refuse,
//! so that `?` ends the flow.
//! [`Review::details`] has a second yes, see [`Details`].
//!
//! # Step names
//!
//! Every screen but [`progress`] takes a step name, such as `"send"` or
//! `"approve/amount"`: the name hosts and tests see. Keep it stable across
//! releases and unique within the app. Core prefixes the app's identity, so
//! `"send"` reaches the host as `"tron.trezor.com/send"`, and names the
//! screens of a review's menu `"send/menu"` and `"send/details"`.
//!
//! # Errors
//!
//! Besides [`Error::Cancelled`](crate::Error::Cancelled):
//!
//! - [`Error::DataError`](crate::Error::DataError): a request Core cannot
//!   draw, such as a review with no facts or more extras than its menu holds.
//!   A mistake in the app; a request past Core's own checks ends the app.
//! - [`Error::ServiceError`](crate::Error::ServiceError): the request did not
//!   reach Core, or its answer could not be read.
//! - [`Error::Stopped`](crate::Error::Stopped): Core asked the app to stop.
//!
//! # Example
//!
//! ```
//! use trezor_app_sdk::ui::{self, Field};
//!
//! // refusing either screen ends the flow
//! fn confirm_send(address: &str, amount: &str, fee: &str) -> trezor_app_sdk::Result<()> {
//!     ui::review("send", "Send", &[Field::address("Recipient", address)]).confirm()?;
//!     ui::summary("summary", "Send")
//!         .amount("Amount", amount, "TRX")
//!         .fee("Fee", fee, "TRX")
//!         .confirm_strong()
//! }
//! # trezor_app_sdk::mock::sdk_init();
//! # assert!(confirm_send("TRX...", "1", "0.1").unwrap_err().is_stopped());
//! ```

// For maintainers of this module; none of this is the app's concern.
//
// This module is compiled into every app, so it holds as little code as it
// can: a layout puts its arguments into the `crate::traits::ui` request and
// makes one `UiV1` call. Anything with behaviour — streaming, the menu, the
// progress count, every default — is in the firmware: `core/embed/api` (which
// runs on the app's task) or core. The limits are checked here as well, so that an app
// gets an `Err` it can see rather than being stopped by core.
//
// One type per request, from the app to core. The request crosses the `UiV1`
// vtable as is, `core/embed/api` serializes that same value, and core reads it
// archived. Core runs the review's menu itself and replies once.
//
// So a new answer to a review means an `Answer` variant and its arm in core; a
// new layout means a `traits::ui` type and its `TrezorUiEnumV1` variant, an arm in
// core's dispatch, and the layout's function here. A `text_source` field
// crosses as its length, and core pulls the text from the app's source while
// the person pages.
//
// ButtonRequests: the app names the step and nothing else. Core prefixes the
// app's identity, its image ID (`testapp.trezor.io`), and adds the `/menu` and
// `/details` suffixes, the `ButtonRequestType`, page counts, and whether a
// repeat is a new step.
//
// Layout: the public surface is this file plus one private module per layout
// (`review`, `summary`, `verify`, `done`, `progress`), one for the facts they
// show (`field`), and the wire call they share (`call`). A public file holds
// only what an app may use — the layout's function and the types an app names
// — so that reading a public file is reading the API.
//
// A layout file is dull on purpose: arguments in, one answer out, the wire
// call in between. Anything cleverer belongs in the firmware, not here.
// Each layout's own example lives on its function, where rustdoc shows it; the
// private modules' `//!` docs are for maintainers. The re-exports below are
// grouped by rustfmt (`group_imports`), so do not try to arrange them by hand.
mod call;
mod done;
mod field;
mod progress;
mod review;
mod summary;
mod verify;

pub use done::done;
pub use field::{Field, TextSource};
pub use progress::{Progress, progress};
pub use review::{Details, Extra, Review, review};
pub use summary::{Summary, summary};
pub use verify::{verify_address, verify_pubkey};
