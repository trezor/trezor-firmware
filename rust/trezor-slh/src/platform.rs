//! What the signer needs from the platform (the C's `rng_get`, the weak
//! `slh_fault_detected` / `slh_fault_persisted` and its globals), as a trait
//! the caller implements: no globals, no unsafe.

// Items some configurations leave unused (the default one uses them all).
#![cfg_attr(
    not(all(slh_unit_check, slh_harden_infect, slh_shuffle_fors)),
    allow(dead_code, unused_imports, unused_variables, unused_mut)
)]

pub use crate::steps::SessionData;
use crate::{MAX_N, config};

/// The signer's state that the C keeps in globals: the detections since
/// boot, the refusal-counting marks and the RNG pool. The platform owns it
/// (in RAM of the signer's world) and hands it out by [`Platform::state`].
pub struct State {
    pub(crate) faults: u32,
    pub(crate) pending: u32,
    pub(crate) counted: u32,
    pool: u32,
    pool_bits: u32,
    /// Masked releases begun since boot (`mask-output`: in each key, so no
    /// two sessions' keys repeat).
    #[cfg_attr(not(slh_mask_output), allow(dead_code))]
    pub(crate) mask_count: u32,
    /// A secret drawn once per boot, in each mask key (hardening.md H26),
    /// and `MASK_BOOT_W` once it is drawn.
    #[cfg_attr(not(slh_mask_output), allow(dead_code))]
    pub(crate) mask_boot: [u8; 32],
    #[cfg_attr(not(slh_mask_output), allow(dead_code))]
    pub(crate) mask_boot_w: u32,
    /// Fault injection for host tests.
    #[cfg(slh_test_hooks)]
    pub hooks: TestHooks,
}

impl Default for State {
    fn default() -> Self {
        Self::new()
    }
}

impl State {
    /// A fresh state: nothing detected.
    pub const fn new() -> Self {
        State {
            faults: 0,
            pending: 0,
            counted: 0,
            pool: 0,
            pool_bits: 0,
            mask_count: 0,
            mask_boot: [0; 32],
            mask_boot_w: 0,
            #[cfg(slh_test_hooks)]
            hooks: TestHooks::new(),
        }
    }

    /// Faults the redundant computation detected since boot
    /// (`slh_fault_count`); with `count-refusals` a pending detection too.
    pub fn fault_count(&self) -> u32 {
        if config::COUNT_REFUSALS {
            self.faults + u32::from(self.pending != 0)
        } else {
            self.faults
        }
    }

    /// Sets the detections since boot to a count the platform keeps (the
    /// firmware's: the C signer's, so that one count locks both signers).
    pub fn set_faults(&mut self, n: u32) {
        self.faults = n;
    }

    /// Clears the detections (`slh_fault_reset`, a reboot in tests).
    pub fn reset(&mut self) {
        self.faults = 0;
        self.pending = 0;
        self.counted = 0;
    }
}

/// The platform hooks.
pub trait Platform {
    /// A word from the hardware RNG (shuffles, nonces, random delays).
    fn rand32(&mut self) -> u32;
    /// The signer's state (see [`State`]).
    fn state(&mut self) -> &mut State;
    /// Called with the new count on every detection (`slh_fault_detected`):
    /// the place to persist it (`fault-store`) and lock or wipe.
    fn fault_detected(&mut self, count: u32) {
        let _ = count;
    }
    /// The detections the persistent store holds (`slh_fault_persisted`;
    /// `u32::MAX` when it cannot be read). Read with `fault-store`.
    fn fault_persisted(&mut self) -> u32 {
        0
    }
    /// Memory errors during a signature (the C's `slh_memory_begin` and
    /// `slh_memory_errors`): `memory_begin` when it begins, `memory_errors`
    /// read twice by the final check (into its verdict and into the
    /// release token); anything but 0 refuses the signature and counts a
    /// fault. The firmware's: SRAM2's ECC flags on the STM32U5.
    fn memory_begin(&mut self) {}
    /// The memory errors since `memory_begin` (0: none).
    fn memory_errors(&mut self) -> u32 {
        0
    }
    /// Closes the window `memory_begin` opened (each operation of a session
    /// is one: begin, every step) and returns what it saw, which the session
    /// keeps; whatever `memory_begin` changed is put back.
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
}

/// Host tests: the C's `SLH_TEST_HOOKS` / `TEST_SKIP` globals.
#[cfg(slh_test_hooks)]
pub struct TestHooks {
    /// Bit 1: skip the second computation; bit 2: the comparison's verdict;
    /// bit 4: every digest of a unit; bit 8: one byte of the released copy
    /// changed after it was made; bit 16: the update of the unit's bytes in
    /// every digest of it. The message's absorption skipped in a derivation
    /// of R: bit 16384 pass 1's, 32768 pass 2's, 65536 the final check's
    /// (the same skip at the same instruction of each: gaps.md G33); bit
    /// 131072: pass 1's search passes over its first acceptable candidate
    /// (gaps.md G29, route F). Bit 262144: the derivation of the
    /// keystream's key skipped; bit 524288: the second pass's draw of the
    /// FORS order skipped.
    pub skip: u32,
    /// The bits of `skip` whose hooks acted (a test checks its fault was
    /// injected).
    pub hits: u32,
    /// Leave the next shuffle draw unreduced.
    pub draw_raw: bool,
    /// The kind of order to fault: 1 FORS, 2 WOTS, 3 a layer tree's parts.
    pub order: u32,
    /// The order (from 1) of that kind that gets the fault.
    pub order_at: u32,
    /// 1: its last index out of range; 2: equal to its first; 3: the
    /// order starts with its highest index twice (the last bit of a set
    /// of indices done: refused at the order's second entry).
    pub order_fault: u32,
    /// The shuffled leaf (from 1) that gets a stride sharing a factor.
    pub stride_at: u32,
    /// The first leaves signing builds: index | start << 16 | stride << 24.
    pub leaf_log: [u32; 1024],
    /// Entries in `leaf_log`.
    pub leaf_n: usize,
    /// Per step: the parts where the two computations differed.
    pub parts: [TestPart; 16],
    /// Entries in `parts`.
    pub nparts: usize,
}

/// A part where the two computations differed (per step), both versions.
#[cfg(slh_test_hooks)]
#[derive(Clone, Copy)]
pub struct TestPart {
    /// Offset in the signature.
    pub off: usize,
    /// Length.
    pub len: usize,
    /// The first computation.
    pub a: [u8; crate::PART_MAX],
    /// The second.
    pub b: [u8; crate::PART_MAX],
}

#[cfg(slh_test_hooks)]
impl TestHooks {
    const fn new() -> Self {
        TestHooks {
            skip: 0,
            hits: 0,
            draw_raw: false,
            order: 0,
            order_at: 0,
            order_fault: 0,
            stride_at: 0,
            leaf_log: [0; 1024],
            leaf_n: 0,
            parts: [TestPart {
                off: 0,
                len: 0,
                a: [0; crate::PART_MAX],
                b: [0; crate::PART_MAX],
            }; 16],
            nparts: 0,
        }
    }
}

/// `TEST_SKIP(bit)`.
#[inline(always)]
pub(crate) fn test_skip<P: Platform + ?Sized>(plat: &mut P, bit: u32) -> bool {
    #[cfg(slh_test_hooks)]
    {
        let h = &mut plat.state().hooks;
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

/// `TEST_ORDER(kind, perm, n)`.
#[inline(always)]
pub(crate) fn test_order<P: Platform + ?Sized>(plat: &mut P, kind: u32, perm: &mut [u8]) {
    #[cfg(slh_test_hooks)]
    {
        let h = &mut plat.state().hooks;
        if h.order != kind || h.order_at == 0 {
            return;
        }
        h.order_at -= 1;
        if h.order_at != 0 {
            return;
        }
        let n = perm.len();
        if h.order_fault == 3 && n >= 2 {
            let last = (n - 1) as u8;
            if let Some(at) = perm.iter().position(|&x| x == last) {
                perm[at] = perm[0];
            }
            perm[0] = last;
            perm[1] = last;
            return;
        }
        perm[n - 1] = if h.order_fault == 1 { 200 } else { perm[0] };
    }
    #[cfg(not(slh_test_hooks))]
    {
        let _ = (plat, kind, perm);
    }
}

// The session's detection marks.
pub(crate) const PENDING_W: u32 = 0xA53C_5AC3;
const COUNTED_W: u32 = 0x3CA5_5AC3;

/// A detection: counted (once per step with `count-refusals`), and the
/// platform told. Out of line: inlined, every refusal path carried a copy
/// of the counting.
#[inline(never)]
pub(crate) fn fault_detected<P: Platform + ?Sized>(plat: &mut P) {
    let st = plat.state();
    if config::COUNT_REFUSALS {
        st.pending = 0; // this detection is the pending one
        if st.counted == COUNTED_W {
            return; // this step counted already
        }
        st.counted = COUNTED_W;
    }
    st.faults += 1;
    let c = st.faults;
    plat.fault_detected(c);
}

/// Random bits from the RNG, k <= 16 at a time from 32-bit words.
pub(crate) fn rand_bits<P: Platform + ?Sized>(plat: &mut P, k: u32) -> u32 {
    if plat.state().pool_bits < k {
        let r = plat.rand32();
        let st = plat.state();
        st.pool = r;
        st.pool_bits = 32;
    }
    let st = plat.state();
    let r = st.pool & ((1u32 << k) - 1);
    st.pool = if k < 32 { st.pool >> k } else { 0 };
    st.pool_bits -= k;
    r
}

/// A fresh random order of 0 .. perm.len() (Fisher-Yates, 16 bits a draw).
/// False if a draw falls outside the order (a skipped reduction).
pub(crate) fn shuffle<P: Platform + ?Sized>(plat: &mut P, perm: &mut [u8]) -> bool {
    let n = perm.len();
    for (i, x) in perm.iter_mut().enumerate() {
        *x = i as u8;
    }
    let mut i = n.wrapping_sub(1);
    while i > 0 && i < n {
        let r = rand_bits(plat, 16);
        // Checked as stored, not as derived.
        #[allow(unused_mut)]
        let mut j = core::hint::black_box(((r as usize) * (i + 1)) >> 16);
        #[cfg(slh_test_hooks)]
        {
            let h = &mut plat.state().hooks;
            if h.draw_raw {
                j = r as usize | 0x100;
                h.draw_raw = false;
            }
        }
        if j > i {
            return false;
        }
        perm.swap(i, j);
        i -= 1;
    }
    // Ran to its end (an empty order: nothing to run): cut short it left
    // the plain order from there down, a valid order that is the same in
    // both passes.
    *core::hint::black_box(&i) == 0 || n == 0
}

/// n random bytes.
pub(crate) fn rand_fill<P: Platform + ?Sized>(plat: &mut P, out: &mut [u8; MAX_N], n: usize) {
    for x in out[..n].iter_mut() {
        *x = rand_bits(plat, 8) as u8;
    }
}
