//! A SPHINCS-family signer over a pluggable hash layer: SLH-DSA-128s
//! (FIPS 205, on SHA-2 and SHAKE), SHRINCS (BIP 363, its stateless path),
//! Bonsai (ZIP 274) and leanSPHINCS-160.
//!
//! The structure is run-time parameters ([`Params`]): per-layer tree heights
//! with pruning, WOTS with a checksum or WOTS+C, bulk secrets, FORS. With
//! [`PARAMS_128S`] and the [`Sha2`] or [`Shake`] backend this is FIPS 205
//! SLH-DSA (internal interface: the raw message, no context framing).
//!
//! Two configurations, the same keys and signatures:
//! - fast (the default): one copy of the core behind `&dyn Backend` and
//!   `&dyn Platform`, with the fast primitives: the unrolled SHA-256 and the
//!   SHA-2 backend's midstate and chain, WOTS-key and FORS-leaf slots,
//!   progress by hash work;
//! - feature `small`: the core as fast, a rolled SHA-256 compression, no
//!   slots, progress by steps: the least flash.
//!
//! A firmware build selects the switches and the limits (`MAX_*`) by defines
//! (`SLH_DEFINES_SECURE`; build.rs, [`config`]).
//!
//! Signing runs in steps ([`SignSession`]). The fault countermeasures (each
//! a feature but the last) together keep any single fault from getting a
//! faulty signature out (steps.rs describes them):
//! - `redundant`: the signature is computed twice, and each unit of the
//!   second pass (a FORS tree, a hypertree layer) is written to the caller
//!   only if it agrees with the first pass's;
//! - `decode-twice`: the WOTS digits, the leaf positions and the FORS
//!   indices, which both passes derive alike, are decoded a second,
//!   different way;
//! - `r-twice`, `r-thrice`: R, which both passes share, is derived again
//!   twice before a redundant signature writes anything to the caller, R
//!   included;
//! - `memory-check`: the platform's memory-error flags are cleared before
//!   and read after each operation ([`Platform`]);
//! - the set and the hash bound to the key (always built): only a set the
//!   build lists ([`params`]) and a backend's function family
//!   ([`hash::suite`]) that the key records ([`Key::set_digest`]) are
//!   signed with, checked at begin, at every step and again as the
//!   signature ends.
//!
//! A refused signature leaves nothing: the caller's buffer and the session
//! are zeroed.
//!
//! The schemes on top, each behind its feature (`shrincs` on by default):
//! `shrincs` (BIP 363, stateless path), `bonsai` (ZIP 274, regular and
//! custody keys, on BLAKE2), `leansphincs160` (leanSPHINCS-160, on
//! Keccak-256).

// Nightly's optimize attribute: the HASH backend's WOTS-key routine on a
// bare-metal target (the firmware; a host build compiles on stable).
#![cfg_attr(all(slh_stm32_hash, target_os = "none"), feature(optimize_attribute))]
#![no_std]
#![forbid(unsafe_code)]

// A production build signs redundantly only (`production` turns
// `require-redundant` on).
#[cfg(all(slh_production, not(all(slh_redundant, slh_require_redundant))))]
compile_error!(
    "production builds sign redundantly only: `redundant` and `require-redundant` must be on \
     (SLH_HAVE_REDUNDANT=1, SLH_REQUIRE_REDUNDANT=1)"
);

// The rule holds for every countermeasure, not only the two passes: each
// closes a route one fault takes, and the second pass does not close it.
// Off, R's replays let a single skipped Keccak permutation put SK.prf in
// the signature as R; the second decoding, a repeated skipped shift that
// releases a chain value below the signed one; the memory check, a bit
// flipped in RAM that both passes read. A development or benchmark build
// may still turn any of them off.
#[cfg(all(
    slh_production,
    not(all(slh_r_twice, slh_r_thrice, slh_decode_twice, slh_memory_check))
))]
compile_error!(
    "production builds keep every countermeasure: `r-twice`, `r-thrice`, `decode-twice` and \
     `memory-check` must be on (SLH_R_TWICE, SLH_R_THRICE, SLH_DECODE_TWICE, SLH_MEMORY_CHECK)"
);

// The backend and platform types public functions take: trait objects (one
// copy of the core).
macro_rules! plat_ty {
    () => { dyn $crate::Platform };
}
#[allow(unused_macros)]
macro_rules! backend_ty {
    () => { dyn $crate::Backend };
}
// A scheme's own backend as the core takes it.
#[allow(unused_macros)]
macro_rules! fixed_backend {
    ($b:expr) => {
        &$b as &dyn $crate::Backend
    };
}

pub mod adrs;
pub mod config;
mod core;
pub mod hash;
mod msg;
pub mod params;
pub mod platform;
mod steps;
mod util;
// Without `verify` the signer has no verifier; host tests (`test-hooks`)
// keep it to check what the signer makes.
#[cfg(any(slh_verify, slh_test_hooks))]
mod verifier;

#[cfg(slh_bonsai)]
pub mod bonsai;
#[cfg(slh_leansphincs160)]
pub mod leansphincs160;
#[cfg(slh_shrincs)]
pub mod shrincs;

#[cfg(slh_test_hooks)]
pub use crate::core::{TEST_REPEAT, TEST_REPEAT_HITS};
pub use adrs::{Adrs, AdrsLayout};
#[cfg(slh_bonsai)]
pub use hash::Blake2;
#[cfg(slh_leansphincs160)]
pub use hash::KeccakC;
#[cfg(feature = "sha2")]
pub use hash::Sha2;
#[cfg(feature = "shake")]
pub use hash::Shake;
pub use hash::{Backend, HashCtx, MsgFamily, Stream, TreeOut, WotsParams};
#[cfg(slh_leansphincs160)]
pub use params::PARAMS_LEANSPHINCS160;
#[cfg(slh_shrincs)]
pub use params::PARAMS_SHRINCS;
/// Admits a set of a test's own (test builds only).
#[cfg(slh_test_hooks)]
pub use params::test_admit;
pub use params::{MsgMode, PARAMS_128S, PARAMS_ALL, Params};
#[cfg(slh_bonsai)]
pub use params::{PARAMS_BONSAI, PARAMS_BONSAI_CUSTODY};
pub use platform::Platform;
#[cfg(slh_test_hooks)]
pub use platform::TestHooks;
#[cfg(slh_test_hooks)]
pub use steps::SessionFault;
pub use steps::{KeygenSession, SignMode, SignSession, Step, Steps};

include!(concat!(env!("OUT_DIR"), "/limits.rs"));
/// The largest message digest the limits allow: the few-time indices, the
/// tree index and the bottom leaf index (FIPS 205 layout).
pub const MAX_DIGEST: usize =
    (MAX_K * MAX_TREE_H).div_ceil(8) + (MAX_D * MAX_TREE_H).div_ceil(8) + MAX_TREE_H.div_ceil(8);
// UNIT_SHA_LEN (limits.rs; SLH_UNIT_SHA_LEN in the firmware's defines): how
// many bytes of each unit's SHA-256 the redundant computation keeps from
// pass 1 and compares in pass 2: 8. The table has k + d entries (25 with
// the full limits: 800 B of the session at 32 bytes, 200 B at 8).
//   What the length decides: a unit that a fault changed in the second pass
//   only is released if its digest happens to agree with the first pass's
//   in these bytes, 2^-64 a try at 8. A try is a fault injected into a
//   signature on the device, never a computation: the unit worth releasing
//   (a one-time key's second signature, another FORS secret) holds values
//   the attacker does not have, so its digest cannot be worked out ahead
//   and no fault or message chosen for it. It is no collision search
//   either: the stored digest is one given value, not one of a pair to be
//   found.
//   4 bytes is possible, and the range below takes it: 2^-32 a try is one
//   release in about 950 years of nothing but faulted 128s signatures
//   (seven seconds each). Not recommended, and no production build
//   compiles with fewer than 8. 32 keeps every byte.
const _: () = assert!(
    UNIT_SHA_LEN >= 4 && UNIT_SHA_LEN <= 32,
    "SLH_UNIT_SHA_LEN: 4 to 32 bytes of each unit's SHA-256"
);
#[cfg(slh_production)]
const _: () = assert!(
    UNIT_SHA_LEN >= 8,
    "production builds keep 8 bytes or more of each unit's SHA-256"
);
/// The largest signature of the parameter sets (128s).
pub const MAX_SIG_BYTES: usize = 7856;
/// The largest unit: a layer's WOTS+C counter, WOTS signature and auth
/// path (a FORS tree, its secret leaf and auth path, is smaller).
pub const UNIT_MAX: usize = 4 + (MAX_WOTS_LEN + MAX_TREE_H) * MAX_N;

/// Why an operation was refused.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Error {
    /// The parameter set is not one the core implements
    /// ([`Params::is_valid`]).
    InvalidParams,
    /// The backend does not compute this set ([`Params::backend_fits`]).
    BackendMismatch,
    /// A mode this build does not have (the redundant computation, a
    /// message mode).
    Unsupported,
    /// A seed, randomizer or key of the wrong length.
    BadLength,
    /// The signature or top-cache buffer is too small.
    BufferTooSmall,
    /// Grinding (R for pruned sets, a WOTS+C counter) gave up.
    Grinding,
    /// The top layer's root is not PK.root: a wrong top cache or key.
    RootMismatch,
    /// A check failed (a fault detected, or the passes differ): refused.
    Fault,
    /// Single-pass signing in a build that requires the redundant one.
    NotRedundant,
    /// The session is not active.
    Inactive,
}

/// A key pair. The secret parts are zeroed when dropped. `repr(C)`: the
/// fields in their declared order, the layout the C boundary holds it in
/// (sec/src/slh_rust.rs asserts the offsets).
#[repr(C)]
pub struct Key {
    /// SK.seed (`sk_bytes` bytes used).
    pub sk_seed: [u8; MAX_SK],
    /// SK.prf (`sk_bytes` bytes used).
    pub sk_prf: [u8; MAX_SK],
    /// PK.seed (n bytes used).
    pub pk_seed: [u8; MAX_N],
    /// PK.root (n bytes used).
    pub pk_root: [u8; MAX_N],
    /// The key's record of what it was made for: a digest of the set
    /// ([`Params::digest`]), of the backend's function family
    /// ([`Backend::suite`]) and of SK.prf. Keygen writes it,
    /// [`Key::from_bytes`] and [`Key::bind`] for a key put together from its
    /// parts; signing refuses a set, a family or an SK.prf that gives
    /// another record (docs/core/misc/slh-countermeasures/key-binding.md).
    pub set_digest: [u8; 32],
}

impl Key {
    /// An all-zero key.
    pub const fn zero() -> Self {
        Key {
            sk_seed: [0; MAX_SK],
            sk_prf: [0; MAX_SK],
            pk_seed: [0; MAX_N],
            pk_root: [0; MAX_N],
            set_digest: [0; 32],
        }
    }

    /// Binds a key put together from its parts to set `p` on backend `b`
    /// (its function family, [`Backend::suite`]), and to `sk_prf`: the bytes
    /// the key's SK.prf was copied from, not the key's copy, so that a copy
    /// that went wrong is refused at signing. An error, and the record
    /// cleared, for a set that is not admissible, a backend that names no
    /// family or an `sk_prf` of another length than the set's.
    pub fn bind<B: Backend + ?Sized>(
        &mut self,
        p: &Params,
        b: &B,
        sk_prf: &[u8],
    ) -> Result<(), Error> {
        self.set_digest = [0; 32];
        if sk_prf.len() != p.sk_bytes() {
            return Err(Error::BadLength);
        }
        self.set_digest = p.key_record(b, sk_prf).ok_or(Error::InvalidParams)?;
        Ok(())
    }

    /// A key from its FIPS 205 encoding SK.seed || SK.prf || PK.seed ||
    /// PK.root.
    pub fn from_bytes<B: Backend + ?Sized>(p: &Params, b: &B, sk: &[u8]) -> Result<Self, Error> {
        let (n, sl) = (usize::from(p.n), p.sk_bytes());
        if n > MAX_N || sl > MAX_SK || sk.len() != 2 * sl + 2 * n {
            return Err(Error::BadLength);
        }
        let mut k = Key::zero();
        k.sk_seed[..sl].copy_from_slice(&sk[..sl]);
        k.sk_prf[..sl].copy_from_slice(&sk[sl..2 * sl]);
        k.pk_seed[..n].copy_from_slice(&sk[2 * sl..2 * sl + n]);
        k.pk_root[..n].copy_from_slice(&sk[2 * sl + n..]);
        k.bind(p, b, &sk[sl..2 * sl])?;
        Ok(k)
    }
}

impl Drop for Key {
    fn drop(&mut self) {
        util::wipe(&mut self.sk_seed);
        util::wipe(&mut self.sk_prf);
    }
}

/// The backend and platform types the public functions take: trait objects
/// (one copy of the core).
macro_rules! api {
    ($(#[$m:meta])* pub fn $name:ident($($arg:ident: $t:ty),*) -> $ret:ty) => {
        $(#[$m])*
        pub fn $name(params: &Params, backend: &dyn Backend, $($arg: $t),*) -> $ret {
            core::$name::<dyn Backend>(params, backend, $($arg),*)
        }
    };
    ($(#[$m:meta])* pub fn $name:ident(plat; $($arg:ident: $t:ty),*) -> $ret:ty = $($path:ident)::+) => {
        $(#[$m])*
        #[allow(clippy::too_many_arguments)]
        pub fn $name(
            params: &Params,
            backend: &dyn Backend,
            platform: &mut dyn Platform,
            $($arg: $t),*
        ) -> $ret {
            $($path)::+::<dyn Backend, dyn Platform>(params, backend, platform, $($arg),*)
        }
    };
}

api! {
    /// Key generation. `seed` is SK.seed || SK.prf || PK.seed (2 sk_bytes +
    /// n bytes). Fills `top_cache` (at least [`top_cache_bytes`]) with the
    /// top tree's kept leaves when given, so signing can skip rebuilding
    /// the top tree. [`KeygenSession`] does the same in steps.
    pub fn keygen(seed: &[u8], top_cache: Option<&mut [u8]>) -> Result<Key, Error>
}

api! {
    /// Signs `msg` (the raw message M, FIPS 205's internal interface) into
    /// `sig` (at least [`sig_bytes`]) in one pass (the steps with all of
    /// FORS in the first, no check); returns the signature
    /// length. With `opt_rand` (n bytes) the signature is randomized,
    /// without it deterministic (PK.seed, as FIPS 205). `top_cache` is
    /// keygen's. On error `sig` is zeroed.
    pub fn sign(
        plat;
        key: &Key,
        msg: &[u8],
        opt_rand: Option<&[u8]>,
        top_cache: Option<&[u8]>,
        sig: &mut [u8]
    ) -> Result<usize, Error> = steps::sign
}

api! {
    /// [`sign`] with the checks of `mode`: [`SignMode::Redundant`] is the
    /// stepped redundant signature in one call. On failure `sig` is zeroed.
    pub fn sign_checked(
        plat;
        mode: SignMode,
        key: &Key,
        msg: &[u8],
        opt_rand: Option<&[u8]>,
        top_cache: Option<&[u8]>,
        sig: &mut [u8]
    ) -> Result<usize, Error> = steps::sign_checked
}

api! {
    /// [`sign_checked`] of the message `pre || msg`, hashed in place: a
    /// scheme's framing as `pre` (BIP 363's stateless path), a message of
    /// any length as `msg`.
    pub fn sign_checked_framed(
        plat;
        mode: SignMode,
        key: &Key,
        pre: &[u8],
        msg: &[u8],
        opt_rand: Option<&[u8]>,
        top_cache: Option<&[u8]>,
        sig: &mut [u8]
    ) -> Result<usize, Error> = steps::sign_checked_framed
}

/// Verifies `sig` on `msg` under PK.seed and PK.root (n bytes each).
#[cfg(any(slh_verify, slh_test_hooks))]
pub fn verify(
    params: &Params,
    backend: &dyn Backend,
    pk_seed: &[u8],
    pk_root: &[u8],
    msg: &[u8],
    sig: &[u8],
) -> bool {
    verifier::verify(params, backend, pk_seed, pk_root, msg, sig)
}

/// [`verify`] of the message `pre || msg`, hashed in place.
#[cfg(any(slh_verify, slh_test_hooks))]
pub fn verify_framed(
    params: &Params,
    backend: &dyn Backend,
    pk_seed: &[u8],
    pk_root: &[u8],
    pre: &[u8],
    msg: &[u8],
    sig: &[u8],
) -> bool {
    verifier::verify_framed(params, backend, pk_seed, pk_root, pre, msg, sig)
}

/// F^steps(x) along one WOTS chain, in place: `x` n bytes, hash addresses
/// start .. start + steps - 1 in word 3 of `adrs` (the backend's chain
/// slot, or a loop over thash). For hash-level known answers.
pub fn hash_chain(
    backend: &backend_ty!(),
    hc: &HashCtx,
    x: &mut [u8],
    adrs: &Adrs,
    start: u32,
    steps: u32,
) {
    core::chain(backend, hc, x, adrs, start, steps);
}

/// The WOTS public key of (layer, tree, keypair) as an XMSS leaf (the
/// backend's slot, or the generic one). For hash-level known answers.
pub fn wots_pk(
    backend: &backend_ty!(),
    hc: &HashCtx,
    out: &mut [u8],
    wots: &WotsParams,
    layer: u32,
    tree: u64,
    keypair: u32,
) {
    core::wots_leaf(backend, hc, out, wots, layer, tree, keypair);
}

/// Signature bytes of `params` (0 for an invalid set).
pub fn sig_bytes(params: &Params) -> usize {
    params.sig_bytes()
}

/// Bytes of the top-layer cache of `params` (0 for an invalid set).
pub fn top_cache_bytes(params: &Params) -> usize {
    params.top_cache_bytes()
}

/// Whether the core implements `params`.
pub fn params_valid(params: &Params) -> bool {
    params.is_valid()
}

/// Whether `backend` computes `params`.
pub fn backend_fits<B: Backend + ?Sized>(params: &Params, backend: &B) -> bool {
    params.backend_fits(backend)
}
