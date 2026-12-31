//! The signer's core: trees, WOTS and WOTS+C, FORS, positions and key
//! generation. Signing runs through the steps (`steps.rs`); the verifier is
//! `verifier.rs`.
//!
//! Every function is generic over `B: Backend + ?Sized`; the callers pass
//! `dyn Backend`, so an image has one copy.

use crate::adrs::{Adrs, types};
use crate::config;
use crate::hash::{Backend, HashCtx, Stream, TreeOut, WotsParams};
use crate::params::Params;
use crate::util::{bits, wipe};
use crate::{Error, Key, MAX_D, MAX_N, MAX_TREE_H, MAX_WOTS_LEN};

// Leaf indices are u32 and shifted by tree heights.
const _: () = assert!(MAX_TREE_H < 32);

pub(crate) const WOTSC_MAX_TRIES: u32 = 1 << 20;
pub(crate) const R_MAX_TRIES: u32 = 1 << 16; // grinding R: pruned layers

/// A tree's leaves by index, what [`tree_build`] hashes.
pub(crate) trait Leaves {
    /// The leaf at idx into out (n bytes).
    fn leaf(&mut self, idx: u32, out: &mut [u8]);
}

// Leaves as tree_build takes them: one copy of tree_build for all callers.
macro_rules! leaves {
    ($e:expr) => {
        $e as &mut dyn Leaves
    };
}

#[inline]
pub(crate) fn prf<B: Backend + ?Sized>(b: &B, hc: &HashCtx, out: &mut [u8], adrs: &Adrs) {
    b.thash(hc, out, adrs, hc.sk_seed());
}

// ---------------------------------------------------------------------------
// Trees
// ---------------------------------------------------------------------------

/// H over `pair` into the parent at (level, idx); adrs carries the layer,
/// tree, type and key pair; offset is FORS's index of the tree's first leaf.
#[inline]
#[allow(clippy::too_many_arguments)]
pub(crate) fn tree_node<B: Backend + ?Sized>(
    b: &B,
    hc: &HashCtx,
    out: &mut [u8],
    pair: &[u8],
    adrs: &mut Adrs,
    level: u32,
    offset: u32,
    idx: u32,
) {
    adrs.set_word(2, level);
    adrs.set_word(3, (offset >> level) + idx);
    b.thash(hc, out, adrs, pair);
}

/// Root of 2^height leaves, keeping one pending node per level, and with
/// auth the authentication path of auth_leaf.
#[allow(clippy::too_many_arguments)]
pub(crate) fn tree_build<B, L>(
    b: &B,
    hc: &HashCtx,
    root: &mut [u8],
    height: u32,
    adrs: &mut Adrs,
    offset: u32,
    leaves: &mut L,
    mut auth: Option<&mut [u8]>,
    auth_leaf: u32,
) where
    B: Backend + ?Sized,
    L: Leaves + ?Sized,
{
    let n = hc.n();
    // The pending nodes, a pair to hash and the current node: one buffer,
    // zeroed in one call.
    let mut buf = [0u8; (MAX_TREE_H + 3) * MAX_N];
    let (stack, rest) = buf.split_at_mut(MAX_TREE_H * MAX_N);
    let (pair, node) = rest.split_at_mut(2 * MAX_N);
    let node = &mut node[..n];
    for i in 0..(1u32 << height) {
        leaves.leaf(i, node);
        // The node at (level, idx) is in `node`; a level's pending left
        // node is in its slot of the stack.
        let mut idx = i;
        let mut level = 0u32;
        let mut slots = stack.chunks_exact_mut(n);
        loop {
            let at = level as usize * n;
            if idx == ((auth_leaf >> level) ^ 1)
                && let Some(a) = auth.as_deref_mut()
                && let Some(a) = a.get_mut(at..at + n)
            {
                a.copy_from_slice(node);
            }
            if level == height {
                root.copy_from_slice(node);
                return;
            }
            // A slot per level below the root (height <= MAX_TREE_H).
            let Some(slot) = slots.next() else { return };
            if idx & 1 == 0 {
                slot.copy_from_slice(node);
                break;
            }
            let (left, right) = pair[..2 * n].split_at_mut(n);
            left.copy_from_slice(slot);
            right.copy_from_slice(node);
            level += 1;
            idx >>= 1;
            adrs.set_word(2, level);
            adrs.set_word(3, (offset >> level) + idx);
            b.thash(hc, node, adrs, &pair[..2 * n]);
        }
    }
}

// ---------------------------------------------------------------------------
// WOTS and WOTS+C
// ---------------------------------------------------------------------------

/// Another type for an address of the same layer, tree and key pair
/// (words 2 and 3 cleared).
#[inline(never)]
#[cfg(any(slh_verify, slh_test_hooks, slh_shrincs))]
pub(crate) fn retype(a: &mut Adrs, t: u32, keypair: u32) {
    a.set_type(t);
    a.set_word(1, keypair);
}

pub(crate) fn wots_adrs<B: Backend + ?Sized>(
    b: &B,
    t: u32,
    layer: u32,
    tree: u64,
    keypair: u32,
) -> Adrs {
    let mut a = Adrs::of(b);
    a.set_layer(layer);
    a.set_tree(tree);
    a.set_type(t);
    a.set_word(1, keypair);
    a
}

/// Whether a slot that declines gets the generic code (else zeros, never
/// the input: a chain's is its secret). The backends' default slots are
/// the generic code; the one that declines is the HASH backend's key slot,
/// for a WOTS key longer than its frame of 35 chains. A build whose limits
/// exclude such keys links no generic code for a backend that has the
/// slots (the firmware's HASH-only image).
pub(crate) const DECLINED_GENERIC: bool = MAX_WOTS_LEN > 35;

/// F^steps(x) along one WOTS chain, in place.
#[inline]
pub(crate) fn chain<B: Backend + ?Sized>(
    b: &B,
    hc: &HashCtx,
    x: &mut [u8],
    adrs: &Adrs,
    start: u32,
    steps: u32,
) {
    if !b.chain(hc, x, adrs, start, steps) {
        if DECLINED_GENERIC {
            chain_generic(b, hc, x, adrs, start, steps);
        } else {
            wipe(x);
        }
    }
}

/// The generic chain: a loop over thash.
pub(crate) fn chain_generic<B: Backend + ?Sized>(
    b: &B,
    hc: &HashCtx,
    x: &mut [u8],
    adrs: &Adrs,
    start: u32,
    steps: u32,
) {
    let n = x.len();
    let mut a = *adrs;
    let mut t = [0u8; MAX_N];
    for i in start..start + steps {
        a.set_word(3, i);
        t[..n].copy_from_slice(x);
        b.thash(hc, x, &a, &t[..n]);
    }
    wipe(&mut t);
}

/// WOTS public key of one key pair, as an XMSS leaf: the backend's slot, or
/// the generic one.
#[inline]
pub(crate) fn wots_leaf<B: Backend + ?Sized>(
    b: &B,
    hc: &HashCtx,
    out: &mut [u8],
    p: &WotsParams,
    layer: u32,
    tree: u64,
    keypair: u32,
) {
    if !b.wots_leaf(hc, out, p, layer, tree, keypair) {
        if DECLINED_GENERIC {
            wots_leaf_generic(b, hc, out, p, layer, tree, keypair);
        } else {
            wipe(out);
        }
    }
}

/// FIPS 205 wots_pkGen: PRF per chain, full chain, the chain ends into
/// T_len. Chains run in p's order, the ends enter T in index order; bulk
/// secrets come from one stream, all drawn first.
pub(crate) fn wots_leaf_generic<B: Backend + ?Sized>(
    b: &B,
    hc: &HashCtx,
    out: &mut [u8],
    p: &WotsParams,
    layer: u32,
    tree: u64,
    keypair: u32,
) {
    let n = hc.n();
    let len = usize::from(p.len);
    let pk = wots_adrs(b, types::WOTS_PK, layer, tree, keypair);
    let mut sk = wots_adrs(b, types::WOTS_PRF, layer, tree, keypair);
    let mut a = wots_adrs(b, types::WOTS_HASH, layer, tree, keypair);
    let bulk = p.bulk && b.has_prf_stream();
    let mut tops = [0u8; MAX_WOTS_LEN * MAX_N];
    let mut ps = Stream::default();
    if bulk {
        sk.set_word(2, 0);
        b.prf_begin(&mut ps, hc, &sk);
        for t in tops[..len * n].chunks_exact_mut(n) {
            b.prf_next(&mut ps, t);
        }
    }
    for (i, node) in tops[..len * n].chunks_exact_mut(n).enumerate() {
        if !bulk {
            sk.set_word(2, i as u32);
            prf(b, hc, node, &sk);
        }
        a.set_word(2, i as u32);
        chain(b, hc, node, &a, 0, u32::from(p.w) - 1);
    }
    let mut st = Stream::default();
    b.t_begin(&mut st, hc, &pk);
    b.t_absorb(&mut st, &tops[..len * n]);
    b.t_finish(&mut st, out);
    wipe(&mut tops);
    ps.wipe();
}

/// Host tests: the same fault in every computation of a signature (both
/// passes), as a fault whose result depends only on its inputs repeats
/// (tests/repeat.rs): bit 1 the first nonzero checksum digit left 0
/// (`wots_digits`), bit 2 layer 1's leaf left 0 (`parse_positions`, a
/// skipped store), bit 4 a WOTS+C digit changed after the sum
/// (`wotsc_encode`), bit 8 a FORS index changed after it was read
/// (`fors_sign_tree`), bit 64 the WOTS+C zero test skipped. [`TEST_REPEAT_HITS`]:
/// the bits whose hooks changed something. Global: a test binary that sets
/// it runs nothing else alongside.
#[cfg(slh_test_hooks)]
pub static TEST_REPEAT: core::sync::atomic::AtomicU32 = core::sync::atomic::AtomicU32::new(0);
/// The bits of [`TEST_REPEAT`] whose hooks acted.
#[cfg(slh_test_hooks)]
pub static TEST_REPEAT_HITS: core::sync::atomic::AtomicU32 = core::sync::atomic::AtomicU32::new(0);

/// Whether the repeated-fault hook `bit` is on; marks it as having acted.
#[cfg(slh_test_hooks)]
pub(crate) fn test_repeat(bit: u32) -> bool {
    use core::sync::atomic::Ordering::Relaxed;
    let on = TEST_REPEAT.load(Relaxed) & bit != 0;
    if on {
        TEST_REPEAT_HITS.fetch_or(bit, Relaxed);
    }
    on
}

/// `nbits` of `x` from bit `at`, one bit at a time: the second readers of
/// [`digits_diff`] and [`positions_diff`], unlike [`bits`]. A slice cut
/// short reads as zeros.
fn bits_slow(x: &[u8], mut at: usize, nbits: usize) -> u64 {
    let mut v = 0u64;
    for _ in 0..nbits {
        let byte = x.get(at >> 3).copied().unwrap_or(0);
        v = v << 1 | u64::from(byte >> (7 - (at & 7)) & 1);
        at += 1;
    }
    v
}

/// The digits decoded a second, different way (`decode-twice`): one bit at
/// a time from src (msg for WOTS, the encoding for WOTS+C, from bit off),
/// the checksum's digits from the sum (WOTS), or for WOTS+C the leading
/// zero bits and the sum checked. 0 when they agree with digits.
///
/// Why: the digits are derived at the same point of each layer unit in both
/// passes, so a fault whose result depends only on its inputs (a loop cut
/// short, a skipped zero test) would repeat in both and the passes would
/// agree on a wrong digit vector: a one-time key signing a second message.
pub(crate) fn digits_diff(p: &Params, src: &[u8], off: usize, digits: &[u8; MAX_WOTS_LEN]) -> u32 {
    let (lw, len) = (p.log2_w(), p.wots_len().min(MAX_WOTS_LEN));
    let w1 = u32::from(p.wots.w) - 1;
    let m = if p.wotsc() {
        len
    } else {
        (8 * p.n() / lw).min(len)
    };
    let (mut d, mut sum) = (0u32, 0u32);
    if p.wotsc() {
        // The leading bits before off must be zero.
        d |= bits_slow(src, 0, off) as u32;
    }
    for (i, &digit) in digits[..m].iter().enumerate() {
        let v = bits_slow(src, off + i * lw, lw) as u32;
        d |= v ^ u32::from(digit);
        sum += if p.wotsc() { v } else { w1 - v };
    }
    if p.wotsc() {
        return d | (sum ^ u32::from(p.wotsc_sum));
    }
    let len2 = len - m;
    for (k, &digit) in digits[m..len].iter().enumerate() {
        d |= ((sum >> ((len2 - 1 - k) * lw)) & w1) ^ u32::from(digit);
    }
    d
}

/// Plain WOTS chain lengths for msg, as FIPS 205: the base-w digits and the
/// checksum's. False for lengths that are not a valid set's.
pub(crate) fn wots_digits_plain(p: &Params, msg: &[u8], digits: &mut [u8; MAX_WOTS_LEN]) -> bool {
    let (n, lw, len) = (p.n(), p.log2_w(), p.wots_len());
    // len1 digits of the message, then the checksum's.
    let Some((md, cd)) = digits
        .get_mut(..len)
        .and_then(|d| d.split_at_mut_checked(8 * n / lw))
    else {
        return false;
    };
    let w1 = u32::from(p.wots.w) - 1;
    let mut csum = 0u32;
    for (i, d) in md.iter_mut().enumerate() {
        let v = bits(msg, i * lw, lw);
        *d = v as u8;
        csum += w1 - v;
    }
    // The checksum in base w, most significant digit first: FIPS 205's
    // digits of its bytes, the checksum aligned to their top.
    for d in cd.iter_mut().rev() {
        *d = (csum & w1) as u8;
        csum >>= lw;
    }
    #[cfg(slh_test_hooks)]
    if let Some(c) = cd.iter_mut().find(|c| **c != 0)
        && test_repeat(1)
    {
        *c = 0;
    }
    true
}

/// The signer's chain lengths for msg. WOTS: the digits and checksum.
/// WOTS+C: grinds a counter until the encoding's leading bits are zero and
/// its digits sum to the target. The counter (0 for plain WOTS);
/// `Error::Grinding` if grinding gave up; `Error::Fault` if the digits read
/// a second way differ (`decode-twice`, [`digits_diff`]).
#[allow(clippy::too_many_arguments)]
fn wots_digits<B: Backend + ?Sized>(
    p: &Params,
    b: &B,
    hc: &HashCtx,
    layer: u32,
    tree: u64,
    keypair: u32,
    msg: &[u8],
    digits: &mut [u8; MAX_WOTS_LEN],
) -> Result<u32, Error> {
    let n = p.n();
    if !p.wotsc() {
        let ok = wots_digits_plain(p, msg, digits)
            && (!config::DECODE_TWICE || digits_diff(p, msg, 0, digits) == 0);
        return if ok { Ok(0) } else { Err(Error::Fault) };
    }
    let a = wots_adrs(b, types::WOTSC_ENCODE, layer, tree, keypair);
    let mut input = [0u8; MAX_N + 4];
    input[..n].copy_from_slice(&msg[..n]);
    let mut enc = [0u8; MAX_N];
    #[cfg(slh_bonsai)]
    let mut zip = (p.msg_mode == crate::MsgMode::Zip274)
        .then(|| crate::msg::ZipDigits::new(hc, layer, tree, keypair, msg));
    for c in 0..WOTSC_MAX_TRIES {
        #[cfg(slh_bonsai)]
        let zipped = if let Some(z) = zip.as_mut() {
            z.hash(c, &mut enc);
            true
        } else {
            false
        };
        #[cfg(not(slh_bonsai))]
        let zipped = false;
        if !zipped {
            input[n..n + 4].copy_from_slice(&c.to_be_bytes());
            b.thash(hc, &mut enc[..n], &a, &input[..n + 4]);
        }
        if wotsc_encode(p, &enc, digits) {
            // The accepted encoding's digits, zero bits and sum read a
            // second way.
            let zero = usize::from(p.wotsc_zero);
            let same = !config::DECODE_TWICE || digits_diff(p, &enc, zero, digits) == 0;
            return if same { Ok(c) } else { Err(Error::Fault) };
        }
    }
    Err(Error::Grinding)
}

/// WOTS+C digits from the encoding; whether it is acceptable (its leading
/// `wotsc_zero` bits zero, its digits summing to `wotsc_sum`).
pub(crate) fn wotsc_encode(p: &Params, enc: &[u8], digits: &mut [u8; MAX_WOTS_LEN]) -> bool {
    let (lw, zero) = (p.log2_w(), usize::from(p.wotsc_zero));
    // Host tests (repeat bit 64): the zero test skipped.
    #[cfg(slh_test_hooks)]
    let skipped = TEST_REPEAT.load(core::sync::atomic::Ordering::Relaxed) & 64 != 0;
    #[cfg(not(slh_test_hooks))]
    let skipped = false;
    if zero != 0 && bits(enc, 0, zero) != 0 && !skipped {
        return false;
    }
    let mut sum = 0u32;
    let len = p.wots_len();
    if lw == 4 && zero == 0 && len.is_multiple_of(2) {
        // Each byte holds two base-16 digits, the high nibble first.
        for (pair, &byte) in digits[..len].chunks_exact_mut(2).zip(enc) {
            pair[0] = byte >> 4;
            pair[1] = byte & 15;
            sum += u32::from(pair[0]) + u32::from(pair[1]);
        }
    } else {
        for (i, d) in digits[..len].iter_mut().enumerate() {
            *d = bits(enc, zero + i * lw, lw) as u8;
            sum += u32::from(*d);
        }
    }
    if sum != u32::from(p.wotsc_sum) {
        return false;
    }
    // Host tests (repeat bit 64): a counter with a leading bit set, its
    // digits summing to the target, taken.
    #[cfg(slh_test_hooks)]
    if zero != 0 && bits(enc, 0, zero) != 0 {
        let _ = test_repeat(64);
    }
    // Host tests (repeat bit 4): a decoded digit changed after the sum, in
    // every computation; the second decoding must refuse it.
    #[cfg(slh_test_hooks)]
    if test_repeat(4) {
        digits[0] ^= 1;
    }
    true
}

/// Signs msg with key pair (layer, tree, keypair); sig gets [counter] and
/// the chain values. Err: grinding gave up, or the digits read a second way
/// differ.
#[allow(clippy::too_many_arguments)]
pub(crate) fn wots_sign<B: Backend + ?Sized>(
    p: &Params,
    b: &B,
    hc: &HashCtx,
    layer: u32,
    tree: u64,
    keypair: u32,
    msg: &[u8],
    sig: &mut [u8],
) -> Result<(), Error> {
    let n = p.n();
    // A valid set's (bounded here for the indices below).
    let len = p.wots_len().min(MAX_WOTS_LEN);
    let mut digits = [0u8; MAX_WOTS_LEN];
    let ctr = wots_digits(p, b, hc, layer, tree, keypair, msg, &mut digits)?;
    let chains = if p.wotsc() {
        let Some((c, rest)) = sig.split_first_chunk_mut::<4>() else {
            return Err(Error::BufferTooSmall);
        };
        *c = ctr.to_be_bytes();
        rest
    } else {
        sig
    };
    let Some(chains) = chains.get_mut(..len * n) else {
        return Err(Error::BufferTooSmall);
    };
    let mut sk = wots_adrs(b, types::WOTS_PRF, layer, tree, keypair);
    let mut a = wots_adrs(b, types::WOTS_HASH, layer, tree, keypair);
    let bulk = p.bulk() && b.has_prf_stream();
    let mut ps = Stream::default();
    if bulk {
        b.prf_begin(&mut ps, hc, &sk);
    }
    // Each chain from its secret in a local buffer: only the value at the
    // digit reaches sig.
    let mut v = [0u8; MAX_N];
    let v = &mut v[..n];
    for (i, (out, &digit)) in chains.chunks_exact_mut(n).zip(&digits).enumerate() {
        if bulk {
            b.prf_next(&mut ps, v);
        } else {
            sk.set_word(2, i as u32);
            prf(b, hc, v, &sk);
        }
        a.set_word(2, i as u32);
        chain(b, hc, v, &a, 0, u32::from(digit));
        out.copy_from_slice(v);
    }
    wipe(v);
    if bulk {
        ps.wipe();
    }
    Ok(())
}

// ---------------------------------------------------------------------------
// Hypertree layers
// ---------------------------------------------------------------------------

/// A layer tree's leaves, its WOTS public keys: the top layer's from
/// cache_in (but the signing key pair's own), or recorded into cache_out.
struct Xmss<'a, B: ?Sized> {
    p: &'a Params,
    b: &'a B,
    hc: &'a HashCtx,
    layer: u32,
    tree: u64,
    own: u32,
    cache_out: Option<&'a mut [u8]>,
    cache_in: Option<&'a [u8]>,
}

impl<B: Backend + ?Sized> Leaves for Xmss<'_, B> {
    fn leaf(&mut self, idx: u32, out: &mut [u8]) {
        let n = self.hc.n();
        // A cache holds the leaf at its index (one too short for it: as
        // none). The signing key pair's own leaf is never taken from it:
        // the cache's leaves are public keys, so with all of them cached
        // nothing of SK.seed would enter the root the signer checks.
        let at = idx as usize * n;
        if idx != self.own
            && let Some(c) = self.cache_in.and_then(|c| c.get(at..at + n))
        {
            out.copy_from_slice(c);
            return;
        }
        wots_leaf(
            self.b,
            self.hc,
            out,
            &self.p.wots,
            self.layer,
            self.tree,
            idx,
        );
        if let Some(c) = self
            .cache_out
            .as_deref_mut()
            .and_then(|c| c.get_mut(at..at + n))
        {
            c.copy_from_slice(out);
        }
    }
}

/// Root of layer j's tree and, with auth, the path of leaf. The kept
/// subtree (2^live leaves, the first ones) is built; above it the root is
/// hashed with one surrogate per pruned level. The top layer's leaves come
/// from cache_in (all but `leaf`, which is computed) or are recorded into
/// cache_out.
#[allow(clippy::too_many_arguments)]
pub(crate) fn layer_root<B: Backend + ?Sized>(
    p: &Params,
    b: &B,
    hc: &HashCtx,
    j: usize,
    tree: u64,
    leaf: u32,
    mut auth: Option<&mut [u8]>,
    root: &mut [u8],
    cache_out: Option<&mut [u8]>,
    cache_in: Option<&[u8]>,
) {
    let layer = j as u32;
    let mut a = wots_adrs(b, types::TREE, layer, tree, 0);
    let mut x = Xmss {
        p,
        b,
        hc,
        layer,
        tree,
        own: leaf,
        cache_out,
        cache_in,
    };
    // The kept height of a valid set's layer.
    let live = p.live.get(j).map_or(0, |_| u32::from(p.live(j)));
    let l = leaves!(&mut x);
    tree_build(b, hc, root, live, &mut a, 0, l, auth.as_deref_mut(), leaf);
    prune_up(p, b, hc, j, tree, root, auth);
}

/// Above a pruned tree's kept subtree: root hashed with one sibling per
/// pruned level (derived from SK.seed, as leanSPHINCS does), each into auth
/// if given. Bulk schemes draw the surrogates from one stream.
pub(crate) fn prune_up<B: Backend + ?Sized>(
    p: &Params,
    b: &B,
    hc: &HashCtx,
    j: usize,
    tree: u64,
    root: &mut [u8],
    mut auth: Option<&mut [u8]>,
) {
    if p.live(j) >= p.height[j] {
        return;
    }
    let n = p.n();
    let mut a = Adrs::of(b);
    a.set_layer(j as u32);
    a.set_tree(tree);
    a.set_type(types::TREE);
    let mut s = Adrs::of(b);
    s.set_layer(j as u32);
    s.set_tree(tree);
    s.set_type(types::SURROGATE);
    let bulk = p.bulk() && b.has_prf_stream();
    let mut st = Stream::default();
    if bulk {
        b.prf_begin(&mut st, hc, &s);
    }
    let mut pair = [0u8; 2 * MAX_N];
    for z in u32::from(p.live(j))..p.h(j) {
        pair[..n].copy_from_slice(root);
        if bulk {
            b.prf_next(&mut st, &mut pair[n..2 * n]);
        } else if cfg!(slh_bonsai) && p.msg_mode == crate::MsgMode::Zip274 {
            #[cfg(slh_bonsai)]
            crate::msg::zip_sibling(hc, j as u32, tree, z, &mut pair[n..2 * n]);
        } else {
            s.set_word(3, z);
            prf(b, hc, &mut pair[n..2 * n], &s);
        }
        if let Some(au) = auth.as_deref_mut() {
            let o = z as usize * n;
            au[o..o + n].copy_from_slice(&pair[n..2 * n]);
        }
        tree_node(b, hc, root, &pair[..2 * n], &mut a, z + 1, 0, 0);
    }
    wipe(&mut pair);
    st.wipe();
}

// ---------------------------------------------------------------------------
// FORS
// ---------------------------------------------------------------------------

/// A FORS tree's leaves: F of the secret at offset + idx.
struct ForsLeaves<'a, B: ?Sized> {
    b: &'a B,
    hc: &'a HashCtx,
    offset: u32,
    /// The FORS_PRF and FORS_TREE addresses of the key pair.
    prf: Adrs,
    leaf: Adrs,
    /// Bulk secrets: one stream per tree, read in leaf order; the secret
    /// of leaf `want` goes to sk_out, for the signature.
    bulk: bool,
    want: u32,
    sk_out: Option<&'a mut [u8]>,
    ps: Stream,
}

impl<B: Backend + ?Sized> Leaves for ForsLeaves<'_, B> {
    fn leaf(&mut self, idx: u32, out: &mut [u8]) {
        let (b, hc) = (self.b, self.hc);
        let n = hc.n();
        let li = self.offset + idx;
        let mut sk = [0u8; MAX_N];
        let sk = &mut sk[..n];
        if cfg!(slh_bulk) && self.bulk {
            b.prf_next(&mut self.ps, sk);
            if idx == self.want
                && let Some(s) = self.sk_out.as_deref_mut()
            {
                s.copy_from_slice(sk);
            }
        } else if b.fors_leaf(hc, out, &mut self.prf, &mut self.leaf, li) {
            return;
        } else {
            self.prf.set_word(3, li);
            prf(b, hc, sk, &self.prf);
        }
        self.leaf.set_word(3, li);
        b.thash(hc, out, &self.leaf, sk);
        wipe(sk);
    }
}

/// A whole FORS tree of 2^height leaves at offset by the core's walk: the
/// root, and the nodes `out` asks for (the backends' default `fors_tree`
/// slot). `prf` and `node`: the FORS_PRF and FORS_TREE addresses of the key
/// pair.
#[allow(clippy::too_many_arguments)]
pub(crate) fn fors_tree_generic<B: Backend + ?Sized>(
    b: &B,
    hc: &HashCtx,
    root: &mut [u8],
    height: u32,
    offset: u32,
    prf: &Adrs,
    node: &Adrs,
    out: TreeOut<'_>,
    bulk: bool,
) {
    let mut f = ForsLeaves {
        b,
        hc,
        offset,
        prf: *prf,
        leaf: *node,
        bulk,
        want: out.auth_leaf,
        sk_out: out.sk_out,
        ps: Stream::default(),
    };
    if cfg!(slh_bulk) && bulk {
        f.prf.set_word(3, offset);
        b.prf_begin(&mut f.ps, hc, &f.prf);
    }
    let mut node_a = *node;
    tree_build(
        b,
        hc,
        root,
        height,
        &mut node_a,
        offset,
        leaves!(&mut f),
        out.auth,
        out.auth_leaf,
    );
    if cfg!(slh_bulk) && bulk {
        f.ps.wipe();
    }
}

/// FORS tree i of the key pair (tree t0, leaf l0): its secret leaf and auth
/// path into out ((a + 1) n bytes), its root into root. The tree is the
/// backend's slot (the core's walk by default) in a fast build, or a small
/// one with the HASH backend's walk (`slh_hw_fors_tree`); else the core's
/// walk. False: the tree's index read a second way differs
/// (`decode-twice`: the passes would agree on a wrong index, the secret of
/// another leaf), or the slot declined.
#[allow(clippy::too_many_arguments)]
pub(crate) fn fors_sign_tree<B: Backend + ?Sized>(
    p: &Params,
    b: &B,
    hc: &HashCtx,
    t0: u64,
    l0: u32,
    i: usize,
    digest: &[u8],
    out: &mut [u8],
    root: &mut [u8],
) -> bool {
    let n = p.n();
    let a = p.a();
    let want = bits(digest, i * a as usize, a as usize);
    // Host tests (repeat bit 8): the index changed after it was read, in
    // every computation.
    #[cfg(slh_test_hooks)]
    let want = if test_repeat(8) { want ^ 1 } else { want };
    if config::DECODE_TWICE && bits_slow(digest, i * a as usize, a as usize) != u64::from(want) {
        return false;
    }
    let offset = (i as u32) << a;
    let bulk = p.bulk() && b.has_prf_stream();
    let (sk_part, auth) = out.split_at_mut(n);
    let sk_out = if bulk {
        Some(sk_part)
    } else {
        // The signed leaf's secret.
        let mut sa = wots_adrs(b, types::FORS_PRF, 0, t0, l0);
        sa.set_word(3, offset + want);
        prf(b, hc, sk_part, &sa);
        None
    };
    let prf_a = wots_adrs(b, types::FORS_PRF, 0, t0, l0);
    let leaf_a = wots_adrs(b, types::FORS_TREE, 0, t0, l0);
    let tree_out = TreeOut {
        auth: Some(auth),
        auth_leaf: want,
        sk_out,
    };
    if !cfg!(slh_hw_fors_tree) {
        fors_tree_generic(b, hc, root, a, offset, &prf_a, &leaf_a, tree_out, bulk);
        return true;
    }
    // A decline (the HASH backend's walk, for another n or address layout
    // than its sets') is no tree.
    b.fors_tree(hc, root, a, offset, &prf_a, &leaf_a, tree_out, bulk)
}

// ---------------------------------------------------------------------------
// Positions
// ---------------------------------------------------------------------------

/// Each layer's tree and leaf.
pub(crate) struct Positions {
    pub(crate) tree: [u64; MAX_D],
    pub(crate) leaf: [u32; MAX_D],
}

/// The positions read a second, different way (`decode-twice`): the bottom
/// leaf and the tree index above it from the digest one bit at a time, then
/// each layer's leaf the low bits of the tree below and its tree the rest.
/// 0 when they agree with pos.
pub(crate) fn positions_diff(p: &Params, digest: &[u8], pos: &Positions) -> u32 {
    let (mut it, il): (u64, u32);
    #[cfg(slh_bonsai)]
    if p.msg_mode == crate::MsgMode::Zip274 {
        let h0 = p.h(0) as usize;
        let j = bits_slow(digest, p.k() * p.a() as usize, p.total_height());
        il = (j & ((1u64 << h0) - 1)) as u32;
        it = j >> h0;
    } else {
        (it, il) = fips_index(p, digest);
    }
    #[cfg(not(slh_bonsai))]
    {
        (it, il) = fips_index(p, digest);
    }
    let dd = |a: u64, b: u64| (a ^ b) as u32 | ((a ^ b) >> 32) as u32;
    let mut d = (pos.leaf[0] ^ il) | dd(pos.tree[0], it);
    let layers = p.d().min(MAX_D);
    for l in 1..layers {
        let h = p.h(l) as usize;
        let t = it >> h;
        d |= pos.leaf[l] ^ (it & ((1u64 << h) - 1)) as u32;
        d |= dd(pos.tree[l], t);
        it = t;
    }
    d
}

/// The FIPS 205 tree index (its low tree bits) and bottom leaf, read one
/// bit at a time ([`positions_diff`]).
fn fips_index(p: &Params, digest: &[u8]) -> (u64, u32) {
    let h0 = p.h(0) as usize;
    let tree_bits = p.total_height() - h0;
    let (tb, lb) = (tree_bits.div_ceil(8), h0.div_ceil(8));
    let t = 8 * p.fors_digest_bytes();
    (
        bits_slow(digest, t + 8 * tb - tree_bits, tree_bits),
        bits_slow(digest, t + 8 * tb + 8 * lb - h0, h0) as u32,
    )
}

/// FIPS 205 tree and leaf index from the digest, then each layer's leaf.
pub(crate) fn parse_positions(p: &Params, digest: &[u8]) -> Positions {
    let mut pos = Positions {
        tree: [0; MAX_D],
        leaf: [0; MAX_D],
    };
    let d = p.d().min(MAX_D);
    #[cfg(slh_bonsai)]
    if p.msg_mode == crate::MsgMode::Zip274 {
        // ZIP 274: J (at most 32 bits) from bits [k a, k a + h) of D; each
        // layer takes its leaf from J's low bits and hands the rest up as
        // the tree.
        let mut j = bits(digest, p.k() * p.a() as usize, p.total_height());
        for l in 0..d {
            pos.leaf[l] = j & ((1 << p.h(l)) - 1);
            j >>= p.h(l);
            pos.tree[l] = u64::from(j);
        }
        return pos;
    }
    let h0 = p.h(0);
    let tree_bits = p.total_height() - h0 as usize;
    let tb = tree_bits.div_ceil(8);
    // After the FORS indices: the tree index (tb bytes, its low tree_bits
    // bits), then the bottom layer's leaf index. A digest cut short reads
    // as zeros.
    let idx = digest.get(p.fors_digest_bytes()..).unwrap_or_default();
    let (tree, leaf) = idx.split_at_checked(tb).unwrap_or_default();
    let leaf = leaf.get(..(h0 as usize).div_ceil(8)).unwrap_or_default();
    // The tree index in two words: the layers' heights are below 32, so no
    // shift is of 64 bits.
    let (mut hi, mut lo) = (0u32, 0u32);
    let mut keep = 0xffu32 >> (8 * tb - tree_bits); // of the first byte
    for &x in tree {
        hi = hi << 8 | lo >> 24;
        lo = lo << 8 | (u32::from(x) & keep);
        keep = 0xff;
    }
    let idx_leaf = leaf.iter().fold(0u32, |v, &x| v << 8 | u32::from(x));
    // Layer j's tree is the index above the layers below it, its leaf the
    // low bits of the tree below.
    for j in 0..d {
        let h = p.h(j);
        let mask = (1u32 << h) - 1;
        if j == 0 {
            pos.leaf[0] = idx_leaf & mask;
        } else {
            pos.leaf[j] = lo & mask;
            lo = lo >> h | (hi << (31 - h)) << 1;
            hi >>= h;
        }
        pos.tree[j] = u64::from(hi) << 32 | u64::from(lo);
    }
    #[cfg(slh_test_hooks)]
    if d > 1 && pos.leaf[1] != 0 && test_repeat(2) {
        pos.leaf[1] = 0;
    }
    pos
}

/// Whether every layer's leaf lies in its kept subtree (a pruned signer
/// grinds R until it does).
pub(crate) fn in_kept(p: &Params, pos: &Positions) -> bool {
    // Without pruned sets in the build, every leaf is kept.
    !cfg!(slh_pruning)
        || pos
            .leaf
            .iter()
            .zip(&p.live)
            .take(p.d())
            .all(|(&leaf, &live)| leaf >> live == 0)
}

// ---------------------------------------------------------------------------
// Keygen
// ---------------------------------------------------------------------------

/// The hash context of the key's seeds into hc; Err where the backend does
/// not compute the set.
fn key_ctx_into<B: Backend + ?Sized>(
    p: &Params,
    b: &B,
    key: &Key,
    hc: &mut HashCtx,
) -> Result<(), Error> {
    if !p.backend_fits(b) {
        return Err(Error::BackendMismatch);
    }
    let n = p.n();
    hc.init(b, &key.pk_seed[..n], &key.sk_seed[..p.sk_bytes()]);
    #[cfg(slh_bonsai)]
    if p.msg_mode == crate::MsgMode::Zip274 {
        hc.set_sk_prf(&key.sk_prf[..n]);
    }
    Ok(())
}

/// The key but PK.root into key (zero before), its hash context into hc.
fn keygen_key_into<B: Backend + ?Sized>(
    p: &Params,
    b: &B,
    seed: &[u8],
    key: &mut Key,
    hc: &mut HashCtx,
) -> Result<(), Error> {
    if !p.is_valid() {
        return Err(Error::InvalidParams);
    }
    let (n, sl) = (p.n(), p.sk_bytes());
    // SK.seed, SK.prf, PK.seed.
    let Some((sk, pk_seed)) = seed.split_at_checked(2 * sl) else {
        return Err(Error::BadLength);
    };
    if pk_seed.len() != n {
        return Err(Error::BadLength);
    }
    let (sk_seed, sk_prf) = sk.split_at(sl);
    // Only a set the build admits and a backend that names its function
    // family, before any call through the backend; the key records both,
    // and SK.prf as the seed holds it.
    key.bind(p, b, sk_prf)?;
    key.sk_seed[..sl].copy_from_slice(sk_seed);
    key.sk_prf[..sl].copy_from_slice(sk_prf);
    key.pk_seed[..n].copy_from_slice(pk_seed);
    key_ctx_into(p, b, key, hc)
}

/// The key but PK.root, and its hash context (`keygen_key`).
pub(crate) fn keygen_key<B: Backend + ?Sized>(
    p: &Params,
    b: &B,
    seed: &[u8],
) -> Result<(Key, HashCtx), Error> {
    let mut r = (Key::zero(), HashCtx::empty());
    keygen_key_into(p, b, seed, &mut r.0, &mut r.1)?;
    Ok(r)
}

pub(crate) fn keygen<B: Backend + ?Sized>(
    p: &Params,
    b: &B,
    seed: &[u8],
    top_cache: Option<&mut [u8]>,
) -> Result<Key, Error> {
    // top_cache_bytes: 0 for an invalid set, which keygen_key_into refuses.
    if top_cache
        .as_ref()
        .is_some_and(|c| c.len() < p.top_cache_bytes())
    {
        return Err(if p.is_valid() {
            Error::BufferTooSmall
        } else {
            Error::InvalidParams
        });
    }
    // Built in place: the key and the context are not moved.
    let mut key = Key::zero();
    let mut hc = HashCtx::empty();
    keygen_key_into(p, b, seed, &mut key, &mut hc)?;
    let (n, top) = (p.n(), p.d() - 1);
    let root = &mut key.pk_root[..n];
    layer_root(p, b, &hc, top, 0, 0, None, root, top_cache, None);
    Ok(key)
}
