//! Message hashing (`slh_msg.c`): R = PRF_msg(SK.prf, opt_rand, M) and the
//! digest H_msg(R, PK.seed, PK.root, M). FIPS 205 SHA-2 or SHAKE by the
//! backend's family, else its T. Only the default message mode for now.

use crate::Error;
use crate::adrs::{Adrs, types};
#[cfg(feature = "shake")]
use crate::hash::keccak::Sponge;
#[cfg(feature = "sha2")]
use crate::hash::sha256::Sha256;
use crate::hash::{Backend, HashCtx, MsgFamily, Stream};
use crate::params::{MsgMode, Params};
#[allow(unused_imports)]
use crate::util::wipe;

/// R into `r` (n bytes).
pub(crate) fn prf_msg<B: Backend + ?Sized>(
    p: &Params,
    b: &B,
    hc: &HashCtx,
    sk_prf: &[u8],
    opt_rand: &[u8],
    msg: &[u8],
    r: &mut [u8],
) -> Result<(), Error> {
    if p.msg_mode != MsgMode::Default {
        return Err(Error::Unsupported);
    }
    match b.msg_family() {
        #[cfg(feature = "sha2")]
        MsgFamily::Sha2 => {
            // HMAC-SHA-256(SK.prf, opt_rand || M); the key is n < 64 bytes.
            let mut pad = [0x36u8; 64];
            for (x, k) in pad.iter_mut().zip(sk_prf) {
                *x ^= k;
            }
            let mut inner = [0u8; 32];
            let mut h = Sha256::new();
            h.update(&pad);
            h.update(opt_rand);
            h.update(msg);
            h.finalize_into(&mut inner);
            for x in pad.iter_mut() {
                *x ^= 0x36 ^ 0x5c;
            }
            let mut out = [0u8; 32];
            h = Sha256::new();
            h.update(&pad);
            h.update(&inner);
            h.finalize_into(&mut out);
            r.copy_from_slice(&out[..r.len()]);
            h.wipe();
            wipe(&mut pad);
            wipe(&mut inner);
            wipe(&mut out);
        }
        #[cfg(feature = "shake")]
        MsgFamily::Shake => {
            let mut k = Sponge::shake256();
            k.absorb(sk_prf);
            k.absorb(opt_rand);
            k.absorb(msg);
            k.finalize();
            k.squeeze(r);
            k.wipe(); // invertible: SK.prf would come back
        }
        MsgFamily::T => {
            let mut a = Adrs::new(b.adrs_layout());
            a.set_type(types::MSG_RANDOM);
            let mut st = Stream::default();
            b.t_begin(&mut st, hc, &a);
            b.t_absorb(&mut st, sk_prf);
            b.t_absorb(&mut st, opt_rand);
            b.t_absorb(&mut st, msg);
            b.t_finish(&mut st, r);
            st.wipe();
        }
        #[allow(unreachable_patterns)]
        _ => return Err(Error::Unsupported),
    }
    Ok(())
}

/// The digest H_msg(R, PK.seed, PK.root, M), `out.len()` bytes.
pub(crate) fn h_msg<B: Backend + ?Sized>(
    p: &Params,
    b: &B,
    hc: &HashCtx,
    r: &[u8],
    pk_root: &[u8],
    msg: &[u8],
    out: &mut [u8],
) -> Result<(), Error> {
    if p.msg_mode != MsgMode::Default {
        return Err(Error::Unsupported);
    }
    let n = r.len();
    match b.msg_family() {
        #[cfg(feature = "sha2")]
        MsgFamily::Sha2 => {
            // MGF1-SHA-256(R || PK.seed || SHA-256(R || PK.seed || PK.root || M))
            let mut seed = [0u8; 2 * crate::MAX_N + 36];
            let mut h = Sha256::new();
            h.update(r);
            h.update(hc.pk_seed());
            h.update(pk_root);
            h.update(msg);
            seed[..n].copy_from_slice(r);
            seed[n..2 * n].copy_from_slice(hc.pk_seed());
            h.finalize_into(&mut seed[2 * n..2 * n + 32]);
            for (i, chunk) in out.chunks_mut(32).enumerate() {
                seed[2 * n + 32..2 * n + 36].copy_from_slice(&(i as u32).to_be_bytes());
                let block = Sha256::digest(&seed[..2 * n + 36]);
                chunk.copy_from_slice(&block[..chunk.len()]);
            }
        }
        #[cfg(feature = "shake")]
        MsgFamily::Shake => {
            let mut k = Sponge::shake256();
            k.absorb(r);
            k.absorb(hc.pk_seed());
            k.absorb(pk_root);
            k.absorb(msg);
            k.finalize();
            k.squeeze(out);
        }
        MsgFamily::T => {
            for (i, chunk) in out.chunks_mut(n).enumerate() {
                let mut a = Adrs::new(b.adrs_layout());
                a.set_type(types::MSG_DIGEST);
                a.set_word(3, i as u32);
                let mut st = Stream::default();
                let mut block = [0u8; crate::MAX_N];
                b.t_begin(&mut st, hc, &a);
                b.t_absorb(&mut st, r);
                b.t_absorb(&mut st, pk_root);
                b.t_absorb(&mut st, msg);
                b.t_finish(&mut st, &mut block[..n]);
                chunk.copy_from_slice(&block[..chunk.len()]);
            }
        }
        #[allow(unreachable_patterns)]
        _ => return Err(Error::Unsupported),
    }
    Ok(())
}
