//! keygen, stepped redundant signing and verify of SLH-DSA-SHA2-128s, the
//! parameters and inputs opaque to the optimizer, for a flash-size
//! measurement.

#![no_std]
#![no_main]

use core::hint::black_box;
use trezor_slh::{PARAMS_128S, Platform, SignSession, State, Step, Steps};

/// The SHA-2 backend: in software, or (`hw`) the HASH peripheral's over
/// stand-in registers.
#[cfg(not(feature = "hw"))]
static SHA2: trezor_slh::Sha2 = trezor_slh::Sha2;
#[cfg(feature = "hw")]
static SHA2: trezor_slh::hash::stm32_hash::Stm32Hash<Regs> =
    trezor_slh::hash::stm32_hash::Stm32Hash::new(Regs);

/// The backend as the firmware's sessions hold it: a trait object the
/// optimizer cannot resolve (`xxl`: the type itself).
#[cfg(not(feature = "xxl"))]
fn backend() -> &'static dyn trezor_slh::Backend {
    black_box(&SHA2)
}
#[cfg(all(feature = "xxl", not(feature = "hw")))]
fn backend() -> &'static trezor_slh::Sha2 {
    &SHA2
}
#[cfg(all(feature = "xxl", feature = "hw"))]
fn backend() -> &'static trezor_slh::hash::stm32_hash::Stm32Hash<Regs> {
    &SHA2
}

/// Registers the optimizer cannot see through.
#[cfg(feature = "hw")]
struct Regs;

#[cfg(feature = "hw")]
impl trezor_slh::hash::stm32_hash::HashRegs for Regs {
    #[inline(always)]
    fn read(&self, offset: usize) -> u32 {
        black_box(offset) as u32
    }
    #[inline(always)]
    fn write(&self, offset: usize, value: u32) {
        black_box((offset, value));
    }
}

/// The image's primitives (`defines` with SLH_RUST_EXTERN=1): stand-ins.
#[cfg(feature = "defines")]
#[allow(non_snake_case)]
mod prims {
    use core::hint::black_box;
    #[unsafe(no_mangle)]
    #[inline(never)]
    extern "C" fn slh_prim_sha256_compress(state: *mut u32, block: *const u8) {
        black_box((state, block));
    }
    #[unsafe(no_mangle)]
    #[inline(never)]
    extern "C" fn slh_prim_blake2b_compress(h: *mut u64, block: *const u8, t: u64, last: u32) {
        black_box((h, block, t, last));
    }
    #[unsafe(no_mangle)]
    #[inline(never)]
    extern "C" fn slh_prim_blake2s_compress(h: *mut u32, block: *const u8, t: u64, last: u32) {
        black_box((h, block, t, last));
    }
    #[unsafe(no_mangle)]
    #[inline(never)]
    extern "C" fn slh_keccak_f1600(state: *mut u64) {
        black_box(state);
    }
    // trezor-crypto's, called as they are.
    #[unsafe(no_mangle)]
    #[inline(never)]
    extern "C" fn sha256_Init(ctx: *mut u32) {
        black_box(ctx);
    }
    #[unsafe(no_mangle)]
    #[inline(never)]
    extern "C" fn sha256_Init_ex(ctx: *mut u32, state: *const u32, bitcount: u64) {
        black_box((ctx, state, bitcount));
    }
    #[unsafe(no_mangle)]
    #[inline(never)]
    extern "C" fn sha256_Update(ctx: *mut u32, data: *const u8, len: usize) {
        black_box((ctx, data, len));
    }
    #[unsafe(no_mangle)]
    #[inline(never)]
    extern "C" fn sha256_Final(ctx: *mut u32, digest: *mut u8) {
        black_box((ctx, digest));
    }
    #[unsafe(no_mangle)]
    #[inline(never)]
    extern "C" fn sha256_Raw(data: *const u8, len: usize, digest: *mut u8) {
        black_box((data, len, digest));
    }
    #[unsafe(no_mangle)]
    #[inline(never)]
    extern "C" fn hmac_sha256_Init(ctx: *mut u8, key: *const u8, key_len: u32) {
        black_box((ctx, key, key_len));
    }
    #[unsafe(no_mangle)]
    #[inline(never)]
    extern "C" fn hmac_sha256_Update(ctx: *mut u8, msg: *const u8, msg_len: u32) {
        black_box((ctx, msg, msg_len));
    }
    #[unsafe(no_mangle)]
    #[inline(never)]
    extern "C" fn hmac_sha256_Final(ctx: *mut u8, hmac: *mut u8) {
        black_box((ctx, hmac));
    }
    #[unsafe(no_mangle)]
    #[inline(never)]
    extern "C" fn memzero(p: *mut u8, len: usize) {
        black_box((p, len));
    }
}

#[panic_handler]
fn panic(_: &core::panic::PanicInfo<'_>) -> ! {
    loop {}
}

/// The platform: a stand-in for the hardware RNG.
struct Plat(State);

impl Platform for Plat {
    fn rand32(&mut self) -> u32 {
        black_box(0x1234_5678)
    }
    fn state(&mut self) -> &mut State {
        &mut self.0
    }
}

/// The entry point.
#[unsafe(no_mangle)]
pub extern "C" fn _start() -> ! {
    let p = black_box(&PARAMS_128S);
    let seed = black_box([7u8; 48]);
    let mut cache = [0u8; 512 * 16];
    let mut sig = [0u8; 7856];
    let mut plat = Plat(State::new());
    if let Ok(key) = trezor_slh::keygen(p, backend(), &seed, black_box(Some(&mut cache[..]))) {
        let msg = black_box([1u8; 32]);
        let tc = black_box(Some(&cache[..]));
        let mut s = SignSession::new(p, backend());
        #[cfg(slh_redundant)]
        let steps = black_box(Steps::FORS_TREES | Steps::REDUNDANT);
        #[cfg(not(slh_redundant))]
        let steps = black_box(Steps::FORS_TREES);
        if s.begin(&mut plat, &key, &msg, black_box(None), tc, &mut sig, steps)
            .is_ok()
        {
            while let Ok(Step::More) = s.step(&mut plat, &msg, &mut sig) {
                black_box(s.progress());
            }
            let len = s.finish(&mut plat, &mut sig);
            #[cfg(slh_verify)]
            {
                let (pk_seed, pk_root) = (&key.pk_seed[..16], &key.pk_root[..16]);
                black_box(trezor_slh::verify(
                    p,
                    backend(),
                    pk_seed,
                    pk_root,
                    &msg,
                    &sig[..len],
                ));
            }
            black_box(len);
        }
    }
    #[cfg(slh_shrincs)]
    shrincs(&mut plat, &mut sig);
    others(&mut plat, &mut sig);
    loop {}
}

/// SHRINCS: keygen, a redundant stateless signature, verify.
#[cfg(slh_shrincs)]
fn shrincs(plat: &mut Plat, sig: &mut [u8]) {
    use trezor_slh::shrincs;
    let seed = black_box([5u8; 48]);
    let (shape, depth) = black_box((0u8, 31u8));
    if let Ok(k) = shrincs::keygen(backend(), &seed, shape, depth, None) {
        let msg = black_box([2u8; 32]);
        #[cfg(slh_redundant)]
        let mode = black_box(trezor_slh::SignMode::Redundant);
        #[cfg(not(slh_redundant))]
        let mode = black_box(trezor_slh::SignMode::Fast);
        if let Ok(l) =
            shrincs::sign_stateless(backend(), plat, &k, &msg, b"", None, None, mode, sig)
        {
            #[cfg(slh_verify)]
            black_box(shrincs::verify(
                backend(),
                &k.pubkey(),
                &msg,
                b"",
                &sig[..l],
            ));
            black_box(l);
        }
    }
}

/// A scheme's signing mode: redundant where built.
#[cfg(any(slh_bonsai, slh_leansphincs160, slh_leansphincs128))]
fn scheme_mode() -> trezor_slh::SignMode {
    #[cfg(slh_redundant)]
    return black_box(trezor_slh::SignMode::Redundant);
    #[cfg(not(slh_redundant))]
    black_box(trezor_slh::SignMode::Fast)
}

/// Bonsai, leanSPHINCS-160, leanSPHINCS-128 (those the crate has): keygen, a signature,
/// verify.
fn others(plat: &mut Plat, sig: &mut [u8]) {
    let _ = (&plat, &sig);
    #[cfg(any(slh_bonsai, slh_leansphincs160, slh_leansphincs128))]
    let msg = black_box([3u8; 40]);
    #[cfg(slh_bonsai)]
    {
        use trezor_slh::bonsai;
        if let Ok(k) = bonsai::keygen(
            &black_box([1; 40]),
            &black_box([2; 20]),
            bonsai::Mode::Regular,
            None,
        ) {
            let r = bonsai::sign(
                plat,
                bonsai::Mode::Regular,
                &k,
                &msg,
                b"",
                None,
                scheme_mode(),
                sig,
            );
            if let Ok(l) = r {
                #[cfg(slh_verify)]
                black_box(bonsai::verify(&bonsai::pubkey(&k), &msg, b"", &sig[..l]));
                black_box(l);
            }
        }
    }
    #[cfg(slh_leansphincs160)]
    {
        use trezor_slh::leansphincs160;
        if let Ok(k) = leansphincs160::keygen(&black_box([4; 32]), None) {
            if let Ok(l) = leansphincs160::sign(plat, &k, &msg, None, scheme_mode(), sig) {
                #[cfg(slh_verify)]
                black_box(leansphincs160::verify(&leansphincs160::pubkey(&k), &msg, &sig[..l]));
                black_box(l);
            }
        }
    }
    #[cfg(slh_leansphincs128)]
    {
        use trezor_slh::leansphincs128;
        if let Ok(k) = leansphincs128::keygen(&black_box([6; 32]), None) {
            if let Ok(l) = leansphincs128::sign(plat, &k, &msg[..32], None, scheme_mode(), sig) {
                #[cfg(slh_verify)]
                black_box(leansphincs128::verify(&leansphincs128::pubkey(&k), &msg[..32], &sig[..l]));
                black_box(l);
            }
        }
    }
}
