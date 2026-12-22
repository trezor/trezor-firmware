//! Bonsai, ZIP 274 (zcash/zips zip-0274.md; reference valargroup/bonsai,
//! ZPQ-B2SB-160; `slh_bonsai.c`) on the shared core: key derivation from
//! the 40-byte secret K and the public seed S, the message with its context
//! (M'), and signing and verification by
//! [`PARAMS_BONSAI`] (regular key) or
//! [`PARAMS_BONSAI_CUSTODY`] (high-volume
//! key), on the [`Blake2`] backend.
//!
//! Stepped signing: a [`SignSession`](crate::SignSession) on [`params`]
//! with the [`Blake2`] backend and the [`frame`]d message (opt_rand is
//! ignored: the ZIP's randomizer is deterministic).

use crate::hash::Blake2;
use crate::hash::blake2::Blake2b;
use crate::params::{PARAMS_BONSAI, PARAMS_BONSAI_CUSTODY, Params};
use crate::steps::{SignMode, sign_checked};
use crate::util::wipe;
use crate::{Error, Key};

/// Hash bytes.
pub const N: usize = 20;
/// The secret K.
pub const SECRET_BYTES: usize = 40;
/// Public key bytes: S || PK.root.
pub const PK_BYTES: usize = 40;
/// Signature bytes.
pub const SIG_BYTES: usize = 7812;
/// The longest context.
pub const MAX_CTX: usize = 255;
/// The longest message signed or verified here.
pub const MAX_MSG: usize = 512;
/// The framed message's largest size.
pub const FRAME_MAX: usize = 2 + MAX_CTX + MAX_MSG;

/// paramHash = BLAKE2b-512 of the 171-byte parameter block P (zip-0274.md,
/// "Parameters").
pub const PARAM_HASH: [u8; 64] = [
    0xed, 0xf0, 0xbd, 0x5e, 0x5b, 0x93, 0xb2, 0x83, 0x9f, 0x6d, 0xa2, 0x09, 0x45, 0x99, 0x80, 0x0a,
    0xe7, 0xc9, 0x64, 0xa6, 0xc3, 0xe3, 0x66, 0xdc, 0x35, 0x7a, 0x8a, 0x1d, 0x2b, 0xce, 0x89, 0x07,
    0xb6, 0x4a, 0xfd, 0x35, 0x70, 0x38, 0xe3, 0xba, 0xad, 0x5d, 0xae, 0xba, 0x66, 0xcb, 0x9a, 0x45,
    0x73, 0x99, 0xce, 0x16, 0x6d, 0x23, 0xbc, 0xb9, 0xa2, 0x6c, 0x48, 0xf7, 0xdf, 0x1a, 0x3e, 0x8a,
];

/// A key's mode.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Mode {
    /// Pruned trees (7/7/9 of 8/8/16 kept), 2^21 budget.
    Regular = 0,
    /// Every tree in full, 2^28 budget (keygen builds 2^16 top leaves).
    Custody = 1,
}

/// The parameter set of a mode.
pub fn params(mode: Mode) -> &'static Params {
    match mode {
        Mode::Regular => &PARAMS_BONSAI,
        Mode::Custody => &PARAMS_BONSAI_CUSTODY,
    }
}

/// truncate20(BLAKE2b_K(mode || role || paramHash)).
fn secret_seed(secret: &[u8; SECRET_BYTES], mode: u8, role: u8, out: &mut [u8]) {
    let mut b = Blake2b::new(64, secret, &[]);
    b.update(&[mode, role]);
    b.update(&PARAM_HASH);
    let mut tag = [0u8; 64];
    b.finalize_into(&mut tag);
    out.copy_from_slice(&tag[..N]);
    wipe(&mut tag);
    b.wipe();
}

/// SK.seed and SK.prf from K, S as given; then the tree (`top_cache`: an
/// optional output, top_cache_bytes of [`params`]`(mode)`).
pub fn keygen(
    secret: &[u8; SECRET_BYTES],
    pk_seed: &[u8; N],
    mode: Mode,
    top_cache: Option<&mut [u8]>,
) -> Result<Key, Error> {
    let mut seed = [0u8; 3 * N];
    secret_seed(secret, mode as u8, 0, &mut seed[..N]);
    secret_seed(secret, mode as u8, 1, &mut seed[N..2 * N]);
    seed[2 * N..].copy_from_slice(pk_seed);
    let r = crate::core::keygen(params(mode), fixed_backend!(Blake2), &seed, top_cache);
    wipe(&mut seed);
    r
}

/// S || PK.root.
pub fn pubkey(key: &Key) -> [u8; PK_BYTES] {
    let mut pk = [0u8; PK_BYTES];
    pk[..N].copy_from_slice(&key.pk_seed[..N]);
    pk[N..].copy_from_slice(&key.pk_root[..N]);
    pk
}

/// M' = 0x00 || len(ctx) || ctx || msg.
pub fn frame<'f>(msg: &[u8], ctx: &[u8], buf: &'f mut [u8; FRAME_MAX]) -> Result<&'f [u8], Error> {
    if ctx.len() > MAX_CTX || msg.len() > MAX_MSG {
        return Err(Error::BadLength);
    }
    buf[0] = 0;
    buf[1] = ctx.len() as u8;
    buf[2..2 + ctx.len()].copy_from_slice(ctx);
    buf[2 + ctx.len()..2 + ctx.len() + msg.len()].copy_from_slice(msg);
    Ok(&buf[..2 + ctx.len() + msg.len()])
}

/// The deterministic signature of msg under ctx through
/// [`sign_checked`](crate::sign_checked) (`smode` as there) into `sig` (at
/// least [`SIG_BYTES`]).
#[allow(clippy::too_many_arguments)]
pub fn sign(
    plat: &mut plat_ty!(),
    mode: Mode,
    key: &Key,
    msg: &[u8],
    ctx: &[u8],
    top_cache: Option<&[u8]>,
    smode: SignMode,
    sig: &mut [u8],
) -> Result<usize, Error> {
    let mut buf = [0u8; FRAME_MAX];
    let framed = frame(msg, ctx, &mut buf)?;
    let b = fixed_backend!(Blake2);
    sign_checked(
        params(mode),
        b,
        plat,
        smode,
        key,
        framed,
        None,
        top_cache,
        sig,
    )
}

/// Verification as ZIP 274 specifies it: any position and any valid
/// counter (either mode's set: verification reads full indices).
#[cfg(any(slh_verify, slh_test_hooks))]
pub fn verify(pk: &[u8], msg: &[u8], ctx: &[u8], sig: &[u8]) -> bool {
    if pk.len() != PK_BYTES || sig.len() != SIG_BYTES {
        return false;
    }
    let mut buf = [0u8; FRAME_MAX];
    let Ok(framed) = frame(msg, ctx, &mut buf) else {
        return false;
    };
    let b = fixed_backend!(Blake2);
    crate::core::verify(&PARAMS_BONSAI, b, &pk[..N], &pk[N..], framed, sig)
}
