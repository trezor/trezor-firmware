//! The signer's core (`slh_sign.c`, `slh_wots.c`, the single-pass path of
//! `slh_steps.c`): trees, WOTS and WOTS+C, FORS, positions, keygen, sign
//! and verify.
//!
//! Every function is generic over `B: Backend + ?Sized`: the fast build
//! monomorphizes it per backend (slots inlined), the `small` build
//! instantiates it once, for `dyn Backend`. Leaf callbacks are likewise
//! closures (fast) or `dyn FnMut` (small).

use crate::adrs::{Adrs, types};
use crate::hash::{Backend, HashCtx, Stream, TreeOut, WotsParams};
use crate::msg::{h_msg, prf_msg};
use crate::params::Params;
use crate::util::{bits, wipe};
use crate::{Error, Key, MAX_D, MAX_DIGEST, MAX_N, MAX_TREE_H, MAX_WOTS_LEN};

const WOTSC_MAX_TRIES: u32 = 1 << 20;
const R_MAX_TRIES: u32 = 1 << 16; // grinding R: pruned layers

// A leaf callback as tree_build takes it: one copy of tree_build for all
// callers in the small build.
#[cfg(feature = "small")]
macro_rules! leaf_fn {
    ($e:expr) => {
        $e as &mut dyn FnMut(u32, &mut [u8])
    };
}
#[cfg(not(feature = "small"))]
macro_rules! leaf_fn {
    ($e:expr) => {
        $e
    };
}

#[inline]
fn prf<B: Backend + ?Sized>(b: &B, hc: &HashCtx, out: &mut [u8], adrs: &Adrs) {
    b.thash(hc, out, adrs, hc.sk_seed());
}

// ---------------------------------------------------------------------------
// Trees
// ---------------------------------------------------------------------------

/// H over `pair` into the parent at (level, idx); adrs carries the layer,
/// tree, type and key pair; offset is FORS's index of the tree's first leaf.
#[inline]
#[allow(clippy::too_many_arguments)]
fn tree_node<B: Backend + ?Sized>(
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
fn tree_build<B: Backend + ?Sized, L: FnMut(u32, &mut [u8]) + ?Sized>(
    b: &B,
    hc: &HashCtx,
    root: &mut [u8],
    height: u32,
    adrs: &mut Adrs,
    offset: u32,
    leaf: &mut L,
    mut auth: Option<&mut [u8]>,
    auth_leaf: u32,
) {
    let n = hc.n();
    let mut stack = [0u8; MAX_TREE_H * MAX_N];
    let mut pair = [0u8; 2 * MAX_N];
    let mut parent = [0u8; MAX_N];
    for i in 0..(1u32 << height) {
        leaf(i, &mut pair[n..2 * n]);
        let mut idx = i;
        let mut level = 0u32;
        loop {
            let l = level as usize;
            if let Some(a) = auth.as_deref_mut()
                && idx == ((auth_leaf >> level) ^ 1)
            {
                a[l * n..l * n + n].copy_from_slice(&pair[n..2 * n]);
            }
            if level == height {
                root.copy_from_slice(&pair[n..2 * n]);
                return;
            }
            if idx & 1 == 0 {
                stack[l * n..l * n + n].copy_from_slice(&pair[n..2 * n]);
                break;
            }
            pair[..n].copy_from_slice(&stack[l * n..l * n + n]);
            adrs.set_word(2, level + 1);
            adrs.set_word(3, (offset >> (level + 1)) + (idx >> 1));
            b.thash(hc, &mut parent[..n], adrs, &pair[..2 * n]);
            pair[n..2 * n].copy_from_slice(&parent[..n]);
            level += 1;
            idx >>= 1;
        }
    }
}

/// Root from a node at leaf, climbing height levels with the path.
#[allow(clippy::too_many_arguments)]
fn climb<B: Backend + ?Sized>(
    b: &B,
    hc: &HashCtx,
    node: &mut [u8],
    leaf: u32,
    auth: &[u8],
    height: u32,
    adrs: &mut Adrs,
    offset: u32,
) {
    let n = hc.n();
    let mut pair = [0u8; 2 * MAX_N];
    for z in 0..height {
        let a = &auth[z as usize * n..z as usize * n + n];
        if (leaf >> z) & 1 != 0 {
            pair[..n].copy_from_slice(a);
            pair[n..2 * n].copy_from_slice(node);
        } else {
            pair[..n].copy_from_slice(node);
            pair[n..2 * n].copy_from_slice(a);
        }
        tree_node(
            b,
            hc,
            node,
            &pair[..2 * n],
            adrs,
            z + 1,
            offset,
            leaf >> (z + 1),
        );
    }
}

// ---------------------------------------------------------------------------
// WOTS and WOTS+C
// ---------------------------------------------------------------------------

fn wots_adrs<B: Backend + ?Sized>(b: &B, t: u32, layer: u32, tree: u64, keypair: u32) -> Adrs {
    let mut a = Adrs::new(b.adrs_layout());
    a.set_layer(layer);
    a.set_tree(tree);
    a.set_type(t);
    a.set_word(1, keypair);
    a
}

/// F^steps(x) along one WOTS chain, in place.
#[inline]
fn chain<B: Backend + ?Sized>(
    b: &B,
    hc: &HashCtx,
    x: &mut [u8],
    adrs: &Adrs,
    start: u32,
    steps: u32,
) {
    if !b.chain(hc, x, adrs, start, steps) {
        chain_generic(b, hc, x, adrs, start, steps);
    }
}

/// The generic chain: a loop over thash.
fn chain_generic<B: Backend + ?Sized>(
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
        wots_leaf_generic(b, hc, out, p, layer, tree, keypair);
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

/// Chain lengths for msg. WOTS: base-w digits and checksum, as FIPS 205.
/// WOTS+C: grinds a counter until the encoding's leading bits are zero and
/// its digits sum to the target. The counter (0 for plain WOTS), or None if
/// grinding gave up.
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
) -> Option<u32> {
    let (n, lw, len) = (p.n(), p.log2_w(), p.wots_len());
    if !p.wotsc() {
        let len1 = 8 * n / lw;
        let len2 = len - len1;
        let mut csum = 0u32;
        for (i, d) in digits[..len1].iter_mut().enumerate() {
            *d = bits(msg, i * lw, lw) as u8;
            csum += u32::from(p.wots.w) - 1 - u32::from(*d);
        }
        csum <<= (8 - (len2 * lw) % 8) % 8;
        let cb = csum.to_be_bytes();
        let cbytes = (len2 * lw).div_ceil(8);
        for (i, d) in digits[len1..len].iter_mut().enumerate() {
            *d = bits(&cb[4 - cbytes..], i * lw, lw) as u8;
        }
        return Some(0);
    }
    let a = wots_adrs(b, types::WOTSC_ENCODE, layer, tree, keypair);
    let mut input = [0u8; MAX_N + 4];
    input[..n].copy_from_slice(msg);
    let mut enc = [0u8; MAX_N];
    (0..WOTSC_MAX_TRIES).find(|&c| {
        input[n..n + 4].copy_from_slice(&c.to_be_bytes());
        b.thash(hc, &mut enc[..n], &a, &input[..n + 4]);
        wotsc_encode(p, &enc, digits)
    })
}

/// WOTS+C digits from the encoding; whether it is acceptable.
fn wotsc_encode(p: &Params, enc: &[u8], digits: &mut [u8; MAX_WOTS_LEN]) -> bool {
    let (lw, zero) = (p.log2_w(), usize::from(p.wotsc_zero));
    if zero != 0 && bits(enc, 0, zero) != 0 {
        return false;
    }
    let mut sum = 0u32;
    for (i, d) in digits[..p.wots_len()].iter_mut().enumerate() {
        *d = bits(enc, zero + i * lw, lw) as u8;
        sum += u32::from(*d);
    }
    sum == u32::from(p.wotsc_sum)
}

/// Signs msg with key pair (layer, tree, keypair); sig gets [counter] and
/// the chain values. False if WOTS+C grinding gave up.
#[allow(clippy::too_many_arguments)]
fn wots_sign<B: Backend + ?Sized>(
    p: &Params,
    b: &B,
    hc: &HashCtx,
    layer: u32,
    tree: u64,
    keypair: u32,
    msg: &[u8],
    sig: &mut [u8],
) -> bool {
    let n = p.n();
    let mut digits = [0u8; MAX_WOTS_LEN];
    let Some(ctr) = wots_digits(p, b, hc, layer, tree, keypair, msg, &mut digits) else {
        return false;
    };
    let chains = if p.wotsc() {
        let (c, rest) = sig.split_at_mut(4);
        c.copy_from_slice(&ctr.to_be_bytes());
        rest
    } else {
        sig
    };
    let mut sk = wots_adrs(b, types::WOTS_PRF, layer, tree, keypair);
    let mut a = wots_adrs(b, types::WOTS_HASH, layer, tree, keypair);
    let bulk = p.wots.bulk && b.has_prf_stream();
    let mut ps = Stream::default();
    if bulk {
        b.prf_begin(&mut ps, hc, &sk);
    }
    // Each chain from its secret in a local buffer: only the value at the
    // digit reaches sig.
    let mut v = [0u8; MAX_N];
    for (i, out) in chains[..p.wots_len() * n].chunks_exact_mut(n).enumerate() {
        if bulk {
            b.prf_next(&mut ps, &mut v[..n]);
        } else {
            sk.set_word(2, i as u32);
            prf(b, hc, &mut v[..n], &sk);
        }
        a.set_word(2, i as u32);
        chain(b, hc, &mut v[..n], &a, 0, u32::from(digits[i]));
        out.copy_from_slice(&v[..n]);
    }
    wipe(&mut v);
    ps.wipe();
    true
}

/// The leaf (WOTS public key) that sig commits msg to; false for a WOTS+C
/// counter whose encoding is not acceptable.
#[allow(clippy::too_many_arguments)]
fn wots_pk_from_sig<B: Backend + ?Sized>(
    p: &Params,
    b: &B,
    hc: &HashCtx,
    layer: u32,
    tree: u64,
    keypair: u32,
    msg: &[u8],
    sig: &[u8],
    leaf: &mut [u8],
) -> bool {
    let n = p.n();
    let mut digits = [0u8; MAX_WOTS_LEN];
    let chains = if !p.wotsc() {
        wots_digits(p, b, hc, layer, tree, keypair, msg, &mut digits);
        sig
    } else {
        // The encoding at the signed counter only.
        let a = wots_adrs(b, types::WOTSC_ENCODE, layer, tree, keypair);
        let mut input = [0u8; MAX_N + 4];
        input[..n].copy_from_slice(msg);
        input[n..n + 4].copy_from_slice(&sig[..4]);
        let mut enc = [0u8; MAX_N];
        b.thash(hc, &mut enc[..n], &a, &input[..n + 4]);
        if !wotsc_encode(p, &enc, &mut digits) {
            return false;
        }
        &sig[4..]
    };
    let mut a = wots_adrs(b, types::WOTS_HASH, layer, tree, keypair);
    let pk = wots_adrs(b, types::WOTS_PK, layer, tree, keypair);
    let mut st = Stream::default();
    b.t_begin(&mut st, hc, &pk);
    let mut node = [0u8; MAX_N];
    let w1 = u32::from(p.wots.w) - 1;
    for (i, c) in chains[..p.wots_len() * n].chunks_exact(n).enumerate() {
        a.set_word(2, i as u32);
        node[..n].copy_from_slice(c);
        let d = u32::from(digits[i]);
        chain(b, hc, &mut node[..n], &a, d, w1 - d);
        b.t_absorb(&mut st, &node[..n]);
    }
    b.t_finish(&mut st, leaf);
    true
}

// ---------------------------------------------------------------------------
// Hypertree layers
// ---------------------------------------------------------------------------

/// Root of layer j's tree and, with auth, the path of leaf. The kept
/// subtree (2^live leaves, the first ones) is built; above it the root is
/// hashed with one surrogate per pruned level. The top layer's leaves come
/// from cache_in or are recorded into cache_out.
#[allow(clippy::too_many_arguments)]
fn layer_root<B: Backend + ?Sized>(
    p: &Params,
    b: &B,
    hc: &HashCtx,
    j: usize,
    tree: u64,
    leaf: u32,
    mut auth: Option<&mut [u8]>,
    root: &mut [u8],
    mut cache_out: Option<&mut [u8]>,
    cache_in: Option<&[u8]>,
) {
    let n = p.n();
    let layer = j as u32;
    let mut a = Adrs::new(b.adrs_layout());
    a.set_layer(layer);
    a.set_tree(tree);
    a.set_type(types::TREE);
    let mut xmss_leaf = |idx: u32, out: &mut [u8]| {
        let at = idx as usize * n;
        if let Some(c) = cache_in {
            out.copy_from_slice(&c[at..at + n]);
            return;
        }
        wots_leaf(b, hc, out, &p.wots, layer, tree, idx);
        if let Some(c) = cache_out.as_deref_mut() {
            c[at..at + n].copy_from_slice(out);
        }
    };
    tree_build(
        b,
        hc,
        root,
        u32::from(p.live[j]),
        &mut a,
        0,
        leaf_fn!(&mut xmss_leaf),
        auth.as_deref_mut(),
        leaf,
    );
    prune_up(p, b, hc, j, tree, root, auth);
}

/// Above a pruned tree's kept subtree: root hashed with one sibling per
/// pruned level (derived from SK.seed, as leanSPHINCS does), each into auth
/// if given.
fn prune_up<B: Backend + ?Sized>(
    p: &Params,
    b: &B,
    hc: &HashCtx,
    j: usize,
    tree: u64,
    root: &mut [u8],
    mut auth: Option<&mut [u8]>,
) {
    if p.live[j] >= p.height[j] {
        return;
    }
    let n = p.n();
    let mut a = Adrs::new(b.adrs_layout());
    a.set_layer(j as u32);
    a.set_tree(tree);
    a.set_type(types::TREE);
    let mut s = a;
    s.set_type(types::SURROGATE);
    // Bulk schemes draw all surrogates from one stream.
    let bulk = p.wots.bulk && b.has_prf_stream();
    let mut st = Stream::default();
    if bulk {
        b.prf_begin(&mut st, hc, &s);
    }
    let mut pair = [0u8; 2 * MAX_N];
    for z in u32::from(p.live[j])..p.h(j) {
        pair[..n].copy_from_slice(root);
        if bulk {
            b.prf_next(&mut st, &mut pair[n..2 * n]);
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
    st.wipe();
}

// ---------------------------------------------------------------------------
// FORS
// ---------------------------------------------------------------------------

/// FORS tree i of the key pair (tree t0, leaf l0): its secret leaf and auth
/// path into out ((a + 1) n bytes), its root into root.
#[allow(clippy::too_many_arguments)]
fn fors_sign_tree<B: Backend + ?Sized>(
    p: &Params,
    b: &B,
    hc: &HashCtx,
    t0: u64,
    l0: u32,
    i: usize,
    digest: &[u8],
    out: &mut [u8],
    root: &mut [u8],
) {
    let n = p.n();
    let a = p.a();
    let want = bits(digest, i * a as usize, a as usize) as u32;
    let offset = (i as u32) << a;
    let bulk = p.wots.bulk && b.has_prf_stream();
    let (sk_part, auth) = out.split_at_mut(n);
    let mut prf_a = wots_adrs(b, types::FORS_PRF, 0, t0, l0);
    let mut leaf_a = wots_adrs(b, types::FORS_TREE, 0, t0, l0);
    let mut sk_out = if bulk {
        Some(sk_part)
    } else {
        let mut s = prf_a;
        s.set_word(3, offset + want);
        prf(b, hc, sk_part, &s);
        None
    };
    let slot_out = TreeOut {
        auth: Some(&mut *auth),
        auth_leaf: want,
        sk_out: sk_out.as_deref_mut(),
    };
    if b.fors_tree(hc, root, a, offset, &prf_a, &leaf_a, slot_out, bulk) {
        return;
    }
    let mut ps = Stream::default();
    if bulk {
        prf_a.set_word(3, offset);
        b.prf_begin(&mut ps, hc, &prf_a);
    }
    let mut node_a = leaf_a;
    let mut fors_leaf = |idx: u32, out: &mut [u8]| {
        let li = offset + idx;
        let mut sk = [0u8; MAX_N];
        if bulk {
            b.prf_next(&mut ps, &mut sk[..n]);
            if idx == want
                && let Some(s) = sk_out.as_deref_mut()
            {
                s.copy_from_slice(&sk[..n]);
            }
        } else if b.fors_leaf(hc, out, &mut prf_a, &mut leaf_a, li) {
            return;
        } else {
            prf_a.set_word(3, li);
            prf(b, hc, &mut sk[..n], &prf_a);
        }
        leaf_a.set_word(3, li);
        b.thash(hc, out, &leaf_a, &sk[..n]);
        wipe(&mut sk);
    };
    tree_build(
        b,
        hc,
        root,
        a,
        &mut node_a,
        offset,
        leaf_fn!(&mut fors_leaf),
        Some(auth),
        want,
    );
    ps.wipe();
}

/// A FORS leaf from a revealed secret.
fn fors_leaf_from_secret<B: Backend + ?Sized>(
    b: &B,
    hc: &HashCtx,
    tree: u64,
    keypair: u32,
    idx: u32,
    sk: &[u8],
    out: &mut [u8],
) {
    let mut a = wots_adrs(b, types::FORS_TREE, 0, tree, keypair);
    a.set_word(3, idx);
    b.thash(hc, out, &a, sk);
}

// ---------------------------------------------------------------------------
// Positions
// ---------------------------------------------------------------------------

/// Each layer's tree and leaf.
struct Positions {
    tree: [u64; MAX_D],
    leaf: [u32; MAX_D],
}

/// FIPS 205 tree and leaf index from the digest, then each layer's leaf.
fn parse_positions(p: &Params, digest: &[u8]) -> Positions {
    let mut pos = Positions {
        tree: [0; MAX_D],
        leaf: [0; MAX_D],
    };
    let h0 = p.h(0);
    let tree_bits = p.total_height() - h0 as usize;
    let t = &digest[p.fors_digest_bytes()..];
    let tb = tree_bits.div_ceil(8);
    let mut idx_tree = t[..tb].iter().fold(0u64, |v, &x| (v << 8) | u64::from(x));
    if tree_bits < 64 {
        idx_tree &= (1u64 << tree_bits) - 1;
    }
    let idx_leaf = t[tb..tb + (h0 as usize).div_ceil(8)]
        .iter()
        .fold(0u32, |v, &x| (v << 8) | u32::from(x))
        & ((1u32 << h0) - 1);
    let mut leaf = [0u32; MAX_D];
    leaf[0] = idx_leaf;
    for (j, l) in leaf.iter_mut().enumerate().take(p.d()).skip(1) {
        *l = (idx_tree & ((1u64 << p.h(j)) - 1)) as u32;
        idx_tree >>= p.h(j);
    }
    let mut tree = 0u64;
    for j in (0..p.d()).rev() {
        pos.tree[j] = tree;
        pos.leaf[j] = leaf[j];
        tree = (tree << p.h(j)) | u64::from(leaf[j]);
    }
    pos
}

/// Whether every layer's leaf lies in its kept subtree (a pruned signer
/// grinds R until it does).
fn in_kept(p: &Params, pos: &Positions) -> bool {
    (0..p.d()).all(|j| pos.leaf[j] >> p.live[j] == 0)
}

// ---------------------------------------------------------------------------
// Keygen, sign, verify
// ---------------------------------------------------------------------------

/// A hash context with the key's seeds.
fn key_ctx<B: Backend + ?Sized>(p: &Params, b: &B, key: &Key) -> Result<HashCtx, Error> {
    if !p.backend_fits(b) {
        return Err(Error::BackendMismatch);
    }
    let n = p.n();
    Ok(HashCtx::new(
        b,
        &key.pk_seed[..n],
        &key.sk_seed[..p.sk_bytes()],
    ))
}

pub(crate) fn keygen<B: Backend + ?Sized>(
    p: &Params,
    b: &B,
    seed: &[u8],
    top_cache: Option<&mut [u8]>,
) -> Result<Key, Error> {
    if !p.is_valid() {
        return Err(Error::InvalidParams);
    }
    let (n, sl) = (p.n(), p.sk_bytes());
    if seed.len() != 2 * sl + n {
        return Err(Error::BadLength);
    }
    if top_cache
        .as_ref()
        .is_some_and(|c| c.len() < p.top_cache_bytes())
    {
        return Err(Error::BufferTooSmall);
    }
    let mut key = Key::zero();
    key.sk_seed[..sl].copy_from_slice(&seed[..sl]);
    key.sk_prf[..sl].copy_from_slice(&seed[sl..2 * sl]);
    key.pk_seed[..n].copy_from_slice(&seed[2 * sl..]);
    let hc = key_ctx(p, b, &key)?;
    let mut root = [0u8; MAX_N];
    layer_root(
        p,
        b,
        &hc,
        p.d() - 1,
        0,
        0,
        None,
        &mut root[..n],
        top_cache,
        None,
    );
    key.pk_root = root;
    Ok(key)
}

pub(crate) fn sign<B: Backend + ?Sized>(
    p: &Params,
    b: &B,
    key: &Key,
    msg: &[u8],
    opt_rand: Option<&[u8]>,
    top_cache: Option<&[u8]>,
    sig: &mut [u8],
) -> Result<usize, Error> {
    if !p.is_valid() {
        return Err(Error::InvalidParams);
    }
    let len = p.sig_bytes();
    if sig.len() < len || top_cache.is_some_and(|c| c.len() < p.top_cache_bytes()) {
        return Err(Error::BufferTooSmall);
    }
    if opt_rand.is_some_and(|r| r.len() != p.n()) {
        return Err(Error::BadLength);
    }
    let sig = &mut sig[..len];
    let r = sign_body(p, b, key, msg, opt_rand, top_cache, sig);
    if r.is_err() {
        wipe(sig);
    }
    r.map(|()| len)
}

fn sign_body<B: Backend + ?Sized>(
    p: &Params,
    b: &B,
    key: &Key,
    msg: &[u8],
    opt_rand: Option<&[u8]>,
    top_cache: Option<&[u8]>,
    sig: &mut [u8],
) -> Result<(), Error> {
    let (n, d, k) = (p.n(), p.d(), p.k());
    let hc = key_ctx(p, b, key)?;
    let pk_root = &key.pk_root[..n];

    // R and the digest; pruned sets grind R until every leaf is kept.
    let mut r0 = [0u8; MAX_N];
    let opt = opt_rand.unwrap_or(&key.pk_seed[..n]);
    // n bytes of SK.prf, also where SK.prf is longer (as the C: the longer
    // key only matters to the leanSPHINCS message modes).
    prf_msg(p, b, &hc, &key.sk_prf[..n], opt, msg, &mut r0[..n])?;
    let mut digest = [0u8; MAX_DIGEST];
    let m = p.digest_bytes();
    let mut pos = None;
    for c in 0..R_MAX_TRIES {
        let rc = &mut sig[..n];
        rc.copy_from_slice(&r0[..n]);
        for (i, x) in rc.iter_mut().rev().take(4).enumerate() {
            *x ^= (c >> (8 * i)) as u8;
        }
        h_msg(p, b, &hc, rc, pk_root, msg, &mut digest[..m])?;
        let ps = parse_positions(p, &digest[..m]);
        if in_kept(p, &ps) {
            pos = Some(ps);
            break;
        }
    }
    wipe(&mut r0);
    let pos = pos.ok_or(Error::Grinding)?;
    let mut off = n;

    // FORS, its roots streamed into T_k.
    let fors = (p.a() as usize + 1) * n;
    let roots_a = wots_adrs(b, types::FORS_ROOTS, 0, pos.tree[0], pos.leaf[0]);
    let mut st = Stream::default();
    b.t_begin(&mut st, &hc, &roots_a);
    let mut node = [0u8; MAX_N];
    for i in 0..k {
        let out = &mut sig[off..off + fors];
        fors_sign_tree(
            p,
            b,
            &hc,
            pos.tree[0],
            pos.leaf[0],
            i,
            &digest,
            out,
            &mut node[..n],
        );
        b.t_absorb(&mut st, &node[..n]);
        off += fors;
    }
    b.t_finish(&mut st, &mut node[..n]);

    // The hypertree, bottom up.
    let wb = p.wots_sig_bytes();
    for j in 0..d {
        let (tree, leaf) = (pos.tree[j], pos.leaf[j]);
        if !wots_sign(
            p,
            b,
            &hc,
            j as u32,
            tree,
            leaf,
            &node[..n],
            &mut sig[off..off + wb],
        ) {
            return Err(Error::Grinding);
        }
        off += wb;
        let ab = p.h(j) as usize * n;
        let mut root = [0u8; MAX_N];
        if j + 1 < d {
            let auth = Some(&mut sig[off..off + ab]);
            layer_root(p, b, &hc, j, tree, leaf, auth, &mut root[..n], None, None);
        } else {
            // The top layer: its path (from the cache, or rebuilt) is
            // released only if it leads to PK.root, so a wrong cached node
            // never leaves.
            let mut path = [0u8; MAX_TREE_H * MAX_N];
            let auth = Some(&mut path[..ab]);
            layer_root(
                p,
                b,
                &hc,
                j,
                tree,
                leaf,
                auth,
                &mut root[..n],
                None,
                top_cache,
            );
            if root[..n] != *pk_root {
                return Err(Error::RootMismatch);
            }
            sig[off..off + ab].copy_from_slice(&path[..ab]);
        }
        node = root;
        off += ab;
    }
    Ok(())
}

pub(crate) fn verify<B: Backend + ?Sized>(
    p: &Params,
    b: &B,
    pk_seed: &[u8],
    pk_root: &[u8],
    msg: &[u8],
    sig: &[u8],
) -> bool {
    let n = p.n();
    if !p.is_valid() || sig.len() != p.sig_bytes() || !p.backend_fits(b) {
        return false;
    }
    if pk_seed.len() != n || pk_root.len() != n {
        return false;
    }
    let hc = HashCtx::new(b, pk_seed, &[]);
    let mut digest = [0u8; MAX_DIGEST];
    let m = p.digest_bytes();
    if h_msg(p, b, &hc, &sig[..n], pk_root, msg, &mut digest[..m]).is_err() {
        return false;
    }
    let pos = parse_positions(p, &digest[..m]);
    let mut input = &sig[n..];

    let a = p.a();
    let roots_a = wots_adrs(b, types::FORS_ROOTS, 0, pos.tree[0], pos.leaf[0]);
    let mut st = Stream::default();
    b.t_begin(&mut st, &hc, &roots_a);
    let mut node = [0u8; MAX_N];
    for i in 0..p.k() {
        let leaf = bits(&digest, i * a as usize, a as usize) as u32;
        let offset = (i as u32) << a;
        let mut root = [0u8; MAX_N];
        fors_leaf_from_secret(
            b,
            &hc,
            pos.tree[0],
            pos.leaf[0],
            offset + leaf,
            &input[..n],
            &mut root[..n],
        );
        let mut fa = wots_adrs(b, types::FORS_TREE, 0, pos.tree[0], pos.leaf[0]);
        climb(
            b,
            &hc,
            &mut root[..n],
            leaf,
            &input[n..],
            a,
            &mut fa,
            offset,
        );
        b.t_absorb(&mut st, &root[..n]);
        input = &input[(a as usize + 1) * n..];
    }
    b.t_finish(&mut st, &mut node[..n]);

    for j in 0..p.d() {
        let mut leaf_node = [0u8; MAX_N];
        let (tree, leaf) = (pos.tree[j], pos.leaf[j]);
        if !wots_pk_from_sig(
            p,
            b,
            &hc,
            j as u32,
            tree,
            leaf,
            &node[..n],
            input,
            &mut leaf_node[..n],
        ) {
            return false;
        }
        input = &input[p.wots_sig_bytes()..];
        let mut ta = Adrs::new(b.adrs_layout());
        ta.set_layer(j as u32);
        ta.set_tree(tree);
        ta.set_type(types::TREE);
        climb(b, &hc, &mut leaf_node[..n], leaf, input, p.h(j), &mut ta, 0);
        node = leaf_node;
        input = &input[p.h(j) as usize * n..];
    }
    node[..n] == *pk_root
}
