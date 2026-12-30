//! The signer's core (`slh_sign.c`, `slh_wots.c`): trees (plain and
//! shuffled), WOTS and WOTS+C, FORS, positions, key generation and
//! verification, randomness for shuffles and random delays. Signing runs
//! through the steps (`steps.rs`).
//!
//! Every function is generic over `B: Backend + ?Sized` and
//! `P: Platform + ?Sized`: the fast build monomorphizes it (slots inlined),
//! the `small` build instantiates it once, for `dyn Backend` and
//! `dyn Platform`. Leaf callbacks are likewise closures (fast) or `dyn FnMut`
//! (small).

// Items some configurations leave unused (the default one uses them all).
#![cfg_attr(
    not(all(slh_unit_check, slh_harden_infect, slh_shuffle_fors)),
    allow(dead_code, unused_imports, unused_variables, unused_mut)
)]

use core::hint::black_box;

use crate::adrs::{Adrs, types};
use crate::config;
use crate::hash::{Backend, HashCtx, Stream, TreeOut, WotsParams};
use crate::msg::{Msg, h_msg};
use crate::params::Params;
use crate::platform::{Platform, fault_detected, rand_bits, rand_fill, shuffle, test_order};
use crate::util::{bits, wipe};
use crate::{Error, Key, MAX_D, MAX_DIGEST, MAX_N, MAX_TREE_H, MAX_WOTS_LEN};

// Leaf indices are u32 and shifted by tree heights.
const _: () = assert!(MAX_TREE_H < 32);

pub(crate) const WOTSC_MAX_TRIES: u32 = 1 << 20;
pub(crate) const R_MAX_TRIES: u32 = 1 << 16; // grinding R: pruned layers

/// A tree's leaves by index, what [`tree_build`] hashes (the C's leaf_fn
/// and its context).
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
// Random delays
// ---------------------------------------------------------------------------

/// 0 .. 2^k - 1 dummy F calls on random input, the output dropped
/// (`random-delays`; nothing otherwise).
#[inline]
pub(crate) fn jitter<B: Backend + ?Sized, P: Platform + ?Sized>(
    b: &B,
    hc: &HashCtx,
    plat: &mut P,
    k: u32,
) {
    if config::RANDOM_DELAYS {
        jitter_run(b, hc, plat, k);
    }
}

#[inline(never)]
fn jitter_run<B: Backend + ?Sized, P: Platform + ?Sized>(
    b: &B,
    hc: &HashCtx,
    plat: &mut P,
    k: u32,
) {
    let mut r = rand_bits(plat, k);
    if r == 0 {
        return;
    }
    let n = hc.n();
    let mut a = Adrs::of(b);
    a.set_type(types::WOTSC_ENCODE); // no FIPS 205 address type
    let mut input = [0u8; MAX_N];
    let mut out = [0u8; MAX_N];
    rand_fill(plat, &mut input, n);
    while r != 0 {
        r -= 1;
        a.set_word(3, r);
        b.thash(hc, &mut out[..n], &a, &input[..n]);
        core::hint::black_box(&out);
    }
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

/// Parts per level of the shuffled build's cut.
const CUT_BITS: u32 = 5;

/// A fresh random order of 0 .. count in order; false on a faulted draw
/// (counted), or without a platform (signing has one).
#[cfg_attr(slh_small, inline(never))]
fn fresh_order<P: Platform + ?Sized>(plat: Option<&mut P>, order: &mut [u8], count: usize) -> bool {
    let Some(plat) = plat else { return false };
    let ok = order
        .get_mut(..count)
        .is_some_and(|order| shuffle(plat, order));
    if !ok {
        fault_detected(plat);
    }
    ok
}

/// The bytes two nodes differ in, ORed into a word below 256: 0 only if
/// they agree over their whole length and the loop ran to its end.
#[cfg(slh_tree_recheck)]
#[inline(never)]
pub(crate) fn node_diff(x: &[u8], y: &[u8]) -> u32 {
    let n = x.len();
    let mut d = (n ^ y.len()) as u32;
    let mut i = 0usize;
    while *black_box(&i) < n {
        d |= u32::from(x[i] ^ y.get(i).copied().unwrap_or(!x[i]));
        i += 1;
    }
    let e = d | (*black_box(&i) ^ n) as u32;
    (e & 0xFF) | u32::from(e != 0)
}

/// What a shuffled build takes its parts from: a layer tree's leaves, a
/// FORS tree's subtrees. A trait object, so the build is one copy.
trait Parts<P: ?Sized> {
    /// The platform: the orders' RNG and the fault count.
    fn plat(&mut self) -> Option<&mut P>;
    /// The node at the parts' height over leaf index `at`, with the path's
    /// nodes inside it written by the part itself.
    fn part(&mut self, at: u32, out: &mut [u8]);
}

/// A tree built in the shuffled orders: its parts (with the platform), the
/// tree address and the path wanted above the parts (`auth` empty: none;
/// its first node is the one at height `leaf_h`). `leaf_h`: the height of
/// what a part gives (0: a leaf). `recheck` (`tree-recheck`): every level
/// hashed again.
struct Shuffled<'a, B: ?Sized, P: ?Sized> {
    b: &'a B,
    hc: &'a HashCtx,
    x: &'a mut (dyn Parts<P> + 'a),
    adrs: &'a mut Adrs,
    auth: &'a mut [u8],
    auth_leaf: u32,
    leaf_h: u32,
    #[cfg(slh_tree_recheck)]
    recheck: bool,
    /// The same address built another way, for the second hashes: built
    /// once and shared, one skipped store in it (the tree word left 0) gave
    /// a node and its second hash the same wrong address, and the verifier,
    /// which builds its own as the first is built, a third.
    #[cfg(slh_tree_recheck)]
    adrs2: &'a mut Adrs,
    /// What `part` was called for: how many, and the sum of their indices.
    #[cfg(slh_tree_recheck)]
    built: u32,
    #[cfg(slh_tree_recheck)]
    built_at: u32,
    /// What the second hashes found in any part of the tree (below 256).
    #[cfg(slh_tree_recheck)]
    diff: u32,
    /// Host tests: the kind of the part orders (`test_order`: 3 a layer
    /// tree, 5 a FORS tree), and the height of the call the repeat hooks
    /// act on (0: none).
    #[cfg(slh_test_hooks)]
    kind: u32,
    #[cfg(slh_test_hooks)]
    hook_h: u32,
}

impl<B: Backend + ?Sized, P: Platform + ?Sized> Shuffled<'_, B, P> {
    /// Root of the subtree of 2^height leaves from `first` (a multiple of
    /// 2^height), with auth's nodes inside it, in a random two-level order
    /// (Prest, Thillard): the subtree cut into 2^f parts (f <= 5) built in
    /// a random order, each the same way down to the leaves; then the cut's
    /// levels, each level's H calls in a random order too. False on a
    /// faulted order or a level that differs when hashed again (counted).
    ///
    /// Every level hashed again (`tree-recheck`, hardening.md H29): near
    /// the root a level has few parents (16, 8, 4, 2, 1), so its random
    /// order hides little. The same H call skipped, or its output wrong, in
    /// both passes lands on the same parent with probability 1/parents, and
    /// unless that parent lies above the signing leaf (1/parents again) the
    /// wrong node reaches the authentication path and the root alike: both
    /// passes agree, the final verification climbs the released path to the
    /// same root, and the layer above signs a foreign root (the grafting
    /// route). That was 1/4 an attempt one level below the root, then 3/16,
    /// 7/64 and 15/256, for two faults and nothing counted on a success
    /// (gaps.md G31). Now, once a level's parents are written, each is
    /// hashed again from its two children: in index order, through its own
    /// call, into a poisoned scratch node, and compared with the parent
    /// where the next level (or, for the root, the caller) reads it; the
    /// path's sibling is compared where it was copied to. A difference
    /// refuses and counts, and goes into the root by value, so a skipped
    /// verdict leaves a root the released path does not lead to (the final
    /// verification refuses it). A wrong inner node then takes two faults a
    /// pass, four in all, at every level and in every part. The root is
    /// hashed into its place: a copy of it, skipped in both passes, left
    /// what the buffer held. What the orders still decide is a wrong leaf,
    /// the same in both passes with probability 2^-height: the shuffle's
    /// limit, not this check's. The top layer is left out (its root is
    /// compared with PK.root). Cost: 2^height - 1 H calls a tree.
    fn tree(&mut self, root: &mut [u8], height: u32, first: u32) -> bool {
        let n = self.hc.n();
        // (`all` below: the whole tree, and that every part of it was
        // built.)
        // The levels above what a part gives.
        let f = height.saturating_sub(self.leaf_h).min(CUT_BITS);
        let sub = height - f;
        if f == 0 || root.len() != n {
            return false; // no level to hash the root: not a tree
        }
        // The cut's nodes, a level's parents and an order: one buffer,
        // zeroed and wiped in one call each.
        const NODES: usize = (1 << CUT_BITS) * MAX_N;
        const UP: usize = (1 << (CUT_BITS - 1)) * MAX_N;
        let mut buf = [0u8; NODES + UP + (1 << CUT_BITS)];
        let (nodes, rest) = buf.split_at_mut(NODES);
        let (up, order) = rest.split_at_mut(UP);
        // The parts' nodes start as a fresh random value. A part never
        // built (its call skipped, its levels cut short) left the buffer's
        // zeros, the same in both passes whenever they built the same part
        // there, 1 in 32 (not the 2^-height of a leaf). It leaves another
        // value in each pass now, which the passes' comparison refuses.
        #[cfg(slh_tree_recheck)]
        if let Some(plat) = self.x.plat() {
            let fresh = plat.rand32().to_le_bytes();
            for (i, x) in nodes.iter_mut().take((n << f).min(NODES)).enumerate() {
                *x = fresh[i & 3];
            }
        }
        // A level's parents go into the other buffer, which then holds the
        // level (`flip`): each parent is written only by its own H call, in
        // the level's random order. The level was copied from one buffer to
        // the other, in index order at a fixed point after the H calls, the
        // same in both passes: one skipped store there left a stale node
        // that only the authentication path carries, both passes and the
        // final verification agreed on a wrong root, and the layer above
        // signed it (hardening.md H21, route A).
        let mut flip = false;
        // The path's leaf within this subtree, if it is here and a path is
        // wanted.
        let rel = self.auth_leaf.wrapping_sub(first);
        let path = rel >> height == 0 && !self.auth.is_empty();
        // The levels hashed again: what differed (below 256).
        #[cfg(slh_tree_recheck)]
        let mut diff = 0u32;
        // Round 0: the parts, each into its node of the cut. Round l + 1:
        // level l of the cut, each pair of nodes into its parent in `up`
        // (the last level's one parent, the root, into its place).
        let mut round = 0;
        let mut count = 1usize << f;
        let ok = loop {
            let level = sub + round;
            // The path's sibling among this level's 2 count nodes, and its
            // place in the path.
            let (sib, at) = if round != 0 {
                (
                    ((rel >> (level - 1)) ^ 1) as usize % (1 << CUT_BITS) * n,
                    (level - 1).wrapping_sub(self.leaf_h) as usize * n,
                )
            } else {
                (0, 0)
            };
            if round != 0 {
                let cur: &[u8] = if flip { &*up } else { &*nodes };
                if path
                    && let Some(a) = self.auth.get_mut(at..at + n)
                    && let Some(x) = cur.get(sib..sib + n)
                {
                    a.copy_from_slice(x);
                }
                self.adrs.set_word(2, level);
            }
            if !fresh_order(self.x.plat(), order, count) {
                break false;
            }
            #[cfg(slh_test_hooks)]
            if round == 0
                && let Some(plat) = self.x.plat()
            {
                test_order(plat, self.kind, &mut order[..count]);
            }
            // Host tests (repeat bits 8, 128, 256), at the first cut
            // level of the hooked tree's outermost call, a fixed point of
            // every computation: the parent a hook acted on (count: none).
            #[cfg(slh_test_hooks)]
            let at_hook = round == 1 && height == self.hook_h;
            #[cfg(slh_test_hooks)]
            let mut hooked = count;
            let mut done = 0u32;
            // `_c`: the H call's place in the level's order (the test hooks').
            #[cfg_attr(not(slh_test_hooks), allow(clippy::unused_enumerate_index))]
            for (_c, &o) in order.iter().take(count).enumerate() {
                let k = usize::from(o);
                // Each one once, and only this subtree's.
                if k >= count || (done >> k) & 1 != 0 {
                    if let Some(plat) = self.x.plat() {
                        fault_detected(plat);
                    }
                    break;
                }
                if round == 0 {
                    #[allow(unused_mut)]
                    let mut at = first + ((k as u32) << sub);
                    // Host tests, the first part the hooked tree's
                    // outermost call builds, at a fixed point of every
                    // computation: never built (repeat bit 32768: its node
                    // keeps what the buffer held), or built from its
                    // neighbour's leaves (65536).
                    #[cfg(slh_test_hooks)]
                    if height == self.hook_h && _c == 0 {
                        if test_repeat(32768) {
                            done |= 1 << k;
                            continue;
                        }
                        if test_repeat(65536) {
                            at = first + (((k as u32) ^ 1) << sub);
                        }
                    }
                    let node = &mut nodes[k * n..k * n + n];
                    if sub == self.leaf_h {
                        #[cfg(slh_tree_recheck)]
                        {
                            self.built = self.built.wrapping_add(1);
                            self.built_at = self.built_at.wrapping_add(at);
                        }
                        self.x.part(at, node);
                    } else if !self.tree(node, sub, at) {
                        break;
                    }
                } else {
                    self.adrs.set_word(3, (first >> level) + k as u32);
                    let (cur, nxt): (&[u8], &mut [u8]) = if flip {
                        (&*up, &mut *nodes)
                    } else {
                        (&*nodes, &mut *up)
                    };
                    let pair = &cur[2 * k * n..2 * k * n + 2 * n];
                    let mut lost = [0u8; MAX_N];
                    // Host tests (repeat bit 8): the store of the level's
                    // first H call skipped.
                    #[cfg(slh_test_hooks)]
                    let skip = at_hook && _c == 0 && test_repeat(8);
                    #[cfg(not(slh_test_hooks))]
                    let skip = false;
                    let parent = if skip {
                        &mut lost[..n]
                    } else if count == 1 {
                        &mut *root
                    } else {
                        &mut nxt[k * n..k * n + n]
                    };
                    self.b.thash(self.hc, parent, self.adrs, pair);
                    // Host tests (repeat bit 128): that call's output
                    // wrong.
                    #[cfg(slh_test_hooks)]
                    if at_hook && _c == 0 && test_repeat(128) {
                        parent[0] ^= 1;
                        hooked = k;
                    }
                }
                done |= 1 << k;
            }
            // Every one done (count >= 1): no fault above, none skipped.
            // A loop left early is a fault too: counted (twice at most,
            // where an order's fault above counted already).
            if done != u32::MAX >> (32 - count as u32) {
                if let Some(plat) = self.x.plat() {
                    fault_detected(plat);
                }
                break false;
            }
            #[cfg(slh_tree_recheck)]
            if round != 0 && self.recheck {
                let (cur, nxt): (&[u8], &[u8]) = if flip {
                    (&*up, &*nodes)
                } else {
                    (&*nodes, &*up)
                };
                let mut again = [0u8; MAX_N];
                let mut k = 0usize;
                while *black_box(&k) < count {
                    // Poisoned: a skipped call leaves no node.
                    again.fill(0xE7);
                    self.adrs2.set_word(2, level);
                    self.adrs2.set_word(3, (first >> level) + k as u32);
                    self.b.thash(
                        self.hc,
                        &mut again[..n],
                        self.adrs2,
                        &cur[2 * k * n..2 * k * n + 2 * n],
                    );
                    // Host tests (repeat bit 256): the second hash of
                    // the hooked parent wrong alike.
                    #[cfg(slh_test_hooks)]
                    if k == hooked && test_repeat(256) {
                        again[0] ^= 1;
                    }
                    let stored: &[u8] = if count == 1 {
                        &*root
                    } else {
                        &nxt[k * n..k * n + n]
                    };
                    diff |= node_diff(&again[..n], stored);
                    k += 1;
                }
                // The loop ran to its end.
                diff |= u32::from(*black_box(&k) != count);
                if path {
                    diff |= match (self.auth.get(at..at + n), cur.get(sib..sib + n)) {
                        (Some(a), Some(x)) => node_diff(a, x),
                        _ => 1,
                    };
                }
                wipe(&mut again);
            }
            #[cfg(slh_test_hooks)]
            let _ = hooked;
            if round != 0 {
                flip = !flip;
            }
            if round == f {
                break true;
            }
            round += 1;
            count >>= 1;
        };
        #[cfg(slh_tree_recheck)]
        let ok = {
            let differs = ok && diff != 0;
            if differs && let Some(plat) = self.x.plat() {
                fault_detected(plat);
            }
            // By value too (diff < 256): past a skipped branch above, the
            // root is not the one the path leads to. A part's root off the
            // signing path is wrong already and reaches path and root
            // alike, so the difference also goes up to the whole tree's
            // root (`all`).
            root[0] ^= diff as u8;
            self.diff |= diff;
            ok && !differs
        };
        wipe(&mut buf);
        ok
    }

    /// A whole shuffled tree ([`Shuffled::tree`]), and that every leaf
    /// (FORS: every subtree) of it was built, once each: their count and
    /// the sum of their indices. A part built from another part's leaves
    /// (its first index wrong) is a valid subtree in the wrong place, the
    /// same in both passes 1 time in 32, and hashing its parents twice
    /// agrees with it; the sum does not. False (counted) otherwise, the
    /// root spoiled.
    fn all(&mut self, root: &mut [u8], height: u32, first: u32) -> bool {
        #[cfg(slh_tree_recheck)]
        {
            self.built = 0;
            self.built_at = 0;
            self.diff = 0;
        }
        #[allow(unused_mut)]
        let mut ok = self.tree(root, height, first);
        #[cfg(slh_tree_recheck)]
        {
            let cnt = 1u32 << height.saturating_sub(self.leaf_h).min(31);
            let sum = cnt
                .wrapping_mul(first)
                .wrapping_add(((u64::from(cnt) * u64::from(cnt - 1) / 2) << self.leaf_h) as u32);
            let d = (self.built ^ cnt) | (self.built_at ^ sum) | self.diff;
            if let Some(x) = root.first_mut() {
                *x ^= (d | d >> 8 | d >> 16 | d >> 24) as u8;
            }
            if ok && d != 0 {
                if let Some(plat) = self.x.plat() {
                    fault_detected(plat);
                }
                ok = false;
            }
        }
        ok
    }
}

/// Root from a node at leaf, climbing the path's levels (auth: a node per
/// level).
fn climb<B: Backend + ?Sized>(
    b: &B,
    hc: &HashCtx,
    node: &mut [u8],
    leaf: u32,
    auth: &[u8],
    adrs: &mut Adrs,
    offset: u32,
) {
    let n = hc.n();
    let mut pair = [0u8; 2 * MAX_N];
    let mut idx = leaf;
    for (z, a) in auth.chunks_exact(n).enumerate() {
        let (left, right) = pair[..2 * n].split_at_mut(n);
        let (mine, other) = if idx & 1 != 0 {
            (right, left)
        } else {
            (left, right)
        };
        mine.copy_from_slice(node);
        other.copy_from_slice(a);
        idx >>= 1;
        tree_node(b, hc, node, &pair[..2 * n], adrs, z as u32 + 1, offset, idx);
    }
}

/// The first len bytes of input, taken off it; None if it is shorter.
#[inline]
/// The masked release's keystream (`mask-output`, the C's
/// `SLH_MASK_OUTPUT`): block b of a key is SHA-256(key || b), b the block of
/// the byte's offset in the signature (not its address or the order of
/// writing: the FORS units are shuffled and the caller may move its buffer
/// between steps). `f(i, k)` gets byte i's keystream byte k for the offsets
/// off..off + len. The block buffer starts as `poison`, a value each caller
/// picks apart from the others', so that a skipped block computation in two
/// calls does not agree.
#[cfg_attr(not(slh_mask_output), allow(dead_code))]
pub(crate) fn mask_apply(
    key: &[u8; 32],
    off: usize,
    len: usize,
    poison: u8,
    mut f: impl FnMut(usize, u8),
) {
    let mut ks = [poison; 32];
    let mut blk = usize::MAX;
    for i in 0..len {
        let o = off + i;
        if o / 32 != blk {
            blk = o / 32;
            let mut h = crate::hash::sha256::Sha256::new();
            h.update(key);
            h.update(&(blk as u32).to_be_bytes());
            h.finalize_into(&mut ks);
        }
        f(i, ks[o % 32]);
    }
    wipe(&mut ks);
}

/// A key from a base key, a value and an error word: SHA-256(base || x ||
/// e, big-endian). The mask's key takes e = 0; the release's takes the
/// errors the final check found, so any of them makes it another key.
#[cfg_attr(not(slh_mask_output), allow(dead_code))]
pub(crate) fn mask_key(base: &[u8; 32], x: &[u8], e: u32) -> [u8; 32] {
    let mut h = crate::hash::sha256::Sha256::new();
    h.update(base);
    h.update(x);
    h.update(&e.to_be_bytes());
    let mut k = [0u8; 32];
    h.finalize_into(&mut k);
    k
}

/// A masked release's final verification reads the signature through the
/// keystream: its key, and a buffer for one part at a time.
pub(crate) struct Unmask<'u> {
    pub(crate) key: &'u [u8; 32],
    pub(crate) buf: &'u mut [u8],
}

/// The signature as the verifier reads it, part by part: in place, or
/// unmasked into the buffer, each part used before the next is read.
struct SigReader<'s, 'u> {
    sig: &'s [u8],
    off: usize,
    um: Option<Unmask<'u>>,
}

impl SigReader<'_, '_> {
    fn take(&mut self, len: usize) -> Option<&[u8]> {
        let off = self.off;
        let part = self.sig.get(off..off.checked_add(len)?)?;
        self.off = off + len;
        match &mut self.um {
            None => Some(part),
            Some(u) => {
                let buf = u.buf.get_mut(..len)?;
                mask_apply(u.key, off, len, 0xA3, |i, k| buf[i] = part[i] ^ k);
                Some(buf)
            }
        }
    }
}

#[allow(dead_code)]
fn take<'a>(input: &mut &'a [u8], len: usize) -> Option<&'a [u8]> {
    let (head, rest) = input.split_at_checked(len)?;
    *input = rest;
    Some(head)
}

// ---------------------------------------------------------------------------
// WOTS and WOTS+C
// ---------------------------------------------------------------------------

/// Another type for an address of the same layer, tree and key pair
/// (words 2 and 3 cleared).
#[inline(never)]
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
/// slots (the firmware's HASH-only image, as the C's `SLH_GENERIC_WOTS`).
pub(crate) const DECLINED_GENERIC: bool = MAX_WOTS_LEN > 35;

/// The same for the whole-tree FORS slot: the HASH backend's declines a
/// tree higher than its stack of 24 nodes.
const FORS_DECLINED_GENERIC: bool = MAX_TREE_H > 24;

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
    let mut i = p.first();
    for _ in 0..len {
        let node = &mut tops[i * n..i * n + n];
        if !bulk {
            sk.set_word(2, i as u32);
            prf(b, hc, node, &sk);
        }
        a.set_word(2, i as u32);
        chain(b, hc, node, &a, 0, u32::from(p.w) - 1);
        i = p.next(i);
    }
    let mut st = Stream::default();
    b.t_begin(&mut st, hc, &pk);
    b.t_absorb(&mut st, &tops[..len * n]);
    b.t_finish(&mut st, out);
    wipe(&mut tops);
    ps.wipe();
}

/// Host tests: the same fault in every computation of a signature (both
/// passes and the verifier), as a fault whose result depends only on its
/// inputs repeats (tests/repeat.rs; test_slh_sign.c's slh_test_repeat):
/// bit 1 the first nonzero checksum digit left 0 (wots_digits), bit 2
/// layer 1's leaf left 0 (parse_positions, a skipped store).
/// [`TEST_REPEAT_HITS`]: the bits whose hooks changed something. Global:
/// a test binary that sets it runs nothing else alongside.
#[cfg(slh_test_hooks)]
pub static TEST_REPEAT: core::sync::atomic::AtomicU32 = core::sync::atomic::AtomicU32::new(0);
/// The bits of [`TEST_REPEAT`] whose hooks acted.
#[cfg(slh_test_hooks)]
pub static TEST_REPEAT_HITS: core::sync::atomic::AtomicU32 = core::sync::atomic::AtomicU32::new(0);

/// Whether the repeated-fault hook `bit` is on (a selector: not marked).
#[cfg(slh_test_hooks)]
pub(crate) fn test_repeat_on(bit: u32) -> bool {
    TEST_REPEAT.load(core::sync::atomic::Ordering::Relaxed) & bit != 0
}

/// Host tests: set by a pass's first FORS unit (steps.rs), for that tree.
#[cfg(slh_test_hooks)]
pub(crate) static TEST_FORS_FIRST: core::sync::atomic::AtomicBool =
    core::sync::atomic::AtomicBool::new(false);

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

/// The digits decoded a second, different way: one bit at a time from src
/// (msg for WOTS, the encoding for WOTS+C, from bit off), the checksum's
/// digits from the sum (WOTS) or the sum checked (WOTS+C). 0 when they
/// agree with digits. As the C signer's `digits_diff`: the digits are
/// derived at a fixed point of each layer unit in both passes and again by
/// the verifier, so a fault whose result depends only on its inputs (a loop
/// cut short) repeats in all three; with this check each needs a second
/// fault.
pub(crate) fn digits_diff(p: &Params, src: &[u8], off: usize, digits: &[u8; MAX_WOTS_LEN]) -> u32 {
    let (lw, len) = (p.log2_w(), p.wots_len().min(MAX_WOTS_LEN));
    let w1 = u32::from(p.wots.w) - 1;
    let m = if p.wotsc() {
        len
    } else {
        (8 * p.n() / lw).min(len)
    };
    let (mut d, mut sum) = (0u32, 0u32);
    // WOTS+C: the leading bits before off must be zero too (hardening.md
    // H25): decoded once, a zero test skipped in both passes and the
    // verifier signed a counter below the first acceptable one with another
    // digit vector, and the first-counter scan passed it.
    if p.wotsc() {
        d |= bits_slow(src, 0, off) as u32;
    }
    let mut i = 0;
    while black_box(i) < m {
        let v = bits_slow(src, off + i * lw, lw) as u32;
        d |= v ^ u32::from(digits[i]);
        sum = sum.wrapping_add(if p.wotsc() { v } else { w1 - v });
        i += 1;
    }
    d |= (i ^ m) as u32; // the loop ran to its end
    if p.wotsc() {
        return d | (sum ^ u32::from(p.wotsc_sum));
    }
    let len2 = len - m;
    let mut k = 0;
    while black_box(k) < len2 {
        d |= ((sum >> ((len2 - 1 - k) * lw)) & w1) ^ u32::from(digits[m + k]);
        k += 1;
    }
    d | (k ^ len2) as u32
}

/// Host tests: the value a WOTS+C encoding of the bottom layer's key
/// hashes, as a copy that did not happen leaves it (zeros): repeat bit
/// 131072 in the search and in the verifier's first hash, 262144 in the
/// second hash of each (hardening.md H32).
#[cfg(slh_test_hooks)]
fn wotsc_value(msg: &[u8], layer: u32, bit: u32) -> &[u8] {
    static NONE: [u8; MAX_N] = [0; MAX_N];
    if layer == 0 && test_repeat(bit) {
        &NONE[..msg.len()]
    } else {
        msg
    }
}

#[cfg(not(slh_test_hooks))]
#[inline(always)]
fn wotsc_value(msg: &[u8], _layer: u32, _bit: u32) -> &[u8] {
    msg
}

/// The WOTS+C encoding of `msg` under key (layer, tree, keypair) at counter
/// `c`, from an input and an address of its own: nothing kept between
/// counters. The verifier's hash, and the second hash of an encoding the
/// search or the verifier accepted (`decode-twice`).
///
/// Why a second hash: the search ([`wots_digits`]) and the verifier each
/// copied the value once into the encoding's input. That copy not made in
/// pass 1, pass 2 and the verifier left all three agreeing on a counter and
/// a digit vector that do not depend on the value: the key signed a second
/// digit vector, three faults at the start of a unit, where no order moves
/// them (hardening.md H32; the second decoding reads the encoding, not
/// the value). The second hash copies the value by another call into a buffer
/// with another poison, so a copy missing in both gives two encodings, and
/// [`digits_diff`] refuses: six faults.
#[inline(never)]
#[allow(clippy::too_many_arguments)]
fn wotsc_enc<B: Backend + ?Sized>(
    p: &Params,
    b: &B,
    hc: &HashCtx,
    layer: u32,
    tree: u64,
    keypair: u32,
    msg: &[u8],
    c: u32,
    poison: u8,
    enc: &mut [u8; MAX_N],
) {
    let n = p.n();
    #[cfg(slh_bonsai)]
    if p.msg_mode == crate::MsgMode::Zip274 {
        crate::msg::ZipDigits::new(hc, layer, tree, keypair, msg).hash(c, enc);
        return;
    }
    let a = wots_adrs(b, types::WOTSC_ENCODE, layer, tree, keypair);
    let mut input = [poison; MAX_N + 4];
    input[..n].copy_from_slice(&msg[..n]);
    input[n..n + 4].copy_from_slice(&c.to_be_bytes());
    b.thash(hc, &mut enc[..n], &a, &input[..n + 4]);
}

/// What the digits of an accepted WOTS+C encoding differ by from those of
/// the encoding hashed again ([`wotsc_enc`]): 0 when they agree.
#[allow(clippy::too_many_arguments)]
fn wotsc_again<B: Backend + ?Sized>(
    p: &Params,
    b: &B,
    hc: &HashCtx,
    layer: u32,
    tree: u64,
    keypair: u32,
    msg: &[u8],
    c: u32,
    digits: &[u8; MAX_WOTS_LEN],
) -> u32 {
    if !config::DECODE_TWICE {
        return 0;
    }
    // Poisoned: a skipped call leaves no encoding.
    let mut again = [0x2Cu8; MAX_N];
    let v = wotsc_value(msg, layer, 262144);
    wotsc_enc(p, b, hc, layer, tree, keypair, v, c, 0xB4, &mut again);
    digits_diff(p, &again, usize::from(p.wotsc_zero), digits)
}

/// Chain lengths for msg. WOTS: base-w digits and checksum, as FIPS 205.
/// WOTS+C: grinds a counter until the encoding's leading bits are zero and
/// its digits sum to the target. The counter (0 for plain WOTS);
/// `Error::Grinding` if grinding gave up; `Error::Fault` if the digits read
/// a second way differ ([`digits_diff`]: the caller counts it), for WOTS+C
/// too, as the C refuses: trying the next counter instead turned a fault in
/// either decoding into a signature at another counter, uncounted.
#[allow(clippy::too_many_arguments)]
pub(crate) fn wots_digits<B: Backend + ?Sized>(
    p: &Params,
    b: &B,
    hc: &HashCtx,
    layer: u32,
    tree: u64,
    keypair: u32,
    msg: &[u8],
    digits: &mut [u8; MAX_WOTS_LEN],
) -> Result<u32, Error> {
    let (n, lw, len) = (p.n(), p.log2_w(), p.wots_len());
    if !p.wotsc() {
        // len1 digits of the message, then the checksum's (a fault: not a
        // valid set's lengths).
        let (md, cd) = digits
            .get_mut(..len)
            .and_then(|d| d.split_at_mut_checked(8 * n / lw))
            .ok_or(Error::Fault)?;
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
        return if !config::DECODE_TWICE || digits_diff(p, msg, 0, digits) == 0 {
            Ok(0)
        } else {
            Err(Error::Fault)
        };
    }
    let a = wots_adrs(b, types::WOTSC_ENCODE, layer, tree, keypair);
    let v = wotsc_value(msg, layer, 131072);
    let mut input = [0u8; MAX_N + 4];
    input[..n].copy_from_slice(v);
    let mut enc = [0u8; MAX_N];
    #[cfg(slh_bonsai)]
    let mut zip = (p.msg_mode == crate::MsgMode::Zip274)
        .then(|| crate::msg::ZipDigits::new(hc, layer, tree, keypair, v));
    #[cfg(slh_test_hooks)]
    let mut passed_over = false;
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
        match wotsc_encode(p, &enc, digits) {
            // Host tests (repeat bit 32): the key's first acceptable counter
            // passed over in every pass, a later one taken (hardening.md H23).
            #[cfg(slh_test_hooks)]
            Some(true) if !passed_over && test_repeat(32) => passed_over = true,
            // Decoded a second way (wotsc_encode), and from the encoding
            // hashed again.
            Some(true) => {
                let d = wotsc_again(p, b, hc, layer, tree, keypair, msg, c, digits);
                return if d == 0 { Ok(c) } else { Err(Error::Fault) };
            }
            Some(false) => {}
            None => return Err(Error::Fault),
        }
    }
    Err(Error::Grinding)
}

/// WOTS+C digits from the encoding: whether it is acceptable, or None if
/// its digits sum to the target but read a second way differ (a fault).
fn wotsc_encode(p: &Params, enc: &[u8], digits: &mut [u8; MAX_WOTS_LEN]) -> Option<bool> {
    let (lw, zero) = (p.log2_w(), usize::from(p.wotsc_zero));
    // Host tests (repeat bit 64): the zero test skipped, in the search and
    // the verifier (both come here).
    #[cfg(slh_test_hooks)]
    let skipped = TEST_REPEAT.load(core::sync::atomic::Ordering::Relaxed) & 64 != 0;
    #[cfg(not(slh_test_hooks))]
    let skipped = false;
    if zero != 0 && bits(enc, 0, zero) != 0 && !skipped {
        return Some(false);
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
        return Some(false);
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
    (!config::DECODE_TWICE || digits_diff(p, enc, zero, digits) == 0).then_some(true)
}

/// 0 when the WOTS+C encoding `enc` is acceptable (its first `wotsc_zero`
/// bits zero, its digits summing to `wotsc_sum`), all ones otherwise.
/// Written apart from the search's test ([`wotsc_encode`]) so that one fault
/// does not repeat in both: one bit at a time, each weighted by its place in
/// its digit, no digits, no branch on the encoding.
#[cfg(slh_wotsc_first)]
pub(crate) fn wotsc_reject_mask(p: &Params, enc: &[u8]) -> u32 {
    let (lw, zero) = (p.log2_w(), usize::from(p.wotsc_zero));
    let bit = |b: usize| u32::from(enc.get(b / 8).copied().unwrap_or(0xFF) >> (7 - b % 8)) & 1;
    let mut z = 0u32;
    for b in 0..zero {
        z |= bit(b);
    }
    let mut sum = 0u32;
    for i in 0..p.wots_len() * lw {
        sum += bit(zero + i) << (lw - 1 - i % lw);
    }
    let d = z | (sum ^ u32::from(p.wotsc_sum));
    0u32.wrapping_sub((d | d.wrapping_neg()) >> 31)
}

/// Nonzero when a counter below `c` is acceptable for the key (layer, tree,
/// keypair) and message `msg`, or `c` is past the search's limit: the
/// signer takes the first acceptable counter, so such a signature is not
/// its own (hardening.md H23). `msg` and `c` are the values the verification
/// itself read and goes on to use. A loop cut short is caught by its count.
#[cfg(slh_wotsc_first)]
#[allow(clippy::too_many_arguments)]
pub(crate) fn wotsc_not_first<B: Backend + ?Sized>(
    p: &Params,
    b: &B,
    hc: &HashCtx,
    layer: u32,
    tree: u64,
    keypair: u32,
    msg: &[u8],
    c: u32,
) -> u32 {
    if c >= WOTSC_MAX_TRIES {
        return 1;
    }
    let n = p.n();
    let mut enc = [0u8; MAX_N];
    #[cfg(slh_bonsai)]
    let mut zip = (p.msg_mode == crate::MsgMode::Zip274)
        .then(|| crate::msg::ZipDigits::new(hc, layer, tree, keypair, msg));
    let a = wots_adrs(b, types::WOTSC_ENCODE, layer, tree, keypair);
    let mut input = [0u8; MAX_N + 4];
    input[..n].copy_from_slice(&msg[..n]);
    let mut found = 0u32;
    let mut i = 0u32;
    while core::hint::black_box(i) < c {
        #[cfg(slh_bonsai)]
        let zipped = if let Some(z) = zip.as_mut() {
            z.hash(i, &mut enc);
            true
        } else {
            false
        };
        #[cfg(not(slh_bonsai))]
        let zipped = false;
        if !zipped {
            input[n..n + 4].copy_from_slice(&i.to_be_bytes());
            b.thash(hc, &mut enc[..n], &a, &input[..n + 4]);
        }
        found |= !wotsc_reject_mask(p, &enc);
        i += 1;
    }
    found | (core::hint::black_box(i) ^ c)
}

/// Signs msg with key pair (layer, tree, keypair); sig gets [counter] and
/// the chain values, the chains in a fresh order (`shuffle-wots`; bulk
/// secrets come from one stream: in order). Err: grinding gave up, or a
/// faulted order (counted).
#[allow(clippy::too_many_arguments)]
pub(crate) fn wots_sign<B: Backend + ?Sized, P: Platform + ?Sized>(
    p: &Params,
    b: &B,
    hc: &HashCtx,
    plat: &mut P,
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
    let ctr = match wots_digits(p, b, hc, layer, tree, keypair, msg, &mut digits) {
        Ok(c) => c,
        Err(Error::Fault) => {
            // The digits read a second way differ: a fault.
            fault_detected(plat);
            return Err(Error::Fault);
        }
        Err(e) => return Err(e),
    };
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
    // The chains in a fresh order, each checked at use (in range, not yet
    // done): a faulted order fails before it reads a digit or writes a chain
    // outside the signature, and cannot leave a chain unwritten.
    let shuffled = config::SHUFFLE_WOTS && !bulk;
    let mut order = [0u8; MAX_WOTS_LEN];
    let mut done = [0u32; MAX_WOTS_LEN.div_ceil(32)];
    if shuffled {
        if !fresh_order(Some(&mut *plat), &mut order, len) {
            return Err(Error::Fault);
        }
        test_order(plat, 2, &mut order[..len]);
    }
    // Each chain from its secret in a local buffer: only the value at the
    // digit reaches sig.
    let mut v = [0u8; MAX_N];
    let v = &mut v[..n];
    let mut r = Ok(());
    for (c, &o) in order[..len].iter().enumerate() {
        let mut i = c;
        if shuffled {
            i = usize::from(o);
            if i >= len || (done[i / 32] >> (i % 32)) & 1 != 0 {
                fault_detected(plat);
                r = Err(Error::Fault);
                break;
            }
            done[i / 32] |= 1 << (i % 32);
        }
        if bulk {
            b.prf_next(&mut ps, v);
        } else {
            sk.set_word(2, i as u32);
            prf(b, hc, v, &sk);
        }
        a.set_word(2, i as u32);
        jitter(b, hc, plat, 1);
        chain(b, hc, v, &a, 0, u32::from(digits[i]));
        chains[i * n..i * n + n].copy_from_slice(v);
    }
    wipe(v);
    if bulk {
        ps.wipe();
    }
    r
}

/// WOTS chain i's value at its digit, as wots_sign computes each, from its
/// secret in a local buffer (the part-by-part modes).
#[cfg(slh_parts)]
#[allow(clippy::too_many_arguments)]
pub(crate) fn wots_chain<B: Backend + ?Sized, P: Platform + ?Sized>(
    p: &Params,
    b: &B,
    hc: &HashCtx,
    plat: &mut P,
    layer: u32,
    tree: u64,
    keypair: u32,
    i: usize,
    digit: u8,
    out: &mut [u8],
) {
    let n = p.n();
    let mut sk = wots_adrs(b, types::WOTS_PRF, layer, tree, keypair);
    let mut a = wots_adrs(b, types::WOTS_HASH, layer, tree, keypair);
    let mut v = [0u8; MAX_N];
    if p.bulk() && b.has_prf_stream() {
        // Bulk secrets come from one stream: chain i's is its output i.
        let mut ps = Stream::default();
        b.prf_begin(&mut ps, hc, &sk);
        for _ in 0..=i {
            b.prf_next(&mut ps, &mut v[..n]);
        }
        ps.wipe();
    } else {
        sk.set_word(2, i as u32);
        prf(b, hc, &mut v[..n], &sk);
    }
    a.set_word(2, i as u32);
    jitter(b, hc, plat, 1);
    chain(b, hc, &mut v[..n], &a, 0, u32::from(digit));
    out[..n].copy_from_slice(&v[..n]);
    wipe(&mut v);
}

/// The leaf (WOTS public key) that sig commits the message in `node` to,
/// into `node`; false for a WOTS+C counter whose encoding is not
/// acceptable, or with `first` (the signer's own final verification) not
/// the first acceptable one ([`wotsc_not_first`]). sig: [counter], then the
/// chain values. `a` is left as the address of the tree's nodes (TREE).
#[allow(clippy::too_many_arguments)]
fn wots_pk_from_sig<B: Backend + ?Sized>(
    p: &Params,
    b: &B,
    hc: &HashCtx,
    layer: u32,
    tree: u64,
    keypair: u32,
    node: &mut [u8],
    sig: &[u8],
    a: &mut Adrs,
    first: bool,
) -> bool {
    let n = p.n();
    #[cfg(not(slh_wotsc_first))]
    let _ = first;
    let mut digits = [0u8; MAX_WOTS_LEN];
    let chains = if !p.wotsc() {
        if wots_digits(p, b, hc, layer, tree, keypair, node, &mut digits).is_err() {
            return false;
        }
        sig
    } else {
        // The encoding at the signed counter only.
        let Some((ctr, chains)) = sig.split_first_chunk::<4>() else {
            return false;
        };
        let c = u32::from_be_bytes(*ctr);
        let mut enc = [0u8; MAX_N];
        let v = wotsc_value(node, layer, 131072);
        wotsc_enc(p, b, hc, layer, tree, keypair, v, c, 0x3D, &mut enc);
        // Not acceptable, or its digits read a second way or from the
        // encoding hashed again differ: rejected (the final check counts a
        // verification that fails).
        if wotsc_encode(p, &enc, &mut digits) != Some(true)
            || wotsc_again(p, b, hc, layer, tree, keypair, node, c, &digits) != 0
        {
            return false;
        }
        #[cfg(slh_wotsc_first)]
        if first && wotsc_not_first(p, b, hc, layer, tree, keypair, node, c) != 0 {
            return false;
        }
        chains
    };
    *a = wots_adrs(b, types::WOTS_PK, layer, tree, keypair);
    let mut st = Stream::default();
    b.t_begin(&mut st, hc, a);
    retype(a, types::WOTS_HASH, keypair);
    let w1 = u32::from(p.wots.w) - 1;
    // A chain per value of sig (wots_len of them), each from its digit.
    for (i, (c, &d)) in chains.chunks_exact(n).zip(&digits).enumerate() {
        a.set_word(2, i as u32);
        node.copy_from_slice(c);
        chain(b, hc, node, a, u32::from(d), w1 - u32::from(d));
        b.t_absorb(&mut st, node);
    }
    b.t_finish(&mut st, node);
    retype(a, types::TREE, 0);
    true
}

// ---------------------------------------------------------------------------
// Hypertree layers
// ---------------------------------------------------------------------------

/// A random cyclic order of a key's chains (Prest, Thillard): a uniform
/// start and a stride coprime to len. One RNG word per leaf.
fn chain_order<P: Platform + ?Sized>(plat: &mut P, w: &mut WotsParams) {
    let len = u32::from(w.len);
    if len < 2 {
        return;
    }
    let gcd = |mut a: u32, mut b: u32| {
        while b != 0 {
            (a, b) = (b, a % b);
        }
        a
    };
    let r = rand_bits(plat, 16);
    let q = rand_bits(plat, 16);
    let mut stride = 1 + ((q * (len - 1)) >> 16);
    while gcd(stride, len) != 1 {
        stride = if stride + 1 < len { stride + 1 } else { 1 };
    }
    w.start = ((r * len) >> 16) as u8;
    w.stride = stride as u8;
    #[cfg(slh_test_hooks)]
    {
        let h = &mut plat.state().hooks;
        if h.stride_at != 0 {
            h.stride_at -= 1;
            if h.stride_at == 0 {
                w.stride = (2..len).find(|&s| gcd(s, len) != 1).unwrap_or(0) as u8;
            }
        }
    }
}

/// A layer tree's leaves, its WOTS public keys (`xmss_ctx`): the top
/// layer's from cache_in, or recorded into cache_out. `sign`: each key's
/// chains in a random cyclic order (`shuffle-chains`). `plat`: the platform
/// (signing has one; key generation, in plain order and without delays,
/// none).
struct Xmss<'a, B: ?Sized, P: ?Sized> {
    p: &'a Params,
    b: &'a B,
    hc: &'a HashCtx,
    layer: u32,
    tree: u64,
    cache_out: Option<&'a mut [u8]>,
    cache_in: Option<&'a [u8]>,
    sign: bool,
    plat: Option<&'a mut P>,
}

impl<B: Backend + ?Sized, P: Platform + ?Sized> Leaves for Xmss<'_, B, P> {
    fn leaf(&mut self, idx: u32, out: &mut [u8]) {
        let n = self.hc.n();
        let mut w = self.p.wots;
        // (The test hooks are in the outer block.)
        #[allow(clippy::collapsible_if)]
        if let Some(plat) = self.plat.as_deref_mut() {
            if config::SHUFFLE_CHAINS && self.sign && self.cache_in.is_none() {
                chain_order(plat, &mut w);
            }
            #[cfg(slh_test_hooks)]
            if self.sign && cfg!(slh_shuffle_any) {
                let h = &mut plat.state().hooks;
                if h.leaf_n < h.leaf_log.len() {
                    h.leaf_log[h.leaf_n] =
                        idx | u32::from(w.start) << 16 | u32::from(w.stride) << 24;
                    h.leaf_n += 1;
                }
            }
        }
        // A cache holds the leaf at its index (one too short for it: as
        // none).
        let at = idx as usize * n;
        if let Some(c) = self.cache_in.and_then(|c| c.get(at..at + n)) {
            out.copy_from_slice(c);
            return;
        }
        if config::RANDOM_DELAYS
            && let Some(plat) = self.plat.as_deref_mut()
        {
            jitter(self.b, self.hc, plat, config::JITTER_LEAF_BITS);
        }
        wots_leaf(self.b, self.hc, out, &w, self.layer, self.tree, idx);
        if let Some(c) = self
            .cache_out
            .as_deref_mut()
            .and_then(|c| c.get_mut(at..at + n))
        {
            c.copy_from_slice(out);
        }
    }
}

impl<B: Backend + ?Sized, P: Platform + ?Sized> Parts<P> for Xmss<'_, B, P> {
    fn plat(&mut self) -> Option<&mut P> {
        self.plat.as_deref_mut()
    }
    fn part(&mut self, at: u32, out: &mut [u8]) {
        self.leaf(at, out);
    }
}

/// Root of layer j's tree and, with auth, the path of leaf. The kept
/// subtree (2^live leaves, the first ones) is built; above it the root is
/// hashed with one surrogate per pruned level. The top layer's leaves come
/// from cache_in or are recorded into cache_out. `sign`: in the shuffled
/// orders (`shuffle-leaves`, `shuffle-chains`). False on a faulted order
/// (counted).
#[inline(always)]
#[allow(clippy::too_many_arguments)]
pub(crate) fn layer_root<B: Backend + ?Sized, P: Platform + ?Sized>(
    p: &Params,
    b: &B,
    hc: &HashCtx,
    plat: &mut P,
    j: usize,
    tree: u64,
    leaf: u32,
    auth: Option<&mut [u8]>,
    root: &mut [u8],
    cache_out: Option<&mut [u8]>,
    cache_in: Option<&[u8]>,
    sign: bool,
) -> bool {
    let plat = Some(plat);
    layer_tree(
        p, b, hc, plat, j, tree, leaf, auth, root, cache_out, cache_in, sign,
    )
}

/// [`layer_root`], with a platform or (key generation) none.
#[allow(clippy::too_many_arguments)]
fn layer_tree<B: Backend + ?Sized, P: Platform + ?Sized>(
    p: &Params,
    b: &B,
    hc: &HashCtx,
    plat: Option<&mut P>,
    j: usize,
    tree: u64,
    leaf: u32,
    mut auth: Option<&mut [u8]>,
    root: &mut [u8],
    cache_out: Option<&mut [u8]>,
    cache_in: Option<&[u8]>,
    sign: bool,
) -> bool {
    let layer = j as u32;
    let mut a = wots_adrs(b, types::TREE, layer, tree, 0);
    let mut x = Xmss {
        p,
        b,
        hc,
        layer,
        tree,
        cache_out,
        cache_in,
        sign,
        plat,
    };
    // The kept height of a valid set's layer.
    let live = p.live.get(j).map_or(0, |_| u32::from(p.live(j)));
    if config::SHUFFLE_LEAVES && sign {
        // The second hashes' address: built word by word, not by wots_adrs.
        #[cfg(slh_tree_recheck)]
        let mut a2 = {
            let mut a2 = Adrs::of(b);
            a2.set_layer(layer);
            a2.set_tree(tree);
            a2.set_type(types::TREE);
            a2
        };
        let mut s = Shuffled {
            b,
            hc,
            x: &mut x,
            adrs: &mut a,
            auth: auth.as_deref_mut().unwrap_or(&mut []),
            auth_leaf: leaf,
            leaf_h: 0,
            // The top layer's root is compared with PK.root: no second
            // hash there.
            #[cfg(slh_tree_recheck)]
            recheck: j + 1 < p.d(),
            #[cfg(slh_tree_recheck)]
            adrs2: &mut a2,
            #[cfg(slh_tree_recheck)]
            built: 0,
            #[cfg(slh_tree_recheck)]
            built_at: 0,
            #[cfg(slh_tree_recheck)]
            diff: 0,
            #[cfg(slh_test_hooks)]
            kind: 3,
            // Host tests: layer 0's tree, unless repeat bit 512 moves the
            // hooks to a FORS tree.
            #[cfg(slh_test_hooks)]
            hook_h: if j == 0 && !test_repeat_on(512) {
                live
            } else {
                0
            },
        };
        if !s.all(root, live, 0) {
            return false;
        }
    } else {
        let l = leaves!(&mut x);
        tree_build(b, hc, root, live, &mut a, 0, l, auth.as_deref_mut(), leaf);
    }
    if !prune_up(p, b, hc, j, tree, root, auth) {
        if let Some(plat) = x.plat.as_deref_mut() {
            fault_detected(plat);
        }
        return false;
    }
    true
}

/// Above a pruned tree's kept subtree: root hashed with one sibling per
/// pruned level (derived from SK.seed, as leanSPHINCS does), each into auth
/// if given. False if a surrogate's two derivations differ (the caller
/// counts it).
///
/// Each surrogate is derived twice, the second time from an address built
/// another way, into a buffer poisoned with another value. Derived once, at
/// a fixed point after the kept subtree, one fault there in each pass gave
/// both passes the same wrong surrogate; the authentication path carries
/// it, so the final verification agreed on the wrong root and the layer
/// above signed it (hardening.md H21, route B; Bonsai's pruned lower layers).
/// Bulk schemes draw the surrogates from one stream (leanSPHINCS-160, whose
/// only pruned layer is the top one, checked against PK.root).
#[must_use]
pub(crate) fn prune_up<B: Backend + ?Sized>(
    p: &Params,
    b: &B,
    hc: &HashCtx,
    j: usize,
    tree: u64,
    root: &mut [u8],
    mut auth: Option<&mut [u8]>,
) -> bool {
    if p.live(j) >= p.height[j] {
        return true;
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
    // The second derivation's address: the layer's, retyped.
    let mut s2 = a;
    s2.set_type(types::SURROGATE);
    let bulk = p.bulk() && b.has_prf_stream();
    let mut st = Stream::default();
    if bulk {
        b.prf_begin(&mut st, hc, &s);
    }
    let mut pair = [0u8; 2 * MAX_N];
    let mut chk = [0u8; MAX_N];
    let mut diff = 0u32;
    for z in u32::from(p.live(j))..p.h(j) {
        pair[..n].copy_from_slice(root);
        pair[n..2 * n].fill(0x93);
        chk[..n].fill(0x39);
        if bulk {
            b.prf_next(&mut st, &mut pair[n..2 * n]);
            chk[..n].copy_from_slice(&pair[n..2 * n]);
        } else if cfg!(slh_bonsai) && p.msg_mode == crate::MsgMode::Zip274 {
            #[cfg(slh_bonsai)]
            {
                crate::msg::zip_sibling(hc, j as u32, tree, z, &mut pair[n..2 * n]);
                // ZIP 274's sibling address: the tree's, words 2 and 3.
                let mut z2 = a;
                z2.set_word(2, z);
                z2.set_word(3, 1);
                crate::msg::zip_sibling_adrs(hc, &z2, &mut chk[..n]);
            }
        } else {
            s.set_word(3, z);
            prf(b, hc, &mut pair[n..2 * n], &s);
            s2.set_word(3, z);
            prf(b, hc, &mut chk[..n], &s2);
        }
        // Host tests (repeat bit 16): the first derivation wrong in every
        // computation, below the top layer (whose root is checked against
        // PK.root).
        #[cfg(slh_test_hooks)]
        if j + 1 < p.d() && test_repeat(16) {
            pair[n] ^= 1;
        }
        for (x, y) in pair[n..2 * n].iter().zip(chk[..n].iter()) {
            diff |= u32::from(x ^ y);
        }
        if let Some(au) = auth.as_deref_mut() {
            let o = z as usize * n;
            au[o..o + n].copy_from_slice(&pair[n..2 * n]);
        }
        tree_node(b, hc, root, &pair[..2 * n], &mut a, z + 1, 0, 0);
        // Host tests (repeat bit 8192): the last pruned level's hash wrong
        // below the top layer, in every computation (the verifier's too:
        // verify_root); bit 16384: its second hash wrong alike.
        #[cfg(slh_test_hooks)]
        let hooked = j + 1 < p.d() && z + 1 == p.h(j) && test_repeat(8192);
        #[cfg(slh_test_hooks)]
        if hooked {
            root[0] ^= 1;
        }
        // Hashed again, below the top layer (hardening.md H29): this root
        // is the one the layer above signs, at a fixed point after the
        // kept subtree, and the verifier hashes it with the same code.
        #[cfg(slh_tree_recheck)]
        if j + 1 < p.d() {
            // Its address built by another call than the first hash's.
            let mut a2 = wots_adrs(b, types::TREE, j as u32, tree, 0);
            chk[..n].fill(0xE7);
            tree_node(b, hc, &mut chk[..n], &pair[..2 * n], &mut a2, z + 1, 0, 0);
            #[cfg(slh_test_hooks)]
            if hooked && test_repeat(16384) {
                chk[0] ^= 1;
            }
            diff |= node_diff(&chk[..n], root);
        }
    }
    wipe(&mut pair);
    wipe(&mut chk);
    st.wipe();
    // By value too (diff < 256): past a skipped verdict, the root is not
    // the one the path leads to.
    if let Some(x) = root.first_mut() {
        *x ^= diff as u8;
    }
    diff == 0
}

// ---------------------------------------------------------------------------
// FORS
// ---------------------------------------------------------------------------

/// A FORS tree's leaves (`fts_leaf_ctx`): F of the secret at offset + idx.
/// `plat`: for the random delays (the backend's slot has none).
struct ForsLeaves<'a, B: ?Sized, P: ?Sized> {
    b: &'a B,
    hc: &'a HashCtx,
    plat: Option<&'a mut P>,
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

impl<B: Backend + ?Sized, P: Platform + ?Sized> Leaves for ForsLeaves<'_, B, P> {
    fn leaf(&mut self, idx: u32, out: &mut [u8]) {
        let (b, hc) = (self.b, self.hc);
        let n = hc.n();
        let li = self.offset + idx;
        let mut sk = [0u8; MAX_N];
        let sk = &mut sk[..n];
        if config::RANDOM_DELAYS
            && li & 15 == 0
            && let Some(plat) = self.plat.as_deref_mut()
        {
            jitter(b, hc, plat, config::JITTER_LEAF_BITS);
        }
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
#[cfg_attr(not(slh_hw_fors_tree), allow(dead_code))]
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
    let plat = None::<&mut NoPlatform>;
    fors_tree_walk(b, hc, plat, root, height, offset, prf, node, out, bulk);
}

/// [`fors_tree_generic`], its leaves with the platform's random delays.
#[inline]
#[allow(clippy::too_many_arguments)]
fn fors_tree_walk<B: Backend + ?Sized, P: Platform + ?Sized>(
    b: &B,
    hc: &HashCtx,
    plat: Option<&mut P>,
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
        plat,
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

/// A FORS tree (or a subtree of one) of 2^height leaves at offset: the
/// root, and the nodes `auth` asks for (the path of leaf `auth_leaf` of
/// it). The backend's slot (the core's walk by default) in a build that has
/// the HASH backend's; without it, or with random delays (the platform's
/// hook at the leaves), the core's walk.
#[allow(clippy::too_many_arguments)]
fn fors_tree_any<B: Backend + ?Sized, P: Platform + ?Sized>(
    b: &B,
    hc: &HashCtx,
    plat: &mut P,
    root: &mut [u8],
    height: u32,
    offset: u32,
    prf_a: &Adrs,
    leaf_a: &Adrs,
    mut auth: Option<&mut [u8]>,
    auth_leaf: u32,
    mut sk_out: Option<&mut [u8]>,
    bulk: bool,
) {
    if config::RANDOM_DELAYS || !cfg!(slh_hw_fors_tree) {
        let slot_out = TreeOut {
            auth,
            auth_leaf,
            sk_out,
        };
        let plat = Some(plat);
        fors_tree_walk(
            b, hc, plat, root, height, offset, prf_a, leaf_a, slot_out, bulk,
        );
        return;
    }
    let slot_out = TreeOut {
        auth: auth.as_deref_mut(),
        auth_leaf,
        sk_out: sk_out.as_deref_mut(),
    };
    if !b.fors_tree(hc, root, height, offset, prf_a, leaf_a, slot_out, bulk) {
        // Declined: the HASH backend's walk, for a tree higher than its
        // stack of 24 nodes.
        if FORS_DECLINED_GENERIC {
            let slot_out = TreeOut {
                auth,
                auth_leaf,
                sk_out,
            };
            fors_tree_generic(b, hc, root, height, offset, prf_a, leaf_a, slot_out, bulk);
        } else {
            wipe(root);
        }
    }
}

/// A FORS tree's subtrees for the shuffled build (`shuffle-subtrees`): each
/// through [`fors_tree_any`], as a whole tree is.
#[cfg(slh_shuffle_subtrees)]
struct ForsParts<'a, B: ?Sized, P: ?Sized> {
    b: &'a B,
    hc: &'a HashCtx,
    plat: &'a mut P,
    /// The key pair (tree, leaf): each part builds its own addresses from
    /// it. Built once for the tree, with the revealed secret's, one
    /// skipped store in the secrets' address (the key pair word left 0)
    /// gave the secret and every leaf of the tree the same wrong address:
    /// a consistent tree of another key pair's secrets, whenever both
    /// passes built the same tree there (1 in k, whatever the subtrees'
    /// order), released with one of those secrets in it.
    t0: u64,
    l0: u32,
    /// The height of a subtree, the path's nodes below it, and the revealed
    /// leaf counted over the key pair's trees.
    height: u32,
    auth: &'a mut [u8],
    want: u32,
    /// Host tests: the next subtree built is a pass's first.
    #[cfg(slh_test_hooks)]
    hook: bool,
}

#[cfg(slh_shuffle_subtrees)]
impl<B: Backend + ?Sized, P: Platform + ?Sized> Parts<P> for ForsParts<'_, B, P> {
    fn plat(&mut self) -> Option<&mut P> {
        Some(&mut *self.plat)
    }
    fn part(&mut self, at: u32, out: &mut [u8]) {
        // The path's nodes inside this subtree, if the revealed leaf is
        // here.
        let here = (self.want ^ at) >> self.height == 0;
        let (auth, leaf) = if here {
            (Some(&mut *self.auth), self.want - at)
        } else {
            (None, 0)
        };
        let prf_a = wots_adrs(self.b, types::FORS_PRF, 0, self.t0, self.l0);
        let leaf_a = wots_adrs(self.b, types::FORS_TREE, 0, self.t0, self.l0);
        fors_tree_any(
            self.b,
            self.hc,
            &mut *self.plat,
            out,
            self.height,
            at,
            &prf_a,
            &leaf_a,
            auth,
            leaf,
            None,
            false,
        );
        // Host tests (repeat bit 1024): the first subtree a pass builds
        // gets a wrong root, at a fixed point of every pass.
        #[cfg(slh_test_hooks)]
        {
            if self.hook && test_repeat(1024) {
                out[0] ^= 1;
            }
            self.hook = false;
        }
    }
}

/// FORS tree i of the key pair (tree t0, leaf l0): its secret leaf and auth
/// path into out ((a + 1) n bytes), its root into root. False on a faulted
/// order or a level that differs when hashed again (counted).
///
/// With `shuffle-subtrees` (hardening.md H30, gaps.md G32) the tree is built
/// as a layer tree is: cut into 2^5 subtrees built in a random order (each
/// by the backend's FORS routine, so SHA-2 stays on the peripheral), then
/// the five levels above them, each level's H calls in a random order and
/// hashed again (`tree-recheck`). It was built bottom-up in index order,
/// and `shuffle-fors` orders only the trees: the same fault at the same
/// moment of both passes landed on the same node whenever they built the
/// same tree there, 1 in k. Any node off the revealed leaf's own path then
/// goes into the authentication path and the root alike, the passes agree,
/// the final verification follows them and the bottom WOTS key signs a
/// second FORS key (the grafting route, where an honest signature through
/// the same bottom leaf is to be had: Bonsai, leanSPHINCS-160, 128-24). Now
/// the passes must also build the same subtree at that moment: 1 in 32 k.
/// Not for bulk secrets (leanSPHINCS-160): one sequential stream a tree has
/// one order.
#[allow(clippy::too_many_arguments)]
#[must_use]
pub(crate) fn fors_sign_tree<B: Backend + ?Sized, P: Platform + ?Sized>(
    p: &Params,
    b: &B,
    hc: &HashCtx,
    plat: &mut P,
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
    let offset = (i as u32) << a;
    let bulk = p.bulk() && b.has_prf_stream();
    let (sk_part, auth) = out.split_at_mut(n);
    let sk_out = if bulk {
        Some(sk_part)
    } else {
        // The signed leaf's secret, from an address of its own (see
        // ForsParts): the tree's are built apart.
        let mut sa = wots_adrs(b, types::FORS_PRF, 0, t0, l0);
        sa.set_word(3, offset + want);
        prf(b, hc, sk_part, &sa);
        None
    };
    #[cfg(slh_shuffle_subtrees)]
    if !bulk {
        let sub = a.saturating_sub(CUT_BITS);
        let Some((below, above)) = auth.split_at_mut_checked(sub as usize * n) else {
            return false;
        };
        #[cfg(slh_test_hooks)]
        let first = TEST_FORS_FIRST.swap(false, core::sync::atomic::Ordering::Relaxed);
        let mut parts = ForsParts {
            b,
            hc,
            plat,
            t0,
            l0,
            height: sub,
            auth: below,
            want: offset + want,
            #[cfg(slh_test_hooks)]
            hook: first,
        };
        let mut node_a = wots_adrs(b, types::FORS_TREE, 0, t0, l0);
        // The second hashes' address: built word by word.
        #[cfg(slh_tree_recheck)]
        let mut node_a2 = {
            let mut a2 = Adrs::of(b);
            a2.set_tree(t0);
            a2.set_type(types::FORS_TREE);
            a2.set_word(1, l0);
            a2
        };
        let mut s = Shuffled {
            b,
            hc,
            x: &mut parts,
            adrs: &mut node_a,
            auth: above,
            auth_leaf: offset + want,
            leaf_h: sub,
            #[cfg(slh_tree_recheck)]
            recheck: true,
            #[cfg(slh_tree_recheck)]
            adrs2: &mut node_a2,
            #[cfg(slh_tree_recheck)]
            built: 0,
            #[cfg(slh_tree_recheck)]
            built_at: 0,
            #[cfg(slh_tree_recheck)]
            diff: 0,
            #[cfg(slh_test_hooks)]
            kind: 5,
            // Host tests (repeat bit 512): the layer tree's hooks act on
            // the pass's first FORS tree.
            #[cfg(slh_test_hooks)]
            hook_h: if first && test_repeat_on(512) { a } else { 0 },
        };
        return s.all(root, a, offset);
    }
    // The tree's own addresses, built apart from the revealed secret's.
    let prf_a = wots_adrs(b, types::FORS_PRF, 0, t0, l0);
    let leaf_a = wots_adrs(b, types::FORS_TREE, 0, t0, l0);
    fors_tree_any(
        b,
        hc,
        plat,
        root,
        a,
        offset,
        &prf_a,
        &leaf_a,
        Some(auth),
        want,
        sk_out,
        bulk,
    );
    true
}

// ---------------------------------------------------------------------------
// Positions
// ---------------------------------------------------------------------------

/// Each layer's tree and leaf.
#[derive(PartialEq, Eq)]
pub(crate) struct Positions {
    pub(crate) tree: [u64; MAX_D],
    pub(crate) leaf: [u32; MAX_D],
}

/// The positions read a second, different way: the bottom leaf and the
/// tree index above it from the digest one bit at a time, then each layer's
/// leaf the low bits of the tree below and its tree the rest. 0 when they
/// agree with pos (the C signer's `positions_diff`: one skipped store, a
/// leaf left 0, repeats in both passes and the verifier).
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
    let mut l = 1;
    while black_box(l) < layers {
        let h = p.h(l) as usize;
        let t = it >> h;
        d |= pos.leaf[l] ^ (it & ((1u64 << h) - 1)) as u32;
        d |= dd(pos.tree[l], t);
        it = t;
        l += 1;
    }
    d | (l ^ layers.max(1)) as u32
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
// Keygen, verify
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
    // Only an admissible set and a backend that names its family
    // (hardening.md H24, H33); the key records both (key_commit).
    let mut dg = [0u8; 32];
    if p.inadmissible(&mut dg) != 0 || b.suite() == 0 {
        return Err(Error::InvalidParams);
    }
    key.set_digest = crate::params::key_commit(&dg, b.suite());
    let (n, sl) = (p.n(), p.sk_bytes());
    // SK.seed, SK.prf, PK.seed.
    let Some((sk, pk_seed)) = seed.split_at_checked(2 * sl) else {
        return Err(Error::BadLength);
    };
    if pk_seed.len() != n {
        return Err(Error::BadLength);
    }
    let (sk_seed, sk_prf) = sk.split_at(sl);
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

/// The platform type of a path that has none (key generation): the
/// engine's own, as none is made.
type NoPlatform = dyn Platform;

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
    let (root, plat) = (&mut key.pk_root[..n], None::<&mut NoPlatform>);
    layer_tree(
        p, b, &hc, plat, top, 0, 0, None, root, top_cache, None, false,
    );
    Ok(key)
}

/// Verification (`slh_verify`).
#[cfg_attr(not(slh_verify), allow(dead_code))]
pub(crate) fn verify<B: Backend + ?Sized>(
    p: &Params,
    b: &B,
    pk_seed: &[u8],
    pk_root: &[u8],
    msg: &[u8],
    sig: &[u8],
) -> bool {
    verify_msg(p, b, pk_seed, pk_root, Msg::plain(msg), sig)
}

/// [`verify`] of the message `pre || msg`, hashed in place (a scheme's
/// framing as `pre`: BIP 363's stateless path).
#[cfg_attr(not(any(slh_verify, slh_test_hooks)), allow(dead_code))]
pub(crate) fn verify_framed<B: Backend + ?Sized>(
    p: &Params,
    b: &B,
    pk_seed: &[u8],
    pk_root: &[u8],
    pre: &[u8],
    msg: &[u8],
    sig: &[u8],
) -> bool {
    verify_msg(p, b, pk_seed, pk_root, Msg { pre, body: msg }, sig)
}

#[cfg_attr(not(any(slh_verify, slh_test_hooks)), allow(dead_code))]
pub(crate) fn verify_msg<B: Backend + ?Sized>(
    p: &Params,
    b: &B,
    pk_seed: &[u8],
    pk_root: &[u8],
    msg: Msg<'_>,
    sig: &[u8],
) -> bool {
    let n = p.n();
    // sig_bytes: 0 for an invalid set.
    let len = p.sig_bytes();
    if len == 0
        || sig.len() != len
        || !p.backend_fits(b)
        || pk_seed.len() != n
        || pk_root.len() != n
    {
        return false;
    }
    let hc = HashCtx::new(b, pk_seed, &[]);
    verify_body(p, b, &hc, pk_root, msg, sig).is_some()
}

/// The root sig commits msg to, compared with pk_root; None: not this
/// key's signature (or one cut short: every part is taken off sig by its
/// length).
#[cfg_attr(not(slh_verify), allow(dead_code))]
fn verify_body<B: Backend + ?Sized>(
    p: &Params,
    b: &B,
    hc: &HashCtx,
    pk_root: &[u8],
    msg: Msg<'_>,
    sig: &[u8],
) -> Option<()> {
    let mut root = [0u8; MAX_N];
    let mut rd = SigReader {
        sig,
        off: 0,
        um: None,
    };
    verify_root(p, b, hc, pk_root, msg, &mut rd, &mut root, false)?;
    let n = p.n();
    (root[..n] == *pk_root).then_some(())
}

/// FNV-1a fold of a root, byte 0 before the loop (a loop that never runs
/// still depends on the data). The signer's final verification compares
/// the fold of the root a signature leads to with PK.root's (`verify_fold`,
/// steps.rs `final_check`); the C signer's `fold_root`, for the reasons
/// there.
#[cfg_attr(not(slh_verify), allow(dead_code))]
pub(crate) fn fold_root(x: &[u8]) -> u32 {
    const P: u32 = 0x0100_0193;
    let mut h = (0x811C_9DC5 ^ u32::from(x.first().copied().unwrap_or(0))).wrapping_mul(P);
    let mut i = 1;
    while core::hint::black_box(i) < x.len() {
        h = (h ^ u32::from(x[i])).wrapping_mul(P);
        i += 1;
    }
    h
}

/// The complement of the fold of the root sig leads to (`fold_root`). The
/// root starts as PK.root's complement, so a signature of the wrong length
/// or set, an early return or a skipped call leaves a fold that is not
/// PK.root's.
#[cfg_attr(not(slh_verify), allow(dead_code))]
#[cfg_attr(slh_mask_output, allow(dead_code))]
pub(crate) fn verify_fold<B: Backend + ?Sized>(
    p: &Params,
    b: &B,
    pk_seed: &[u8],
    pk_root: &[u8],
    msg: Msg<'_>,
    sig: &[u8],
) -> u32 {
    let mut root = [0u8; MAX_N];
    verify_fold_um(p, b, pk_seed, pk_root, msg, sig, None, &mut root)
}

/// [`verify_fold`] of a signature read through `um` (a masked release),
/// leaving the root it computed in `root` (`!PK.root` if none).
#[allow(clippy::too_many_arguments)]
#[cfg_attr(not(slh_verify), allow(dead_code))]
pub(crate) fn verify_fold_um<B: Backend + ?Sized>(
    p: &Params,
    b: &B,
    pk_seed: &[u8],
    pk_root: &[u8],
    msg: Msg<'_>,
    sig: &[u8],
    um: Option<Unmask<'_>>,
    root: &mut [u8; MAX_N],
) -> u32 {
    let n = p.n();
    root.fill(0);
    for (r, k) in root.iter_mut().zip(pk_root.iter()) {
        *r = !*k;
    }
    let well_formed = p.sig_bytes() != 0
        && sig.len() == p.sig_bytes()
        && p.backend_fits(b)
        && pk_seed.len() == n
        && pk_root.len() == n;
    if well_formed {
        let hc = HashCtx::new(b, pk_seed, &[]);
        let mut rd = SigReader { sig, off: 0, um };
        // The signer's own verification (its only caller): the first
        // acceptable WOTS+C counter only.
        let _ = verify_root(p, b, &hc, pk_root, msg, &mut rd, root, true);
    }
    !fold_root(&root[..n.min(MAX_N)])
}

/// The root sig leads to, written to root only when the whole path was
/// computed (an early return leaves it as the caller set it). The
/// comparison with PK.root is the caller's; pk_root is an input of H_msg.
#[cfg_attr(not(slh_verify), allow(dead_code))]
#[allow(clippy::too_many_arguments)]
fn verify_root<B: Backend + ?Sized>(
    p: &Params,
    b: &B,
    hc: &HashCtx,
    pk_root: &[u8],
    msg: Msg<'_>,
    sig: &mut SigReader<'_, '_>,
    root: &mut [u8; MAX_N],
    first: bool,
) -> Option<()> {
    let n = p.n();
    let mut digest = [0u8; MAX_DIGEST];
    let d = digest.get_mut(..p.digest_bytes())?;
    h_msg(p, b, hc, sig.take(n)?, pk_root, msg, d).ok()?;
    let pos = parse_positions(p, d);
    if config::DECODE_TWICE && positions_diff(p, d, &pos) != 0 {
        return None;
    }

    // FORS: each tree's root from its secret and path, the roots into T_k.
    let a = p.a();
    let (t0, l0) = (pos.tree[0], pos.leaf[0]);
    let mut adrs = wots_adrs(b, types::FORS_ROOTS, 0, t0, l0);
    let mut st = Stream::default();
    b.t_begin(&mut st, hc, &adrs);
    retype(&mut adrs, types::FORS_TREE, l0);
    let mut node = [0u8; MAX_N];
    for i in 0..p.k() {
        let leaf = bits(&digest, i * a as usize, a as usize);
        let offset = (i as u32) << a;
        let secret = sig.take(n)?;
        tree_node(
            b,
            hc,
            &mut node[..n],
            secret,
            &mut adrs,
            0,
            0,
            offset + leaf,
        );
        let auth = sig.take(a as usize * n)?;
        climb(b, hc, &mut node[..n], leaf, auth, &mut adrs, offset);
        b.t_absorb(&mut st, &node[..n]);
    }
    b.t_finish(&mut st, &mut node[..n]);
    // Host tests (repeat bit 2048): the FORS public key's hash wrong, as
    // in each pass (steps.rs fors_unit).
    #[cfg(slh_test_hooks)]
    if test_repeat_on(2048) {
        node[0] ^= 1;
    }

    // The hypertree: each layer's WOTS key from its signature, then up.
    for j in 0..p.d().min(MAX_D) {
        let (tree, leaf) = (pos.tree[j], pos.leaf[j]);
        let wots = sig.take(p.wots_sig_bytes())?;
        let layer = j as u32;
        if !wots_pk_from_sig(
            p,
            b,
            hc,
            layer,
            tree,
            leaf,
            &mut node[..n],
            wots,
            &mut adrs,
            first,
        ) {
            return None;
        }
        let auth = sig.take(p.h(j) as usize * n)?;
        climb(b, hc, &mut node[..n], leaf, auth, &mut adrs, 0);
        // Host tests (repeat bit 8192): the last pruned level's hash wrong
        // below the top layer, as in each pass (prune_up).
        #[cfg(slh_test_hooks)]
        if j + 1 < p.d() && u32::from(p.live(j)) < p.h(j) && test_repeat_on(8192) {
            node[0] ^= 1;
        }
    }
    root[..n].copy_from_slice(&node[..n]);
    Some(())
}

/// hardening.md H23, the first-counter scan (test_slh_sign.c's wotsc_first_test):
/// the scan's test and the search's agree on every encoding hashed and on
/// built ones; per key, with c1 and c2 its first two acceptable counters,
/// the scan passes at c1 and at 0, 255, 256 and 257 below it (Bonsai's
/// digit hash keeps a prefix per 256 counters), refuses at c1 + 1, at c2
/// and past the search's limit.
#[cfg(all(test, slh_wotsc_first))]
mod wotsc_first_tests {
    extern crate std;
    use super::*;
    use std::vec::Vec;

    fn sets() -> [(&'static Params, &'static dyn Backend); 2] {
        [
            #[cfg(slh_bonsai)]
            (&crate::params::PARAMS_BONSAI, &crate::hash::Blake2),
            #[cfg(not(slh_bonsai))]
            (&crate::params::PARAMS_LEANSPHINCS160, &crate::hash::KeccakC),
            (&crate::params::PARAMS_LEANSPHINCS160, &crate::hash::KeccakC),
        ]
    }

    fn put(enc: &mut [u8], off: usize, lw: usize, v: u32) {
        for i in 0..lw {
            let b = off + i;
            let m = 0x80u8 >> (b % 8);
            if (v >> (lw - 1 - i)) & 1 != 0 {
                enc[b / 8] |= m;
            } else {
                enc[b / 8] &= !m;
            }
        }
    }

    #[test]
    fn scan_and_predicate() {
        let mut x = 0x9E37_79B9_7F4A_7C15u64;
        let mut rand = move || {
            x ^= x << 13;
            x ^= x >> 7;
            x ^= x << 17;
            (x >> 32) as u32
        };
        for (p, b) in sets() {
            let (lw, zero, len) = (p.log2_w(), usize::from(p.wotsc_zero), p.wots_len());
            let w = u32::from(p.wots.w);
            let target = u32::from(p.wotsc_sum);
            // Built encodings.
            for _ in 0..2000 {
                let mut enc = [0u8; MAX_N];
                enc.iter_mut().for_each(|e| *e = rand() as u8);
                for bit in 0..zero {
                    enc[bit / 8] &= !(0x80u8 >> (bit % 8));
                }
                let mut d: Vec<u32> = (0..len).map(|_| rand() % w).collect();
                let mut sum: u32 = d.iter().sum();
                while sum != target {
                    let i = rand() as usize % len;
                    if sum < target && d[i] < w - 1 {
                        d[i] += 1;
                        sum += 1;
                    } else if sum > target && d[i] > 0 {
                        d[i] -= 1;
                        sum -= 1;
                    }
                }
                for (i, &v) in d.iter().enumerate() {
                    put(&mut enc, zero + i * lw, lw, v);
                }
                assert_eq!(wotsc_reject_mask(p, &enc), 0, "{}: acceptable", p.name);
                let mut digits = [0u8; MAX_WOTS_LEN];
                assert_eq!(wotsc_encode(p, &enc, &mut digits), Some(true));
                let i = rand() as usize % len;
                let j = (i + 1) % len;
                if d[i] < w - 1 {
                    put(&mut enc, zero + i * lw, lw, d[i] + 1);
                    assert_ne!(wotsc_reject_mask(p, &enc), 0, "{}: a digit up", p.name);
                    if d[j] > 0 {
                        put(&mut enc, zero + j * lw, lw, d[j] - 1);
                        assert_eq!(wotsc_reject_mask(p, &enc), 0, "{}: moved", p.name);
                        put(&mut enc, zero + j * lw, lw, d[j]);
                    }
                    put(&mut enc, zero + i * lw, lw, d[i]);
                }
                if zero != 0 {
                    let bit = rand() as usize % zero;
                    enc[bit / 8] |= 0x80u8 >> (bit % 8);
                    assert_ne!(wotsc_reject_mask(p, &enc), 0, "{}: a zero bit set", p.name);
                }
            }
            // Keys.
            let seed: Vec<u8> = (0..p.n()).map(|i| 0xA5 ^ i as u8).collect();
            let hc = HashCtx::new(b, &seed, &[]);
            let (mut low, mut over) = (0, 0);
            for k in 0..24u32 {
                let msg: Vec<u8> = (0..p.n()).map(|_| rand() as u8).collect();
                let (layer, tree, keypair) = (k % u32::from(p.d), u64::from(rand()), rand() % 16);
                let a = wots_adrs(b, types::WOTSC_ENCODE, layer, tree, keypair);
                #[cfg(slh_bonsai)]
                let mut zip = (p.msg_mode == crate::MsgMode::Zip274)
                    .then(|| crate::msg::ZipDigits::new(&hc, layer, tree, keypair, &msg));
                let mut found = [u32::MAX; 2];
                let mut c = 0u32;
                while found[1] == u32::MAX && c < WOTSC_MAX_TRIES {
                    let mut enc = [0u8; MAX_N];
                    #[cfg(slh_bonsai)]
                    let zipped = zip.as_mut().map(|z| z.hash(c, &mut enc)).is_some();
                    #[cfg(not(slh_bonsai))]
                    let zipped = false;
                    if !zipped {
                        let mut input = [0u8; MAX_N + 4];
                        input[..p.n()].copy_from_slice(&msg);
                        input[p.n()..p.n() + 4].copy_from_slice(&c.to_be_bytes());
                        b.thash(&hc, &mut enc[..p.n()], &a, &input[..p.n() + 4]);
                    }
                    let mut digits = [0u8; MAX_WOTS_LEN];
                    let search = wotsc_encode(p, &enc, &mut digits) == Some(true);
                    assert_eq!(search, wotsc_reject_mask(p, &enc) == 0, "{}: c {c}", p.name);
                    if search {
                        found[usize::from(found[0] != u32::MAX)] = c;
                    }
                    c += 1;
                }
                let [c1, c2] = found;
                assert_ne!(c2, u32::MAX, "{}: no two acceptable counters", p.name);
                let nf = |c| wotsc_not_first(p, b, &hc, layer, tree, keypair, &msg, c);
                assert_eq!(nf(c1), 0, "{}: c1 {c1}", p.name);
                assert_eq!(nf(0), 0);
                assert_ne!(nf(c1 + 1), 0, "{}: c1 + 1", p.name);
                assert_ne!(nf(c2), 0, "{}: c2", p.name);
                assert_ne!(nf(WOTSC_MAX_TRIES), 0);
                assert_ne!(nf(u32::MAX), 0);
                for edge in [255, 256, 257] {
                    if edge < c1 {
                        assert_eq!(nf(edge), 0, "{}: {edge} below c1 {c1}", p.name);
                    }
                }
                low += usize::from(c1 < 256);
                over += usize::from(c1 > 257);
            }
            assert!(
                low > 0 && over > 0,
                "{}: edges not reached ({low}, {over})",
                p.name
            );
        }
    }
}
