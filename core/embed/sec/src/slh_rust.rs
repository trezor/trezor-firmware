//! The Rust SLH signer (rust/trezor-slh) behind the C benchmark dispatcher
//! (sec/slh/bench/slh_secure_bench.c, `SLH_RUST`): `extern "C"` functions
//! over the Rust API, the platform (RNG, the signer's state) and the
//! stepped sessions in this world's RAM. Benchmark builds only
//! (`slh_rust`). The prototypes are in sec/slh/inc/sec/slh_rust.h.
//!
//! The C caller passes raw pointers into its work buffer (the caller's
//! memory, alive between the calls of one benchmark, as the C signer's
//! session assumes); they become slices here. One call at a time: the
//! dispatcher's busy word refuses re-entry.
//!
//! What it has follows the crate's build (sec/build.rs passes trezor-slh's
//! switches on as `slh_rust_*` cfgs; trezor-slh's `defines` feature takes
//! them from SLH_DEFINES_SECURE, as the C signer in the same image): the
//! schemes (SLH_HAVE_*), the HASH peripheral backend (SLH_HASH_SHA2_HW),
//! fast, small or fast-xxl (SLH_SMALL, SLH_RUST_XXL).

#![allow(
    static_mut_refs,
    clippy::too_many_arguments,
    clippy::missing_safety_doc,
    clippy::large_enum_variant
)]

use core::ptr::addr_of_mut;

use trezor_slh::adrs::types;
#[cfg(not(slh_rust_hw))]
use trezor_slh::Sha2;
#[cfg(slh_rust_bonsai)]
use trezor_slh::{bonsai, Blake2, PARAMS_BONSAI};
#[cfg(slh_rust_eip8141)]
use trezor_slh::{eip8141, KeccakC, PARAMS_EIP8141};
#[cfg(slh_rust_eip8504)]
use trezor_slh::{eip8504, Keccak, PARAMS_EIP8504};
#[cfg(slh_rust_shrincs)]
use trezor_slh::{shrincs, PARAMS_SHRINCS};
use trezor_slh::{
    Backend, HashCtx, Key, KeygenSession, Params, Platform, SignMode, SignSession, State, Steps,
    WotsParams, PARAMS_128S,
};

unsafe extern "C" {
    // sys/rng.h (rng_get is an inline wrapper of it).
    fn rng_fill_buffer(buf: *mut u8, len: usize);
}

// The variants (slh_secure_variant) and sets (slh_secure_params). SHA-2 on
// the HASH peripheral (rust-sha2-hw) or in software (rust-sha2), one or the
// other as the C's sha2-hw-reseed and sha2-opt / sha2-small.
#[cfg(not(slh_rust_hw))]
const RUST_SHA2: u32 = 8;
#[cfg(slh_rust_bonsai)]
const RUST_BLAKE2: u32 = 9;
#[cfg(slh_rust_eip8141)]
const RUST_KECCAK_C: u32 = 10;
#[cfg(slh_rust_hw)]
const RUST_SHA2_HW: u32 = 11;
#[cfg(slh_rust_eip8504)]
const RUST_KECCAK: u32 = 12;
const P_128S: u32 = 0;
#[cfg(slh_rust_shrincs)]
const P_SHRINCS: u32 = 1;
#[cfg(slh_rust_bonsai)]
const P_BONSAI: u32 = 2;
#[cfg(slh_rust_eip8504)]
const P_EIP8504: u32 = 3;
#[cfg(slh_rust_eip8141)]
const P_EIP8141: u32 = 4;

/// The set of a (variant, params) pair this signer computes.
fn params_of(variant: u32, params: u32) -> Option<&'static Params> {
    #[cfg(not(slh_rust_hw))]
    let sha2 = variant == RUST_SHA2;
    #[cfg(slh_rust_hw)]
    let sha2 = variant == RUST_SHA2_HW;
    match (variant, params) {
        (_, P_128S) if sha2 => Some(&PARAMS_128S),
        #[cfg(slh_rust_shrincs)]
        (_, P_SHRINCS) if sha2 => Some(&PARAMS_SHRINCS),
        #[cfg(slh_rust_bonsai)]
        (RUST_BLAKE2, P_BONSAI) => Some(&PARAMS_BONSAI),
        #[cfg(slh_rust_eip8504)]
        (RUST_KECCAK, P_EIP8504) => Some(&PARAMS_EIP8504),
        #[cfg(slh_rust_eip8141)]
        (RUST_KECCAK_C, P_EIP8141) => Some(&PARAMS_EIP8141),
        _ => None,
    }
}

// ---------------------------------------------------------------------------
// The HASH peripheral (sha2-hw-reseed's registers, secure alias): volatile
// MMIO in secmon; the engine model in the host tests.
// ---------------------------------------------------------------------------

#[cfg(all(slh_rust_hw, not(slh_rust_hw_model)))]
mod hw {
    use trezor_slh::hash::stm32_hash::{HashRegs, Stm32Hash};

    /// HASH_BASE_S (stm32u5a9xx.h); slh_secure_bench.c asserts it.
    const HASH_BASE: usize = 0x520C_0400;

    unsafe extern "C" {
        // slh_secure_bench.c: __HAL_RCC_HASH_CLK_ENABLE(), as the C
        // backend's seed().
        fn slh_rust_hash_clock_enable();
    }

    pub(super) struct Mmio;

    impl HashRegs for Mmio {
        #[inline(always)]
        fn read(&self, offset: usize) -> u32 {
            #[cfg(slh_rust_hw_stats)]
            if offset == trezor_slh::hash::stm32_hash::reg::SR {
                super::stats::add(14, 1);
            }
            // SAFETY: a register of the HASH peripheral, this world's.
            unsafe { core::ptr::read_volatile((HASH_BASE + offset) as *const u32) }
        }
        #[inline(always)]
        fn write(&self, offset: usize, value: u32) {
            #[cfg(slh_rust_hw_stats)]
            if offset == trezor_slh::hash::stm32_hash::reg::STR && value & (1 << 8) != 0 {
                super::stats::add(1, 1);
            }
            // SAFETY: as read().
            unsafe { core::ptr::write_volatile((HASH_BASE + offset) as *mut u32, value) }
        }
        fn clock_enable(&self) {
            // SAFETY: an RCC bit set, as the C does.
            unsafe { slh_rust_hash_clock_enable() }
        }
        /// SLH_RUST_ASM_WOTS=1: the WOTS chains in one assembly routine
        /// (sec/slh/slh_rust_asm.S).
        #[cfg(slh_rust_asm_wots)]
        fn wots_chains16(&self, ctx: &mut [u32; 22], order: &[u8], tops: &mut [u32]) -> bool {
            unsafe extern "C" {
                fn slh_asm_wots_chains16(ctx: *mut u32, order: *const u8, tops: *mut u32);
            }
            if order.len() != ctx[20] as usize || tops.len() < 4 * order.len() {
                return false;
            }
            if order.iter().any(|&i| usize::from(i) >= order.len()) {
                return false;
            }
            // SAFETY: ctx is 22 words, order holds ctx[20] indices below its
            // length, and tops their 4 words each (checked above).
            unsafe { slh_asm_wots_chains16(ctx.as_mut_ptr(), order.as_ptr(), tops.as_mut_ptr()) };
            true
        }
    }

    #[cfg(not(slh_rust_hw_stats))]
    pub(super) type Hw = Stm32Hash<Mmio>;
    #[cfg(not(slh_rust_hw_stats))]
    static HW: Hw = Stm32Hash::new(Mmio);

    /// With SLH_RUST_HW_STATS=1: the backend timed per slot (DWT cycles).
    #[cfg(slh_rust_hw_stats)]
    pub(super) type Hw = super::stats::Timed<Stm32Hash<Mmio>>;
    #[cfg(slh_rust_hw_stats)]
    static HW: Hw = super::stats::Timed(Stm32Hash::new(Mmio));

    pub(super) fn backend() -> &'static Hw {
        &HW
    }
}

/// SLH_RUST_HW_STATS=1: cycle and call counters of the HASH backend
/// (SLH_SECURE_OP_RUST_STATS): 0 operation cycles (the dispatcher), 1
/// digests, 2/3 thash cycles/calls, 4/5 T stream, 6/7 chain slot, 8/9 WOTS
/// leaf slot, 10/11 FORS leaf slot, 12/13 FORS tree slot, 14 SR polls, 15
/// cycles in the RNG.
#[cfg(slh_rust_hw_stats)]
mod stats {
    use core::ptr::{addr_of_mut, read_volatile, write_volatile};

    use trezor_slh::adrs::Adrs;
    use trezor_slh::{Backend, HashCtx, Stream, TreeOut, WotsParams};

    static mut S: [u32; 16] = [0; 16];

    pub(super) fn now() -> u32 {
        // SAFETY: DWT_CYCCNT, read only.
        unsafe { read_volatile(0xE000_1004 as *const u32) }
    }

    pub(super) fn enable() {
        // SAFETY: DEMCR.TRCENA and DWT_CTRL.CYCCNTENA, the cycle counter on.
        unsafe {
            let demcr = 0xE000_EDFC as *mut u32;
            write_volatile(demcr, read_volatile(demcr) | 1 << 24);
            let ctrl = 0xE000_1000 as *mut u32;
            write_volatile(ctrl, read_volatile(ctrl) | 1);
        }
    }

    pub(super) fn add(i: usize, v: u32) {
        // SAFETY: one call at a time.
        unsafe {
            let s = &mut *addr_of_mut!(S);
            s[i] = s[i].wrapping_add(v);
        }
    }

    pub(super) fn get(i: usize) -> u32 {
        // SAFETY: one call at a time.
        unsafe { (*addr_of_mut!(S))[i % 16] }
    }

    pub(super) fn reset() {
        enable();
        // SAFETY: one call at a time.
        unsafe { *addr_of_mut!(S) = [0; 16] };
    }

    pub(super) struct Timed<B>(pub(super) B);

    macro_rules! timed {
        ($i:expr, $e:expr) => {{
            let t = now();
            let r = $e;
            add($i, now().wrapping_sub(t));
            add($i + 1, 1);
            r
        }};
    }

    impl<B: Backend> Backend for Timed<B> {
        fn name(&self) -> &'static str {
            self.0.name()
        }
        fn adrs_layout(&self) -> trezor_slh::AdrsLayout {
            self.0.adrs_layout()
        }
        fn msg_family(&self) -> trezor_slh::MsgFamily {
            self.0.msg_family()
        }
        fn dedicated_mode(&self) -> Option<trezor_slh::MsgMode> {
            self.0.dedicated_mode()
        }
        fn long_sk(&self) -> bool {
            self.0.long_sk()
        }
        fn max_n(&self) -> usize {
            self.0.max_n()
        }
        fn seed(&self, hc: &mut HashCtx) {
            self.0.seed(hc)
        }
        fn thash(&self, hc: &HashCtx, out: &mut [u8], adrs: &Adrs, input: &[u8]) {
            timed!(2, self.0.thash(hc, out, adrs, input))
        }
        fn t_begin(&self, st: &mut Stream, hc: &HashCtx, adrs: &Adrs) {
            timed!(4, self.0.t_begin(st, hc, adrs))
        }
        fn t_absorb(&self, st: &mut Stream, input: &[u8]) {
            timed!(4, self.0.t_absorb(st, input))
        }
        fn t_finish(&self, st: &mut Stream, out: &mut [u8]) {
            timed!(4, self.0.t_finish(st, out))
        }
        fn chain(&self, hc: &HashCtx, x: &mut [u8], adrs: &Adrs, start: u32, steps: u32) -> bool {
            timed!(6, self.0.chain(hc, x, adrs, start, steps))
        }
        fn wots_leaf(
            &self,
            hc: &HashCtx,
            out: &mut [u8],
            p: &WotsParams,
            layer: u32,
            tree: u64,
            keypair: u32,
        ) -> bool {
            timed!(8, self.0.wots_leaf(hc, out, p, layer, tree, keypair))
        }
        fn fors_leaf(
            &self,
            hc: &HashCtx,
            out: &mut [u8],
            prf: &mut Adrs,
            leaf: &mut Adrs,
            idx: u32,
        ) -> bool {
            timed!(10, self.0.fors_leaf(hc, out, prf, leaf, idx))
        }
        fn fors_tree(
            &self,
            hc: &HashCtx,
            root: &mut [u8],
            height: u32,
            offset: u32,
            prf: &Adrs,
            node: &Adrs,
            out: TreeOut<'_>,
            bulk: bool,
        ) -> bool {
            timed!(
                12,
                self.0
                    .fors_tree(hc, root, height, offset, prf, node, out, bulk)
            )
        }
        fn has_prf_stream(&self) -> bool {
            self.0.has_prf_stream()
        }
        fn prf_begin(&self, st: &mut Stream, hc: &HashCtx, adrs: &Adrs) {
            self.0.prf_begin(st, hc, adrs)
        }
        fn prf_next(&self, st: &mut Stream, out: &mut [u8]) {
            self.0.prf_next(st, out)
        }
    }
}

/// The HASH backend's counters (stats above); 0 without SLH_RUST_HW_STATS.
/// i = 0xff: reset (and start the cycle counter).
#[unsafe(no_mangle)]
pub extern "C" fn slh_rust_stat(i: u32) -> u32 {
    #[cfg(slh_rust_hw_stats)]
    {
        if i == 0xff {
            stats::reset();
            return 1;
        }
        stats::get(i as usize)
    }
    #[cfg(not(slh_rust_hw_stats))]
    {
        let _ = i;
        0
    }
}

/// Adds cycles to counter i (the dispatcher's operation time).
#[unsafe(no_mangle)]
pub extern "C" fn slh_rust_stat_add(i: u32, v: u32) {
    #[cfg(slh_rust_hw_stats)]
    stats::add(i as usize & 15, v);
    #[cfg(not(slh_rust_hw_stats))]
    let _ = (i, v);
}

#[cfg(all(slh_rust_hw, slh_rust_hw_model))]
mod hw {
    use core::ptr::addr_of;

    use trezor_slh::hash::stm32_hash::model::EngineModel;
    use trezor_slh::hash::stm32_hash::Stm32Hash;

    pub(super) type Hw = Stm32Hash<EngineModel>;
    static mut HW: Hw = Stm32Hash::new(EngineModel::new());

    pub(super) fn backend() -> &'static Hw {
        // SAFETY: one call at a time.
        unsafe { &*addr_of!(HW) }
    }
}

/// The platform: the firmware's RNG over the signer's state between calls
/// (the C's globals: the detections, the refusal marks, the RNG pool).
struct Plat(State);

static mut PLAT: Plat = Plat(State::new());

impl Platform for Plat {
    fn rand32(&mut self) -> u32 {
        #[cfg(slh_rust_hw_stats)]
        let t = stats::now();
        let mut r = [0u8; 4];
        // SAFETY: the firmware's RNG into 4 bytes of ours, as the C signer's
        // slh_rand32 (rng_get).
        unsafe { rng_fill_buffer(r.as_mut_ptr(), r.len()) };
        #[cfg(slh_rust_hw_stats)]
        stats::add(15, stats::now().wrapping_sub(t));
        u32::from_le_bytes(r)
    }
    fn state(&mut self) -> &mut State {
        &mut self.0
    }
}

fn plat() -> &'static mut Plat {
    // SAFETY: one call at a time (the dispatcher's busy word).
    unsafe { &mut *addr_of_mut!(PLAT) }
}

/// The build's SHA-2 backend (SHRINCS's official vectors).
#[cfg(all(slh_rust_shrincs, not(slh_rust_hw)))]
fn sha2() -> &'static Sha2 {
    &Sha2
}
#[cfg(all(slh_rust_shrincs, slh_rust_hw))]
fn sha2() -> &'static hw::Hw {
    hw::backend()
}

/// A slice of the caller's memory (empty for NULL).
unsafe fn sl<'a>(p: *const u8, len: usize) -> &'a [u8] {
    if p.is_null() {
        &[]
    } else {
        unsafe { core::slice::from_raw_parts(p, len) }
    }
}

unsafe fn sl_mut<'a>(p: *mut u8, len: usize) -> &'a mut [u8] {
    if p.is_null() {
        &mut []
    } else {
        unsafe { core::slice::from_raw_parts_mut(p, len) }
    }
}

unsafe fn opt<'a>(p: *const u8, len: usize) -> Option<&'a [u8]> {
    if p.is_null() {
        None
    } else {
        Some(unsafe { sl(p, len) })
    }
}

/// The key as the work buffer holds it: SK.seed || SK.prf || PK.seed ||
/// PK.root.
fn key_bytes(p: &Params) -> usize {
    2 * p.sk_bytes() + 2 * usize::from(p.n)
}

fn key_store(key: &Key, p: &Params, out: &mut [u8]) {
    let (sk, n) = (p.sk_bytes(), usize::from(p.n));
    out[..sk].copy_from_slice(&key.sk_seed[..sk]);
    out[sk..2 * sk].copy_from_slice(&key.sk_prf[..sk]);
    out[2 * sk..2 * sk + n].copy_from_slice(&key.pk_seed[..n]);
    out[2 * sk + n..2 * sk + 2 * n].copy_from_slice(&key.pk_root[..n]);
}

/// Runs `$e` with `$b` the variant's backend (concrete, so `xxl` builds use
/// their monomorphized core).
macro_rules! with_backend {
    ($variant:expr, $b:ident => $e:expr, $none:expr) => {
        match $variant {
            #[cfg(not(slh_rust_hw))]
            RUST_SHA2 => {
                let $b = &Sha2;
                $e
            }
            #[cfg(slh_rust_hw)]
            RUST_SHA2_HW => {
                let $b = hw::backend();
                $e
            }
            #[cfg(slh_rust_bonsai)]
            RUST_BLAKE2 => {
                let $b = &Blake2;
                $e
            }
            #[cfg(slh_rust_eip8504)]
            RUST_KECCAK => {
                let $b = &Keccak;
                $e
            }
            #[cfg(slh_rust_eip8141)]
            RUST_KECCAK_C => {
                let $b = &KeccakC;
                $e
            }
            _ => $none,
        }
    };
}

// The session types: one copy of the core (fast, small), or per backend
// (xxl).
#[cfg(slh_rust_xxl)]
macro_rules! sign_ty {
    ($b:ty) => { SignSession<'static, $b> };
}
#[cfg(not(slh_rust_xxl))]
macro_rules! sign_ty {
    ($b:ty) => { SignSession<'static, dyn Backend> };
}
#[cfg(slh_rust_xxl)]
macro_rules! keygen_ty {
    ($b:ty) => { KeygenSession<'static, $b> };
}
#[cfg(not(slh_rust_xxl))]
macro_rules! keygen_ty {
    ($b:ty) => { KeygenSession<'static, dyn Backend> };
}

enum Sess {
    None,
    #[cfg(not(slh_rust_hw))]
    Sha2(sign_ty!(Sha2)),
    #[cfg(slh_rust_hw)]
    Hw(sign_ty!(hw::Hw)),
    #[cfg(slh_rust_bonsai)]
    Blake2(sign_ty!(Blake2)),
    #[cfg(slh_rust_eip8504)]
    Keccak(sign_ty!(Keccak)),
    #[cfg(slh_rust_eip8141)]
    KeccakC(sign_ty!(KeccakC)),
}

enum Kg {
    None,
    #[cfg(not(slh_rust_hw))]
    Sha2(keygen_ty!(Sha2), &'static Params),
    #[cfg(slh_rust_hw)]
    Hw(keygen_ty!(hw::Hw), &'static Params),
    #[cfg(slh_rust_bonsai)]
    Blake2(keygen_ty!(Blake2), &'static Params),
    #[cfg(slh_rust_eip8504)]
    Keccak(keygen_ty!(Keccak), &'static Params),
    #[cfg(slh_rust_eip8141)]
    KeccakC(keygen_ty!(KeccakC), &'static Params),
}

macro_rules! with_sess {
    ($s:expr, $x:ident => $e:expr, $none:expr) => {
        match $s {
            Sess::None => $none,
            #[cfg(not(slh_rust_hw))]
            Sess::Sha2($x) => $e,
            #[cfg(slh_rust_hw)]
            Sess::Hw($x) => $e,
            #[cfg(slh_rust_bonsai)]
            Sess::Blake2($x) => $e,
            #[cfg(slh_rust_eip8504)]
            Sess::Keccak($x) => $e,
            #[cfg(slh_rust_eip8141)]
            Sess::KeccakC($x) => $e,
        }
    };
}

macro_rules! with_kg {
    ($s:expr, $x:ident, $p:ident => $e:expr, $none:expr) => {
        match $s {
            Kg::None => $none,
            #[cfg(not(slh_rust_hw))]
            Kg::Sha2($x, $p) => $e,
            #[cfg(slh_rust_hw)]
            Kg::Hw($x, $p) => $e,
            #[cfg(slh_rust_bonsai)]
            Kg::Blake2($x, $p) => $e,
            #[cfg(slh_rust_eip8504)]
            Kg::Keccak($x, $p) => $e,
            #[cfg(slh_rust_eip8141)]
            Kg::KeccakC($x, $p) => $e,
        }
    };
}

/// This instance's id for the shared session storage (the generator sets
/// it per instance).
const INSTANCE_ID: u32 = 1;

// The sessions live in one buffer that every instance shares
// (super::slh_rust_shared): one runs at a time, and the RAM is secmon's.
const _: () = assert!(super::slh_rust_shared::fits::<(Sess, Kg)>());

fn sessions() -> &'static mut (Sess, Kg) {
    // SAFETY: one call at a time; the buffer holds this instance's pair
    // once claimed (another instance's is wiped and replaced first).
    unsafe { super::slh_rust_shared::claim(INSTANCE_ID, || (Sess::None, Kg::None)) }
}

fn sess() -> &'static mut Sess {
    &mut sessions().0
}

fn kg() -> &'static mut Kg {
    &mut sessions().1
}

// ---------------------------------------------------------------------------
// Why the last operation failed (SLH_SECURE_OP_LAST_ERROR): bits 28..31 the
// operation (E_OP_*), 24..27 the reason (an Error's place + 1, or E_*),
// 12..23 the step (stepped signing: the steps run; known answers: the
// operation that differs), 0..11 the progress then, per mille of the
// total. 0: none in the last operation (the dispatcher clears it before
// each). The dispatcher adds 10 check (13 signature, 14 PK.root differs),
// 11 hash-level known answers, 12 official vectors (slh_rust.h);
// core/src/apps/benchmark/slh.py decodes it.
// ---------------------------------------------------------------------------

const E_OP_KEYGEN: u32 = 1;
const E_OP_SIGN: u32 = 2;
const E_OP_VERIFY: u32 = 3;
const E_OP_SIGN_BEGIN: u32 = 4;
const E_OP_SIGN_STEP: u32 = 5;
const E_OP_SIGN_FINISH: u32 = 6;
const E_OP_KEYGEN_BEGIN: u32 = 7;
const E_OP_KEYGEN_STEP: u32 = 8;
const E_OP_KEYGEN_FINISH: u32 = 9;
/// Not an Error: unfinished (finish before the last step).
const E_INCOMPLETE: u32 = 12;
/// Not an Error: the signature does not verify.
const E_REJECTED: u32 = 15;
/// Not an Error: refused before the signer ran (set, key or buffer).
const E_ARGS: u32 = 0;

static mut LAST_ERROR: u32 = 0;
static mut STEPS_RUN: u32 = 0;

fn err_code(e: trezor_slh::Error) -> u32 {
    e as u32 + 1
}

/// Records a failure: op, reason, step, progress (done, total).
fn note(op: u32, why: u32, step: u32, progress: (u32, u32)) {
    let permille = if progress.1 == 0 {
        0
    } else {
        (u64::from(progress.0) * 1000 / u64::from(progress.1)) as u32
    };
    let code = op << 28 | (why & 0xf) << 24 | (step & 0xfff) << 12 | permille.min(0xfff);
    // SAFETY: one call at a time.
    unsafe { *addr_of_mut!(LAST_ERROR) = code };
}

fn steps_run() -> &'static mut u32 {
    // SAFETY: one call at a time.
    unsafe { &mut *addr_of_mut!(STEPS_RUN) }
}

/// The last failure's code (see above); 0: none.
#[unsafe(no_mangle)]
pub extern "C" fn slh_rust_last_error() -> u32 {
    // SAFETY: one call at a time.
    unsafe { *addr_of_mut!(LAST_ERROR) }
}

/// A failure the C dispatcher found (its known-answer checks): op, reason
/// and detail as the code's fields.
#[unsafe(no_mangle)]
pub extern "C" fn slh_rust_note(op: u32, why: u32, step: u32) {
    note(op, why, step, (0, 0));
}

/// What the signer is built with: SLH_SECURE_FEATURE_* bits.
#[unsafe(no_mangle)]
pub extern "C" fn slh_rust_features() -> u32 {
    use trezor_slh::config as c;
    (if c::HAVE_VERIFY { 1 } else { 0 })
        | (if c::HAVE_REDUNDANT { 2 } else { 0 })
        | 8
        | (if c::REDUNDANT_PER_STEP { 0x20 } else { 0 })
}

/// Whether the signer computes (variant, params).
#[unsafe(no_mangle)]
pub extern "C" fn slh_rust_fits(variant: u32, params: u32) -> bool {
    params_of(variant, params).is_some()
}

/// The hash-level known answers' inputs (sec/slh/bench/slh_bench.c): F, H,
/// PRF, T over 35 nodes in uneven pieces, a chain, a WOTS leaf, into
/// out[op]; n, or 0.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn slh_rust_kat(variant: u32, out: *mut [u8; 20]) -> u32 {
    if cfg!(slh_rust_min) {
        return 0; // production-shaped glue: not built
    }
    // SAFETY: the C caller's uint8_t out[6][20].
    let out = unsafe { core::slice::from_raw_parts_mut(out, 6) };
    with_backend!(variant, b => kat(b, out), 0)
}

fn kat<B: Backend>(b: &B, out: &mut [[u8; 20]]) -> u32 {
    use trezor_slh::{Adrs, Stream};
    let blake = b.name() == "blake2";
    let (n, wots) = if blake { (20, (53, 8)) } else { (16, (35, 16)) };
    let mut data = [0u8; 64 * 20];
    for (i, d) in data.iter_mut().enumerate() {
        *d = (7 * i + 1) as u8;
    }
    let pk: [u8; 20] = core::array::from_fn(|i| i as u8);
    let sk: [u8; 20] = core::array::from_fn(|i| 0x80 + i as u8);
    let hc = HashCtx::new(b, &pk[..n], &sk[..n]);
    let mut node = Adrs::new(b.adrs_layout());
    node.set_layer(3);
    node.set_tree(0x0102030405060708);
    node.set_type(types::FORS_TREE);
    node.set_word(1, 7);
    node.set_word(2, 9);
    node.set_word(3, 0x1234);
    let mut ch = Adrs::new(b.adrs_layout());
    ch.set_layer(2);
    ch.set_tree(0x1122334455667788);
    ch.set_type(types::WOTS_HASH);
    ch.set_word(1, 5);
    ch.set_word(2, 6);
    b.thash(&hc, &mut out[0][..n], &node, &data[..n]);
    b.thash(&hc, &mut out[1][..n], &node, &data[..2 * n]);
    b.thash(&hc, &mut out[2][..n], &node, hc.sk_seed());
    let mut st = Stream::default();
    b.t_begin(&mut st, &hc, &node);
    const PIECES: [usize; 9] = [1, 5, 17, 64, 3, 128, 63, 0, 200];
    let (mut done, total, mut i) = (0, 35 * n, 0);
    while done < total {
        let take = PIECES[i].min(total - done);
        b.t_absorb(&mut st, &data[done..done + take]);
        done += take;
        i = (i + 1) % 9;
    }
    b.t_finish(&mut st, &mut out[3][..n]);
    let mut x = [0u8; 20];
    x[..n].copy_from_slice(&data[..n]);
    trezor_slh::hash_chain(b, &hc, &mut x[..n], &ch, 3, 15);
    out[4][..n].copy_from_slice(&x[..n]);
    let w = WotsParams {
        len: wots.0,
        w: wots.1,
        bulk: false,
        start: 0,
        stride: 0,
    };
    trezor_slh::wots_pk(b, &hc, &mut out[5][..n], &w, 4, 0x0a0b0c0d0e, 77);
    n as u32
}

/// Keygen from seed into the packed key, the top cache filled (cache NULL:
/// none). 1, or 0.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn slh_rust_keygen(
    variant: u32,
    params: u32,
    seed: *const u8,
    seed_len: usize,
    key: *mut u8,
    cache: *mut u8,
    cache_len: usize,
) -> u32 {
    let Some(p) = params_of(variant, params) else {
        return 0;
    };
    let (seed, out) = unsafe { (sl(seed, seed_len), sl_mut(key, key_bytes(p))) };
    let cache = if cache.is_null() {
        None
    } else {
        Some(unsafe { sl_mut(cache, cache_len) })
    };
    let r = with_backend!(variant, b => trezor_slh::keygen(p, b, seed, cache), return 0);
    match r {
        Ok(k) => {
            key_store(&k, p, out);
            1
        }
        Err(e) => {
            note(E_OP_KEYGEN, err_code(e), 0, (0, 0));
            0
        }
    }
}

/// One-call signing of msg with the packed key (mode 0 fast, 1 redundant,
/// 2 verified; opt_rand NULL: deterministic); the length, or 0.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn slh_rust_sign(
    variant: u32,
    params: u32,
    key: *const u8,
    msg: *const u8,
    msg_len: usize,
    opt_rand: *const u8,
    cache: *const u8,
    cache_len: usize,
    mode: u32,
    sig: *mut u8,
    sig_len: usize,
) -> usize {
    if cfg!(slh_rust_min) {
        return 0; // production-shaped glue: not built
    }
    let Some(p) = params_of(variant, params) else {
        return 0;
    };
    let n = usize::from(p.n);
    let Ok(k) = Key::from_bytes(p, unsafe { sl(key, key_bytes(p)) }) else {
        note(E_OP_SIGN, E_ARGS, 0, (0, 0));
        return 0;
    };
    let (msg, rnd, tc, sig) = unsafe {
        (
            sl(msg, msg_len),
            opt(opt_rand, n),
            opt(cache, cache_len),
            sl_mut(sig, sig_len),
        )
    };
    let m = match mode {
        1 => SignMode::Redundant,
        2 => SignMode::Verified,
        _ => SignMode::Fast,
    };
    let pl = plat();
    let r = with_backend!(
        variant, b => trezor_slh::sign_checked(p, b, pl, m, &k, msg, rnd, tc, sig),
        return 0
    );
    match r {
        Ok(len) => len,
        Err(e) => {
            note(E_OP_SIGN, err_code(e), 0, (0, 0));
            0
        }
    }
}

/// Verification; 1 if the signature verifies.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn slh_rust_verify(
    variant: u32,
    params: u32,
    pk_seed: *const u8,
    pk_root: *const u8,
    msg: *const u8,
    msg_len: usize,
    sig: *const u8,
    sig_len: usize,
) -> u32 {
    let Some(p) = params_of(variant, params) else {
        return 0;
    };
    let n = usize::from(p.n);
    let (s, r, m, g) = unsafe {
        (
            sl(pk_seed, n),
            sl(pk_root, n),
            sl(msg, msg_len),
            sl(sig, sig_len),
        )
    };
    // Without `verify` (SLH_HAVE_VERIFY=0) nothing verifies.
    #[cfg(slh_rust_have_verify)]
    let ok = with_backend!(variant, b => trezor_slh::verify(p, b, s, r, m, g), false);
    #[cfg(not(slh_rust_have_verify))]
    let ok = {
        let _ = (variant, s, r, m, g);
        false
    };
    if !ok {
        note(E_OP_VERIFY, E_REJECTED, 0, (0, 0));
    }
    u32::from(ok)
}

/// Starts a stepped signature (steps: SLH_STEPS_* bits) with the packed
/// key; the total progress, or 0.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn slh_rust_sign_begin(
    variant: u32,
    params: u32,
    key: *const u8,
    msg: *const u8,
    msg_len: usize,
    cache: *const u8,
    cache_len: usize,
    sig: *mut u8,
    sig_len: usize,
    steps: u32,
) -> u32 {
    slh_rust_sign_abort(sig, sig_len);
    let Some(p) = params_of(variant, params) else {
        return 0;
    };
    let Ok(k) = Key::from_bytes(p, unsafe { sl(key, key_bytes(p)) }) else {
        note(E_OP_SIGN_BEGIN, E_ARGS, 0, (0, 0));
        return 0;
    };
    *steps_run() = 0;
    // SAFETY: the caller's message and cache stay where they are while the
    // session runs (the step calls repoint the cache, as the C does).
    let (msg, tc, sig): (&[u8], Option<&'static [u8]>, &mut [u8]) = unsafe {
        (
            sl(msg, msg_len),
            opt(cache, cache_len),
            sl_mut(sig, sig_len),
        )
    };
    let pl = plat();
    let st = Steps(steps as u8 & 3);
    let s = sess();
    macro_rules! begin {
        ($v:ident, $b:expr) => {{
            *s = Sess::$v(SignSession::new(p, $b));
            if let Sess::$v(x) = s {
                match x.begin(pl, &k, msg, None, tc, sig, st) {
                    Ok(_) => return x.progress().1,
                    Err(e) => note(E_OP_SIGN_BEGIN, err_code(e), 0, (0, 0)),
                }
            }
        }};
    }
    match variant {
        #[cfg(not(slh_rust_hw))]
        RUST_SHA2 => begin!(Sha2, &Sha2),
        #[cfg(slh_rust_hw)]
        RUST_SHA2_HW => begin!(Hw, hw::backend()),
        #[cfg(slh_rust_bonsai)]
        RUST_BLAKE2 => begin!(Blake2, &Blake2),
        #[cfg(slh_rust_eip8504)]
        RUST_KECCAK => begin!(Keccak, &Keccak),
        #[cfg(slh_rust_eip8141)]
        RUST_KECCAK_C => begin!(KeccakC, &KeccakC),
        _ => {}
    }
    *s = Sess::None;
    0
}

/// The next step; the progress done, or 0 (the session ended).
#[unsafe(no_mangle)]
pub unsafe extern "C" fn slh_rust_sign_step(
    msg: *const u8,
    msg_len: usize,
    cache: *const u8,
    cache_len: usize,
    sig: *mut u8,
    sig_len: usize,
) -> u32 {
    let (msg, sig) = unsafe { (sl(msg, msg_len), sl_mut(sig, sig_len)) };
    let tc: Option<&'static [u8]> = unsafe { opt(cache, cache_len) };
    let pl = plat();
    let s = sess();
    let r = with_sess!(s, x => {
        if let Some(c) = tc {
            x.set_top_cache(c);
        }
        *steps_run() += 1;
        let at = x.progress();
        match x.step(pl, msg, sig) {
            Ok(_) => x.progress().0,
            Err(e) => {
                note(E_OP_SIGN_STEP, err_code(e), *steps_run(), at);
                0
            }
        }
    }, {
        note(E_OP_SIGN_STEP, err_code(trezor_slh::Error::Inactive), *steps_run(), (0, 0));
        0
    });
    if r == 0 {
        *s = Sess::None;
    }
    r
}

/// The signature's length once every step is done, else 0; the session
/// ends.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn slh_rust_sign_finish(sig: *mut u8, sig_len: usize) -> usize {
    let sig = unsafe { sl_mut(sig, sig_len) };
    let pl = plat();
    let s = sess();
    let r = with_sess!(s, x => {
        let at = x.progress();
        let r = x.finish(pl, sig);
        if r == 0 {
            note(E_OP_SIGN_FINISH, E_INCOMPLETE, *steps_run(), at);
        }
        r
    }, {
        note(E_OP_SIGN_FINISH, err_code(trezor_slh::Error::Inactive), *steps_run(), (0, 0));
        0
    });
    *s = Sess::None;
    r
}

/// Ends a session in progress.
#[unsafe(no_mangle)]
pub extern "C" fn slh_rust_sign_abort(sig: *mut u8, sig_len: usize) {
    let sig = unsafe { sl_mut(sig, sig_len) };
    let s = sess();
    with_sess!(s, x => x.abort(sig), ());
    *s = Sess::None;
}

/// Starts a stepped keygen from seed; the total progress, or 0.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn slh_rust_keygen_begin(
    variant: u32,
    params: u32,
    seed: *const u8,
    seed_len: usize,
) -> u32 {
    if cfg!(slh_rust_min) {
        return 0; // production-shaped glue: not built
    }
    slh_rust_keygen_abort();
    let Some(p) = params_of(variant, params) else {
        return 0;
    };
    let seed = unsafe { sl(seed, seed_len) };
    let k = kg();
    macro_rules! begin {
        ($v:ident, $b:expr) => {{
            *k = Kg::$v(KeygenSession::new(p, $b), p);
            if let Kg::$v(x, _) = k {
                match x.begin(seed) {
                    Ok(_) => return x.progress().1,
                    Err(e) => note(E_OP_KEYGEN_BEGIN, err_code(e), 0, (0, 0)),
                }
            }
        }};
    }
    match variant {
        #[cfg(not(slh_rust_hw))]
        RUST_SHA2 => begin!(Sha2, &Sha2),
        #[cfg(slh_rust_hw)]
        RUST_SHA2_HW => begin!(Hw, hw::backend()),
        #[cfg(slh_rust_bonsai)]
        RUST_BLAKE2 => begin!(Blake2, &Blake2),
        #[cfg(slh_rust_eip8504)]
        RUST_KECCAK => begin!(Keccak, &Keccak),
        #[cfg(slh_rust_eip8141)]
        RUST_KECCAK_C => begin!(KeccakC, &KeccakC),
        _ => {}
    }
    *k = Kg::None;
    0
}

/// The next slice of the top tree into the cache; the progress done, or 0.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn slh_rust_keygen_step(cache: *mut u8, cache_len: usize) -> u32 {
    if cfg!(slh_rust_min) {
        return 0; // production-shaped glue: not built
    }
    let cache = unsafe { sl_mut(cache, cache_len) };
    let k = kg();
    let r = with_kg!(k, x, _p => {
        let at = x.progress();
        match x.step(cache) {
            Ok(_) => x.progress().0,
            Err(e) => {
                note(E_OP_KEYGEN_STEP, err_code(e), 0, at);
                0
            }
        }
    }, 0);
    if r == 0 {
        *k = Kg::None;
    }
    r
}

/// The key into the packed buffer once every step is done: 1, else 0.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn slh_rust_keygen_finish(key: *mut u8, key_len: usize) -> u32 {
    if cfg!(slh_rust_min) {
        return 0; // production-shaped glue: not built
    }
    let out = unsafe { sl_mut(key, key_len) };
    let k = kg();
    let r = with_kg!(k, x, p => match x.finish() {
        Ok(key) if out.len() >= key_bytes(p) => {
            key_store(&key, p, out);
            1
        }
        Ok(_) => {
            note(E_OP_KEYGEN_FINISH, err_code(trezor_slh::Error::BufferTooSmall), 0, (0, 0));
            0
        }
        Err(e) => {
            note(E_OP_KEYGEN_FINISH, err_code(e), 0, (0, 0));
            0
        }
    }, 0);
    *k = Kg::None;
    r
}

/// Ends a keygen in progress.
#[unsafe(no_mangle)]
pub extern "C" fn slh_rust_keygen_abort() {
    let k = kg();
    with_kg!(k, x, _p => x.abort(), ());
    *k = Kg::None;
}

// ---------------------------------------------------------------------------
// The schemes, for their official vectors
// ---------------------------------------------------------------------------

/// SHRINCS keygen of seed with the structure into the 82-byte key.
#[cfg(slh_rust_shrincs)]
#[unsafe(no_mangle)]
pub unsafe extern "C" fn slh_rust_shrincs_keygen(
    seed: *const u8,
    shape: u8,
    depth: u8,
    sk: *mut u8,
) -> u32 {
    if cfg!(slh_rust_min) {
        return 0; // production-shaped glue: not built
    }
    let (seed, out) = unsafe { (sl(seed, 48), sl_mut(sk, shrincs::SECKEY_BYTES)) };
    let Ok(seed) = <&[u8; 48]>::try_from(seed) else {
        return 0;
    };
    match shrincs::keygen(sha2(), seed, shape, depth, None) {
        Ok(k) => {
            out.copy_from_slice(&k.serialize());
            1
        }
        Err(_) => 0,
    }
}

/// The deterministic stateless signature of msg (no context) with the
/// 82-byte key, fast; the length, or 0.
#[cfg(slh_rust_shrincs)]
#[unsafe(no_mangle)]
pub unsafe extern "C" fn slh_rust_shrincs_sign(
    sk: *const u8,
    msg: *const u8,
    msg_len: usize,
    sig: *mut u8,
    sig_len: usize,
) -> usize {
    if cfg!(slh_rust_min) {
        return 0; // production-shaped glue: not built
    }
    let (sk, msg, sig) = unsafe {
        (
            sl(sk, shrincs::SECKEY_BYTES),
            sl(msg, msg_len),
            sl_mut(sig, sig_len),
        )
    };
    let Ok(sk) = <&[u8; 82]>::try_from(sk) else {
        return 0;
    };
    let key = shrincs::ShrincsKey::parse(sk);
    let pl = plat();
    shrincs::sign_stateless(
        sha2(),
        pl,
        &key,
        msg,
        &[],
        None,
        None,
        SignMode::Fast,
        sig,
    )
    .unwrap_or(0)
}

/// SHRINCS verification (no context).
#[cfg(slh_rust_shrincs)]
#[unsafe(no_mangle)]
pub unsafe extern "C" fn slh_rust_shrincs_verify(
    pk: *const u8,
    msg: *const u8,
    msg_len: usize,
    sig: *const u8,
    sig_len: usize,
) -> u32 {
    if cfg!(slh_rust_min) {
        return 0; // production-shaped glue: not built
    }
    let (pk, msg, sig) = unsafe {
        (
            sl(pk, shrincs::PUBKEY_BYTES),
            sl(msg, msg_len),
            sl(sig, sig_len),
        )
    };
    #[cfg(slh_rust_have_verify)]
    return u32::from(shrincs::verify(sha2(), pk, msg, &[], sig));
    #[cfg(not(slh_rust_have_verify))]
    {
        let _ = (pk, msg, sig);
        0
    }
}

/// Bonsai regular keygen of (K, S) into the packed key.
#[cfg(slh_rust_bonsai)]
#[unsafe(no_mangle)]
pub unsafe extern "C" fn slh_rust_bonsai_keygen(
    secret: *const u8,
    s: *const u8,
    key: *mut u8,
) -> u32 {
    if cfg!(slh_rust_min) {
        return 0; // production-shaped glue: not built
    }
    let (secret, s, out) = unsafe {
        (
            sl(secret, 40),
            sl(s, 20),
            sl_mut(key, key_bytes(&PARAMS_BONSAI)),
        )
    };
    let (Ok(secret), Ok(s)) = (<&[u8; 40]>::try_from(secret), <&[u8; 20]>::try_from(s)) else {
        return 0;
    };
    match bonsai::keygen(secret, s, bonsai::Mode::Regular, None) {
        Ok(k) => {
            key_store(&k, &PARAMS_BONSAI, out);
            1
        }
        Err(_) => 0,
    }
}

/// The Bonsai regular signature of msg under ctx with the packed key,
/// fast; the length, or 0.
#[cfg(slh_rust_bonsai)]
#[unsafe(no_mangle)]
pub unsafe extern "C" fn slh_rust_bonsai_sign(
    key: *const u8,
    msg: *const u8,
    msg_len: usize,
    ctx: *const u8,
    ctx_len: usize,
    sig: *mut u8,
    sig_len: usize,
) -> usize {
    if cfg!(slh_rust_min) {
        return 0; // production-shaped glue: not built
    }
    let p = &PARAMS_BONSAI;
    let (key, msg, ctx, sig) = unsafe {
        (
            sl(key, key_bytes(p)),
            sl(msg, msg_len),
            sl(ctx, ctx_len),
            sl_mut(sig, sig_len),
        )
    };
    let Ok(k) = Key::from_bytes(p, key) else {
        return 0;
    };
    let pl = plat();
    bonsai::sign(
        pl,
        bonsai::Mode::Regular,
        &k,
        msg,
        ctx,
        None,
        SignMode::Fast,
        sig,
    )
    .unwrap_or(0)
}

/// ZIP 274 verification.
#[cfg(slh_rust_bonsai)]
#[unsafe(no_mangle)]
pub unsafe extern "C" fn slh_rust_bonsai_verify(
    pk: *const u8,
    msg: *const u8,
    msg_len: usize,
    ctx: *const u8,
    ctx_len: usize,
    sig: *const u8,
    sig_len: usize,
) -> u32 {
    if cfg!(slh_rust_min) {
        return 0; // production-shaped glue: not built
    }
    let (pk, msg, ctx, sig) = unsafe {
        (
            sl(pk, bonsai::PK_BYTES),
            sl(msg, msg_len),
            sl(ctx, ctx_len),
            sl(sig, sig_len),
        )
    };
    #[cfg(slh_rust_have_verify)]
    return u32::from(bonsai::verify(pk, msg, ctx, sig));
    #[cfg(not(slh_rust_have_verify))]
    {
        let _ = (pk, msg, ctx, sig);
        0
    }
}

/// EIP-8141 keygen of the 32-byte seed into the packed key, the top cache
/// filled.
#[cfg(slh_rust_eip8141)]
#[unsafe(no_mangle)]
pub unsafe extern "C" fn slh_rust_eip8141_keygen(
    seed: *const u8,
    key: *mut u8,
    cache: *mut u8,
    cache_len: usize,
) -> u32 {
    if cfg!(slh_rust_min) {
        return 0; // production-shaped glue: not built
    }
    let (seed, out, cache) = unsafe {
        (
            sl(seed, 32),
            sl_mut(key, key_bytes(&PARAMS_EIP8141)),
            sl_mut(cache, cache_len),
        )
    };
    match eip8141::keygen(seed, Some(cache)) {
        Ok(k) => {
            key_store(&k, &PARAMS_EIP8141, out);
            1
        }
        Err(_) => 0,
    }
}

/// EIP-8504 keygen of the 32-byte seed into the packed key, the top cache
/// filled.
#[cfg(slh_rust_eip8504)]
#[unsafe(no_mangle)]
pub unsafe extern "C" fn slh_rust_eip8504_keygen(
    seed: *const u8,
    key: *mut u8,
    cache: *mut u8,
    cache_len: usize,
) -> u32 {
    if cfg!(slh_rust_min) {
        return 0; // production-shaped glue: not built
    }
    let (seed, out, cache) = unsafe {
        (
            sl(seed, 32),
            sl_mut(key, key_bytes(&PARAMS_EIP8504)),
            sl_mut(cache, cache_len),
        )
    };
    match eip8504::keygen(seed, Some(cache)) {
        Ok(k) => {
            key_store(&k, &PARAMS_EIP8504, out);
            1
        }
        Err(_) => 0,
    }
}

// Where the C's build has a scheme the Rust one does not (host tests with
// other defines than the C's flags): the entry points refuse.
#[cfg(not(slh_rust_shrincs))]
mod no_shrincs {
    #[unsafe(no_mangle)]
    pub extern "C" fn slh_rust_shrincs_keygen(_: *const u8, _: u8, _: u8, _: *mut u8) -> u32 {
        0
    }
    #[unsafe(no_mangle)]
    pub extern "C" fn slh_rust_shrincs_sign(
        _: *const u8,
        _: *const u8,
        _: usize,
        _: *mut u8,
        _: usize,
    ) -> usize {
        0
    }
    #[unsafe(no_mangle)]
    pub extern "C" fn slh_rust_shrincs_verify(
        _: *const u8,
        _: *const u8,
        _: usize,
        _: *const u8,
        _: usize,
    ) -> u32 {
        0
    }
}

#[cfg(not(slh_rust_bonsai))]
mod no_bonsai {
    #[unsafe(no_mangle)]
    pub extern "C" fn slh_rust_bonsai_keygen(_: *const u8, _: *const u8, _: *mut u8) -> u32 {
        0
    }
    #[unsafe(no_mangle)]
    pub extern "C" fn slh_rust_bonsai_sign(
        _: *const u8,
        _: *const u8,
        _: usize,
        _: *const u8,
        _: usize,
        _: *mut u8,
        _: usize,
    ) -> usize {
        0
    }
    #[unsafe(no_mangle)]
    pub extern "C" fn slh_rust_bonsai_verify(
        _: *const u8,
        _: *const u8,
        _: usize,
        _: *const u8,
        _: usize,
        _: *const u8,
        _: usize,
    ) -> u32 {
        0
    }
}

#[cfg(not(slh_rust_eip8141))]
#[unsafe(no_mangle)]
pub extern "C" fn slh_rust_eip8141_keygen(_: *const u8, _: *mut u8, _: *mut u8, _: usize) -> u32 {
    0
}

#[cfg(not(slh_rust_eip8504))]
#[unsafe(no_mangle)]
pub extern "C" fn slh_rust_eip8504_keygen(_: *const u8, _: *mut u8, _: *mut u8, _: usize) -> u32 {
    0
}

// ---------------------------------------------------------------------------
// The entry points for the C dispatcher (slh_rust.h: slh_rust_vt), in one
// table per instance (sec/build.rs generates the instances, slh_rust_cfg.rs).
// ---------------------------------------------------------------------------

#[cfg(not(slh_rust_bonsai))]
use no_bonsai::*;
#[cfg(not(slh_rust_shrincs))]
use no_shrincs::*;

/// The entry points, in slh_rust_vt's order.
#[repr(C)]
pub struct Vt {
    stat: unsafe extern "C" fn(u32) -> u32,
    stat_add: unsafe extern "C" fn(u32, u32),
    last_error: unsafe extern "C" fn() -> u32,
    note: unsafe extern "C" fn(u32, u32, u32),
    features: unsafe extern "C" fn() -> u32,
    fits: unsafe extern "C" fn(u32, u32) -> bool,
    kat: unsafe extern "C" fn(u32, *mut [u8; 20]) -> u32,
    keygen: unsafe extern "C" fn(u32, u32, *const u8, usize, *mut u8, *mut u8, usize) -> u32,
    sign: unsafe extern "C" fn(
        u32,
        u32,
        *const u8,
        *const u8,
        usize,
        *const u8,
        *const u8,
        usize,
        u32,
        *mut u8,
        usize,
    ) -> usize,
    verify: unsafe extern "C" fn(
        u32,
        u32,
        *const u8,
        *const u8,
        *const u8,
        usize,
        *const u8,
        usize,
    ) -> u32,
    sign_begin: unsafe extern "C" fn(
        u32,
        u32,
        *const u8,
        *const u8,
        usize,
        *const u8,
        usize,
        *mut u8,
        usize,
        u32,
    ) -> u32,
    sign_step: unsafe extern "C" fn(*const u8, usize, *const u8, usize, *mut u8, usize) -> u32,
    sign_finish: unsafe extern "C" fn(*mut u8, usize) -> usize,
    sign_abort: unsafe extern "C" fn(*mut u8, usize),
    keygen_begin: unsafe extern "C" fn(u32, u32, *const u8, usize) -> u32,
    keygen_step: unsafe extern "C" fn(*mut u8, usize) -> u32,
    keygen_finish: unsafe extern "C" fn(*mut u8, usize) -> u32,
    keygen_abort: unsafe extern "C" fn(),
    shrincs_keygen: unsafe extern "C" fn(*const u8, u8, u8, *mut u8) -> u32,
    shrincs_sign: unsafe extern "C" fn(*const u8, *const u8, usize, *mut u8, usize) -> usize,
    shrincs_verify: unsafe extern "C" fn(*const u8, *const u8, usize, *const u8, usize) -> u32,
    bonsai_keygen: unsafe extern "C" fn(*const u8, *const u8, *mut u8) -> u32,
    bonsai_sign: unsafe extern "C" fn(
        *const u8,
        *const u8,
        usize,
        *const u8,
        usize,
        *mut u8,
        usize,
    ) -> usize,
    bonsai_verify: unsafe extern "C" fn(
        *const u8,
        *const u8,
        usize,
        *const u8,
        usize,
        *const u8,
        usize,
    ) -> u32,
    eip8141_keygen: unsafe extern "C" fn(*const u8, *mut u8, *mut u8, usize) -> u32,
    eip8504_keygen: unsafe extern "C" fn(*const u8, *mut u8, *mut u8, usize) -> u32,
}

/// This instance's table (renamed per instance by the generator).
#[unsafe(export_name = "SLH_RUST_VT_INSTANCE")]
pub static SLH_RUST_VT_INSTANCE: Vt = Vt {
    stat: slh_rust_stat,
    stat_add: slh_rust_stat_add,
    last_error: slh_rust_last_error,
    note: slh_rust_note,
    features: slh_rust_features,
    fits: slh_rust_fits,
    kat: slh_rust_kat,
    keygen: slh_rust_keygen,
    sign: slh_rust_sign,
    verify: slh_rust_verify,
    sign_begin: slh_rust_sign_begin,
    sign_step: slh_rust_sign_step,
    sign_finish: slh_rust_sign_finish,
    sign_abort: slh_rust_sign_abort,
    keygen_begin: slh_rust_keygen_begin,
    keygen_step: slh_rust_keygen_step,
    keygen_finish: slh_rust_keygen_finish,
    keygen_abort: slh_rust_keygen_abort,
    shrincs_keygen: slh_rust_shrincs_keygen,
    shrincs_sign: slh_rust_shrincs_sign,
    shrincs_verify: slh_rust_shrincs_verify,
    bonsai_keygen: slh_rust_bonsai_keygen,
    bonsai_sign: slh_rust_bonsai_sign,
    bonsai_verify: slh_rust_bonsai_verify,
    eip8141_keygen: slh_rust_eip8141_keygen,
    eip8504_keygen: slh_rust_eip8504_keygen,
};
