//! Round trips, tampering, invalid parameters and argument checks.

mod common;
use trezor_slh::{
    Backend, Error, MAX_D, MsgMode, PARAMS_128S, PARAMS_ALL, PARAMS_SHRINCS, Params, Sha2, Shake,
    WotsParams,
};

/// The leanSPHINCS sets (as the crate's, whatever the features).
fn eip_sets() -> [Params; 2] {
    let mut h = [0; MAX_D];
    let mut l = [0; MAX_D];
    h[..3].copy_from_slice(&[5, 5, 20]);
    l[..3].copy_from_slice(&[5, 5, 10]);
    let w = |len, w, bulk| WotsParams {
        len,
        w,
        bulk,
        start: 0,
        stride: 0,
    };
    let e8141 = Params {
        name: "leansphincs160",
        n: 20,
        d: 3,
        height: h,
        live: l,
        wots: w(40, 16, true),
        wotsc_sum: 375,
        wotsc_zero: 0,
        k: 17,
        a: 10,
        sk_len: 32,
        msg_mode: MsgMode::LeanSphincs160,
    };
    h[..3].copy_from_slice(&[8, 8, 10]);
    let e8504 = Params {
        name: "leansphincs128",
        n: 16,
        height: h,
        live: h,
        wots: w(64, 4, false),
        wotsc_sum: 128,
        k: 24,
        msg_mode: MsgMode::LeanSphincs128,
        ..e8141
    };
    // The tests' own sets (hardening.md H24).
    trezor_slh::test_admit(&e8141);
    trezor_slh::test_admit(&e8504);
    [e8141, e8504]
}

/// A small pruned WOTS+C set with bulk secrets (as rust_xcheck.c's).
fn tiny() -> Params {
    // The test's own set (hardening.md H24).
    let p = tiny_set();
    trezor_slh::test_admit(&p);
    p
}

fn tiny_set() -> Params {
    let mut height = [0; MAX_D];
    let mut live = [0; MAX_D];
    height[..3].copy_from_slice(&[3, 4, 5]);
    live[..3].copy_from_slice(&[3, 3, 3]);
    Params {
        name: "tiny",
        n: 16,
        d: 3,
        height,
        live,
        wots: WotsParams {
            len: 32,
            w: 16,
            bulk: true,
            start: 0,
            stride: 0,
        },
        wotsc_sum: 240,
        wotsc_zero: 0,
        k: 5,
        a: 4,
        sk_len: 0,
        msg_mode: MsgMode::Default,
    }
}

fn seed(p: &Params) -> Vec<u8> {
    (0..2 * p.sk_bytes() + p.n as usize)
        .map(|i| (i * 7 + 1) as u8)
        .collect()
}

fn backends() -> [&'static dyn Backend; 2] {
    [&Sha2, &Shake]
}

#[test]
fn table_sizes() {
    // The C's sizes (slh_config.h, slh_params.c).
    assert_eq!(trezor_slh::sig_bytes(&PARAMS_128S), 7856);
    assert_eq!(trezor_slh::sig_bytes(&PARAMS_SHRINCS), 5776);
    if !common::FULL_LIMITS {
        return; // the other sets are beyond a firmware profile's limits
    }
    let [e8141, e8504] = eip_sets();
    assert_eq!(trezor_slh::sig_bytes(&e8141), 6772);
    assert_eq!(trezor_slh::sig_bytes(&e8504), 7740);
    #[cfg(feature = "leansphincs160")]
    assert_eq!(e8141, trezor_slh::PARAMS_LEANSPHINCS160);
    #[cfg(feature = "leansphincs128")]
    assert_eq!(e8504, trezor_slh::PARAMS_LEANSPHINCS128);
    #[cfg(feature = "p128-24")]
    assert_eq!(trezor_slh::sig_bytes(&trezor_slh::PARAMS_128_24), 3856);
    #[cfg(feature = "p128f")]
    {
        // FIPS 205, Table 2: 17,088-byte signatures; 2^3 top leaves.
        let p = &trezor_slh::PARAMS_128F;
        assert_eq!(trezor_slh::sig_bytes(p), 17088);
        assert_eq!(trezor_slh::top_cache_bytes(p), 8 * 16);
        assert_eq!(trezor_slh::MAX_SIG_BYTES, 17088);
        assert!(PARAMS_ALL.iter().any(|q| q.name == "128f"));
    }
    assert_eq!(trezor_slh::top_cache_bytes(&PARAMS_128S), 512 * 16);
    assert!(
        PARAMS_ALL
            .iter()
            .all(|p| p.sig_bytes() <= trezor_slh::MAX_SIG_BYTES)
    );
    #[cfg(feature = "bonsai")]
    {
        assert_eq!(trezor_slh::sig_bytes(&trezor_slh::PARAMS_BONSAI), 7812);
        assert_eq!(
            trezor_slh::sig_bytes(&trezor_slh::PARAMS_BONSAI_CUSTODY),
            7812
        );
    }
}

fn tamper(p: &Params, b: &dyn Backend, cache: bool) {
    let n = p.n as usize;
    let mut tc = vec![0u8; p.top_cache_bytes()];
    let key = trezor_slh::keygen(p, b, &seed(p), Some(&mut tc)).unwrap();
    let (pks, pkr) = (&key.pk_seed[..n], &key.pk_root[..n]);
    let msg = b"tamper test message";
    let mut sig = vec![0u8; p.sig_bytes()];
    let rnd = [0x5au8; 32];
    let len = common::sign1(
        p,
        b,
        &mut common::Mock::new(),
        &key,
        msg,
        Some(&rnd[..n]),
        cache.then_some(&tc[..]),
        &mut sig,
    )
    .unwrap();
    assert_eq!(len, sig.len());
    assert!(trezor_slh::verify(p, b, pks, pkr, msg, &sig));
    // Every part of the signature: R, FORS, each layer, the last byte.
    let mut at = vec![0, n - 1, n, n + 7 * n + 3];
    let fors = p.k as usize * (p.a as usize + 1) * n;
    let mut off = n + fors;
    for j in 0..p.d as usize {
        at.extend([off, off + 2, off + 5 * n + 1]);
        off += (if p.wotsc_sum != 0 { 4 } else { 0 }) + p.wots.len as usize * n;
        at.push(off + (p.height[j] as usize - 1) * n);
        off += p.height[j] as usize * n;
    }
    at.push(len - 1);
    for &i in &at {
        for bit in [0, 7] {
            let mut s = sig.clone();
            s[i] ^= 1 << bit;
            assert!(
                !trezor_slh::verify(p, b, pks, pkr, msg, &s),
                "{} byte {i}",
                p.name
            );
        }
    }
    let mut m = msg.to_vec();
    m[3] ^= 0x10;
    assert!(!trezor_slh::verify(p, b, pks, pkr, &m, &sig));
    assert!(!trezor_slh::verify(
        p,
        b,
        pks,
        pkr,
        &msg[..msg.len() - 1],
        &sig
    ));
    let mut k = pks.to_vec();
    k[0] ^= 1;
    assert!(!trezor_slh::verify(p, b, &k, pkr, msg, &sig));
    let mut r = pkr.to_vec();
    r[n - 1] ^= 0x80;
    assert!(!trezor_slh::verify(p, b, pks, &r, msg, &sig));
    assert!(!trezor_slh::verify(p, b, pks, pkr, msg, &sig[..len - 1]));
    assert!(!trezor_slh::verify(p, b, &pks[..n - 1], pkr, msg, &sig));
}

#[test]
fn tamper_128s() {
    for b in backends() {
        tamper(&PARAMS_128S, b, true);
    }
}

#[cfg(feature = "p128f")]
#[test]
fn tamper_128f() {
    for b in backends() {
        tamper(&trezor_slh::PARAMS_128F, b, true);
        tamper(&trezor_slh::PARAMS_128F, b, false);
    }
}

#[test]
fn tamper_wotsc_pruned_bulk() {
    for b in backends() {
        tamper(&tiny(), b, false);
        tamper(&tiny(), b, true);
    }
}

#[test]
fn deterministic_and_randomized() {
    let p = tiny();
    let key = trezor_slh::keygen(&p, &Shake, &seed(&p), None).unwrap();
    let mut s1 = vec![0u8; p.sig_bytes()];
    let mut s2 = s1.clone();
    common::sign1(
        &p,
        &Shake,
        &mut common::Mock::new(),
        &key,
        b"m",
        None,
        None,
        &mut s1,
    )
    .unwrap();
    // Deterministic: opt_rand = PK.seed.
    common::sign1(
        &p,
        &Shake,
        &mut common::Mock::new(),
        &key,
        b"m",
        Some(&key.pk_seed[..16]),
        None,
        &mut s2,
    )
    .unwrap();
    assert_eq!(s1, s2);
    common::sign1(
        &p,
        &Shake,
        &mut common::Mock::new(),
        &key,
        b"m",
        Some(&[1; 16]),
        None,
        &mut s2,
    )
    .unwrap();
    assert_ne!(s1[..16], s2[..16]);
}

#[test]
fn invalid_params_refused() {
    let base = tiny();
    let bad = [
        Params { n: 15, ..base },
        Params { n: 33, ..base },
        Params { d: 0, ..base },
        // One more than the build's limits (7 and 24; 22 and 33 with
        // `p128f`).
        Params {
            d: (MAX_D + 1) as u8,
            ..base
        },
        Params { k: 0, ..base },
        Params {
            k: (trezor_slh::MAX_K + 1) as u8,
            ..base
        },
        Params { a: 0, ..base },
        Params { a: 25, ..base },
        Params {
            wotsc_sum: 481,
            ..base
        },
        Params {
            wotsc_zero: 1,
            ..base
        },
        Params { sk_len: 8, ..base },
        Params {
            wots: WotsParams { w: 2, ..base.wots },
            ..base
        },
        Params {
            wots: WotsParams {
                len: 69,
                ..base.wots
            },
            ..base
        },
        Params {
            msg_mode: MsgMode::Zip274,
            ..base
        },
        Params {
            wotsc_sum: 0,
            ..base
        },
    ];
    let mut sig = vec![0u8; 8192];
    let key = trezor_slh::keygen(&base, &Sha2, &seed(&base), None).unwrap();
    for p in &bad {
        assert!(!p.is_valid(), "{p:?}");
        assert_eq!(p.sig_bytes(), 0);
        assert_eq!(p.top_cache_bytes(), 0);
        for b in backends() {
            let s = [0u8; 2 * 33 + 33];
            assert_eq!(
                trezor_slh::keygen(p, b, &s[..2 * p.sk_bytes() + p.n as usize], None).err(),
                Some(Error::InvalidParams)
            );
            assert_eq!(
                common::sign1(
                    p,
                    b,
                    &mut common::Mock::new(),
                    &key,
                    b"x",
                    None,
                    None,
                    &mut sig
                ),
                Err(Error::InvalidParams)
            );
            assert!(!trezor_slh::verify(
                p,
                b,
                &[0; 16],
                &[0; 16],
                b"x",
                &sig[..100]
            ));
        }
    }
}

#[test]
fn scheme_modes_need_their_backends() {
    if !common::FULL_LIMITS {
        return; // these sets are beyond a firmware profile's limits
    }
    // Valid sets whose message modes need their schemes' own backends.
    for p in &eip_sets() {
        assert!(p.is_valid());
        for b in backends() {
            assert!(!p.backend_fits(b));
            let r = trezor_slh::keygen(p, b, &seed(p), None);
            assert_eq!(r.err(), Some(Error::BackendMismatch), "{}", p.name);
        }
    }
    // A longer SK.seed needs a backend whose PRF takes it.
    let p = Params {
        sk_len: 32,
        ..tiny()
    };
    trezor_slh::test_admit(&p); // the test's own set (hardening.md H24)
    assert_eq!(
        trezor_slh::keygen(&p, &Sha2, &seed(&p), None).err(),
        Some(Error::BackendMismatch)
    );
    assert!(trezor_slh::keygen(&p, &Shake, &seed(&p), None).is_ok());
}

#[test]
fn argument_checks() {
    let p = tiny();
    let b = &Sha2;
    let s = seed(&p);
    assert_eq!(
        trezor_slh::keygen(&p, b, &s[1..], None).err(),
        Some(Error::BadLength)
    );
    let mut small = vec![0u8; p.top_cache_bytes() - 1];
    assert_eq!(
        trezor_slh::keygen(&p, b, &s, Some(&mut small)).err(),
        Some(Error::BufferTooSmall)
    );
    let mut tc = vec![0u8; p.top_cache_bytes()];
    let key = trezor_slh::keygen(&p, b, &s, Some(&mut tc)).unwrap();
    let mut sig = vec![0u8; p.sig_bytes()];
    let short = p.sig_bytes() - 1;
    assert_eq!(
        common::sign1(
            &p,
            b,
            &mut common::Mock::new(),
            &key,
            b"m",
            None,
            None,
            &mut sig[..short]
        ),
        Err(Error::BufferTooSmall)
    );
    assert_eq!(
        common::sign1(
            &p,
            b,
            &mut common::Mock::new(),
            &key,
            b"m",
            None,
            Some(&tc[1..]),
            &mut sig
        ),
        Err(Error::BufferTooSmall)
    );
    assert_eq!(
        common::sign1(
            &p,
            b,
            &mut common::Mock::new(),
            &key,
            b"m",
            Some(&[0; 15]),
            None,
            &mut sig
        ),
        Err(Error::BadLength)
    );
    // A wrong top cache never releases a signature.
    tc[5] ^= 1;
    sig.fill(0xee);
    assert_eq!(
        common::sign1(
            &p,
            b,
            &mut common::Mock::new(),
            &key,
            b"m",
            None,
            Some(&tc),
            &mut sig
        ),
        Err(Error::RootMismatch)
    );
    assert!(sig.iter().all(|&x| x == 0));
    // A larger buffer: the length returned, the rest untouched.
    let mut big = vec![0xabu8; p.sig_bytes() + 10];
    let len = common::sign1(
        &p,
        b,
        &mut common::Mock::new(),
        &key,
        b"m",
        None,
        None,
        &mut big,
    )
    .unwrap();
    assert_eq!(len, p.sig_bytes());
    assert!(big[len..].iter().all(|&x| x == 0xab));
    assert!(trezor_slh::verify(
        &p,
        b,
        &key.pk_seed[..16],
        &key.pk_root[..16],
        b"m",
        &big[..len]
    ));
}

#[test]
fn key_from_bytes() {
    let p = PARAMS_128S;
    let key = trezor_slh::keygen(&p, &Sha2, &seed(&p), None).unwrap();
    let mut sk = Vec::new();
    for part in [
        &key.sk_seed[..16],
        &key.sk_prf[..16],
        &key.pk_seed[..16],
        &key.pk_root[..16],
    ] {
        sk.extend_from_slice(part);
    }
    let k2 = trezor_slh::Key::from_bytes(&p, &Sha2, &sk).unwrap();
    assert_eq!(k2.pk_root, key.pk_root);
    assert_eq!(k2.sk_prf, key.sk_prf);
    assert_eq!(
        trezor_slh::Key::from_bytes(&p, &Sha2, &sk[1..]).err(),
        Some(Error::BadLength)
    );
}

/// The software SHA-2 backend's WOTS key takes the chain order
/// (`shuffle-chains`): the same key in a valid order, another with a
/// stride that shares a factor with len (it repeats chains and leaves
/// others out). The fast build's slot ran the chains in index order
/// whatever the order said, so the shuffle did nothing there.
#[test]
fn sha2_wots_takes_the_order() {
    let pk: Vec<u8> = (0..16).collect();
    let sk: Vec<u8> = (0x80..0x90).collect();
    let hc = trezor_slh::hash::HashCtx::new(&Sha2, &pk, &sk);
    let mut w = WotsParams {
        len: 35,
        w: 16,
        bulk: false,
        start: 0,
        stride: 0,
    };
    let (mut plain, mut x) = ([0u8; 16], [0u8; 16]);
    assert!(Sha2.wots_leaf(&hc, &mut plain, &w, 3, 0x0001_0203_0405, 9));
    (w.start, w.stride) = (11, 4);
    assert!(Sha2.wots_leaf(&hc, &mut x, &w, 3, 0x0001_0203_0405, 9));
    assert_eq!(x, plain, "a valid order: the same key");
    (w.start, w.stride) = (1, 5);
    assert!(Sha2.wots_leaf(&hc, &mut x, &w, 3, 0x0001_0203_0405, 9));
    assert_ne!(x, plain, "the order was not taken");
}
