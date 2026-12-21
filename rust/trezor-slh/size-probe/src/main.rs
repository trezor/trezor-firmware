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
    loop {}
}
