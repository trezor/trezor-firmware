//! leanSPHINCS-128 as EIP-8504 specifies it (ethereum/EIPs#12672:
//! ethereum/EthLib at c4474ed, Cryptography/Sphincs; `slh_leansphincs128.c`) on
//! the shared core with the [`Keccak`] backend: key
//! derivation from a 32-byte seed, 32-byte public keys and messages,
//! deterministic 7,740-byte signatures. Inputs of other lengths are
//! refused.
//!
//! Stepped signing: a [`SignSession`](crate::SignSession) on
//! [`PARAMS_LEANSPHINCS128`] with the Keccak backend and
//! the raw 32-byte message.

use crate::hash::Keccak;
use crate::hash::keccak::keccak256;
use crate::params::PARAMS_LEANSPHINCS128;
use crate::steps::{SignMode, sign_checked};
use crate::util::wipe;
use crate::{Error, Key};

/// Seed bytes.
pub const SEED_BYTES: usize = 32;
/// Public key bytes: PK.seed || PK.root.
pub const PK_BYTES: usize = 32;
/// Message bytes.
pub const MSG_BYTES: usize = 32;
/// Signature bytes.
pub const SIG_BYTES: usize = 7740;

/// SK.seed = seed, SK.prf = Keccak-256("leanSPHINCS" || seed || 0x01),
/// PK.seed = Keccak-256("leanSPHINCS" || seed || 0x00)\[:16\]; then the tree
/// (`top_cache`: an optional output).
pub fn keygen(seed: &[u8], top_cache: Option<&mut [u8]>) -> Result<Key, Error> {
    if seed.len() != SEED_BYTES {
        return Err(Error::BadLength);
    }
    let mut material = [0u8; 2 * 32 + 16];
    material[..32].copy_from_slice(seed);
    let mut prf = [0u8; 32];
    keccak256(&[b"leanSPHINCS", seed, &[1]], &mut prf);
    material[32..64].copy_from_slice(&prf);
    let mut h = [0u8; 32];
    keccak256(&[b"leanSPHINCS", seed, &[0]], &mut h);
    material[64..].copy_from_slice(&h[..16]);
    let r = crate::core::keygen(
        &PARAMS_LEANSPHINCS128,
        fixed_backend!(Keccak),
        &material,
        top_cache,
    );
    wipe(&mut prf);
    wipe(&mut h);
    wipe(&mut material);
    r
}

/// PK.seed || PK.root.
pub fn pubkey(key: &Key) -> [u8; PK_BYTES] {
    let mut pk = [0u8; PK_BYTES];
    pk[..16].copy_from_slice(&key.pk_seed[..16]);
    pk[16..].copy_from_slice(&key.pk_root[..16]);
    pk
}

/// The signature of msg through [`sign_checked`](crate::sign_checked)
/// (`mode` as there) into `sig` (at least [`SIG_BYTES`]).
pub fn sign(
    plat: &mut plat_ty!(),
    key: &Key,
    msg: &[u8],
    top_cache: Option<&[u8]>,
    mode: SignMode,
    sig: &mut [u8],
) -> Result<usize, Error> {
    if msg.len() != MSG_BYTES {
        return Err(Error::BadLength);
    }
    // R comes from SK.prf, PK.seed and M' (Digest.lean): no opt_rand.
    let b = fixed_backend!(Keccak);
    sign_checked(
        &PARAMS_LEANSPHINCS128,
        b,
        plat,
        mode,
        key,
        msg,
        None,
        top_cache,
        sig,
    )
}

/// Verification.
#[cfg(any(slh_verify, slh_test_hooks))]
pub fn verify(pk: &[u8], msg: &[u8], sig: &[u8]) -> bool {
    if pk.len() != PK_BYTES || msg.len() != MSG_BYTES || sig.len() != SIG_BYTES {
        return false;
    }
    let b = fixed_backend!(Keccak);
    crate::core::verify(&PARAMS_LEANSPHINCS128, b, &pk[..16], &pk[16..], msg, sig)
}
