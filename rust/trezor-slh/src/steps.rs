//! Signing in steps (`slh_steps.c`), the one signing engine: R and the
//! digest, then FORS (a tree per step, or all at once), then a layer per
//! step; the redundant computation and its hardening; key generation in
//! steps.
//!
//! The caller's memory (the message, the signature buffer) is passed to
//! every step, as a secure-world entry point receives it: a message
//! changed between the passes, or a different buffer, is what the C's
//! pointers into caller memory allow too.
//!
//! A session is its references (the set, the backend, the top cache) and
//! its data ([`SessionData`]): integers and byte arrays, all zero while no
//! signature is under way, zeroed in one call as the C zeroes its session
//! (`memzero(s, sizeof *s)`). A started session is refused at one place
//! (`refuse`), whatever the reason.

// Items some configurations leave unused (the default one uses them all).
#![cfg_attr(
    not(all(slh_unit_check, slh_harden_infect, slh_shuffle_fors)),
    allow(dead_code, unused_imports, unused_variables, unused_mut)
)]

use core::hint::black_box;
use core::mem::ManuallyDrop;
use core::ops::BitOr;
use core::sync::atomic::{Ordering, compiler_fence};

use crate::adrs::{Adrs, types};
use crate::config;
use crate::core::{
    Positions, R_MAX_TRIES, fors_sign_tree, in_kept, jitter, keygen_key, layer_root,
    parse_positions, prune_up, tree_node, wots_adrs, wots_leaf, wots_sign,
};
use crate::hash::sha256::{Sha256, hmac_sha256};
use crate::hash::{Backend, HashCtx, Stream};
use crate::msg::{Msg, RBase, h_msg};
use crate::params::Params;
use crate::platform::{PENDING_W, Platform, fault_detected, shuffle, test_order, test_skip};
use crate::util::wipe;
use crate::{Error, Key, MAX_D, MAX_DIGEST, MAX_K, MAX_N, MAX_TREE_H};
#[cfg(slh_parts)]
use crate::{MAX_WOTS_LEN, PART_MAX};
#[cfg(slh_unit_check)]
use crate::{UNIT_MAX, UNIT_SHA_LEN};

// The session's mode and release token as words: a flipped bit makes none
// of them.
const REDUNDANT_W: u32 = 0xA53C_5AC3;
const SINGLE_W: u32 = 0x3CA5_C35A;
const CHECKED_W: u32 = 0xC35A_A53C;
/// The verdict on two digests when they agree.
const OK_WORD: u32 = 0x5AC3_A53C;
// The two constants in memory, for the checks that run after a first
// compare with the literal (the C's `static const volatile`): read through
// `black_box(&..)`, they come from another load than the literal the first
// compare used.
static SINGLE_MEM: u32 = SINGLE_W;
static OK_WORD_MEM: u32 = OK_WORD;

/// The release token from the final check, encoded positively: CHECKED_W
/// only when w2, the error word read again, is OK_WORD, the folds agree and
/// no late memory error was read. XORed with the folds (CHECKED_W ^ w2 ^
/// ok_word ^ vw ^ vr), the word's offset (OK_WORD + D) ^ OK_WORD cancelled
/// the folds' difference D whenever the addition carried nowhere; ORed as
/// CHECKED_W ^ (differences), it was CHECKED_W whenever the differences were
/// not computed (hardening.md H19; the fault simulation's final step found
/// both). Now w2 goes in itself, and the folds' difference and the late
/// memory errors are added after an odd multiplication and a rotation,
/// never XORed (the rotation: an odd multiple keeps the top bit alone, which
/// an addition flips as XOR does): no carry pattern cancels them, a skipped addend leaves the w2 term to
/// decide, and a skipped `e |= vw ^ vr` with a skipped `if ok` still leaves
/// the product. The C token_word is the same.
#[inline(always)]
fn token_word(w2: u32, va: u32, vb: u32, me: u32) -> u32 {
    let x = ((va ^ vb) | me).wrapping_mul(0x9E37_79B1).rotate_left(13);
    ((CHECKED_W ^ OK_WORD) ^ w2).wrapping_add(x)
}

/// OK_WORD read from memory: a fresh load for each check that calls it. One
/// loaded value shared by two checks (or with the first check's literal)
/// let one skipped load leave them all comparing the verdict word with
/// itself.
#[inline(always)]
fn ok_word() -> u32 {
    *black_box(&OK_WORD_MEM)
}
/// What the second computation finds where a skipped first one would leave
/// its bytes: never a computation's output.
const POISON: u8 = 0x5C;
/// What `r_diff` holds until pass 2 derives R again: a difference.
#[cfg(slh_r_twice)]
const R_UNSET: u32 = 0xA55A_C33C;
/// What `rel_e` holds until the final check stores its word: an error.
#[cfg(slh_mask_output)]
const REL_UNSET: u32 = 0x3CC3_5AA5;

/// `State::mask_boot_w` once the boot secret is drawn (hardening.md H26).
#[cfg(slh_mask_output)]
const MASK_BOOT_W: u32 = 0xB007_5EED;

/// `out.len()` bytes (a multiple of 4) from the RNG, checked to have landed
/// (hardening.md H26): `out` starts as poison, every word must differ from
/// it, the words must not all be equal, and the loop must have run to its
/// end. False otherwise (a skipped draw or store, an RNG stuck on a value).
#[cfg(slh_mask_output)]
fn mask_draw<P: Platform + ?Sized>(plat: &mut P, out: &mut [u8]) -> bool {
    out.fill(0x6D);
    let len = out.len();
    let mut i = 0;
    while black_box(i) < len {
        // (Host tests, bit 4096: the draw skipped.)
        if !test_skip(plat, 4096) {
            out[i..i + 4].copy_from_slice(&plat.rand32().to_le_bytes());
        }
        i += 4;
    }
    let word = |c: &[u8]| u32::from_le_bytes([c[0], c[1], c[2], c[3]]);
    let first = word(&out[..4]);
    let (mut bad, mut same) = ((black_box(i) ^ len) as u32, 1u32);
    for c in out.chunks_exact(4) {
        bad |= u32::from(word(c) == 0x6D6D_6D6D);
        same &= u32::from(word(c) == first);
    }
    bad == 0 && same == 0
}

// Why a pass's unit failed, when not for a fault (0): kept as a byte, so
// the session's data is plain.
const WHY_GRINDING: u8 = 1;
const WHY_ROOT: u8 = 2;

/// How the steps cut a signature (`slh_sign_steps`), as flags.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub struct Steps(pub u8);

impl Steps {
    /// A step per FORS tree, then per layer: k + d steps.
    pub const FORS_TREES: Steps = Steps(0);
    /// All of FORS in one step, then the layers: 1 + d.
    pub const FORS_ONCE: Steps = Steps(1);
    /// The redundant computation (twice the steps in the whole-signature
    /// modes).
    pub const REDUNDANT: Steps = Steps(2);
}

impl BitOr for Steps {
    type Output = Steps;
    fn bitor(self, o: Steps) -> Steps {
        Steps(self.0 | o.0)
    }
}

/// Checks of a one-call signature (`slh_sign_mode`).
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum SignMode {
    /// Two passes compared: the mode to ship. The signature recomputation
    /// (`redundancy-signature`) then verifies (with `verify`); the default
    /// per-root recomputation does not.
    Redundant,
    /// One pass, verified against PK.root before release; not a fault
    /// countermeasure.
    Verified,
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

// ---------------------------------------------------------------------------
// The redundant computation's helpers
// ---------------------------------------------------------------------------

/// The verdict on two digests as a word: OK_WORD only if they agree. A
/// difference turns it into another value arithmetically, not by a branch.
/// N is the digests' length as a mode compares them (32, or UNIT_SHA_LEN of
/// a unit's in the per-root recomputation): a constant of the code, not a
/// count in a register that a fault could shorten.
fn agree_word<const N: usize>(x: &[u8; N], y: &[u8; N]) -> u32 {
    let mut d = 0u32;
    let mut i = 0usize;
    while black_box(i) < N {
        d |= u32::from(x[i] ^ y[i]);
        i += 1;
    }
    d |= (black_box(i) ^ N) as u32; // the loop ran to its end
    OK_WORD.wrapping_add(d.wrapping_mul(0x0100_0193))
}

/// What a digest's count of bytes absorbed is before the digest sets it: a
/// skipped call leaves it, and it is never 0.
const MISS_UNSET: u32 = 0xA5C3_A55A;

/// SHA-256 of a part's unit, index and bytes, into digest. `miss` becomes
/// 0 if the hash took all of them (the index and `out`), else nonzero: a
/// skipped update leaves the digest computed over fewer bytes, the same in
/// every digest so skipped, and the comparisons alone would agree on it
/// (fault campaign call_skips.py: the update of the unit's bytes skipped in
/// all three digests of a unit). The callers add `miss` to the verdict.
/// `skip_bytes`: host tests, that update skipped (hook bit 16).
fn unit_digest(
    u: u16,
    i: u16,
    out: &[u8],
    digest: &mut [u8; 32],
    miss: &mut u32,
    skip_bytes: bool,
) {
    let mut c = Sha256::new();
    let ub = [(u >> 8) as u8, u as u8, (i >> 8) as u8, i as u8];
    c.update(&ub);
    if !skip_bytes {
        c.update(out);
    }
    *miss = (c.absorbed() as u32) ^ ((ub.len() + out.len()) as u32);
    c.finalize_into(digest);
}

// What a unit's digest holds before it is computed, per place the per-root
// recomputation takes it (for the table, for the verdict, for the copy
// check); a table entry never written is zero. A digest that a fault left
// uncomputed (its call skipped, or the hash's last step) agrees with none
// of the others left so, where zeros everywhere would all agree.
#[cfg(slh_unit_check)]
const UNSET_PASS1: u8 = 0xA5;
#[cfg(slh_unit_check)]
const UNSET_PASS2: u8 = 0x5A;
#[cfg(slh_unit_check)]
const UNSET_COPY: u8 = 0xC3;

/// Randomized infective computation (Gierlichs, Schmidt, Tunstall 2012):
/// buf ^= K(x) ^ K(y), K keyed with SK.seed and the signature's nonce, over
/// nonce || digest || block number (the three as HMAC's parts, not copied
/// into one buffer). Always inlined (one use in a build): as a call it is
/// one instruction to skip, next to whatever the compiler puts after it;
/// inlined, its loop lies between its start and the verdict checks that
/// follow. Of the digests it takes the bytes the comparison does (N): the
/// mask is nothing exactly where the comparison agrees.
#[inline(always)]
fn infect<const N: usize>(
    hc: &HashCtx,
    nonce: &[u8; 32],
    x: &[u8; N],
    y: &[u8; N],
    buf: &mut [u8],
) {
    let key = &hc.sk_seed()[..hc.n()];
    let mut kx = [0u8; 32];
    let mut ky = [0u8; 32];
    for (blk, chunk) in (0u32..).zip(buf.chunks_mut(32)) {
        let ctr = blk.to_be_bytes();
        let mut parts: [&[u8]; 3] = [nonce, x, &ctr];
        hmac_sha256(key, &parts, &mut kx);
        parts[1] = y;
        hmac_sha256(key, &parts, &mut ky);
        for (b, (p, q)) in chunk.iter_mut().zip(kx.iter().zip(ky.iter())) {
            *b ^= p ^ q;
        }
    }
    wipe(&mut kx);
    wipe(&mut ky);
}

// ---------------------------------------------------------------------------
// The session
// ---------------------------------------------------------------------------

/// A bit per FORS tree (the C's `slh_fors_set`): 32, or 64 in a build whose
/// limit allows more trees (SLH-DSA-*-128f has 33).
#[cfg(not(slh_fors64))]
type ForsSet = u32;
#[cfg(slh_fors64)]
type ForsSet = u64;
// fors_done has a bit per tree.
const _: () = assert!(MAX_K <= ForsSet::BITS as usize);

/// What one pass of a signature carries from step to step: plain data.
#[derive(Clone, Copy, PartialEq, Eq)]
#[repr(C)]
struct Pass {
    // The FORS trees this pass computed (bit t: tree t).
    fors_done: ForsSet,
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
        fors_done: 0,
        unit: 0,
        why: 0,
        digest: [0; MAX_DIGEST],
        node: [0; MAX_N],
        roots: [[0; MAX_N]; MAX_K],
    };
}

/// A signing session's data (`slh_sign_session` but its pointers): only
/// integers, flags and byte arrays, and all zero while no signature is
/// under way. So the whole of it is zeroed in one call ([`Self::zero`], or
/// the platform's [`Platform::wipe_session`]), and a platform may zero its
/// `size_of` bytes with its own memzero instead: all-zero bytes are the
/// inactive session. It holds the secret hash context: keep it in the
/// signer's world.
#[repr(C)]
pub struct SessionData {
    active: bool,
    redundant: bool,
    step: u16,
    steps: u16,
    fors_steps: u16, // steps FORS takes: k, or 1
    pass_steps: u16, // steps of one signature: fors_steps + d
    off: usize,      // bytes of sig written
    // The mode and the release token as words: a flipped bool or step count
    // cannot turn the checks off or skip the final comparison.
    mode_w: u32,
    checked_w: u32,
    mem_err: u32, // memory errors in the operations so far
    // The top cache as begin found it (SHA-256), and whether the caller has
    // changed what it gave (the cache, the message, the released units): a
    // refusal then is no detection (hardening.md H6, H7), decided before the
    // work that could be faulted, never after a detection.
    cache_sha: [u8; 32],
    changed: bool,
    p_inv: usize,
    // The key's set digest as begin copied it: the final check compares the
    // set it signed with, hashed again, against it (hardening.md H24).
    set_digest: [u8; 32],
    // The whole-signature redundant mode writes to one buffer, the
    // signer's own: its address.
    sig_addr: usize,
    sig_inv: usize,
    done: u32,
    total: u32,
    a: Pass, // the pass (the first of two per unit, per step)
    #[cfg(slh_per_step)]
    b: Pass, // the second, apart from the first
    // The key's hash context. Zeroed with the rest: its own Drop never
    // runs.
    hc: ManuallyDrop<HashCtx>,
    // The top layer's root must equal it before its auth path is released.
    pk_root: [u8; MAX_N],
    // The final verification's two words (verify_word): PK.root's fold,
    // computed at begin, and the fold of the root the verification
    // computed, stored by the verification itself (until then PK.root's
    // complemented).
    #[cfg(slh_verify)]
    pk_fold: u32,
    #[cfg(slh_verify)]
    vfold: u32,
    fors_perm: [u8; MAX_K], // the pass's order of the FORS trees
    r: [u8; MAX_N],         // R, kept
    nonce: [u8; 32],        // per signature, in every infection
    first: [u8; 32],        // SHA-256 of the first pass's signature
    msg_sha: [u8; 32],      // SHA-256 of the message, to tell it changed
    #[cfg(slh_pass1_hash)]
    run: Sha256, // the first pass: R and its parts so far
    #[cfg(slh_parts)]
    scratch: [u8; PART_MAX], // a part, until compared or hashed
    #[cfg(slh_unit_check)]
    // The first pass, per unit: the first bytes of its SHA-256 (lib.rs says
    // why not all of them).
    unit_sha: [[u8; UNIT_SHA_LEN]; MAX_K + MAX_D],
    #[cfg(slh_unit_check)]
    unit_buf: [u8; UNIT_MAX], // a unit, until compared
    // The masked release (`mask-output`): K, from the RNG, SK.prf and a
    // count; K_m = SHA-256(K || PK.root), the keystream every byte written
    // to sig is XORed with; the root the final verification computed, whose
    // key unmasks the release.
    #[cfg(slh_mask_output)]
    mask_base: [u8; 32],
    #[cfg(slh_mask_output)]
    mask_key: [u8; 32],
    #[cfg(slh_mask_output)]
    vroot: [u8; MAX_N],
    // The release key's error word, as the final check saw it (REL_UNSET
    // until then).
    #[cfg(slh_mask_output)]
    rel_e: u32,
    // R derived again in pass 2 (`r-twice`): what it takes, the candidate
    // pass 1 found (grinding), and the difference, 0 when they agree.
    #[cfg(slh_r_twice)]
    r_sk_prf: [u8; crate::MAX_SK],
    #[cfg(slh_r_twice)]
    r_opt: [u8; MAX_N],
    #[cfg(slh_r_twice)]
    r_cand: u32,
    #[cfg(slh_r_twice)]
    r_diff: u32,
}

impl SessionData {
    const ZERO: SessionData = SessionData {
        active: false,
        redundant: false,
        step: 0,
        steps: 0,
        fors_steps: 0,
        pass_steps: 0,
        off: 0,
        mode_w: 0,
        checked_w: 0,
        mem_err: 0,
        cache_sha: [0; 32],
        changed: false,
        p_inv: 0,
        set_digest: [0; 32],
        sig_addr: 0,
        sig_inv: 0,
        done: 0,
        total: 0,
        a: Pass::ZERO,
        #[cfg(slh_per_step)]
        b: Pass::ZERO,
        hc: ManuallyDrop::new(HashCtx::empty()),
        pk_root: [0; MAX_N],
        #[cfg(slh_verify)]
        pk_fold: 0,
        #[cfg(slh_verify)]
        vfold: 0,
        fors_perm: [0; MAX_K],
        r: [0; MAX_N],
        nonce: [0; 32],
        first: [0; 32],
        msg_sha: [0; 32],
        #[cfg(slh_pass1_hash)]
        run: Sha256::ZERO,
        #[cfg(slh_parts)]
        scratch: [0; PART_MAX],
        #[cfg(slh_unit_check)]
        unit_sha: [[0; UNIT_SHA_LEN]; MAX_K + MAX_D],
        #[cfg(slh_unit_check)]
        unit_buf: [0; UNIT_MAX],
        #[cfg(slh_mask_output)]
        mask_base: [0; 32],
        #[cfg(slh_mask_output)]
        mask_key: [0; 32],
        #[cfg(slh_mask_output)]
        vroot: [0; MAX_N],
        #[cfg(slh_mask_output)]
        rel_e: 0,
        #[cfg(slh_r_twice)]
        r_sk_prf: [0; crate::MAX_SK],
        #[cfg(slh_r_twice)]
        r_opt: [0; MAX_N],
        #[cfg(slh_r_twice)]
        r_cand: 0,
        #[cfg(slh_r_twice)]
        r_diff: 0,
    };

    /// Zeroes the data, in one call the optimizer keeps (`memzero(s,
    /// sizeof *s)`): the default of [`Platform::wipe_session`].
    #[inline(never)]
    pub fn zero(&mut self) {
        *self = Self::ZERO;
        black_box(&mut *self);
        compiler_fence(Ordering::SeqCst);
    }
}

/// A signature in steps (`slh_sign_session`), so a UI can show progress
/// between them. Holds the secret hash context: keep it in the signer's
/// world. One session per signature.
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

    /// The steps the signature takes.
    pub fn steps(&self) -> u16 {
        self.d.steps
    }

    /// Zeroes the session (`memzero(s, sizeof *s)`): its data in one call,
    /// the platform's.
    fn clear<P: Platform + ?Sized>(&mut self, plat: &mut P) {
        self.top_cache = None;
        plat.wipe_session(&mut self.d);
    }

    /// Starts a signature (`slh_sign_begin`): R and the digest (R written
    /// to sig), the passes' state. `opt_rand`: n bytes, or None for
    /// deterministic signing (PK.seed). `top_cache`: keygen's.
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
        self.begin_msg(plat, key, Msg::plain(msg), opt_rand, top_cache, sig, steps)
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
        self.begin_msg(
            plat,
            key,
            Msg { pre, body: msg },
            opt_rand,
            top_cache,
            sig,
            steps,
        )
    }

    #[allow(clippy::too_many_arguments)]
    fn begin_msg(
        &mut self,
        plat: &mut plat_ty!(),
        key: &Key,
        msg: Msg<'_>,
        opt_rand: Option<&[u8]>,
        top_cache: Option<&'a [u8]>,
        sig: &mut [u8],
        steps: Steps,
    ) -> Result<(), Error> {
        let r = self.begin_inner(plat, key, msg, opt_rand, top_cache, sig, steps);
        if r.is_err() {
            self.clear(plat);
        }
        r
    }

    /// Each operation of a session is a window of the memory check
    /// ([`Platform::memory_begin`]): what it saw goes into the session,
    /// which the final check reads; nothing between operations is seen.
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
        let faults = plat.state().faults;
        if config::MEMORY_CHECK {
            plat.memory_begin();
        }
        let r = self.begin_body(plat, key, msg, opt_rand, top_cache, sig, steps);
        if config::MEMORY_CHECK {
            let e = plat.memory_end();
            if r.is_ok() {
                self.d.mem_err |= e;
            } else if e != 0 && plat.state().faults == faults {
                // Refused with a memory error in the window: counted here,
                // as no final check will see it (hardening.md H27).
                fault_detected(plat);
            }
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
        sig: &mut [u8],
        steps: Steps,
    ) -> Result<(), Error> {
        self.clear(plat);
        if config::COUNT_REFUSALS {
            // A refusal whose count a fault skipped.
            plat.state().counted = 0;
            if plat.state().pending != 0 {
                fault_detected(plat);
            }
            plat.state().counted = 0;
        }
        let p = self.p;
        if !p.is_valid() {
            return Err(Error::InvalidParams);
        }
        // The parameter set (hardening.md H24): admissible (its digest one of
        // the build's sets') and the key's (the digest keygen recorded): a
        // set the key was not made for is refused and counted. p is the
        // session's own pointer, the one every computation reads and
        // params_intact holds to p_inv; the final check hashes it again.
        // The backend's family the key's too (hardening.md H33): a trait
        // object, so no address to check (the glue maps the caller's
        // integer to one of its own backends); its suite through the
        // session's backend, as every computation calls it.
        {
            let mut dg = [0u8; 32];
            let suite = self.b.suite();
            let bad = p.inadmissible(&mut dg)
                | u32::from(suite == 0)
                | crate::params::key_commit(&dg, suite)
                    .iter()
                    .zip(&key.set_digest)
                    .fold(0u32, |a, (x, y)| a | u32::from(x ^ y));
            if bad != 0 {
                fault_detected(plat);
                return Err(Error::Fault);
            }
            self.d.set_digest = key.set_digest;
        }
        // (Host tests, bit 256: this branch skipped.)
        if config::HARDEN_LOCKOUT
            && plat.state().faults >= config::FAULT_LIMIT
            && !test_skip(plat, 256)
        {
            return Err(Error::Locked); // too many detected
        }
        if config::FAULT_STORE && plat.fault_persisted() >= config::FAULT_LIMIT_PERSISTENT {
            return Err(Error::Locked); // since the last wipe (or unreadable)
        }
        // Read again, as a word: one skipped branch above does not let a
        // locked signer begin (hardening.md H3).
        if config::HARDEN_LOCKOUT && lockout_word(plat, true) != 0 {
            return Err(Error::Locked);
        }
        let redundant = steps.0 & Steps::REDUNDANT.0 != 0;
        // A build that ships a signer can refuse anything but redundant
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
        let len = p.sig_bytes();
        if sig.len() < len || top_cache.is_some_and(|c| c.len() < p.top_cache_bytes()) {
            return Err(Error::BufferTooSmall);
        }
        if opt_rand.is_some_and(|r| r.len() != n) {
            return Err(Error::BadLength);
        }
        // The key's hash context, built in the session's slot: the steps of
        // core's key_ctx_into, without a HashCtx passing through a Result.
        if !p.backend_fits(self.b) {
            return Err(Error::BackendMismatch);
        }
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
        // PK.root's fold for the final verification, held here: the final
        // check folds no root itself, so no call there can be skipped to
        // leave one word in the register the other comes from.
        #[cfg(slh_verify)]
        {
            self.d.pk_fold = !crate::core::fold_root(&key.pk_root[..n]);
            self.d.vfold = !self.d.pk_fold;
        }
        // R, the digest and the positions; pruned sets grind R until every
        // leaf is kept.
        let opt = opt_rand.unwrap_or(&key.pk_seed[..n]);
        let sk_prf = &key.sk_prf[..p.sk_bytes()];
        // (Host tests: bit 128 the base's derivation skipped, R the
        // poison's; bit 16384 the message's absorption skipped in it; bit
        // 131072 the first acceptable candidate passed over.)
        let faults = RFaults::of(
            plat,
            [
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
            0xA6,
            faults,
            &mut d.r[..n],
            &mut d.a.digest,
        )?;
        #[cfg(slh_r_twice)]
        {
            d.r_cand = _cand;
        }
        #[cfg(slh_r_twice)]
        {
            // What pass 2 derives R again from.
            self.d.r_sk_prf[..sk_prf.len()].copy_from_slice(sk_prf);
            self.d.r_opt[..n].copy_from_slice(opt);
            // "Differ" until pass 2's derivation says otherwise: a skipped
            // derivation or store leaves a difference, never "agree" (0 was
            // "agree": one skipped store voided the check).
            self.d.r_diff = R_UNSET;
        }
        sig[..n].copy_from_slice(&self.d.r[..n]);
        self.top_cache = top_cache;
        // The cache as given now: one changed later is the caller's
        // (refused before the top unit, uncounted), not a fault.
        if let Some(c) = top_cache {
            self.d.cache_sha = Sha256::digest(&c[..p.top_cache_bytes()]);
        }
        if top_cache.is_some() {
            // The top cache leads to PK.root before anything is signed: a
            // wrong one is refused here, uncounted (the caller's), so that a
            // mismatch at the top unit later, with the cache unchanged, is a
            // fault and counts. Without this a top-unit refusal of pass 1 was
            // never counted: free tries to calibrate a fault on the layer
            // trees (hardening.md H21, route C).
            let mut root = [0u8; MAX_N];
            let good = layer_root(
                p,
                self.b,
                &self.d.hc,
                plat,
                p.d() - 1,
                0,
                0,
                None,
                &mut root[..n],
                None,
                top_cache,
                false,
            ) && root[..n] == self.d.pk_root[..n];
            wipe(&mut root);
            if !good {
                wipe(&mut sig[..n]); // R: nothing of a refused signature
                return Err(Error::RootMismatch);
            }
        }
        self.d.off = n;
        self.d.fors_steps = if steps.0 & Steps::FORS_ONCE.0 != 0 {
            1
        } else {
            u16::from(p.k)
        };
        self.d.pass_steps = self.d.fors_steps + u16::from(p.d);
        self.d.steps = self.d.pass_steps;
        if redundant {
            self.d.redundant = true;
            #[cfg(slh_per_step)]
            {
                // The second pass's digest and positions, derived again from
                // R: both must agree now, and each pass then keeps its own.
                // The message cannot change within this call: a difference
                // is a fault (no hash of the message after the fact to
                // excuse it: one fault there would uncount a detection).
                let again = self.digest_r(true, msg).is_ok();
                let differ = !again || self.d.a != self.d.b;
                if differ {
                    fault_detected(plat);
                    wipe(&mut sig[..n]); // R (hardening.md H12), as the C does
                    return Err(Error::Fault);
                }
            }
            #[cfg(slh_whole)]
            {
                self.d.steps = 2 * self.d.pass_steps;
                if !config::COUNT_REFUSALS {
                    self.d.msg_sha = msg.sha256(); // to tell a changed message
                }
                #[cfg(slh_pass1_hash)]
                {
                    // The first pass writes nothing: the buffer is poisoned
                    // once, now.
                    sig[n..len].fill(POISON);
                    self.d.run = Sha256::new();
                    self.d.run.update(&sig[..n]);
                }
            }
            if config::HARDEN_INFECT {
                for c in self.d.nonce.as_chunks_mut::<4>().0 {
                    *c = plat.rand32().to_le_bytes();
                }
            }
            #[cfg(slh_mask_output)]
            {
                // K (hardening.md H26): unique per session even across
                // boots, or the session refused and counted. The masked
                // bytes are a one-time pad only while K never repeats: a
                // clean release with the same K gives the keystream, and
                // with it every aborted session's buffer. K used to repeat
                // across boots with one skip (the count restarts at boot, a
                // skipped draw left the poison, a skipped absorption of the
                // seed left SK.prf alone). Now the draw is checked to have
                // landed (mask_draw), a secret drawn once per boot goes in
                // too, and K is derived twice through separate calls and
                // compared.
                let mut seed = [0u8; 36];
                let mut drawn = mask_draw(plat, &mut seed[..32]);
                if plat.state().mask_boot_w != MASK_BOOT_W {
                    let mut boot = [0u8; 32];
                    drawn = drawn && mask_draw(plat, &mut boot);
                    if drawn {
                        let st = plat.state();
                        st.mask_boot = boot;
                        st.mask_boot_w = MASK_BOOT_W;
                    }
                    wipe(&mut boot);
                }
                let st = plat.state();
                st.mask_count = st.mask_count.wrapping_add(1);
                seed[32..].copy_from_slice(&st.mask_count.to_be_bytes());
                let boot = plat.state().mask_boot;
                let mut h = Sha256::new();
                // (Host tests, bit 8192: the seed's absorption skipped.)
                if !test_skip(plat, 8192) {
                    h.update(&seed);
                }
                h.update(&boot);
                h.update(&key.sk_prf);
                h.finalize_into(&mut self.d.mask_base);
                // The same bytes again, split another way, in another
                // context.
                let mut h2 = Sha256::new();
                h2.update(&seed[..17]);
                h2.update(&seed[17..]);
                h2.update(&boot);
                h2.update(&key.sk_prf);
                let mut k2 = [0u8; 32];
                h2.finalize_into(&mut k2);
                let mut kd = self
                    .d
                    .mask_base
                    .iter()
                    .zip(&k2)
                    .fold(0u32, |a, (x, y)| a | u32::from(x ^ y));
                // K_m, the key the keystream uses, twice as well. Derived
                // once, into the zeroed session, one skipped call left it
                // zero or public (K's absorption): the caller then
                // unmasked every unit as it was written, and the session
                // ended uncounted, its output noise (the release key is
                // derived apart).
                // (Host tests, bit 262144: the first derivation skipped.)
                if !test_skip(plat, 262144) {
                    self.d.mask_key =
                        crate::core::mask_key(&self.d.mask_base, &key.pk_root[..n], 0);
                }
                k2 = crate::core::mask_key(&self.d.mask_base, &key.pk_root[..n], 0);
                kd |= self
                    .d
                    .mask_key
                    .iter()
                    .zip(&k2)
                    .fold(0u32, |a, (x, y)| a | u32::from(x ^ y));
                wipe(&mut seed);
                wipe(&mut k2);
                if !drawn || kd != 0 || plat.state().mask_boot_w != MASK_BOOT_W {
                    wipe(&mut sig[..n]); // R (hardening.md H12)
                    self.clear(plat);
                    fault_detected(plat);
                    return Err(Error::Fault);
                }
                // Until the final verification computes one: no root's key.
                for (v, k) in self.d.vroot.iter_mut().zip(key.pk_root.iter()) {
                    *v = !*k;
                }
                // Until the final check stores its word: an error, so a
                // skipped check or store releases noise.
                self.d.rel_e = REL_UNSET;
                // R, the first bytes the caller's buffer holds.
                let r = &mut sig[..n];
                crate::core::mask_apply(&self.d.mask_key, 0, n, 0x5A, |i, k| r[i] ^= k);
            }
        }
        if config::SHUFFLE_FORS && !self.draw_fors(plat, false) {
            fault_detected(plat);
            wipe(&mut sig[..n]); // R (hardening.md H12)
            return Err(Error::Fault);
        }
        self.d.mode_w = if redundant { REDUNDANT_W } else { SINGLE_W };
        self.d.p_inv = !(p as *const Params as usize);
        self.d.sig_addr = sig.as_ptr() as usize;
        self.d.sig_inv = !self.d.sig_addr;
        self.d.total = (0..self.d.steps).map(|i| self.step_units(i)).sum();
        self.d.active = true;
        Ok(())
    }

    /// The message digest for the session's R into a pass (`second`: per
    /// step's pass b), which reads its positions from it. `Grinding`: a
    /// layer's leaf is not kept (pruned sets), so not this R. One copy:
    /// begin's, and that of every pass that derives both again.
    fn digest_r(&mut self, second: bool, msg: Msg<'_>) -> Result<(), Error> {
        let p = self.p;
        let (n, m) = (p.n(), p.digest_bytes());
        let d = &mut self.d;
        #[cfg(slh_per_step)]
        let ps = if second { &mut d.b } else { &mut d.a };
        #[cfg(not(slh_per_step))]
        let (ps, _) = (&mut d.a, second);
        let r = h_msg(
            p,
            self.b,
            &d.hc,
            &d.r[..n],
            &d.pk_root[..n],
            msg,
            &mut ps.digest[..m],
        );
        if cfg!(slh_pruning) && r.is_ok() && !in_kept(p, &parse_positions(p, &ps.digest)) {
            return Err(Error::Grinding);
        }
        r
    }

    /// A fresh order of the FORS trees for the pass; false if a draw fell
    /// outside it.
    ///
    /// No order until one is drawn. At the switch the session still held
    /// pass 1's, a valid one: a skipped draw there had pass 2 build its
    /// trees in pass 1's order, and the same fault at the same moment of
    /// both passes landed on the same tree every time, not 1 time in k.
    /// Left undrawn (`skip`: host tests) it now names no tree, refused and
    /// counted at the first FORS unit.
    fn draw_fors<P: Platform + ?Sized>(&mut self, plat: &mut P, skip: bool) -> bool {
        self.d.fors_perm.fill(0xFF);
        let Some(perm) = self.d.fors_perm.get_mut(..self.p.k()) else {
            return false;
        };
        let drawn = skip || shuffle(plat, perm);
        test_order(plat, 1, perm);
        drawn
    }

    fn step_units(&self, step: u16) -> u32 {
        if !config::PROGRESS_BY_WORK {
            return 1;
        }
        let d = &self.d;
        let step = if d.redundant {
            step % d.pass_steps
        } else {
            step
        };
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
        let leaf = if cached { 0 } else { wots_leaf_units(p) };
        sign + tree_units(u32::from(p.live(j)), p.h(j), leaf)
    }

    /// A random pause (`random-delays`: dummy hash calls; nothing
    /// otherwise). One copy of the call's arguments.
    #[cfg_attr(slh_random_delays, inline(never))]
    fn pause<P: Platform + ?Sized>(&self, plat: &mut P, bits: u32) {
        jitter(self.b, &self.d.hc, plat, bits);
    }

    /// Whether the session writes to the signer's own buffer (the
    /// whole-signature redundant mode without unit checks).
    fn secure_output(&self) -> bool {
        config::HAVE_REDUNDANT
            && !config::REDUNDANT_PER_STEP
            && !config::WHOLE_UNIT_CHECK
            && self.d.mode_w == REDUNDANT_W
    }

    /// Whether the session still holds the parameters begin was given.
    /// 0 when the set the session signed with, hashed again now through the
    /// session's pointer, is the key's (the digest begin copied), else
    /// nonzero (hardening.md H24): checked where the set was used, not only
    /// where it was chosen, into the error word and the release key.
    fn set_word(&self) -> u32 {
        // The set and the backend's family (hardening.md H33), again.
        crate::params::key_commit(&self.p.digest(), self.b.suite())
            .iter()
            .zip(&self.d.set_digest)
            .fold(0u32, |a, (x, y)| a | u32::from(x ^ y))
    }

    fn params_intact(&self) -> bool {
        (self.p as *const Params as usize ^ self.d.p_inv) == usize::MAX
    }

    /// The session's mode and parameter pointer as begin set them, and in
    /// the secure-output mode the signer's buffer.
    fn session_intact(&self, sig: &[u8]) -> bool {
        let d = &self.d;
        let mode = match d.mode_w {
            REDUNDANT_W => d.redundant,
            SINGLE_W => !d.redundant,
            _ => false,
        };
        mode && self.params_intact()
            && (d.sig_addr ^ d.sig_inv) == usize::MAX
            && (!self.secure_output() || sig.as_ptr() as usize == d.sig_addr)
    }

    /// Whether the session is single-pass, read again from memory: only
    /// this lets run_unit take its unchecked path. The places go through
    /// the black box, not their values: on this path the dispatch has
    /// compared mode_w already, so `black_box(self.mode_w)` is handed the
    /// constant it was found equal to and nothing is read again. The
    /// constant comes from memory too, not from the dispatch's literal.
    /// The session data goes through the black box first, so the fields'
    /// addresses are derived from it at each call: otherwise the compiler
    /// keeps them in registers from the dispatch, and code reached by a
    /// skipped branch dereferences whatever those registers hold then.
    #[cfg(slh_unit_check)]
    fn single_confirmed(&self) -> bool {
        let d = black_box(&self.d);
        *black_box(&d.mode_w) == *black_box(&SINGLE_MEM) && !*black_box(&d.redundant)
    }

    /// Whether the caller's message is still the one begin hashed.
    #[cfg(slh_whole)]
    fn msg_unchanged(&self, msg: Msg<'_>) -> bool {
        let mut d = msg.sha256();
        let same = d == self.d.msg_sha;
        wipe(&mut d);
        same
    }

    /// One step (`slh_sign_step`). On a refusal (`Err`) the session and
    /// sig are zeroed.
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

    fn step_inner<P: Platform + ?Sized>(
        &mut self,
        plat: &mut P,
        msg: Msg<'_>,
        sig: &mut [u8],
    ) -> Result<Step, Error> {
        let faults = plat.state().faults;
        if config::MEMORY_CHECK {
            plat.memory_begin();
        }
        // What the earlier windows saw: a step that ends the session
        // zeroes it.
        let before = if self.d.active { self.d.mem_err } else { 0 };
        let r = self.step_body(plat, msg, sig);
        if config::MEMORY_CHECK {
            let e = plat.memory_end() | before;
            if self.d.active {
                self.d.mem_err |= e;
            } else if e != 0 && plat.state().faults == faults {
                // The step ended the session with a memory error in its
                // window, and counted nothing for it: counted here
                // (hardening.md H27).
                fault_detected(plat);
            }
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
            return Err(Error::Inactive);
        }
        let p = self.p;
        let len = p.sig_bytes();
        if sig.len() < len {
            // A caller's buffer too small: refused (counted as any refusal
            // with `count-refusals`), nothing of it written.
            self.refuse(plat, sig, 0, config::COUNT_REFUSALS);
            return Err(Error::BufferTooSmall);
        }
        // Every other refusal leaves here: (bytes of sig to zero, whether
        // it counts as a detection).
        let (wiped, count) = 'refused: {
            // The lockout read at every step too (hardening.md H3): reached since
            // begin, the session ends, uncounted (the detections were).
            if config::HARDEN_LOCKOUT && lockout_word(plat, false) != 0 {
                break 'refused (if self.params_intact() { len } else { 0 }, false);
            }
            if !self.session_intact(sig) {
                // Always a detection; sig zeroed if the parameters still say
                // how long it is.
                break 'refused (if self.params_intact() { len } else { 0 }, true);
            }
            if config::COUNT_REFUSALS {
                let st = plat.state();
                st.counted = 0;
                st.pending = PENDING_W; // cleared by a completed step
            }
            let mut step = self.d.step;
            if config::HAVE_REDUNDANT
                && !config::REDUNDANT_PER_STEP
                && self.d.mode_w == REDUNDANT_W
                && step >= self.d.pass_steps
            {
                step -= self.d.pass_steps; // the second pass repeats the first
            }
            // The step says how many units; each pass's count says which.
            let units = if step < self.d.fors_steps && self.d.fors_steps == 1 {
                p.k
            } else {
                1
            };
            for _ in 0..units {
                if !self.run_unit(plat, msg, sig) {
                    break 'refused (len, config::COUNT_REFUSALS);
                }
            }
            self.d.done += self.step_units(self.d.step);
            self.d.step += 1;
            #[cfg(slh_whole)]
            {
                if self.d.mode_w == REDUNDANT_W
                    && self.d.step == self.d.steps
                    && !self.final_check(plat, msg, sig)
                    // Host tests: the refusal skipped, what is released then.
                    && !test_skip(plat, 64)
                {
                    break 'refused (len, config::COUNT_REFUSALS);
                }
                #[cfg(slh_mask_output)]
                if self.d.mode_w == REDUNDANT_W && self.d.step == self.d.steps {
                    // The release, in this step (finish is a call the caller
                    // times): the buffer unmasked with the key of the root
                    // the final verification computed. It equals the mask's
                    // only if that root is PK.root, so a skipped check (its
                    // root left at !PK.root) or a signature that does not
                    // verify comes out as keystream noise.
                    // The key also takes what only a fault changes and a
                    // verifying signature does not show: R as derived
                    // twice and the memory errors, the word the final check
                    // stored (`rel_e`, an error until then). Each entered
                    // the final check's verdict, but that is one branch:
                    // skipped, a valid signature under a faulted R (hardening.md H2) or
                    // over flipped memory (hardening.md H5) came out readable. The
                    // stored word, not a fresh read: an error raised after
                    // the token was set made the key another while finish
                    // reported the full length.
                    let mut rk = crate::core::mask_key(
                        &self.d.mask_base,
                        &self.d.vroot[..p.n()],
                        self.d.rel_e,
                    );
                    let off = self.d.off;
                    if let Some(b) = sig.get_mut(..off) {
                        crate::core::mask_apply(&rk, 0, off, 0x96, |i, k| b[i] ^= k);
                    }
                    wipe(&mut rk);
                    wipe(&mut self.d.mask_base);
                }
                if self.d.mode_w == REDUNDANT_W && self.d.step == self.d.pass_steps {
                    // First pass done: keep its digest, sign again into the
                    // same buffer, from the digest and positions derived
                    // again.
                    let first_done = self.units_done();
                    let n = p.n();
                    // With unit checks the first pass left only its unit
                    // digests, and R is the session's.
                    #[cfg(not(slh_unit_check))]
                    {
                        let d = &mut self.d;
                        #[cfg(slh_pass1_hash)]
                        d.run.finalize_into(&mut d.first);
                        #[cfg(not(slh_pass1_hash))]
                        {
                            d.first = Sha256::digest(&sig[..d.off]);
                            if config::HARDEN_POISON {
                                // A unit the second pass skips leaves poison.
                                sig[n..d.off].fill(POISON);
                            }
                        }
                        d.r[..n].copy_from_slice(&sig[..n]); // R as sig holds it
                    }
                    // A random pause: the second pass starts at no fixed offset.
                    self.pause(plat, config::JITTER_PASS_BITS);
                    // Nothing of the first pass carries over: its roots, node
                    // and counts (and the digest, derived again below).
                    self.d.a = Pass::ZERO;
                    black_box(&mut self.d.a);
                    // Its own order.
                    // (Host tests, bit 524288: this draw skipped.)
                    let drawn = !config::SHUFFLE_FORS || {
                        let skip = test_skip(plat, 524288);
                        self.draw_fors(plat, skip)
                    };
                    // The message checked before pass 2 derives anything
                    // from it (hardening.md H4): changed, the caller's doing,
                    // refused uncounted; unchanged, every difference after
                    // this is a fault.
                    if !config::COUNT_REFUSALS && !self.msg_unchanged(msg) {
                        break 'refused (len, false);
                    }
                    let again = drawn && first_done && self.digest_r(false, msg).is_ok();
                    if !again {
                        break 'refused (len, true);
                    }
                    // R derived again (`r-twice`), against the R pass 1 used
                    // (host tests, bit 512: its store skipped).
                    #[cfg(slh_r_twice)]
                    if !test_skip(plat, 512) {
                        // (Host tests, bit 32768: the message's
                        // absorption skipped.)
                        let faults = RFaults::of(plat, [(32768, RFaults::NO_MSG), (0, 0), (0, 0)]);
                        self.d.r_diff = self.r_replay(msg, 0x59, faults);
                    }
                    self.d.off = n;
                }
            }
            if config::COUNT_REFUSALS {
                plat.state().pending = 0; // the step completed
            }
            return Ok(if self.d.step < self.d.steps {
                Step::More
            } else {
                Step::Done
            });
        };
        Err(self.refuse(plat, sig, wiped, count))
    }

    /// The refusal of a started session, the one place for it: counted if
    /// `count` (once per step), the first `len` bytes of sig and the
    /// session zeroed; the reason.
    fn refuse<P: Platform + ?Sized>(
        &mut self,
        plat: &mut P,
        sig: &mut [u8],
        len: usize,
        count: bool,
    ) -> Error {
        if count {
            fault_detected(plat);
        }
        #[allow(unused_mut)]
        let mut why = self.d.a.why;
        #[cfg(slh_per_step)]
        if why == 0 {
            why = self.d.b.why;
        }
        if let Some(s) = sig.get_mut(..len) {
            wipe(s);
        }
        self.clear(plat);
        match why {
            WHY_GRINDING => Error::Grinding,
            WHY_ROOT => Error::RootMismatch,
            _ => Error::Fault,
        }
    }

    fn units_done(&self) -> bool {
        usize::from(self.d.a.unit) == self.p.k() + self.p.d()
    }

    /// The next unit into sig, within the signature's size. Out of line (as
    /// the C's): inlined into the step's loop over the units, its field
    /// addresses were hoisted out of the loop onto the stack.
    #[inline(never)]
    fn run_unit<P: Platform + ?Sized>(
        &mut self,
        plat: &mut P,
        msg: Msg<'_>,
        sig: &mut [u8],
    ) -> bool {
        let p = self.p;
        let total = p.sig_bytes();
        if self.d.off > total {
            return false;
        }
        #[cfg(slh_per_step)]
        if self.d.mode_w == REDUNDANT_W {
            let u = usize::from(self.d.a.unit);
            if u >= p.k() + p.d() {
                return false; // every unit done: none repeats
            }
            let parts = unit_parts(p, u);
            let mut da = [0u8; MAX_WOTS_LEN];
            let mut db = [0u8; MAX_WOTS_LEN];
            let mut ok = true;
            for i in 0..parts {
                if !ok {
                    break;
                }
                ok = self.check_part(plat, i, &mut da, &mut db, i + 1 == parts, sig);
            }
            wipe(&mut da);
            wipe(&mut db);
            return ok;
        }
        #[cfg(slh_pass1_hash)]
        if self.d.mode_w == REDUNDANT_W && self.d.step < self.d.pass_steps {
            return self.run_unit_hashed(plat, total - self.d.off);
        }
        #[cfg(slh_unit_check)]
        {
            // Anything but a confirmed single-pass session goes the checked
            // way, a faulted load or compare of the mode included.
            if self.d.mode_w != SINGLE_W {
                return self.run_unit_checked(plat, msg, sig, total);
            }
            if config::REQUIRE_REDUNDANT || !self.single_confirmed() {
                fault_detected(plat);
                return false;
            }
        }
        let _ = msg;
        let u = usize::from(self.d.a.unit);
        if cfg!(slh_whole)
            && self.d.redundant
            && self.d.step >= self.d.pass_steps
            && test_skip(plat, 1)
        {
            // Host tests: the second pass's unit skipped, its count moved.
            self.d.off += unit_bytes(p, u);
            self.d.a.unit += 1;
            return true;
        }
        if self.d.redundant {
            self.pause(plat, config::JITTER_UNIT_BITS);
        }
        self.run_unit_single(plat, sig, total)
    }

    /// The unchecked single-pass write: confirmed again, then the next unit
    /// straight into sig. Out of line, so the confirmation reads the
    /// session through this call's own argument, after its own prologue:
    /// code reached by one skipped branch elsewhere in run_unit (laid out
    /// before this call) confirms the session itself, not whatever the
    /// registers of run_unit's dispatch hold then (fault simulation).
    #[inline(never)]
    fn run_unit_single<P: Platform + ?Sized>(
        &mut self,
        plat: &mut P,
        sig: &mut [u8],
        total: usize,
    ) -> bool {
        #[cfg(slh_unit_check)]
        if !self.single_confirmed() {
            fault_detected(plat);
            return false;
        }
        // A shuffled FORS tree goes to its place: the room counted from it.
        let place = self.unit_place(usize::from(self.d.a.unit));
        if place > total {
            fault_detected(plat);
            return false;
        }
        let l = self.unit(plat, Some(&mut sig[place..total]));
        self.d.off += l;
        l != 0
    }

    /// Per step: part i of the next unit, computed by both passes into the
    /// scratch and written to sig only if both agree (compared twice).
    #[cfg(slh_per_step)]
    #[allow(clippy::too_many_arguments)]
    fn check_part<P: Platform + ?Sized>(
        &mut self,
        plat: &mut P,
        i: usize,
        da: &mut [u8; MAX_WOTS_LEN],
        db: &mut [u8; MAX_WOTS_LEN],
        last: bool,
        sig: &mut [u8],
    ) -> bool {
        let total = self.p.sig_bytes();
        if self.d.off > total {
            return false;
        }
        let room = total - self.d.off;
        let (ua, ub) = (self.d.a.unit, self.d.b.unit);
        if i == 0 {
            self.pause(plat, config::JITTER_UNIT_BITS);
        }
        let ra = self.part(false, plat, i, da);
        let mut ok = ra.is_some();
        let la = ra.unwrap_or(0).min(PART_MAX);
        let mut h0 = [0u8; 32];
        let (mut miss_a, mut miss_b) = (MISS_UNSET, MISS_UNSET);
        unit_digest(
            ua,
            i as u16,
            &self.d.scratch[..la],
            &mut h0,
            &mut miss_a,
            false,
        );
        #[cfg(slh_test_hooks)]
        let test_a = self.d.scratch;
        if config::HARDEN_POISON {
            // A skipped second computation leaves poison.
            self.d.scratch.fill(POISON);
        }
        let lb;
        if !test_skip(plat, 1) {
            if i == 0 {
                self.pause(plat, config::JITTER_UNIT_BITS);
            }
            let rb = self.part(true, plat, i, db);
            ok = rb.is_some() && ok;
            lb = rb.unwrap_or(0);
        } else {
            if last {
                self.d.b.unit += 1; // the attacker's best case: the count moves
            }
            lb = la;
        }
        let lbc = lb.min(PART_MAX);
        let mut h1 = [0u8; 32];
        unit_digest(
            ub,
            i as u16,
            &self.d.scratch[..lbc],
            &mut h1,
            &mut miss_b,
            false,
        );
        #[cfg(slh_test_hooks)]
        if h0 != h1 {
            let off = self.d.off;
            let h = &mut plat.state().hooks;
            if h.nparts < h.parts.len() {
                let t = &mut h.parts[h.nparts];
                t.off = off;
                t.len = lbc;
                t.a = test_a;
                t.b = self.d.scratch;
                h.nparts += 1;
            }
        }
        let d = &mut self.d;
        // Both digests over all of their bytes, and equal.
        let mut w = agree_word(&h0, &h1)
            .wrapping_add(miss_a)
            .wrapping_add(miss_b);
        if config::HARDEN_COUNTS {
            // Both passes on the same part, of one length; each count moved
            // by one with the unit's last part, else not at all.
            let s = u16::from(last);
            w = w
                .wrapping_add((la ^ lb) as u32)
                .wrapping_add(u32::from(ua ^ ub))
                .wrapping_add(u32::from(d.a.unit ^ ua.wrapping_add(s)))
                .wrapping_add(u32::from(d.b.unit ^ ub.wrapping_add(s)));
        }
        if config::HARDEN_INFECT {
            infect(&d.hc, &d.nonce, &h0, &h1, &mut d.scratch[..lbc]);
        }
        if test_skip(plat, 2) {
            w = OK_WORD;
        }
        // The verdicts and the release, as run_unit_checked's: each check
        // with its own load of its constant and its own place for its word,
        // sig's place taken between the two verdicts.
        let w2 = black_box(w); // checked again, from memory
        let mut released = false;
        let mut copy_bad = false;
        if ok
            && w == OK_WORD
            && lb <= room
            && let Some(dst) = sig.get_mut(d.off..d.off + lb)
            && let Some(src) = d.scratch.get(..lb)
            && w2 == ok_word()
        {
            dst.copy_from_slice(src);
            if test_skip(plat, 8) && !dst.is_empty() {
                // Host tests: the copy differs from what was compared.
                dst[dst.len() / 2] ^= 1;
            }
            released = true;
            if config::HARDEN_COPY {
                // The bytes released are the ones compared.
                let mut h2 = [0u8; 32];
                let mut miss_c = MISS_UNSET;
                unit_digest(ub, i as u16, dst, &mut h2, &mut miss_c, false);
                if agree_word(&h2, &h0).wrapping_add(miss_c) != ok_word() && !test_skip(plat, 2) {
                    wipe(dst);
                    released = false;
                    copy_bad = true;
                }
            }
            if released {
                d.off += lb;
            }
        }
        ok = released;
        // A refusal for a difference is a fault; a copy that differs from
        // what was compared too.
        if !ok && (w != OK_WORD || copy_bad) {
            fault_detected(plat);
        }
        wipe(&mut d.scratch);
        ok
    }

    /// Pass-1 hash: the next unit of the first pass, part by part through
    /// the scratch into the running digest; nothing written to sig.
    #[cfg(slh_pass1_hash)]
    fn run_unit_hashed<P: Platform + ?Sized>(&mut self, plat: &mut P, room: usize) -> bool {
        let p = self.p;
        let u = usize::from(self.d.a.unit);
        if u >= p.k() + p.d() {
            return false;
        }
        let parts = unit_parts(p, u);
        let mut digits = [0u8; MAX_WOTS_LEN];
        let mut total = 0;
        let mut ok = true;
        self.pause(plat, config::JITTER_UNIT_BITS);
        for i in 0..parts {
            if !ok {
                break;
            }
            let r = self.part(false, plat, i, &mut digits);
            ok = r.is_some();
            let l = r.unwrap_or(0);
            total += l;
            ok = ok && l <= PART_MAX && total <= room;
            if ok {
                let d = &mut self.d;
                d.run.update(&d.scratch[..l]);
            }
        }
        wipe(&mut self.d.scratch);
        wipe(&mut digits);
        if ok {
            self.d.off += total;
        }
        ok
    }

    /// Unit check: a unit of either pass through the unit buffer. The first
    /// pass keeps its digest; the second compares its own with it (the
    /// verdict a word, checked twice; the bytes infected by any difference)
    /// and only then writes the unit to sig, checking the copy.
    #[cfg(slh_unit_check)]
    fn run_unit_checked<P: Platform + ?Sized>(
        &mut self,
        plat: &mut P,
        _msg: Msg<'_>, // pass 2 reads no message: its digest was derived at the switch
        sig: &mut [u8],
        total: usize,
    ) -> bool {
        let p = self.p;
        let second = self.d.step >= self.d.pass_steps;
        let u = usize::from(self.d.a.unit);
        if u >= p.k() + p.d() {
            return false; // every unit done: none repeats
        }
        // The unit's identity, the same in both passes whatever their order,
        // and its place: a FORS tree at its tree's, a layer at the bytes
        // written so far.
        let ub = unit_bytes(p, u); // what this unit's length must be
        let (mut id, mut place) = (u, self.d.off);
        if u < p.k() {
            id = self.fors_tree_of(u);
            if config::SHUFFLE_FORS {
                place = p.n() + id * ub;
            }
        }
        if (u < p.k() && id >= p.k()) || place > total {
            fault_detected(plat);
            return false;
        }
        let faults = plat.state().faults; // one fault, counted once
        let room = total - self.d.off;
        self.pause(plat, config::JITTER_UNIT_BITS);
        // The unit's length; 0: it failed.
        let l;
        if second && test_skip(plat, 1) {
            // Host tests: the second pass's unit skipped, its count moved.
            l = ub;
            self.d.a.unit += 1;
            self.d.unit_buf.fill(POISON);
        } else {
            l = self.unit(plat, None);
        }
        let d = &mut self.d;
        let mut ok = l != 0 && l <= room && l <= UNIT_MAX && l <= total - place;
        // The unit's bytes, and the first pass's digest of it (a unit no
        // digest stands for is refused).
        let (Some(buf), Some(sha)) = (
            d.unit_buf.get_mut(..l.min(UNIT_MAX)),
            d.unit_sha.get_mut(id),
        ) else {
            return false;
        };
        // (Host tests, bit 16: the update of the unit's bytes skipped in
        // every digest of it.)
        let skip_bytes = test_skip(plat, 16);
        if !second {
            if ok {
                let mut h1 = [UNSET_PASS1; 32];
                let mut miss = MISS_UNSET;
                // (Host tests, bit 4: no digest of a unit computed.)
                if !test_skip(plat, 4) {
                    unit_digest(id as u16, 0, buf, &mut h1, &mut miss, skip_bytes);
                }
                // A digest over fewer bytes than the unit's is not kept: the
                // unit is refused, and as a fault.
                ok = ok && miss == 0;
                if ok {
                    // Its first bytes are kept.
                    sha.copy_from_slice(&h1[..UNIT_SHA_LEN]);
                    d.off += l;
                }
                wipe(&mut h1);
                if !ok && !config::COUNT_REFUSALS && plat.state().faults == faults {
                    fault_detected(plat);
                }
            }
            wipe(&mut self.d.unit_buf);
            return ok;
        }
        // The first pass's digest, kept apart while the second is computed:
        // one skipped instruction can leave the SHA-256 context of the
        // second at a stale address, and where that is the stored digest,
        // the computation overwrites it with the second's and the two agree
        // (fault simulation). The digest must still equal its copy then
        // (read again through black_box: the compiler may not assume it
        // unchanged); a context on the copy instead fails the same check.
        let mut pass1 = *sha;
        let mut h = [UNSET_PASS2; 32];
        let mut miss = MISS_UNSET;
        if !test_skip(plat, 4) {
            unit_digest(id as u16, 0, buf, &mut h, &mut miss, skip_bytes);
        }
        // The digest's first bytes, as the table keeps them (UNIT_SHA_LEN
        // is at most 32: never the else).
        let Some(hk) = h.first_chunk::<UNIT_SHA_LEN>() else {
            return false;
        };
        // Equal to the first pass's, over all of the unit's bytes.
        let mut w = agree_word(hk, sha)
            .wrapping_add(agree_word(black_box(&*sha), black_box(&pass1)))
            .wrapping_sub(OK_WORD)
            .wrapping_add(miss);
        wipe(&mut pass1);
        if config::HARDEN_COUNTS {
            // The pass moved by exactly one unit, of the unit's length.
            w = w
                .wrapping_add(u32::from(d.a.unit ^ (u as u16 + 1)))
                .wrapping_add((l ^ ub) as u32);
        }
        if config::HARDEN_INFECT {
            infect(&d.hc, &d.nonce, sha, hk, buf);
        }
        if test_skip(plat, 2) {
            w = OK_WORD;
        }
        // The verdicts and the release. Each check loads its constant
        // itself and reads its word from its own place (the first the
        // literal and w, the second and the copy check OK_WORD from memory
        // and w2 from its slot), and other work lies between any two of
        // them and the infection, so that one glitch (a few instructions
        // skipped in a row) takes out at most one: the infection's loop
        // above, the first verdict, sig's place taken, the second verdict,
        // the copy and its digest, the copy check.
        let w2 = black_box(w);
        let mut copy_bad = false;
        let mut released = false;
        if ok
            && w == OK_WORD
            && let Some(dst) = sig.get_mut(place..place + l)
            && w2 == ok_word()
        {
            #[cfg(slh_mask_output)]
            crate::core::mask_apply(&d.mask_key, place, l, 0x3C, |i, k| dst[i] = buf[i] ^ k);
            #[cfg(not(slh_mask_output))]
            dst.copy_from_slice(buf);
            if test_skip(plat, 8) && !dst.is_empty() {
                // Host tests: the copy differs from what was compared.
                dst[dst.len() / 2] ^= 1;
            }
            released = true;
            if config::HARDEN_COPY {
                // The bytes released are the ones compared.
                let mut h2 = [UNSET_COPY; 32];
                let mut miss_c = MISS_UNSET;
                if !test_skip(plat, 4) {
                    // Masked: the bytes as the release will unmask them, the
                    // keystream generated again apart from the write's
                    // (another poison), into the unit's buffer.
                    #[cfg(slh_mask_output)]
                    {
                        crate::core::mask_apply(&d.mask_key, place, l, 0xC5, |i, k| {
                            buf[i] = dst[i] ^ k
                        });
                        unit_digest(id as u16, 0, buf, &mut h2, &mut miss_c, skip_bytes);
                    }
                    #[cfg(not(slh_mask_output))]
                    unit_digest(id as u16, 0, dst, &mut h2, &mut miss_c, skip_bytes);
                }
                // (No first bytes: no agreement.)
                let agree = h2
                    .first_chunk::<UNIT_SHA_LEN>()
                    .map_or(0, |k| agree_word(k, sha))
                    .wrapping_add(miss_c);
                if agree != ok_word() && !test_skip(plat, 2) {
                    wipe(dst);
                    released = false;
                    copy_bad = true;
                }
                wipe(&mut h2);
            }
            if released && test_skip(plat, 32) && !dst.is_empty() {
                // Host tests: changed past its checks (the block route's
                // result: the final verification's to refuse).
                dst[dst.len() / 2] ^= 1;
            }
            if released {
                d.off += l;
            }
        }
        ok = released;
        wipe(&mut d.unit_buf);
        wipe(&mut h);
        // A message the caller changed between the passes is not a fault
        // (unless every refusal counts); a copy that differs always is.
        let same = plat.state().faults == faults;
        if config::COUNT_REFUSALS {
            if !ok && same && copy_bad {
                fault_detected(plat);
            }
        } else if !ok
            && same
            && (copy_bad || ((w != OK_WORD || w2 != ok_word()) && !self.d.changed))
        {
            fault_detected(plat);
        }
        ok
    }

    /// Whether the top cache is the one begin hashed; a different one marks
    /// the session changed by its caller (its refusal uncounted). Checked
    /// before the top layer's unit is computed, never after a mismatch.
    fn cache_unchanged(&mut self) -> bool {
        let Some(c) = self.top_cache else {
            return true;
        };
        let mut h = Sha256::digest(&c[..self.p.top_cache_bytes().min(c.len())]);
        let same = h == self.d.cache_sha;
        wipe(&mut h);
        if !same {
            self.d.changed = true;
        }
        same
    }

    /// Whether the caller changed what it was given or holds (hardening.md H6):
    /// the message, R or a released unit in its buffer (read through the
    /// mask) against pass 1's digests. Taken before the final verification,
    /// so that a fault on it cannot uncount the verification's detection: a
    /// refusal it causes releases nothing.
    #[cfg(slh_unit_check)]
    fn caller_changed(&mut self, msg: Msg<'_>, sig: &[u8]) -> bool {
        let p = self.p;
        let n = p.n();
        let mut changed = !self.msg_unchanged(msg);
        let d = &mut self.d;
        let mut r = [0u8; MAX_N];
        r[..n].copy_from_slice(&sig[..n]);
        #[cfg(slh_mask_output)]
        crate::core::mask_apply(&d.mask_key, 0, n, 0x2E, |i, k| r[i] ^= k);
        changed |= r[..n] != d.r[..n];
        wipe(&mut r);
        let mut place = n;
        for id in 0..p.k() + p.d() {
            let l = unit_bytes(p, id);
            let (Some(src), Some(buf)) = (sig.get(place..place + l), d.unit_buf.get_mut(..l))
            else {
                return true;
            };
            buf.copy_from_slice(src);
            #[cfg(slh_mask_output)]
            crate::core::mask_apply(&d.mask_key, place, l, 0xE1, |i, k| buf[i] ^= k);
            let mut h = [UNSET_COPY; 32];
            let mut miss = MISS_UNSET;
            unit_digest(id as u16, 0, buf, &mut h, &mut miss, false);
            let agree = h
                .first_chunk::<UNIT_SHA_LEN>()
                .map_or(0, |k| agree_word(k, &d.unit_sha[id]))
                .wrapping_add(miss);
            changed |= agree != OK_WORD;
            wipe(&mut h);
            place += l;
        }
        wipe(&mut d.unit_buf);
        if changed {
            d.changed = true;
        }
        changed
    }

    /// R derived again, from fresh state: its search replayed from
    /// candidate 0 through the routine begin searched with ([`r_search`]).
    /// 0 only if the search ends at the candidate pass 1 took (`r_cand`),
    /// with the R both passes sign with and the digest pass 2 signs with;
    /// anything else, a search that found nothing included, is a
    /// difference.
    ///
    /// Called at the switch to pass 2 (`r-twice`, hardening.md H2: one fault
    /// that made R a constant gave valid signatures under an R the attacker
    /// knows) and once more in the final check (`r-thrice`, hardening.md
    /// H28). The first two derivations are the same instructions at two
    /// moments the request fixes, so one skip repeated in both (the
    /// message's absorption, a block's compression) left them agreeing on
    /// an R that does not depend on the message; the third then still
    /// derives the real R, and all three must agree. Each replays the whole
    /// search: a fault that made pass 1 pass over its first acceptable
    /// candidate (a valid signature under the next) has to be repeated in
    /// both replays.
    ///
    /// The R in the caller's buffer is not compared here: a caller may
    /// change it between steps, and that is not a fault (hardening.md H6);
    /// `caller_changed` compares it with pass 1's before the final
    /// verification. `poison`: this derivation's. Not inlined: the
    /// derivations are separate executions of one copy of the code.
    #[cfg(slh_r_twice)]
    #[inline(never)]
    fn r_replay(&self, msg: Msg<'_>, poison: u8, faults: RFaults) -> u32 {
        let (p, d) = (self.p, &self.d);
        let (n, m) = (p.n(), p.digest_bytes());
        let mut rc = [!poison; MAX_N];
        let mut dg = [poison ^ 0x5A; MAX_DIGEST];
        let found = r_search(
            p,
            self.b,
            &d.hc,
            &d.r_sk_prf[..p.sk_bytes()],
            &d.r_opt[..n],
            &d.pk_root[..n],
            msg,
            poison,
            faults,
            &mut rc[..n],
            &mut dg,
        );
        // "Differ" unless the search ends at an acceptable candidate, and
        // that candidate is the one taken.
        let mut x = match found {
            Ok(c) => c ^ d.r_cand,
            Err(_) => R_UNSET,
        };
        let mut i = 0usize;
        while *black_box(&i) < n {
            x |= u32::from(rc[i] ^ d.r[i]);
            i += 1;
        }
        // Each loop ran to its end.
        x |= (*black_box(&i) ^ n) as u32;
        let mut i = 0usize;
        while *black_box(&i) < m {
            x |= u32::from(dg[i] ^ d.a.digest[i]);
            i += 1;
        }
        x |= (*black_box(&i) ^ m) as u32;
        wipe(&mut rc);
        wipe(&mut dg);
        x.wrapping_mul(0x0101_0101) // odd: nonzero for any difference
    }

    /// The verification of the finished signature as a word: the
    /// complement of the fold of the root it leads to
    /// ([`crate::core::verify_fold`]), which the caller compares with the
    /// complement of PK.root's fold, in the final word, from memory and in
    /// the release token. No constant means "verified": the word this
    /// returned before, `VERIFY_OK_W` or 0, lost to one skipped instruction
    /// in the C signer (the fault simulation of the final step: the call to
    /// the verifier skipped, r0 kept a pointer read as true; the load of the
    /// constant skipped in the caller). Not inlined: a skipped call returns
    /// whatever r0 held, which is not that word.
    ///
    /// The fault-injection scenario it stops: the attacker corrupts one
    /// block of a unit as it is written (a glitch that flips a word of a
    /// chain value or a node) and skips that block's compression, or its
    /// copy into the hash input, in each of the three digests that guard the
    /// unit (the first pass's, the second pass's, the copy check's): three
    /// instruction skips and the corruption (call_skips.py --partial 60: 2
    /// of 135,650 fault combinations in this signer, 2 of 182,415 in the C
    /// one). Every digest then hashed the same bytes without that block, all
    /// comparisons agree, and the session would release the faulty
    /// signature. A random bit flip leaks nothing (a garbled copy of values
    /// a correct signature shows). The danger is a structured fault: a WOTS
    /// chain cut short while it is computed releases chain values below the
    /// signed ones (or a FORS leaf from a wrong index, a FORS secret no
    /// signature shows). The upper layers' WOTS keys sign the same subtree
    /// root in every signature, so such values collect over repeated faulty
    /// signatures until the attacker can sign another root with that key,
    /// graft a tree of their own and forge any message (the grafting fault
    /// attack on SPHINCS+: Castelnovi, Martinelli, Prest 2018). No SK.seed
    /// leaks; the outcome is forgery. The verification recomputes every
    /// chain and tree from the released bytes to PK.root, so any changed
    /// value fails it and the signature is refused; getting past it takes
    /// a fault in the verification too. The block route's unit is in fact
    /// refused a step earlier, by `caller_changed` (its bytes differ from
    /// pass 1's digest in the caller's buffer), uncounted: the signer cannot
    /// tell it from a caller's change (hardening.md H6); nothing is released
    /// either way.
    #[cfg(slh_verify)]
    #[inline(never)]
    fn verify_word<P: Platform + ?Sized>(&mut self, plat: &mut P, msg: Msg<'_>, sig: &[u8]) -> u32 {
        // Stored here, by the verification: a skipped call leaves PK.root's
        // complemented fold (begin), which never agrees.
        let w = self.verify_fold_now(plat, msg, sig);
        // A store the caller reads back (verify_word is not inlined).
        self.d.vfold = black_box(w);
        w
    }

    /// PK.root's fold as begin stored it, loaded from the session.
    #[cfg(slh_verify)]
    #[inline(always)]
    fn session_fold(&self) -> u32 {
        // A load through an opaque pointer: from memory, not a register.
        *black_box(&self.d.pk_fold)
    }

    /// The verification's fold and PK.root's, both loaded from the session
    /// (the second check and the token): never registers the final check
    /// computed, so a skipped call cannot leave one in place of the other.
    #[cfg(slh_verify)]
    #[inline(always)]
    fn folds_from_memory(&self) -> (u32, u32) {
        (*black_box(&self.d.vfold), *black_box(&self.d.pk_fold))
    }

    /// verify_word's fold, not stored.
    #[cfg(slh_verify)]
    #[inline(always)]
    fn verify_fold_now<P: Platform + ?Sized>(
        &mut self,
        plat: &mut P,
        msg: Msg<'_>,
        sig: &[u8],
    ) -> u32 {
        let (p, d) = (self.p, &mut self.d);
        let n = p.n();
        // Host tests (bit 1024): the verification skipped, the root left at
        // PK.root's complement.
        if test_skip(plat, 1024) {
            let mut root = [0u8; MAX_N];
            for (r, k) in root.iter_mut().zip(d.pk_root.iter()) {
                *r = !*k; // hook 1024: PK.root's complement
            }
            #[cfg(slh_mask_output)]
            {
                d.vroot[..].copy_from_slice(&root[..]); // hook 1024
            }
            return !crate::core::fold_root(&root[..n]);
        }
        // A buffer shorter than the signature: the fold of nothing, not
        // PK.root's.
        let s = sig.get(..d.off).unwrap_or(&[]);
        #[cfg(slh_mask_output)]
        {
            // The caller's buffer read through the keystream; the root kept
            // for the release's key.
            let mut root = [0u8; MAX_N];
            let um = crate::core::Unmask {
                key: &d.mask_key,
                buf: &mut d.unit_buf[..],
            };
            let w = crate::core::verify_fold_um(
                p,
                self.b,
                d.hc.pk_seed(),
                &d.pk_root[..n],
                msg,
                s,
                Some(um),
                &mut root,
            );
            d.vroot = root;
            wipe(&mut d.unit_buf);
            w
        }
        #[cfg(not(slh_mask_output))]
        crate::core::verify_fold(p, self.b, d.hc.pk_seed(), &d.pk_root[..n], msg, s)
    }

    /// The final comparison, run by the step that completes the second pass:
    /// both passes equal and (with `verify`) the signature verifies. Sets
    /// the token finish needs.
    ///
    /// The verdict's terms are ORed into one error word, then added to
    /// `OK_WORD` once: summed, two of them cancelled (a corrected memory
    /// error, 1, plus R's difference, all ones, is 0), and a signature under
    /// a faulted R was released. An error word is 0 only if every term is.
    #[cfg(slh_whole)]
    fn final_check<P: Platform + ?Sized>(
        &mut self,
        plat: &mut P,
        msg: Msg<'_>,
        sig: &mut [u8],
    ) -> bool {
        let p = self.p;
        let all = (p.k() + p.d()) as u16;
        // One fault, counted once: the verifier counts a decoding difference
        // itself, and the refusal below would count it again.
        let faults = plat.state().faults;
        // The set, hashed again through the session's pointer (set_word).
        let sw = self.set_word();
        if config::WHOLE_UNIT_CHECK {
            // What only a fault changes, never the caller: the second pass's
            // count and length, a memory error, R as derived twice. Counted
            // before the caller's changes are told, so none of them ends as
            // an uncounted refusal (hardening.md H5: that would be a free probe).
            #[allow(unused_mut)]
            let mut e = u32::from(self.d.a.unit ^ all)
                | (self.d.off ^ p.sig_bytes()) as u32
                | memory_errors(plat, self.d.mem_err)
                | sw;
            #[cfg(slh_r_twice)]
            {
                e |= self.d.r_diff; // R as derived twice
            }
            if !config::COUNT_REFUSALS && e != 0 {
                fault_detected(plat);
            }
            // The caller's changes, told next: refused, uncounted.
            #[cfg(slh_unit_check)]
            if !config::COUNT_REFUSALS && self.caller_changed(msg, sig) {
                return false;
            }
            // R derived a third time, its search replayed (r_replay). It
            // reads the message, so it comes after the caller's changes
            // were told: a difference now is a fault, counted below, and
            // enters the release key.
            // (Host tests, bit 65536: the message's absorption skipped.)
            #[cfg(slh_r_thrice)]
            let r3 = {
                let faults = RFaults::of(plat, [(65536, RFaults::NO_MSG), (0, 0), (0, 0)]);
                self.r_replay(msg, 0x9C, faults)
            };
            #[cfg(not(slh_r_thrice))]
            let r3 = 0u32;
            e |= r3;
            if config::HARDEN_LOCKOUT {
                // Still under the limits (the store read again).
                e |= lockout_word(plat, true);
            }
            #[cfg(slh_final_verify)]
            let (vw, vr) = {
                // Both words from the session, none from a call here
                // (hardening.md H19): with two calls, one glitch over the
                // second left the first one's word in the register the
                // second comes from (PK.root folded first: a skipped
                // verify_word, the small build's final step; the
                // verification first: a skipped fold, the C Bonsai build's).
                // Now PK.root's fold is begin's and the verification stores
                // its own: a skipped call leaves vfold at PK.root's
                // complemented fold.
                let vw = black_box(self.verify_word(plat, msg, sig));
                let vr = self.session_fold();
                e |= vw ^ vr;
                (vw, vr)
            };
            // The memory errors again, after the slow part (the caller's
            // changes, the store, the verification): an error raised there
            // is a fault too, counted below, not only a spoiled token (an
            // uncounted refusal: hardening.md H5).
            let me2 = memory_errors(plat, self.d.mem_err);
            e |= me2;
            let w = OK_WORD.wrapping_add(e);
            let w2 = black_box(w);
            #[allow(unused_mut)]
            let mut ok = w == OK_WORD && self.units_done() && w2 == ok_word();
            #[cfg(slh_final_verify)]
            let differ = vw != vr;
            #[cfg(not(slh_final_verify))]
            let differ = false;
            #[cfg(slh_final_verify)]
            {
                // Checked again, from memory.
                ok = ok && self.folds_from_memory().0 == self.folds_from_memory().1;
            }
            // Every unit agreed with its first pass, nothing above differed,
            // and the signature does not verify, or memory flipped while it
            // was checked: a fault (with count-refusals the step counts it),
            // once.
            let late = differ || (me2 | r3) != 0;
            if late && !config::COUNT_REFUSALS && plat.state().faults == faults {
                fault_detected(plat);
            }
            // The release key's word (hardening.md H1): the error word
            // itself, every term of the verdict as this check saw it. It
            // held only what a verifying signature does not show (R,
            // memory errors, the set): the lockout and the pass's counts
            // then gated the bytes through one branch.
            // The set and backend recomputed once more for it (hardening.md
            // H33): the error word's term (sw) and this one come from two
            // computations, so a fault that zeroes one still leaves the
            // release key wrong.
            #[cfg(slh_mask_output)]
            {
                self.d.rel_e = e | self.set_word();
            }
            if ok {
                // The token, from fresh loads of the folds (token_word).
                #[cfg(slh_final_verify)]
                let (va, vb) = self.folds_from_memory();
                #[cfg(not(slh_final_verify))]
                let (va, vb) = (0u32, 0u32);
                self.d.checked_w =
                    token_word(*black_box(&w2), va, vb, memory_errors(plat, self.d.mem_err));
            }
            return ok;
        }
        if !config::COUNT_REFUSALS && !self.msg_unchanged(msg) {
            return false;
        }
        let off = self.d.off;
        let mut second = Sha256::digest(&sig[..off]);
        // The passes' difference as an error word: agree_word's offset from
        // OK_WORD (d times an odd constant, 0 only for d = 0).
        let mut e = agree_word(&second, &self.d.first).wrapping_sub(OK_WORD) | sw;
        if config::HARDEN_COUNTS {
            // The second pass did every unit once.
            e |= u32::from(self.d.a.unit ^ all) | (off ^ p.sig_bytes()) as u32;
        }
        if config::HARDEN_INFECT {
            // The buffer is the signature infected by any difference.
            let d = &self.d;
            infect(&d.hc, &d.nonce, &d.first, &second, &mut sig[..off]);
        }
        if test_skip(plat, 2) {
            e = 0;
        }
        // No memory error during the signature (read again for the token).
        e |= memory_errors(plat, self.d.mem_err);
        #[cfg(slh_r_twice)]
        {
            e |= self.d.r_diff; // R as derived twice
        }
        #[cfg(slh_r_thrice)]
        {
            // And a third time, its search replayed.
            let faults = RFaults::of(plat, [(65536, RFaults::NO_MSG), (0, 0), (0, 0)]);
            e |= self.r_replay(msg, 0x9C, faults);
        }
        if config::HARDEN_LOCKOUT {
            // Still under the limits (the store read again).
            e |= lockout_word(plat, true);
        }
        // The verification's verdict as two folds that must agree
        // (verify_word), in the error word too, so that the token carries it
        // in w2 (token_word).
        #[cfg(slh_verify)]
        let (vw, vr) = {
            // Both from the session (see the per-root branch).
            let vw = black_box(self.verify_word(plat, msg, sig));
            let vr = self.session_fold();
            e |= vw ^ vr;
            (vw, vr)
        };
        let w = OK_WORD.wrapping_add(e);
        let w2 = black_box(w); // checked again, from memory
        let mut ok = w == OK_WORD;
        let faulty = !ok;
        // The memory errors again, after the verification (counted below).
        let me2 = memory_errors(plat, self.d.mem_err);
        // Checked again: one skipped comparison does not release it.
        ok = ok && self.units_done() && w2 == ok_word() && me2 == 0;
        #[allow(unused_mut)]
        let mut faulty = faulty || me2 != 0;
        #[cfg(slh_verify)]
        {
            ok = ok && self.folds_from_memory().0 == self.folds_from_memory().1;
            // The passes agreed and the signature does not verify: a fault.
            faulty = faulty || vw != vr;
        }
        wipe(&mut second);
        // The message was checked before the comparison (above): a
        // difference now is a fault (with count-refusals the step counts).
        if !config::COUNT_REFUSALS && faulty && plat.state().faults == faults {
            fault_detected(plat);
        }
        if ok {
            // The token, from fresh loads (token_word).
            #[cfg(slh_verify)]
            let (va, vb) = self.folds_from_memory();
            #[cfg(not(slh_verify))]
            let (va, vb) = (0u32, 0u32);
            self.d.checked_w =
                token_word(*black_box(&w2), va, vb, memory_errors(plat, self.d.mem_err));
        }
        ok
    }

    /// The signature's length once every step is done, 0 otherwise
    /// (`slh_sign_finish`); the session is zeroed. An unfinished signature
    /// in the signer's own buffer is wiped.
    pub fn finish(&mut self, plat: &mut plat_ty!(), sig: &mut [u8]) -> usize {
        self.finish_inner(plat, sig)
    }

    fn finish_inner<P: Platform + ?Sized>(&mut self, plat: &mut P, sig: &mut [u8]) -> usize {
        let p = self.p;
        let d = &self.d;
        let mut len = 0;
        if d.active {
            // The whole-signature modes release with the final comparison's
            // token, not on the step count.
            let whole = config::HAVE_REDUNDANT && !config::REDUNDANT_PER_STEP;
            let total = p.sig_bytes();
            let mut done = sig.len() >= total
                && self.session_intact(sig)
                && d.step == d.steps
                && self.units_done()
                && d.off == total;
            #[cfg(slh_per_step)]
            {
                done = done && (d.mode_w != REDUNDANT_W || usize::from(d.b.unit) == p.k() + p.d());
            }
            // The token, read twice from memory, and the mode with it (the
            // places through the black box: by value the two reads were one
            // load, and one faulted load of the mode would skip both
            // checks).
            done = done
                && (!(whole && d.mode_w == REDUNDANT_W) || *black_box(&d.checked_w) == CHECKED_W);
            // Done, with a memory error raised after the final check (the
            // release runs in the last step, after it; the last window
            // closed later): counted and refused, as the released bytes may
            // be wrong (hardening.md H27). A flag present at the final check
            // already refused there.
            let late = done && config::MEMORY_CHECK && d.mem_err != 0;
            if late {
                done = false;
                fault_detected(plat);
                let l = total.min(sig.len());
                wipe(&mut sig[..l]);
            }
            let d = &self.d;
            if done {
                len = d.off;
            } else if !late {
                if config::COUNT_REFUSALS {
                    // Finished before its last step (abort cancels): a
                    // refusal.
                    plat.state().counted = 0;
                    fault_detected(plat);
                } else if config::MEMORY_CHECK && d.mem_err != 0 {
                    // Finished early with memory errors collected
                    // (hardening.md H27).
                    fault_detected(plat);
                }
                // An unfinished signature in the signer's own buffer.
                if self.secure_output() && sig.as_ptr() as usize == d.sig_addr {
                    let l = total.min(sig.len());
                    wipe(&mut sig[..l]);
                }
            }
            if whole
                && *black_box(&d.mode_w) == REDUNDANT_W
                && *black_box(&d.checked_w) != CHECKED_W
            {
                len = 0;
            }
        }
        self.clear(plat);
        len
    }

    /// Points a session that signs from a top cache at the caller's cache as
    /// given now (the C's `g_steps.top_cache = cache` between steps: the
    /// caller's memory may move). Ignored for a session without a cache, or
    /// a cache too short. The top layer's path is still checked against
    /// PK.root before release.
    pub fn set_top_cache(&mut self, top_cache: &'a [u8]) {
        if self.top_cache.is_some() && top_cache.len() >= self.p.top_cache_bytes() {
            self.top_cache = Some(top_cache);
        }
    }

    /// Ends an unfinished session (`slh_sign_abort`): zeroed, and a
    /// signature in the signer's own buffer wiped. Memory errors the session
    /// collected are counted (hardening.md H27).
    pub fn abort(&mut self, plat: &mut plat_ty!(), sig: &mut [u8]) {
        if config::MEMORY_CHECK && self.d.active && self.d.mem_err != 0 {
            fault_detected(plat);
        }
        if self.d.active && self.secure_output() && sig.as_ptr() as usize == self.d.sig_addr {
            let l = self.p.sig_bytes().min(sig.len());
            wipe(&mut sig[..l]);
        }
        self.top_cache = None;
        self.d.zero();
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
        }
    }

    /// The FORS tree the pass computes as its unit u (u < k).
    fn fors_tree_of(&self, u: usize) -> usize {
        if config::SHUFFLE_FORS {
            usize::from(self.d.fors_perm[u])
        } else {
            u
        }
    }

    /// Where unit u goes in the signature: a FORS tree at its tree's place,
    /// a layer at the bytes written so far.
    fn unit_place(&self, u: usize) -> usize {
        let p = self.p;
        if config::SHUFFLE_FORS && u < p.k() {
            return p.n() + self.fors_tree_of(u) * (p.a() as usize + 1) * p.n();
        }
        self.d.off
    }

    /// The pass's next unit into out (None: the unit buffer); its length,
    /// 0 if it failed (the pass's `why` says if not for a fault). Not
    /// inlined: each pass loads the parameters and its count itself, so one
    /// faulted load or register cannot steer both passes alike.
    #[inline(never)]
    fn unit<P: Platform + ?Sized>(&mut self, plat: &mut P, out: Option<&mut [u8]>) -> usize {
        let p = self.p;
        let b = self.b;
        let n = p.n();
        let u = usize::from(self.d.a.unit);
        if u >= p.k() + p.d() {
            return 0; // every unit done: none repeats
        }
        let l = unit_bytes(p, u);
        // The top layer reads the cache: checked first (a changed one is the
        // caller's, the unit refused before it is computed).
        if u + 1 == p.k() + p.d() && !self.cache_unchanged() {
            return 0;
        }
        let t = if u < p.k() { self.fors_tree_of(u) } else { 0 };
        let d = &mut self.d;
        let out = match out {
            Some(o) => o,
            #[cfg(slh_unit_check)]
            None => &mut d.unit_buf[..],
            #[cfg(not(slh_unit_check))]
            None => return 0,
        };
        let Some(out) = out.get_mut(..l) else {
            return 0; // no room for it
        };
        let ps = &mut d.a;
        ps.unit = u as u16 + 1;
        if u < p.k() {
            if config::SHUFFLE_FORS {
                // Each tree once per pass, and only the signature's.
                if t >= p.k() || (ps.fors_done >> t) & 1 != 0 {
                    fault_detected(plat);
                    return 0;
                }
                ps.fors_done |= 1 << t;
            }
            // Host tests: the pass's first FORS unit.
            #[cfg(slh_test_hooks)]
            crate::core::TEST_FORS_FIRST.store(u == 0, Ordering::Relaxed);
            if !fors_unit(p, b, &d.hc, ps, plat, t, out, u + 1 == p.k()) {
                return 0;
            }
            return l;
        }
        let j = u - p.k();
        let top = j + 1 == p.d();
        let Some((tree, leaf)) = pass_pos(p, ps, j) else {
            fault_detected(plat);
            return 0;
        };
        let Some((wots, auth)) = out.split_at_mut_checked(p.wots_sig_bytes()) else {
            return 0;
        };
        if let Err(e) = wots_sign(p, b, &d.hc, plat, j as u32, tree, leaf, &ps.node[..n], wots) {
            ps.why = if e == Error::Grinding {
                WHY_GRINDING
            } else {
                0
            };
            return 0;
        }
        // The top layer's path (from the cache, or rebuilt) goes through a
        // local buffer: it is released only if it leads to PK.root, so a
        // wrong cached node never leaves.
        let mut path = [0u8; MAX_TREE_H * MAX_N];
        let (to, cache) = if top {
            (&mut path[..], self.top_cache)
        } else {
            (&mut *auth, None)
        };
        let built = layer_root(
            p,
            b,
            &d.hc,
            plat,
            j,
            tree,
            leaf,
            Some(to),
            &mut ps.node[..n],
            None,
            cache,
            true,
        );
        let mut ok = built;
        if top {
            // Host tests (bit 2048): the top root computed wrong.
            if built && test_skip(plat, 2048) {
                ps.node[0] ^= 1;
            }
            ok = built && ps.node[..n] == d.pk_root[..n];
            if ok {
                for (a, x) in auth.iter_mut().zip(path.iter()) {
                    *a = *x;
                }
            } else if built {
                // A fault: the cache led to PK.root at begin and is unchanged
                // since (without a cache the tree is the key's), so only a
                // fault makes the root differ now. Counted, and reported as a
                // fault, not as a mismatch the caller could tell apart.
                fault_detected(plat);
            }
            wipe(&mut path);
        }
        if ok { l } else { 0 }
    }

    /// Part i of a pass's unit into the scratch; digits carry the pass's
    /// chain lengths from part 0 to its chains. The unit's last part moves
    /// the pass's count. Its length; None if it failed (the pass's `why`
    /// says if not for a fault). Not inlined, as unit().
    #[cfg(slh_parts)]
    #[inline(never)]
    fn part<P: Platform + ?Sized>(
        &mut self,
        second: bool,
        plat: &mut P,
        i: usize,
        digits: &mut [u8; MAX_WOTS_LEN],
    ) -> Option<usize> {
        let p = self.p;
        let b = self.b;
        let n = p.n();
        // The top layer's first part: its cache checked first.
        {
            #[cfg(slh_per_step)]
            let u = usize::from(if second { self.d.b.unit } else { self.d.a.unit });
            #[cfg(not(slh_per_step))]
            let u = usize::from(self.d.a.unit);
            if i == 0 && u + 1 == p.k() + p.d() && !self.cache_unchanged() {
                return None;
            }
        }
        let d = &mut self.d;
        #[cfg(slh_per_step)]
        let ps = if second { &mut d.b } else { &mut d.a };
        #[cfg(not(slh_per_step))]
        let ps = &mut d.a;
        let out = &mut d.scratch;
        let u = usize::from(ps.unit);
        if u >= p.k() + p.d() || i >= unit_parts(p, u) {
            return None;
        }
        if u < p.k() {
            let l = unit_bytes(p, u);
            // Host tests: the pass's first FORS unit.
            #[cfg(slh_test_hooks)]
            crate::core::TEST_FORS_FIRST.store(u == 0, Ordering::Relaxed);
            if !fors_unit(p, b, &d.hc, ps, plat, u, &mut out[..l], u + 1 == p.k()) {
                return None;
            }
            ps.unit = u as u16 + 1;
            return Some(l);
        }
        let j = u - p.k();
        let top = j + 1 == p.d();
        let Some((tree, leaf)) = pass_pos(p, ps, j) else {
            fault_detected(plat);
            return None;
        };
        if i == 0 {
            return match crate::core::wots_digits(
                p,
                b,
                &d.hc,
                j as u32,
                tree,
                leaf,
                &ps.node[..n],
                digits,
            ) {
                Ok(ctr) if p.wotsc() => {
                    out[..4].copy_from_slice(&ctr.to_be_bytes());
                    Some(4)
                }
                Ok(_) => Some(0),
                // The digits read a second way differ: a fault.
                Err(Error::Fault) => {
                    fault_detected(plat);
                    None
                }
                // WOTS+C: grinding gave up.
                Err(_) => {
                    ps.why = WHY_GRINDING;
                    None
                }
            };
        }
        if i <= p.wots_len() {
            crate::core::wots_chain(
                p,
                b,
                &d.hc,
                plat,
                j as u32,
                tree,
                leaf,
                i - 1,
                digits[i - 1],
                &mut out[..n],
            );
            return Some(n);
        }
        let l = p.h(j) as usize * n;
        let cache = if top { self.top_cache } else { None };
        if !layer_root(
            p,
            b,
            &d.hc,
            plat,
            j,
            tree,
            leaf,
            Some(&mut out[..l]),
            &mut ps.node[..n],
            None,
            cache,
            true,
        ) {
            wipe(&mut out[..l]);
            return None;
        }
        ps.unit = u as u16 + 1;
        // The top layer's path is released only if it leads to PK.root; a
        // mismatch is a fault (the cache was checked at begin), counted.
        if top && ps.node[..n] != d.pk_root[..n] {
            wipe(&mut out[..l]);
            fault_detected(plat);
            return None;
        }
        Some(l)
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
}

/// Bytes of unit u: FORS tree u (u < k), else layer u - k.
/// Host tests' faults on one derivation of R ([`r_search`]): the base not
/// derived (R the poison's), the message's absorption skipped in it, the
/// first acceptable candidate passed over. Empty in every other build: no
/// argument, no branch.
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
    fn of<P: Platform + ?Sized>(_plat: &mut P, _hooks: [(u32, u8); 3]) -> Self {
        #[cfg(slh_test_hooks)]
        {
            let mut bits = 0;
            for (skip, bit) in _hooks {
                if skip != 0 && test_skip(_plat, skip) {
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

/// The search for R (the C's `r_search`): the base from SK.prf, opt_rand
/// and the message, then the candidates in order until one's digest keeps
/// every layer's leaf (the pruned sets; the first candidate elsewhere).
/// That candidate's R into `r`, its digest into `digest`, its index
/// returned; `Grinding` if none is found. One routine for every place that
/// searches: begin, whose result the passes sign with, and the replays at
/// the switch to pass 2 and in the final check (`r_replay`). `poison`: what
/// the base starts as, another value in each derivation; `faults`: the host
/// tests' (nothing otherwise).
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
    poison: u8,
    faults: RFaults,
    r: &mut [u8],
    digest: &mut [u8; MAX_DIGEST],
) -> Result<u32, Error> {
    let m = p.digest_bytes();
    let mut r0 = if faults.has(RFaults::NO_BASE) {
        RBase::Plain([poison; MAX_N])
    } else {
        let base = msg.unless(faults.has(RFaults::NO_MSG));
        RBase::begin(p, b, hc, sk_prf, opt, base, poison)?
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
        if !cfg!(slh_pruning) || in_kept(p, &parse_positions(p, &digest[..])) {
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

fn unit_bytes(p: &Params, u: usize) -> usize {
    if u < p.k() {
        (p.a() as usize + 1) * p.n()
    } else {
        p.wots_sig_bytes() + p.h(u - p.k()) as usize * p.n()
    }
}

/// The platform's memory-error flags (`memory-check`), 0 without the
/// check.
/// 0 while signing is allowed, all ones once a limit is reached: the RAM
/// count against `FAULT_LIMIT` and (`store`, `fault-store`) the persistent
/// count against its limit, without a branch (hardening.md H3; the C's
/// `lockout_word`). Read at begin, at every step and in the final check's
/// verdict and token; what no check can see is a skipped count itself.
fn lockout_word<P: Platform + ?Sized>(plat: &mut P, store: bool) -> u32 {
    let f = i64::from(plat.state().faults);
    let mut w = ((i64::from(config::FAULT_LIMIT) - 1 - f) >> 63) as u32;
    if config::FAULT_STORE && store {
        let c = i64::from(plat.fault_persisted());
        w |= ((i64::from(config::FAULT_LIMIT_PERSISTENT) - 1 - c) >> 63) as u32;
    }
    w
}

/// The memory errors of the signature so far: the windows of its earlier
/// operations (`acc`, the session's) and the current one's.
fn memory_errors<P: Platform + ?Sized>(plat: &mut P, acc: u32) -> u32 {
    if config::MEMORY_CHECK {
        acc | plat.memory_errors()
    } else {
        0
    }
}

/// Layer j's tree and leaf, read from the pass's own digest each time, and
/// read a second way ([`crate::core::positions_diff`]); None: they differ,
/// a fault (the caller counts it).
fn pass_pos(p: &Params, ps: &Pass, j: usize) -> Option<(u64, u32)> {
    let pos: Positions = parse_positions(p, &ps.digest);
    (!config::DECODE_TWICE || crate::core::positions_diff(p, &ps.digest, &pos) == 0)
        .then_some((pos.tree[j], pos.leaf[j]))
}

/// FORS tree i: its secret leaf and auth path into out, its root kept in
/// the pass; the pass's last tree also hashes the roots into the FORS
/// public key.
#[allow(clippy::too_many_arguments)]
fn fors_unit<B: Backend + ?Sized, P: Platform + ?Sized>(
    p: &Params,
    b: &B,
    hc: &HashCtx,
    ps: &mut Pass,
    plat: &mut P,
    i: usize,
    out: &mut [u8],
    last: bool,
) -> bool {
    let n = p.n();
    let Some((t0, l0)) = pass_pos(p, ps, 0) else {
        fault_detected(plat);
        return false;
    };
    let mut root = [0u8; MAX_N];
    if !fors_sign_tree(p, b, hc, plat, t0, l0, i, &ps.digest, out, &mut root[..n]) {
        return false;
    }
    ps.roots[i] = root;
    if last {
        // The pass's last tree, whichever it is: every root is in.
        let ra = wots_adrs(b, types::FORS_ROOTS, 0, t0, l0);
        let mut pk = [0u8; MAX_N];
        fors_pk(p, b, hc, &ps.roots, &ra, &mut pk[..n]);
        ps.node[..n].copy_from_slice(&pk[..n]);
        // Host tests (repeat bit 2048): this hash wrong in every
        // computation (the verifier's too: core.rs verify_root); bit 4096:
        // its second hash wrong alike.
        #[cfg(slh_test_hooks)]
        let hooked = crate::core::test_repeat(2048);
        #[cfg(slh_test_hooks)]
        if hooked {
            ps.node[0] ^= 1;
        }
        // Hashed again (hardening.md H29): the FORS public key is the last
        // hash of a pass's FORS units, at a fixed point no order moves, and
        // the verifier makes it with the same code: the same skip in both
        // passes and in the verifier had the bottom WOTS key sign a wrong
        // FORS public key (gaps.md G4: three faults). A second hash into a
        // poisoned node, compared with the key where the layer reads it; a
        // difference refuses, counts and spoils the key.
        #[cfg(slh_tree_recheck)]
        {
            // Its address built word by word, not by wots_adrs.
            let mut ra2 = Adrs::of(b);
            ra2.set_tree(t0);
            ra2.set_type(types::FORS_ROOTS);
            ra2.set_word(1, l0);
            pk[..n].fill(0xE7);
            fors_pk(p, b, hc, &ps.roots, &ra2, &mut pk[..n]);
            #[cfg(slh_test_hooks)]
            if hooked && crate::core::test_repeat(4096) {
                pk[0] ^= 1;
            }
            let d = crate::core::node_diff(&pk[..n], &ps.node[..n]);
            ps.node[0] ^= d as u8; // by value too, past a skipped branch
            if d != 0 {
                fault_detected(plat);
                return false;
            }
        }
        wipe(&mut pk);
    }
    true
}

/// The FORS public key: T over a pass's k roots. Not inlined: its two
/// calls are two executions of one copy.
#[inline(never)]
fn fors_pk<B: Backend + ?Sized>(
    p: &Params,
    b: &B,
    hc: &HashCtx,
    roots: &[[u8; MAX_N]],
    ra: &Adrs,
    out: &mut [u8],
) {
    let n = p.n();
    let mut st = Stream::default();
    b.t_begin(&mut st, hc, ra);
    for r in roots.iter().take(p.k()) {
        b.t_absorb(&mut st, &r[..n]);
    }
    b.t_finish(&mut st, out);
}

/// Parts of unit u, each staged on its own: a FORS tree is one; a layer is
/// its WOTS+C counter (with the digits), its chains, then its auth path.
#[cfg(slh_parts)]
fn unit_parts(p: &Params, u: usize) -> usize {
    if u < p.k() { 1 } else { 2 + p.wots_len() }
}

/// One signature through the steps, all of FORS in the first
/// (`sign_steps`).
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
    let len = p.sig_bytes();
    let mode = steps | Steps::FORS_ONCE;
    if let Err(e) = s.begin_inner(plat, key, msg, opt_rand, top_cache, sig, mode) {
        if len != 0 && sig.len() >= len {
            wipe(&mut sig[..len]); // a one-call refusal leaves nothing
        }
        return Err(e);
    }
    while s.step_inner(plat, msg, sig)? == Step::More {}
    match s.finish_inner(plat, sig) {
        0 => Err(Error::Fault),
        l => Ok(l),
    }
}

/// `slh_sign`: one pass, all of FORS in the first step.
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
    sign_steps(
        p,
        b,
        plat,
        key,
        Msg::plain(msg),
        opt_rand,
        top_cache,
        sig,
        Steps::FORS_TREES,
    )
}

/// `slh_sign_checked`: the signature with the checks of mode; on failure
/// (but in `Fast` mode) sig is zeroed.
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
    // An invalid set has no defined signature size to wipe on failure.
    if !p.is_valid() {
        return Err(Error::InvalidParams);
    }
    if (mode == SignMode::Verified && !config::HAVE_VERIFY)
        || (mode == SignMode::Redundant && !config::HAVE_REDUNDANT)
    {
        return Err(Error::Unsupported);
    }
    let steps = if mode == SignMode::Redundant {
        Steps::REDUNDANT
    } else {
        Steps::FORS_TREES
    };
    #[allow(unused_mut)]
    let mut r = sign_steps(p, b, plat, key, msg, opt_rand, top_cache, sig, steps);
    #[cfg(slh_verify)]
    if let Ok(len) = r
        && mode == SignMode::Verified
    {
        let n = p.n();
        if !crate::core::verify_msg(p, b, &key.pk_seed[..n], &key.pk_root[..n], msg, &sig[..len]) {
            r = Err(Error::Fault);
        }
    }
    if r.is_err() && mode != SignMode::Fast {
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

/// Key generation in steps (`slh_keygen_session`): `begin` derives the key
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

    /// Derives the key but PK.root (`slh_keygen_begin`). `seed` is SK.seed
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
            if !prune_up(p, self.b, &d.hc, top, 0, &mut root[..n], None) {
                d.zero();
                return Err(Error::Fault);
            }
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

#[cfg(test)]
mod tests {
    use super::*;

    /// The release token cannot cancel to CHECKED_W through a failed check
    /// (hardening.md H19): for every difference D within the bits OK_WORD
    /// leaves clear (where OK_WORD + D carries nowhere, the case that
    /// cancelled the XORed token) and every late memory-error value below
    /// 2^16, read into the error word and again into the token.
    #[test]
    fn token_never_cancels() {
        assert_eq!(token_word(OK_WORD, 7, 7, 0), CHECKED_W);
        let free = !OK_WORD;
        let mut d = free;
        while d != 0 {
            assert_ne!(
                token_word(OK_WORD.wrapping_add(d), d, 0, 0),
                CHECKED_W,
                "D {d:#x}"
            );
            d = (d - 1) & free;
        }
        for m in 1..1u32 << 16 {
            assert_ne!(
                token_word(OK_WORD.wrapping_add(m), 0, 0, m),
                CHECKED_W,
                "m {m:#x}"
            );
        }
    }
}
