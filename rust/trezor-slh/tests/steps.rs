//! Signing in steps: every mode releases the one-call signature (and so
//! the C's, tests/xcheck.rs), progress grows to its total, stepped keygen
//! is keygen, sessions refuse what they must; the shuffled layer orders.

mod common;
use common::{Mock, sign1, stepped};
use trezor_slh::{
    Backend, Error, KeygenSession, MAX_D, MsgMode, PARAMS_128S, PARAMS_SHRINCS, Params, Sha2,
    Shake, SignMode, SignSession, Step, Steps, WotsParams, config,
};

/// A small pruned WOTS+C set with bulk secrets.
fn tiny(bulk: bool) -> Params {
    // The test's own set (hardening.md H24).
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
        let m = if config::REDUNDANT_PER_STEP { 1 } else { 2 };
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
    for m in [SignMode::Redundant, SignMode::Verified, SignMode::Fast] {
        sig.fill(0x55);
        let r = trezor_slh::sign_checked(p, b, &mut *plat, m, &key, msg, opt, tc, &mut sig);
        let refused = (m == SignMode::Redundant && !config::HAVE_REDUNDANT)
            || (m == SignMode::Verified && !config::HAVE_VERIFY);
        if refused {
            assert_eq!(r, Err(Error::Unsupported));
        } else if config::REQUIRE_REDUNDANT && m != SignMode::Redundant {
            assert_eq!(r, Err(Error::NotRedundant));
        } else {
            assert_eq!(r, Ok(len), "{} {m:?}", p.name);
            assert!(sig == good, "{} {m:?}", p.name);
        }
    }
    assert_eq!(plat.state.fault_count(), 0);
}

#[test]
fn modes_128s() {
    for b in [&Sha2 as &dyn Backend, &Shake] {
        modes(&PARAMS_128S, b, true);
    }
    modes(&PARAMS_128S, &Sha2, false);
}

#[cfg(feature = "p128f")]
#[test]
fn modes_128f() {
    for b in [&Sha2 as &dyn Backend, &Shake] {
        modes(&trezor_slh::PARAMS_128F, b, true);
    }
    modes(&trezor_slh::PARAMS_128F, &Sha2, false);
}

/// Starknet L1's BLAKE2s (`blake2s`): SLH-BLAKE2s-128s and, with `p128f`,
/// SLH-BLAKE2s-128f, with and without the top cache.
#[cfg(slh_hash_blake2s)]
#[test]
fn modes_blake2s() {
    for cache in [true, false] {
        modes(&PARAMS_128S, &trezor_slh::SlhBlake2s, cache);
        #[cfg(feature = "p128f")]
        modes(&trezor_slh::PARAMS_128F, &trezor_slh::SlhBlake2s, cache);
    }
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
        // SLH-DSA-*-128f: a top tree of 2^3 leaves, a step each.
        #[cfg(feature = "p128f")]
        (&trezor_slh::PARAMS_128F, &Sha2),
        #[cfg(slh_hash_blake2s)]
        (&PARAMS_128S, &trezor_slh::SlhBlake2s),
        #[cfg(all(slh_hash_blake2s, feature = "p128f"))]
        (&trezor_slh::PARAMS_128F, &trezor_slh::SlhBlake2s),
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
    // redundant signing is built, as the C checks in that order).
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
    s.abort(&mut *plat, &mut sig);
    assert!(!s.is_active());
    assert_eq!(s.progress(), (0, 0));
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
    if !config::COUNT_REFUSALS {
        assert_eq!(plat.state.fault_count(), 0);
    }
}

/// The whole-signature redundant mode without unit checks writes only to
/// the signer's own buffer: a step with another one is refused.
#[test]
fn secure_output_buffer() {
    if !config::HAVE_REDUNDANT || config::REDUNDANT_PER_STEP || config::WHOLE_UNIT_CHECK {
        return;
    }
    let p = &tiny(false);
    let key = trezor_slh::keygen(p, &Sha2, &seed(p), None).unwrap();
    let mut sig = vec![0u8; p.sig_bytes()];
    let mut other = sig.clone();
    let mut plat = Mock::new();
    let mut s = SignSession::new(p, &Sha2 as &dyn Backend);
    s.begin(
        &mut *plat,
        &key,
        b"m",
        None,
        None,
        &mut sig,
        Steps::REDUNDANT,
    )
    .unwrap();
    assert_eq!(s.step(&mut *plat, b"m", &mut sig), Ok(Step::More));
    assert_eq!(s.step(&mut *plat, b"m", &mut other), Err(Error::Fault));
    assert!(other.iter().all(|&x| x == 0));
    assert!(!s.is_active());
    assert_eq!(s.finish(&mut *plat, &mut sig), 0);
}

/// The layer trees as signing builds them: the first tree's leaves a fresh
/// permutation, not in index order, another for the next signature; each
/// leaf's chains in a cyclic order with a stride coprime to len.
#[test]
fn layer_orders() {
    if !config::SHUFFLE_LEAVES && !config::SHUFFLE_CHAINS {
        return;
    }
    let p = &PARAMS_128S;
    let key = trezor_slh::keygen(p, &Sha2, &seed(p), None).unwrap();
    let mut sig = vec![0u8; p.sig_bytes()];
    let leaves = 1usize << p.live[0];
    let len = u32::from(p.wots.len);
    let mut plat = Mock::new();
    let mut first = [vec![], vec![]];
    for run in &mut first {
        plat.state.hooks.leaf_n = 0;
        sign1(
            p,
            &Sha2,
            &mut plat,
            &key,
            b"layer order",
            None,
            None,
            &mut sig,
        )
        .unwrap();
        assert!(plat.state.hooks.leaf_n >= leaves);
        let mut seen = vec![false; leaves];
        let (mut in_place, mut plain_chains) = (0, 0);
        for i in 0..leaves {
            let e = plat.state.hooks.leaf_log[i];
            let (idx, start, stride) = ((e & 0xffff) as usize, (e >> 16) & 0xff, e >> 24);
            assert!(idx < leaves && !seen[idx]);
            seen[idx] = true;
            run.push(idx);
            in_place += usize::from(idx == i);
            if config::SHUFFLE_CHAINS {
                let (mut a, mut b) = (stride, len);
                while b != 0 {
                    (a, b) = (b, a % b);
                }
                assert!(start < len && (1..len).contains(&stride) && a == 1);
                plain_chains += usize::from(start == 0 && stride == 1);
            }
        }
        if config::SHUFFLE_LEAVES {
            assert!(in_place < leaves / 8);
        }
        if config::SHUFFLE_CHAINS {
            assert!(plain_chains < leaves / 8);
        }
    }
    if config::SHUFFLE_LEAVES {
        assert_ne!(first[0], first[1]);
    }
}

/// The memory check (hardening.md, H5): each operation of a session is a window
/// whose errors the session keeps. An error in a middle step's window
/// refuses the signature and counts, even with a one-shot signature (whose
/// windows clear the flags) run between the steps; flags raised between
/// the operations are not the signer's and change nothing; no window is
/// left open.
#[test]
fn memory_windows() {
    if !config::MEMORY_CHECK || !config::HAVE_REDUNDANT || config::REDUNDANT_PER_STEP {
        return;
    }
    let p = &tiny(false);
    let b: &dyn Backend = &Sha2;
    let key = trezor_slh::keygen(p, b, &seed(p), None).unwrap();
    let msg = b"m";
    let run = |at: Option<u32>, between: bool, one_shot: bool| -> (usize, u32, bool) {
        let mut plat = Mock::new();
        let mut sig = vec![0u8; p.sig_bytes()];
        let mut other = vec![0u8; p.sig_bytes()];
        let mut s = SignSession::new(p, b);
        plat.ecc_in = at;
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
        let mut k = 0;
        loop {
            if between && k == 2 {
                plat.ecc = 2; // outside every window
            }
            if one_shot && k == 3 {
                let (w, at) = (plat.windows, plat.ecc_in.take());
                let _ = trezor_slh::sign_checked(
                    p,
                    b,
                    &mut *plat,
                    SignMode::Redundant,
                    &key,
                    msg,
                    None,
                    None,
                    &mut other,
                );
                plat.windows = w;
                plat.ecc_in = at;
            }
            let r = s.step(&mut *plat, msg, &mut sig);
            k += 1;
            if r != Ok(Step::More) {
                break;
            }
        }
        let len = s.finish(&mut *plat, &mut sig);
        (len, plat.state.fault_count(), plat.ecc_open)
    };
    assert_eq!(run(None, false, false), (p.sig_bytes(), 0, false));
    // Window 5: a step of the first pass (the begin is window 0).
    assert_eq!(run(Some(5), false, false), (0, 1, false));
    assert_eq!(run(Some(2), false, true), (0, 1, false));
    assert_eq!(run(None, true, false), (p.sig_bytes(), 0, false));
}

/// hardening.md H27 (test_slh_sign.c's memory_window_test): an error in a
/// step's window, then an abort before the final check, is counted once (it
/// was dropped with the session).
#[test]
fn memory_error_then_abort() {
    if !config::MEMORY_CHECK || !config::HAVE_REDUNDANT || config::REDUNDANT_PER_STEP {
        return;
    }
    let p = &tiny(false);
    let b: &dyn Backend = &Sha2;
    let key = trezor_slh::keygen(p, b, &seed(p), None).unwrap();
    let msg = b"m";
    let mut plat = Mock::new();
    let mut sig = vec![0u8; p.sig_bytes()];
    let mut s = SignSession::new(p, b);
    plat.ecc_in = Some(2);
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
    for _ in 0..3 {
        let _ = s.step(&mut *plat, msg, &mut sig);
    }
    plat.ecc_in = None;
    assert_eq!(plat.state.fault_count(), 0, "counted before the abort");
    s.abort(&mut *plat, &mut sig);
    assert_eq!(
        plat.state.fault_count(),
        1,
        "an abort dropped the memory error"
    );
}

/// hardening.md H27: a memory error that rises in the last step's window
/// after the final check (the release runs there; the window closes later)
/// makes finish refuse and count it, instead of releasing.
#[test]
fn memory_error_after_final_check() {
    if !config::MEMORY_CHECK || !config::HAVE_REDUNDANT || config::REDUNDANT_PER_STEP {
        return;
    }
    let p = &tiny(false);
    let b: &dyn Backend = &Sha2;
    let key = trezor_slh::keygen(p, b, &seed(p), None).unwrap();
    let msg = b"m";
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
    // The flags rise only as the last step's window closes, after the
    // final check (which runs in that step).
    let steps = s.steps();
    for k in 0..steps {
        plat.ecc_end = (k + 1 == steps).then_some(plat.windows);
        let r = s.step(&mut *plat, msg, &mut sig);
        assert!(r.is_ok(), "step {k}: {r:?}");
    }
    plat.ecc_end = None;
    let len = s.finish(&mut *plat, &mut sig);
    assert_eq!(
        len, 0,
        "released despite a memory error after the final check"
    );
    assert_eq!(plat.state.fault_count(), 1, "not counted once");
}
