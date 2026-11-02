#![cfg_attr(not(test), no_std)]
#![cfg_attr(not(target_os = "none"), feature(thread_local))]
// Every app API function crosses the app ABI boundary
#![deny(improper_ctypes_definitions)]

use rtl::fatal_error;
use trezor_app_sdk::traits::{ApiGetter, ApiVariant};

extern crate alloc;

pub mod allocator;
mod app_state;
mod crypto;
pub mod crypto_ipc;
mod high_trust;
pub mod structs;
mod syslog;
#[cfg(test)]
mod tests_wire_fixtures;
mod ui;
mod v1;
mod wire;

// The API getter handed to every loaded app, by `coreapp_app_entry` below.
// `extern "C"` for the app ABI boundary; apps only get its address, so the
// symbol stays private.
extern "C" fn coreapp_api_get(version: u32) -> ApiVariant {
    if version != 1 {
        fatal_error!("Unsupported API version");
    }
    ApiVariant::V1(&v1::TREZOR_API_V1)
}

// The entry point a newly loaded app's task is started on, instead of the
// app's own `applet_main`. The loader (`core/embed/io/app_arena/*/
// app_loader.c`, via `coreapp_get_app_entry()`) schedules *this* function
// and passes it the app's launch arguments ([`io::AppArgs`]), including
// `applet_main`, so Core gets to run on the app's task before the app does.
//
// The point of the inversion is the app's [`app_state::AppState`]: it lives
// in this function's frame on the app's own stack, for as long as
// `applet_main` runs, and has to be in place before the app executes a single
// instruction — the app's `#[global_allocator]` forwards every allocation
// over the API vtable to the allocator in that state.
//
// The launch arguments are copied onto the app's stack (or into its data
// area on the emulator), so no syscall is needed to query them.
//
// C only ever takes its address: `core/embed/sys/task/*/coreapp.c` declares
// this as `extern int coreapp_app_entry(const void* args)` and never calls
// it, so the declared C parameter type does not need to match the real one
// below.
#[unsafe(no_mangle)]
pub extern "C" fn coreapp_app_entry(args: &io::AppArgs) -> core::ffi::c_int {
    let args = *args;
    // SAFETY: the loader sets `applet_main` to the app's own entry point
    // (checked non-null), which has exactly this signature.
    let applet_main: extern "C" fn(ApiGetter) -> core::ffi::c_int =
        unsafe { core::mem::transmute(args.applet_main) };
    // SAFETY: the loader hands this app a heap of its own, which lives as
    // long as the app's task; the state created here is its only owner.
    let state =
        unsafe { app_state::AppState::new(args.heap_ptr.cast(), args.heap_size, args.high_trust) };
    app_state::with_app_state(&state, || {
        // The inbox is allocated out of the app's heap, so it needs the state.
        wire::register_inbox(args.ipc_buffer_size);
        applet_main(coreapp_api_get)
    })
}
