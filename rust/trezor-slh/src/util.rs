//! Small helpers shared by the modules.

#[cfg(not(any(
    slh_extern_sha256,
    slh_extern_hmac,
    slh_extern_keccak,
    slh_extern_blake2
)))]
use core::sync::atomic::{Ordering, compiler_fence};

// The image's primitives are linked (any of them: `extern-primitives`).
macro_rules! cfg_extern {
    ($($i:item)*) => {
        $(#[cfg(any(slh_extern_sha256, slh_extern_hmac, slh_extern_keccak, slh_extern_blake2))]
        $i)*
    };
}
macro_rules! cfg_own {
    ($($i:item)*) => {
        $(#[cfg(not(any(slh_extern_sha256, slh_extern_hmac, slh_extern_keccak, slh_extern_blake2)))]
        $i)*
    };
}

cfg_own! {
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
}

cfg_extern! {
    /// Zeroes a buffer that held secrets: the image's memzero.
    #[inline]
    pub(crate) fn wipe(b: &mut [u8]) {
        trezor_slh_ffi::memzero(b);
    }

    /// [`wipe`] for words (hash states).
    #[inline]
    pub(crate) fn wipe_words<T: Words>(b: &mut [T]) {
        T::wipe(b);
    }

    /// The word types of hash states.
    pub(crate) trait Words: Sized {
        fn wipe(b: &mut [Self]);
    }

    impl Words for u32 {
        #[inline]
        fn wipe(b: &mut [u32]) {
            trezor_slh_ffi::memzero32(b);
        }
    }

    impl Words for u64 {
        #[inline]
        fn wipe(b: &mut [u64]) {
            trezor_slh_ffi::memzero64(b);
        }
    }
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
