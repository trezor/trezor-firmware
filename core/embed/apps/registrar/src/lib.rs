//! Compile-time registry of firmware-linked applets. Task creation and
//! permission enforcement are the launcher's responsibility.

#![no_std]

use rtl::CSlice;
pub use trezor_app_sdk::builtin::AppDescriptor;
pub use trezor_app_sdk::traits::AppletMain;

static APPS: &[AppDescriptor] = &[
    #[cfg(feature = "tron")]
    tron::APP_DESCRIPTOR,
];

pub fn find(id: &str, min_version: (u8, u8, u8, u8)) -> Option<&'static AppDescriptor> {
    APPS.iter()
        .find(|app| app.id() == id && app.version() >= min_version)
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn app_registrar_find(
    id: *const u8,
    id_len: usize,
    major: u8,
    minor: u8,
    patch: u8,
    build: u8,
) -> *const AppDescriptor {
    // SAFETY: for nonzero lengths, the caller provides `id_len` readable bytes
    // that are not mutated during this call.
    let id = unsafe { CSlice::from_ptr_and_len(id, id_len) };
    let Ok(id) = core::str::from_utf8(id.as_slice()) else {
        return core::ptr::null();
    };
    find(id, (major, minor, patch, build)).map_or(core::ptr::null(), |app| app)
}
