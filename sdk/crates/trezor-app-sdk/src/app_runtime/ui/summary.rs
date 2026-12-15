//! The last yes before signing a transfer, in the shape of Core's own summary.
//! The public docs live on [`summary`] and [`Summary`].

use alloc::vec::Vec;

use crate::ui::{Extra, Field, review};
use crate::{Error, Result};

/// The summary of a transfer, as the last yes before the app signs: a
/// [`review`] of its amount and fee, with the account and the fee's details as
/// extras, answered by [`Summary::confirm_strong`].
///
/// It needs an amount, a fee or both; with neither, the answer is
/// [`Error::DataError`].
///
/// # Example
///
/// ```
/// use trezor_app_sdk::ui::{self, Field};
///
/// fn confirm_send(amount: &str, fee: &str, path: &str) -> trezor_app_sdk::Result<()> {
///     let account = [Field::text("Derivation path", path)];
///     let fee_details = [Field::text("Energy", "65,000")];
///     ui::summary("summary", "Send")
///         .amount("Amount", amount, "TRX")
///         .fee("Fee limit", fee, "TRX")
///         .account("Account info", &account)
///         .fee_info("Fee info", &fee_details)
///         .confirm_strong()
/// }
/// # trezor_app_sdk::mock::sdk_init();
/// # assert!(confirm_send("1", "0.1", "m/44'/195'/0'/0/0").unwrap_err().is_stopped());
/// ```
pub fn summary<'a>(step: &'a str, title: &'a str) -> Summary<'a> {
    Summary {
        step,
        title,
        amount: None,
        fee: None,
        account: None,
        fee_info: None,
    }
}

/// A transfer's summary, built by [`summary`]. Nothing is shown until
/// [`confirm_strong`](Summary::confirm_strong) is called.
#[must_use = "a summary shows nothing until `confirm_strong` is called"]
pub struct Summary<'a> {
    step: &'a str,
    title: &'a str,
    amount: Option<Field<'a>>,
    fee: Option<Field<'a>>,
    account: Option<Extra<'a>>,
    fee_info: Option<Extra<'a>>,
}

impl<'a> Summary<'a> {
    /// The amount that leaves: its label, its number and its ticker, as
    /// [`Field::amount`](Field#method.amount) takes them.
    pub fn amount(mut self, label: &'a str, value: &'a str, ticker: &'a str) -> Self {
        self.amount = Some(Field::amount(label, value, ticker));
        self
    }

    /// The fee: its label (`"Fee"`, `"Maximum fee"`, `"Fee limit"`), its
    /// number and its ticker.
    pub fn fee(mut self, label: &'a str, value: &'a str, ticker: &'a str) -> Self {
        self.fee = Some(Field::amount(label, value, ticker));
        self
    }

    /// The account the transfer is signed from, offered in the menu under
    /// `title`. With no facts it is not offered.
    pub fn account(mut self, title: &'a str, fields: &'a [Field<'a>]) -> Self {
        self.account = Some(Extra::new(title, fields));
        self
    }

    /// The fee's details (a gas limit, a fee rate), offered in the menu under
    /// `title`. With no facts it is not offered.
    pub fn fee_info(mut self, title: &'a str, fields: &'a [Field<'a>]) -> Self {
        self.fee_info = Some(Extra::new(title, fields));
        self
    }

    /// Shows the summary and waits for a deliberate yes, drawn as a hold where the
    /// model has one.
    ///
    /// # Errors
    ///
    /// [`Error::Cancelled`](crate::Error::Cancelled) if the person refuses; see
    /// [errors](crate::ui#errors).
    pub fn confirm_strong(self) -> Result<()> {
        let facts: Vec<Field<'a>> = [self.amount, self.fee].into_iter().flatten().collect();
        if facts.is_empty() {
            return Err(Error::DataError("a summary needs an amount or a fee"));
        }
        let extras: Vec<Extra<'a>> = [self.account, self.fee_info]
            .into_iter()
            .flatten()
            .collect();
        review(self.step, self.title, &facts)
            .extras(&extras)
            .confirm_strong()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_summary_with_neither_amount_nor_fee_is_refused() {
        assert!(matches!(
            summary("summary", "Send").confirm_strong(),
            Err(Error::DataError("a summary needs an amount or a fee"))
        ));
    }
}
