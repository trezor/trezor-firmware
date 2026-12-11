// SPDX-FileCopyrightText: 2026 SatoshiLabs
// SPDX-License-Identifier: LGPL-3.0-only WITH LGPL-3.0-linking-exception

//! The end of the flow. The public docs live on [`done`].

use crate::traits::ui::{DoneRequest, TrezorUiEnumV1};
use crate::ui::call::call;

/// Tells the person the flow is finished, such as "Transaction signed".
///
/// Returns when the screen goes away, by itself after a timeout on every
/// model. It takes a step name, so hosts and tests can see it.
///
/// - `step` — the step name, relative to the app, such as `"signed"`; see
///   [step names](crate::ui#step-names).
/// - `text` — what the screen says.
///
/// There is nothing to refuse, so nothing to return. A stop from core is not
/// lost: it sticks, and the app's next call, such as sending its response,
/// returns [`Error::Stopped`](crate::Error::Stopped).
///
/// # Example
///
/// ```no_run
/// use trezor_app_sdk::ui;
///
/// fn sign() -> trezor_app_sdk::Result<u8> {
///     let signature = 0u8;
///     ui::done("signed", "Transaction signed");
///     Ok(signature)
/// }
/// ```
pub fn done(step: &str, text: &str) {
    let request = DoneRequest {
        step: step.into(),
        text: text.into(),
    };
    let _ = call(TrezorUiEnumV1::Done(request));
}
