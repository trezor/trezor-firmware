//! Parameter sets as run-time data (`slh_params.c`): per-layer tree heights
//! with pruning, WOTS with a checksum or WOTS+C, FORS.
//!
//! # Signature limits
//!
//! Every set but 128s and 128f is designed for a limited number of
//! signatures per key. The limit holds over every copy of the key (each
//! device restored from the same seed), and no verifier can enforce it:
//!
//! | set | limit per key | source |
//! |---|---|---|
//! | `PARAMS_128S` | 2^64 signatures | FIPS 205 |
//! | `PARAMS_128F` | 2^64 signatures | FIPS 205 |
//! | `PARAMS_128S`, `PARAMS_128F` on `SlhBlake2s` | 2^64 signatures | the sets are FIPS 205's; SLH-BLAKE2s-128s and -128f are Starknet L1's own construction, not FIPS 205 |
//! | `PARAMS_128_24` | 2^24 signatures ("strict") | SP 800-230 (draft) |
//! | `PARAMS_SHRINCS` | 2^40 signatures | BIP 363, stateless path |
//! | `PARAMS_BONSAI` | 2^21 signatures | ZIP 274, regular key |
//! | `PARAMS_BONSAI_CUSTODY` | 2^28 signatures | ZIP 274, high-volume key |
//! | `PARAMS_LEANSPHINCS160` | 130,687 signing requests | leanSPHINCS-160 (EIP-8141), standard profile |
//! | `PARAMS_LEANSPHINCS128` | 2^30 signatures | leanSPHINCS (EthLib) |
//!
//! For leanSPHINCS every request counts, repeats and requests that return
//! no signature included, and signers must track the total across all
//! devices and rotate the key before the limit. ZIP 274 and SP 800-230 put
//! the same duty on the signer or its user (the C's `slh_sign.h`,
//! "Signature limits", has their wording).
//!
//! Not covered: this crate counts nothing. No signing request is recorded
//! per key, none is refused at a limit, and a key restored from its seed
//! (or held by a second device) has no record of what it has signed.
//!
//! TODO: before a limited set signs outside the benchmark
//! - a per-key counter in storage that survives power loss, advanced when a
//!   request starts (`SignSession::begin`) and not when a signature is
//!   released: a refused or aborted request counts too;
//! - refusal at the set's limit, and the remaining budget reported to the
//!   caller, so the wallet can rotate the key in time;
//! - a rule for a key whose count is unknown, restored from the seed or
//!   shared by several devices: a fresh key per restore or per device, a
//!   count the host supplies and the user confirms, or the budget split
//!   between the copies.

use crate::hash::{Backend, WotsParams};
use crate::{MAX_D, MAX_DIGEST, MAX_K, MAX_N, MAX_SK, MAX_TREE_H, MAX_WOTS_LEN};

/// How R and the message digest are computed.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum MsgMode {
    /// By hash family: FIPS 205 SHA-2 / SHAKE (raw message, no context
    /// framing), else the backend's T.
    Default,
    /// leanSPHINCS-128 (EIP-8504) framing (Keccak-256; feature `leansphincs128`).
    LeanSphincs128,
    /// ZIP 274 Bonsai (BLAKE2; feature `bonsai`, else such sets are
    /// invalid): the randomizer, digest, positions, digit hash and derived
    /// siblings of the ZIP; opt_rand is ignored, signing is deterministic.
    Zip274,
    /// leanSPHINCS-160 (EIP-8141; Keccak-256 over ADRSc; feature `leansphincs160`).
    LeanSphincs160,
}

/// A parameter set. Layers are indexed bottom (0) to top.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub struct Params {
    /// Name, for reports.
    pub name: &'static str,
    /// Hash output bytes.
    pub n: u8,
    /// Hypertree layers.
    pub d: u8,
    /// Tree height per layer.
    pub height: [u8; MAX_D],
    /// Kept height per layer; below `height` if the tree is pruned.
    pub live: [u8; MAX_D],
    /// WOTS parameters.
    pub wots: WotsParams,
    /// 0: WOTS with checksum; else the WOTS+C digit sum.
    pub wotsc_sum: u16,
    /// WOTS+C: leading digest bits that must be zero.
    pub wotsc_zero: u8,
    /// FORS: k trees of 2^a leaves.
    pub k: u8,
    /// See `k`.
    pub a: u8,
    /// SK.seed and SK.prf bytes; 0: n.
    pub sk_len: u8,
    /// R and message digest.
    pub msg_mode: MsgMode,
}

const fn heights<const L: usize>(h: [u8; L]) -> [u8; MAX_D] {
    let mut o = [0; MAX_D];
    let mut i = 0;
    while i < L {
        o[i] = h[i];
        i += 1;
    }
    o
}

const fn wots(len: u8, w: u8, bulk: bool) -> WotsParams {
    WotsParams {
        len,
        w,
        bulk,
        start: 0,
        stride: 0,
    }
}

const BASE: Params = Params {
    name: "",
    n: 16,
    d: 1,
    height: [0; MAX_D],
    live: [0; MAX_D],
    wots: wots(35, 16, false),
    wotsc_sum: 0,
    wotsc_zero: 0,
    k: 1,
    a: 1,
    sk_len: 0,
    msg_mode: MsgMode::Default,
};

/// FIPS 205 SLH-DSA-*-128s: up to 2^64 signatures per key.
pub const PARAMS_128S: Params = Params {
    name: "128s",
    n: 16,
    d: 7,
    height: heights([9; 7]),
    live: heights([9; 7]),
    wots: wots(35, 16, false),
    k: 14,
    a: 12,
    ..BASE
};

#[cfg(slh_p128f)]
/// FIPS 205 SLH-DSA-*-128f: 22 layers of height 3, FORS 33 x 2^6; up to
/// 2^64 signatures per key.
pub const PARAMS_128F: Params = Params {
    name: "128f",
    n: 16,
    d: 22,
    height: heights([3; 22]),
    live: heights([3; 22]),
    wots: wots(35, 16, false),
    k: 33,
    a: 6,
    ..BASE
};

#[cfg(slh_p128_24)]
/// NIST SP 800-230 (initial public draft) SLH-DSA-*-128-24: one tree of
/// height 22, FORS 6 x 2^24, w 4; at most 2^24 signatures per key.
pub const PARAMS_128_24: Params = Params {
    name: "128-24",
    n: 16,
    d: 1,
    height: heights([22]),
    live: heights([22]),
    wots: wots(68, 4, false),
    k: 6,
    a: 24,
    ..BASE
};

#[cfg(slh_shrincs)]
/// SHRINCS (BIP 5a6878a) stateless fallback: h 45, d 5, k 10, a 13; a
/// budget of 2^40 signatures per key.
pub const PARAMS_SHRINCS: Params = Params {
    name: "shrincs",
    n: 16,
    d: 5,
    height: heights([9; 5]),
    live: heights([9; 5]),
    wots: wots(35, 16, false),
    k: 10,
    a: 13,
    ..BASE
};

#[cfg(slh_bonsai)]
/// Bonsai, ZIP 274 regular key: layers 8/8/16 keeping 7/7/9, WOTS+C with
/// 53 3-bit digits after one zero bit, digit sum 232, FORS 18 x 2^10.
/// Signing budget: 2^21 signatures per key.
pub const PARAMS_BONSAI: Params = Params {
    name: "bonsai",
    n: 20,
    d: 3,
    height: heights([8, 8, 16]),
    live: heights([7, 7, 9]),
    wots: wots(53, 8, false),
    wotsc_sum: 232,
    wotsc_zero: 1,
    k: 18,
    a: 10,
    msg_mode: MsgMode::Zip274,
    ..BASE
};

#[cfg(slh_bonsai)]
/// Bonsai high-volume ("custody") key: every tree in full. Signing budget:
/// 2^28 signatures.
pub const PARAMS_BONSAI_CUSTODY: Params = Params {
    name: "bonsai-custody",
    live: heights([8, 8, 16]),
    ..PARAMS_BONSAI
};

#[cfg(slh_leansphincs160)]
/// leanSPHINCS-160 (EIP-8141; ethereum/lean-sphincs 27c690a): layers 5/5/20
/// keeping 5/5/10, WOTS+C with 40 4-bit digits summing to 375, bulk
/// secrets, FORS 17 x 2^10, 32-byte SK.seed and SK.prf, on the Keccak-256
/// ADRSc backend. At most 130,687 signing requests per key of the standard
/// profile (the one built).
pub const PARAMS_LEANSPHINCS160: Params = Params {
    name: "leansphincs160",
    n: 20,
    d: 3,
    height: heights([5, 5, 20]),
    live: heights([5, 5, 10]),
    wots: wots(40, 16, true),
    wotsc_sum: 375,
    k: 17,
    a: 10,
    sk_len: 32,
    msg_mode: MsgMode::LeanSphincs160,
    ..BASE
};

#[cfg(slh_leansphincs128)]
/// leanSPHINCS-128 (EIP-8504; ethereum/EthLib c4474ed): layers 8/8/10, WOTS+C
/// with 64 2-bit digits summing to 128, FORS 24 x 2^10, 32-byte SK.seed and
/// SK.prf, on the Keccak-256 backend. At most 2^30 signatures per key.
pub const PARAMS_LEANSPHINCS128: Params = Params {
    name: "leansphincs128",
    n: 16,
    d: 3,
    height: heights([8, 8, 10]),
    live: heights([8, 8, 10]),
    wots: wots(64, 4, false),
    wotsc_sum: 128,
    k: 24,
    a: 10,
    sk_len: 32,
    msg_mode: MsgMode::LeanSphincs128,
    ..BASE
};

#[cfg(slh_sha2hw_sets)]
/// Bonsai's trees on SHA-256 (benchmark only, as the C's
/// slh_params_bonsai_sha2hw): FIPS 205's SHA-2 instantiation at n 20,
/// SK.seed and SK.prf of n bytes, a pruned level's sibling from the PRF.
/// Not ZIP 274: its verifiers take none of it.
pub const PARAMS_BONSAI_SHA2HW: Params = Params {
    name: "bonsai-sha2hw",
    msg_mode: MsgMode::Default,
    ..PARAMS_BONSAI
};

#[cfg(slh_sha2hw_sets)]
/// leanSPHINCS-160's trees on SHA-256 (benchmark only, as the C's
/// slh_params_leansphincs160_sha2hw): as [`PARAMS_BONSAI_SHA2HW`]; its
/// secrets one PRF each (the SHA-2 backends have no stream). Not EIP-8141.
pub const PARAMS_LEANSPHINCS160_SHA2HW: Params = Params {
    name: "leansphincs160-sha2hw",
    sk_len: 0,
    msg_mode: MsgMode::Default,
    ..PARAMS_LEANSPHINCS160
};

/// The sets of the C's `slh_params_all` that the build has (all but the
/// custody key and leanSPHINCS-128).
pub const PARAMS_ALL: &[&Params] = &[
    &PARAMS_128S,
    #[cfg(slh_p128f)]
    &PARAMS_128F,
    #[cfg(slh_p128_24)]
    &PARAMS_128_24,
    #[cfg(slh_shrincs)]
    &PARAMS_SHRINCS,
    #[cfg(slh_bonsai)]
    &PARAMS_BONSAI,
    #[cfg(slh_leansphincs160)]
    &PARAMS_LEANSPHINCS160,
    #[cfg(slh_sha2hw_sets)]
    &PARAMS_BONSAI_SHA2HW,
    #[cfg(slh_sha2hw_sets)]
    &PARAMS_LEANSPHINCS160_SHA2HW,
];

/// The admissible sets (hardening.md H24): every set this build has, each
/// with its digest ([`Params::digest`]) as reviewed, the C signer's table
/// (slh_params.c). A set changed in this file no longer matches its digest
/// and is refused, until its digest here is changed too (the test
/// `params::tests::digests` prints the new one).
pub(crate) const ADMISSIBLE: &[(&Params, [u8; 32])] = &[
    (
        &PARAMS_128S,
        [
            0xdd, 0xbe, 0xae, 0x54, 0xb6, 0x09, 0x63, 0x11, 0xa9, 0x79, 0xc8, 0xbf, 0x6d, 0xf1,
            0x35, 0x2f, 0x5d, 0xc9, 0xcf, 0x8f, 0xc5, 0x9e, 0x43, 0x80, 0xc5, 0x1f, 0x48, 0x12,
            0x75, 0x1a, 0xcc, 0x80,
        ],
    ),
    #[cfg(slh_p128f)]
    (
        &PARAMS_128F,
        [
            0xa5, 0x15, 0x73, 0x95, 0x38, 0x3a, 0xb0, 0xa0, 0xbd, 0xf6, 0x88, 0xe7, 0xa4, 0xa0,
            0x16, 0xb3, 0x2b, 0xec, 0xfb, 0x64, 0x59, 0xeb, 0x4b, 0xdd, 0xc5, 0x43, 0x82, 0x22,
            0xb0, 0x6f, 0xd3, 0xaf,
        ],
    ),
    #[cfg(slh_p128_24)]
    (
        &PARAMS_128_24,
        [
            0xb7, 0x05, 0xa9, 0x85, 0xa5, 0xb4, 0x73, 0xa9, 0x06, 0x4c, 0x44, 0x6c, 0x77, 0x78,
            0x79, 0x48, 0x9f, 0xe6, 0x03, 0xbf, 0x3e, 0x31, 0x42, 0x53, 0x10, 0x96, 0x08, 0xb3,
            0x3a, 0x26, 0xa5, 0x14,
        ],
    ),
    #[cfg(slh_shrincs)]
    (
        &PARAMS_SHRINCS,
        [
            0xf3, 0xc1, 0x37, 0x60, 0x17, 0xa4, 0x97, 0x77, 0x08, 0x0e, 0x3e, 0x01, 0x09, 0x06,
            0x17, 0xec, 0x89, 0xd6, 0xe6, 0x87, 0x1f, 0x9e, 0x60, 0x8f, 0x64, 0xd7, 0xf7, 0x17,
            0xa3, 0x35, 0x08, 0x77,
        ],
    ),
    #[cfg(slh_bonsai)]
    (
        &PARAMS_BONSAI,
        [
            0x8c, 0x04, 0x47, 0x01, 0xc0, 0xe5, 0xeb, 0xc0, 0xd2, 0x05, 0x9e, 0xe6, 0x33, 0x40,
            0x6e, 0x6c, 0x7f, 0xea, 0xc7, 0xcd, 0xbe, 0x45, 0xea, 0x02, 0xea, 0xe8, 0xbb, 0x62,
            0x80, 0xa8, 0x7c, 0x47,
        ],
    ),
    #[cfg(slh_bonsai)]
    (
        &PARAMS_BONSAI_CUSTODY,
        [
            0xd9, 0xeb, 0x18, 0x16, 0xb3, 0xf9, 0x94, 0xb3, 0xc0, 0xaa, 0xa6, 0xea, 0x02, 0x79,
            0x46, 0x6a, 0xf1, 0xaf, 0x5d, 0x0d, 0xbc, 0x25, 0xbc, 0x86, 0x82, 0x4a, 0x20, 0xfb,
            0xbe, 0x6d, 0x19, 0xc0,
        ],
    ),
    #[cfg(slh_leansphincs160)]
    (
        &PARAMS_LEANSPHINCS160,
        [
            0x90, 0xcc, 0x17, 0x91, 0x30, 0xe5, 0xde, 0x39, 0x5d, 0x9b, 0x2b, 0xd4, 0xca, 0x11,
            0xfd, 0xe2, 0xfb, 0x04, 0x60, 0xad, 0xdc, 0xac, 0x17, 0x8a, 0xff, 0xa2, 0xed, 0x35,
            0x2a, 0x3c, 0xa3, 0xea,
        ],
    ),
    #[cfg(slh_sha2hw_sets)]
    (
        &PARAMS_BONSAI_SHA2HW,
        [
            0x02, 0x0a, 0x22, 0xc2, 0x60, 0x8e, 0x2c, 0x21, 0x08, 0x52, 0x74, 0x9e, 0x6c, 0xda,
            0x5b, 0x39, 0xfe, 0xd3, 0x15, 0xcc, 0xcd, 0xb4, 0xc8, 0x4e, 0x74, 0x1f, 0xc1, 0xa3,
            0xff, 0xa7, 0x04, 0xbb,
        ],
    ),
    #[cfg(slh_sha2hw_sets)]
    (
        &PARAMS_LEANSPHINCS160_SHA2HW,
        [
            0x89, 0x13, 0x0c, 0x93, 0xa8, 0xb0, 0xca, 0x59, 0xa1, 0xd7, 0x52, 0x18, 0x52, 0x64,
            0x90, 0x9c, 0xc4, 0xc5, 0xbe, 0x33, 0x89, 0x6c, 0x61, 0x2f, 0xe9, 0x7e, 0xd7, 0x0d,
            0x9d, 0xa1, 0xec, 0x3d,
        ],
    ),
    #[cfg(slh_leansphincs128)]
    (
        &PARAMS_LEANSPHINCS128,
        [
            0xf7, 0xe4, 0xd7, 0x93, 0x74, 0x44, 0x1f, 0xfe, 0x23, 0x62, 0x59, 0xa7, 0x2a, 0x34,
            0xd2, 0x2c, 0xdb, 0x75, 0x95, 0xca, 0x44, 0xc9, 0x33, 0xbb, 0x1d, 0x10, 0x95, 0x13,
            0x4f, 0xd6, 0x3a, 0x54,
        ],
    ),
];

impl Params {
    /// SHA-256 of a canonical encoding of every field but the name (the C
    /// signer's slh_params_digest, the same bytes).
    pub fn digest(&self) -> [u8; 32] {
        let mut h = crate::hash::sha256::Sha256::new();
        h.update(b"SLH set v1");
        let d = usize::from(self.d).min(MAX_D);
        h.update(&[self.n, self.d]);
        h.update(&self.height[..d]);
        h.update(&self.live[..d]);
        let mode = match self.msg_mode {
            MsgMode::Default => 0u8,
            MsgMode::LeanSphincs128 => 1,
            MsgMode::Zip274 => 2,
            MsgMode::LeanSphincs160 => 3,
        };
        h.update(&[
            self.wots.len,
            self.wots.w,
            u8::from(self.wots.bulk),
            self.wots.start,
            self.wots.stride,
        ]);
        let [hi, lo] = self.wotsc_sum.to_be_bytes();
        h.update(&[hi, lo, self.wotsc_zero, self.k, self.a, self.sk_len, mode]);
        let mut out = [0u8; 32];
        h.finalize_into(&mut out);
        out
    }

    /// 0 when the set is admissible: its digest is one of [`ADMISSIBLE`]'s
    /// (the contents: an exact copy is the same set), else nonzero; `digest`
    /// gets the set's digest either way. No early exit.
    pub(crate) fn inadmissible(&self, digest: &mut [u8; 32]) -> u32 {
        *digest = self.digest();
        let mut miss = 1u32;
        for (_, want) in ADMISSIBLE {
            let d = digest
                .iter()
                .zip(want)
                .fold(0u32, |a, (x, y)| a | u32::from(x ^ y));
            miss &= u32::from(d != 0);
        }
        #[cfg(slh_test_hooks)]
        {
            miss &= test_admitted(digest);
        }
        miss
    }
}

/// What a key records (`Key::set_digest`; the C's `slh_key_commit`, the same
/// bytes): SHA-256 of a tag, the set's digest and the backend's function
/// family ([`crate::hash::suite`]), so that the key is bound to the functions
/// it is signed with, not to one implementation (hardening.md H33).
pub(crate) fn key_commit(set_digest: &[u8; 32], suite: u32) -> [u8; 32] {
    let mut h = crate::hash::sha256::Sha256::new();
    h.update(b"SLH key v1");
    h.update(set_digest);
    h.update(&suite.to_be_bytes());
    let mut out = [0u8; 32];
    h.finalize_into(&mut out);
    out
}

/// Host tests only: sets of their own (small trees) admitted by digest.
#[cfg(slh_test_hooks)]
static TEST_ADMITTED: [[core::sync::atomic::AtomicU32; 8]; 64] =
    [const { [const { core::sync::atomic::AtomicU32::new(0) }; 8] }; 64];
#[cfg(slh_test_hooks)]
static TEST_COUNT: core::sync::atomic::AtomicUsize = core::sync::atomic::AtomicUsize::new(0);

/// Admits a set of a test's own (test builds only).
#[cfg(slh_test_hooks)]
pub fn test_admit(p: &Params) {
    use core::sync::atomic::Ordering::SeqCst;
    let dg = p.digest();
    if test_admitted(&dg) == 0 {
        return;
    }
    // The slot reserved first: tests run in threads, and two admitting at
    // once took the same slot, one set lost. A slot reserved but not yet
    // written reads as no set.
    let i = TEST_COUNT.fetch_add(1, SeqCst);
    let Some(slot) = TEST_ADMITTED.get(i) else {
        return;
    };
    for (w, c) in slot.iter().zip(dg.chunks_exact(4)) {
        w.store(u32::from_le_bytes([c[0], c[1], c[2], c[3]]), SeqCst);
    }
}

/// 0 when a test admitted the digest, else 1.
#[cfg(slh_test_hooks)]
fn test_admitted(dg: &[u8; 32]) -> u32 {
    use core::sync::atomic::Ordering::SeqCst;
    let mut miss = 1u32;
    for e in TEST_ADMITTED.iter().take(TEST_COUNT.load(SeqCst)) {
        let d = e.iter().zip(dg.chunks_exact(4)).fold(0u32, |a, (w, c)| {
            a | (w.load(SeqCst) ^ u32::from_le_bytes([c[0], c[1], c[2], c[3]]))
        });
        miss &= u32::from(d != 0);
    }
    miss
}

/// The hash bytes of a stored n: every valid set has n in 16..=MAX_N, so a
/// build limited to 16 (the firmware's 128s and SHRINCS profile) has one n,
/// a constant: its n-byte copies are fixed-size and the offsets of nodes
/// need no bounds checks.
#[inline(always)]
pub(crate) const fn n_of(stored: usize) -> usize {
    if MAX_N == 16 { 16 } else { stored }
}

impl Params {
    /// Hash bytes of a valid set ([`n_of`]).
    #[inline]
    pub(crate) fn n(&self) -> usize {
        n_of(usize::from(self.n))
    }

    #[inline]
    pub(crate) fn d(&self) -> usize {
        usize::from(self.d)
    }

    #[inline]
    pub(crate) fn h(&self, j: usize) -> u32 {
        u32::from(self.height[j])
    }

    #[inline]
    pub(crate) fn k(&self) -> usize {
        usize::from(self.k)
    }

    #[inline]
    pub(crate) fn a(&self) -> u32 {
        u32::from(self.a)
    }

    #[inline]
    pub(crate) fn wots_len(&self) -> usize {
        usize::from(self.wots.len)
    }

    #[inline]
    pub(crate) fn log2_w(&self) -> usize {
        match self.wots.w {
            4 => 2,
            8 => 3,
            _ => 4,
        }
    }

    /// Bytes of SK.seed and SK.prf (of a valid set: n..=MAX_SK, so a
    /// constant in a build limited to 16, as n).
    #[inline]
    pub fn sk_bytes(&self) -> usize {
        if MAX_SK == 16 {
            16
        } else if self.sk_len != 0 {
            usize::from(self.sk_len)
        } else {
            self.n()
        }
    }

    #[inline]
    pub(crate) fn wotsc(&self) -> bool {
        cfg!(slh_wotsc) && self.wotsc_sum != 0
    }

    /// The kept height of layer j (the full height where pruning is not
    /// built).
    #[inline]
    pub(crate) fn live(&self, j: usize) -> u8 {
        if cfg!(slh_pruning) {
            self.live[j]
        } else {
            self.height[j]
        }
    }

    /// Bulk secrets (one PRF stream per tree), where built.
    #[inline]
    pub(crate) fn bulk(&self) -> bool {
        cfg!(slh_bulk) && self.wots.bulk
    }

    #[inline]
    pub(crate) fn wots_sig_bytes(&self) -> usize {
        (if self.wotsc() { 4 } else { 0 }) + self.wots_len() * self.n()
    }

    #[inline]
    pub(crate) fn fors_sig_bytes(&self) -> usize {
        self.k() * (self.a() as usize + 1) * self.n()
    }

    pub(crate) fn total_height(&self) -> usize {
        self.height
            .iter()
            .take(self.d())
            .map(|&h| usize::from(h))
            .sum()
    }

    /// FORS index bytes of the digest.
    #[inline]
    pub(crate) fn fors_digest_bytes(&self) -> usize {
        (self.k() * self.a() as usize).div_ceil(8)
    }

    /// Digest bytes, laid out as FIPS 205: few-time indices, then the tree
    /// and leaf index of the bottom layer.
    pub(crate) fn digest_bytes(&self) -> usize {
        let tree_bits = self.total_height() - usize::from(self.height[0]);
        self.fors_digest_bytes() + tree_bits.div_ceil(8) + usize::from(self.height[0]).div_ceil(8)
    }

    /// Whether the core implements this set and its buffers hold it (the
    /// C's `slh_params_valid`): n 16..MAX_N; 1..MAX_D layers of height
    /// 1..MAX_TREE_H with kept heights 1..height and at most 64 tree-index
    /// bits; WOTS with w 4, 8 or 16, the FIPS 205 chain count for plain WOTS,
    /// and for WOTS+C an encoding that fits n bytes and a reachable target
    /// sum; k 1..MAX_K and a 1..MAX_TREE_H; a digest of at most MAX_DIGEST
    /// bytes. Keygen, signing and verification refuse any other set.
    // Plain comparisons: a range's `contains` is a call at opt-level z.
    #[allow(clippy::manual_range_contains)]
    pub fn is_valid(&self) -> bool {
        // The stored n: `n()` is for valid sets.
        let n = usize::from(self.n);
        let d = self.d();
        if n < 16 || n > MAX_N || d < 1 || d > MAX_D {
            return false;
        }
        for j in 0..d {
            let (h, l) = (self.height[j], self.live[j]);
            if h < 1 || usize::from(h) > MAX_TREE_H || l < 1 || l > h {
                return false;
            }
            if !cfg!(slh_pruning) && l != h {
                return false;
            }
        }
        if self.total_height() - usize::from(self.height[0]) > 64 {
            return false;
        }
        let (w, len) = (usize::from(self.wots.w), self.wots_len());
        if w != 4 && w != 8 && w != 16 {
            return false;
        }
        let lw = self.log2_w();
        if len < 1 || len > MAX_WOTS_LEN || len * n > MAX_WOTS_LEN * MAX_N {
            return false;
        }
        if (!cfg!(slh_wotsc) && self.wotsc_sum != 0) || (!cfg!(slh_bulk) && self.wots.bulk) {
            return false;
        }
        if self.wotsc_sum == 0 {
            // FIPS 205: len1 digits of the message, len2 of the checksum.
            if self.wotsc_zero != 0 || !(8 * n).is_multiple_of(lw) {
                return false;
            }
            let len1 = 8 * n / lw;
            let mut len2 = 0;
            let mut v = len1 * (w - 1);
            while v > 0 {
                len2 += 1;
                v >>= lw;
            }
            if len != len1 + len2 || len2 * lw > 32 {
                return false;
            }
        } else {
            if usize::from(self.wotsc_zero) + len * lw > 8 * n {
                return false;
            }
            if usize::from(self.wotsc_sum) > len * (w - 1) {
                return false;
            }
        }
        if self.k < 1 || self.k() > MAX_K || self.a < 1 || self.a() as usize > MAX_TREE_H {
            return false;
        }
        if self.sk_len != 0 && (usize::from(self.sk_len) < n || usize::from(self.sk_len) > MAX_SK) {
            return false;
        }
        // ZIP 274 needs the Bonsai message hashing (as the C without
        // SLH_HAVE_BONSAI), n = 20, its 64-byte digest and a 32-bit J.
        if self.msg_mode == MsgMode::Zip274
            && (!cfg!(slh_bonsai)
                || n != 20
                || self.digest_bytes() > 64
                || self.total_height() > 32)
        {
            return false;
        }
        self.digest_bytes() <= MAX_DIGEST
    }

    /// Signature bytes (0 for an invalid set).
    pub fn sig_bytes(&self) -> usize {
        if !self.is_valid() {
            return 0;
        }
        let mut len = self.n() + self.fors_sig_bytes();
        for j in 0..self.d() {
            len += self.wots_sig_bytes() + self.h(j) as usize * self.n();
        }
        len
    }

    /// Bytes of the top-layer cache: the 2^live leaves of the top tree (0
    /// for an invalid set).
    pub fn top_cache_bytes(&self) -> usize {
        if !self.is_valid() {
            return 0;
        }
        (1usize << self.live[self.d() - 1]) * self.n()
    }

    /// Whether `backend` computes this set as specified: within its n and
    /// SK.seed length, and a set with a scheme's own message mode only on
    /// that scheme's backend (which computes no other set).
    pub fn backend_fits<B: Backend + ?Sized>(&self, backend: &B) -> bool {
        // The stored lengths: the verdict is for any set, valid or not.
        let n = usize::from(self.n);
        if self.sk_len != 0 && usize::from(self.sk_len) != n && !backend.long_sk() {
            return false;
        }
        let max_n = backend.max_n();
        if max_n != 0 && n > max_n {
            return false;
        }
        // The SHA-256 sets: their trees are measured on the SHA-2 backends
        // only (as the C's slh_backend_fits).
        #[cfg(slh_sha2hw_sets)]
        if (*self == PARAMS_BONSAI_SHA2HW || *self == PARAMS_LEANSPHINCS160_SHA2HW)
            && backend.msg_family() != crate::hash::MsgFamily::Sha2
        {
            return false;
        }
        match backend.dedicated_mode() {
            Some(m) => self.msg_mode == m,
            None => self.msg_mode == MsgMode::Default,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Each admissible set's digest is the table's (and the C's).
    #[test]
    fn digests() {
        for (p, want) in ADMISSIBLE {
            let got = p.digest();
            assert_eq!(&got, want, "{}: digest {:02x?}", p.name, got);
            assert_eq!(p.inadmissible(&mut [0; 32]), 0, "{}", p.name);
        }
        let mut lower = PARAMS_128S;
        lower.k -= 1;
        assert_ne!(lower.inadmissible(&mut [0; 32]), 0);
    }
}
