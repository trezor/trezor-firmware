//! Starknet L1's BLAKE2s instantiation of SLH-DSA's hash functions
//! (starkware-libs/starknet-l1, `crates/ledger_core/src/slh_blake2s.rs` and
//! `hash.rs`): SLH-BLAKE2s-128s and SLH-BLAKE2s-128f. Starknet's own
//! construction, not a FIPS 205 instantiation. Every function is unkeyed
//! BLAKE2s-256 of
//!
//! ```text
//! 08 00 00 00 || tag (8 bytes) || the inputs, concatenated
//! ```
//!
//! truncated to n = 16: F "SLH-F/v0", H "SLH-H/v0", T_l "SLH-T/v0" and PRF
//! "SLH-P/v0" over PK.seed || ADRS || M (PRF: SK.seed), the address in the
//! packed layout (`adrs`, 20 bytes); the message hashes (tags R, D, M) are
//! in `msg`. F and PRF hash 12 + 16 + 20 + 16 = 64 bytes: one block, one
//! compression, from no midstate (the block holds the address and the
//! input).
//!
//! The core has one slot for F, H and PRF (`thash`): PRF is the call whose
//! address type is WOTS_PRF or FORS_PRF, as in every address FIPS 205
//! builds; of the others, n bytes are F and 2n bytes H.
//!
//! # Speed, and where more can be had
//!
//! A signature with the top tree cached, on a Safe 7 (T3W1 secmon, 160 MHz,
//! measured 2026-12-23, one run each):
//!
//! | signer | SLH-BLAKE2s-128f | SLH-BLAKE2s-128s |
//! |---|---|---|
//! | C fast | 3.5 s | 62 s |
//! | C small | 5.9 s | 105 s |
//! | this backend, `ext` (opt 3) | 3.6 s | 65 s |
//! | this backend, `smallft` (opt z) | 4.0 s | 71 s |
//!
//! The same sets on the HASH peripheral's SHA-256 take 0.17 s and 2.8 s
//! here. Unlike there, this backend has no chain routine, which is why the C
//! is ahead on BLAKE2s. Nothing below is done or measured, and no profile
//! was taken:
//! - The `chain` and `wots_leaf` slots of [`Backend`], as `stm32_hash`
//!   fills them. F's block is 64 bytes of message words and nothing else, so
//!   a chain can keep the 16 words and change only the hash-address word and
//!   the four value words per step, where today every step builds the block
//!   from bytes, serializes the output and wipes. The C's estimate for the
//!   same change: 15 to 25% of the chain time for 200 to 300 B.
//! - The compression: `compress_s` is rolled or unrolled by the
//!   `blake2s-unroll` feature (unrolled in both variants; on Bonsai that
//!   alone was a factor of 2.2). An assembly compression (the C tree has
//!   `eth/blake2s_thumb2.S`) would have to come through the `ffi` shim like
//!   the image's other primitives: this crate forbids unsafe code.

use super::blake2::{BLAKE2S_256_START, Blake2s, compress_s};
use super::{Backend, HashCtx, MsgFamily, Stream};
use crate::adrs::{Adrs, AdrsLayout, types};
use crate::util::wipe;

/// The 12 bytes before a function's inputs: the tag's length in four
/// little-endian bytes, then the tag "SLH-x/v0".
#[inline]
pub(crate) const fn frame(function: u8) -> [u8; 12] {
    [
        8, 0, 0, 0, b'S', b'L', b'H', b'-', function, b'/', b'v', b'0',
    ]
}

/// A BLAKE2s-256 over a function's frame.
fn begin(function: u8) -> Blake2s {
    let mut s = Blake2s::new(32, &[], &[]);
    s.update(&frame(function));
    s
}

/// The first `out.len()` bytes of BLAKE2s-256 over a function's frame and
/// `parts`, concatenated: H and the message hashes. One copy in the image
/// (not inlined: the streaming hasher behind it is the large part).
#[inline(never)]
pub(crate) fn hash(function: u8, parts: &[&[u8]], out: &mut [u8]) {
    let mut s = begin(function);
    for p in parts {
        s.update(p);
    }
    s.finalize_into(out);
    s.wipe(); // it buffered the inputs (SK.prf for PRF_msg)
}

/// The backend of SLH-BLAKE2s-128s and -128f (`slh_hash_blake2s`).
#[derive(Clone, Copy, Debug, Default)]
pub struct SlhBlake2s;

impl Backend for SlhBlake2s {
    fn name(&self) -> &'static str {
        "blake2s"
    }

    #[inline]
    fn adrs_layout(&self) -> AdrsLayout {
        AdrsLayout::Packed
    }

    #[inline]
    fn msg_family(&self) -> MsgFamily {
        MsgFamily::Blake2s
    }

    #[inline]
    fn max_n(&self) -> usize {
        16
    }

    #[inline]
    #[cfg_attr(slh_hot, optimize(speed))]
    fn thash(&self, hc: &HashCtx, out: &mut [u8], adrs: &Adrs, input: &[u8]) {
        let pk_seed = hc.pk_seed();
        let a = adrs.bytes();
        // The type: the packed address's bytes 2 and 3.
        let raw = adrs.raw();
        let prf =
            raw[3] == 0 && (raw[2] == types::WOTS_PRF as u8 || raw[2] == types::FORS_PRF as u8);
        let function = if prf {
            b'P'
        } else if input.len() <= pk_seed.len() {
            b'F'
        } else {
            b'H'
        };
        // F and PRF: one block, one compression.
        let head = 12 + pk_seed.len() + a.len();
        if head + input.len() == 64 {
            let mut block = [0u8; 64];
            block[..12].copy_from_slice(&frame(function));
            block[12..12 + pk_seed.len()].copy_from_slice(pk_seed);
            block[12 + pk_seed.len()..head].copy_from_slice(a);
            block[head..].copy_from_slice(input);
            let mut h = BLAKE2S_256_START;
            compress_s(&mut h, &block, 64, true);
            for (o, b) in out.iter_mut().zip(h.iter().flat_map(|w| w.to_le_bytes())) {
                *o = b;
            }
            wipe(&mut block);
            return;
        }
        hash(function, &[pk_seed, a, input], out);
    }

    fn t_begin(&self, st: &mut Stream, hc: &HashCtx, adrs: &Adrs) {
        let mut s = begin(b'T');
        s.update(hc.pk_seed());
        s.update(adrs.bytes());
        *st = Stream::Blake2s(s);
    }

    fn t_absorb(&self, st: &mut Stream, input: &[u8]) {
        if let Stream::Blake2s(s) = st {
            s.update(input);
        }
    }

    fn t_finish(&self, st: &mut Stream, out: &mut [u8]) {
        if let Stream::Blake2s(s) = st {
            s.finalize_into(out);
        }
    }
}
