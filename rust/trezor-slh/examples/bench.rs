//! Host timings of 128s keygen, sign and verify:
//! `cargo run --release --example bench [--features small] [iters]`.

use std::hint::black_box;
use std::time::Instant;
use trezor_slh::{Backend, PARAMS_128S, Sha2, Shake};

fn bench(b: &'static dyn Backend, name: &str, iters: u32) {
    let p = &PARAMS_128S;
    let seed: Vec<u8> = (0..48).map(|i| (i * 17 + 3) as u8).collect();
    let msg = [0x42u8; 32];
    let mut sig = vec![0u8; p.sig_bytes()];
    // Through the concrete type in the fast build (monomorphized), as a
    // caller would.
    macro_rules! run {
        ($b:expr) => {{
            let t0 = Instant::now();
            let mut key = None;
            for _ in 0..iters {
                key = Some(trezor_slh::keygen(p, $b, black_box(&seed), None).unwrap());
            }
            let key = key.unwrap();
            let t1 = Instant::now();
            for _ in 0..iters {
                trezor_slh::sign(p, $b, &key, black_box(&msg), None, None, &mut sig).unwrap();
            }
            let t2 = Instant::now();
            let mut ok = true;
            for _ in 0..10 * iters {
                ok &= trezor_slh::verify(p, $b, &key.pk_seed[..16], &key.pk_root[..16], &msg, &sig);
            }
            let t3 = Instant::now();
            assert!(ok);
            (t1 - t0, t2 - t1, t3 - t2)
        }};
    }
    let (k, s, v) = match name {
        "sha2" => run!(&Sha2),
        _ => run!(&Shake),
    };
    let ms = |d: std::time::Duration, i: u32| d.as_secs_f64() * 1e3 / f64::from(i);
    println!(
        "Rust {:<5} {:<10} 128s keygen {:7.2} ms  sign {:8.2} ms  verify {:6.3} ms",
        if cfg!(feature = "small") {
            "small"
        } else {
            "fast"
        },
        b.name(),
        ms(k, iters),
        ms(s, iters),
        ms(v, 10 * iters)
    );
}

fn main() {
    let iters = std::env::args()
        .nth(1)
        .and_then(|a| a.parse().ok())
        .unwrap_or(5);
    bench(&Sha2, "sha2", iters);
    bench(&Shake, "shake", iters);
}
