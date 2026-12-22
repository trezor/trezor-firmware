//! Small helpers shared by the modules.

use core::sync::atomic::{Ordering, compiler_fence};

/// Zeroes a buffer that held secrets, in a way the optimizer keeps.
#[inline(never)]
pub(crate) fn wipe(b: &mut [u8]) {
    b.fill(0);
    core::hint::black_box(&mut *b);
    compiler_fence(Ordering::SeqCst);
}

/// [`wipe`] for words (hash states).
#[inline(never)]
pub(crate) fn wipe_words<T: Copy + Default>(b: &mut [T]) {
    b.fill(T::default());
    core::hint::black_box(&mut *b);
    compiler_fence(Ordering::SeqCst);
}

/// Reads `count` (at most 32) bits from bit offset `start`, most
/// significant bit first.
#[inline]
pub(crate) fn bits(data: &[u8], start: usize, count: usize) -> u32 {
    let mut v = 0u32;
    for b in start..start + count {
        v = (v << 1) | u32::from((data[b / 8] >> (7 - b % 8)) & 1);
    }
    v
}
