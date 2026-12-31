//! The fault tests: no single fault gets a faulty signature out. A wrong
//! hash output anywhere in either pass, in any unit; a fault on the state a
//! step hands to the next and on the control; a unit of pass 2 not
//! computed; R made a constant, or the first acceptable R passed over; the
//! key's seed damaged; a set other than the key's. Each is refused, and the
//! caller's buffer never holds a byte that is not the plain signature's.
//!
//! (The same fault repeated in both passes: tests/repeat.rs. A memory error
//! in any window: tests/steps.rs.)

mod common;
use common::{FAULT_INNER, FAULT_SET, FaultBackend, Mock, stepped};
use trezor_slh::{
    Backend, Error, Key, MAX_D, MsgMode, Params, SessionFault, Sha2, SignMode, SignSession, Step,
    Steps, WotsParams, config,
};

const MSG: &[u8] = b"SPHINCS-family benchmark message\0";

fn seed() -> Vec<u8> {
    (0..48).map(|i| (i * 13 + 5) as u8).collect()
}

/// A small pruned WOTS+C set (None where the build has no such sets).
fn tiny() -> Option<Params> {
    let mut height = [0; MAX_D];
    let mut live = [0; MAX_D];
    height[..3].copy_from_slice(&[3, 4, 5]);
    live[..3].copy_from_slice(&[3, 3, 3]);
    let p = Params {
        name: "tiny",
        n: 16,
        d: 3,
        height,
        live,
        wots: WotsParams {
            len: 32,
            w: 16,
            bulk: false,
        },
        wotsc_sum: 240,
        wotsc_zero: 0,
        k: 5,
        a: 4,
        sk_len: 0,
        msg_mode: MsgMode::Default,
    };
    trezor_slh::test_admit(&p); // the test's own set
    p.is_valid().then_some(p)
}

/// The setup: a key of set `p` on the fault wrapper, and the plain
/// signature.
fn setup(p: &Params, fb: &FaultBackend<'_>) -> (Key, Vec<u8>) {
    let s = seed();
    let key = trezor_slh::keygen(p, fb, &s, None).unwrap();
    let mut good = vec![0u8; p.sig_bytes()];
    fb.arm(u64::MAX);
    let mut plat = Mock::new();
    let mode = if config::HAVE_REDUNDANT {
        SignMode::Redundant
    } else {
        SignMode::Fast
    };
    let r = trezor_slh::sign_checked(
        p,
        fb,
        &mut *plat,
        mode,
        &key,
        MSG,
        Some(&s[..16]),
        None,
        &mut good,
    );
    assert_eq!(r, Ok(good.len()));
    (key, good)
}

/// Whether `sig` holds a byte that is neither zero nor the plain
/// signature's at its place (or any byte past the signature).
fn leaked(sig: &[u8], good: &[u8]) -> bool {
    sig.iter()
        .enumerate()
        .any(|(j, &x)| x != 0 && good.get(j) != Some(&x))
}

/// A stepped redundant signature with a wrong hash output at call `at`
/// (u64::MAX: none). The buffer is checked after every step. Returns the
/// run and the hash calls counted before each step (and after the last).
fn faulted(
    p: &Params,
    fb: &FaultBackend<'_>,
    key: &Key,
    good: &[u8],
    at: u64,
) -> (common::Stepped, Vec<u64>) {
    let s = seed();
    let mut sig = vec![0u8; good.len() + 64];
    let mut plat = Mock::new();
    let mut calls = vec![];
    let mut bad = false;
    fb.arm(at);
    let mode = Steps::FORS_TREES | Steps::REDUNDANT;
    let r = stepped(
        p,
        fb,
        &mut plat,
        key,
        MSG,
        Some(&s[..16]),
        None,
        &mut sig,
        mode,
        |_, _, sig| {
            calls.push(fb.calls.get());
            bad |= leaked(sig, good);
        },
    );
    fb.disarm();
    assert!(!bad, "fault at call {at}: a byte not the plain signature's");
    match r.last {
        // Refused: nothing left.
        Err(_) => {
            assert_eq!(r.len, 0, "fault at call {at}: a length");
            assert!(sig.iter().all(|&x| x == 0), "fault at call {at}: bytes");
        }
        // A fault without effect (a rejected WOTS+C candidate's hash, a
        // call that did not happen): the plain signature.
        Ok(_) => {
            assert_eq!(r.len, good.len());
            assert!(sig[..r.len] == *good, "fault at call {at}: released");
        }
    }
    (r, calls)
}

/// One wrong hash output, in every unit of either pass: refused, and
/// nothing but bytes of the plain signature ever in the caller's buffer.
/// 128s: a fault in the middle of every step (a step is a unit), and
/// through one call. The small WOTS+C set: every 61st hash call of the
/// signature.
#[test]
fn one_fault() {
    if !config::HAVE_REDUNDANT {
        return;
    }
    let fb = FaultBackend::new(FAULT_INNER);
    let p = FAULT_SET;
    let (key, good) = setup(p, &fb);
    let (r, calls) = faulted(p, &fb, &key, &good, u64::MAX);
    let units = u32::from(p.k) + u32::from(p.d);
    assert_eq!((r.last, r.steps), (Ok(Step::Done), 2 * units));
    assert_eq!(calls.len(), 2 * units as usize + 1);
    let s = seed();
    for (i, w) in calls.windows(2).enumerate() {
        assert!(w[1] > w[0], "step {i}: no hash call");
        let at = w[0] + (w[1] - w[0]) / 2;
        let fired = fb.fired.get();
        let (r, _) = faulted(p, &fb, &key, &good, at);
        // Any refusal (a wrong top root is told from a fault).
        assert!(r.last.is_err(), "a fault in step {i}: not refused");
        assert_eq!(fb.fired.get(), fired + 1, "step {i}: no fault injected");
        // The same fault through one call, in a unit of each pass.
        if i % 8 == 3 {
            let mut sig = vec![0xaau8; good.len()];
            let mut plat = Mock::new();
            fb.arm(at);
            let c = trezor_slh::sign_checked(
                p,
                &fb,
                &mut *plat,
                SignMode::Redundant,
                &key,
                MSG,
                Some(&s[..16]),
                None,
                &mut sig,
            );
            fb.disarm();
            assert!(c.is_err(), "a fault in step {i}: one call released");
            assert!(sig.iter().all(|&x| x == 0), "step {i}: one call left bytes");
        }
    }
    let Some(p) = tiny() else {
        return;
    };
    let fb = FaultBackend::new(FAULT_INNER);
    let (key, good) = setup(&p, &fb);
    let (_, calls) = faulted(&p, &fb, &key, &good, u64::MAX);
    let total = *calls.last().unwrap();
    let (mut refused, mut runs) = (0, 0);
    for at in (calls[0]..total).step_by(61) {
        let (r, _) = faulted(&p, &fb, &key, &good, at);
        refused += u32::from(r.last.is_err());
        runs += 1;
    }
    println!("WOTS+C set: {refused} of {runs} faults refused, the rest without effect");
    assert!(refused * 10 >= runs * 9, "{refused} of {runs} refused");
}

/// A unit of pass 2 not computed (hook 1), each unit in turn: refused at
/// that unit, which is not written.
#[test]
fn unit_not_computed() {
    if !config::HAVE_REDUNDANT {
        return;
    }
    let p = FAULT_SET;
    let b: &dyn Backend = &Sha2;
    let s = seed();
    let key = trezor_slh::keygen(p, b, &s, None).unwrap();
    let units = u32::from(p.k) + u32::from(p.d);
    let mode = Steps::FORS_TREES | Steps::REDUNDANT;
    for u in 0..units {
        let mut plat = Mock::new();
        let mut sig = vec![0u8; p.sig_bytes()];
        let mut session = SignSession::new(p, b);
        session
            .begin(&mut *plat, &key, MSG, Some(&s[..16]), None, &mut sig, mode)
            .unwrap();
        for i in 0..units + u {
            assert_eq!(session.step(&mut *plat, MSG, &mut sig), Ok(Step::More));
            assert_eq!(plat.hooks.hits, 0, "step {i}");
        }
        plat.hooks.skip = 1;
        assert_eq!(
            session.step(&mut *plat, MSG, &mut sig),
            Err(Error::Fault),
            "unit {u} of pass 2 not computed"
        );
        assert_eq!(plat.hooks.hits, 1, "unit {u}: the hook did not act");
        assert!(sig.iter().all(|&x| x == 0), "unit {u}: bytes left");
        assert!(!session.is_active());
        assert_eq!(session.finish(&mut *plat, &mut sig), 0);
    }
}

/// A fault on the state a step hands to the next (the digest the positions
/// are read from, the node the next layer signs) and on the control (the
/// step not advanced, a pass's unit count moved back), in either pass:
/// refused, nothing but the plain signature in the buffer or past it.
#[test]
fn state_and_control_faults() {
    if !config::HAVE_REDUNDANT {
        return;
    }
    let fb = FaultBackend::new(FAULT_INNER);
    let p = FAULT_SET;
    let (key, good) = setup(p, &fb);
    let len = good.len();
    let s = seed();
    let (k, d) = (u32::from(p.k), u32::from(p.d));
    let pass = k + d;
    let mode = Steps::FORS_TREES | Steps::REDUNDANT;
    // Before step `at`: the digest after begin or after the switch to pass
    // 2, the node after a pass's FORS steps, the control after a layer.
    let mut cases = vec![];
    for first in [0, pass] {
        cases.push((SessionFault::DigestBit, first));
        cases.push((SessionFault::NodeBit, first + k));
        for l in [0, d - 2] {
            cases.push((SessionFault::StepBack, first + k + l + 1));
            cases.push((SessionFault::UnitBack, first + k + l + 1));
        }
    }
    // A FORS tree of pass 2 computed twice: it compares equal again, so
    // only the last step's count of the units sees the one left out.
    cases.push((SessionFault::UnitBack, pass + 3));
    for (f, at) in cases {
        let mut sig = vec![0u8; len + 1024];
        let mut plat = Mock::new();
        let mut bad = false;
        let r = stepped(
            p,
            &fb,
            &mut plat,
            &key,
            MSG,
            Some(&s[..16]),
            None,
            &mut sig,
            mode,
            |i, st, sig| {
                bad |= leaked(sig, &good);
                if i == at {
                    st.test_fault(f);
                }
            },
        );
        assert!(
            r.last.is_err() && r.len == 0 && !bad,
            "{f:?} before step {at}: {:?}",
            r.last
        );
        assert!(sig.iter().all(|&x| x == 0), "{f:?} before step {at}: bytes");
    }
}

/// A wrong top cache: its root is not PK.root, so the top layer's path is
/// not released (told from a fault: `RootMismatch`).
#[test]
fn wrong_top_cache() {
    let p = FAULT_SET;
    let b: &dyn Backend = &Sha2;
    let s = seed();
    let mut cache = vec![0u8; p.top_cache_bytes()];
    let key = trezor_slh::keygen(p, b, &s, Some(&mut cache)).unwrap();
    // Every leaf wrong (the signing key pair's own is computed, not read).
    for leaf in cache.chunks_exact_mut(usize::from(p.n)) {
        leaf[5] ^= 0x10;
    }
    let modes: &[SignMode] = match (config::HAVE_REDUNDANT, config::REQUIRE_REDUNDANT) {
        (true, true) => &[SignMode::Redundant],
        (true, false) => &[SignMode::Redundant, SignMode::Fast],
        _ => &[SignMode::Fast],
    };
    for &mode in modes {
        let mut sig = vec![0xaau8; p.sig_bytes()];
        let mut plat = Mock::new();
        let r = trezor_slh::sign_checked(
            p,
            b,
            &mut *plat,
            mode,
            &key,
            MSG,
            Some(&s[..16]),
            Some(&cache),
            &mut sig,
        );
        assert_eq!(r, Err(Error::RootMismatch), "{mode:?}");
        assert!(sig.iter().all(|&x| x == 0), "{mode:?}: bytes left");
    }
}

/// The key's seed is loaded once (the hash context, at begin) and both
/// passes sign with it, so a seed damaged on the way (a bit flipped, the
/// copy cut short: here, the key's own bytes) gives two agreeing passes.
/// With a top cache nothing of the seed is in the cached leaves, and with
/// every leaf read from it the top root was PK.root whatever the seed: the
/// signature was released. The signing key pair's leaf is computed from the
/// seed, so the top root differs: refused at pass 1's top unit, nothing in
/// the caller's buffer. Every scheme, either mode.
#[test]
fn damaged_seed_with_cache() {
    let sets: Vec<(&Params, &dyn Backend)> = vec![
        (FAULT_SET, &Sha2),
        #[cfg(feature = "shrincs")]
        (&trezor_slh::PARAMS_SHRINCS, &Sha2),
        #[cfg(feature = "bonsai")]
        (&trezor_slh::PARAMS_BONSAI, &trezor_slh::Blake2),
        #[cfg(feature = "leansphincs160")]
        (&trezor_slh::PARAMS_LEANSPHINCS160, &trezor_slh::KeccakC),
    ];
    let modes: &[SignMode] = match (config::HAVE_REDUNDANT, config::REQUIRE_REDUNDANT) {
        (true, true) => &[SignMode::Redundant],
        (true, false) => &[SignMode::Redundant, SignMode::Fast],
        _ => &[SignMode::Fast],
    };
    for (p, b) in sets {
        let n = usize::from(p.n);
        let ks: Vec<u8> = (0..2 * p.sk_bytes() + n)
            .map(|i| (i * 13 + 5) as u8)
            .collect();
        let mut cache = vec![0u8; p.top_cache_bytes()];
        let mut key = trezor_slh::keygen(p, b, &ks, Some(&mut cache)).unwrap();
        for &mode in modes {
            let mut sig = vec![0u8; p.sig_bytes()];
            let mut plat = Mock::new();
            let r = trezor_slh::sign_checked(
                p,
                b,
                &mut *plat,
                mode,
                &key,
                MSG,
                None,
                Some(&cache),
                &mut sig,
            );
            assert_eq!(r, Ok(sig.len()), "{} {mode:?}", p.name);
        }
        // One bit of the seed flipped, the cache right. In steps: refused at
        // pass 1's top unit, the caller's buffer never held a byte.
        key.sk_seed[3] ^= 0x20;
        if config::HAVE_REDUNDANT {
            let mut sig = vec![0u8; p.sig_bytes()];
            let mut plat = Mock::new();
            let mut units = false;
            let r = stepped(
                p,
                b,
                &mut plat,
                &key,
                MSG,
                None,
                Some(&cache),
                &mut sig,
                Steps::FORS_TREES | Steps::REDUNDANT,
                |_, _, sig| units |= sig.iter().any(|&x| x != 0),
            );
            let pass = u32::from(p.k) + u32::from(p.d);
            assert_eq!(
                (r.last, r.steps, r.len),
                (Err(Error::RootMismatch), pass, 0),
                "{}: a flipped seed bit",
                p.name
            );
            assert!(!units, "{}: a byte under a wrong seed", p.name);
            assert!(sig.iter().all(|&x| x == 0), "{}: bytes", p.name);
        }
        // All but the first 4 bytes of the seed lost. One call, either mode.
        key.sk_seed[4..p.sk_bytes()].fill(0);
        for &mode in modes {
            let mut sig = vec![0xaau8; p.sig_bytes()];
            let mut plat = Mock::new();
            let r = trezor_slh::sign_checked(
                p,
                b,
                &mut *plat,
                mode,
                &key,
                MSG,
                None,
                Some(&cache),
                &mut sig,
            );
            assert_eq!(r, Err(Error::RootMismatch), "{} {mode:?}", p.name);
            assert!(sig.iter().all(|&x| x == 0), "{} {mode:?}: bytes", p.name);
        }
    }
}

/// A redundant one-call signature with the hooks `skip`: whether it was
/// released and verifies, and the hooks that acted.
fn hooked(p: &Params, b: &dyn Backend, key: &Key, opt: &[u8], skip: u32) -> (bool, u32) {
    let n = usize::from(p.n);
    let mut sig = vec![0u8; p.sig_bytes()];
    let mut plat = Mock::new();
    plat.hooks.skip = skip;
    let r = trezor_slh::sign_checked(
        p,
        b,
        &mut *plat,
        SignMode::Redundant,
        key,
        MSG,
        Some(opt),
        None,
        &mut sig,
    );
    match r {
        Ok(len) => {
            let valid =
                trezor_slh::verify(p, b, &key.pk_seed[..n], &key.pk_root[..n], MSG, &sig[..len]);
            assert!(valid, "released a signature that does not verify");
            (true, plat.hooks.hits)
        }
        Err(e) => {
            assert_eq!(e, Error::Fault);
            assert!(sig.iter().all(|&x| x == 0), "bytes left");
            (false, plat.hooks.hits)
        }
    }
}

/// The first derivation of R faulted: skipped (hook 128: R a constant), or
/// the message not absorbed in it (hook 16384). Both passes sign with it
/// and agree. With `r-twice` the derivation at the switch to pass 2
/// differs: refused, and the caller's buffer never held a byte, the faulted
/// R neither (it could be SK.prf itself). Without it the signature is
/// released and verifies: what the switch is for. An unpruned set and the
/// pruned ones.
#[test]
fn r_twice() {
    if !config::HAVE_REDUNDANT {
        return;
    }
    let sets: Vec<(&Params, &dyn Backend)> = vec![
        (FAULT_SET, &Sha2),
        #[cfg(feature = "bonsai")]
        (&trezor_slh::PARAMS_BONSAI, &trezor_slh::Blake2),
        #[cfg(feature = "leansphincs160")]
        (&trezor_slh::PARAMS_LEANSPHINCS160, &trezor_slh::KeccakC),
    ];
    for (p, b) in sets {
        let n = usize::from(p.n);
        let ks: Vec<u8> = (0..2 * p.sk_bytes() + n)
            .map(|i| (i * 13 + 5) as u8)
            .collect();
        let key = trezor_slh::keygen(p, b, &ks, None).unwrap();
        let pass = u32::from(p.k) + u32::from(p.d);
        for skip in [128, 16384] {
            let (released, hits) = hooked(p, b, &key, &ks[..n], skip);
            assert_ne!(hits & skip, 0, "{}: hook {skip} did not act", p.name);
            assert_eq!(
                released,
                !config::R_TWICE,
                "{}: a faulted R (hook {skip})",
                p.name
            );
        }
        // In steps: nothing in the caller's buffer through pass 1, R
        // neither; a faulted R (the message not absorbed: not zeros) is
        // refused at the switch and was never written.
        for skip in [0, 16384] {
            let mut sig = vec![0u8; p.sig_bytes()];
            let mut plat = Mock::new();
            plat.hooks.skip = skip;
            let mut early = false;
            let r = stepped(
                p,
                b,
                &mut plat,
                &key,
                MSG,
                Some(&ks[..n]),
                None,
                &mut sig,
                Steps::FORS_TREES | Steps::REDUNDANT,
                |i, _, sig| early |= i <= pass && sig.iter().any(|&x| x != 0),
            );
            assert!(!early, "{}: a byte before pass 2 (hook {skip})", p.name);
            if skip == 0 || !config::R_TWICE {
                assert_eq!((r.last, r.len), (Ok(Step::Done), p.sig_bytes()));
                assert!(sig[..n].iter().any(|&x| x != 0), "{}: no R", p.name);
            } else {
                assert_eq!(
                    (r.last, r.steps, r.len),
                    (Err(Error::Fault), pass, 0),
                    "{}: refused at the switch",
                    p.name
                );
                assert!(sig.iter().all(|&x| x == 0), "{}: bytes", p.name);
            }
        }
    }
}

/// With `r-twice`, each case a redundant signature:
///   a. the message's absorption skipped in the first two derivations of R
///      (hooks 16384 and 32768: the same skip at begin and at the switch to
///      pass 2): they agree on an R that does not depend on the message.
///      With `r-thrice` the derivation in pass 2's first step differs:
///      refused, before pass 2 writes a unit.
///      Without it the signature is released and verifies;
///   b. Bonsai: begin's search passes over its first acceptable candidate
///      (hook 131072), one fault. The derivation at the switch replays the
///      search and ends at another candidate: refused.
#[test]
fn r_thrice() {
    if !config::R_TWICE {
        return;
    }
    let sets: Vec<(&str, &Params, &dyn Backend)> = vec![
        ("128s", FAULT_SET, &Sha2),
        #[cfg(feature = "bonsai")]
        ("Bonsai", &trezor_slh::PARAMS_BONSAI, &trezor_slh::Blake2),
        #[cfg(feature = "leansphincs160")]
        (
            "leanSPHINCS-160",
            &trezor_slh::PARAMS_LEANSPHINCS160,
            &trezor_slh::KeccakC,
        ),
    ];
    const TWO: u32 = 16384 | 32768;
    for (name, p, b) in sets {
        let n = usize::from(p.n);
        let ks: Vec<u8> = (0..2 * p.sk_bytes() + n)
            .map(|i| (i * 13 + 5) as u8)
            .collect();
        let key = trezor_slh::keygen(p, b, &ks, None).unwrap();
        let (released, hits) = hooked(p, b, &key, &ks[..n], 0);
        assert!(released && hits == 0, "{name}: a plain signature");
        let (released, hits) = hooked(p, b, &key, &ks[..n], TWO);
        println!(
            "{name}, R's message skipped in two derivations: {}",
            if released { "released" } else { "refused" }
        );
        assert_eq!(hits & TWO, TWO, "{name}: the hooks");
        assert_eq!(
            released,
            !config::R_THRICE,
            "{name}: an R without the message"
        );
        if config::R_THRICE {
            // In steps: refused in pass 2's first step, before the pass
            // writes anything (the buffer never held a byte, R neither).
            let mut sig = vec![0u8; p.sig_bytes()];
            let mut plat = Mock::new();
            plat.hooks.skip = TWO;
            let mut units = false;
            let r = stepped(
                p,
                b,
                &mut plat,
                &key,
                MSG,
                Some(&ks[..n]),
                None,
                &mut sig,
                Steps::FORS_TREES | Steps::REDUNDANT,
                |_, _, sig| units |= sig.iter().any(|&x| x != 0),
            );
            let pass = u32::from(p.k) + u32::from(p.d);
            assert_eq!((r.last, r.steps), (Err(Error::Fault), pass + 1), "{name}");
            assert!(!units, "{name}: a byte under an R without the message");
        }
        if p.msg_mode != MsgMode::Default {
            // A pruned set: R is searched for.
            let (released, hits) = hooked(p, b, &key, &ks[..n], 131072);
            println!(
                "{name}, the first acceptable R passed over: {}",
                if released { "released" } else { "refused" }
            );
            assert_ne!(hits & 131072, 0, "{name}: the hook");
            assert!(!released, "{name}: a later candidate released");
        }
    }
}

/// SK.prf bound to the key (the record, `params::key_commit`): a key whose
/// SK.prf is not the one its record was made from (a skipped copy left it
/// zero) is refused by begin, before R is derived from it, also when bound
/// again from the bytes it came from; the session's copy of SK.prf (what
/// R's replays read) changed after begin is refused at the switch (the last
/// step of a single pass). Nothing is in the caller's buffer either way.
#[test]
fn sk_prf_bound() {
    let p = FAULT_SET;
    let b: &dyn Backend = &Sha2;
    let s = seed();
    let key = trezor_slh::keygen(p, b, &s, None).unwrap();
    let copy = |zero_prf: bool| {
        let mut k = Key::zero();
        k.sk_seed = key.sk_seed;
        k.sk_prf = if zero_prf {
            [0; trezor_slh::MAX_SK]
        } else {
            key.sk_prf
        };
        k.pk_seed = key.pk_seed;
        k.pk_root = key.pk_root;
        k.set_digest = key.set_digest;
        k
    };
    let pass = u32::from(p.k) + u32::from(p.d);
    let mode = if config::HAVE_REDUNDANT {
        Steps::FORS_TREES | Steps::REDUNDANT
    } else {
        Steps::FORS_TREES
    };
    // 0: the key as made; 1: its SK.prf zeroed; 2: that key bound again
    // from the bytes SK.prf came from; 3: the session's SK.prf changed
    // after begin.
    for what in 0..4 {
        let mut k = copy(what == 1 || what == 2);
        if what == 2 {
            k.bind(p, b, &s[16..32]).unwrap();
        }
        let mut sig = vec![0u8; p.sig_bytes() + 64];
        let mut plat = Mock::new();
        let mut written = false;
        let r = stepped(
            p,
            b,
            &mut plat,
            &k,
            MSG,
            Some(&s[..16]),
            None,
            &mut sig,
            mode,
            |i, st, sig| {
                if what == 3 && i == 0 {
                    st.test_fault(SessionFault::SkPrf);
                }
                // A redundant session writes nothing before it refuses (a
                // single pass writes its units as it goes, then zeroes them).
                written |= what != 0 && config::HAVE_REDUNDANT && sig.iter().any(|&x| x != 0);
            },
        );
        match what {
            0 => assert_eq!(
                (r.last, r.len),
                (Ok(Step::Done), p.sig_bytes()),
                "the key as made"
            ),
            1 | 2 => assert_eq!(
                (r.last, r.steps, r.len),
                (Err(Error::Fault), 0, 0),
                "case {what}"
            ),
            _ => assert_eq!(
                (r.last, r.steps, r.len),
                (Err(Error::Fault), pass, 0),
                "case {what}"
            ),
        }
        assert!(!written, "case {what}: bytes in the caller's buffer");
        assert!(
            what == 0 || sig.iter().all(|&x| x == 0),
            "case {what}: bytes left"
        );
    }
}

/// The set past begin: the session's reference to it against the copy
/// begin stored (checked at every step), and the set hashed again against
/// the key's record before pass 2 writes a unit and in the last step. A
/// fault on either refuses, with nothing left in the caller's buffer.
#[test]
fn set_reference_and_record() {
    let p = FAULT_SET;
    let b: &dyn Backend = &Sha2;
    let s = seed();
    let key = trezor_slh::keygen(p, b, &s, None).unwrap();
    let pass = u32::from(p.k) + u32::from(p.d);
    // (the mode, the fault, before which step, the step that refuses)
    let mut cases = vec![];
    if config::HAVE_REDUNDANT {
        let m = Steps::FORS_TREES | Steps::REDUNDANT;
        for at in [0, 5, pass, 2 * pass - 1] {
            cases.push((m, SessionFault::SetRef, at, at));
        }
        // Pass 1 signed with it: refused at the switch, before pass 2
        // writes a unit. Changed in pass 2: refused in the last step.
        cases.push((m, SessionFault::SetRecord, 0, pass - 1));
        cases.push((m, SessionFault::SetRecord, pass + 3, 2 * pass - 1));
    }
    if !config::REQUIRE_REDUNDANT {
        cases.push((Steps::FORS_TREES, SessionFault::SetRef, 3, 3));
        cases.push((Steps::FORS_TREES, SessionFault::SetRecord, 0, pass - 1));
    }
    for (mode, f, at, refused_in) in cases {
        let mut sig = vec![0u8; p.sig_bytes() + 64];
        let mut plat = Mock::new();
        let mut units = false;
        let redundant = mode.0 & Steps::REDUNDANT.0 != 0;
        let r = stepped(
            p,
            b,
            &mut plat,
            &key,
            MSG,
            Some(&s[..16]),
            None,
            &mut sig,
            mode,
            |i, st, sig| {
                // A redundant session's pass 1 writes nothing, R neither.
                units |= redundant && i <= pass && sig.iter().any(|&x| x != 0);
                if i == at {
                    st.test_fault(f);
                }
            },
        );
        assert_eq!(
            (r.last, r.steps, r.len),
            (Err(Error::Fault), refused_in + 1, 0),
            "{f:?} before step {at}, {mode:?}"
        );
        assert!(sig.iter().all(|&x| x == 0), "{f:?} {mode:?}: bytes");
        assert!(!units, "{f:?} {mode:?}: a byte written in pass 1");
    }
    // The reference changed after the last step: finish gives no length
    // and zeroes the whole buffer.
    let mode = if config::HAVE_REDUNDANT {
        Steps::FORS_TREES | Steps::REDUNDANT
    } else {
        Steps::FORS_TREES
    };
    let mut sig = vec![0u8; p.sig_bytes() + 64];
    let mut plat = Mock::new();
    let r = stepped(
        p,
        b,
        &mut plat,
        &key,
        MSG,
        Some(&s[..16]),
        None,
        &mut sig,
        mode,
        |i, st, _| {
            // The call after the last step, before finish: all is done.
            let (done, total) = st.progress();
            if i > 0 && done == total {
                st.test_fault(SessionFault::SetRef);
            }
        },
    );
    assert_eq!((r.last, r.len), (Ok(Step::Done), 0), "finish");
    assert!(sig.iter().all(|&x| x == 0), "finish: bytes");
}

/// The backend: a key made on SHA-2 is refused when signed on SHAKE,
/// another function family; an implementation of the same
/// family (the HASH peripheral backend, on its engine model) signs with it;
/// a backend that names no family makes no key and signs with none.
#[test]
fn backend_family() {
    let p = &trezor_slh::PARAMS_128S;
    let ks: Vec<u8> = (0..48).map(|i| (i * 3 + 7) as u8).collect();
    let key = trezor_slh::keygen(p, &Sha2, &ks, None).unwrap();
    let mode = if config::HAVE_REDUNDANT {
        SignMode::Redundant
    } else {
        SignMode::Fast
    };
    let sign = |b: &dyn Backend| {
        let mut sig = vec![0xaau8; p.sig_bytes()];
        let mut plat = Mock::new();
        let r = trezor_slh::sign_checked(
            p,
            b,
            &mut *plat,
            mode,
            &key,
            b"backend",
            Some(&ks[..16]),
            None,
            &mut sig,
        );
        assert!(r.is_ok() || sig.iter().all(|&x| x == 0), "bytes left");
        (r, sig)
    };
    let (r, good) = sign(&Sha2);
    assert_eq!(r, Ok(p.sig_bytes()), "the key's own family");
    let (r, _) = sign(&trezor_slh::Shake);
    assert_eq!(
        r,
        Err(Error::Fault),
        "signed on another family than the key's"
    );
    #[cfg(slh_stm32_hash)]
    {
        use trezor_slh::hash::stm32_hash::{Stm32Hash, model::EngineModel};
        let hw = Box::new(Stm32Hash::new(EngineModel::new()));
        let (r, sig) = sign(&*hw);
        assert_eq!(r, Ok(p.sig_bytes()), "the same family, implemented again");
        assert!(sig == good);
    }
    // A backend that names no family (the fault wrapper around one, its
    // family taken away).
    let none = FaultBackend::new(FAULT_INNER);
    none.no_family.set(true);
    assert!(
        trezor_slh::keygen(p, &none, &ks, None).is_err(),
        "a key on a backend that names no family"
    );
    let mut k = Key::zero();
    assert!(k.bind(p, &none, &ks[16..32]).is_err(), "bound to no family");
    let (r, _) = sign(&none);
    assert_eq!(r, Err(Error::Fault), "signed on a backend with no family");
    let _ = good;
}

/// The parameter set: a changed copy of a set is not admissible (keygen
/// refuses it, a key cannot be bound to it), an exact copy is the same set;
/// signing under a set other than the key's is refused.
#[test]
fn parameter_set() {
    let p = &trezor_slh::PARAMS_128S;
    let mut lower = *p;
    lower.k -= 1;
    let ks: Vec<u8> = (0..48).map(|i| (i * 5 + 1) as u8).collect();
    assert!(
        trezor_slh::keygen(&lower, &Sha2, &ks, None).is_err(),
        "keygen under a changed set"
    );
    let mut k = Key::zero();
    assert!(
        k.bind(&lower, &Sha2, &ks[16..32]).is_err(),
        "a key bound to a changed set"
    );
    let key = trezor_slh::keygen(p, &Sha2, &ks, None).unwrap();
    // The check is in begin, which every mode goes through.
    let mode = if config::HAVE_REDUNDANT {
        SignMode::Redundant
    } else {
        SignMode::Fast
    };
    let copy = *p;
    let mut sig = vec![0u8; p.sig_bytes()];
    let mut plat = Mock::new();
    let r = trezor_slh::sign_checked(
        &copy,
        &Sha2,
        &mut *plat,
        mode,
        &key,
        b"parameter set",
        Some(&ks[..16]),
        None,
        &mut sig,
    );
    assert!(r.is_ok(), "an exact copy is the same set: {r:?}");
    for other in [
        #[cfg(feature = "shrincs")]
        &trezor_slh::PARAMS_SHRINCS,
        &lower,
    ] {
        let mut sig = vec![0xaau8; p.sig_bytes()];
        let mut plat = Mock::new();
        let r = trezor_slh::sign_checked(
            other,
            &Sha2,
            &mut *plat,
            mode,
            &key,
            b"parameter set",
            Some(&ks[..16]),
            None,
            &mut sig,
        );
        assert_eq!(r, Err(Error::Fault), "signed under {}", other.name);
    }
}
