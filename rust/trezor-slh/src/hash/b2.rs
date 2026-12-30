//! Bonsai (ZIP 274, ZPQ-B2SB-160): F, H and PRF are unkeyed BLAKE2s-256, T
//! unkeyed BLAKE2b-512, each started from PK.seed padded to one block and
//! compressed once with the final flag clear. Outputs truncated to n.

use super::blake2::{Blake2b, Blake2s, compress_b, compress_s};
use super::{Backend, HashCtx, MsgFamily, Stream};
use crate::adrs::{Adrs, AdrsLayout};
use crate::params::MsgMode;

/// The ZIP 274 backend (`slh_hash_blake2`); computes the ZIP 274 sets only.
#[derive(Clone, Copy, Debug, Default)]
pub struct Blake2;

impl Backend for Blake2 {
    fn name(&self) -> &'static str {
        "blake2"
    }
    fn suite(&self) -> u32 {
        crate::hash::suite::ZIP274
    }

    fn adrs_layout(&self) -> AdrsLayout {
        AdrsLayout::Compressed
    }

    fn msg_family(&self) -> MsgFamily {
        MsgFamily::T
    }

    fn dedicated_mode(&self) -> Option<MsgMode> {
        Some(MsgMode::Zip274)
    }

    fn seed(&self, hc: &mut HashCtx) {
        let mut block = [0u8; 128];
        block[..hc.n()].copy_from_slice(hc.pk_seed());
        let mut s = Blake2s::new(32, &[], &[]).state();
        let mut b64 = [0u8; 64];
        b64.copy_from_slice(&block[..64]);
        compress_s(&mut s, &b64, 64, false);
        hc.pre = s;
        let mut b = Blake2b::new(64, &[], &[]).state();
        compress_b(&mut b, &block, 128, false);
        hc.pre_b = b;
    }

    #[inline]
    fn thash(&self, hc: &HashCtx, out: &mut [u8], adrs: &Adrs, input: &[u8]) {
        let mut s = Blake2s::from_midstate(hc.pre, 64, 32);
        s.update(adrs.bytes());
        s.update(input);
        s.finalize_into(out);
    }

    fn t_begin(&self, st: &mut Stream, hc: &HashCtx, adrs: &Adrs) {
        let mut b = Blake2b::from_midstate(hc.pre_b, 128, 64);
        b.update(adrs.bytes());
        *st = Stream::Blake2b(b);
    }

    fn t_absorb(&self, st: &mut Stream, input: &[u8]) {
        if let Stream::Blake2b(b) = st {
            b.update(input);
        }
    }

    fn t_finish(&self, st: &mut Stream, out: &mut [u8]) {
        if let Stream::Blake2b(b) = st {
            b.finalize_into(out);
        }
    }
}
