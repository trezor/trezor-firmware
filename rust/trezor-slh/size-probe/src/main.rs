//! keygen, stepped redundant signing and verify of SLH-DSA-SHA2-128s, the
//! parameters and inputs opaque to the optimizer, for a flash-size
//! measurement.

#![no_std]
#![no_main]

use core::hint::black_box;
use trezor_slh::{PARAMS_128S, Platform, Sha2, SignSession, State, Step, Steps};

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
    if let Ok(key) = trezor_slh::keygen(p, &Sha2, &seed, black_box(Some(&mut cache[..]))) {
        let msg = black_box([1u8; 32]);
        let tc = black_box(Some(&cache[..]));
        let mut s = SignSession::new(p, &Sha2);
        let steps = black_box(Steps::FORS_TREES | Steps::REDUNDANT);
        if s.begin(&mut plat, &key, &msg, black_box(None), tc, &mut sig, steps)
            .is_ok()
        {
            while let Ok(Step::More) = s.step(&mut plat, &msg, &mut sig) {
                black_box(s.progress());
            }
            let len = s.finish(&mut plat, &mut sig);
            let (pk_seed, pk_root) = (&key.pk_seed[..16], &key.pk_root[..16]);
            black_box(trezor_slh::verify(
                p,
                &Sha2,
                pk_seed,
                pk_root,
                &msg,
                &sig[..len],
            ));
        }
    }
    shrincs(&mut plat, &mut sig);
    #[cfg(feature = "all")]
    others(&mut plat, &mut sig, &mut cache);
    loop {}
}

/// SHRINCS: keygen, a redundant stateless signature, verify.
fn shrincs(plat: &mut Plat, sig: &mut [u8]) {
    use trezor_slh::shrincs;
    let seed = black_box([5u8; 48]);
    let (shape, depth) = black_box((0u8, 31u8));
    if let Ok(k) = shrincs::keygen(&Sha2, &seed, shape, depth, None) {
        let msg = black_box([2u8; 32]);
        let mode = black_box(trezor_slh::SignMode::Redundant);
        if let Ok(l) = shrincs::sign_stateless(&Sha2, plat, &k, &msg, b"", None, None, mode, sig) {
            black_box(shrincs::verify(&Sha2, &k.pubkey(), &msg, b"", &sig[..l]));
        }
    }
}

/// Bonsai, EIP-8141, EIP-8504: keygen, a redundant signature, verify.
#[cfg(feature = "all")]
fn others(plat: &mut Plat, sig: &mut [u8], cache: &mut [u8]) {
    use trezor_slh::{SignMode, bonsai, eip8141, eip8504};
    let mode = black_box(SignMode::Redundant);
    let msg = black_box([3u8; 40]);
    if let Ok(k) = bonsai::keygen(
        &black_box([1; 40]),
        &black_box([2; 20]),
        bonsai::Mode::Regular,
        None,
    ) {
        if let Ok(l) = bonsai::sign(plat, bonsai::Mode::Regular, &k, &msg, b"", None, mode, sig) {
            black_box(bonsai::verify(&bonsai::pubkey(&k), &msg, b"", &sig[..l]));
        }
    }
    let _ = cache;
    if let Ok(k) = eip8141::keygen(&black_box([4; 32]), None) {
        if let Ok(l) = eip8141::sign(plat, &k, &msg, None, mode, sig) {
            black_box(eip8141::verify(&eip8141::pubkey(&k), &msg, &sig[..l]));
        }
    }
    if let Ok(k) = eip8504::keygen(&black_box([6; 32]), None) {
        if let Ok(l) = eip8504::sign(plat, &k, &msg[..32], None, mode, sig) {
            black_box(eip8504::verify(&eip8504::pubkey(&k), &msg[..32], &sig[..l]));
        }
    }
}
