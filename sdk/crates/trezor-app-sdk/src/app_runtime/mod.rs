use stabby::str::Str;

use crate::debug;
use crate::traits::ApiVariant as ApiVersion;
use crate::traits::crypto::StaticCryptoV1;
use crate::traits::syslog::StaticSyslogV1;
use crate::traits::trezor_v1::{TrezorApiV1Dyn as _, TrezorApiV1Struct};
use crate::traits::ui::StaticUiV1;
use crate::traits::wire::StaticWireV1;

// the app-facing API, re-exported at the crate root
pub(crate) mod codec;
pub mod crypto;
/// The SDK's [`Error`](error::Error) type and helpers to add context to results.
pub mod error;
#[cfg(feature = "high_trust")]
pub mod high_trust;
pub mod log;
pub(crate) mod print;
/// The runtime hooks of a standalone app binary.
#[cfg(feature = "standalone")]
pub mod standalone;
/// Small helpers, such as [`util::Timeout`].
pub mod util;
pub(crate) mod wire;

static API: spin::Once<&'static TrezorApiV1Struct> = spin::Once::new();

const API_VERSION: u32 = 1;

/// Runs the app: stores Core's API, calls `handler` and exits the task.
///
/// Call this from the app's entry point, on the applet task, after Core has
/// prepared the task's heap and IPC inbox. A standalone app gets this from
/// `#[trezor_app_sdk::app]`; a built-in app calls it from the entry point its
/// descriptor registers. Never call it on Core's own task.
pub fn run(
    api_get: crate::traits::ApiGetter,
    handler: impl FnOnce() -> crate::error::Result<()>,
) -> ! {
    init(api_get);

    match handler() {
        Ok(()) => system_exit(),
        // a stop requested by Core is a normal exit
        Err(e) if e.is_stopped() => system_exit(),
        Err(e) => {
            let mut error_buf = [0u8; 256];
            let mut writer = crate::util::SliceWriter::new(&mut error_buf);
            _ = ufmt::uwrite!(writer, "{}", e);
            crate::error!("{}", writer.as_ref());
            system_exit_error("Error", writer.as_ref(), "");
        }
    }
}

/// Stores the API Core hands to the app. Only the first call counts.
pub(crate) fn init(api_get: crate::traits::ApiGetter) {
    match api_get(API_VERSION) {
        ApiVersion::V1(api) => {
            API.call_once(|| api);
        }
    }

    debug!(
        "Applet main entry point called, API version: {}",
        API_VERSION
    );
}

pub(crate) fn get_api_or_die() -> &'static TrezorApiV1Struct {
    API.get().expect("API not initialized")
}

pub(crate) fn systick_ms() -> u32 {
    get_api_or_die().api.systick_ms()
}

pub(crate) fn sleep(timeout_ms: u32) {
    get_api_or_die().api.sleep(timeout_ms);
}

pub(crate) fn try_get_syslog() -> Option<StaticSyslogV1> {
    API.get().map(|api| api.syslog)
}

/// Local, no-IPC crypto vtable (hashing, signature verification, `base58*`) —
/// see [`crate::traits::crypto::CryptoV1`].
pub(crate) fn get_crypto_or_die() -> StaticCryptoV1 {
    get_api_or_die().crypto
}

pub(crate) fn get_wire_or_die() -> StaticWireV1 {
    get_api_or_die().wire
}

/// UI/progress vtable — see [`crate::traits::ui::UiV1`].
pub(crate) fn get_ui_or_die() -> StaticUiV1 {
    get_api_or_die().ui
}

/// Terminates the app normally.
pub(crate) fn system_exit() -> ! {
    get_api_or_die().api.system_exit()
}

/// Terminates the app, showing an error screen with `title`/`message`/`footer`.
pub(crate) fn system_exit_error(title: &str, message: &str, footer: &str) -> ! {
    get_api_or_die()
        .api
        .system_exit_error(Str::from(title), Str::from(message), Str::from(footer))
}

/// Terminates the app after an unrecoverable (e.g. panic) failure.
pub(crate) fn system_exit_fatal(message: &str, file: &str, line: u32) -> ! {
    get_api_or_die()
        .api
        .system_exit_fatal(Str::from(message), Str::from(file), line)
}
