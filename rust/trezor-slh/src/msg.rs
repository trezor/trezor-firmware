//! Message hashing (`slh_msg.c`): R = PRF_msg(SK.prf, opt_rand, M) and the
//! digest H_msg(R, PK.seed, PK.root, M). FIPS 205 SHA-2 or SHAKE by the
//! backend's family, else its T; and the schemes' own message modes:
//! ZIP 274 (randomizer, digest, digit hash, derived siblings on BLAKE2),
//! leanSPHINCS-128 and leanSPHINCS-160 (Keccak-256).

// Items some configurations leave unused (the default one uses them all).
#![cfg_attr(
    not(all(slh_unit_check, slh_harden_infect, slh_shuffle_fors)),
    allow(dead_code, unused_imports, unused_variables, unused_mut)
)]

use crate::Error;
#[cfg(any(slh_bonsai, slh_leansphincs160, slh_leansphincs128))]
use crate::adrs::{Adrs, types};
#[cfg(any(slh_bonsai, slh_leansphincs160, slh_leansphincs128))]
use crate::hash::Stream;
#[cfg(slh_bonsai)]
use crate::hash::blake2::{Blake2b, Blake2s};
#[cfg(feature = "shake")]
use crate::hash::keccak::Sponge;
#[cfg(any(slh_leansphincs160, slh_leansphincs128))]
use crate::hash::keccak::keccak256;
#[cfg(feature = "sha2")]
use crate::hash::sha256::{Sha256, hmac_sha256};
#[cfg(slh_hash_blake2s)]
use crate::hash::slh_blake2s;
use crate::hash::{Backend, HashCtx, MsgFamily};
use crate::params::{MsgMode, Params};
#[allow(unused_imports)]
use crate::util::wipe;

/// leanSPHINCS-128: M' = 0x00 || 0x0b || "leanSPHINCS" || M (Digest.lean).
#[cfg(slh_leansphincs128)]
const LEANSPHINCS128_TAG: [u8; 13] = *b"\x00\x0bleanSPHINCS";

/// leanSPHINCS-160: FIPS 205's framing of M under the context "leanSPHINCS:160-v1".
#[cfg(slh_leansphincs160)]
const LEANSPHINCS160_FRAME: [u8; 20] = *b"\x00\x12leanSPHINCS:160-v1";

/// A message as two parts hashed one after the other (the C's `slh_msgv`):
/// a prefix (a scheme's framing, BIP 363's 0 || len(ctx) || ctx || sf_root)
/// and the caller's bytes, so a message of any length is hashed in place.
#[derive(Clone, Copy)]
pub(crate) struct Msg<'a> {
    pub(crate) pre: &'a [u8],
    pub(crate) body: &'a [u8],
}

impl<'a> Msg<'a> {
    /// The message without a prefix.
    pub(crate) fn plain(body: &'a [u8]) -> Self {
        Msg { pre: &[], body }
    }
    /// The message, or none of it (`skip`: host tests, the hooks that
    /// skip its absorption in a derivation of R).
    pub(crate) fn unless(self, skip: bool) -> Self {
        if skip {
            Msg {
                pre: &[],
                body: &[],
            }
        } else {
            self
        }
    }
    /// SHA-256 of the prefix and the bytes (to tell a changed message).
    pub(crate) fn sha256(&self) -> [u8; 32] {
        let mut h = crate::hash::sha256::Sha256::new();
        h.update(self.pre);
        h.update(self.body);
        let mut d = [0u8; 32];
        h.finalize_into(&mut d);
        d
    }
}

/// The randomizer R and its candidates while grinding (pruned sets).
pub(crate) enum RBase {
    /// R0, a candidate R0 with the counter folded in.
    Plain([u8; crate::MAX_N]),
    /// ZIP 274: the keyed BLAKE2b state after S || M'.
    #[cfg(slh_bonsai)]
    Zip(Blake2b),
}

impl RBase {
    /// The state R's candidates come from (`prf_msg`, or ZIP 274's base).
    pub(crate) fn begin<B: Backend + ?Sized>(
        p: &Params,
        b: &B,
        hc: &HashCtx,
        sk_prf: &[u8],
        opt_rand: &[u8],
        msg: Msg<'_>,
        poison: u8,
    ) -> Result<Self, Error> {
        #[cfg(slh_bonsai)]
        if p.msg_mode == MsgMode::Zip274 {
            // Candidate c is its own keyed hash, no opt_rand.
            return Ok(RBase::Zip(zip_rnd_begin(hc, &sk_prf[..hc.n()], msg)));
        }
        // Poisoned, each derivation its own value (`r-twice`): a skipped
        // derivation gives a value the other does not repeat.
        let mut r0 = [poison; crate::MAX_N];
        let n = hc.n();
        prf_msg(p, b, hc, sk_prf, opt_rand, msg, &mut r0[..n])?;
        Ok(RBase::Plain(r0))
    }

    /// Candidate c into r (n bytes): R0 with c XORed into its last bytes,
    /// leanSPHINCS-160's R0 + c (big-endian, modulo 2^(8 n)), ZIP 274's own hash.
    pub(crate) fn candidate(&self, p: &Params, c: u32, r: &mut [u8]) {
        let n = r.len();
        match self {
            RBase::Plain(r0) => {
                r.copy_from_slice(&r0[..n]);
                if cfg!(slh_leansphincs160) && p.msg_mode == MsgMode::LeanSphincs160 {
                    let mut carry = c;
                    for x in r.iter_mut().rev() {
                        if carry == 0 {
                            break;
                        }
                        carry += u32::from(*x);
                        *x = carry as u8;
                        carry >>= 8;
                    }
                } else {
                    for (i, x) in r.iter_mut().rev().take(4).enumerate() {
                        *x ^= (c >> (8 * i)) as u8;
                    }
                }
            }
            #[cfg(slh_bonsai)]
            RBase::Zip(base) => zip_rnd(base, c, r),
        }
    }

    /// Zeroes the state.
    pub(crate) fn wipe(&mut self) {
        match self {
            RBase::Plain(r0) => wipe(r0),
            #[cfg(slh_bonsai)]
            RBase::Zip(b) => b.wipe(),
        }
    }
}

// ---------------------------------------------------------------------------
// ZIP 274 (Bonsai): its own message digest, randomizer, digit hash and
// derived siblings, on BLAKE2 (zip-0274.md, "Hash functions", "Signing").
// ---------------------------------------------------------------------------

#[cfg(slh_bonsai)]
const ZIP_MSG: [u8; 16] = *b"ZPQMSGv1\0\0\0\0\0\0\0\0";
#[cfg(slh_bonsai)]
const ZIP_DGS: [u8; 16] = *b"ZPQDGSv1\0\0\0\0\0\0\0\0";
#[cfg(slh_bonsai)]
const ZIP_RND: [u8; 16] = *b"ZPQRNDv1\0\0\0\0\0\0\0\0";
#[cfg(slh_bonsai)]
const ZIP_PRN: [u8; 16] = *b"ZPQPRNv1\0\0\0\0\0\0\0\0";
#[cfg(slh_bonsai)]
const ZIP_WOT: [u8; 8] = *b"ZPQWOTv1";

/// D = BLAKE2b^DGS(R || S || BLAKE2b^MSG(R || S || PK.root || M')).
#[cfg(slh_bonsai)]
fn zip_digest(hc: &HashCtx, r: &[u8], pk_root: &[u8], msg: Msg<'_>, d: &mut [u8; 64]) {
    let mut inner = [0u8; 64];
    let mut b = Blake2b::new(64, &[], &ZIP_MSG);
    b.update(r);
    b.update(hc.pk_seed());
    b.update(pk_root);
    b.update(msg.pre);
    b.update(msg.body);
    b.finalize_into(&mut inner);
    let mut b = Blake2b::new(64, &[], &ZIP_DGS);
    b.update(r);
    b.update(hc.pk_seed());
    b.update(&inner);
    b.finalize_into(d);
}

/// Randomizer candidates: BLAKE2b^RND keyed with SK.prf over S || M' || c;
/// the state after M'.
#[cfg(slh_bonsai)]
fn zip_rnd_begin(hc: &HashCtx, sk_prf: &[u8], msg: Msg<'_>) -> Blake2b {
    let mut b = Blake2b::new(64, sk_prf, &ZIP_RND);
    b.update(hc.pk_seed());
    b.update(msg.pre);
    b.update(msg.body);
    b
}

#[cfg(slh_bonsai)]
fn zip_rnd(base: &Blake2b, c: u32, r: &mut [u8]) {
    let mut b = base.clone();
    let mut out = [0u8; 64];
    b.update(&c.to_be_bytes());
    b.finalize_into(&mut out);
    r.copy_from_slice(&out[..r.len()]);
    wipe(&mut out);
    b.wipe();
}

/// The derived sibling at height z of a pruned tree: BLAKE2b^PRN keyed with
/// SK.prf over S || A, A of type 2 at the layer and tree, words (0, z, 1).
#[cfg(slh_bonsai)]
pub(crate) fn zip_sibling(hc: &HashCtx, layer: u32, tree: u64, z: u32, out: &mut [u8]) {
    let mut a = Adrs::new(crate::adrs::AdrsLayout::Compressed);
    a.set_layer(layer);
    a.set_tree(tree);
    a.set_type(types::TREE);
    a.set_word(2, z);
    a.set_word(3, 1);
    zip_sibling_adrs(hc, &a, out);
}

/// The sibling of a given address (`prune_up` derives each one twice, the
/// second address built another way).
#[cfg(slh_bonsai)]
pub(crate) fn zip_sibling_adrs(hc: &HashCtx, a: &Adrs, out: &mut [u8]) {
    let mut b = Blake2b::new(64, hc.sk_prf(), &ZIP_PRN);
    b.update(hc.pk_seed());
    b.update(a.bytes());
    let mut full = [0u8; 64];
    b.finalize_into(&mut full);
    out.copy_from_slice(&full[..out.len()]);
    wipe(&mut full);
    b.wipe();
}

/// The WOTS+C digit hash G = BLAKE2s^WOT(S || A || V || c), its first block
/// kept between counters with the same upper 24 bits.
#[cfg(slh_bonsai)]
pub(crate) struct ZipDigits {
    prefix: Blake2s,
    base: Blake2s,
    upper: u32,
}

#[cfg(slh_bonsai)]
impl ZipDigits {
    pub(crate) fn new(hc: &HashCtx, layer: u32, tree: u64, leaf: u32, v: &[u8]) -> Self {
        let mut a = Adrs::new(crate::adrs::AdrsLayout::Compressed);
        a.set_layer(layer);
        a.set_tree(tree);
        a.set_type(types::WOTS_HASH);
        a.set_word(1, leaf);
        let mut prefix = Blake2s::new(32, &[], &ZIP_WOT);
        prefix.update(hc.pk_seed());
        prefix.update(a.bytes());
        prefix.update(&v[..hc.n()]);
        ZipDigits {
            base: prefix.clone(),
            prefix,
            upper: u32::MAX,
        }
    }

    pub(crate) fn hash(&mut self, c: u32, g: &mut [u8]) {
        let cb = c.to_be_bytes();
        if self.upper != c >> 8 {
            self.base = self.prefix.clone();
            self.base.update(&cb[..3]);
            self.upper = c >> 8;
        }
        let mut s = self.base.clone();
        s.update(&cb[3..]);
        s.finalize_into(g);
    }
}

/// R into `r` (n bytes).
// (Without any backend's feature, every family's arm is left out.)
#[cfg_attr(
    not(any(
        feature = "sha2",
        feature = "shake",
        slh_bonsai,
        slh_leansphincs160,
        slh_leansphincs128
    )),
    allow(unreachable_code)
)]
pub(crate) fn prf_msg<B: Backend + ?Sized>(
    p: &Params,
    b: &B,
    hc: &HashCtx,
    sk_prf: &[u8],
    opt_rand: &[u8],
    msg: Msg<'_>,
    r: &mut [u8],
) -> Result<(), Error> {
    // The context is for the schemes' own hashes and the T family.
    let _ = hc;
    let n = r.len();
    match p.msg_mode {
        MsgMode::Default => {}
        #[cfg(slh_leansphincs160)]
        MsgMode::LeanSphincs160 => {
            // R0 = Keccak-256(SK.prf[32] || PK.seed || FRAME || M)[:n].
            let mut out = [0u8; 32];
            keccak256(
                &[
                    sk_prf,
                    hc.pk_seed(),
                    &LEANSPHINCS160_FRAME,
                    msg.pre,
                    msg.body,
                ],
                &mut out,
            );
            r.copy_from_slice(&out[..n]);
            wipe(&mut out);
            return Ok(());
        }
        #[cfg(slh_leansphincs128)]
        MsgMode::LeanSphincs128 => {
            // R = Keccak-256(SK.prf[32] || PK.seed || M')[:n], deterministic.
            let mut out = [0u8; 32];
            keccak256(
                &[sk_prf, hc.pk_seed(), &LEANSPHINCS128_TAG, msg.pre, msg.body],
                &mut out,
            );
            r.copy_from_slice(&out[..n]);
            wipe(&mut out);
            return Ok(());
        }
        #[allow(unreachable_patterns)]
        _ => return Err(Error::Unsupported),
    }
    // FIPS 205 takes n bytes of SK.prf, also where it is longer (as the C).
    let Some(sk_prf) = sk_prf.get(..n) else {
        return Err(Error::BadLength);
    };
    match MsgFamily::of(b) {
        #[cfg(feature = "sha2")]
        MsgFamily::Sha2 => {
            // HMAC-SHA-256(SK.prf, opt_rand || M); the key is n < 64 bytes.
            let mut out = [0u8; 32];
            hmac_sha256(sk_prf, &[opt_rand, msg.pre, msg.body], &mut out);
            let Some(r0) = out.get(..n) else {
                return Err(Error::BadLength);
            };
            r.copy_from_slice(r0);
            wipe(&mut out);
        }
        #[cfg(feature = "shake")]
        MsgFamily::Shake => {
            let mut k = Sponge::shake256();
            k.absorb(sk_prf);
            k.absorb(opt_rand);
            k.absorb(msg.pre);
            k.absorb(msg.body);
            k.finalize();
            k.squeeze(r);
            k.wipe(); // invertible: SK.prf would come back
        }
        #[cfg(slh_hash_blake2s)]
        MsgFamily::Blake2s => {
            // R = BLAKE2s-256(frame "SLH-R/v0" || SK.prf || opt_rand || M)[:n].
            slh_blake2s::hash(b'R', &[sk_prf, opt_rand, msg.pre, msg.body], r);
        }
        #[cfg(any(slh_bonsai, slh_leansphincs160, slh_leansphincs128))]
        MsgFamily::T => {
            let mut a = Adrs::of(b);
            a.set_type(types::MSG_RANDOM);
            let mut st = Stream::default();
            b.t_begin(&mut st, hc, &a);
            b.t_absorb(&mut st, sk_prf);
            b.t_absorb(&mut st, opt_rand);
            b.t_absorb(&mut st, msg.pre);
            b.t_absorb(&mut st, msg.body);
            b.t_finish(&mut st, r);
            st.wipe();
        }
        #[allow(unreachable_patterns)]
        _ => return Err(Error::Unsupported),
    }
    Ok(())
}

/// The digest H_msg(R, PK.seed, PK.root, M), `out.len()` bytes.
#[cfg_attr(
    not(any(
        feature = "sha2",
        feature = "shake",
        slh_bonsai,
        slh_leansphincs160,
        slh_leansphincs128
    )),
    allow(unreachable_code)
)]
pub(crate) fn h_msg<B: Backend + ?Sized>(
    p: &Params,
    b: &B,
    hc: &HashCtx,
    r: &[u8],
    pk_root: &[u8],
    msg: Msg<'_>,
    out: &mut [u8],
) -> Result<(), Error> {
    match p.msg_mode {
        MsgMode::Default => {}
        #[cfg(slh_leansphincs160)]
        MsgMode::LeanSphincs160 => {
            // Keccak-256(R || PK.seed || PK.root || FRAME || M): the FORS
            // indices, then the index as FIPS 205 lays it out (m <= 32).
            let mut d = [0u8; 32];
            keccak256(
                &[
                    r,
                    hc.pk_seed(),
                    pk_root,
                    &LEANSPHINCS160_FRAME,
                    msg.pre,
                    msg.body,
                ],
                &mut d,
            );
            out.copy_from_slice(&d[..out.len()]);
            return Ok(());
        }
        #[cfg(slh_bonsai)]
        MsgMode::Zip274 => {
            let mut d = [0u8; 64];
            zip_digest(hc, r, pk_root, msg, &mut d);
            out.copy_from_slice(&d[..out.len()]);
            return Ok(());
        }
        #[cfg(slh_leansphincs128)]
        MsgMode::LeanSphincs128 => {
            // Keccak-256(R || PK.seed || PK.root || M || BE32(i)), i = 0, ..
            for (i, chunk) in out.chunks_mut(32).enumerate() {
                let mut block = [0u8; 32];
                let ib = (i as u32).to_be_bytes();
                keccak256(
                    &[r, hc.pk_seed(), pk_root, msg.pre, msg.body, &ib],
                    &mut block,
                );
                chunk.copy_from_slice(&block[..chunk.len()]);
            }
            return Ok(());
        }
        #[allow(unreachable_patterns)]
        _ => return Err(Error::Unsupported),
    }
    match MsgFamily::of(b) {
        #[cfg(feature = "sha2")]
        MsgFamily::Sha2 => {
            // MGF1-SHA-256(R || PK.seed || SHA-256(R || PK.seed || PK.root || M))
            let n = hc.n();
            let pk_seed = hc.pk_seed();
            if r.len() != n || pk_seed.len() != n {
                return Err(Error::BadLength);
            }
            let mut seed = [0u8; 2 * crate::MAX_N + 36];
            let mut h = Sha256::new();
            h.update(r);
            h.update(pk_seed);
            h.update(pk_root);
            h.update(msg.pre);
            h.update(msg.body);
            seed[..n].copy_from_slice(r);
            seed[n..2 * n].copy_from_slice(pk_seed);
            h.finalize_into(&mut seed[2 * n..2 * n + 32]);
            // A block of 32 bytes per counter, the last one cut.
            let mut rest = out;
            let mut i = 0u32;
            while !rest.is_empty() {
                seed[2 * n + 32..2 * n + 36].copy_from_slice(&i.to_be_bytes());
                let block = Sha256::digest(&seed[..2 * n + 36]);
                let (chunk, tail) = rest.split_at_mut(rest.len().min(32));
                chunk.copy_from_slice(&block[..chunk.len()]);
                rest = tail;
                i += 1;
            }
        }
        #[cfg(feature = "shake")]
        MsgFamily::Shake => {
            let mut k = Sponge::shake256();
            k.absorb(r);
            k.absorb(hc.pk_seed());
            k.absorb(pk_root);
            k.absorb(msg.pre);
            k.absorb(msg.body);
            k.finalize();
            k.squeeze(out);
        }
        #[cfg(slh_hash_blake2s)]
        MsgFamily::Blake2s => {
            // D = BLAKE2s-256(frame "SLH-D/v0" || R || PK.seed || PK.root || M):
            // its first m bytes for m <= 32 (128s); else (128f, m = 34) the
            // blocks BLAKE2s-256(frame "SLH-M/v0" || R || PK.seed || D ||
            // BE32(i)), i = 0, 1, .., cut to m.
            let mut d = [0u8; 32];
            slh_blake2s::hash(b'D', &[r, hc.pk_seed(), pk_root, msg.pre, msg.body], &mut d);
            if let Some(first) = d.get(..out.len()) {
                out.copy_from_slice(first);
            } else {
                for (i, chunk) in out.chunks_mut(32).enumerate() {
                    let mut block = [0u8; 32];
                    let ib = (i as u32).to_be_bytes();
                    slh_blake2s::hash(b'M', &[r, hc.pk_seed(), &d, &ib], &mut block);
                    chunk.copy_from_slice(&block[..chunk.len()]);
                }
            }
        }
        #[cfg(any(slh_bonsai, slh_leansphincs160, slh_leansphincs128))]
        MsgFamily::T => {
            let n = r.len();
            for (i, chunk) in out.chunks_mut(n).enumerate() {
                let mut a = Adrs::of(b);
                a.set_type(types::MSG_DIGEST);
                a.set_word(3, i as u32);
                let mut st = Stream::default();
                let mut block = [0u8; crate::MAX_N];
                b.t_begin(&mut st, hc, &a);
                b.t_absorb(&mut st, r);
                b.t_absorb(&mut st, pk_root);
                b.t_absorb(&mut st, msg.pre);
                b.t_absorb(&mut st, msg.body);
                b.t_finish(&mut st, &mut block[..n]);
                chunk.copy_from_slice(&block[..chunk.len()]);
            }
        }
        #[allow(unreachable_patterns)]
        _ => return Err(Error::Unsupported),
    }
    Ok(())
}
