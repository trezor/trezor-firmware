//! The other Keccak backends (`slh_hash_keccak.c`): Keccak-256 over the
//! full ADRS (leanSPHINCS-128), over ADRSc (leanSPHINCS-160), and SHAKE128 (not a FIPS
//! 205 instance: F, H, T and PRF on SHAKE128, the message hashes SHAKE256,
//! for comparing costs). Their PRF streams are SHAKE256 (SHAKE128 for
//! SHAKE128) over PK.seed || ADRS || SK.seed.

#![allow(dead_code, unused_imports)]

use super::keccak::{PAD_KECCAK, PAD_SHAKE, RATE_128, RATE_256, Sponge};
use super::{Backend, HashCtx, MsgFamily, Stream};
use crate::adrs::{Adrs, AdrsLayout};
use crate::params::MsgMode;

fn begin(rate: usize, pad: u8, hc: &HashCtx, adrs: &Adrs) -> Sponge {
    let mut k = Sponge::new(rate, pad);
    k.absorb(hc.pk_seed());
    k.absorb(adrs.bytes());
    k
}

macro_rules! variant {
    ($(#[$m:meta])* $name:ident, $str:expr, $pad:expr, $rate:expr, $family:expr, $layout:expr, $mode:expr, $suite:expr) => {
        $(#[$m])*
        #[derive(Clone, Copy, Debug, Default)]
        pub struct $name;

        impl Backend for $name {
            fn name(&self) -> &'static str {
                $str
            }
            fn suite(&self) -> u32 {
                $suite
            }
            fn adrs_layout(&self) -> AdrsLayout {
                $layout
            }
            fn msg_family(&self) -> MsgFamily {
                $family
            }
            fn dedicated_mode(&self) -> Option<MsgMode> {
                $mode
            }
            fn long_sk(&self) -> bool {
                true
            }
            #[inline]
            fn thash(&self, hc: &HashCtx, out: &mut [u8], adrs: &Adrs, input: &[u8]) {
                // leanSPHINCS-160's one-block hashes on the C's Thumb-2
                // Keccak (the C signer's path, slh_hash_keccak.c).
                #[cfg(slh_keccak_bi)]
                if $layout == AdrsLayout::Compressed
                    && $pad == PAD_KECCAK
                    && trezor_slh_ffi::keccak_bi_thash_20(out, hc.pk_seed(), adrs.bytes(), input)
                {
                    return;
                }
                let mut k = begin($rate, $pad, hc, adrs);
                k.absorb(input);
                k.finalize();
                k.squeeze(out);
            }
            fn t_begin(&self, st: &mut Stream, hc: &HashCtx, adrs: &Adrs) {
                *st = Stream::Keccak(begin($rate, $pad, hc, adrs));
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
                let mut k = begin($rate, PAD_SHAKE, hc, adrs);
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
    };
}

#[cfg(slh_leansphincs128)]
variant!(
    /// leanSPHINCS-128: Keccak-256 (padding 0x01) over the full ADRS, output
    /// truncated to n; computes the leanSPHINCS-128 sets only.
    Keccak, "keccak", PAD_KECCAK, RATE_256, MsgFamily::T, AdrsLayout::Full,
    Some(MsgMode::LeanSphincs128), super::suite::KECCAK
);
#[cfg(slh_leansphincs160)]
variant!(
    /// leanSPHINCS-160: Keccak-256 over ADRSc; computes the leanSPHINCS-160 sets only.
    KeccakC, "keccak-c", PAD_KECCAK, RATE_256, MsgFamily::T, AdrsLayout::Compressed,
    Some(MsgMode::LeanSphincs160), super::suite::KECCAK_C
);
#[cfg(feature = "shake")]
variant!(
    /// SHAKE128 for F, H, T and PRF, SHAKE256 for the message hashes.
    Shake128, "shake128", PAD_SHAKE, RATE_128, MsgFamily::Shake, AdrsLayout::Full,
    None, super::suite::SHAKE128
);
