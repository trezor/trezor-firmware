//! leanSPHINCS-160 as EIP-8141 pins it (ethereum/lean-sphincs at 27c690a,
//! formal/Scheme/Spec.lean; `slh_leansphincs160.c`) on the shared core with the
//! [`KeccakC`] backend: key derivation from a 32-byte seed
//! for the standard profile (2^10 kept top leaves), 40-byte public keys and
//! messages, deterministic 6,772-byte signatures. Inputs of other lengths
//! are refused.
//!
//! Stepped signing: a [`SignSession`](crate::SignSession) on
//! [`PARAMS_LEANSPHINCS160`] with the KeccakC backend and
//! the raw 40-byte message.

use crate::adrs::{Adrs, AdrsLayout};
use crate::hash::KeccakC;
use crate::hash::keccak::shake256;
use crate::params::PARAMS_LEANSPHINCS160;
use crate::steps::{SignMode, sign_checked};
use crate::util::wipe;
use crate::{Error, Key};

/// Seed bytes.
pub const SEED_BYTES: usize = 32;
/// Public key bytes: PK.seed || PK.root.
pub const PK_BYTES: usize = 40;
/// Message bytes.
pub const MSG_BYTES: usize = 40;
/// Signature bytes.
pub const SIG_BYTES: usize = 6772;

/// leanSPHINCS's address type of the key derivation.
const ADRS_KEYS: u32 = 9;

/// PK.seed || SK.prf = SHAKE256("leanSPHINCS" || 0^8 || b || ADRSc(KEYS) ||
/// seed, 52), b = 10; SK.seed = seed; then the tree (`top_cache`: an
/// optional output).
pub fn keygen(seed: &[u8], top_cache: Option<&mut [u8]>) -> Result<Key, Error> {
    if seed.len() != SEED_BYTES {
        return Err(Error::BadLength);
    }
    let p = &PARAMS_LEANSPHINCS160;
    // The profile b in PK.seed's place, so each profile has its own key.
    let mut pre = [0u8; 20];
    pre[..11].copy_from_slice(b"leanSPHINCS");
    pre[19] = p.live[usize::from(p.d) - 1];
    let mut a = Adrs::new(AdrsLayout::Compressed);
    a.set_type(ADRS_KEYS);
    let mut o = [0u8; 20 + 32];
    shake256(&[&pre, a.bytes(), seed], &mut o);
    // SK.seed || SK.prf || PK.seed.
    let mut material = [0u8; 32 + 32 + 20];
    material[..32].copy_from_slice(seed);
    material[32..64].copy_from_slice(&o[20..]);
    material[64..].copy_from_slice(&o[..20]);
    let r = crate::core::keygen(p, fixed_backend!(KeccakC), &material, top_cache);
    wipe(&mut o);
    wipe(&mut material);
    r
}

/// PK.seed || PK.root.
pub fn pubkey(key: &Key) -> [u8; PK_BYTES] {
    let mut pk = [0u8; PK_BYTES];
    pk[..20].copy_from_slice(&key.pk_seed[..20]);
    pk[20..].copy_from_slice(&key.pk_root[..20]);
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
    // R0 comes from SK.prf, PK.seed and the framed M: no opt_rand.
    let b = fixed_backend!(KeccakC);
    sign_checked(
        &PARAMS_LEANSPHINCS160,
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
    let b = fixed_backend!(KeccakC);
    crate::core::verify(&PARAMS_LEANSPHINCS160, b, &pk[..20], &pk[20..], msg, sig)
}
