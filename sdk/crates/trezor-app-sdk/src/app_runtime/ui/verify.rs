//! The person's own address or public key. The public docs live on
//! [`verify_address`] and [`verify_pubkey`].
//!
//! Both send one request, and Core draws the whole flow around it: the value,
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
/// for the answer. Core adds the QR code, the account and path, and the
/// "does not match" and "confirmed" screens. Multisig addresses are not
/// supported yet.
///
/// - `step`: the [step name](crate::ui#step-names), such as `"address"`.
/// - `address`: the address, as the host shows it.
/// - `account`: the account's name, such as `"TRX #1"`.
/// - `path`: the derivation path, such as `"m/44'/195'/0'/0/0"`.
///
/// # Errors
///
/// [`Error::Cancelled`](crate::Error::Cancelled) if it does not match or the
/// person refuses; see [errors](crate::ui#errors).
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

/// Shows the person a public key of theirs to check against the host, and
/// waits for the answer, like [`verify_address`].
///
/// - `step`: the [step name](crate::ui#step-names), such as `"pubkey"`.
/// - `pubkey`: the public key, as the host shows it.
/// - `account`: the account's name, such as `"TRX #1"`.
/// - `path`: the derivation path, such as `"m/44'/195'/0'"`.
///
/// # Errors
///
/// [`Error::Cancelled`](crate::Error::Cancelled) if it does not match or the
/// person refuses; see [errors](crate::ui#errors).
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
// a request of its own: Core shows a key unchunked, with its own ButtonRequest
// type
pub fn verify_pubkey(
    step: &str,
    pubkey: &str,
    account: Option<&str>,
    path: Option<&str>,
) -> Result<()> {
    verify(TrezorUiEnumV1::VerifyPubkey, step, pubkey, account, path)
}
