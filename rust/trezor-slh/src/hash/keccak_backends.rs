//! leanSPHINCS-160's backend: Keccak-256 over ADRSc. Its PRF stream is
//! SHAKE256 over PK.seed || ADRS || SK.seed.

use super::keccak::{PAD_KECCAK, PAD_SHAKE, RATE_256, Sponge};
use super::{Backend, HashCtx, MsgFamily, Stream};
use crate::adrs::{Adrs, AdrsLayout};
use crate::params::MsgMode;

fn begin(rate: usize, pad: u8, hc: &HashCtx, adrs: &Adrs) -> Sponge {
    let mut k = Sponge::new(rate, pad);
    k.absorb(hc.pk_seed());
    k.absorb(adrs.bytes());
    k
}

/// leanSPHINCS-160: Keccak-256 over ADRSc; computes the leanSPHINCS-160
/// sets only.
#[derive(Clone, Copy, Debug, Default)]
pub struct KeccakC;

impl Backend for KeccakC {
    fn name(&self) -> &'static str {
        "keccak-c"
    }
    fn suite(&self) -> u32 {
        super::suite::KECCAK_C
    }
    fn adrs_layout(&self) -> AdrsLayout {
        AdrsLayout::Compressed
    }
    fn msg_family(&self) -> MsgFamily {
        MsgFamily::T
    }
    fn dedicated_mode(&self) -> Option<MsgMode> {
        Some(MsgMode::LeanSphincs160)
    }
    fn long_sk(&self) -> bool {
        true
    }
    #[inline]
    fn thash(&self, hc: &HashCtx, out: &mut [u8], adrs: &Adrs, input: &[u8]) {
        // leanSPHINCS-160's one-block hashes on the image's Thumb-2
        // Keccak (sec/slh/slh_keccak.c).
        #[cfg(slh_keccak_bi)]
        if trezor_slh_ffi::keccak_bi_thash_20(out, hc.pk_seed(), adrs.bytes(), input) {
            return;
        }
        let mut k = begin(RATE_256, PAD_KECCAK, hc, adrs);
        k.absorb(input);
        k.finalize();
        k.squeeze(out);
    }
    fn t_begin(&self, st: &mut Stream, hc: &HashCtx, adrs: &Adrs) {
        *st = Stream::Keccak(begin(RATE_256, PAD_KECCAK, hc, adrs));
    }
    fn t_absorb(&self, st: &mut Stream, input: &[u8]) {
        if let Stream::Keccak(k) = st {
            k.absorb(input);
        }
    }
    fn t_finish(&self, st: &mut Stream, out: &mut [u8]) {
        if let Stream::Keccak(k) = st {
            k.finalize();
            k.squeeze(out);
        }
    }
    fn has_prf_stream(&self) -> bool {
        true
    }
    fn prf_begin(&self, st: &mut Stream, hc: &HashCtx, adrs: &Adrs) {
        let mut k = begin(RATE_256, PAD_SHAKE, hc, adrs);
        k.absorb(hc.sk_seed());
        k.finalize();
        *st = Stream::Keccak(k);
    }
    fn prf_next(&self, st: &mut Stream, out: &mut [u8]) {
        if let Stream::Keccak(k) = st {
            k.squeeze(out);
        }
    }
}
