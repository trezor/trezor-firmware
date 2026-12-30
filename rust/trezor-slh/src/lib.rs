//! A SPHINCS-family signer over a pluggable hash layer, ported from the C
//! framework in `core/embed/sec/slh` (stage 1: the generic core, the SHA-2
//! and SHAKE backends, FIPS 205 message hashing).
//!
//! The structure is run-time parameters ([`Params`]): per-layer tree heights
//! with pruning, WOTS with a checksum or WOTS+C, bulk secrets, FORS. With
//! [`PARAMS_128S`] and the [`Sha2`] or [`Shake`] backend this is FIPS 205
//! SLH-DSA (internal interface: the raw message, no context framing).
//!
//! Two configurations, the same keys and signatures:
//! - fast (the default): one copy of the core behind `&dyn Backend` and
//!   `&dyn Platform`, with the fast primitives: the unrolled SHA-256 and the
//!   SHA-2 backend's midstate and chain, WOTS-key and FORS-leaf slots (as
//!   the C's sha2-opt), progress by hash work;
//! - feature `small`: the core as fast, a rolled SHA-256 compression, no
//!   slots (as sha2-small), progress by steps: the least flash.
//!
//! A firmware build selects `small`, and the limits (`MAX_*`), by the C
//! signer's defines (SLH_DEFINES_SECURE: SLH_SMALL=1, SLH_MAX_*; build.rs).
//!
//! Signing runs in steps ([`SignSession`], `slh_steps.c`), with the fault
//! countermeasures of the C behind the same switches (cargo features, see
//! [`config`] for the mapping): the redundant computation (whole signature
//! compared per unit by default, or whole, or with its first pass hashed, or
//! per step), its hardening (infection, verdict words, counts, poison, copy
//! check), the lockout after [`config::FAULT_LIMIT`] detections, refusal
//! counting and the persistent store, shuffled orders and random delays.
//! The platform (RNG, fault hooks, the signer's state) is a trait the caller
//! implements ([`Platform`]).
//!
//! The schemes on top, each behind its feature (`shrincs` on by default):
//! `shrincs` (BIP 363, stateless path), `bonsai` (ZIP 274, regular and
//! custody keys, on BLAKE2), `leansphincs160` and `leansphincs128`
//! (leanSPHINCS, on Keccak-256), SP 800-230's 128-24 set (`p128-24`) and
//! FIPS 205's SLH-DSA-*-128f (`p128f`). With `blake2s`, the `SlhBlake2s`
//! backend: Starknet L1's BLAKE2s instantiation of the hash functions,
//! which makes [`PARAMS_128S`] SLH-BLAKE2s-128s and `PARAMS_128F`
//! SLH-BLAKE2s-128f (Starknet's own construction, not FIPS 205).
//! Not ported: the STM32 HASH-peripheral backend.

// Nightly's optimize attribute: the HASH backend's WOTS-key routine on a
// bare-metal target (the firmware; a host build compiles on stable).
#![cfg_attr(all(slh_stm32_hash, target_os = "none"), feature(optimize_attribute))]
#![no_std]
#![forbid(unsafe_code)]

// The rule of slh_config.h, for the Rust signer: a production build signs
// redundantly only (`production` turns `require-redundant` on).
#[cfg(all(slh_production, not(all(slh_redundant, slh_require_redundant))))]
compile_error!(
    "production builds sign redundantly only: `redundant` and `require-redundant` must be on \
     (SLH_HAVE_REDUNDANT=1, SLH_REQUIRE_REDUNDANT=1)"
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

#[cfg(slh_bonsai)]
pub mod bonsai;
#[cfg(slh_leansphincs128)]
pub mod leansphincs128;
#[cfg(slh_leansphincs160)]
pub mod leansphincs160;
#[cfg(slh_shrincs)]
pub mod shrincs;

#[cfg(slh_test_hooks)]
pub use crate::core::{TEST_REPEAT, TEST_REPEAT_HITS};
pub use adrs::{Adrs, AdrsLayout};
#[cfg(slh_bonsai)]
pub use hash::Blake2;
#[cfg(slh_leansphincs128)]
pub use hash::Keccak;
#[cfg(slh_leansphincs160)]
pub use hash::KeccakC;
#[cfg(feature = "sha2")]
pub use hash::Sha2;
#[cfg(feature = "shake")]
pub use hash::Shake;
#[cfg(feature = "shake")]
pub use hash::Shake128;
#[cfg(slh_hash_blake2s)]
pub use hash::SlhBlake2s;
pub use hash::{Backend, HashCtx, MsgFamily, Stream, TreeOut, WotsParams};
#[cfg(slh_p128_24)]
pub use params::PARAMS_128_24;
#[cfg(slh_p128f)]
pub use params::PARAMS_128F;
#[cfg(slh_leansphincs128)]
pub use params::PARAMS_LEANSPHINCS128;
#[cfg(slh_leansphincs160)]
pub use params::PARAMS_LEANSPHINCS160;
#[cfg(slh_shrincs)]
pub use params::PARAMS_SHRINCS;
/// Admits a set of a test's own (test builds only; hardening.md H24).
#[cfg(slh_test_hooks)]
pub use params::test_admit;
pub use params::{MsgMode, PARAMS_128S, PARAMS_ALL, Params};
#[cfg(slh_bonsai)]
pub use params::{PARAMS_BONSAI, PARAMS_BONSAI_CUSTODY};
#[cfg(slh_sha2hw_sets)]
pub use params::{PARAMS_BONSAI_SHA2HW, PARAMS_LEANSPHINCS160_SHA2HW};
pub use platform::{Platform, State};
#[cfg(slh_test_hooks)]
pub use platform::{TestHooks, TestPart};
#[cfg(slh_test_hooks)]
pub use steps::SessionFault;
pub use steps::{KeygenSession, SignMode, SignSession, Step, Steps};

include!(concat!(env!("OUT_DIR"), "/limits.rs"));
/// The largest message digest the limits allow: the few-time indices, the
/// tree index and the bottom leaf index (FIPS 205 layout).
pub const MAX_DIGEST: usize =
    (MAX_K * MAX_TREE_H).div_ceil(8) + (MAX_D * MAX_TREE_H).div_ceil(8) + MAX_TREE_H.div_ceil(8);
// SLH-DSA-*-128f needs the limits of its 22 layers and 33 FORS trees: the
// crate's own builds have them with `p128f`, a firmware build states them
// (the rule of slh_config.h, where the C stops with #error).
#[cfg(slh_p128f)]
const _: () = assert!(
    MAX_D >= 22 && MAX_K >= 33,
    "`p128f` (SLH_HAVE_128F) needs SLH_MAX_D >= 22 and SLH_MAX_K >= 33"
);
// UNIT_SHA_LEN (limits.rs, SLH_UNIT_SHA_LEN as the C's slh_config.h): how
// many bytes of each unit's SHA-256 the per-root recomputation keeps from
// pass 1 and compares in pass 2: 8. The table has k + d entries (55 with
// 128f's limits: 1,760 B of the session at 32 bytes, 440 B at 8).
//   What the length decides: a unit that a fault changed in the second pass
//   only is released if its digest happens to agree with the first pass's
//   in these bytes, 2^-64 a try at 8. A try is a fault injected into a
//   signature on the device, never a computation: the unit worth releasing
//   (a one-time key's second signature, another FORS secret) holds values
//   the attacker does not have, so its digest cannot be worked out ahead
//   and no fault or message chosen for it; and a miss is a refusal, which
//   the lockout counts. It is no collision search either: the stored digest
//   is one given value, not one of a pair to be found. The same fault in
//   both passes agrees at any length: the shuffles and the delays are there
//   for that, not the digest.
//   4 bytes is possible, and the range below takes it: a try is still a
//   fault on the device, and 2^-32 a try is one release in about 136 years
//   of nothing but faulted 128f signatures (a second each; 128s takes
//   seven). Not recommended: that is near 1% a year against one device
//   from single faults, where 8 bytes leave 2^-39; the lockout does not
//   close the gap, as it counts a boot's refusals and a reset starts it
//   again (the persistent count, `fault-store`, would: 10 tries a wipe);
//   and it saves only 4 more bytes an entry (220 B of the 1,760). No
//   production build compiles with fewer than 8.
//   32 keeps every byte (the signer before this switch).
// The digests that are not per unit (msg_sha, the signature recomputation's
// first) stay 32 bytes: 64 B a session, and the message is the caller's
// choice, where 8 bytes of a digest can be made to collide (2^32 work).
const _: () = assert!(
    UNIT_SHA_LEN >= 4 && UNIT_SHA_LEN <= 32,
    "SLH_UNIT_SHA_LEN: 4 to 32 bytes of each unit's SHA-256"
);
#[cfg(slh_production)]
const _: () = assert!(
    UNIT_SHA_LEN >= 8,
    "production builds keep 8 bytes or more of each unit's SHA-256"
);
/// The largest signature of the ported parameter sets (128s; 128f where
/// built).
pub const MAX_SIG_BYTES: usize = if cfg!(slh_p128f) { 17088 } else { 7856 };
/// The largest part a per-step redundant step stages: a FORS tree's secret
/// leaf and auth path (`SLH_SIGN_PART_MAX`).
pub const PART_MAX: usize = (MAX_TREE_H + 1) * MAX_N;
/// The largest unit: a layer's WOTS+C counter, WOTS signature and auth
/// path, or a FORS tree (`SLH_SIGN_UNIT_MAX`).
pub const UNIT_MAX: usize = if 4 + (MAX_WOTS_LEN + MAX_TREE_H) * MAX_N > PART_MAX {
    4 + (MAX_WOTS_LEN + MAX_TREE_H) * MAX_N
} else {
    PART_MAX
};

/// Why an operation was refused.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Error {
    /// The parameter set is not one the core implements
    /// ([`Params::is_valid`]).
    InvalidParams,
    /// The backend does not compute this set ([`Params::backend_fits`]).
    BackendMismatch,
    /// A message mode not ported yet.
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
    /// Signing refused: too many faults detected (the lockout).
    Locked,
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
    /// The digest of the set the key was made for ([`Params::digest`]):
    /// keygen writes it, [`Key::from_bytes`] and [`Key::bind`] for a key put
    /// together from its parts; signing refuses a set whose digest differs
    /// (hardening.md H24).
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
    /// (its function family, [`Backend::suite`]): an error, and the digest
    /// cleared, for a set that is not admissible or a backend that names no
    /// family (hardening.md H24, H33).
    pub fn bind<B: Backend + ?Sized>(&mut self, p: &Params, b: &B) -> Result<(), Error> {
        let mut dg = [0u8; 32];
        if p.inadmissible(&mut dg) != 0 || b.suite() == 0 {
            self.set_digest = [0; 32];
            return Err(Error::InvalidParams);
        }
        self.set_digest = crate::params::key_commit(&dg, b.suite());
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
        k.bind(p, b)?;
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
    /// `sig` (at least [`sig_bytes`]) in one pass (`slh_sign`: the steps
    /// with all of FORS in the first, no check); returns the signature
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
    /// [`sign`] with the checks of `mode` (`slh_sign_checked`):
    /// [`SignMode::Redundant`] is the stepped redundant signature in one
    /// call. On failure (but in `Fast` mode) `sig` is zeroed. In the
    /// whole-signature mode without unit checks and in `Verified` mode,
    /// `sig` must be memory of the signer's world: the unchecked signature
    /// is written there first.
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

// Without `verify` the signer has no verifier (`SLH_HAVE_VERIFY=0`); host
// tests (`test-hooks`) keep it to check what the signer makes.
#[cfg(any(slh_verify, slh_test_hooks))]
api! {
    /// Verifies `sig` on `msg` under PK.seed and PK.root (n bytes each).
    pub fn verify(pk_seed: &[u8], pk_root: &[u8], msg: &[u8], sig: &[u8]) -> bool
}

#[cfg(any(slh_verify, slh_test_hooks))]
api! {
    /// [`verify`] of the message `pre || msg`, hashed in place.
    pub fn verify_framed(pk_seed: &[u8], pk_root: &[u8], pre: &[u8], msg: &[u8], sig: &[u8]) -> bool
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

/// Whether the core implements `params` (`slh_params_valid`).
pub fn params_valid(params: &Params) -> bool {
    params.is_valid()
}

/// Whether `backend` computes `params` (`slh_backend_fits`).
pub fn backend_fits<B: Backend + ?Sized>(params: &Params, backend: &B) -> bool {
    params.backend_fits(backend)
}
