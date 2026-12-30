//! Verification: the root a signature leads to, compared with PK.root. It
//! shares the signer's hashing and decoding (core.rs) and nothing of its
//! state. Built with `verify` (and in the host tests, which check what the
//! signer makes).

use crate::adrs::{Adrs, types};
use crate::core::{
    chain, parse_positions, retype, tree_node, wots_adrs, wots_digits_plain, wotsc_encode,
};
use crate::hash::{Backend, HashCtx, Stream};
use crate::msg::{Msg, h_msg};
use crate::params::Params;
use crate::util::bits;
use crate::{MAX_D, MAX_DIGEST, MAX_N, MAX_WOTS_LEN};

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
fn take<'a>(input: &mut &'a [u8], len: usize) -> Option<&'a [u8]> {
    let (head, rest) = input.split_at_checked(len)?;
    *input = rest;
    Some(head)
}

/// The WOTS+C encoding of `msg` under key (layer, tree, keypair) at counter
/// `c` (the verifier's hash; the signer's search keeps what the counters
/// share).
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
    enc: &mut [u8; MAX_N],
) {
    let n = p.n();
    #[cfg(slh_bonsai)]
    if p.msg_mode == crate::MsgMode::Zip274 {
        crate::msg::ZipDigits::new(hc, layer, tree, keypair, msg).hash(c, enc);
        return;
    }
    let a = wots_adrs(b, types::WOTSC_ENCODE, layer, tree, keypair);
    let mut input = [0u8; MAX_N + 4];
    input[..n].copy_from_slice(&msg[..n]);
    input[n..n + 4].copy_from_slice(&c.to_be_bytes());
    b.thash(hc, &mut enc[..n], &a, &input[..n + 4]);
}

/// The leaf (WOTS public key) that sig commits the message in `node` to,
/// into `node`; false for a WOTS+C counter whose encoding is not
/// acceptable. sig: [counter], then the chain values. `a` is left as the
/// address of the tree's nodes (TREE).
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
) -> bool {
    let n = p.n();
    let mut digits = [0u8; MAX_WOTS_LEN];
    let chains = if !p.wotsc() {
        if !wots_digits_plain(p, node, &mut digits) {
            return false;
        }
        sig
    } else {
        // The encoding at the signed counter only.
        let Some((ctr, chains)) = sig.split_first_chunk::<4>() else {
            return false;
        };
        let mut enc = [0u8; MAX_N];
        let c = u32::from_be_bytes(*ctr);
        wotsc_enc(p, b, hc, layer, tree, keypair, node, c, &mut enc);
        if !wotsc_encode(p, &enc, &mut digits) {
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

/// Whether `sig` is a signature of `msg` under PK.seed and PK.root.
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

fn verify_msg<B: Backend + ?Sized>(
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
    let mut root = [0u8; MAX_N];
    verify_root(p, b, &hc, pk_root, msg, sig, &mut root).is_some() && root[..n] == *pk_root
}

/// The root sig leads to, into root; None: not a signature of this set (a
/// WOTS+C counter that is not acceptable; every part is taken off sig by
/// its length). The comparison with PK.root is the caller's; pk_root is an
/// input of H_msg.
fn verify_root<B: Backend + ?Sized>(
    p: &Params,
    b: &B,
    hc: &HashCtx,
    pk_root: &[u8],
    msg: Msg<'_>,
    mut sig: &[u8],
    root: &mut [u8; MAX_N],
) -> Option<()> {
    let n = p.n();
    let sig = &mut sig;
    let mut digest = [0u8; MAX_DIGEST];
    let d = digest.get_mut(..p.digest_bytes())?;
    h_msg(p, b, hc, take(sig, n)?, pk_root, msg, d).ok()?;
    let pos = parse_positions(p, d);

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
        let secret = take(sig, n)?;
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
        let auth = take(sig, a as usize * n)?;
        climb(b, hc, &mut node[..n], leaf, auth, &mut adrs, offset);
        b.t_absorb(&mut st, &node[..n]);
    }
    b.t_finish(&mut st, &mut node[..n]);

    // The hypertree: each layer's WOTS key from its signature, then up.
    for j in 0..p.d().min(MAX_D) {
        let (tree, leaf) = (pos.tree[j], pos.leaf[j]);
        let wots = take(sig, p.wots_sig_bytes())?;
        let layer = j as u32;
        if !wots_pk_from_sig(p, b, hc, layer, tree, leaf, &mut node[..n], wots, &mut adrs) {
            return None;
        }
        let auth = take(sig, p.h(j) as usize * n)?;
        climb(b, hc, &mut node[..n], leaf, auth, &mut adrs, 0);
    }
    root[..n].copy_from_slice(&node[..n]);
    Some(())
}
