//! Asking for a yes. The public docs live on [`review`], [`Review`] and
//! [`Extra`].
//!
//! A review is a set of facts the person reads before answering, with extras
//! they can open from its menu. Nothing is shown until the review is answered,
//! so a `Review` that is never answered is a mistake.

use crate::structs::Slice;
use crate::traits::ui::{Answer, ReviewRequest, TrezorUiEnumV1, WireExtra};
use crate::ui::Field;
use crate::ui::call::{Decision, call, confirmed};
use crate::ui::field::check_fields;
use crate::{Error, Result};

/// Facts the person can open from a review's menu under a label, see
/// [`Review::extras`].
///
/// An extra with no facts is not offered, so one built from an `Option` drops
/// out when the value is missing:
///
/// ```
/// use trezor_app_sdk::ui::{Extra, Field};
///
/// let refund = Some("TQ9JfxgJ9JBz4GZ4MRDrjJeBdA6Mx5yYhq");
/// let refund = refund.map(|address| Field::address("Refund address", address));
/// let extra = Extra::new("Refund", refund.as_slice());
/// ```
///
/// A [`text_source`](Field::text_source) field may not sit in an extra: the
/// person can open it again, and its text would be read again.
pub type Extra<'a> = WireExtra<'a>;

impl<'a> Extra<'a> {
    /// The menu entry `label`, also the heading of the screen it opens, and the
    /// facts shown there.
    ///
    /// # Example
    ///
    /// ```
    /// use trezor_app_sdk::ui::{Extra, Field};
    ///
    /// let account = [
    ///     Field::text("Account", "TRX #1"),
    ///     Field::text("Derivation path", "m/44'/195'/0'/0/0"),
    /// ];
    /// let info = Extra::new("Account info", &account);
    /// ```
    pub fn new(label: &'a str, fields: &'a [Field<'a>]) -> Self {
        Self {
            label: label.into(),
            fields: Slice::new(fields),
        }
    }
}

/// Refuses what Core cannot draw for `answer`, before anything is sent: a
/// review with no facts, more offered extras than its menu has room for, too
/// many `text_source` fields in one list of facts, or a `text_source` field in
/// an extra.
///
/// An extra with no facts is not offered, so it does not count; Core drops it.
fn check_request(fields: &[Field<'_>], extras: &[Extra<'_>], answer: Answer) -> Result<()> {
    if fields.is_empty() {
        return Err(Error::DataError("a review needs a fact"));
    }
    let offered = extras
        .iter()
        .map(|extra| extra.fields.as_slice())
        .filter(|fields| !fields.is_empty());
    if offered.clone().count() > answer.max_extras() {
        return Err(Error::DataError("more extras than the menu has room for"));
    }
    check_fields(fields)?;
    for fields in offered {
        check_fields(fields)?;
        if fields.iter().any(|field| field.is_streamed()) {
            return Err(Error::DataError("a streamed field cannot be in an extra"));
        }
    }
    Ok(())
}

/// A review of `fields`, the facts the person reads before answering. Nothing is
/// shown until it is answered by [`Review::confirm`], [`Review::confirm_strong`],
/// [`Review::confirm_danger`] or [`Review::details`].
///
/// - `step`: the [step name](crate::ui#step-names), such as `"send"`.
/// - `title`: the heading, such as `"Send"`.
/// - `fields`: the facts, in the order shown; Core pages through them.
///
/// # Example
///
/// ```
/// use trezor_app_sdk::ui::{self, Field};
///
/// fn confirm_delegate(receiver: &str) -> trezor_app_sdk::Result<()> {
///     ui::review(
///         "delegate",
///         "Delegate",
///         &[
///             Field::address("Recipient", receiver),
///             Field::amount("Amount", "1,000", "TRX"),
///             Field::text("Resource", "Energy"),
///         ],
///     )
///     .confirm()
/// }
/// # trezor_app_sdk::mock::sdk_init();
/// # assert!(confirm_delegate("TRX...").unwrap_err().is_stopped());
/// ```
pub fn review<'a>(step: &'a str, title: &'a str, fields: &'a [Field<'a>]) -> Review<'a> {
    Review {
        step,
        title,
        fields,
        extras: &[],
    }
}

/// The answer to [`Review::details`]. Refusing is
/// [`Error::Cancelled`](crate::Error::Cancelled).
#[derive(Copy, Clone, PartialEq, Eq)]
pub enum Details {
    /// The person wants to see the details.
    Show,
    /// The person accepts without seeing them.
    Skip,
}

/// A review waiting for its answer: the facts, and the extras offered beside
/// them. See [`review`].
#[must_use = "a review shows nothing until it is answered"]
pub struct Review<'a> {
    step: &'a str,
    title: &'a str,
    fields: &'a [Field<'a>],
    extras: &'a [Extra<'a>],
}

impl<'a> Review<'a> {
    /// Facts the person can open from the review's menu and come back from, such
    /// as the account a payment comes from. Replaces any extras set before.
    ///
    /// The menu holds six entries: the way out, "Show all" of
    /// [`details`](Review::details), and the extras. So
    /// [`confirm`](Review::confirm) and [`confirm_strong`](Review::confirm_strong)
    /// take up to five extras, `details` four, and
    /// [`confirm_danger`](Review::confirm_danger) none. More is
    /// [`Error::DataError`](crate::Error::DataError); an extra with no facts does
    /// not count.
    ///
    /// # Example
    ///
    /// ```
    /// use trezor_app_sdk::ui::{self, Extra, Field};
    ///
    /// fn confirm_send(recipient: &str, account_name: &str, path: &str) -> trezor_app_sdk::Result<()> {
    ///     let account = [
    ///         Field::text("Account", account_name),
    ///         Field::text("Derivation path", path),
    ///     ];
    ///     ui::review("send", "Send", &[Field::address("Recipient", recipient)])
    ///         .extras(&[Extra::new("Account info", &account)])
    ///         .confirm()
    /// }
    /// # trezor_app_sdk::mock::sdk_init();
    /// # assert!(confirm_send("TRX...", "TRX #1", "m/44'/195'/0'/0/0").unwrap_err().is_stopped());
    /// ```
    pub fn extras(mut self, extras: &'a [Extra<'a>]) -> Self {
        self.extras = extras;
        self
    }

    /// Shows the review and waits for a yes: a tap, drawn as a step on the way
    /// ("Continue") rather than as the final decision.
    ///
    /// # Errors
    ///
    /// [`Error::Cancelled`](crate::Error::Cancelled) if the person refuses; see
    /// [errors](crate::ui#errors).
    ///
    /// # Example
    ///
    /// ```
    /// use trezor_app_sdk::ui::{self, Field};
    ///
    /// fn confirm_claim(owner: &str) -> trezor_app_sdk::Result<()> {
    ///     ui::review(
    ///         "claim/owner",
    ///         "Claim",
    ///         &[
    ///             Field::warning("This address is not yours."),
    ///             Field::address("Owner address", owner),
    ///         ],
    ///     )
    ///     .confirm()
    /// }
    /// # trezor_app_sdk::mock::sdk_init();
    /// # assert!(confirm_claim("TRX...").unwrap_err().is_stopped());
    /// ```
    pub fn confirm(self) -> Result<()> {
        confirmed(self.send(Answer::Confirm)?)
    }

    /// Shows the review and waits for a deliberate yes, drawn as a hold where the
    /// model has one: the confirmation before the app signs or acts. For a
    /// transfer's amount and fee, use [`summary`](crate::ui::summary).
    ///
    /// # Errors
    ///
    /// [`Error::Cancelled`](crate::Error::Cancelled) if the person refuses; see
    /// [errors](crate::ui#errors).
    ///
    /// # Example
    ///
    /// ```
    /// use trezor_app_sdk::ui::{self, Field};
    ///
    /// fn confirm_vote(candidate: &str) -> trezor_app_sdk::Result<()> {
    ///     ui::review("vote", "Vote", &[Field::address("Candidate", candidate)]).confirm_strong()
    /// }
    /// # trezor_app_sdk::mock::sdk_init();
    /// # assert!(confirm_vote("TRX...").unwrap_err().is_stopped());
    /// ```
    pub fn confirm_strong(self) -> Result<()> {
        confirmed(self.send(Answer::Strong)?)
    }

    /// Shows the review as a danger: refusing is the default, and going on takes a
    /// deliberate detour. The facts say what is risky, usually a
    /// [`Field::note`](Field#method.note) and the value it concerns. Takes no
    /// extras.
    ///
    /// # Errors
    ///
    /// [`Error::Cancelled`](crate::Error::Cancelled) if the person refuses; see
    /// [errors](crate::ui#errors).
    ///
    /// # Example
    ///
    /// ```
    /// use trezor_app_sdk::ui::{self, Field};
    ///
    /// fn warn_unknown_contract(contract_address: &str) -> trezor_app_sdk::Result<()> {
    ///     ui::review(
    ///         "unknown_contract",
    ///         "Important",
    ///         &[
    ///             Field::note("This contract is unknown. Continue only if you trust it."),
    ///             Field::address("Contract", contract_address),
    ///         ],
    ///     )
    ///     .confirm_danger()
    /// }
    /// # trezor_app_sdk::mock::sdk_init();
    /// # assert!(warn_unknown_contract("TRX...").unwrap_err().is_stopped());
    /// ```
    pub fn confirm_danger(self) -> Result<()> {
        confirmed(self.send(Answer::Danger)?)
    }

    /// Shows the review with "Show all" in its menu and waits for the answer:
    /// [`Details::Show`] if the person asks for the details, [`Details::Skip`] if
    /// they confirm without them.
    ///
    /// # Errors
    ///
    /// [`Error::Cancelled`](crate::Error::Cancelled) if the person refuses; see
    /// [errors](crate::ui#errors).
    ///
    /// # Example
    ///
    /// ```
    /// use trezor_app_sdk::ui::{self, Details, Field};
    ///
    /// fn confirm_typed_data(primary_type: &str, keys_summary: &str) -> trezor_app_sdk::Result<()> {
    ///     let facts = [
    ///         Field::text("Type", primary_type),
    ///         Field::text("Contains", keys_summary),
    ///     ];
    ///     match ui::review("typed_data/message", "Confirm message", &facts).details()? {
    ///         Details::Show => { /* one review per member */ }
    ///         Details::Skip => {}
    ///     }
    ///     Ok(())
    /// }
    /// # trezor_app_sdk::mock::sdk_init();
    /// # assert!(confirm_typed_data("Mail", "from, to").unwrap_err().is_stopped());
    /// ```
    pub fn details(self) -> Result<Details> {
        match self.send(Answer::Details)? {
            Decision::ShowDetails => Ok(Details::Show),
            Decision::Confirmed => Ok(Details::Skip),
        }
    }

    /// The request this review sends for `answer`, once the app's mistakes
    /// are refused.
    fn request(&self, answer: Answer) -> Result<ReviewRequest<'a>> {
        check_request(self.fields, self.extras, answer)?;
        Ok(ReviewRequest {
            step: self.step.into(),
            title: self.title.into(),
            fields: Slice::new(self.fields),
            extras: Slice::new(self.extras),
            answer,
        })
    }

    fn send(self, answer: Answer) -> Result<Decision> {
        call(TrezorUiEnumV1::Review(self.request(answer)?))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Six extras, the first `count` of them offered and the rest empty.
    fn offered<'a>(facts: &'a [Field<'a>], count: usize) -> [Extra<'a>; 6] {
        core::array::from_fn(|i| {
            if i < count {
                Extra::new("extra", facts)
            } else {
                Extra::new("empty", &[])
            }
        })
    }

    #[test]
    fn the_extras_are_passed_through_as_built() {
        let facts = [Field::text("a", "b")];
        let extras = [Extra::new("one", &facts), Extra::new("two", &facts)];
        let request = review("step", "title", &facts)
            .extras(&extras)
            .request(Answer::Confirm)
            .unwrap();
        let wire = request.extras.as_slice();
        assert_eq!(wire.len(), 2);
        assert_eq!(wire[0].label.as_str(), "one");
        assert_eq!(wire[1].label.as_str(), "two");
        assert_eq!(wire[0].fields.len(), 1);
    }

    #[test]
    fn each_answer_has_its_own_room_for_extras() {
        let facts = [Field::text("a", "b")];
        for (answer, room) in [
            (Answer::Confirm, 5),
            (Answer::Strong, 5),
            (Answer::Details, 4),
            (Answer::Danger, 0),
        ] {
            let fits = offered(&facts, room);
            assert!(
                review("s", "t", &facts)
                    .extras(&fits)
                    .request(answer)
                    .is_ok()
            );
            let more = offered(&facts, room + 1);
            assert!(matches!(
                review("s", "t", &facts).extras(&more).request(answer),
                Err(Error::DataError("more extras than the menu has room for"))
            ));
        }
    }

    #[test]
    fn a_review_with_no_facts_is_refused() {
        assert!(matches!(
            review("s", "t", &[]).request(Answer::Confirm),
            Err(Error::DataError("a review needs a fact"))
        ));
    }

    #[test]
    fn an_empty_extra_does_not_count() {
        let facts = [Field::text("a", "b")];
        let extras = offered(&facts, 0);
        assert!(
            review("s", "t", &facts)
                .extras(&extras)
                .request(Answer::Danger)
                .is_ok()
        );
    }

    use crate::ui::TextSource;

    /// A source with nothing to say; the tests only build requests.
    struct Silent;

    impl TextSource for Silent {
        fn read(&self, _offset: u32, _buf: &mut [u8]) -> Result<()> {
            Ok(())
        }
    }

    #[test]
    fn a_review_holds_at_most_one_text_source() {
        let one = [Field::text_source("a", 1, &Silent), Field::text("b", "c")];
        assert!(review("s", "t", &one).request(Answer::Confirm).is_ok());
        let two = [
            Field::text_source("a", 1, &Silent),
            Field::text_source("b", 1, &Silent),
        ];
        assert!(matches!(
            review("s", "t", &two).request(Answer::Confirm),
            Err(Error::DataError("too many streamed fields"))
        ));
    }

    #[test]
    fn a_text_source_in_an_extra_is_refused() {
        let facts = [Field::text("a", "b")];
        let stream = [Field::text_source("stream", 8, &Silent)];
        assert!(matches!(
            review("s", "t", &facts)
                .extras(&[Extra::new("extra", &stream)])
                .request(Answer::Confirm),
            Err(Error::DataError("a streamed field cannot be in an extra"))
        ));
    }
}
