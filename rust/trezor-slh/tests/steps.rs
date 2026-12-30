//! Signing in steps: every mode releases the one-call signature (and so
//! the recorded known answers', tests/xcheck.rs), progress grows to its
//! total, stepped keygen is keygen, sessions refuse what they must; the
//! memory check's windows.

mod common;
use common::{Mock, sign1, stepped};
use trezor_slh::{
    Backend, Error, KeygenSession, MAX_D, MsgMode, PARAMS_128S, PARAMS_SHRINCS, Params, Sha2,
    Shake, SignMode, SignSession, Step, Steps, WotsParams, config,
};

/// A small pruned WOTS+C set with bulk secrets.
fn tiny(bulk: bool) -> Params {
    // The test's own set, admitted.
    let p = tiny_set(bulk);
    trezor_slh::test_admit(&p);
    p
}

fn tiny_set(bulk: bool) -> Params {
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
            bulk,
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
        .map(|i| (i * 13 + 5) as u8)
        .collect()
}

/// Every mode of one set and backend gives the plain signature.
fn modes(p: &Params, b: &dyn Backend, with_cache: bool) {
    let n = p.n as usize;
    let mut tc = vec![0u8; p.top_cache_bytes()];
    let key = trezor_slh::keygen(p, b, &seed(p), Some(&mut tc)).unwrap();
    let msg = b"SPHINCS-family benchmark message";
    let opt = [7u8; 32];
    let opt = Some(&opt[..n]);
    let tc = with_cache.then_some(&tc[..]);
    let len = p.sig_bytes();
    let mut good = vec![0u8; len];
    let mut plat = Mock::new();
    assert_eq!(
        sign1(p, b, &mut plat, &key, msg, opt, tc, &mut good),
        Ok(len)
    );
    assert!(trezor_slh::verify(
        p,
        b,
        &key.pk_seed[..n],
        &key.pk_root[..n],
        msg,
        &good
    ));
    let (k, d) = (u32::from(p.k), u32::from(p.d));
    let mut sig = vec![0u8; len];
    let mut cases = vec![(Steps::FORS_TREES, k + d), (Steps::FORS_ONCE, 1 + d)];
    if config::HAVE_REDUNDANT {
        let m = 2;
        cases.push((Steps::FORS_TREES | Steps::REDUNDANT, m * (k + d)));
        cases.push((Steps::FORS_ONCE | Steps::REDUNDANT, m * (1 + d)));
    }
    for (mode, want) in cases {
        sig.fill(0xaa);
        let r = stepped(
            p,
            b,
            &mut plat,
            &key,
            msg,
            opt,
            tc,
            &mut sig,
            mode,
            |_, _, _| {},
        );
        if config::REQUIRE_REDUNDANT && mode.0 & Steps::REDUNDANT.0 == 0 {
            assert_eq!(r.last, Err(Error::NotRedundant));
            continue;
        }
        assert_eq!(r.last, Ok(Step::Done), "{} {} {mode:?}", p.name, b.name());
        assert_eq!(r.steps, want, "{} {mode:?}", p.name);
        assert!(r.progress_ok, "progress {} {mode:?}", p.name);
        assert_eq!(r.len, len);
        assert!(
            sig == good,
            "{} {} {mode:?}: not the plain signature",
            p.name,
            b.name()
        );
    }
    for m in [SignMode::Redundant, SignMode::Fast] {
        sig.fill(0x55);
        let r = trezor_slh::sign_checked(p, b, &mut *plat, m, &key, msg, opt, tc, &mut sig);
        if m == SignMode::Redundant && !config::HAVE_REDUNDANT {
            assert_eq!(r, Err(Error::Unsupported));
        } else if config::REQUIRE_REDUNDANT && m != SignMode::Redundant {
            assert_eq!(r, Err(Error::NotRedundant));
        } else {
            assert_eq!(r, Ok(len), "{} {m:?}", p.name);
            assert!(sig == good, "{} {m:?}", p.name);
        }
    }
}

#[test]
fn modes_128s() {
    for b in [&Sha2 as &dyn Backend, &Shake] {
        modes(&PARAMS_128S, b, true);
    }
    modes(&PARAMS_128S, &Sha2, false);
}

#[test]
fn modes_shrincs() {
    modes(&PARAMS_SHRINCS, &Sha2, true);
}

#[test]
fn modes_wotsc_pruned_bulk() {
    for b in [&Sha2 as &dyn Backend, &Shake] {
        for bulk in [false, true] {
            modes(&tiny(bulk), b, false);
            modes(&tiny(bulk), b, true);
        }
    }
}

#[test]
fn keygen_in_steps() {
    for (p, b) in [
        (&PARAMS_128S, &Sha2 as &dyn Backend),
        (&PARAMS_128S, &Shake),
        (&tiny(true), &Shake),
        (&tiny(false), &Sha2),
    ] {
        let s = seed(p);
        let mut tc = vec![0u8; p.top_cache_bytes()];
        let key = trezor_slh::keygen(p, b, &s, Some(&mut tc)).unwrap();
        let mut tc2 = vec![0u8; p.top_cache_bytes()];
        let mut ks = KeygenSession::new(p, b);
        ks.begin(&s).unwrap();
        let (mut steps, mut prev) = (0, 0);
        loop {
            let r = ks.step(&mut tc2).unwrap();
            steps += 1;
            let (done, total) = ks.progress();
            assert!(done > prev && done <= total);
            prev = done;
            if r == Step::Done {
                assert_eq!(done, total);
                break;
            }
        }
        let leaves = 1u32 << p.live[p.d as usize - 1];
        assert_eq!(steps, leaves.min(config::KEYGEN_STEPS));
        let k2 = ks.finish().unwrap();
        assert_eq!(k2.pk_root, key.pk_root, "{}", p.name);
        assert_eq!(k2.pk_seed, key.pk_seed);
        assert_eq!(k2.sk_seed, key.sk_seed);
        assert_eq!(tc, tc2);
        // Finished: the session refuses.
        assert_eq!(ks.step(&mut tc2), Err(Error::Inactive));
        assert!(ks.finish().is_err());
    }
    // Unfinished: no key.
    let p = &PARAMS_128S;
    let mut ks = KeygenSession::new(p, &Sha2);
    ks.begin(&seed(p)).unwrap();
    let mut tc = vec![0u8; p.top_cache_bytes()];
    assert_eq!(ks.step(&mut tc), Ok(Step::More));
    assert!(ks.finish().is_err());
    // A cache too small is refused.
    ks.begin(&seed(p)).unwrap();
    assert!(ks.step(&mut tc[1..]).is_err());
}

#[test]
fn session_refusals() {
    let p = &PARAMS_128S;
    let b: &dyn Backend = &Sha2;
    let key = trezor_slh::keygen(p, b, &seed(p), None).unwrap();
    let msg = b"m";
    let mut sig = vec![0u8; p.sig_bytes()];
    let mut plat = Mock::new();
    let mut s = SignSession::new(p, b);
    // An unknown mode is refused (first as not redundant where only
    // redundant signing is allowed).
    let want = if config::REQUIRE_REDUNDANT {
        Error::NotRedundant
    } else {
        Error::Unsupported
    };
    assert_eq!(
        s.begin(&mut *plat, &key, msg, None, None, &mut sig, Steps(4)),
        Err(want)
    );
    assert!(!s.is_active());
    // An aborted session refuses to continue.
    let mode = if config::REQUIRE_REDUNDANT {
        Steps::REDUNDANT
    } else {
        Steps::FORS_TREES
    };
    s.begin(&mut *plat, &key, msg, None, None, &mut sig, mode)
        .unwrap();
    assert_eq!(s.step(&mut *plat, msg, &mut sig), Ok(Step::More));
    let partial = sig.clone();
    s.abort(&mut *plat);
    assert!(!s.is_active());
    assert_eq!(s.progress(), (0, 0));
    // An abort leaves the caller's buffer; a finish without a session too.
    assert_eq!(s.finish(&mut *plat, &mut sig), 0);
    assert!(sig == partial);
    // A finish before the last step ends the session and zeroes the buffer.
    s.begin(&mut *plat, &key, msg, None, None, &mut sig, mode)
        .unwrap();
    assert_eq!(s.step(&mut *plat, msg, &mut sig), Ok(Step::More));
    assert_eq!(s.finish(&mut *plat, &mut sig), 0);
    assert!(!s.is_active() && sig.iter().all(|&x| x == 0));
    assert_eq!(s.step(&mut *plat, msg, &mut sig), Err(Error::Inactive));
    assert_eq!(s.finish(&mut *plat, &mut sig), 0);
    // A buffer too small at a step: refused, the session ended.
    s.begin(&mut *plat, &key, msg, None, None, &mut sig, mode)
        .unwrap();
    let short = p.sig_bytes() - 1;
    assert_eq!(
        s.step(&mut *plat, msg, &mut sig[..short]),
        Err(Error::BufferTooSmall)
    );
    assert!(!s.is_active());
    // A set the key was not made for is refused: the key is bound to its
    // set at key generation.
    let other = tiny(false);
    let mut s = SignSession::new(&other, b);
    let mut sig = vec![0u8; other.sig_bytes().max(p.sig_bytes())];
    assert_eq!(
        s.begin(&mut *plat, &key, msg, None, None, &mut sig, mode),
        Err(Error::Fault)
    );
    assert!(!s.is_active());
    // A set the build does not admit is refused too.
    let mut unknown = tiny_set(false);
    unknown.k = 6;
    let mut s = SignSession::new(&unknown, b);
    assert_eq!(
        s.begin(&mut *plat, &key, msg, None, None, &mut sig, mode),
        Err(Error::Fault)
    );
}

/// The memory check: each operation of a session (begin, every step) is a
/// window of the platform's memory-error flags. An error in any window
/// refuses the signature there: the buffer zeroed, the session ended, no
/// window left open. Flags raised between the operations are not the
/// signer's and change nothing. So is a one-call signature refused.
#[test]
fn memory_windows() {
    if !config::MEMORY_CHECK {
        return;
    }
    let p = &tiny(false);
    let b: &dyn Backend = &Sha2;
    let key = trezor_slh::keygen(p, b, &seed(p), None).unwrap();
    let msg = b"m";
    let modes: &[Steps] = match (config::HAVE_REDUNDANT, config::REQUIRE_REDUNDANT) {
        (true, true) => &[Steps::REDUNDANT],
        (true, false) => &[Steps::REDUNDANT, Steps::FORS_TREES],
        _ => &[Steps::FORS_TREES],
    };
    for &mode in modes {
        // The windows of a good signature: begin's and one per step.
        let mut plat = Mock::new();
        let mut good = vec![0u8; p.sig_bytes()];
        let r = stepped(
            p,
            b,
            &mut plat,
            &key,
            msg,
            None,
            None,
            &mut good,
            mode,
            |_, _, _| {},
        );
        assert_eq!((r.last, r.len), (Ok(Step::Done), p.sig_bytes()));
        let windows = plat.windows;
        assert_eq!(windows, r.steps + 1);
        assert!(!plat.ecc_open);
        for at in 0..windows {
            // Either flag: an uncorrectable error (2), a corrected one (1).
            for val in [2, 1] {
                let mut plat = Mock::new();
                plat.ecc_in = Some(at);
                plat.ecc_val = Some(val);
                let mut sig = vec![0xaau8; p.sig_bytes()];
                let mut s = SignSession::new(p, b);
                let mut r = s
                    .begin(&mut *plat, &key, msg, None, None, &mut sig, mode)
                    .map(|()| Step::More);
                let mut ops = 1;
                while r == Ok(Step::More) {
                    r = s.step(&mut *plat, msg, &mut sig);
                    ops += 1;
                }
                assert_eq!(r, Err(Error::Fault), "window {at} {mode:?}");
                assert_eq!(ops, at + 1, "refused in another operation");
                assert!(!s.is_active() && !plat.ecc_open);
                if at == 0 {
                    // A refused begin wrote nothing.
                    assert!(sig.iter().all(|&x| x == 0xaa));
                } else {
                    assert!(sig.iter().all(|&x| x == 0), "window {at}: not zeroed");
                }
                assert_eq!(s.finish(&mut *plat, &mut sig), 0);
                assert!(plat.wipes >= 1);
            }
        }
    }
    // Flags raised between the operations (outside every window) are not
    // the signer's.
    if config::HAVE_REDUNDANT {
        let mut plat = Mock::new();
        let mut sig = vec![0u8; p.sig_bytes()];
        let mut s = SignSession::new(p, b);
        s.begin(
            &mut *plat,
            &key,
            msg,
            None,
            None,
            &mut sig,
            Steps::REDUNDANT,
        )
        .unwrap();
        loop {
            plat.ecc = 2;
            if s.step(&mut *plat, msg, &mut sig).unwrap() == Step::Done {
                break;
            }
        }
        assert_eq!(s.finish(&mut *plat, &mut sig), p.sig_bytes());
        // One call: an error in a window of it refuses, the buffer zeroed.
        let mut plat = Mock::new();
        plat.ecc_in = Some(3);
        sig.fill(0xaa);
        assert_eq!(
            trezor_slh::sign_checked(
                p,
                b,
                &mut *plat,
                SignMode::Redundant,
                &key,
                msg,
                None,
                None,
                &mut sig,
            ),
            Err(Error::Fault)
        );
        assert!(sig.iter().all(|&x| x == 0));
    }
}
