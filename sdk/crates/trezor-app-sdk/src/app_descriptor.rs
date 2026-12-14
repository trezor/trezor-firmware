//! Support for applets linked into firmware instead of loaded from an image.
//!
//! [`AppDescriptor`] is always available, so Core's registry can read it
//! without the `app_runtime` feature. The entry point it registers calls
//! [`crate::run`].

use crate::traits::AppletMain;

/// Registration descriptor for an applet linked into firmware.
///
/// Mirrors `app_descriptor_t` in `core/embed/io/app_arena/inc/io/app_header.h`
/// field for field. The kernel copies it as raw bytes, so the field order,
/// sizes and the string encoding must stay identical on both sides.
#[repr(C)]
pub struct AppDescriptor {
    /// Unique app identifier (UTF-8, zero-padded).
    pub id: [u8; Self::ID_LEN],
    /// App name (UTF-8, zero-padded).
    pub app_name: [u8; Self::NAME_LEN],
    /// Vendor name (UTF-8, zero-padded).
    pub vendor_name: [u8; Self::VENDOR_LEN],
    /// App version as `major.minor.patch.build` bytes.
    pub version: u32,
    /// Entry point, called on the applet task.
    pub applet_main: AppletMain,
    /// Stack size in bytes.
    pub stack_size: u32,
    /// Heap size in bytes.
    pub heap_size: u32,
    /// IPC inbox size in bytes, allocated from the heap above.
    pub ipc_buffer_size: u32,
    /// Application privilege ring.
    pub app_ring: u8,
    /// Reserved for future use, zero.
    pub rfu: u8,
    /// Allowed curves: NUL-terminated strings back to back, zero-padded.
    pub curves: [u8; Self::CURVES_LEN],
    /// Allowed BIP-32 path patterns, encoded like `curves`.
    pub paths: [u8; Self::PATHS_LEN],
}

impl AppDescriptor {
    /// Size of the `id` field (`APP_HEADER_MAX_ID_LEN`).
    pub const ID_LEN: usize = 32;
    /// Size of the `app_name` field (`APP_HEADER_MAX_NAME_LEN`).
    pub const NAME_LEN: usize = 32;
    /// Size of the `vendor_name` field (`APP_HEADER_MAX_VENDOR_LEN`).
    pub const VENDOR_LEN: usize = 32;
    /// Size of the `curves` field (`APP_HEADER_CURVES_MAX_LEN`).
    pub const CURVES_LEN: usize = 64;
    /// Size of the `paths` field (`APP_HEADER_PATHS_MAX_LEN`).
    pub const PATHS_LEN: usize = 256;

    /// The app identifier without its zero padding.
    pub fn id(&self) -> &str {
        zero_padded_str(&self.id)
    }

    /// The app name without its zero padding.
    pub fn app_name(&self) -> &str {
        zero_padded_str(&self.app_name)
    }

    /// The vendor name without its zero padding.
    pub fn vendor_name(&self) -> &str {
        zero_padded_str(&self.vendor_name)
    }

    /// The version as `(major, minor, patch, build)`, which orders correctly;
    /// the packed `version` field does not.
    pub fn version(&self) -> (u8, u8, u8, u8) {
        let [major, minor, patch, build] = self.version.to_ne_bytes();
        (major, minor, patch, build)
    }
}

/// The string in a zero-padded field, which may fill the field entirely.
fn zero_padded_str(bytes: &[u8]) -> &str {
    let end = bytes.iter().position(|&b| b == 0).unwrap_or(bytes.len());
    core::str::from_utf8(&bytes[..end]).unwrap_or("")
}

// The kernel copies `sizeof(app_descriptor_t)` bytes; `app_header.h` asserts
// the same sizes.
const _: () = assert!(
    core::mem::size_of::<AppDescriptor>()
        == if core::mem::size_of::<usize>() == 4 {
            440
        } else {
            448
        }
);
