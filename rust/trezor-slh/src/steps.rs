//! Signing in steps (`slh_steps.c`), the one signing engine: R and the
//! digest, then FORS (a tree per step, or all at once), then a layer per
//! step; the redundant computation and its hardening; key generation in
//! steps.
//!
//! The caller's memory (the message, the signature buffer) is passed to
//! every step, as a secure-world entry point receives it: a message
//! changed between the passes, or a different buffer, is what the C's
//! pointers into caller memory allow too.

// Items some configurations leave unused (the default one uses them all).
#![cfg_attr(
    not(all(slh_unit_check, slh_harden_infect, slh_shuffle_fors)),
    allow(dead_code, unused_imports, unused_variables, unused_mut)
)]

use core::hint::black_box;
use core::ops::BitOr;

#[cfg(slh_unit_check)]
use crate::UNIT_MAX;
use crate::adrs::{Adrs, types};
use crate::config;
use crate::core::{
    Positions, R_MAX_TRIES, fors_sign_tree, in_kept, jitter, key_ctx, keygen_key, layer_root,
    parse_positions, prune_up, tree_node, wots_adrs, wots_leaf, wots_sign,
};
use crate::hash::sha256::{Sha256, hmac_sha256};
use crate::hash::{Backend, HashCtx, Stream};
use crate::msg::{RBase, h_msg};
use crate::params::Params;
use crate::platform::{Platform, fault_detected, shuffle, test_order, test_skip};
use crate::util::wipe;
use crate::{Error, Key, MAX_D, MAX_DIGEST, MAX_K, MAX_N, MAX_TREE_H};
#[cfg(slh_parts)]
use crate::{MAX_WOTS_LEN, PART_MAX};

// The session's mode and release token as words: a flipped bit makes none
// of them.
const REDUNDANT_W: u32 = 0xA53C_5AC3;
const SINGLE_W: u32 = 0x3CA5_C35A;
const CHECKED_W: u32 = 0xC35A_A53C;
/// The verdict on two digests when they agree.
const OK_WORD: u32 = 0x5AC3_A53C;
/// What the second computation finds where a skipped first one would leave
/// its bytes: never a computation's output.
const POISON: u8 = 0x5C;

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
    /// Two passes compared, then verified (with `verify`): the mode to ship.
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

/// OK_WORD read from memory (.rodata) where it is used: a second check
/// must not share the first one's register, or one skipped load of the
/// literal leaves both comparing the verdict with itself (the C's
/// `static const volatile`). `black_box(OK_WORD)` is not enough: its input is
/// that same register.
#[inline(always)]
fn ok_word() -> u32 {
    *black_box(&OK_WORD)
}

/// The verdict on two digests as a word: OK_WORD only if they agree. A
/// difference turns it into another value arithmetically, not by a branch.
fn agree_word(x: &[u8; 32], y: &[u8; 32]) -> u32 {
    let mut d = 0u32;
    let mut i = 0usize;
    while black_box(i) < 32 {
        d |= u32::from(x[i] ^ y[i]);
        i += 1;
    }
    d |= (black_box(i) ^ 32) as u32; // the loop ran to its end
    OK_WORD.wrapping_add(d.wrapping_mul(0x0100_0193))
}

/// SHA-256 of a part's unit, index and bytes.
fn unit_digest(u: u16, i: u16, out: &[u8]) -> [u8; 32] {
    let mut c = Sha256::new();
    let ub = [(u >> 8) as u8, u as u8, (i >> 8) as u8, i as u8];
    c.update(&ub);
    c.update(out);
    let mut d = [0u8; 32];
    c.finalize_into(&mut d);
    d
}

/// Randomized infective computation (Gierlichs, Schmidt, Tunstall 2012):
/// buf ^= K(x) ^ K(y), K keyed with SK.seed and the signature's nonce.
fn infect(hc: &HashCtx, nonce: &[u8; 32], x: &[u8; 32], y: &[u8; 32], buf: &mut [u8]) {
    let key = &hc.sk_seed()[..hc.n()];
    for (blk, chunk) in buf.chunks_mut(32).enumerate() {
        let mut input = [0u8; 68];
        input[..32].copy_from_slice(nonce);
        input[64..].copy_from_slice(&(blk as u32).to_be_bytes());
        input[32..64].copy_from_slice(x);
        let mut kx = [0u8; 32];
        hmac_sha256(key, &[&input], &mut kx);
        input[32..64].copy_from_slice(y);
        let mut ky = [0u8; 32];
        hmac_sha256(key, &[&input], &mut ky);
        for (j, b) in chunk.iter_mut().enumerate() {
            *b ^= kx[j] ^ ky[j];
        }
        wipe(&mut kx);
        wipe(&mut ky);
    }
}

// ---------------------------------------------------------------------------
// The session
// ---------------------------------------------------------------------------

/// What one pass of a signature carries from step to step.
#[derive(Clone, PartialEq, Eq)]
struct Pass {
    digest: [u8; MAX_DIGEST], // the positions are read from it
    node: [u8; MAX_N],        // the root the next layer signs
    roots: [[u8; MAX_N]; MAX_K],
    // The pass's next unit (FORS tree u < k, else layer u - k): the pass's
    // own count says what it computes, not the session's step.
    unit: u16,
    // The FORS trees this pass computed (bit t: tree t).
    fors_done: u32,
    // Why its last unit failed, for the caller.
    why: Error,
}

impl Pass {
    const fn new() -> Self {
        Pass {
            digest: [0; MAX_DIGEST],
            node: [0; MAX_N],
            roots: [[0; MAX_N]; MAX_K],
            unit: 0,
            fors_done: 0,
            why: Error::Fault,
        }
    }

    fn wipe(&mut self) {
        wipe(&mut self.digest);
        wipe(&mut self.node);
        for r in self.roots.iter_mut() {
            wipe(r);
        }
        self.unit = 0;
        self.fors_done = 0;
    }
}

/// What both passes read: the set, the backend, the key's hash context.
struct Common<'a, B: Backend + ?Sized> {
    p: &'a Params,
    b: &'a B,
    hc: HashCtx,
    top_cache: Option<&'a [u8]>,
    // The top layer's root must equal it before its auth path is released.
    pk_root: [u8; MAX_N],
    fors_perm: [u8; MAX_K], // the pass's order of the FORS trees
}

/// A signature in steps (`slh_sign_session`), so a UI can show progress
/// between them. Holds the secret hash context: keep it in the signer's
/// world. One session per signature.
pub struct SignSession<'a, B: Backend + ?Sized> {
    c: Common<'a, B>,
    a: Pass, // the pass (the first of two per unit, per step)
    #[cfg(slh_per_step)]
    b: Pass, // the second, apart from the first
    #[cfg(slh_parts)]
    scratch: [u8; PART_MAX], // a part, until compared or hashed
    off: usize, // bytes of sig written
    step: u16,
    steps: u16,
    fors_steps: u16, // steps FORS takes: k, or 1
    pass_steps: u16, // steps of one signature: fors_steps + d
    redundant: bool,
    // The same as words: a flipped bool or step count cannot turn the checks
    // off or skip the final comparison.
    mode_w: u32,
    checked_w: u32,
    p_inv: usize,
    // The whole-signature redundant mode writes to one buffer, the
    // signer's own: its address.
    sig_addr: usize,
    sig_inv: usize,
    nonce: [u8; 32],   // per signature, in every infection
    first: [u8; 32],   // SHA-256 of the first pass's signature
    msg_sha: [u8; 32], // SHA-256 of the message, to tell it changed
    #[cfg(slh_pass1_hash)]
    run: Sha256, // the first pass: R and its parts so far
    #[cfg(slh_unit_check)]
    unit_sha: [[u8; 32]; MAX_K + MAX_D], // the first pass, per unit
    #[cfg(slh_unit_check)]
    unit_buf: [u8; UNIT_MAX], // a unit, until compared
    r: [u8; MAX_N],    // R, kept
    done: u32,
    total: u32,
    active: bool,
}

/// Hash units of one WOTS leaf (secrets, chains, T) and of a tree.
fn wots_leaf_units(p: &Params) -> u32 {
    u32::from(p.wots.len) * u32::from(p.wots.w) + 1
}

fn tree_units(live: u32, height: u32, leaf: u32) -> u32 {
    let leaves = 1u32 << live;
    leaves * leaf + (leaves - 1) + 2 * (height - live)
}

#[cfg(not(slh_dyn))]
impl<'a, B: Backend + ?Sized> SignSession<'a, B> {
    /// An inactive session for `params` on `backend`; [`Self::begin`]
    /// starts a signature.
    pub fn new(params: &'a Params, backend: &'a B) -> Self {
        Self::inactive(params, backend)
    }
}

#[cfg(slh_dyn)]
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
            c: Common {
                p: params,
                b: backend,
                hc: HashCtx::empty(),
                top_cache: None,
                pk_root: [0; MAX_N],
                fors_perm: [0; MAX_K],
            },
            a: Pass::new(),
            #[cfg(slh_per_step)]
            b: Pass::new(),
            #[cfg(slh_parts)]
            scratch: [0; PART_MAX],
            off: 0,
            step: 0,
            steps: 0,
            fors_steps: 0,
            pass_steps: 0,
            redundant: false,
            mode_w: 0,
            checked_w: 0,
            p_inv: 0,
            sig_addr: 0,
            sig_inv: 0,
            nonce: [0; 32],
            first: [0; 32],
            msg_sha: [0; 32],
            #[cfg(slh_pass1_hash)]
            run: Sha256::new(),
            #[cfg(slh_unit_check)]
            unit_sha: [[0; 32]; MAX_K + MAX_D],
            #[cfg(slh_unit_check)]
            unit_buf: [0; UNIT_MAX],
            r: [0; MAX_N],
            done: 0,
            total: 0,
            active: false,
        }
    }

    /// Progress: done of total, in hash units (a WOTS leaf counts its chain
    /// steps, a FORS leaf 2, a tree node 1), or in steps with `small`.
    pub fn progress(&self) -> (u32, u32) {
        (self.done, self.total)
    }

    /// Whether a signature is under way.
    pub fn is_active(&self) -> bool {
        self.active
    }

    /// The steps the signature takes.
    pub fn steps(&self) -> u16 {
        self.steps
    }

    /// Zeroes the session (`memzero(s, sizeof *s)`).
    fn clear(&mut self) {
        self.c.hc.wipe();
        self.c.top_cache = None;
        wipe(&mut self.c.pk_root);
        wipe(&mut self.c.fors_perm);
        self.a.wipe();
        #[cfg(slh_per_step)]
        self.b.wipe();
        #[cfg(slh_parts)]
        wipe(&mut self.scratch);
        #[cfg(slh_pass1_hash)]
        self.run.wipe();
        #[cfg(slh_unit_check)]
        {
            for u in self.unit_sha.iter_mut() {
                wipe(u);
            }
            wipe(&mut self.unit_buf);
        }
        wipe(&mut self.nonce);
        wipe(&mut self.first);
        wipe(&mut self.msg_sha);
        wipe(&mut self.r);
        self.off = 0;
        self.step = 0;
        self.steps = 0;
        self.fors_steps = 0;
        self.pass_steps = 0;
        self.redundant = false;
        self.mode_w = 0;
        self.checked_w = 0;
        self.p_inv = 0;
        self.sig_addr = 0;
        self.sig_inv = 0;
        self.done = 0;
        self.total = 0;
        self.active = false;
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
        let r = self.begin_inner(plat, key, msg, opt_rand, top_cache, sig, steps);
        if r.is_err() {
            self.clear();
        }
        r
    }

    #[allow(clippy::too_many_arguments)]
    fn begin_inner<P: Platform + ?Sized>(
        &mut self,
        plat: &mut P,
        key: &Key,
        msg: &[u8],
        opt_rand: Option<&[u8]>,
        top_cache: Option<&'a [u8]>,
        sig: &mut [u8],
        steps: Steps,
    ) -> Result<(), Error> {
        self.clear();
        if config::COUNT_REFUSALS {
            // A refusal whose count a fault skipped.
            plat.state().counted = 0;
            if plat.state().pending != 0 {
                fault_detected(plat);
            }
            plat.state().counted = 0;
        }
        let p = self.c.p;
        if !p.is_valid() {
            return Err(Error::InvalidParams);
        }
        if config::HARDEN_LOCKOUT && plat.state().faults >= config::FAULT_LIMIT {
            return Err(Error::Locked); // too many detected
        }
        if config::FAULT_STORE && plat.fault_persisted() >= config::FAULT_LIMIT_PERSISTENT {
            return Err(Error::Locked); // since the last wipe (or unreadable)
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
        self.c.hc = key_ctx(p, self.c.b, key)?;
        // R, the digest and the positions; pruned sets grind R until every
        // leaf is kept.
        let opt = opt_rand.unwrap_or(&key.pk_seed[..n]);
        let sk_prf = &key.sk_prf[..p.sk_bytes()];
        let mut r0 = RBase::begin(p, self.c.b, &self.c.hc, sk_prf, opt, msg)?;
        let m = p.digest_bytes();
        let mut found = false;
        // Grinding only for pruned sets (where built): one candidate else.
        let tries = if cfg!(slh_pruning) { R_MAX_TRIES } else { 1 };
        for c in 0..tries {
            let mut rc = [0u8; MAX_N];
            r0.candidate(p, c, &mut rc[..n]);
            h_msg(
                p,
                self.c.b,
                &self.c.hc,
                &rc[..n],
                &key.pk_root[..n],
                msg,
                &mut self.a.digest[..m],
            )?;
            if !cfg!(slh_pruning) || in_kept(p, &parse_positions(p, &self.a.digest[..m])) {
                sig[..n].copy_from_slice(&rc[..n]);
                self.r = rc;
                found = true;
                break;
            }
        }
        r0.wipe();
        if !found {
            return Err(Error::Grinding);
        }
        self.c.top_cache = top_cache;
        self.c.pk_root[..n].copy_from_slice(&key.pk_root[..n]);
        if config::COUNT_REFUSALS && top_cache.is_some() {
            // The top cache leads to PK.root before anything is signed: a
            // wrong one is refused here, uncounted, and a mismatch later
            // counts.
            let mut root = [0u8; MAX_N];
            let c = &self.c;
            let good = layer_root(
                p,
                c.b,
                &c.hc,
                plat,
                p.d() - 1,
                0,
                0,
                None,
                &mut root[..n],
                None,
                top_cache,
                false,
            ) && root[..n] == c.pk_root[..n];
            wipe(&mut root);
            if !good {
                wipe(&mut sig[..n]); // R: nothing of a refused signature
                return Err(Error::RootMismatch);
            }
        }
        self.off = n;
        self.fors_steps = if steps.0 & Steps::FORS_ONCE.0 != 0 {
            1
        } else {
            u16::from(p.k)
        };
        self.pass_steps = self.fors_steps + u16::from(p.d);
        self.steps = self.pass_steps;
        if redundant {
            self.redundant = true;
            #[cfg(slh_per_step)]
            {
                // The second pass's digest and positions, derived again from
                // R: both must agree now, and each pass then keeps its own.
                let before = Sha256::digest(msg);
                let again = self.redigest_b(msg);
                let differ = !again || self.a != self.b;
                let after = Sha256::digest(msg);
                if differ {
                    // A message the caller changed meanwhile is not a fault.
                    if before == after {
                        fault_detected(plat);
                    }
                    return Err(Error::Fault);
                }
            }
            #[cfg(slh_whole)]
            {
                self.steps = 2 * self.pass_steps;
                if !config::COUNT_REFUSALS {
                    self.msg_sha = Sha256::digest(msg); // to tell a changed message
                }
                #[cfg(slh_pass1_hash)]
                {
                    // The first pass writes nothing: the buffer is poisoned
                    // once, now.
                    sig[n..len].fill(POISON);
                    self.run = Sha256::new();
                    self.run.update(&sig[..n]);
                }
            }
        }
        if config::HAVE_REDUNDANT && config::HARDEN_INFECT && self.redundant {
            for c in self.nonce.chunks_mut(4) {
                c.copy_from_slice(&plat.rand32().to_le_bytes());
            }
        }
        if config::SHUFFLE_FORS {
            let k = p.k();
            if !shuffle(plat, &mut self.c.fors_perm[..k]) {
                fault_detected(plat);
                return Err(Error::Fault);
            }
            test_order(plat, 1, &mut self.c.fors_perm[..k]);
        }
        self.mode_w = if self.redundant {
            REDUNDANT_W
        } else {
            SINGLE_W
        };
        self.p_inv = !(p as *const Params as usize);
        self.sig_addr = sig.as_ptr() as usize;
        self.sig_inv = !self.sig_addr;
        self.total = (0..self.steps).map(|i| self.step_units(i)).sum();
        self.active = true;
        Ok(())
    }

    /// The second pass's digest, derived again from R (per step).
    #[cfg(slh_per_step)]
    fn redigest_b(&mut self, msg: &[u8]) -> bool {
        let p = self.c.p;
        let m = p.digest_bytes();
        let n = p.n();
        let c = &self.c;
        if h_msg(
            p,
            c.b,
            &c.hc,
            &self.r[..n],
            &c.pk_root[..n],
            msg,
            &mut self.b.digest[..m],
        )
        .is_err()
        {
            return false;
        }
        in_kept(p, &parse_positions(p, &self.b.digest[..m]))
    }

    /// The pass's digest and positions derived again from R, for the second
    /// pass of the whole-signature modes.
    #[cfg(slh_whole)]
    fn redigest_a(&mut self, r: &[u8; MAX_N], msg: &[u8]) -> bool {
        let p = self.c.p;
        let (n, m) = (p.n(), p.digest_bytes());
        let c = &self.c;
        if h_msg(
            p,
            c.b,
            &c.hc,
            &r[..n],
            &c.pk_root[..n],
            msg,
            &mut self.a.digest[..m],
        )
        .is_err()
        {
            return false;
        }
        in_kept(p, &parse_positions(p, &self.a.digest[..m]))
    }

    fn step_units(&self, step: u16) -> u32 {
        if !config::PROGRESS_BY_WORK {
            return 1;
        }
        let step = if self.redundant {
            step % self.pass_steps
        } else {
            step
        };
        let p = self.c.p;
        let a = p.a();
        let tree = tree_units(a, a, 2);
        let k = u32::from(p.k);
        if step < self.fors_steps {
            if self.fors_steps == 1 {
                return k * tree + k;
            }
            return if u32::from(step) + 1 == k {
                tree + k
            } else {
                tree
            };
        }
        let j = usize::from(step - self.fors_steps);
        let cached = j + 1 == p.d() && self.c.top_cache.is_some();
        let sign = u32::from(p.wots.len) * (u32::from(p.wots.w) - 1) / 2;
        let leaf = if cached { 0 } else { wots_leaf_units(p) };
        sign + tree_units(u32::from(p.live(j)), p.h(j), leaf)
    }

    /// Whether the session writes to the signer's own buffer (the
    /// whole-signature redundant mode without unit checks).
    fn secure_output(&self) -> bool {
        config::HAVE_REDUNDANT
            && !config::REDUNDANT_PER_STEP
            && !config::WHOLE_UNIT_CHECK
            && self.mode_w == REDUNDANT_W
    }

    /// The session's mode and parameter pointer as begin set them, and in
    /// the secure-output mode the signer's buffer.
    fn session_intact(&self, sig: &[u8]) -> bool {
        let mode = match self.mode_w {
            REDUNDANT_W => self.redundant,
            SINGLE_W => !self.redundant,
            _ => false,
        };
        let addr = sig.as_ptr() as usize;
        mode && (self.c.p as *const Params as usize ^ self.p_inv) == usize::MAX
            && (self.sig_addr ^ self.sig_inv) == usize::MAX
            && (!self.secure_output() || addr == self.sig_addr)
    }

    /// Whether the session is single-pass, read again from memory: only
    /// this lets run_unit take its unchecked path. The fields go through
    /// black_box by reference: by value, after run_unit's dispatch compared
    /// mode_w, the optimizer passes in the constant it knows mode_w holds
    /// and the re-check compares that constant with itself.
    #[cfg(slh_unit_check)]
    fn single_confirmed(&self) -> bool {
        let single = black_box(SINGLE_W);
        *black_box(&self.mode_w) == single && !*black_box(&self.redundant)
    }

    /// Whether the caller's message is still the one begin hashed.
    #[cfg(slh_whole)]
    fn msg_unchanged(&self, msg: &[u8]) -> bool {
        let mut d = Sha256::digest(msg);
        let same = d == self.msg_sha;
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
        self.step_inner(plat, msg, sig)
    }

    fn step_inner<P: Platform + ?Sized>(
        &mut self,
        plat: &mut P,
        msg: &[u8],
        sig: &mut [u8],
    ) -> Result<Step, Error> {
        if !self.active {
            return Err(Error::Inactive);
        }
        if sig.len() < self.c.p.sig_bytes() {
            // A caller's buffer too small: refused (counted as any refusal
            // with `count-refusals`).
            if config::COUNT_REFUSALS {
                fault_detected(plat);
            }
            self.clear();
            return Err(Error::BufferTooSmall);
        }
        if !self.session_intact(sig) {
            fault_detected(plat);
            if (self.c.p as *const Params as usize ^ self.p_inv) == usize::MAX {
                let len = self.c.p.sig_bytes();
                wipe(&mut sig[..len]);
            }
            self.clear();
            return Err(Error::Fault);
        }
        let p = self.c.p;
        let len = p.sig_bytes();
        if config::COUNT_REFUSALS {
            plat.state().counted = 0;
            plat.state().pending = crate::platform::PENDING_W; // cleared by a completed step
        }
        let mut step = self.step;
        if config::HAVE_REDUNDANT && !config::REDUNDANT_PER_STEP && self.mode_w == REDUNDANT_W {
            step %= self.pass_steps; // the second pass repeats the first
        }
        // The step says how many units; each pass's count says which.
        let mut ok = true;
        if step < self.fors_steps && self.fors_steps == 1 {
            for _ in 0..p.k {
                ok = ok && self.run_unit(plat, msg, sig);
            }
        } else {
            ok = self.run_unit(plat, msg, sig);
        }
        if !ok {
            return Err(self.refuse(plat, sig, len));
        }
        self.done += self.step_units(self.step);
        self.step += 1;
        #[cfg(slh_whole)]
        {
            if self.mode_w == REDUNDANT_W
                && self.step == self.steps
                && !self.final_check(plat, msg, sig)
            {
                return Err(self.refuse(plat, sig, len));
            }
            if self.mode_w == REDUNDANT_W && self.step == self.pass_steps {
                // First pass done: keep its digest, sign again into the
                // same buffer, from the digest and positions derived again.
                let first_done = self.units_done();
                let n = p.n();
                let mut r = [0u8; MAX_N];
                if config::WHOLE_UNIT_CHECK {
                    r = self.r; // the first pass left only its unit digests
                } else {
                    #[cfg(slh_pass1_hash)]
                    self.run.finalize_into(&mut self.first);
                    if !config::WHOLE_PASS1_HASH {
                        self.first = Sha256::digest(&sig[..self.off]);
                        if config::HARDEN_POISON {
                            // A unit the second pass skips leaves poison.
                            sig[n..self.off].fill(POISON);
                        }
                    }
                    r[..n].copy_from_slice(&sig[..n]);
                }
                // A random pause: the second pass starts at no fixed offset.
                jitter(p_b(&self.c), &self.c.hc, plat, config::JITTER_PASS_BITS);
                // Nothing of the first pass carries over.
                for x in self.a.roots.iter_mut() {
                    wipe(x);
                }
                wipe(&mut self.a.node);
                self.a.unit = 0;
                self.a.fors_done = 0;
                let mut drawn = true;
                if config::SHUFFLE_FORS {
                    let k = p.k();
                    drawn = shuffle(plat, &mut self.c.fors_perm[..k]); // its own order
                    test_order(plat, 1, &mut self.c.fors_perm[..k]);
                }
                let again = drawn && first_done && self.redigest_a(&r, msg);
                wipe(&mut r);
                if !again {
                    if config::COUNT_REFUSALS || self.msg_unchanged(msg) {
                        fault_detected(plat);
                    }
                    wipe(&mut sig[..len]);
                    self.clear();
                    return Err(Error::Fault);
                }
                self.off = n;
            }
        }
        if config::COUNT_REFUSALS {
            plat.state().pending = 0; // the step completed
        }
        Ok(if self.step < self.steps {
            Step::More
        } else {
            Step::Done
        })
    }

    /// A refusal of a started session: counted (`count-refusals`), sig and
    /// the session zeroed; the reason.
    fn refuse<P: Platform + ?Sized>(&mut self, plat: &mut P, sig: &mut [u8], len: usize) -> Error {
        if config::COUNT_REFUSALS {
            fault_detected(plat);
        }
        #[allow(unused_mut)]
        let mut why = self.a.why;
        #[cfg(slh_per_step)]
        if why == Error::Fault {
            why = self.b.why;
        }
        wipe(&mut sig[..len]);
        self.clear();
        why
    }

    fn units_done(&self) -> bool {
        usize::from(self.a.unit) == self.c.p.k() + self.c.p.d()
    }

    /// The next unit into sig, within the signature's size.
    fn run_unit<P: Platform + ?Sized>(&mut self, plat: &mut P, msg: &[u8], sig: &mut [u8]) -> bool {
        let p = self.c.p;
        let total = p.sig_bytes();
        if self.off > total {
            return false;
        }
        #[cfg(slh_per_step)]
        if self.mode_w == REDUNDANT_W {
            let u = usize::from(self.a.unit);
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
        if self.mode_w == REDUNDANT_W && self.step < self.pass_steps {
            return self.run_unit_hashed(plat, total - self.off);
        }
        #[cfg(slh_unit_check)]
        {
            // Anything but a confirmed single-pass session goes the checked
            // way, a faulted load or compare of the mode included.
            if self.mode_w != SINGLE_W {
                return self.run_unit_checked(plat, msg, sig, total - self.off);
            }
            if config::REQUIRE_REDUNDANT || !self.single_confirmed() {
                fault_detected(plat);
                return false;
            }
        }
        let _ = msg;
        if cfg!(slh_whole) && self.redundant && self.step >= self.pass_steps && test_skip(plat, 1) {
            // Host tests: the second pass's unit skipped, its count moved.
            self.off += unit_bytes(p, usize::from(self.a.unit));
            self.a.unit += 1;
            return true;
        }
        if self.redundant {
            jitter(p_b(&self.c), &self.c.hc, plat, config::JITTER_UNIT_BITS);
        }
        // A shuffled FORS tree goes to its place: the room counted from it.
        let place = unit_place(&self.c, self.off, usize::from(self.a.unit));
        if place > total {
            fault_detected(plat);
            return false;
        }
        match unit(&self.c, &mut self.a, plat, &mut sig[place..total]) {
            Ok(l) => {
                self.off += l;
                true
            }
            Err(_) => false,
        }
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
        let total = self.c.p.sig_bytes();
        if self.off > total {
            return false;
        }
        let room = total - self.off;
        let (ua, ub) = (self.a.unit, self.b.unit);
        let hc = &self.c.hc;
        if i == 0 {
            jitter(p_b(&self.c), hc, plat, config::JITTER_UNIT_BITS);
        }
        let ra = part(&self.c, &mut self.a, plat, i, da, &mut self.scratch);
        let mut ok = ra.is_ok();
        let la = ra.unwrap_or(0).min(PART_MAX);
        let h0 = unit_digest(ua, i as u16, &self.scratch[..la]);
        #[cfg(slh_test_hooks)]
        let test_a = self.scratch;
        if config::HARDEN_POISON {
            // A skipped second computation leaves poison.
            self.scratch.fill(POISON);
        }
        let lb;
        if !test_skip(plat, 1) {
            if i == 0 {
                jitter(p_b(&self.c), &self.c.hc, plat, config::JITTER_UNIT_BITS);
            }
            let rb = part(&self.c, &mut self.b, plat, i, db, &mut self.scratch);
            ok = rb.is_ok() && ok;
            lb = rb.unwrap_or(0);
        } else {
            if last {
                self.b.unit += 1; // the attacker's best case: the count moves
            }
            lb = la;
        }
        let lbc = lb.min(PART_MAX);
        let h1 = unit_digest(ub, i as u16, &self.scratch[..lbc]);
        #[cfg(slh_test_hooks)]
        if h0 != h1 {
            let off = self.off;
            let h = &mut plat.state().hooks;
            if h.nparts < h.parts.len() {
                let t = &mut h.parts[h.nparts];
                t.off = off;
                t.len = lbc;
                t.a = test_a;
                t.b = self.scratch;
                h.nparts += 1;
            }
        }
        let mut w = agree_word(&h0, &h1);
        if config::HARDEN_COUNTS {
            // Both passes on the same part, of one length; each count moved
            // by one with the unit's last part, else not at all.
            let s = u16::from(last);
            w = w
                .wrapping_add((la ^ lb) as u32)
                .wrapping_add(u32::from(ua ^ ub))
                .wrapping_add(u32::from(self.a.unit ^ ua.wrapping_add(s)))
                .wrapping_add(u32::from(self.b.unit ^ ub.wrapping_add(s)));
        }
        if config::HARDEN_INFECT {
            infect(&self.c.hc, &self.nonce, &h0, &h1, &mut self.scratch[..lbc]);
        }
        if test_skip(plat, 2) {
            w = OK_WORD;
        }
        let w2 = black_box(w); // checked again, from memory
        ok = ok && w == OK_WORD && lb <= room && lb <= PART_MAX;
        if ok && w2 == ok_word() {
            let dst = &mut sig[self.off..self.off + lb];
            dst.copy_from_slice(&self.scratch[..lb]);
            if config::HARDEN_COPY {
                // The bytes released are the ones compared.
                let h2 = unit_digest(ub, i as u16, dst);
                if agree_word(&h2, &h0) != ok_word() && !test_skip(plat, 2) {
                    wipe(dst);
                    ok = false;
                }
            }
            if ok {
                self.off += lb;
            }
        } else {
            ok = false;
        }
        if !ok && w != OK_WORD {
            fault_detected(plat);
        }
        wipe(&mut self.scratch);
        ok
    }

    /// Pass-1 hash: the next unit of the first pass, part by part through
    /// the scratch into the running digest; nothing written to sig.
    #[cfg(slh_pass1_hash)]
    fn run_unit_hashed<P: Platform + ?Sized>(&mut self, plat: &mut P, room: usize) -> bool {
        let p = self.c.p;
        let u = usize::from(self.a.unit);
        if u >= p.k() + p.d() {
            return false;
        }
        let parts = unit_parts(p, u);
        let mut digits = [0u8; MAX_WOTS_LEN];
        let mut total = 0;
        let mut ok = true;
        jitter(p_b(&self.c), &self.c.hc, plat, config::JITTER_UNIT_BITS);
        for i in 0..parts {
            if !ok {
                break;
            }
            let r = part(
                &self.c,
                &mut self.a,
                plat,
                i,
                &mut digits,
                &mut self.scratch,
            );
            ok = r.is_ok();
            let l = r.unwrap_or(0);
            total += l;
            ok = ok && l <= PART_MAX && total <= room;
            if ok {
                self.run.update(&self.scratch[..l]);
            }
        }
        wipe(&mut self.scratch);
        wipe(&mut digits);
        if ok {
            self.off += total;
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
        msg: &[u8],
        sig: &mut [u8],
        room: usize,
    ) -> bool {
        let p = self.c.p;
        let second = self.step >= self.pass_steps;
        let u = usize::from(self.a.unit);
        if u >= p.k() + p.d() {
            return false; // every unit done: none repeats
        }
        // The unit's identity, the same in both passes whatever their order.
        let id = if u < p.k() {
            fors_tree_of(&self.c, u)
        } else {
            u
        };
        let place = unit_place(&self.c, self.off, u);
        let total = p.sig_bytes();
        if (u < p.k() && id >= p.k()) || place > total {
            fault_detected(plat);
            return false;
        }
        let faults = plat.state().faults; // one fault, counted once
        jitter(p_b(&self.c), &self.c.hc, plat, config::JITTER_UNIT_BITS);
        let (mut ok, l);
        if second && test_skip(plat, 1) {
            // Host tests: the second pass's unit skipped, its count moved.
            l = unit_bytes(p, u);
            self.a.unit += 1;
            self.unit_buf.fill(POISON);
            ok = true;
        } else {
            let r = unit(&self.c, &mut self.a, plat, &mut self.unit_buf);
            ok = r.is_ok();
            l = r.unwrap_or(0);
        }
        ok = ok && l <= room && l <= UNIT_MAX && l <= total - place;
        let lc = l.min(UNIT_MAX);
        if !second {
            if ok {
                self.unit_sha[id] = unit_digest(id as u16, 0, &self.unit_buf[..lc]);
                self.off += l;
            }
            wipe(&mut self.unit_buf);
            return ok;
        }
        let mut h = unit_digest(id as u16, 0, &self.unit_buf[..lc]);
        let mut w = agree_word(&h, &self.unit_sha[id]);
        if config::HARDEN_COUNTS {
            // The pass moved by exactly one unit, of the unit's length.
            w = w
                .wrapping_add(u32::from(self.a.unit ^ (u as u16 + 1)))
                .wrapping_add((l ^ unit_bytes(p, u)) as u32);
        }
        if config::HARDEN_INFECT {
            infect(
                &self.c.hc,
                &self.nonce,
                &self.unit_sha[id],
                &h,
                &mut self.unit_buf[..lc],
            );
        }
        if test_skip(plat, 2) {
            w = OK_WORD;
        }
        // The second verdict and the copy check compare with OK_WORD read
        // from memory, not as a literal the optimizer would share with the
        // first check.
        let ok_word = ok_word();
        let w2 = black_box(w);
        let mut copy_bad = false;
        ok = ok && w == OK_WORD;
        if ok && w2 == ok_word {
            let dst = &mut sig[place..place + l];
            dst.copy_from_slice(&self.unit_buf[..l]);
            if config::HARDEN_COPY {
                // The bytes released are the ones compared.
                let mut h2 = unit_digest(id as u16, 0, dst);
                if agree_word(&h2, &self.unit_sha[id]) != ok_word && !test_skip(plat, 2) {
                    wipe(dst);
                    ok = false;
                    copy_bad = true;
                }
                wipe(&mut h2);
            }
            if ok {
                self.off += l;
            }
        } else {
            ok = false;
        }
        // A message the caller changed between the passes is not a fault
        // (unless every refusal counts); a copy that differs always is.
        let same = plat.state().faults == faults;
        if config::COUNT_REFUSALS {
            if !ok && same && copy_bad {
                fault_detected(plat);
            }
        } else if !ok
            && same
            && (copy_bad || ((w != OK_WORD || w2 != ok_word) && self.msg_unchanged(msg)))
        {
            fault_detected(plat);
        }
        wipe(&mut self.unit_buf);
        wipe(&mut h);
        ok
    }

    /// The final comparison, run by the step that completes the second pass:
    /// both passes equal and (with `verify`) the signature verifies. Sets
    /// the token finish needs.
    #[cfg(slh_whole)]
    fn final_check<P: Platform + ?Sized>(
        &mut self,
        plat: &mut P,
        msg: &[u8],
        sig: &mut [u8],
    ) -> bool {
        let p = self.c.p;
        let all = (p.k() + p.d()) as u16;
        if config::WHOLE_UNIT_CHECK {
            // Every unit was compared before it left; what remains is that
            // the second pass did them all, once each, to the length.
            let w = OK_WORD
                .wrapping_add(u32::from(self.a.unit ^ all))
                .wrapping_add((self.off ^ p.sig_bytes()) as u32);
            let w2 = black_box(w);
            let ok = w == OK_WORD && self.units_done() && w2 == ok_word();
            if ok {
                self.checked_w = CHECKED_W ^ w2 ^ OK_WORD;
            }
            return ok;
        }
        let mut second = Sha256::digest(&sig[..self.off]);
        let mut w = agree_word(&second, &self.first);
        if config::HARDEN_COUNTS {
            // The second pass did every unit once.
            w = w
                .wrapping_add(u32::from(self.a.unit ^ all))
                .wrapping_add((self.off ^ p.sig_bytes()) as u32);
        }
        if config::HARDEN_INFECT {
            // The buffer is the signature infected by any difference.
            let off = self.off;
            infect(
                &self.c.hc,
                &self.nonce,
                &self.first,
                &second,
                &mut sig[..off],
            );
        }
        if test_skip(plat, 2) {
            w = OK_WORD;
        }
        let w2 = black_box(w); // checked again, from memory
        let mut ok = w == OK_WORD;
        let faulty = !ok;
        #[cfg(slh_verify)]
        {
            let n = p.n();
            let c = &self.c;
            ok = ok
                && crate::core::verify(
                    p,
                    c.b,
                    c.hc.pk_seed(),
                    &c.pk_root[..n],
                    msg,
                    &sig[..self.off],
                );
        }
        // Checked again: one skipped comparison does not release it.
        ok = ok && self.units_done() && w2 == ok_word();
        wipe(&mut second);
        // A message changed between the passes also differs: not counted
        // (unless every refusal counts: the step counts it).
        if !config::COUNT_REFUSALS && faulty && self.msg_unchanged(msg) {
            fault_detected(plat);
        }
        if ok {
            self.checked_w = CHECKED_W ^ w2 ^ OK_WORD;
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
        let p = self.c.p;
        let mut done = self.active
            && sig.len() >= p.sig_bytes()
            && self.session_intact(sig)
            && self.step == self.steps
            && self.units_done()
            && self.off == p.sig_bytes();
        #[cfg(slh_per_step)]
        {
            done =
                done && (self.mode_w != REDUNDANT_W || usize::from(self.b.unit) == p.k() + p.d());
        }
        // The final comparison passed: its token, read twice from memory
        // (black_box by reference: a load each time).
        let tok = *black_box(&self.checked_w);
        if config::HAVE_REDUNDANT && !config::REDUNDANT_PER_STEP {
            done = done && (self.mode_w != REDUNDANT_W || tok == CHECKED_W);
        }
        if config::COUNT_REFUSALS && !done && self.active {
            // Finished before its last step (abort cancels): a refusal.
            plat.state().counted = 0;
            fault_detected(plat);
        }
        if !done && self.active && self.secure_output() && sig.as_ptr() as usize == self.sig_addr {
            let l = p.sig_bytes().min(sig.len());
            wipe(&mut sig[..l]);
        }
        let mut len = if done { self.off } else { 0 };
        if config::HAVE_REDUNDANT
            && !config::REDUNDANT_PER_STEP
            && self.mode_w == REDUNDANT_W
            && *black_box(&self.checked_w) != CHECKED_W
        {
            len = 0;
        }
        self.clear();
        len
    }

    /// Points a session that signs from a top cache at the caller's cache as
    /// given now (the C's `g_steps.top_cache = cache` between steps: the
    /// caller's memory may move). Ignored for a session without a cache, or
    /// a cache too short. The top layer's path is still checked against
    /// PK.root before release.
    pub fn set_top_cache(&mut self, top_cache: &'a [u8]) {
        if self.c.top_cache.is_some() && top_cache.len() >= self.c.p.top_cache_bytes() {
            self.c.top_cache = Some(top_cache);
        }
    }

    /// Ends an unfinished session (`slh_sign_abort`): zeroed, and a
    /// signature in the signer's own buffer wiped.
    pub fn abort(&mut self, sig: &mut [u8]) {
        if self.active && self.secure_output() && sig.as_ptr() as usize == self.sig_addr {
            let l = self.c.p.sig_bytes().min(sig.len());
            wipe(&mut sig[..l]);
        }
        self.clear();
    }

    /// Host tests: faults on the state a step hands to the next.
    #[cfg(slh_test_hooks)]
    pub fn test_fault(&mut self, f: SessionFault) {
        match f {
            SessionFault::DigestBit => self.a.digest[0] ^= 0x80,
            SessionFault::NodeBit => self.a.node[0] ^= 0x01,
            SessionFault::StepBack => self.step -= 1,
            SessionFault::UnitBack => self.a.unit -= 1,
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
}

#[inline(always)]
fn p_b<'c, B: Backend + ?Sized>(c: &'c Common<'_, B>) -> &'c B {
    c.b
}

/// The FORS tree a pass computes as its unit u (u < k).
fn fors_tree_of<B: Backend + ?Sized>(c: &Common<'_, B>, u: usize) -> usize {
    if config::SHUFFLE_FORS {
        usize::from(c.fors_perm[u])
    } else {
        u
    }
}

/// Bytes of unit u: FORS tree u (u < k), else layer u - k.
fn unit_bytes(p: &Params, u: usize) -> usize {
    if u < p.k() {
        (p.a() as usize + 1) * p.n()
    } else {
        p.wots_sig_bytes() + p.h(u - p.k()) as usize * p.n()
    }
}

/// Where unit u goes in the signature: a FORS tree at its tree's place,
/// a layer at the bytes written so far.
fn unit_place<B: Backend + ?Sized>(c: &Common<'_, B>, off: usize, u: usize) -> usize {
    let p = c.p;
    if config::SHUFFLE_FORS && u < p.k() {
        return p.n() + fors_tree_of(c, u) * (p.a() as usize + 1) * p.n();
    }
    off
}

/// Layer j's tree and leaf, read from the pass's own digest each time.
fn pass_pos(p: &Params, ps: &Pass, j: usize) -> (u64, u32) {
    let pos: Positions = parse_positions(p, &ps.digest);
    (pos.tree[j], pos.leaf[j])
}

/// FORS tree i: its secret leaf and auth path into out, its root kept in
/// the pass; the pass's last tree also hashes the roots into the FORS
/// public key.
fn fors_unit<B: Backend + ?Sized, P: Platform + ?Sized>(
    c: &Common<'_, B>,
    ps: &mut Pass,
    plat: &mut P,
    i: usize,
    out: &mut [u8],
    last: bool,
) {
    let p = c.p;
    let n = p.n();
    let (t0, l0) = pass_pos(p, ps, 0);
    let mut root = [0u8; MAX_N];
    let ol = (p.a() as usize + 1) * n;
    fors_sign_tree(
        p,
        c.b,
        &c.hc,
        plat,
        t0,
        l0,
        i,
        &ps.digest,
        &mut out[..ol],
        &mut root[..n],
    );
    ps.roots[i] = root;
    if last {
        // The pass's last tree, whichever it is: every root is in.
        let ra = wots_adrs(c.b, types::FORS_ROOTS, 0, t0, l0);
        let mut st = Stream::default();
        c.b.t_begin(&mut st, &c.hc, &ra);
        for r in &ps.roots[..p.k()] {
            c.b.t_absorb(&mut st, &r[..n]);
        }
        c.b.t_finish(&mut st, &mut ps.node[..n]);
    }
}

/// The pass's next unit into out; its length.
#[inline(never)]
fn unit<B: Backend + ?Sized, P: Platform + ?Sized>(
    c: &Common<'_, B>,
    ps: &mut Pass,
    plat: &mut P,
    out: &mut [u8],
) -> Result<usize, Error> {
    let p = c.p;
    let n = p.n();
    let u = usize::from(ps.unit);
    if u >= p.k() + p.d() {
        return Err(Error::Fault); // every unit done: none repeats
    }
    let l = unit_bytes(p, u);
    if l > out.len() {
        return Err(Error::Fault);
    }
    ps.unit = u as u16 + 1;
    let out = &mut out[..l];
    if u < p.k() {
        let t = fors_tree_of(c, u);
        if config::SHUFFLE_FORS {
            // Each tree once per pass, and only the signature's.
            if t >= p.k() || (ps.fors_done >> t) & 1 != 0 {
                fault_detected(plat);
                return Err(Error::Fault);
            }
            ps.fors_done |= 1 << t;
        }
        fors_unit(c, ps, plat, t, out, u + 1 == p.k());
        return Ok(l);
    }
    let j = u - p.k();
    let top = j + 1 == p.d();
    let (tree, leaf) = pass_pos(p, ps, j);
    let wb = p.wots_sig_bytes();
    let (wots, auth) = out.split_at_mut(wb);
    let node = ps.node;
    if let Err(e) = wots_sign(p, c.b, &c.hc, plat, j as u32, tree, leaf, &node[..n], wots) {
        ps.why = e;
        return Err(e);
    }
    if !top {
        if layer_root(
            p,
            c.b,
            &c.hc,
            plat,
            j,
            tree,
            leaf,
            Some(auth),
            &mut ps.node[..n],
            None,
            None,
            true,
        ) {
            return Ok(l);
        }
        return Err(Error::Fault);
    }
    // The top layer: its path (from the cache, or rebuilt) is released only
    // if it leads to PK.root, so a wrong cached node never leaves.
    let mut path = [0u8; MAX_TREE_H * MAX_N];
    let ab = auth.len();
    let built = layer_root(
        p,
        c.b,
        &c.hc,
        plat,
        j,
        tree,
        leaf,
        Some(&mut path[..ab]),
        &mut ps.node[..n],
        None,
        c.top_cache,
        true,
    );
    let ok = built && ps.node[..n] == c.pk_root[..n];
    if ok {
        auth.copy_from_slice(&path[..ab]);
    }
    wipe(&mut path);
    if !ok {
        // Not counted as a fault: the cache, or PK.root, may be the caller's.
        ps.why = if built {
            Error::RootMismatch
        } else {
            Error::Fault
        };
        return Err(ps.why);
    }
    Ok(l)
}

/// Parts of unit u, each staged on its own: a FORS tree is one; a layer is
/// its WOTS+C counter (with the digits), its chains, then its auth path.
#[cfg(slh_parts)]
fn unit_parts(p: &Params, u: usize) -> usize {
    if u < p.k() { 1 } else { 2 + p.wots_len() }
}

/// Part i of the pass's unit into out; digits carry the pass's chain
/// lengths from part 0 to its chains. The unit's last part moves the
/// pass's count. Its length.
#[cfg(slh_parts)]
#[inline(never)]
fn part<B: Backend + ?Sized, P: Platform + ?Sized>(
    c: &Common<'_, B>,
    ps: &mut Pass,
    plat: &mut P,
    i: usize,
    digits: &mut [u8; MAX_WOTS_LEN],
    out: &mut [u8; PART_MAX],
) -> Result<usize, Error> {
    let p = c.p;
    let n = p.n();
    let u = usize::from(ps.unit);
    if u >= p.k() + p.d() || i >= unit_parts(p, u) {
        return Err(Error::Fault);
    }
    if u < p.k() {
        let l = unit_bytes(p, u);
        fors_unit(c, ps, plat, u, &mut out[..l], u + 1 == p.k());
        ps.unit = u as u16 + 1;
        return Ok(l);
    }
    let j = u - p.k();
    let top = j + 1 == p.d();
    let (tree, leaf) = pass_pos(p, ps, j);
    if i == 0 {
        let node = ps.node;
        return match crate::core::wots_digits(
            p,
            c.b,
            &c.hc,
            j as u32,
            tree,
            leaf,
            &node[..n],
            digits,
        ) {
            Some(ctr) if p.wotsc() => {
                out[..4].copy_from_slice(&ctr.to_be_bytes());
                Ok(4)
            }
            Some(_) => Ok(0),
            None => {
                ps.why = Error::Grinding;
                Err(Error::Grinding)
            }
        };
    }
    if i <= p.wots_len() {
        crate::core::wots_chain(
            p,
            c.b,
            &c.hc,
            plat,
            j as u32,
            tree,
            leaf,
            i - 1,
            digits[i - 1],
            &mut out[..n],
        );
        return Ok(n);
    }
    let l = p.h(j) as usize * n;
    let cache = if top { c.top_cache } else { None };
    if !layer_root(
        p,
        c.b,
        &c.hc,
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
        return Err(Error::Fault);
    }
    ps.unit = u as u16 + 1;
    // The top layer's path is released only if it leads to PK.root.
    if top && ps.node[..n] != c.pk_root[..n] {
        wipe(&mut out[..l]);
        ps.why = Error::RootMismatch;
        return Err(Error::RootMismatch);
    }
    Ok(l)
}

/// One signature through the steps, all of FORS in the first
/// (`sign_steps`).
#[allow(clippy::too_many_arguments)]
pub(crate) fn sign_steps<B: Backend + ?Sized, P: Platform + ?Sized>(
    p: &Params,
    b: &B,
    plat: &mut P,
    key: &Key,
    msg: &[u8],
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
        msg,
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
        if !crate::core::verify(p, b, &key.pk_seed[..n], &key.pk_root[..n], msg, &sig[..len]) {
            r = Err(Error::Fault);
        }
    }
    if r.is_err() && mode != SignMode::Fast {
        let l = p.sig_bytes().min(sig.len());
        wipe(&mut sig[..l]);
    }
    r
}

// ---------------------------------------------------------------------------
// Key generation in steps
// ---------------------------------------------------------------------------

/// Key generation in steps (`slh_keygen_session`): `begin` derives the key
/// but PK.root; each step computes a slice of the top layer's kept leaves
/// into the top cache (written only), folding them into PK.root in the
/// session as they come; `finish` hands out the key. Holds the secret key:
/// keep it in the signer's world.
pub struct KeygenSession<'a, B: Backend + ?Sized> {
    p: &'a Params,
    b: &'a B,
    hc: HashCtx,
    key: Key,
    next: u32, // the next leaf to compute
    // Treehash of the leaves so far: nodes waiting for a sibling, and their
    // heights.
    th: [[u8; MAX_N]; MAX_TREE_H + 1],
    th_h: [u8; MAX_TREE_H + 1],
    th_sp: usize,
    step: u32,
    steps: u32,
    done: u32,
    total: u32,
    active: bool,
}

#[cfg(not(slh_dyn))]
impl<'a, B: Backend + ?Sized> KeygenSession<'a, B> {
    /// An inactive session for `params` on `backend`.
    pub fn new(params: &'a Params, backend: &'a B) -> Self {
        Self::inactive(params, backend)
    }
}

#[cfg(slh_dyn)]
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
            hc: HashCtx::empty(),
            key: Key::zero(),
            next: 0,
            th: [[0; MAX_N]; MAX_TREE_H + 1],
            th_h: [0; MAX_TREE_H + 1],
            th_sp: 0,
            step: 0,
            steps: 0,
            done: 0,
            total: 0,
            active: false,
        }
    }

    fn clear(&mut self) {
        self.hc.wipe();
        self.key = Key::zero();
        for t in self.th.iter_mut() {
            wipe(t);
        }
        self.th_h = [0; MAX_TREE_H + 1];
        self.th_sp = 0;
        self.next = 0;
        self.step = 0;
        self.steps = 0;
        self.done = 0;
        self.total = 0;
        self.active = false;
    }

    /// Progress: done of total, hash units (steps with `small`).
    pub fn progress(&self) -> (u32, u32) {
        (self.done, self.total)
    }

    /// Leaves [.., end) of step i over the 2^live kept leaves.
    fn slice_end(&self, i: u32) -> u32 {
        let leaves = 1u64 << self.p.live(self.p.d() - 1);
        ((leaves * u64::from(i + 1)) / u64::from(self.steps)) as u32
    }

    fn step_units(&self, i: u32) -> u32 {
        if !config::PROGRESS_BY_WORK {
            return 1;
        }
        let p = self.p;
        let first = if i == 0 { 0 } else { self.slice_end(i - 1) };
        let mut u = (self.slice_end(i) - first) * wots_leaf_units(p);
        if i + 1 == self.steps {
            let top = p.d() - 1;
            u += tree_units(u32::from(p.live(top)), p.h(top), 0);
        }
        u
    }

    /// Derives the key but PK.root (`slh_keygen_begin`). `seed` is SK.seed
    /// || SK.prf || PK.seed.
    pub fn begin(&mut self, seed: &[u8]) -> Result<(), Error> {
        self.clear();
        let (key, hc) = keygen_key(self.p, self.b, seed)?;
        self.key = key;
        self.hc = hc;
        let leaves = 1u32 << self.p.live(self.p.d() - 1);
        self.steps = leaves.min(config::KEYGEN_STEPS);
        self.total = (0..self.steps).map(|i| self.step_units(i)).sum();
        self.active = true;
        Ok(())
    }

    /// A slice of the top layer's leaves into `top_cache` (at least
    /// `top_cache_bytes`); the last step also PK.root. Ok(More / Done).
    pub fn step(&mut self, top_cache: &mut [u8]) -> Result<Step, Error> {
        let p = self.p;
        if !self.active || self.step >= self.steps || top_cache.len() < p.top_cache_bytes() {
            self.clear();
            return Err(Error::Inactive);
        }
        let n = p.n();
        let top = p.d() - 1;
        let end = self.slice_end(self.step);
        // PK.root comes from the leaves as computed here, never from the
        // cache read back.
        let mut a = Adrs::new(self.b.adrs_layout());
        a.set_layer(top as u32);
        a.set_type(types::TREE);
        for idx in self.next..end {
            let mut node = [0u8; MAX_N];
            let mut pair = [0u8; 2 * MAX_N];
            wots_leaf(
                self.b,
                &self.hc,
                &mut node[..n],
                &p.wots,
                top as u32,
                0,
                idx,
            );
            let at = idx as usize * n;
            top_cache[at..at + n].copy_from_slice(&node[..n]);
            let mut h = 0u32;
            while self.th_sp > 0 && u32::from(self.th_h[self.th_sp - 1]) == h {
                pair[..n].copy_from_slice(&self.th[self.th_sp - 1][..n]);
                pair[n..2 * n].copy_from_slice(&node[..n]);
                tree_node(
                    self.b,
                    &self.hc,
                    &mut node[..n],
                    &pair[..2 * n],
                    &mut a,
                    h + 1,
                    0,
                    idx >> (h + 1),
                );
                self.th_sp -= 1;
                h += 1;
            }
            self.th[self.th_sp] = node;
            self.th_h[self.th_sp] = h as u8;
            self.th_sp += 1;
        }
        if self.step + 1 == self.steps {
            if self.th_sp != 1 || self.th_h[0] != p.live(top) {
                self.clear();
                return Err(Error::Fault);
            }
            let mut root = self.th[0];
            prune_up(p, self.b, &self.hc, top, 0, &mut root[..n], None);
            self.key.pk_root = root;
        }
        self.next = end;
        self.done += self.step_units(self.step);
        self.step += 1;
        Ok(if self.step < self.steps {
            Step::More
        } else {
            Step::Done
        })
    }

    /// The key once every step is done; the session is zeroed.
    pub fn finish(&mut self) -> Result<Key, Error> {
        let ok = self.active && self.step == self.steps;
        let key = core::mem::replace(&mut self.key, Key::zero());
        self.clear();
        if ok { Ok(key) } else { Err(Error::Inactive) }
    }

    /// Ends an unfinished session, zeroed.
    pub fn abort(&mut self) {
        self.clear();
    }
}

impl<B: Backend + ?Sized> Drop for SignSession<'_, B> {
    fn drop(&mut self) {
        self.clear();
    }
}

impl<B: Backend + ?Sized> Drop for KeygenSession<'_, B> {
    fn drop(&mut self) {
        self.clear();
    }
}
