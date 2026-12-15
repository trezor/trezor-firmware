//! The person's own address or public key. The public docs live on
//! [`verify_address`] and [`verify_pubkey`].
//!
//! Both send one request, and core draws the whole flow around it: the value,
//! its QR code, the account and path, the "does not match" screen and the
//! "confirmed" message. The app sees one answer.

use crate::Result;
use crate::traits::ui::{TrezorUiEnumV1, VerifyRequest};
use crate::ui::call::{call, confirmed};

/// The request both verifications send; `variant` says which value it is.
fn verify<'a>(
    variant: fn(VerifyRequest<'a>) -> TrezorUiEnumV1<'a>,
    step: &'a str,
    value: &'a str,
    account: Option<&'a str>,
    path: Option<&'a str>,
) -> Result<()> {
    confirmed(call(variant(VerifyRequest {
        step: step.into(),
        value: value.into(),
        account: account.into(),
        path: path.into(),
    }))?)
}

/// Shows the person an address of theirs to check against the host, and waits
/// for the answer.
///
/// Core adds the QR code, the account and path, the "does not match" screen and
/// the "confirmed" message, as core's own `show_address` does.
///
/// - `step` — the step name, relative to the app, such as `"address"`; see
///   [step names](crate::ui#step-names).
/// - `address` — the address, as the host will show it.
/// - `account` — the account's name, such as `"TRX #1"`.
/// - `path` — the derivation path.
///
/// A multisig address cannot be verified yet: the request has no slot for the
/// cosigners' xpubs, which core's `show_address` shows.
///
/// `Ok(())`: it matches. `Err(`[`crate::Error::Cancelled`]`)`: it does not, or
/// the person refused.
///
/// # Errors
///
/// See [errors](crate::ui#errors).
///
/// # Example
///
/// ```
/// use trezor_app_sdk::ui;
///
/// fn verify(
///     address: &str,
///     account_name: &str,
///     path: &str,
/// ) -> trezor_app_sdk::Result<()> {
///     ui::verify_address("address", address, Some(account_name), Some(path))
/// }
/// # trezor_app_sdk::mock::sdk_init();
/// # assert!(verify("TRX...", "TRX #1", "m/44'/195'/0'/0/0").unwrap_err().is_stopped());
/// ```
pub fn verify_address(
    step: &str,
    address: &str,
    account: Option<&str>,
    path: Option<&str>,
) -> Result<()> {
    verify(TrezorUiEnumV1::VerifyAddress, step, address, account, path)
}

/// Shows the person a public key of theirs to check against the host, and waits
/// for the answer.
///
/// The same as [`verify_address`] for a key. A title alone cannot turn an
/// address screen into a key screen: a key goes out with its own
/// ButtonRequest type and is not split into chunks, as core's own `show_pubkey`
/// does it.
///
/// - `step` — the step name, relative to the app, such as `"pubkey"`; see
///   [step names](crate::ui#step-names).
/// - `pubkey` — the public key, as the host will show it.
/// - `account` — the account's name, such as `"TRX #1"`.
/// - `path` — the derivation path.
///
/// `Ok(())`: it matches. `Err(`[`crate::Error::Cancelled`]`)`: it does not, or
/// the person refused.
///
/// # Errors
///
/// See [errors](crate::ui#errors).
///
/// # Example
///
/// ```
/// use trezor_app_sdk::ui;
///
/// fn verify(
///     xpub: &str,
///     account_name: &str,
///     path: &str,
/// ) -> trezor_app_sdk::Result<()> {
///     ui::verify_pubkey("pubkey", xpub, Some(account_name), Some(path))
/// }
/// # trezor_app_sdk::mock::sdk_init();
/// # assert!(verify("xpub...", "TRX #1", "m/44'/195'/0'").unwrap_err().is_stopped());
/// ```
pub fn verify_pubkey(
    step: &str,
    pubkey: &str,
    account: Option<&str>,
    path: Option<&str>,
) -> Result<()> {
    verify(TrezorUiEnumV1::VerifyPubkey, step, pubkey, account, path)
}
