//! The session storage the Rust signer instances share (sec/src/slh_rust.rs,
//! one or several generated instances): one aligned buffer and the id of
//! the instance whose sessions it holds. Only one instance runs at a time
//! (the dispatcher's busy word), so secmon's RAM holds one pair of
//! sessions, whatever the number of instances.
//!
//! The buffer is all zeros at reset and when an instance takes it from
//! another: what an instance keeps there says "no session" in zeros.

#![allow(dead_code)] // claim: several instances; only: one

use core::ptr::{addr_of, addr_of_mut, write_bytes};

/// Bytes for the largest instance's (sign session, keygen session): each
/// instance asserts that its own fit (slh_rust.rs), at the limits of its
/// build (SLH-DSA-*-128f's 22 layers and 33 FORS trees included).
const BYTES: usize = 8192;

#[repr(C, align(8))]
struct Buf([u8; BYTES]);

static mut BUF: Buf = Buf([0; BYTES]);
static mut OWNER: u32 = 0;

/// Whether T fits the buffer (asserted per instance at compile time).
pub(crate) const fn fits<T>() -> bool {
    core::mem::size_of::<T>() <= BYTES && core::mem::align_of::<T>() <= 8
}

/// The buffer for instance `id` of several: when another instance (or
/// none) held it, it is wiped first.
///
/// # Safety
/// One call at a time.
#[inline(never)]
pub(crate) unsafe fn claim(id: u32) -> *mut u8 {
    // SAFETY: the caller's contract.
    unsafe {
        let p = addr_of_mut!(BUF) as *mut u8;
        if *addr_of!(OWNER) != id {
            write_bytes(p, 0, BYTES);
            core::sync::atomic::compiler_fence(core::sync::atomic::Ordering::SeqCst);
            *addr_of_mut!(OWNER) = id;
        }
        p
    }
}

/// The buffer of an image's only instance (zeros at reset).
pub(crate) fn only() -> *mut u8 {
    addr_of_mut!(BUF) as *mut u8
}
