//! The random number generator.

use crate::ffi;

/// Fills `buffer` with random bytes from the hardware RNG.
///
/// On an app's task the kernel allows this only for high-trust apps and kills
/// any other app.
pub fn fill_buffer(buffer: &mut [u8]) {
    // SAFETY: `buffer` is valid for writes of its whole length.
    unsafe { ffi::rng_fill_buffer(buffer.as_mut_ptr().cast(), buffer.len()) }
}
