//! The end of the flow. The public docs live on [`done`].

use crate::traits::ui::{DoneRequest, TrezorUiEnumV1};
use crate::ui::call::call;

/// Tells the person the flow is finished, such as "Transaction signed"; the
/// screen goes away by itself.
///
/// - `step`: the [step name](crate::ui#step-names), such as `"signed"`.
/// - `text`: what the screen says.
///
/// Returns nothing: if Core asks the app to stop meanwhile, the app's next
/// call returns [`Error::Stopped`](crate::Error::Stopped).
///
/// # Example
///
/// ```
/// use trezor_app_sdk::{Result, ui, wire_send};
///
/// const MSG_SIGNATURE: u16 = 3;
///
/// fn finish(signature: &[u8]) -> Result<()> {
///     ui::done("signed", "Transaction signed");
///     wire_send(MSG_SIGNATURE, signature)
/// }
/// # trezor_app_sdk::mock::sdk_init();
/// # assert!(finish(&[0; 64]).is_err());
/// ```
pub fn done(step: &str, text: &str) {
    let request = DoneRequest {
        step: step.into(),
        text: text.into(),
    };
    let _ = call(TrezorUiEnumV1::Done(request));
}
