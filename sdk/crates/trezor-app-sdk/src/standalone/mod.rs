//! Entry point and Rust runtime hooks for standalone app binaries, i.e.
//! apps loaded from an image rather than linked into firmware.

use crate::Result;
use crate::traits::ApiGetter;

/// Allocates from the heap Core gives the app.
pub mod allocator;

/// The app's entry point, implemented by the app as
/// `#[trezor_app_sdk::app] fn app() -> Result<()>`.
///
/// The `test` feature implements it already, so an app leaves its own out
/// when it enables `test`, e.g. with `#[cfg(not(feature = "test"))]`.
#[eii]
pub fn app() -> Result<()>;

/// The `test` feature's implementation, so unit tests and doctests link
/// without an app.
#[cfg(any(test, doctest, feature = "test"))]
#[app]
fn app_test_impl() -> Result<()> {
    panic!("App item called from test suite")
}

/// Standalone entry point for apps using `#[trezor_app_sdk::app]`.
#[unsafe(no_mangle)]
pub extern "C" fn applet_main(api_get: ApiGetter) -> core::ffi::c_int {
    crate::run(api_get, app)
}

#[cfg(all(feature = "debug", not(feature = "test"), feature = "nightly"))]
#[lang = "eh_personality"]
fn eh_personality() -> ! {
    loop {}
}

#[cfg(all(feature = "debug", not(feature = "test"), feature = "nightly"))]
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
    crate::app_runtime::system_exit_fatal(msg, file, line);
}
