//! What the signer needs from the platform, as a trait the caller
//! implements: the memory-error flags and the wipe of a session. No
//! globals, no unsafe.

pub use crate::steps::SessionData;

/// The platform hooks. Every method has a default: a platform without
/// memory-error flags implements nothing.
pub trait Platform {
    /// The memory check (`memory-check`): each operation of a signing
    /// session (begin, every step) is a window. `memory_begin` opens it:
    /// the platform's memory-error flags are cleared (and enabled, where
    /// they must be). The firmware's: SRAM2's ECC flags on the STM32U5.
    fn memory_begin(&mut self) {}
    /// Closes the window `memory_begin` opened and returns the memory
    /// errors it saw (0: none); whatever `memory_begin` changed is put
    /// back. Anything but 0 refuses the signature: a bit flipped in the
    /// signer's memory (a laser shot) is one fault the two passes do not
    /// see, as both read the same flipped state.
    fn memory_end(&mut self) -> u32 {
        0
    }
    /// Zeroes a signing session's data: at the session's end, and on every
    /// refusal. The default zeroes it in one call the optimizer keeps
    /// ([`SessionData::zero`]). A platform with a hardened memzero may zero
    /// the `size_of::<SessionData>()` bytes at `data` with it instead: the
    /// data is integers, flags and byte arrays, and all-zero bytes are the
    /// inactive session.
    fn wipe_session(&mut self, data: &mut SessionData) {
        data.zero();
    }
    /// Host tests: the fault injection hooks of this platform (None: no
    /// hook acts).
    #[cfg(slh_test_hooks)]
    fn test_hooks(&mut self) -> Option<&mut TestHooks> {
        None
    }
}

/// Fault injection for host tests.
#[cfg(slh_test_hooks)]
#[derive(Default)]
pub struct TestHooks {
    /// Bit 1: pass 2's computation of a unit skipped. A derivation of R:
    /// bit 128 the base's derivation skipped in begin's; the message's
    /// absorption skipped in begin's (bit 16384), in the one at the switch
    /// to pass 2 (32768), in pass 2's first step (65536); bit 131072: begin's
    /// search passes over its first acceptable candidate.
    pub skip: u32,
    /// The bits of `skip` whose hooks acted (a test checks its fault was
    /// injected).
    pub hits: u32,
}

/// Whether the host tests' hook `bit` is on (never, in any other build);
/// marks it as having acted.
#[cfg(any(slh_redundant, slh_test_hooks))]
#[inline(always)]
pub(crate) fn test_skip<P: Platform + ?Sized>(plat: &mut P, bit: u32) -> bool {
    #[cfg(slh_test_hooks)]
    {
        let Some(h) = plat.test_hooks() else {
            return false;
        };
        let on = h.skip & bit != 0;
        if on {
            h.hits |= bit;
        }
        on
    }
    #[cfg(not(slh_test_hooks))]
    {
        let _ = (plat, bit);
        false
    }
}
