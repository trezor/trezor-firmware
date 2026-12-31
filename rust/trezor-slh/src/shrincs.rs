//! SHRINCS (BIP 363 v0.2.0, bitcoin/bips#2407 at 0e04c85) on the shared
//! core, its stateless path only: the SLH-DSA fallback
//! ([`PARAMS_SHRINCS`]). Keygen also computes the
//! stateful FXMSS tree's root, which the public key carries and the
//! stateless path binds, so keys are the BIP's; stateful signatures are
//! neither made nor accepted. SHA-256 backends only.
//!
//! Stepped signing: a [`SignSession`](crate::SignSession) on
//! `PARAMS_SHRINCS` with [`ShrincsKey::slh_key`], the message [`frame`]d,
//! `opt_rand` None for the deterministic variant, writing to `sig[1..]`
//! after `sig[0] = FXMSS_HEIGHT`.

use crate::adrs::{Adrs, AdrsLayout};
use crate::core::{chain, prf, retype};
use crate::hash::{Backend, HashCtx, MsgFamily, Stream};
use crate::params::PARAMS_SHRINCS;
use crate::steps::SignMode;
use crate::util::wipe;
use crate::{Error, Key};

/// Hash bytes.
pub const N: usize = 16;
/// The stateful tree's height (the stateless signature's indicator).
pub const FXMSS_HEIGHT: u8 = 255;
/// An unbalanced stateful tree.
pub const SHAPE_UNBALANCED: u8 = 0;
/// A balanced stateful tree.
pub const SHAPE_BALANCED: u8 = 1;
/// The BIP's deepest balanced tree.
pub const BXMSS_MAX_DEPTH: u8 = 32;
/// The deepest balanced tree keygen computes (2^depth WOTS+C keys).
pub const BXMSS_AFFORDABLE_DEPTH: u8 = 8;
/// Secret key bytes.
pub const SECKEY_BYTES: usize = 82;
/// Public key bytes.
pub const PUBKEY_BYTES: usize = 48;
/// WOTS+C chains of the stateful keys.
pub const WOTS_C_CHAINS: u32 = 32;
/// A stateless signature: the indicator and the SLH-DSA signature.
pub const SL_SIG_BYTES: usize = 1 + 16 + 16 * 10 * 14 + 5 * (35 + 9) * 16;
/// BIP 363's cap on a message (Maximum Message Length): 2^61 - 384
/// bytes, what SHA-256 accepts behind the longest prefix; only a 64-bit
/// build can be handed more.
pub const MAX_MSG: u64 = (1 << 61) - 384;
/// The stateless path's prefix: 0 || len(ctx) || ctx || sf_root.
pub const PREFIX_MAX: usize = 2 + 255 + 16;

// Stateful address types (bip-0363.md, "ADRS Types").
const SF_WOTS_C_HASH: u32 = 16;
const SF_WOTS_C_PK: u32 = 17;
const SF_FXMSS_TREE: u32 = 18;
const SF_WOTS_C_PRF: u32 = 21;

/// The 82-byte SHRINCS secret key, parsed. Zeroed when dropped.
#[derive(Clone, PartialEq, Eq)]
pub struct ShrincsKey {
    /// SK.seed.
    pub sk_seed: [u8; 16],
    /// SK.prf.
    pub sk_prf: [u8; 16],
    /// PK.seed.
    pub pk_seed: [u8; 16],
    /// The stateless tree's root.
    pub sl_root: [u8; 16],
    /// The stateful tree's shape.
    pub shape: u8,
    /// The stateful tree's depth.
    pub depth: u8,
    /// The stateful tree's root.
    pub sf_root: [u8; 16],
}

impl Drop for ShrincsKey {
    fn drop(&mut self) {
        wipe(&mut self.sk_seed);
        wipe(&mut self.sk_prf);
    }
}

impl ShrincsKey {
    /// From the 82-byte encoding.
    pub fn parse(sk: &[u8; SECKEY_BYTES]) -> Self {
        let f = |o: usize| {
            let mut x = [0u8; 16];
            x.copy_from_slice(&sk[o..o + 16]);
            x
        };
        ShrincsKey {
            sk_seed: f(0),
            sk_prf: f(16),
            pk_seed: f(32),
            sl_root: f(48),
            shape: sk[64],
            depth: sk[65],
            sf_root: f(66),
        }
    }

    /// The 82-byte encoding.
    pub fn serialize(&self) -> [u8; SECKEY_BYTES] {
        let mut sk = [0u8; SECKEY_BYTES];
        sk[..16].copy_from_slice(&self.sk_seed);
        sk[16..32].copy_from_slice(&self.sk_prf);
        sk[32..48].copy_from_slice(&self.pk_seed);
        sk[48..64].copy_from_slice(&self.sl_root);
        sk[64] = self.shape;
        sk[65] = self.depth;
        sk[66..].copy_from_slice(&self.sf_root);
        sk
    }

    /// PK.seed || stateless root || stateful root.
    pub fn pubkey(&self) -> [u8; PUBKEY_BYTES] {
        let mut pk = [0u8; PUBKEY_BYTES];
        pk[..16].copy_from_slice(&self.pk_seed);
        pk[16..32].copy_from_slice(&self.sl_root);
        pk[32..].copy_from_slice(&self.sf_root);
        pk
    }

    /// The stateless path's SLH-DSA key.
    pub fn slh_key(&self) -> Key {
        let mut k = Key::zero();
        k.sk_seed[..16].copy_from_slice(&self.sk_seed);
        k.sk_prf[..16].copy_from_slice(&self.sk_prf);
        k.pk_seed[..16].copy_from_slice(&self.pk_seed);
        k.pk_root[..16].copy_from_slice(&self.sl_root);
        // The fallback's own set on SHA-256, always admissible where
        // SHRINCS is built; SK.prf as this key holds it, so a copy above
        // that went wrong is refused at signing.
        let _ = k.bind(
            &crate::params::PARAMS_SHRINCS,
            &crate::hash::Sha2,
            &self.sk_prf,
        );
        k
    }
}

fn is_sha256<B: Backend + ?Sized>(b: &B) -> bool {
    MsgFamily::of(b) == MsgFamily::Sha2
}

fn valid_structure(shape: u8, depth: u8) -> bool {
    if shape != SHAPE_UNBALANCED && shape != SHAPE_BALANCED || depth == 0 {
        return false;
    }
    // The BIP's limit, then what keygen can afford.
    !(shape == SHAPE_BALANCED && (depth > BXMSS_MAX_DEPTH || depth > BXMSS_AFFORDABLE_DEPTH))
}

// Out of line: a call where three inlined copies were 40 stores.
#[inline(never)]
fn sf_adrs(t: u32, height: u8, index: u64) -> Adrs {
    let mut a = Adrs::new(AdrsLayout::Compressed);
    a.set_layer(u32::from(height));
    a.set_tree(index);
    a.set_type(t);
    a
}

/// The stateful tree's root (keygen only): WOTS+C public keys (32 chains
/// of w = 16) as the leaves of an FXMSS tree.
struct Sf<'h, B: ?Sized> {
    b: &'h B,
    hc: &'h HashCtx,
    shape: u8,
    depth: u8,
}

impl<B: Backend + ?Sized> Sf<'_, B> {
    /// The WOTS+C public key of the leaf at (height, index).
    fn wc_leaf(&self, height: u8, index: u64, out: &mut [u8]) {
        // One address, its type changed for the key, the secrets and the
        // chains.
        let mut ch = sf_adrs(SF_WOTS_C_PK, height, index);
        let mut st = Stream::default();
        self.b.t_begin(&mut st, self.hc, &ch);
        let mut sk = ch;
        retype(
            &mut sk,
            SF_WOTS_C_PRF,
            u32::from(self.shape) << 24 | u32::from(self.depth) << 16,
        );
        retype(&mut ch, SF_WOTS_C_HASH, 0);
        let mut v = [0u8; N];
        for i in 0..WOTS_C_CHAINS {
            sk.set_word(2, i);
            prf(self.b, self.hc, &mut v, &sk);
            ch.set_word(2, i);
            chain(self.b, self.hc, &mut v, &ch, 0, 15);
            self.b.t_absorb(&mut st, &v);
        }
        self.b.t_finish(&mut st, out);
        wipe(&mut v);
    }

    fn parent(&self, height: u8, index: u64, l: &[u8; N], r: &[u8; N], out: &mut [u8; N]) {
        let mut pair = [0u8; 2 * N];
        pair[..N].copy_from_slice(l);
        pair[N..].copy_from_slice(r);
        let a = sf_adrs(SF_FXMSS_TREE, height, index);
        self.b.thash(self.hc, out, &a, &pair);
    }

    /// Node (index, height): unbalanced trees down the left spine,
    /// balanced ones recursively.
    fn node(&self, index: u64, height: u8, out: &mut [u8; N]) {
        let depth = FXMSS_HEIGHT - height;
        if self.shape == SHAPE_UNBALANCED {
            if index == 1 {
                self.wc_leaf(height, 1, out);
                return;
            }
            let mut cur = [0u8; N];
            let mut right = [0u8; N];
            self.wc_leaf(FXMSS_HEIGHT - self.depth, 0, &mut cur);
            for j in (depth..self.depth).rev() {
                self.wc_leaf(FXMSS_HEIGHT - (j + 1), 1, &mut right);
                let l = cur;
                self.parent(FXMSS_HEIGHT - j, 0, &l, &right, &mut cur);
            }
            *out = cur;
            return;
        }
        if depth == self.depth {
            self.wc_leaf(height, index, out);
            return;
        }
        let mut l = [0u8; N];
        let mut r = [0u8; N];
        self.node(index << 1, height - 1, &mut l);
        self.node((index << 1) + 1, height - 1, &mut r);
        self.parent(height, index, &l, &r, out);
    }
}

/// Key generation: seed is sk_seed || sk_prf || pk_seed; the stateful
/// tree's structure (shape, depth); `sl_top_cache` (top_cache_bytes of
/// PARAMS_SHRINCS) an optional output. Refused for an invalid structure, a
/// balanced one deeper than [`BXMSS_AFFORDABLE_DEPTH`], or a non-SHA-256
/// backend.
pub fn keygen(
    backend: &backend_ty!(),
    seed: &[u8; 48],
    shape: u8,
    depth: u8,
    sl_top_cache: Option<&mut [u8]>,
) -> Result<ShrincsKey, Error> {
    if !is_sha256(backend) {
        return Err(Error::BackendMismatch);
    }
    if !valid_structure(shape, depth) {
        return Err(Error::InvalidParams);
    }
    let sl = crate::core::keygen(&PARAMS_SHRINCS, backend, seed, sl_top_cache)?;
    let mut key = ShrincsKey {
        sk_seed: [0; 16],
        sk_prf: [0; 16],
        pk_seed: [0; 16],
        sl_root: [0; 16],
        shape,
        depth,
        sf_root: [0; 16],
    };
    key.sk_seed.copy_from_slice(&sl.sk_seed[..16]);
    key.sk_prf.copy_from_slice(&sl.sk_prf[..16]);
    key.pk_seed.copy_from_slice(&sl.pk_seed[..16]);
    key.sl_root.copy_from_slice(&sl.pk_root[..16]);
    let hc = HashCtx::new(backend, &key.pk_seed, &key.sk_seed);
    let sf = Sf {
        b: backend,
        hc: &hc,
        shape,
        depth,
    };
    sf.node(0, FXMSS_HEIGHT, &mut key.sf_root);
    Ok(key)
}

/// The stateless path signs 0 || len(ctx) || ctx || sf_root || msg,
/// binding the stateful key: this is its prefix, msg is hashed where the
/// caller has it ([`crate::sign_checked_framed`]), so its length is the
/// BIP's, not a buffer's.
pub fn prefix<'f>(
    sf_root: &[u8],
    msg: &[u8],
    ctx: &[u8],
    buf: &'f mut [u8; PREFIX_MAX],
) -> Result<&'f [u8], Error> {
    if ctx.len() > 255 || msg.len() as u64 > MAX_MSG || sf_root.len() != N {
        return Err(Error::BadLength);
    }
    let mut m = 0;
    for part in [&[0, ctx.len() as u8][..], ctx, sf_root] {
        buf[m..m + part.len()].copy_from_slice(part);
        m += part.len();
    }
    Ok(&buf[..m])
}

/// A stateless signature through [`sign_checked_framed`](crate::sign_checked_framed)
/// (`opt_rand` None for the deterministic variant; `top_cache` and `mode`
/// as there) into `sig` (at least [`SL_SIG_BYTES`]).
#[allow(clippy::too_many_arguments)]
pub fn sign_stateless(
    backend: &backend_ty!(),
    plat: &mut plat_ty!(),
    key: &ShrincsKey,
    msg: &[u8],
    ctx: &[u8],
    opt_rand: Option<&[u8]>,
    top_cache: Option<&[u8]>,
    mode: SignMode,
    sig: &mut [u8],
) -> Result<usize, Error> {
    if !is_sha256(backend) {
        return Err(Error::BackendMismatch);
    }
    if sig.len() < SL_SIG_BYTES {
        return Err(Error::BufferTooSmall);
    }
    let mut buf = [0u8; PREFIX_MAX];
    let pre = prefix(&key.sf_root, msg, ctx, &mut buf)?;
    let sl = key.slh_key();
    sig[0] = FXMSS_HEIGHT;
    let r = crate::steps::sign_checked_framed(
        &PARAMS_SHRINCS,
        backend,
        plat,
        mode,
        &sl,
        pre,
        msg,
        opt_rand,
        top_cache,
        &mut sig[1..],
    );
    r.map(|l| l + 1)
}

/// Verifies a stateless signature (a stateful one, any other indicator, is
/// refused).
#[cfg(any(slh_verify, slh_test_hooks))]
pub fn verify(backend: &backend_ty!(), pk: &[u8], msg: &[u8], ctx: &[u8], sig: &[u8]) -> bool {
    if !is_sha256(backend)
        || pk.len() != PUBKEY_BYTES
        || sig.len() != SL_SIG_BYTES
        || sig[0] != FXMSS_HEIGHT
    {
        return false;
    }
    let mut buf = [0u8; PREFIX_MAX];
    let Ok(pre) = prefix(&pk[32..], msg, ctx, &mut buf) else {
        return false;
    };
    crate::verifier::verify_framed(
        &PARAMS_SHRINCS,
        backend,
        &pk[..16],
        &pk[16..32],
        pre,
        msg,
        &sig[1..],
    )
}
