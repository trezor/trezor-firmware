//! FIPS 205 SLH-DSA-SHAKE: SHAKE256 for F, H, PRF and T, and the bulk PRF
//! stream (SHAKE256(PK.seed || ADRS || SK.seed), squeezed n bytes at a
//! time). PK.seed is shorter than the rate, so there is no midstate: F and
//! H are one permutation.

use super::keccak::Sponge;
use super::{Backend, HashCtx, MsgFamily, Stream};
use crate::adrs::{Adrs, AdrsLayout};

/// The SLH-DSA-SHAKE backend.
#[derive(Clone, Copy, Debug, Default)]
pub struct Shake;

#[inline]
fn sponge_begin(hc: &HashCtx, adrs: &Adrs) -> Sponge {
    let mut k = Sponge::shake256();
    k.absorb(hc.pk_seed());
    k.absorb(adrs.bytes());
    k
}

impl Backend for Shake {
    fn name(&self) -> &'static str {
        "shake"
    }
    fn suite(&self) -> u32 {
        crate::hash::suite::SHAKE
    }

    #[inline]
    fn adrs_layout(&self) -> AdrsLayout {
        AdrsLayout::Full
    }

    #[inline]
    fn msg_family(&self) -> MsgFamily {
        MsgFamily::Shake
    }

    #[inline]
    fn long_sk(&self) -> bool {
        true
    }

    #[inline]
    fn thash(&self, hc: &HashCtx, out: &mut [u8], adrs: &Adrs, input: &[u8]) {
        let mut k = sponge_begin(hc, adrs);
        k.absorb(input);
        k.finalize();
        k.squeeze(out);
    }

    #[inline]
    fn t_begin(&self, st: &mut Stream, hc: &HashCtx, adrs: &Adrs) {
        *st = Stream::Keccak(sponge_begin(hc, adrs));
    }

    #[inline]
    fn t_absorb(&self, st: &mut Stream, input: &[u8]) {
        if let Stream::Keccak(k) = st {
            k.absorb(input);
        }
    }

    #[inline]
    fn t_finish(&self, st: &mut Stream, out: &mut [u8]) {
        if let Stream::Keccak(k) = st {
            k.finalize();
            k.squeeze(out);
        }
    }

    #[inline]
    fn has_prf_stream(&self) -> bool {
        true
    }

    fn prf_begin(&self, st: &mut Stream, hc: &HashCtx, adrs: &Adrs) {
        let mut k = sponge_begin(hc, adrs);
        k.absorb(hc.sk_seed());
        k.finalize();
        *st = Stream::Keccak(k);
    }

    #[inline]
    fn prf_next(&self, st: &mut Stream, out: &mut [u8]) {
        if let Stream::Keccak(k) = st {
            k.squeeze(out);
        }
    }
}
