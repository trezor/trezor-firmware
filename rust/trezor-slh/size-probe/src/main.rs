//! keygen, sign and verify of SLH-DSA-SHA2-128s, the parameters and inputs
//! opaque to the optimizer, for a flash-size measurement.

#![no_std]
#![no_main]

use core::hint::black_box;
use trezor_slh::{PARAMS_128S, Sha2};

#[panic_handler]
fn panic(_: &core::panic::PanicInfo<'_>) -> ! {
    loop {}
}

/// The entry point.
#[unsafe(no_mangle)]
pub extern "C" fn _start() -> ! {
    let p = black_box(&PARAMS_128S);
    let seed = black_box([7u8; 48]);
    let mut cache = [0u8; 512 * 16];
    let mut sig = [0u8; 7856];
    if let Ok(key) = trezor_slh::keygen(p, &Sha2, &seed, black_box(Some(&mut cache[..]))) {
        let msg = black_box([1u8; 32]);
        let tc = black_box(Some(&cache[..]));
        if let Ok(len) = trezor_slh::sign(p, &Sha2, &key, &msg, black_box(None), tc, &mut sig) {
            let ok = trezor_slh::verify(
                p,
                &Sha2,
                &key.pk_seed[..16],
                &key.pk_root[..16],
                &msg,
                &sig[..len],
            );
            black_box(ok);
        }
    }
    loop {}
}
