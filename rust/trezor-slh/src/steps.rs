//! Signing in steps, the one signing engine: R and the digest, then FORS (a
//! tree per step, or all at once), then a layer per step; the redundant
//! computation; key generation in steps.
//!
//! The caller's memory (the message, the signature buffer) is passed to
//! every step, as a secure-world entry point receives it.
//!
//! A session is its references (the set, the backend, the top cache) and
//! its data ([`SessionData`]): integers and byte arrays, all zero while no
//! signature is under way, zeroed in one call. A started session is refused
//! at one place (`refuse`), whatever the reason: the signature buffer and
//! the session are zeroed. So is the buffer zeroed by a `finish` that
//! ends a session before its last step.
//!
//! The fault countermeasures (each a feature of Cargo.toml but the last,
//! which is always built). Together: no single fault (a wrong result, a
//! skipped instruction, a flipped stored bit) gets a faulty signature out.
//! - `redundant`: the signature is computed twice. A unit is a FORS tree
//!   (its secret leaf and path) or a layer (its WOTS signature and path).
//!   Pass 1 writes nothing to the caller: it keeps the first
//!   [`UNIT_SHA_LEN`] bytes of each unit's SHA-256. Pass 2 starts again
//!   from R (nothing else of pass 1 is kept), recomputes each unit and
//!   writes it to the caller only if its digest is pass 1's
//!   (`run_unit`). A wrong computation in either pass refuses the
//!   signature.
//! - `decode-twice`: what both passes derive alike from the digest is read
//!   a second, different way: each layer's tree and leaf (`pass_pos`), the
//!   FORS indices (core.rs, `fors_sign_tree`) and the WOTS digits (core.rs,
//!   `wots_digits`). A difference refuses.
//! - `r-twice`, `r-thrice`: R, which both passes share, is derived again at
//!   the switch to pass 2 and a third time as pass 2's first step starts,
//!   its search replayed each time (`r_replay`). A redundant signature's R
//!   stays in the session until then: begin writes nothing to the caller,
//!   and R is the first thing pass 2 writes. A difference refuses.
//! - `memory-check`: each operation (begin, every step) is a window of the
//!   platform's memory-error flags ([`Platform::memory_begin`],
//!   [`Platform::memory_end`]); an error in a window refuses.
//! - the set and the hash bound to the key (always built): only a set the
//!   build lists is signed with, on a backend that names its function
//!   family, and only the set and family the key records (keygen wrote a
//!   digest of both into the key). Begin checks them before their first
//!   use; every step holds the session's reference to the set to the copy
//!   begin stored (`params_intact`); and the set is hashed again through
//!   that reference, and the backend asked its family again, against the
//!   key's record, before pass 2 writes a unit and in the last step
//!   (`set_intact`). A fault that swapped the table or the hash would else
//!   give two passes that agree on it.
//!
//! The key's secret seed is the other value both passes share (the hash
//! context is built once, in begin). The top layer ties it to PK.root: the
//! layer's root, with the signing key pair's leaf computed from the seed
//! (never taken from the top cache), must be PK.root before the layer's
//! path is released (`sign_unit`).

use core::hint::black_box;
use core::mem::ManuallyDrop;
use core::ops::BitOr;
use core::sync::atomic::{Ordering, compiler_fence};

use crate::adrs::{Adrs, types};
use crate::config;
use crate::core::{
    Positions, R_MAX_TRIES, fors_sign_tree, in_kept, keygen_key, layer_root, parse_positions,
    prune_up, tree_node, wots_adrs, wots_leaf, wots_sign,
};
#[cfg(slh_redundant)]
use crate::hash::sha256::Sha256;
use crate::hash::{Backend, HashCtx, Stream};
use crate::msg::{Msg, RBase, h_msg};
use crate::params::Params;
use crate::platform::Platform;
#[cfg(any(slh_redundant, slh_test_hooks))]
use crate::platform::test_skip;
use crate::util::wipe;
use crate::{Error, Key, MAX_DIGEST, MAX_K, MAX_N, MAX_TREE_H};
#[cfg(slh_redundant)]
use crate::{MAX_D, UNIT_MAX, UNIT_SHA_LEN};

// Why a pass's unit failed, when not for a fault (0): kept as a byte, so
// the session's data is plain.
const WHY_GRINDING: u8 = 1;
const WHY_ROOT: u8 = 2;

/// How the steps cut a signature, as flags.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub struct Steps(pub u8);

impl Steps {
    /// A step per FORS tree, then per layer: k + d steps.
    pub const FORS_TREES: Steps = Steps(0);
    /// All of FORS in one step, then the layers: 1 + d.
    pub const FORS_ONCE: Steps = Steps(1);
    /// The redundant computation (twice the steps).
    pub const REDUNDANT: Steps = Steps(2);
}

impl BitOr for Steps {
    type Output = Steps;
    fn bitor(self, o: Steps) -> Steps {
        Steps(self.0 | o.0)
    }
}

/// Checks of a one-call signature.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum SignMode {
    /// Two passes, each unit of the second compared with the first's before
    /// it is released: the mode to ship.
    Redundant,
    /// One pass, no check.
    Fast,
}

/// What a step left to do.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Step {
    /// More steps.
    More,
    /// The last step is done: call `finish`.
    Done,
}

/// The first bytes of SHA-256 of a unit's index and bytes: what pass 1
/// keeps of the unit and pass 2 compares its own with.
#[cfg(slh_redundant)]
fn unit_digest(u: u16, unit: &[u8]) -> [u8; UNIT_SHA_LEN] {
    let mut c = Sha256::new();
    c.update(&u.to_be_bytes());
    c.update(unit);
    let mut full = [0u8; 32];
    c.finalize_into(&mut full);
    let mut d = [0u8; UNIT_SHA_LEN];
    d.copy_from_slice(&full[..UNIT_SHA_LEN]);
    d
}

// ---------------------------------------------------------------------------
// The session
// ---------------------------------------------------------------------------

/// What one pass of a signature carries from step to step: plain data.
#[derive(Clone, Copy)]
#[repr(C)]
struct Pass {
    // The pass's next unit (FORS tree u < k, else layer u - k): the pass's
    // own count says what it computes, not the session's step.
    unit: u16,
    // Why its last unit failed, when not for a fault (WHY_*), for the
    // caller.
    why: u8,
    digest: [u8; MAX_DIGEST], // the positions are read from it
    node: [u8; MAX_N],        // the root the next layer signs
    roots: [[u8; MAX_N]; MAX_K],
}

impl Pass {
    const ZERO: Pass = Pass {
        unit: 0,
        why: 0,
        digest: [0; MAX_DIGEST],
        node: [0; MAX_N],
        roots: [[0; MAX_N]; MAX_K],
    };
}

/// A signing session's data: only integers, flags and byte arrays, and all
/// zero while no signature is under way. So the whole of it is zeroed in
/// one call ([`Self::zero`], or the platform's [`Platform::wipe_session`]),
/// and a platform may zero its `size_of` bytes with its own memzero
/// instead: all-zero bytes are the inactive session. It holds the secret
/// hash context: keep it in the signer's world.
///
/// The order of the fields is a countermeasure (`repr(C)` keeps it): every
/// secret (the hash context with SK.seed; SK.prf and opt_rand for R's
/// replays) lies before R and the unit buffer, and only public values
/// follow them (the pass under way: digest, node, roots; the progress). A
/// unit or R copied to the caller with a wrong length (one fault on the
/// length register) carries public bytes out behind it, not key bytes.
/// Laid out the other way, SK.prf followed the unit buffer directly
/// (docs/core/misc/slh-countermeasures/limits.md). Asserted below.
#[repr(C)]
pub struct SessionData {
    active: bool,
    redundant: bool,
    step: u16,
    steps: u16,
    fors_steps: u16, // steps FORS takes: k, or 1
    pass_steps: u16, // steps of one pass: fors_steps + d
    released: u16,   // units written to the caller's buffer
    // The session's reference to the set, inverted, as begin stored it:
    // every step holds the reference to it (`params_intact`).
    p_inv: usize,
    // The key's record of its set and hash family as begin copied it: the
    // set and the backend the session signs with, asked again, must give it
    // (`set_intact`).
    set_digest: [u8; 32],
    // The top layer's root must equal it before its auth path is released.
    pk_root: [u8; MAX_N],
    // The key's hash context. Zeroed with the rest: its own Drop never
    // runs.
    hc: ManuallyDrop<HashCtx>,
    // SK.prf as begin checked it against the key's record: the switch and
    // the last step check it again (`set_intact`), and R's replays take it.
    r_sk_prf: [u8; crate::MAX_SK],
    // R derived again (`r-twice`): what it takes besides SK.prf, and the
    // candidate pass 1 found (grinding).
    #[cfg(slh_r_twice)]
    r_opt: [u8; MAX_N],
    #[cfg(slh_r_twice)]
    r_cand: u32,
    // Public from here on (the order above).
    // The first pass, per unit: the first bytes of its SHA-256 (lib.rs says
    // why not all of them).
    #[cfg(slh_redundant)]
    unit_sha: [[u8; UNIT_SHA_LEN]; MAX_K + MAX_D],
    r: [u8; MAX_N], // R, kept
    #[cfg(slh_redundant)]
    unit_buf: [u8; UNIT_MAX], // a unit, until compared
    a: Pass,        // the pass under way
    done: u32,
    total: u32,
}

// The order above: every secret before R and the unit buffer, the pass
// after them.
const _: () = {
    use core::mem::{offset_of, size_of};
    let secrets_end = offset_of!(SessionData, hc) + size_of::<ManuallyDrop<HashCtx>>();
    assert!(secrets_end <= offset_of!(SessionData, r));
    assert!(offset_of!(SessionData, r_sk_prf) + crate::MAX_SK <= offset_of!(SessionData, r));
    #[cfg(slh_r_twice)]
    assert!(offset_of!(SessionData, r_opt) + MAX_N <= offset_of!(SessionData, r));
    #[cfg(slh_redundant)]
    assert!(offset_of!(SessionData, unit_buf) + UNIT_MAX <= offset_of!(SessionData, a));
    assert!(offset_of!(SessionData, r) + MAX_N <= offset_of!(SessionData, a));
};

impl SessionData {
    const ZERO: SessionData = SessionData {
        active: false,
        redundant: false,
        step: 0,
        steps: 0,
        fors_steps: 0,
        pass_steps: 0,
        released: 0,
        done: 0,
        total: 0,
        a: Pass::ZERO,
        p_inv: 0,
        set_digest: [0; 32],
        hc: ManuallyDrop::new(HashCtx::empty()),
        pk_root: [0; MAX_N],
        r: [0; MAX_N],
        #[cfg(slh_redundant)]
        unit_sha: [[0; UNIT_SHA_LEN]; MAX_K + MAX_D],
        #[cfg(slh_redundant)]
        unit_buf: [0; UNIT_MAX],
        r_sk_prf: [0; crate::MAX_SK],
        #[cfg(slh_r_twice)]
        r_opt: [0; MAX_N],
        #[cfg(slh_r_twice)]
        r_cand: 0,
    };

    /// Zeroes the data, in one call the optimizer keeps: the default of
    /// [`Platform::wipe_session`].
    #[inline(never)]
    pub fn zero(&mut self) {
        *self = Self::ZERO;
        black_box(&mut *self);
        compiler_fence(Ordering::SeqCst);
    }
}

/// A signature in steps, so a UI can show progress between them. Holds the
/// secret hash context: keep it in the signer's world. One session per
/// signature.
#[repr(C)]
pub struct SignSession<'a, B: Backend + ?Sized> {
    p: &'a Params,
    b: &'a B,
    top_cache: Option<&'a [u8]>,
    d: SessionData,
}

/// Hash units of one WOTS leaf (secrets, chains, T) and of a tree.
fn wots_leaf_units(p: &Params) -> u32 {
    u32::from(p.wots.len) * u32::from(p.wots.w) + 1
}

fn tree_units(live: u32, height: u32, leaf: u32) -> u32 {
    let leaves = 1u32 << live;
    leaves * leaf + (leaves - 1) + 2 * (height - live)
}

impl<'a> SignSession<'a, dyn Backend + 'a> {
    /// An inactive session for `params` on `backend` (one copy of the
    /// engine: through `dyn Backend`); [`Self::begin`] starts a signature.
    pub fn new(params: &'a Params, backend: &'a (dyn Backend + 'a)) -> Self {
        Self::inactive(params, backend)
    }
}

impl<'a, B: Backend + ?Sized> SignSession<'a, B> {
    fn inactive(params: &'a Params, backend: &'a B) -> Self {
        SignSession {
            p: params,
            b: backend,
            top_cache: None,
            d: SessionData::ZERO,
        }
    }

    /// Progress: done of total, in hash units (a WOTS leaf counts its chain
    /// steps, a FORS leaf 2, a tree node 1), or in steps with `small`.
    pub fn progress(&self) -> (u32, u32) {
        (self.d.done, self.d.total)
    }

    /// Whether a signature is under way.
    pub fn is_active(&self) -> bool {
        self.d.active
    }

    /// Zeroes the session: its data in one call, the platform's.
    fn clear<P: Platform + ?Sized>(&mut self, plat: &mut P) {
        self.top_cache = None;
        plat.wipe_session(&mut self.d);
    }

    /// Starts a signature: R and the digest, the pass's state. A
    /// single-pass signature's R is written to sig; a redundant one's with
    /// pass 2's first step, after it was derived again. `opt_rand`: n
    /// bytes, or None for deterministic signing (PK.seed). `top_cache`:
    /// keygen's.
    #[allow(clippy::too_many_arguments)]
    pub fn begin(
        &mut self,
        plat: &mut plat_ty!(),
        key: &Key,
        msg: &[u8],
        opt_rand: Option<&[u8]>,
        top_cache: Option<&'a [u8]>,
        sig: &mut [u8],
        steps: Steps,
    ) -> Result<(), Error> {
        self.begin_inner(plat, key, Msg::plain(msg), opt_rand, top_cache, sig, steps)
    }

    /// [`begin`](Self::begin) for the message `pre || msg`, hashed in place
    /// (a scheme's framing as `pre`); every step then takes the same two
    /// ([`step_framed`](Self::step_framed)).
    #[allow(clippy::too_many_arguments)]
    pub fn begin_framed(
        &mut self,
        plat: &mut plat_ty!(),
        key: &Key,
        pre: &[u8],
        msg: &[u8],
        opt_rand: Option<&[u8]>,
        top_cache: Option<&'a [u8]>,
        sig: &mut [u8],
        steps: Steps,
    ) -> Result<(), Error> {
        let msg = Msg { pre, body: msg };
        self.begin_inner(plat, key, msg, opt_rand, top_cache, sig, steps)
    }

    /// Begin, in a window of the memory check: an error there refuses. A
    /// refused begin leaves no session and writes nothing to sig.
    #[allow(clippy::too_many_arguments)]
    fn begin_inner<P: Platform + ?Sized>(
        &mut self,
        plat: &mut P,
        key: &Key,
        msg: Msg<'_>,
        opt_rand: Option<&[u8]>,
        top_cache: Option<&'a [u8]>,
        sig: &mut [u8],
        steps: Steps,
    ) -> Result<(), Error> {
        if config::MEMORY_CHECK {
            plat.memory_begin();
        }
        let mut r = self.begin_body(plat, key, msg, opt_rand, top_cache, sig.len(), steps);
        if config::MEMORY_CHECK && plat.memory_end() != 0 && r.is_ok() {
            r = Err(Error::Fault);
        }
        match r {
            // A single-pass signature's R goes to the caller now (the
            // buffer's length was checked). A redundant one's stays in the
            // session until it was derived again (`step_body`): begin
            // writes nothing.
            Ok(()) if !self.d.redundant => {
                let n = self.p.n();
                sig[..n].copy_from_slice(&self.d.r[..n]);
            }
            Ok(()) => {}
            Err(_) => self.clear(plat),
        }
        r
    }

    #[allow(clippy::too_many_arguments)]
    fn begin_body<P: Platform + ?Sized>(
        &mut self,
        plat: &mut P,
        key: &Key,
        msg: Msg<'_>,
        opt_rand: Option<&[u8]>,
        top_cache: Option<&'a [u8]>,
        sig_len: usize,
        steps: Steps,
    ) -> Result<(), Error> {
        self.clear(plat);
        // The session's reference to the set is read once, here: its
        // complement is made from that value before the checks below, the
        // steps hold the stored reference to it, and begin ends by checking
        // it. (Made after the checks, a reference changed in between would
        // get a complement that agrees with it.)
        let p = self.p;
        self.d.p_inv = !(p as *const Params as usize);
        if !p.is_valid() {
            return Err(Error::InvalidParams);
        }
        // The parameter set: one the build admits, and the key's (keygen
        // recorded its digest in the key). A set the key was not made for,
        // by a fault or by its caller, is refused. p is the session's own
        // reference, the one every computation reads: the steps hold it to
        // p_inv, and the set is hashed again through it (`set_intact`).
        // The backend's function family the key's too: a trait object, so
        // no address to hold it to (the firmware's glue
        // maps the caller's integer to one of its own backends); its family
        // is asked through the session's backend, as every computation
        // calls it.
        // And the key's SK.prf, the one R is derived from, the record's
        // (`params::key_commit` says why).
        let sl = p.sk_bytes();
        if p.key_record(self.b, &key.sk_prf[..sl]) != Some(key.set_digest) {
            return Err(Error::Fault);
        }
        self.d.set_digest = key.set_digest;
        // SK.prf, which `set_intact` holds to the record again, and R's
        // replays take.
        self.d.r_sk_prf[..sl].copy_from_slice(&key.sk_prf[..sl]);
        let redundant = steps.0 & Steps::REDUNDANT.0 != 0;
        // A build that ships a signer refuses anything but redundant
        // signing.
        if config::REQUIRE_REDUNDANT && !redundant {
            return Err(Error::NotRedundant);
        }
        if steps.0 & !(Steps::FORS_ONCE.0 | Steps::REDUNDANT.0) != 0
            || (redundant && !config::HAVE_REDUNDANT)
        {
            return Err(Error::Unsupported);
        }
        let n = p.n();
        if sig_len < p.sig_bytes() || top_cache.is_some_and(|c| c.len() < p.top_cache_bytes()) {
            return Err(Error::BufferTooSmall);
        }
        if opt_rand.is_some_and(|r| r.len() != n) {
            return Err(Error::BadLength);
        }
        if !p.backend_fits(self.b) {
            return Err(Error::BackendMismatch);
        }
        // The key's hash context, built in the session's slot.
        self.d.hc = ManuallyDrop::new(HashCtx::new(
            self.b,
            &key.pk_seed[..n],
            &key.sk_seed[..p.sk_bytes()],
        ));
        #[cfg(slh_bonsai)]
        if p.msg_mode == crate::MsgMode::Zip274 {
            self.d.hc.set_sk_prf(&key.sk_prf[..n]);
        }
        self.d.pk_root = key.pk_root;
        // R, the digest and the positions; pruned sets grind R until every
        // leaf is kept.
        let opt = opt_rand.unwrap_or(&key.pk_seed[..n]);
        let sk_prf = &key.sk_prf[..p.sk_bytes()];
        // (Host tests: bit 128 the base's derivation skipped; bit 16384 the
        // message's absorption skipped in it; bit 131072 the first
        // acceptable candidate passed over.)
        let faults = RFaults::of(
            plat,
            &[
                (128, RFaults::NO_BASE),
                (16384, RFaults::NO_MSG),
                (131072, RFaults::REJECT),
            ],
        );
        let d = &mut self.d;
        let _cand = r_search(
            p,
            self.b,
            &d.hc,
            sk_prf,
            opt,
            &key.pk_root[..n],
            msg,
            faults,
            &mut d.r[..n],
            &mut d.a.digest,
        )?;
        #[cfg(slh_r_twice)]
        {
            // What the later derivations of R take, and the candidate found.
            d.r_cand = _cand;
            d.r_opt[..n].copy_from_slice(opt);
        }
        d.fors_steps = if steps.0 & Steps::FORS_ONCE.0 != 0 {
            1
        } else {
            u16::from(p.k)
        };
        d.pass_steps = d.fors_steps + u16::from(p.d);
        d.steps = if redundant {
            2 * d.pass_steps
        } else {
            d.pass_steps
        };
        d.redundant = redundant;
        self.top_cache = top_cache;
        self.d.total = (0..self.d.steps).map(|i| self.step_units(i)).sum();
        // The stored reference is still the one begin read and checked.
        if !self.params_intact() {
            return Err(Error::Fault);
        }
        self.d.active = true;
        Ok(())
    }

    /// The message digest for the session's R into the pass, which reads its
    /// positions from it. `Grinding`: a layer's leaf is not kept (pruned
    /// sets), so not this R.
    #[cfg(slh_redundant)]
    fn digest_r(&mut self, msg: Msg<'_>) -> Result<(), Error> {
        let p = self.p;
        let (n, m) = (p.n(), p.digest_bytes());
        let d = &mut self.d;
        let ps = &mut d.a;
        h_msg(
            p,
            self.b,
            &d.hc,
            &d.r[..n],
            &d.pk_root[..n],
            msg,
            &mut ps.digest[..m],
        )?;
        if !in_kept(p, &parse_positions(p, &ps.digest)) {
            return Err(Error::Grinding);
        }
        Ok(())
    }

    fn step_units(&self, step: u16) -> u32 {
        if !config::PROGRESS_BY_WORK {
            return 1;
        }
        let d = &self.d;
        let step = step % d.pass_steps;
        let p = self.p;
        let a = p.a();
        let tree = tree_units(a, a, 2);
        let k = u32::from(p.k);
        if step < d.fors_steps {
            if d.fors_steps == 1 {
                return k * tree + k;
            }
            return if u32::from(step) + 1 == k {
                tree + k
            } else {
                tree
            };
        }
        let j = usize::from(step - d.fors_steps);
        let cached = j + 1 == p.d() && self.top_cache.is_some();
        let sign = u32::from(p.wots.len) * (u32::from(p.wots.w) - 1) / 2;
        if cached {
            // The leaves from the cache, but the signing key pair's own.
            return sign + wots_leaf_units(p) + tree_units(u32::from(p.live(j)), p.h(j), 0);
        }
        sign + tree_units(u32::from(p.live(j)), p.h(j), wots_leaf_units(p))
    }

    /// One step. On a refusal (`Err`) the session and sig are zeroed.
    /// After `Done`: [`finish`](Self::finish).
    pub fn step(
        &mut self,
        plat: &mut plat_ty!(),
        msg: &[u8],
        sig: &mut [u8],
    ) -> Result<Step, Error> {
        self.step_inner(plat, Msg::plain(msg), sig)
    }

    /// [`step`](Self::step) of a session begun with
    /// [`begin_framed`](Self::begin_framed): the same `pre` and `msg`.
    pub fn step_framed(
        &mut self,
        plat: &mut plat_ty!(),
        pre: &[u8],
        msg: &[u8],
        sig: &mut [u8],
    ) -> Result<Step, Error> {
        self.step_inner(plat, Msg { pre, body: msg }, sig)
    }

    /// A step, in a window of the memory check: an error there refuses the
    /// signature, whatever the step made.
    fn step_inner<P: Platform + ?Sized>(
        &mut self,
        plat: &mut P,
        msg: Msg<'_>,
        sig: &mut [u8],
    ) -> Result<Step, Error> {
        if config::MEMORY_CHECK {
            plat.memory_begin();
        }
        let mut r = self.step_body(plat, msg, sig);
        if config::MEMORY_CHECK && plat.memory_end() != 0 && r.is_ok() {
            r = Err(self.refuse(plat, sig));
        }
        r
    }

    fn step_body<P: Platform + ?Sized>(
        &mut self,
        plat: &mut P,
        msg: Msg<'_>,
        sig: &mut [u8],
    ) -> Result<Step, Error> {
        if !self.d.active {
            self.clear(plat);
            return Err(Error::Inactive);
        }
        if !self.params_intact() {
            // Not the set begin checked: its sizes say nothing. All of the
            // caller's buffer is zeroed.
            wipe(sig);
            self.clear(plat);
            return Err(Error::Fault);
        }
        let p = self.p;
        if sig.len() < p.sig_bytes() {
            // A caller's buffer too small for the signature: refused.
            let _ = self.refuse(plat, sig);
            return Err(Error::BufferTooSmall);
        }
        // The step says how many units; the pass's count says which.
        let units = if self.d.fors_steps == 1 && self.d.step.is_multiple_of(self.d.pass_steps) {
            p.k
        } else {
            1
        };
        // Pass 2's first step. R, which begin kept in the session, is the
        // first thing a redundant signature writes to the caller: here,
        // after it was derived again at the switch (`r-twice`) and, now, a
        // third time (`r-thrice`), so a derivation that went wrong never
        // shows its R. (Host tests, bit 65536: the message's absorption
        // skipped.)
        #[cfg(slh_redundant)]
        if self.d.redundant && self.d.step == self.d.pass_steps {
            #[cfg(slh_r_thrice)]
            {
                let faults = RFaults::of(plat, &[(65536, RFaults::NO_MSG)]);
                if !self.r_replay(msg, faults) {
                    return Err(self.refuse(plat, sig));
                }
            }
            let n = p.n();
            sig[..n].copy_from_slice(&self.d.r[..n]);
        }
        for _ in 0..units {
            if !self.run_unit(plat, sig) {
                return Err(self.refuse(plat, sig));
            }
        }
        self.d.done += self.step_units(self.d.step);
        self.d.step += 1;
        // The end of pass 1: the switch to pass 2.
        #[cfg(slh_redundant)]
        if self.d.redundant && self.d.step == self.d.pass_steps && !self.switch_pass(plat, msg) {
            return Err(self.refuse(plat, sig));
        }
        // The last step: every unit released, and the set the session
        // signed with, hashed again, the key's.
        if self.d.step == self.d.steps && !(self.all_released() && self.set_intact()) {
            return Err(self.refuse(plat, sig));
        }
        let _ = msg;
        Ok(if self.d.step < self.d.steps {
            Step::More
        } else {
            Step::Done
        })
    }

    /// The refusal of a started session, the one place for it: sig (as much
    /// of it as a signature takes) and the session zeroed; the reason.
    fn refuse<P: Platform + ?Sized>(&mut self, plat: &mut P, sig: &mut [u8]) -> Error {
        let why = self.d.a.why;
        let len = self.p.sig_bytes().min(sig.len());
        wipe(&mut sig[..len]);
        self.clear(plat);
        match why {
            WHY_GRINDING => Error::Grinding,
            WHY_ROOT => Error::RootMismatch,
            _ => Error::Fault,
        }
    }

    /// Whether the session still holds the reference to the set that begin
    /// stored (false too for a session not begun).
    fn params_intact(&self) -> bool {
        (self.p as *const Params as usize ^ self.d.p_inv) == usize::MAX
    }

    /// Whether the set the session signs with, hashed again now through the
    /// session's reference, the function family of the session's backend,
    /// asked again, and the session's SK.prf (the one R's replays read) are
    /// the key's (the record begin copied): checked where they were used,
    /// not only where they were chosen.
    fn set_intact(&self) -> bool {
        let sk_prf = &self.d.r_sk_prf[..self.p.sk_bytes()];
        crate::params::key_commit(&self.p.digest(), self.b.suite(), sk_prf) == self.d.set_digest
    }

    fn units_done(&self) -> bool {
        usize::from(self.d.a.unit) == self.p.k() + self.p.d()
    }

    /// The last pass computed every unit and counted each as written to the
    /// caller.
    fn all_released(&self) -> bool {
        self.units_done() && usize::from(self.d.released) == self.p.k() + self.p.d()
    }

    /// The pass's next unit, at its place in sig (a function of the unit's
    /// index alone). Single-pass: straight into sig. The redundant
    /// computation: into the unit buffer; pass 1 keeps its digest, pass 2
    /// compares its own digest with pass 1's and only if they are equal
    /// writes the unit to sig. False: refused.
    fn run_unit<P: Platform + ?Sized>(&mut self, plat: &mut P, sig: &mut [u8]) -> bool {
        let (p, b, cache) = (self.p, self.b, self.top_cache);
        let u = usize::from(self.d.a.unit);
        if u >= p.k() + p.d() {
            return false; // every unit done: none repeats
        }
        let (at, l) = unit_span(p, u);
        let Some(dst) = sig.get_mut(at..at + l) else {
            return false;
        };
        let d = &mut self.d;
        d.a.unit = u as u16 + 1;
        #[cfg(slh_redundant)]
        if d.redundant {
            let second = d.step >= d.pass_steps;
            let mut ok = false;
            if let Some(unit) = d.unit_buf.get_mut(..l)
                && let Some(kept) = d.unit_sha.get_mut(u)
            {
                // (Host tests, bit 1: pass 2's unit not computed; the unit
                // buffer keeps the zeros of the last wipe.)
                let made = (second && test_skip(plat, 1))
                    || sign_unit(p, b, cache, &d.hc, &d.pk_root, &mut d.a, u, unit);
                let digest = unit_digest(u as u16, unit);
                if made && !second {
                    *kept = digest;
                    ok = true;
                } else if made && digest == *kept {
                    dst.copy_from_slice(unit);
                    d.released += 1;
                    ok = true;
                }
            }
            wipe(&mut d.unit_buf);
            return ok;
        }
        let _ = plat;
        d.released += 1;
        sign_unit(p, b, cache, &d.hc, &d.pk_root, &mut d.a, u, dst)
    }

    /// Pass 1 is done: pass 2 starts from R alone. Nothing of pass 1
    /// carries over but its unit digests: its roots, node and count are
    /// zeroed, and the digest (so the positions) is derived again from R and
    /// the message. With `r-twice` R itself is derived again and must be
    /// the R pass 1 used. The set pass 1 signed with must be the key's
    /// (`set_intact`), before pass 2 writes a unit. False: refused.
    #[cfg(slh_redundant)]
    fn switch_pass<P: Platform + ?Sized>(&mut self, plat: &mut P, msg: Msg<'_>) -> bool {
        if !self.units_done() || !self.set_intact() {
            return false;
        }
        self.d.a = Pass::ZERO;
        if self.digest_r(msg).is_err() {
            return false;
        }
        // (Host tests, bit 32768: the message's absorption skipped.)
        #[cfg(slh_r_twice)]
        {
            let faults = RFaults::of(plat, &[(32768, RFaults::NO_MSG)]);
            if !self.r_replay(msg, faults) {
                return false;
            }
        }
        let _ = plat;
        true
    }

    /// R derived again, from fresh state: its search replayed from candidate
    /// 0 through the routine begin searched with ([`r_search`]). True only
    /// if the search ends at the candidate pass 1 took, with the R both
    /// passes sign with and the digest pass 2 signs with.
    ///
    /// Why: R and the digest are the one input both passes share, so one
    /// fault in R's derivation gives two agreeing passes. Two harms, the
    /// first for every set:
    /// - R can show SK.prf. One skipped call of the Keccak permutation in
    ///   PRF_msg (SHAKE's squeeze, leanSPHINCS-160's sponge) leaves the
    ///   output equal to the input, whose first bytes are SK.prf; a key
    ///   copy cut short keys the SHA-2 sets' HMAC with a few bytes of
    ///   SK.prf, which a search over R gives away. So a redundant
    ///   signature's R is not written to the caller before it was derived
    ///   again and agreed.
    /// - R made a constant (a skipped PRF, a skipped absorption of the
    ///   message) gives a valid signature under an R the attacker knows:
    ///   messages can then be ground offline to steer signatures onto one
    ///   FORS instance (practical for the small hypertrees: Bonsai,
    ///   leanSPHINCS-160; not for 128s and SHRINCS).
    ///
    /// The first two derivations are the same instructions at two moments
    /// the request fixes; the third (`r-thrice`, in pass 2's first step, a
    /// call of its own) answers the same skip repeated in both. Every
    /// replay runs before pass 2 writes anything: a signature under a
    /// faulted R is refused with nothing in the caller's buffer, R
    /// neither. Each replays the whole search, so a fault that made pass 1
    /// pass over its first acceptable candidate is refused too.
    #[cfg(slh_r_twice)]
    #[inline(never)]
    fn r_replay(&self, msg: Msg<'_>, faults: RFaults) -> bool {
        let (p, d) = (self.p, &self.d);
        let (n, m) = (p.n(), p.digest_bytes());
        let mut r = [0u8; MAX_N];
        let mut digest = [0u8; MAX_DIGEST];
        let found = r_search(
            p,
            self.b,
            &d.hc,
            &d.r_sk_prf[..p.sk_bytes()],
            &d.r_opt[..n],
            &d.pk_root[..n],
            msg,
            faults,
            &mut r[..n],
            &mut digest,
        );
        let same = found == Ok(d.r_cand) && r[..n] == d.r[..n] && digest[..m] == d.a.digest[..m];
        wipe(&mut r);
        wipe(&mut digest);
        same
    }

    /// The signature's length once every step is done, else 0. The session
    /// is zeroed; so is sig, if the session was under way and not done (an
    /// unfinished signature is none). Without a session sig is left alone.
    pub fn finish(&mut self, plat: &mut plat_ty!(), sig: &mut [u8]) -> usize {
        self.finish_inner(plat, sig)
    }

    fn finish_inner<P: Platform + ?Sized>(&mut self, plat: &mut P, sig: &mut [u8]) -> usize {
        if self.d.active && !self.params_intact() {
            // Not the set begin checked (as in a step).
            wipe(sig);
            self.clear(plat);
            return 0;
        }
        let (d, total) = (&self.d, self.p.sig_bytes());
        let active = d.active;
        let done = active && sig.len() >= total && d.step == d.steps && self.all_released();
        self.clear(plat);
        if done {
            return total;
        }
        if active {
            let len = total.min(sig.len());
            wipe(&mut sig[..len]);
        }
        0
    }

    /// Points a session that signs from a top cache at the caller's cache as
    /// given now (the caller's memory may move between steps). Ignored for
    /// a session without a cache, or a cache too short. The top layer's
    /// path is still checked against PK.root before release.
    pub fn set_top_cache(&mut self, top_cache: &'a [u8]) {
        if self.top_cache.is_some() && top_cache.len() >= self.p.top_cache_bytes() {
            self.top_cache = Some(top_cache);
        }
    }

    /// Ends an unfinished session: zeroed. The caller's buffer is left as it
    /// is: R, and of a redundant signature only units that were compared.
    pub fn abort(&mut self, plat: &mut plat_ty!()) {
        self.clear(plat);
    }

    /// Host tests: faults on the state a step hands to the next.
    #[cfg(slh_test_hooks)]
    pub fn test_fault(&mut self, f: SessionFault) {
        let d = &mut self.d;
        match f {
            SessionFault::DigestBit => d.a.digest[0] ^= 0x80,
            SessionFault::NodeBit => d.a.node[0] ^= 0x01,
            SessionFault::StepBack => d.step -= 1,
            SessionFault::UnitBack => d.a.unit -= 1,
            SessionFault::SetRef => d.p_inv ^= 0x100,
            SessionFault::SetRecord => d.set_digest[7] ^= 0x04,
            SessionFault::SkPrf => d.r_sk_prf[0] ^= 0x01,
        }
    }
}

/// Host tests: a fault on the session's state.
#[cfg(slh_test_hooks)]
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum SessionFault {
    /// A bit of the stored digest (the FORS leaf indices).
    DigestBit,
    /// A bit of the node the next layer signs.
    NodeBit,
    /// The session's step not advanced.
    StepBack,
    /// The pass's own unit count moved back.
    UnitBack,
    /// The session's reference to the set against its stored copy (either
    /// word changed: here the copy).
    SetRef,
    /// The session's copy of the key's record of its set (as a set that
    /// hashes to another digest than the key's).
    SetRecord,
    /// The session's copy of SK.prf (what R's replays read).
    SkPrf,
}

/// Host tests' faults on one derivation of R ([`r_search`]): the base not
/// derived, the message's absorption skipped in it, the first acceptable
/// candidate passed over. Empty in every other build: no argument, no
/// branch.
#[derive(Clone, Copy)]
struct RFaults {
    #[cfg(slh_test_hooks)]
    bits: u8,
}

impl RFaults {
    const NO_BASE: u8 = 1;
    const NO_MSG: u8 = 2;
    const REJECT: u8 = 4;

    /// The faults whose hook bits (`TestHooks::skip`) are set.
    #[inline(always)]
    fn of<P: Platform + ?Sized>(_plat: &mut P, _hooks: &[(u32, u8)]) -> Self {
        #[cfg(slh_test_hooks)]
        {
            let mut bits = 0;
            for &(skip, bit) in _hooks {
                if test_skip(_plat, skip) {
                    bits |= bit;
                }
            }
            RFaults { bits }
        }
        #[cfg(not(slh_test_hooks))]
        RFaults {}
    }

    #[inline(always)]
    fn has(self, _bit: u8) -> bool {
        #[cfg(slh_test_hooks)]
        {
            self.bits & _bit != 0
        }
        #[cfg(not(slh_test_hooks))]
        false
    }
}

/// The search for R: the base from SK.prf, opt_rand and the message, then
/// the candidates in order until one's digest keeps every layer's leaf (the
/// pruned sets; the first candidate elsewhere). That candidate's R into
/// `r`, its digest into `digest`, its index returned; `Grinding` if none is
/// found. One routine for every place that searches: begin, whose result
/// the passes sign with, and the replays ([`SignSession::r_replay`]).
/// `faults`: the host tests' (nothing otherwise).
#[inline(never)]
#[allow(clippy::too_many_arguments)]
fn r_search<B: Backend + ?Sized>(
    p: &Params,
    b: &B,
    hc: &HashCtx,
    sk_prf: &[u8],
    opt: &[u8],
    pk_root: &[u8],
    msg: Msg<'_>,
    faults: RFaults,
    r: &mut [u8],
    digest: &mut [u8; MAX_DIGEST],
) -> Result<u32, Error> {
    let m = p.digest_bytes();
    let mut r0 = if faults.has(RFaults::NO_BASE) {
        RBase::Plain([0; MAX_N])
    } else {
        let base = msg.unless(faults.has(RFaults::NO_MSG));
        RBase::begin(p, b, hc, sk_prf, opt, base)?
    };
    let mut reject = faults.has(RFaults::REJECT);
    // Grinding only for pruned sets (where built): one candidate else.
    let tries = if cfg!(slh_pruning) { R_MAX_TRIES } else { 1 };
    let mut found = Err(Error::Grinding);
    let mut c = 0u32;
    while c < tries {
        r0.candidate(p, c, r);
        let hashed = match digest.get_mut(..m) {
            Some(dg) => h_msg(p, b, hc, r, pk_root, msg, dg),
            None => Err(Error::InvalidParams),
        };
        if let Err(e) = hashed {
            found = Err(e);
            break;
        }
        if in_kept(p, &parse_positions(p, &digest[..])) {
            if reject && c + 1 < tries {
                reject = false;
            } else {
                found = Ok(c);
                break;
            }
        }
        c += 1;
    }
    r0.wipe();
    found
}

/// Where unit u sits in a signature, and its length: after R, FORS tree u
/// (u < k), else layer u - k. For u < k + d.
fn unit_span(p: &Params, u: usize) -> (usize, usize) {
    let n = p.n();
    let tree = (p.a() as usize + 1) * n;
    if u < p.k() {
        return (n + u * tree, tree);
    }
    let layer = |j: usize| p.wots_sig_bytes() + p.h(j) as usize * n;
    let below: usize = (0..u - p.k()).map(layer).sum();
    (n + p.k() * tree + below, layer(u - p.k()))
}

/// Unit u of a pass into out (the unit's length): a FORS tree's secret leaf
/// and path, or a layer's WOTS signature and path. The pass carries what
/// the next unit needs (the FORS roots, the node the next layer signs).
/// False if it failed; the pass's `why` says if not for a fault.
#[allow(clippy::too_many_arguments)]
fn sign_unit<B: Backend + ?Sized>(
    p: &Params,
    b: &B,
    cache: Option<&[u8]>,
    hc: &HashCtx,
    pk_root: &[u8],
    ps: &mut Pass,
    u: usize,
    out: &mut [u8],
) -> bool {
    let n = p.n();
    if u < p.k() {
        return fors_unit(p, b, hc, ps, u, out, u + 1 == p.k());
    }
    let j = u - p.k();
    let Some((tree, leaf)) = pass_pos(p, ps, j) else {
        return false;
    };
    let Some((wots, auth)) = out.split_at_mut_checked(p.wots_sig_bytes()) else {
        return false;
    };
    if let Err(e) = wots_sign(p, b, hc, j as u32, tree, leaf, &ps.node[..n], wots) {
        if e == Error::Grinding {
            ps.why = WHY_GRINDING;
        }
        return false;
    }
    let node = &mut ps.node[..n];
    if j + 1 < p.d() {
        layer_root(p, b, hc, j, tree, leaf, Some(auth), node, None, None);
        return true;
    }
    // The top layer's path (from the cache, or rebuilt) goes through a
    // local buffer: it is released only if it leads to PK.root, so a wrong
    // cached node never leaves. The root also holds the key's seed in
    // place: the signing key pair's leaf is computed from it, with a cache
    // too (`layer_root`), so a seed damaged as the hash context was built
    // (which both passes would sign with alike) is refused here.
    let mut path = [0u8; MAX_TREE_H * MAX_N];
    layer_root(p, b, hc, j, tree, leaf, Some(&mut path), node, None, cache);
    let ok = ps.node[..n] == pk_root[..n];
    if ok {
        auth.copy_from_slice(&path[..auth.len()]);
    } else {
        ps.why = WHY_ROOT;
    }
    wipe(&mut path);
    ok
}

/// Layer j's tree and leaf, read from the pass's own digest each time, and
/// (`decode-twice`) read a second way ([`crate::core::positions_diff`]);
/// None: the two differ, a fault. The positions are derived at the same
/// point of every unit in both passes, so a fault whose result depends only
/// on its inputs (a skipped store, a loop cut short) would repeat in both
/// and the passes would agree on it.
fn pass_pos(p: &Params, ps: &Pass, j: usize) -> Option<(u64, u32)> {
    let pos: Positions = parse_positions(p, &ps.digest);
    (!config::DECODE_TWICE || crate::core::positions_diff(p, &ps.digest, &pos) == 0)
        .then_some((pos.tree[j], pos.leaf[j]))
}

/// FORS tree i: its secret leaf and auth path into out, its root kept in
/// the pass; the pass's last tree also hashes the roots into the FORS
/// public key. False: the positions or the tree's index read a second way
/// differ.
fn fors_unit<B: Backend + ?Sized>(
    p: &Params,
    b: &B,
    hc: &HashCtx,
    ps: &mut Pass,
    i: usize,
    out: &mut [u8],
    last: bool,
) -> bool {
    let n = p.n();
    let Some((t0, l0)) = pass_pos(p, ps, 0) else {
        return false;
    };
    let mut root = [0u8; MAX_N];
    if !fors_sign_tree(p, b, hc, t0, l0, i, &ps.digest, out, &mut root[..n]) {
        return false;
    }
    ps.roots[i] = root;
    if last {
        // Every root is in: the FORS public key, T over the k roots.
        let ra = wots_adrs(b, types::FORS_ROOTS, 0, t0, l0);
        let mut st = Stream::default();
        b.t_begin(&mut st, hc, &ra);
        for r in ps.roots.iter().take(p.k()) {
            b.t_absorb(&mut st, &r[..n]);
        }
        b.t_finish(&mut st, &mut ps.node[..n]);
    }
    true
}

/// One signature through the steps, all of FORS in the first.
#[allow(clippy::too_many_arguments)]
pub(crate) fn sign_steps<B: Backend + ?Sized, P: Platform + ?Sized>(
    p: &Params,
    b: &B,
    plat: &mut P,
    key: &Key,
    msg: Msg<'_>,
    opt_rand: Option<&[u8]>,
    top_cache: Option<&[u8]>,
    sig: &mut [u8],
    steps: Steps,
) -> Result<usize, Error> {
    let mut s = SignSession::inactive(p, b);
    let mode = steps | Steps::FORS_ONCE;
    s.begin_inner(plat, key, msg, opt_rand, top_cache, sig, mode)?;
    while s.step_inner(plat, msg, sig)? == Step::More {}
    match s.finish_inner(plat, sig) {
        0 => Err(Error::Fault),
        l => Ok(l),
    }
}

/// One pass, all of FORS in the first step.
#[allow(clippy::too_many_arguments)]
pub(crate) fn sign<B: Backend + ?Sized, P: Platform + ?Sized>(
    p: &Params,
    b: &B,
    plat: &mut P,
    key: &Key,
    msg: &[u8],
    opt_rand: Option<&[u8]>,
    top_cache: Option<&[u8]>,
    sig: &mut [u8],
) -> Result<usize, Error> {
    sign_checked_msg(
        p,
        b,
        plat,
        SignMode::Fast,
        key,
        Msg::plain(msg),
        opt_rand,
        top_cache,
        sig,
    )
}

/// The signature with the checks of mode; on failure sig is zeroed.
#[allow(clippy::too_many_arguments)]
pub(crate) fn sign_checked<B: Backend + ?Sized, P: Platform + ?Sized>(
    p: &Params,
    b: &B,
    plat: &mut P,
    mode: SignMode,
    key: &Key,
    msg: &[u8],
    opt_rand: Option<&[u8]>,
    top_cache: Option<&[u8]>,
    sig: &mut [u8],
) -> Result<usize, Error> {
    sign_checked_msg(
        p,
        b,
        plat,
        mode,
        key,
        Msg::plain(msg),
        opt_rand,
        top_cache,
        sig,
    )
}

/// [`sign_checked`] of the message `pre || msg`, hashed in place (a
/// scheme's framing as `pre`: BIP 363's stateless path).
#[allow(clippy::too_many_arguments)]
pub(crate) fn sign_checked_framed<B: Backend + ?Sized, P: Platform + ?Sized>(
    p: &Params,
    b: &B,
    plat: &mut P,
    mode: SignMode,
    key: &Key,
    pre: &[u8],
    msg: &[u8],
    opt_rand: Option<&[u8]>,
    top_cache: Option<&[u8]>,
    sig: &mut [u8],
) -> Result<usize, Error> {
    sign_checked_msg(
        p,
        b,
        plat,
        mode,
        key,
        Msg { pre, body: msg },
        opt_rand,
        top_cache,
        sig,
    )
}

#[allow(clippy::too_many_arguments)]
fn sign_checked_msg<B: Backend + ?Sized, P: Platform + ?Sized>(
    p: &Params,
    b: &B,
    plat: &mut P,
    mode: SignMode,
    key: &Key,
    msg: Msg<'_>,
    opt_rand: Option<&[u8]>,
    top_cache: Option<&[u8]>,
    sig: &mut [u8],
) -> Result<usize, Error> {
    let steps = match mode {
        SignMode::Redundant => Steps::REDUNDANT,
        SignMode::Fast => Steps::FORS_TREES,
    };
    let r = sign_steps(p, b, plat, key, msg, opt_rand, top_cache, sig, steps);
    if r.is_err() {
        // A one-call refusal leaves nothing (an invalid set has no size).
        let l = p.sig_bytes().min(sig.len());
        wipe(&mut sig[..l]);
    }
    r
}

impl<B: Backend + ?Sized> Drop for SignSession<'_, B> {
    fn drop(&mut self) {
        self.top_cache = None;
        self.d.zero();
    }
}

// ---------------------------------------------------------------------------
// Key generation in steps
// ---------------------------------------------------------------------------

/// A key generation session's data: plain, all zero while inactive, zeroed
/// in one call (as [`SessionData`]).
#[repr(C)]
struct KeygenData {
    active: bool,
    th_sp: u8,
    // Treehash of the leaves so far: nodes waiting for a sibling, and their
    // heights.
    th_h: [u8; MAX_TREE_H + 1],
    next: u32, // the next leaf to compute
    step: u32,
    steps: u32,
    done: u32,
    total: u32,
    // Zeroed with the rest: their own Drops never run.
    hc: ManuallyDrop<HashCtx>,
    key: ManuallyDrop<Key>,
    th: [[u8; MAX_N]; MAX_TREE_H + 1],
}

impl KeygenData {
    const ZERO: KeygenData = KeygenData {
        active: false,
        th_sp: 0,
        th_h: [0; MAX_TREE_H + 1],
        next: 0,
        step: 0,
        steps: 0,
        done: 0,
        total: 0,
        hc: ManuallyDrop::new(HashCtx::empty()),
        key: ManuallyDrop::new(Key::zero()),
        th: [[0; MAX_N]; MAX_TREE_H + 1],
    };

    /// Zeroes the data, in one call the optimizer keeps.
    #[inline(never)]
    fn zero(&mut self) {
        *self = Self::ZERO;
        black_box(&mut *self);
        compiler_fence(Ordering::SeqCst);
    }
}

/// Key generation in steps: `begin` derives the key
/// but PK.root; each step computes a slice of the top layer's kept leaves
/// into the top cache (written only), folding them into PK.root in the
/// session as they come; `finish` hands out the key. Holds the secret key:
/// keep it in the signer's world.
pub struct KeygenSession<'a, B: Backend + ?Sized> {
    p: &'a Params,
    b: &'a B,
    d: KeygenData,
}

impl<'a> KeygenSession<'a, dyn Backend + 'a> {
    /// An inactive session for `params` on `backend` (through
    /// `dyn Backend`).
    pub fn new(params: &'a Params, backend: &'a (dyn Backend + 'a)) -> Self {
        Self::inactive(params, backend)
    }
}

impl<'a, B: Backend + ?Sized> KeygenSession<'a, B> {
    fn inactive(params: &'a Params, backend: &'a B) -> Self {
        KeygenSession {
            p: params,
            b: backend,
            d: KeygenData::ZERO,
        }
    }

    /// Progress: done of total, hash units (steps with `small`).
    pub fn progress(&self) -> (u32, u32) {
        (self.d.done, self.d.total)
    }

    /// Leaves [.., end) of step i over the 2^live kept leaves.
    fn slice_end(&self, i: u32) -> u32 {
        let leaves = 1u64 << self.p.live(self.p.d() - 1);
        ((leaves * u64::from(i + 1)) / u64::from(self.d.steps)) as u32
    }

    fn step_units(&self, i: u32) -> u32 {
        if !config::PROGRESS_BY_WORK {
            return 1;
        }
        let p = self.p;
        let first = if i == 0 { 0 } else { self.slice_end(i - 1) };
        let mut u = (self.slice_end(i) - first) * wots_leaf_units(p);
        if i + 1 == self.d.steps {
            let top = p.d() - 1;
            u += tree_units(u32::from(p.live(top)), p.h(top), 0);
        }
        u
    }

    /// Derives the key but PK.root. `seed` is SK.seed
    /// || SK.prf || PK.seed.
    pub fn begin(&mut self, seed: &[u8]) -> Result<(), Error> {
        self.d.zero();
        let (key, hc) = keygen_key(self.p, self.b, seed)?;
        self.d.key = ManuallyDrop::new(key);
        self.d.hc = ManuallyDrop::new(hc);
        let leaves = 1u32 << self.p.live(self.p.d() - 1);
        self.d.steps = leaves.min(config::KEYGEN_STEPS);
        self.d.total = (0..self.d.steps).map(|i| self.step_units(i)).sum();
        self.d.active = true;
        Ok(())
    }

    /// A slice of the top layer's leaves into `top_cache` (at least
    /// `top_cache_bytes`); the last step also PK.root. Ok(More / Done).
    pub fn step(&mut self, top_cache: &mut [u8]) -> Result<Step, Error> {
        let p = self.p;
        if !self.d.active || self.d.step >= self.d.steps || top_cache.len() < p.top_cache_bytes() {
            self.d.zero();
            return Err(Error::Inactive);
        }
        let n = p.n();
        let top = p.d() - 1;
        let end = self.slice_end(self.d.step);
        let d = &mut self.d;
        // PK.root comes from the leaves as computed here, never from the
        // cache read back.
        let mut a = Adrs::new(self.b.adrs_layout());
        a.set_layer(top as u32);
        a.set_type(types::TREE);
        let mut sp = usize::from(d.th_sp);
        for idx in d.next..end {
            let mut node = [0u8; MAX_N];
            let mut pair = [0u8; 2 * MAX_N];
            wots_leaf(self.b, &d.hc, &mut node[..n], &p.wots, top as u32, 0, idx);
            let at = idx as usize * n;
            top_cache[at..at + n].copy_from_slice(&node[..n]);
            let mut h = 0u32;
            while sp > 0 && u32::from(d.th_h[sp - 1]) == h {
                pair[..n].copy_from_slice(&d.th[sp - 1][..n]);
                pair[n..2 * n].copy_from_slice(&node[..n]);
                tree_node(
                    self.b,
                    &d.hc,
                    &mut node[..n],
                    &pair[..2 * n],
                    &mut a,
                    h + 1,
                    0,
                    idx >> (h + 1),
                );
                sp -= 1;
                h += 1;
            }
            d.th[sp] = node;
            d.th_h[sp] = h as u8;
            sp += 1;
        }
        d.th_sp = sp as u8;
        if d.step + 1 == d.steps {
            if sp != 1 || d.th_h[0] != p.live(top) {
                d.zero();
                return Err(Error::Fault);
            }
            let mut root = d.th[0];
            prune_up(p, self.b, &d.hc, top, 0, &mut root[..n], None);
            d.key.pk_root = root;
        }
        d.next = end;
        self.d.done += self.step_units(self.d.step);
        self.d.step += 1;
        Ok(if self.d.step < self.d.steps {
            Step::More
        } else {
            Step::Done
        })
    }

    /// The key once every step is done; the session is zeroed.
    pub fn finish(&mut self) -> Result<Key, Error> {
        let d = &mut self.d;
        let r = if d.active && d.step == d.steps {
            Ok(Key {
                sk_seed: d.key.sk_seed,
                sk_prf: d.key.sk_prf,
                pk_seed: d.key.pk_seed,
                pk_root: d.key.pk_root,
                set_digest: d.key.set_digest,
            })
        } else {
            Err(Error::Inactive)
        };
        d.zero();
        r
    }

    /// Ends an unfinished session, zeroed.
    pub fn abort(&mut self) {
        self.d.zero();
    }
}

impl<B: Backend + ?Sized> Drop for KeygenSession<'_, B> {
    fn drop(&mut self) {
        self.d.zero();
    }
}
