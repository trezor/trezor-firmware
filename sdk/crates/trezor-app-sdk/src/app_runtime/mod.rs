// SPDX-FileCopyrightText: 2026 SatoshiLabs
// SPDX-License-Identifier: LGPL-3.0-only WITH LGPL-3.0-linking-exception

use stabby::str::Str;

use crate::debug;
use crate::traits::ApiVariant as ApiVersion;
use crate::traits::crypto::StaticCryptoV1;
use crate::traits::syslog::StaticSyslogV1;
use crate::traits::trezor_v1::{TrezorApiV1Dyn as _, TrezorApiV1Struct};
use crate::traits::ui::StaticUiV1;
use crate::traits::wire::StaticWireV1;

/// The global allocator, backed by the heap Core gives the app.
pub mod allocator;

// the app-facing API, re-exported at the crate root
pub(crate) mod codec;
pub mod crypto;
/// The SDK's [`Error`](error::Error) type and helpers to add context to results.
pub mod error;
#[cfg(feature = "high_trust")]
pub mod high_trust;
pub mod log;
pub(crate) mod print;
pub mod ui;
/// Small helpers, such as [`util::Timeout`].
pub mod util;
pub(crate) mod wire;

static API: spin::Once<&'static TrezorApiV1Struct> = spin::Once::new();

const API_VERSION: u32 = 1;

/// The app's entry point, implemented by the app as
/// `#[trezor_app_sdk::app] fn app() -> Result<()>`.
///
/// The app keeps it in its unit tests too: the `test` feature brings none.
#[eii]
pub fn app() -> crate::error::Result<()>;

/// The SDK's own implementation, so its unit tests and doctests link without
/// an app.
#[cfg(any(test, feature = "test_app"))]
#[app]
fn app_test_impl() -> crate::error::Result<()> {
    // tests never run the app, so a call is a bug in the test
    panic!("App item called from test suite")
}

/// This app's entry point — but not the first thing to run on its task.
///
/// Core starts the task in `coreapp_app_entry` (`core/embed/api/src/lib.rs`)
/// and passes this function to it. Before calling in here Core points its
/// global allocator at this app's heap region and registers this app's
/// `WireV1` inbox, sized from the `ipc-buffer-size` the app declared in its
/// manifest. So the heap behind [`allocator::RedirAllocator`] is already live
/// on entry and the wire is already usable; an app may allocate as soon as
/// `API` below is populated — the very first statement.
#[unsafe(no_mangle)]
pub extern "C" fn applet_main(api_get: crate::traits::ApiGetter) -> core::ffi::c_int {
    init(api_get);

    match app() {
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
    // `init` runs before any app code; without the API the app can't even
    // exit cleanly, so there is nobody to return an error to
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

// - emulator debug builds link the prebuilt `core`, built with unwinding, so
//   the app's `.so` needs these two, or Core's `dlopen` fails
// - never called: apps build with `panic = "abort"`
#[cfg(all(
    feature = "debug",
    not(feature = "test"),
    feature = "nightly",
    not(target_os = "none")
))]
#[lang = "eh_personality"]
fn eh_personality() -> ! {
    loop {
        core::hint::spin_loop()
    }
}

#[cfg(all(
    feature = "debug",
    not(feature = "test"),
    feature = "nightly",
    not(target_os = "none")
))]
#[unsafe(no_mangle)]
unsafe extern "C" fn _Unwind_Resume() {
    unsafe { core::hint::unreachable_unchecked() };
}

#[cfg(all(feature = "debug", not(feature = "test")))]
#[panic_handler]
fn panic_handler(info: &core::panic::PanicInfo<'_>) -> ! {
    let msg = info.message().as_str().unwrap_or("PANIC");
    let (file, line) = info
        .location()
        .map(|loc| {
            let file = loc.file();
            let file_short = file.rsplit('/').next().unwrap_or(file);
            (file_short, loc.line())
        })
        .unwrap_or(("<unknown>", 0));
    system_exit_fatal(msg, file, line);
}
