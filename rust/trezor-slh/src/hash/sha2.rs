//! FIPS 205 SLH-DSA-SHA2 category 1 (SHA-256 everywhere), in software.
//!
//! PK.seed is padded to one 64-byte block and compressed once per key, so
//! every hash starts from that midstate: F, H and PRF are one compression
//! for n = 16 (ADRSc || input fits one block: 22 + 2 * 16 = 54 <= 55).
//!
//! The fast build (sha2-opt) also fills the chain, WOTS-key and FORS-leaf
//! slots: the block is built once per chain and each step patches the hash
//! address and the value. `small` (sha2-small) leaves the slots empty.

use super::sha256::{IV, Sha256, compress, output};
use super::{Backend, HashCtx, MsgFamily, Stream};
use crate::adrs::{Adrs, AdrsLayout};

/// The SLH-DSA-SHA2 category 1 backend.
#[derive(Clone, Copy, Debug, Default)]
pub struct Sha2;

/// Stream of T: SHA-256 from the seed midstate, then ADRS.
#[inline]
fn sha_begin(hc: &HashCtx, adrs: &Adrs) -> Sha256 {
    let mut s = Sha256::from_midstate(hc.pre, 64);
    s.update(adrs.bytes());
    s
}

/// ADRS || input || padding as one block after the seed block, for at most
/// 55 bytes.
#[inline(always)]
fn block_init(adrs: &[u8], input: &[u8]) -> [u8; 64] {
    let al = adrs.len();
    let len = al + input.len();
    let mut block = [0u8; 64];
    block[..al].copy_from_slice(adrs);
    block[al..len].copy_from_slice(input);
    block[len] = 0x80;
    // Bit length including the seed block.
    block[60..].copy_from_slice(&(((64 + len) * 8) as u32).to_be_bytes());
    block
}

impl Backend for Sha2 {
    fn name(&self) -> &'static str {
        if cfg!(slh_small) {
            "sha2-small"
        } else {
            "sha2-opt"
        }
    }

    fn suite(&self) -> u32 {
        crate::hash::suite::SHA2
    }

    #[inline]
    fn adrs_layout(&self) -> AdrsLayout {
        AdrsLayout::Compressed
    }

    #[inline]
    fn msg_family(&self) -> MsgFamily {
        MsgFamily::Sha2
    }

    fn seed(&self, hc: &mut HashCtx) {
        let mut block = [0u8; 64];
        block[..hc.n()].copy_from_slice(hc.pk_seed());
        hc.pre = IV;
        compress(&mut hc.pre, &block);
    }

    #[inline]
    fn thash(&self, hc: &HashCtx, out: &mut [u8], adrs: &Adrs, input: &[u8]) {
        if adrs.len() + input.len() > 55 {
            let mut s = sha_begin(hc, adrs);
            s.update(input);
            s.finalize_into(out);
            return;
        }
        let block = block_init(adrs.bytes(), input);
        let mut h = hc.pre;
        compress(&mut h, &block);
        output(&h, out);
    }

    #[inline]
    fn t_begin(&self, st: &mut Stream, hc: &HashCtx, adrs: &Adrs) {
        *st = Stream::Sha256(sha_begin(hc, adrs));
    }

    #[inline]
    fn t_absorb(&self, st: &mut Stream, input: &[u8]) {
        if let Stream::Sha256(s) = st {
            s.update(input);
        }
    }

    #[inline]
    fn t_finish(&self, st: &mut Stream, out: &mut [u8]) {
        if let Stream::Sha256(s) = st {
            s.finalize_into(out);
        }
    }

    #[cfg(not(slh_small))]
    fn chain(&self, hc: &HashCtx, x: &mut [u8], adrs: &Adrs, start: u32, steps: u32) -> bool {
        opt::chain(hc, x, adrs, start, steps)
    }

    #[cfg(not(slh_small))]
    fn wots_leaf(
        &self,
        hc: &HashCtx,
        out: &mut [u8],
        p: &super::WotsParams,
        layer: u32,
        tree: u64,
        keypair: u32,
    ) -> bool {
        opt::wots_leaf(hc, out, p, layer, tree, keypair)
    }

    #[cfg(not(slh_small))]
    fn fors_leaf(
        &self,
        hc: &HashCtx,
        out: &mut [u8],
        prf: &mut Adrs,
        leaf: &mut Adrs,
        idx: u32,
    ) -> bool {
        opt::fors_leaf(hc, out, prf, leaf, idx)
    }
}

/// The slots of sha2-opt: one compression per F or PRF from a block built
/// once.
#[cfg(not(slh_small))]
mod opt {
    use super::{block_init, compress, output, sha_begin};
    use crate::adrs::{Adrs, AdrsLayout, types};
    use crate::hash::{HashCtx, WotsParams};
    use crate::util::{wipe, wipe_words};

    /// ADRS word w (1..3) inside a block whose ADRS is al bytes.
    #[inline(always)]
    fn block_word(block: &mut [u8; 64], al: usize, w: usize, v: u32) {
        let o = al - 4 * (4 - w);
        block[o..o + 4].copy_from_slice(&v.to_be_bytes());
    }

    /// One compression of block from the midstate, the value replaced by
    /// the output.
    #[inline(always)]
    fn block_hash(hc: &HashCtx, block: &mut [u8; 64], al: usize) {
        let mut h = hc.pre;
        compress(&mut h, block);
        output(&h, &mut block[al..al + hc.n()]);
    }

    pub(super) fn chain(hc: &HashCtx, x: &mut [u8], adrs: &Adrs, start: u32, steps: u32) -> bool {
        let (n, al) = (x.len(), adrs.len());
        if al + n > 55 {
            return false;
        }
        let mut block = block_init(adrs.bytes(), x);
        for i in start..start + steps {
            block_word(&mut block, al, 3, i);
            block_hash(hc, &mut block, al);
        }
        x.copy_from_slice(&block[al..al + n]);
        wipe(&mut block);
        true
    }

    pub(super) fn wots_leaf(
        hc: &HashCtx,
        out: &mut [u8],
        p: &WotsParams,
        layer: u32,
        tree: u64,
        keypair: u32,
    ) -> bool {
        let n = hc.n();
        let al = AdrsLayout::Compressed.len();
        if al + n > 55 {
            return false;
        }
        let mut a = Adrs::new(AdrsLayout::Compressed);
        a.set_layer(layer);
        a.set_tree(tree);
        let (mut pk, mut sk) = (a, a);
        pk.set_type(types::WOTS_PK);
        pk.set_word(1, keypair);
        sk.set_type(types::WOTS_PRF);
        sk.set_word(1, keypair);
        a.set_type(types::WOTS_HASH);
        a.set_word(1, keypair);
        let mut prf = block_init(sk.bytes(), &hc.sk_seed()[..n]);
        let mut ch = block_init(a.bytes(), &hc.sk_seed()[..n]);
        // The chains in p's order (`shuffle-chains`: a random start and
        // stride when signing), their ends into T_len in index order. This
        // slot ran them in index order whatever p said, so the chain
        // shuffle did nothing on this backend.
        let len = usize::from(p.len);
        let mut tops = [0u8; crate::MAX_WOTS_LEN * crate::MAX_N];
        let mut h = [0u32; 8];
        let mut i = p.first();
        for _ in 0..len {
            block_word(&mut prf, al, 2, i as u32);
            h = hc.pre;
            compress(&mut h, &prf);
            output(&h, &mut ch[al..al + n]);
            block_word(&mut ch, al, 2, i as u32);
            for j in 0..u32::from(p.w) - 1 {
                block_word(&mut ch, al, 3, j);
                block_hash(hc, &mut ch, al);
            }
            tops[i * n..(i + 1) * n].copy_from_slice(&ch[al..al + n]);
            i = p.next(i);
        }
        let mut st = sha_begin(hc, &pk);
        st.update(&tops[..len * n]);
        st.finalize_into(out);
        wipe(&mut tops);
        wipe_words(&mut h);
        wipe(&mut prf);
        wipe(&mut ch);
        st.wipe();
        true
    }

    pub(super) fn fors_leaf(
        hc: &HashCtx,
        out: &mut [u8],
        prf: &mut Adrs,
        leaf: &mut Adrs,
        idx: u32,
    ) -> bool {
        let (n, al) = (hc.n(), prf.len());
        if al + n > 55 {
            return false;
        }
        prf.set_word(3, idx);
        leaf.set_word(3, idx);
        let mut block = block_init(prf.bytes(), &hc.sk_seed()[..n]);
        block_hash(hc, &mut block, al);
        block[..al].copy_from_slice(leaf.bytes());
        block_hash(hc, &mut block, al);
        out.copy_from_slice(&block[al..al + n]);
        wipe(&mut block);
        true
    }
}
