//! Host timings of 128s keygen, sign (one pass, and stepped redundant) and
//! verify: `cargo run --release --example bench [--features small] [iters]`.

use std::hint::black_box;
use std::time::{Duration, Instant};
use trezor_slh::{Backend, PARAMS_128S, Platform, Sha2, Shake, SignSession, State, Step, Steps};

/// The benchmark's platform: xorshift (not a real RNG).
struct Rng(u32, State);

impl Platform for Rng {
    fn rand32(&mut self) -> u32 {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 17;
        self.0 ^= self.0 << 5;
        self.0
    }
    fn state(&mut self) -> &mut State {
        &mut self.1
    }
}

fn ms(d: Duration, i: u32) -> f64 {
    d.as_secs_f64() * 1e3 / f64::from(i)
}

fn bench(b: &'static dyn Backend, name: &str, iters: u32) {
    let p = &PARAMS_128S;
    let seed: Vec<u8> = (0..48).map(|i| (i * 17 + 3) as u8).collect();
    let msg = [0x42u8; 32];
    let mut sig = vec![0u8; p.sig_bytes()];
    let mut plat = Rng(0x9E37_79B9, State::new());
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
                trezor_slh::sign(
                    p,
                    $b,
                    &mut plat,
                    &key,
                    black_box(&msg),
                    None,
                    None,
                    &mut sig,
                )
                .unwrap();
            }
            let t2 = Instant::now();
            let mut red = Duration::ZERO;
            if trezor_slh::config::HAVE_REDUNDANT {
                // Stepped redundant signing, as a UI would run it.
                let t = Instant::now();
                for _ in 0..iters {
                    let mut s = SignSession::new(p, $b);
                    let st = Steps::FORS_TREES | Steps::REDUNDANT;
                    s.begin(&mut plat, &key, &msg, None, None, &mut sig, st)
                        .unwrap();
                    while s.step(&mut plat, &msg, &mut sig).unwrap() == Step::More {}
                    assert_eq!(s.finish(&mut plat, &mut sig), sig.len());
                }
                red = t.elapsed();
            }
            let t3 = Instant::now();
            let mut ok = true;
            for _ in 0..10 * iters {
                ok &= trezor_slh::verify(p, $b, &key.pk_seed[..16], &key.pk_root[..16], &msg, &sig);
            }
            let t4 = Instant::now();
            assert!(ok);
            (t1 - t0, t2 - t1, red, t4 - t3)
        }};
    }
    let (k, s, r, v) = match name {
        "sha2" => run!(&Sha2),
        _ => run!(&Shake),
    };
    println!(
        "Rust {:<5} {:<10} 128s keygen {:7.2} ms  sign {:8.2} ms  stepped redundant {:8.2} ms  verify {:6.3} ms",
        if cfg!(feature = "small") {
            "small"
        } else {
            "fast"
        },
        b.name(),
        ms(k, iters),
        ms(s, iters),
        ms(r, iters),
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
