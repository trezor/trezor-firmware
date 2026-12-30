//! The pluggable tweakable hash (`slh_hash.h`). The core above this layer
//! never names a hash function.
//!
//! Every hot hash in these schemes is Hash(PK.seed || ADRS || data). The
//! backend owns that framing, including the ADRS layout and any
//! precomputation over PK.seed:
//!
//! - `thash`: F, H and PRF; short input, one call
//! - `t_*`: T_len and T_k, streamed, so the caller never buffers all chain
//!   ends or FORS roots
//!
//! Optional slots let a backend take over a whole loop. The default
//! `chain` and `wots_leaf` run the core's generic code (one copy, on the
//! backend as a trait object): an image links that code only if it has a
//! backend that keeps a default, as the C's `SLH_GENERIC_WOTS`. The default
//! `fors_tree` likewise runs the core's walk over a FORS tree's leaves, in
//! a build where the core asks that slot. The default `fors_leaf` and PRF
//! stream decline, and the core runs its generic code, as a NULL slot in
//! the C table.

#[cfg(slh_bonsai)]
mod b2;
#[cfg(any(slh_bonsai, slh_hash_blake2s))]
pub mod blake2;
pub mod keccak;
#[cfg(any(feature = "shake", slh_leansphincs160, slh_leansphincs128))]
mod keccak_backends;
#[cfg(feature = "sha2")]
mod sha2;
pub mod sha256;
#[cfg(feature = "shake")]
mod shake;
#[cfg(slh_hash_blake2s)]
pub(crate) mod slh_blake2s;
#[cfg(slh_stm32_hash)]
pub mod stm32_hash;

#[cfg(slh_bonsai)]
pub use b2::Blake2;
#[cfg(slh_leansphincs128)]
pub use keccak_backends::Keccak;
#[cfg(slh_leansphincs160)]
pub use keccak_backends::KeccakC;
#[cfg(feature = "shake")]
pub use keccak_backends::Shake128;
#[cfg(feature = "sha2")]
pub use sha2::Sha2;
#[cfg(feature = "shake")]
pub use shake::Shake;
#[cfg(slh_hash_blake2s)]
pub use slh_blake2s::SlhBlake2s;

use crate::adrs::{Adrs, AdrsLayout};
use crate::params::MsgMode;
use crate::util::{wipe, wipe_words};
use crate::{MAX_N, MAX_SK};

/// How a backend hashes messages (H_msg, PRF_msg) in the default message
/// mode. A family exists in a build that has a backend of it: with SHA-2
/// alone there is one, and the message hashing does not ask the backend.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum MsgFamily {
    /// With its own T (address types 10 and 11): the schemes' backends.
    #[cfg(any(slh_bonsai, slh_leansphincs160, slh_leansphincs128))]
    T,
    /// FIPS 205 SLH-DSA-SHA2 category 1: HMAC-SHA-256 and MGF1-SHA-256.
    Sha2,
    /// FIPS 205 SLH-DSA-SHAKE: SHAKE256.
    #[cfg(feature = "shake")]
    Shake,
    /// Starknet L1's BLAKE2s instantiation: tagged BLAKE2s-256.
    #[cfg(slh_hash_blake2s)]
    Blake2s,
}

impl MsgFamily {
    /// The family of `backend` (a build with one family does not call the
    /// backend for it).
    #[inline]
    pub(crate) fn of<B: Backend + ?Sized>(backend: &B) -> Self {
        #[cfg(any(
            feature = "shake",
            slh_bonsai,
            slh_leansphincs160,
            slh_leansphincs128,
            slh_hash_blake2s
        ))]
        return backend.msg_family();
        #[cfg(not(any(
            feature = "shake",
            slh_bonsai,
            slh_leansphincs160,
            slh_leansphincs128,
            slh_hash_blake2s
        )))]
        {
            let _ = backend;
            MsgFamily::Sha2
        }
    }
}

/// WOTS parameters as the backend's `wots_leaf` slot sees them.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub struct WotsParams {
    /// Chains: 35 for SLH-DSA-128s.
    pub len: u8,
    /// Winternitz parameter: 4, 8 or 16.
    pub w: u8,
    /// Secrets from one PRF stream per key and FORS tree, if the backend
    /// has one (leanSPHINCS).
    pub bulk: bool,
    /// A key's chains in a cyclic order: chain (start + c * stride) mod len
    /// at step c (0 and 0: index order). The chain ends still enter T_len in
    /// index order, so the key is the same.
    pub start: u8,
    /// See `start`.
    pub stride: u8,
}

impl WotsParams {
    /// The order's first chain.
    #[inline]
    pub fn first(&self) -> usize {
        usize::from(self.start) % usize::from(self.len)
    }

    /// The chain after `i` in the order.
    #[inline]
    pub fn next(&self, i: usize) -> usize {
        let s = usize::from(self.stride) % usize::from(self.len);
        let i = i + if s != 0 { s } else { 1 };
        if i >= usize::from(self.len) {
            i - usize::from(self.len)
        } else {
            i
        }
    }
}

/// Per-key hash context: the seeds plus what the backend precomputes from
/// PK.seed. Zeroed when dropped.
pub struct HashCtx {
    n: usize,
    pk_seed: [u8; MAX_N],
    sk_seed: [u8; MAX_SK],
    sk_len: usize,
    /// Backend precomputation over PK.seed (SHA-2: the SHA-256 state after
    /// the padded seed block; BLAKE2: the BLAKE2s state).
    pub pre: [u32; 8],
    /// BLAKE2: the BLAKE2b-512 state after the padded seed block.
    #[cfg(slh_bonsai)]
    pub pre_b: [u64; 8],
    /// ZIP 274: SK.prf, which keys the derived siblings.
    #[cfg(slh_bonsai)]
    sk_prf: [u8; MAX_N],
}

impl HashCtx {
    /// A context for PK.seed (`n` bytes) and SK.seed (`sk_seed`, empty for
    /// verification), precomputed by `backend`.
    // Not inlined: built in the caller's place, not in a temporary that is
    // then copied (the backend's seed call takes its address).
    #[inline(never)]
    pub fn new<B: Backend + ?Sized>(backend: &B, pk_seed: &[u8], sk_seed: &[u8]) -> Self {
        let mut hc = HashCtx::empty();
        hc.init(backend, pk_seed, sk_seed);
        hc
    }

    /// Sets the context (an empty one) up in place, as [`Self::new`] makes
    /// it.
    pub(crate) fn init<B: Backend + ?Sized>(
        &mut self,
        backend: &B,
        pk_seed: &[u8],
        sk_seed: &[u8],
    ) {
        let n = pk_seed.len();
        self.n = n;
        self.sk_len = n;
        self.pk_seed[..n].copy_from_slice(pk_seed);
        if !sk_seed.is_empty() {
            self.set_sk(sk_seed);
        }
        backend.seed(self);
    }

    /// An empty context (an inactive session's).
    pub(crate) const fn empty() -> Self {
        HashCtx {
            n: 0,
            pk_seed: [0; MAX_N],
            sk_seed: [0; MAX_SK],
            sk_len: 0,
            pre: [0; 8],
            #[cfg(slh_bonsai)]
            pre_b: [0; 8],
            #[cfg(slh_bonsai)]
            sk_prf: [0; MAX_N],
        }
    }

    /// Zeroes the context.
    pub(crate) fn wipe(&mut self) {
        wipe(&mut self.sk_seed);
        wipe(&mut self.pk_seed);
        wipe_words(&mut self.pre);
        #[cfg(slh_bonsai)]
        {
            wipe_words(&mut self.pre_b);
            wipe(&mut self.sk_prf);
        }
        self.n = 0;
        self.sk_len = 0;
    }

    /// Sets SK.seed (`n` bytes, or longer where a parameter set says so).
    pub fn set_sk(&mut self, sk_seed: &[u8]) {
        self.sk_seed[..sk_seed.len()].copy_from_slice(sk_seed);
        self.sk_len = sk_seed.len();
    }

    /// ZIP 274: SK.prf (n bytes), which keys the derived siblings.
    #[cfg(slh_bonsai)]
    pub fn set_sk_prf(&mut self, sk_prf: &[u8]) {
        self.sk_prf[..sk_prf.len()].copy_from_slice(sk_prf);
    }

    /// ZIP 274: SK.prf.
    #[cfg(slh_bonsai)]
    pub fn sk_prf(&self) -> &[u8] {
        &self.sk_prf[..self.n]
    }

    /// The hash output length n (of a valid set: a constant in a build
    /// limited to n = 16, `params::n_of`).
    #[inline]
    pub fn n(&self) -> usize {
        crate::params::n_of(self.n)
    }

    /// PK.seed.
    #[inline]
    pub fn pk_seed(&self) -> &[u8] {
        self.pk_seed.get(..self.n()).unwrap_or_default()
    }

    /// SK.seed, as PRF takes it (n bytes, or the set's longer SK.seed: a
    /// constant in a build limited to 16 bytes, as n).
    #[inline]
    pub fn sk_seed(&self) -> &[u8] {
        let len = if MAX_SK == 16 { 16 } else { self.sk_len };
        self.sk_seed.get(..len).unwrap_or_default()
    }
}

impl Drop for HashCtx {
    fn drop(&mut self) {
        self.wipe();
    }
}

/// State of one streamed hash (T, or a PRF stream), sized by the largest
/// backend's.
#[derive(Clone, Default)]
pub enum Stream {
    /// Not started.
    #[default]
    Empty,
    /// A SHA-256 stream.
    Sha256(sha256::Sha256),
    /// A Keccak sponge.
    #[cfg(any(feature = "shake", slh_leansphincs160, slh_leansphincs128))]
    Keccak(keccak::Sponge),
    /// A BLAKE2b stream.
    #[cfg(slh_bonsai)]
    Blake2b(blake2::Blake2b),
    /// A BLAKE2s stream (T of Starknet L1's BLAKE2s).
    #[cfg(slh_hash_blake2s)]
    Blake2s(blake2::Blake2s),
    /// A suspended HASH peripheral stream.
    #[cfg(slh_stm32_hash)]
    Hw(stm32_hash::HwState),
}

impl Stream {
    /// Zeroes the state.
    pub fn wipe(&mut self) {
        match self {
            Stream::Empty => {}
            Stream::Sha256(s) => s.wipe(),
            #[cfg(any(feature = "shake", slh_leansphincs160, slh_leansphincs128))]
            Stream::Keccak(s) => s.wipe(),
            #[cfg(slh_bonsai)]
            Stream::Blake2b(s) => s.wipe(),
            #[cfg(slh_hash_blake2s)]
            Stream::Blake2s(s) => s.wipe(),
            #[cfg(slh_stm32_hash)]
            Stream::Hw(s) => s.wipe(),
        }
        *self = Stream::Empty;
    }
}

/// What a whole-tree slot hands out besides the root.
pub struct TreeOut<'a> {
    /// The authentication path of `auth_leaf` (height n-byte nodes).
    pub auth: Option<&'a mut [u8]>,
    /// The leaf whose path is wanted.
    pub auth_leaf: u32,
    /// Bulk secrets: the secret of `auth_leaf`, which the signature carries.
    pub sk_out: Option<&'a mut [u8]>,
}

/// A backend as a trait object, whatever its type: every backend has it
/// (the default slots hand the backend to the core's generic code so).
pub trait AsBackend {
    /// The backend as a trait object.
    fn as_backend(&self) -> &dyn Backend;
}

impl<T: Backend> AsBackend for T {
    #[inline]
    fn as_backend(&self) -> &dyn Backend {
        self
    }
}

// The backend a default slot runs the generic code on: the one copy for
// trait objects.
macro_rules! slot_backend {
    ($b:expr) => {
        $b.as_backend()
    };
}

/// The function family a backend computes (hardening.md H33; the C's
/// `SLH_SUITE_*`, the same values): every function it can be asked for, the
/// same for implementations that give the same bytes. The key records it.
pub mod suite {
    /// SHA-256 (FIPS 205 SHA-2, n <= 20), in software or on the HASH
    /// peripheral.
    pub const SHA2: u32 = 0x53A2_C001;
    /// SHAKE256 (FIPS 205 SHAKE).
    pub const SHAKE: u32 = 0x53A2_C002;
    /// SHAKE128 tree hashes, SHAKE256 messages.
    pub const SHAKE128: u32 = 0x53A2_C003;
    /// Keccak-256 over the full address.
    pub const KECCAK: u32 = 0x53A2_C004;
    /// Keccak-256 over ADRSc.
    pub const KECCAK_C: u32 = 0x53A2_C005;
    /// ZIP 274's BLAKE2s and BLAKE2b.
    pub const ZIP274: u32 = 0x53A2_C006;
    /// Starknet L1's BLAKE2s.
    pub const BLAKE2S: u32 = 0x53A2_C007;
}

/// A tweakable hash backend (`slh_hash_vt`).
///
/// Output lengths are the length of `out` (n bytes).
pub trait Backend: AsBackend {
    /// Name, for reports.
    fn name(&self) -> &'static str;
    /// The function family it computes ([`suite`]), recorded in the key and
    /// checked at begin and at the final check (hardening.md H33).
    fn suite(&self) -> u32;
    /// Address layout.
    fn adrs_layout(&self) -> AdrsLayout;
    /// Message hashing family in the default message mode.
    fn msg_family(&self) -> MsgFamily;
    /// The message mode the backend is dedicated to (a scheme's own hash);
    /// `None`: FIPS 205's default mode only.
    fn dedicated_mode(&self) -> Option<MsgMode> {
        None
    }
    /// Whether PRF takes an SK.seed longer than n on every path.
    fn long_sk(&self) -> bool {
        false
    }
    /// The largest n the backend computes; 0: any.
    fn max_n(&self) -> usize {
        0
    }

    /// Precomputes from `hc.pk_seed()`; once per key.
    fn seed(&self, hc: &mut HashCtx) {
        let _ = hc;
    }
    /// out = Hash(PK.seed || ADRS || input)\[:n\]; input at most 2n bytes
    /// (n + 4 for the WOTS+C encoding).
    fn thash(&self, hc: &HashCtx, out: &mut [u8], adrs: &Adrs, input: &[u8]);
    /// Starts T over PK.seed || ADRS.
    fn t_begin(&self, st: &mut Stream, hc: &HashCtx, adrs: &Adrs);
    /// Absorbs into T.
    fn t_absorb(&self, st: &mut Stream, input: &[u8]);
    /// Finishes T into `out`.
    fn t_finish(&self, st: &mut Stream, out: &mut [u8]);

    /// `x` = F applied `steps` times to `x`, with hash addresses start ..
    /// start + steps - 1 in word 3; adrs holds the rest. The default: the
    /// core's loop over `thash`. False: declined (the core's loop then, in
    /// a build whose limits allow a WOTS key the HASH backend declines; see
    /// `core::DECLINED_GENERIC`).
    fn chain(&self, hc: &HashCtx, x: &mut [u8], adrs: &Adrs, start: u32, steps: u32) -> bool {
        crate::core::chain_generic(slot_backend!(self), hc, x, adrs, start, steps);
        true
    }
    /// A whole WOTS key of (layer, tree, keypair) as an XMSS leaf. The
    /// default: the core's generic key. False: declined, as `chain`.
    fn wots_leaf(
        &self,
        hc: &HashCtx,
        out: &mut [u8],
        p: &WotsParams,
        layer: u32,
        tree: u64,
        keypair: u32,
    ) -> bool {
        crate::core::wots_leaf_generic(slot_backend!(self), hc, out, p, layer, tree, keypair);
        true
    }
    /// Optional: the FORS leaf at idx, F(PRF(SK.seed)). `prf` and `leaf`
    /// hold the FORS_PRF and FORS_TREE addresses with layer, tree and key
    /// pair; the slot sets their tree index. False: declined.
    fn fors_leaf(
        &self,
        hc: &HashCtx,
        out: &mut [u8],
        prf: &mut Adrs,
        leaf: &mut Adrs,
        idx: u32,
    ) -> bool {
        let _ = (hc, out, prf, leaf, idx);
        false
    }
    /// A whole FORS tree of 2^height leaves at offset, built as the core's
    /// treehash builds it: the root, and the nodes `out` asks for. `prf` and
    /// `node` hold the FORS_PRF and FORS_TREE addresses with layer, tree
    /// and key pair. With `bulk`, the secrets come from one PRF stream per
    /// tree (word 3 = offset), in leaf order. The slot is asked only in a
    /// build that has the HASH backend's (`slh_hw_fors_tree`: the fast
    /// builds, or SLH_RUST_HW_FORS_TREE=1); there the default is the core's
    /// walk over the leaves. False: declined, as `chain`.
    #[allow(clippy::too_many_arguments)]
    fn fors_tree(
        &self,
        hc: &HashCtx,
        root: &mut [u8],
        height: u32,
        offset: u32,
        prf: &Adrs,
        node: &Adrs,
        out: TreeOut<'_>,
        bulk: bool,
    ) -> bool {
        #[cfg(slh_hw_fors_tree)]
        {
            let b = slot_backend!(self);
            crate::core::fors_tree_generic(b, hc, root, height, offset, prf, node, out, bulk);
            true
        }
        #[cfg(not(slh_hw_fors_tree))]
        {
            let _ = (hc, root, height, offset, prf, node, out, bulk);
            false
        }
    }
    /// Whether the backend has the bulk PRF stream (`prf_begin`,
    /// `prf_next`).
    fn has_prf_stream(&self) -> bool {
        false
    }
    /// Starts a PRF stream over PK.seed || ADRS || SK.seed.
    fn prf_begin(&self, st: &mut Stream, hc: &HashCtx, adrs: &Adrs) {
        let _ = (st, hc, adrs);
    }
    /// The stream's next `out.len()` bytes.
    fn prf_next(&self, st: &mut Stream, out: &mut [u8]) {
        let _ = (st, out);
    }
}
