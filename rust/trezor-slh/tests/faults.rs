//! The fault tests of test_slh_sign.c: one fault per signature (caught,
//! never released), faults on a step's state and on the control, two
//! faults against the hardening, the lockout, refusal counting, the
//! persistent store, and faults on the shuffled orders.

mod common;
use common::{FAULT_INNER, FAULT_SET, FaultBackend, Mock, stepped};
use trezor_slh::{Backend, Error, Key, Params, SessionFault, Sha2, SignMode, Step, Steps, config};

const MSG: &[u8] = b"SPHINCS-family benchmark message\0";

fn seed() -> Vec<u8> {
    (0..48).map(|i| (i * 13 + 5) as u8).collect()
}

/// The setup of the C's tests: the set (128s, or 128f where built) on the
/// fault wrapper, the plain signature and its hash calls.
fn setup(fb: &FaultBackend<'_>) -> (Key, Vec<u8>, u64) {
    let p = FAULT_SET;
    let s = seed();
    let key = trezor_slh::keygen(p, fb, &s, None).unwrap();
    let mut good = vec![0u8; p.sig_bytes()];
    fb.arm(u64::MAX);
    let mut plat = Mock::new();
    // The plain signature: the one-call `sign` (or, where only redundant
    // signing is built, the redundant one; its calls halved below).
    let r = if config::REQUIRE_REDUNDANT {
        trezor_slh::sign_checked(
            p,
            fb,
            &mut *plat,
            SignMode::Redundant,
            &key,
            MSG,
            Some(&s[..16]),
            None,
            &mut good,
        )
    } else {
        trezor_slh::sign(
            p,
            fb,
            &mut *plat,
            &key,
            MSG,
            Some(&s[..16]),
            None,
            &mut good,
        )
    };
    assert_eq!(r, Ok(good.len()));
    let mut calls = fb.calls.get();
    if config::REQUIRE_REDUNDANT {
        calls /= 2;
    }
    (key, good, calls)
}

/// Faults whose output is all-zero or untouched, or the plain signature.
fn zero_or(sig: &[u8], good: &[u8]) -> bool {
    sig.iter().all(|&x| x == 0) || sig == good
}

/// Stepped redundant signing with a fault at call `at`: whether the
/// caller's buffer ever held a byte other than the plain signature's
/// (checked after every step, which matters per step), the steps and the
/// result.
fn stepped_released(
    fb: &FaultBackend<'_>,
    key: &Key,
    good: &[u8],
    at: u64,
    sig: &mut [u8],
) -> (bool, common::Stepped) {
    let p = FAULT_SET;
    let s = seed();
    sig.fill(0);
    fb.arm(at);
    let mut plat = Mock::new();
    let mut released = false;
    let mode = Steps::FORS_TREES | Steps::REDUNDANT;
    let r = stepped(
        p,
        fb,
        &mut plat,
        key,
        MSG,
        Some(&s[..16]),
        None,
        sig,
        mode,
        |_, _, sig| {
            if config::REDUNDANT_PER_STEP {
                released |= sig.iter().zip(good).any(|(&x, &g)| x != 0 && x != g);
            }
        },
    );
    fb.disarm();
    released |= r.len != 0 && (r.len != good.len() || sig != good);
    released |= !zero_or(sig, good);
    (released, r)
}

#[test]
fn one_fault() {
    if !config::HAVE_REDUNDANT {
        return;
    }
    let fb = FaultBackend::new(FAULT_INNER);
    let p = FAULT_SET;
    let (key, good, calls) = setup(&fb);
    let len = good.len();
    let s = seed();
    let mut sig = vec![0u8; len];
    // A redundant signature without faults: the plain one, in the steps
    // expected; and its hash calls.
    let (released, r) = stepped_released(&fb, &key, &good, u64::MAX, &mut sig);
    let rcalls = fb.calls.get();
    let kd = u32::from(p.k) + u32::from(p.d);
    let want = if config::REDUNDANT_PER_STEP {
        kd
    } else {
        2 * kd
    };
    assert!(!released && r.last == Ok(Step::Done) && r.steps == want && sig == good);
    assert!(rcalls + 1 >= 2 * calls, "{rcalls} {calls}"); // R once
    for permille in [1u64, 20, 120, 300, 450, 500, 550, 700, 860, 950, 999] {
        let mut differs = true;
        if !config::REQUIRE_REDUNDANT {
            fb.arm(calls * permille / 1000);
            let mut plat = Mock::new();
            let l = trezor_slh::sign(
                p,
                &fb,
                &mut *plat,
                &key,
                MSG,
                Some(&s[..16]),
                None,
                &mut sig,
            );
            fb.disarm();
            differs = l != Ok(len) || sig != good;
        }
        // The same fraction of the redundant run: the fault in either pass.
        let rat = rcalls * permille / 1000;
        let (rel, r) = stepped_released(&fb, &key, &good, rat, &mut sig);
        // One call: nothing or the plain signature.
        fb.arm(rat);
        sig.fill(0xaa);
        let mut plat = Mock::new();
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
        let crel = (c.is_ok() && sig != good) || (c.is_err() && !zero_or(&sig, &good));
        // With random delays the fault may land on a dummy call: then
        // nothing changes, and the plain signature is released.
        let jit = config::RANDOM_DELAYS;
        assert!(
            differs || jit,
            "fault at {permille}/1000: the plain signature unchanged"
        );
        let caught = r.last.is_err() && r.len == 0;
        let untouched = r.len == len && sig == good;
        assert!(
            !rel && (caught || (jit && untouched)),
            "fault at {permille}/1000: stepped"
        );
        assert!(
            !crel && (c.is_err() || jit),
            "fault at {permille}/1000: one call"
        );
    }
}

#[test]
fn state_and_control_faults() {
    if !config::HAVE_REDUNDANT {
        return;
    }
    let fb = FaultBackend::new(FAULT_INNER);
    let p = FAULT_SET;
    let (key, good, _) = setup(&fb);
    let len = good.len();
    let s = seed();
    let k = u32::from(p.k);
    let mode = Steps::FORS_TREES | Steps::REDUNDANT;
    // A fault on state a step hands to the next: the digest after begin, the
    // node the next layer signs after the FORS steps.
    for (f, at) in [(SessionFault::DigestBit, 0), (SessionFault::NodeBit, k)] {
        let mut sig = vec![0u8; len];
        let mut plat = Mock::new();
        let mut leaked = false;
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
                if i == at {
                    st.test_fault(f);
                }
                if config::REDUNDANT_PER_STEP {
                    leaked |= sig.iter().zip(&good).any(|(&x, &g)| x != 0 && x != g);
                }
            },
        );
        assert!(
            r.last.is_err() && r.len == 0 && !leaked && zero_or(&sig, &good),
            "{f:?}"
        );
    }
    // One fault on the control: the step not advanced after a layer, or a
    // pass's own unit count moved back. Nothing but the plain signature
    // reaches the buffer (nor past it), and signing fails.
    for f in [SessionFault::StepBack, SessionFault::UnitBack] {
        for l in 0..u32::from(p.d) - 1 {
            let mut sig = vec![0u8; len + 1024];
            let mut plat = Mock::new();
            let mut leaked = false;
            let check = |sig: &[u8]| {
                sig.iter()
                    .enumerate()
                    .any(|(j, &x)| x != 0 && (j >= len || x != good[j]))
            };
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
                    if i == k + l + 1 {
                        st.test_fault(f);
                    }
                    if config::REDUNDANT_PER_STEP {
                        leaked |= check(sig);
                    }
                },
            );
            leaked |= check(&sig);
            assert!(
                r.last.is_err() && r.len == 0 && !leaked,
                "{f:?} after layer {l}"
            );
        }
    }
}

/// Units of a signature in order: R, k FORS trees, d layers.
fn unit_len(p: &Params, u: usize) -> usize {
    let (n, k) = (p.n as usize, p.k as usize);
    if u == 0 {
        return n;
    }
    if u <= k {
        return (p.a as usize + 1) * n;
    }
    let j = u - 1 - k;
    p.wots.len as usize * n + if p.wotsc_sum != 0 { 4 } else { 0 } + p.height[j] as usize * n
}

/// 0: plain or zero, 1: noise, 2: leak (few bytes differ: a faulty
/// computation's structured output).
fn classify(p: &Params, got: &[u8], good: &[u8], plat: &Mock) -> u32 {
    if config::REDUNDANT_PER_STEP {
        // A part released equal to a faulty computation's bytes.
        let h = &plat.state.hooks;
        for t in &h.parts[..h.nparts] {
            let (g, ok) = (&got[t.off..t.off + t.len], &good[t.off..t.off + t.len]);
            let (a, b) = (&t.a[..t.len], &t.b[..t.len]);
            if (a != ok && g == a) || (b != ok && g == b) {
                return 2;
            }
        }
        return u32::from(got.iter().zip(good).any(|(&x, &y)| x != 0 && x != y));
    }
    let mut worst = 0;
    let mut off = 0;
    for u in 0..1 + p.k as usize + p.d as usize {
        let len = unit_len(p, u);
        let (g, ok) = (&got[off..off + len], &good[off..off + len]);
        let diff = g.iter().zip(ok).filter(|(x, y)| x != y).count();
        let zero = g.iter().all(|&x| x == 0);
        if diff != 0 && !zero {
            worst = worst.max(if diff * 10 >= len * 8 { 1 } else { 2 });
        }
        off += len;
    }
    worst
}

#[test]
fn two_faults_and_lockout() {
    if !config::HAVE_REDUNDANT {
        return;
    }
    let fb = FaultBackend::new(FAULT_INNER);
    let p = FAULT_SET;
    let (key, good, calls) = setup(&fb);
    let len = good.len();
    let s = seed();
    let mode = Steps::FORS_TREES | Steps::REDUNDANT;
    let hardened = config::HARDEN_POISON && config::HARDEN_COUNTS && config::HARDEN_INFECT;
    // Bit 1 skips the second computation, bit 2 the verdict, 3 both. Bit 4
    // (the per-root recomputation): no digest of a unit computed, the fault
    // in the second pass; the digests keep their patterns, which agree with
    // nothing, so the second pass is refused whatever it computed. Bit 16
    // (the same): the update of the unit's bytes skipped in all three
    // digests, so each is over the unit's index alone and they agree; the
    // count of bytes absorbed does not.
    // With `true`, the hash fault is in the second pass (the per-root
    // recomputation): its unit is the one released, so a faulty one with
    // the verdict (and the copy check) skipped must leave as noise: the
    // infection.
    let modes: &[(u32, bool)] = if config::WHOLE_UNIT_CHECK {
        &[
            (1, false),
            (2, false),
            (3, false),
            (2, true),
            (3, true),
            (4, true),
            (16, true),
        ]
    } else {
        &[(1, false), (2, false), (3, false)]
    };
    for &(skip, second) in modes {
        let mut hits = 0;
        let mut worst = 0;
        for permille in [50u64, 300, 700, 950] {
            let mut sig = vec![0u8; len];
            let mut plat = Mock::new();
            plat.state.hooks.skip = skip;
            let pass = if second { calls } else { 0 };
            fb.arm(pass + calls * permille / 1000);
            let mut seen = 0;
            let mut steps_seen = vec![];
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
                |_, _, sig| {
                    steps_seen.push(sig.to_vec());
                },
            );
            fb.disarm();
            // Masked, the buffer is a one-time pad until the release: what
            // the caller holds at the end is what counts.
            if (config::REDUNDANT_PER_STEP || config::WHOLE_UNIT_CHECK) && !config::MASK_OUTPUT {
                for g in &steps_seen {
                    seen = seen.max(classify(p, g, &good, &plat));
                }
            }
            if r.len != 0 {
                seen = seen.max(classify(p, &sig, &good, &plat));
            }
            assert!(skip <= 3 || r.len == 0, "skip {skip}: unit digests agree");
            worst = worst.max(seen);
            hits |= plat.state.hooks.hits;
        }
        assert!(skip <= 3 || worst == 0, "skip {skip}: unit digests release");
        assert_eq!(hits & skip, skip, "skip {skip}: the hook did not act");
        assert!(
            !hardened || worst < 2,
            "two faults (skip {skip}): a faulty output leaks"
        );
    }
    // The detections count, and the limit stops signing.
    let mut plat = Mock::new();
    let mut sig = vec![0u8; len];
    // (With random delays a fault may land on a dummy call: tries until
    // the limit.)
    for _ in 0..4 * config::FAULT_LIMIT {
        if plat.state.fault_count() >= config::FAULT_LIMIT {
            break;
        }
        fb.arm(calls / 2);
        let r = trezor_slh::sign_checked(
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
        fb.arm(u64::MAX);
        assert!(r.is_err() || config::RANDOM_DELAYS);
    }
    assert!(plat.state.fault_count() >= config::FAULT_LIMIT);
    let r = trezor_slh::sign_checked(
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
    if config::HARDEN_LOCKOUT {
        assert_eq!(r, Err(Error::Locked));
    } else {
        assert_eq!(r, Ok(len));
    }
    plat.state.reset();
    let r = trezor_slh::sign_checked(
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
    assert_eq!(r, Ok(len));
}

/// count-refusals: a refusal counts whatever its cause, the caller's
/// changed message too; a wrong top cache is refused at begin, uncounted; a
/// redundant session finished before its last step counts; a completed
/// signature does not.
#[test]
fn count_refusals() {
    if !(config::COUNT_REFUSALS && config::HAVE_REDUNDANT && !config::REDUNDANT_PER_STEP) {
        return;
    }
    let p = FAULT_SET;
    let s: Vec<u8> = (0..48).map(|i| (i * 5 + 3) as u8).collect();
    let mut cache = vec![0u8; p.top_cache_bytes()];
    let key = trezor_slh::keygen(p, &Sha2, &s, Some(&mut cache)).unwrap();
    let msg = [0x42u8; 32];
    let mut sig = vec![0u8; p.sig_bytes()];
    let mode = Steps::FORS_TREES | Steps::REDUNDANT;
    let opt = Some(&s[..16]);

    // Completed: nothing counted.
    let mut plat = Mock::new();
    let r = trezor_slh::sign_checked(
        p,
        &Sha2,
        &mut *plat,
        SignMode::Redundant,
        &key,
        &msg,
        opt,
        Some(&cache),
        &mut sig,
    );
    assert!(
        r.is_ok() && plat.state.fault_count() == 0,
        "completed: not counted"
    );

    // The message changed after the first pass: refused, counted.
    let mut plat = Mock::new();
    let mut st = trezor_slh::SignSession::new(p, &Sha2 as &dyn Backend);
    st.begin(&mut *plat, &key, &msg, opt, Some(&cache), &mut sig, mode)
        .unwrap();
    let half = st.steps() / 2;
    let mut changed = msg;
    changed[0] ^= 1;
    let mut r = Ok(Step::More);
    let mut i = 0;
    while r == Ok(Step::More) {
        i += 1;
        let m = if i >= half { &changed } else { &msg };
        r = st.step(&mut *plat, m, &mut sig);
    }
    st.finish(&mut *plat, &mut sig);
    assert!(
        r.is_err() && plat.state.fault_count() == 1,
        "changed message: counted"
    );

    // A wrong top cache: refused at begin, not counted.
    let mut plat = Mock::new();
    let mut bad = cache.clone();
    bad[7] ^= 1;
    let mut st = trezor_slh::SignSession::new(p, &Sha2 as &dyn Backend);
    let r = st.begin(&mut *plat, &key, &msg, opt, Some(&bad), &mut sig, mode);
    assert_eq!(r, Err(Error::RootMismatch));
    assert_eq!(plat.state.fault_count(), 0, "wrong cache: not counted");

    // Finished before the last step: counted.
    let mut plat = Mock::new();
    let mut st = trezor_slh::SignSession::new(p, &Sha2 as &dyn Backend);
    st.begin(&mut *plat, &key, &msg, opt, Some(&cache), &mut sig, mode)
        .unwrap();
    assert_eq!(st.step(&mut *plat, &msg, &mut sig), Ok(Step::More));
    assert_eq!(st.finish(&mut *plat, &mut sig), 0);
    assert_eq!(plat.state.fault_count(), 1, "early finish: counted");
}

/// fault-store: detections add up across reboots (reset clears only the RAM
/// count), signing is refused at the persistent limit, and a wipe (the
/// store reset) allows it again.
#[test]
fn fault_store() {
    if !config::FAULT_STORE || !config::HAVE_REDUNDANT {
        return;
    }
    let fb = FaultBackend::new(FAULT_INNER);
    let p = FAULT_SET;
    let (key, good, calls) = setup(&fb);
    let s = seed();
    let mut sig = vec![0u8; good.len()];
    let mut plat = Mock::new();
    let mut boots = 0;
    while plat.store < config::FAULT_LIMIT_PERSISTENT && boots < 4 * config::FAULT_LIMIT_PERSISTENT
    {
        plat.state.reset(); // a reboot: the RAM count is gone
        // A quarter in: pass 1's FORS trees, caught by pass 2.
        fb.arm(calls / 4);
        let r = trezor_slh::sign_checked(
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
        fb.arm(u64::MAX);
        assert!(r.is_err() || config::RANDOM_DELAYS);
        boots += 1;
    }
    plat.state.reset();
    assert!(
        plat.store >= config::FAULT_LIMIT_PERSISTENT
            && (boots <= config::FAULT_LIMIT_PERSISTENT || config::RANDOM_DELAYS)
    );
    let r = trezor_slh::sign_checked(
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
    assert_eq!(r, Err(Error::Locked));
    plat.store = 0; // a wipe
    let r = trezor_slh::sign_checked(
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
    assert_eq!(r, Ok(good.len()));
}

/// Part orders drawn for a tree of 2^h leaves (cut 2^5 at a time).
fn tree_frames(h: u32) -> u32 {
    if h <= 5 {
        1
    } else {
        1 + 32 * tree_frames(h - 5)
    }
}

/// A fault on a shuffled order: the draw's reduction skipped, or an index
/// out of range or repeated, in either pass, for FORS trees, WOTS chains
/// and layer trees, or a chain stride sharing a factor with len. Each must
/// be refused and counted, with nothing written past the signature.
#[test]
fn order_faults() {
    let any = config::SHUFFLE_FORS
        || config::SHUFFLE_WOTS
        || config::SHUFFLE_LEAVES
        || config::SHUFFLE_CHAINS;
    if !any {
        return;
    }
    let fb = FaultBackend::new(FAULT_INNER);
    let p = FAULT_SET;
    let s = seed();
    let key = trezor_slh::keygen(p, &fb, &s, None).unwrap();
    let len = p.sig_bytes();
    const GUARD: usize = 4096;
    // kind 0: the first draw unreduced; 1 a FORS order, 2 a WOTS order, 3 a
    // layer tree's part order, 4 a leaf's chain stride, 5 a FORS tree's
    // order of subtrees. fault 1: an index
    // out of range; 2: one repeated; 3 (FORS): the last tree, k - 1, first
    // and second in the order, so the pass's second unit must be the
    // refused one: the tree's own bit of the set of trees done (bit 32 of
    // SLH-DSA-*-128f's), not another tree's.
    let cases: [(u32, u32, bool, bool); 25] = [
        (0, 0, false, false),
        (1, 1, false, false),
        (1, 1, true, false),
        (1, 2, false, false),
        (1, 2, true, false),
        (1, 3, false, false),
        (1, 3, true, false),
        (2, 1, false, false),
        (2, 1, true, false),
        (2, 2, false, false),
        (2, 2, true, false),
        (2, 1, false, true),
        (2, 2, false, true),
        (3, 1, false, false),
        (3, 1, true, false),
        (3, 2, false, false),
        (3, 2, true, false),
        (3, 1, false, true),
        (4, 0, false, false),
        (4, 0, true, false),
        (5, 1, false, false),
        (5, 1, true, false),
        (5, 2, false, false),
        (5, 2, true, false),
        (5, 1, false, true),
    ];
    let d = u32::from(p.d);
    let frames: u32 = (0..p.d as usize)
        .map(|j| tree_frames(u32::from(p.live[j])))
        .sum();
    let leaves: u32 = (0..p.d as usize).map(|j| 1u32 << p.live[j]).sum();
    for (kind, fault, second, plain) in cases {
        let off = (kind == 1 && !config::SHUFFLE_FORS)
            || (kind == 2 && !config::SHUFFLE_WOTS)
            // Per step, a redundant layer's chains run one per part: no
            // WOTS order is drawn (the C's case list fails here).
            || (kind == 2 && !plain && config::REDUNDANT_PER_STEP)
            || (kind == 3 && !config::SHUFFLE_LEAVES)
            || (kind == 4 && !config::SHUFFLE_CHAINS)
            || (kind == 5 && !config::SHUFFLE_SUBTREES)
            || (!plain && !config::HAVE_REDUNDANT)
            || (plain && config::REQUIRE_REDUNDANT);
        if off {
            continue;
        }
        let mut plat = Mock::new();
        let h = &mut plat.state.hooks;
        h.draw_raw = kind == 0;
        h.order = if kind == 4 { 0 } else { kind };
        h.order_at = match (second, kind) {
            (false, _) => 1,
            (true, 1) => 2,
            // Pass-1 hash: the first pass signs its chains part by part,
            // so the second pass draws the first WOTS order.
            (true, 2) if config::WHOLE_PASS1_HASH => 1,
            (true, 2) => d + 1,
            // A FORS tree draws one order of subtrees a pass.
            (true, 5) => u32::from(p.k) + 1,
            _ => frames + 1,
        };
        h.stride_at = match (kind, second) {
            (4, false) => 1,
            (4, true) => leaves + 1,
            _ => 0,
        };
        if kind == 4 {
            h.order_at = 0;
        }
        h.order_fault = fault;
        let mut sig = vec![0u8; len + GUARD];
        sig[len..].fill(0xa5);
        let mode = if plain {
            Steps::FORS_TREES
        } else {
            Steps::FORS_TREES | Steps::REDUNDANT
        };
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
            |_, _, _| {},
        );
        let h = &plat.state.hooks;
        let fired = match kind {
            0 => !h.draw_raw,
            4 => h.stride_at == 0,
            _ => h.order_at == 0,
        };
        let guard = sig[len..].iter().all(|&x| x == 0xa5);
        let what = format!("kind {kind} fault {fault} second {second} plain {plain}");
        assert!(fired, "{what}: fault not injected");
        assert!(r.last.is_err() && r.len == 0, "{what}: not refused");
        if fault == 3 {
            // The step that draws the last tree again, no other.
            let at = if second { u32::from(p.k) + d + 2 } else { 2 };
            assert_eq!(r.steps, at, "{what}: refused at another unit");
        }
        assert!(plat.state.fault_count() >= 1, "{what}: not counted");
        assert!(guard, "{what}: written past the signature");
    }
}

/// The release path's refusals, each by its own cause, and how each is
/// counted (test_slh_sign.c's release_checks_test): a copy that differs
/// from what was compared (hook 8), a unit of the second pass that differs
/// from the first's, a first-pass digest over fewer bytes than the unit's
/// (hook 16), and (the per-root mode, without `count-refusals`) a message
/// changed between the passes, refused and not counted.
#[test]
fn release_checks() {
    if !config::HAVE_REDUNDANT || !(config::WHOLE_UNIT_CHECK || config::REDUNDANT_PER_STEP) {
        return;
    }
    let fb = FaultBackend::new(FAULT_INNER);
    let p = FAULT_SET;
    let (key, good, calls) = setup(&fb);
    let s = seed();
    let mode = Steps::FORS_TREES | Steps::REDUNDANT;
    // (what, hook, a hash fault in the second pass, the message changed,
    // detections counted)
    let mut cases = vec![("the second pass's unit differs", 0, true, false, 1)];
    // The copy check refuses a copy changed after it was made at once;
    // without it (harden-copy off) only the final verification does, when
    // the session ends.
    if config::HARDEN_COPY || config::FINAL_VERIFY {
        // Without the copy check the final check's caller test finds the
        // released unit changed (hardening.md H6): refused, uncounted.
        let want = u32::from(config::HARDEN_COPY || config::COUNT_REFUSALS);
        cases.push(("the released copy differs", 8, false, false, want));
    }
    if config::WHOLE_UNIT_CHECK {
        cases.push(("a digest over fewer bytes", 16, false, false, 1));
        if !config::COUNT_REFUSALS {
            cases.push(("the message changed between the passes", 0, false, true, 0));
        }
    }
    // A unit changed after every check of it (the block route's result): in
    // the caller's buffer until the session ends, refused then by the final
    // verification; looked at when the session ends.
    if config::FINAL_VERIFY {
        // Changed after every check (the block route's result, or the
        // caller changing its buffer: the signer cannot tell them apart):
        // refused before the final verification, uncounted (hardening.md H6),
        // nothing released; counted where every refusal counts.
        cases.push((
            "a released unit changed past its checks",
            32,
            false,
            false,
            u32::from(config::COUNT_REFUSALS),
        ));
    }
    for (what, skip, fault2, change, want) in cases {
        // Masked, the buffer is a one-time pad until the release.
        let at_end = skip == 32 || (skip == 8 && !config::HARDEN_COPY) || config::MASK_OUTPUT;
        let mut sig = vec![0u8; good.len()];
        let mut plat = Mock::new();
        plat.state.hooks.skip = skip;
        // (Per step the passes interleave: halfway is in either.)
        fb.arm(if !fault2 {
            u64::MAX
        } else if config::REDUNDANT_PER_STEP {
            calls
        } else {
            calls + calls / 2
        });
        let mut msg = MSG.to_vec();
        let mut seen = 0;
        let mut last = None;
        let mut s_ = trezor_slh::SignSession::new(p, &fb);
        let begun = s_.begin(&mut *plat, &key, &msg, Some(&s[..16]), None, &mut sig, mode);
        // A pass: a step per FORS tree, then per layer.
        let pass_steps = usize::from(p.k) + usize::from(p.d);
        let mut n = 0;
        if begun.is_ok() {
            loop {
                n += 1;
                // Before the first pass's last step, which derives the
                // second pass's digest from the message it is given.
                if change && n == pass_steps {
                    msg[0] ^= 1;
                }
                let r = s_.step(&mut *plat, &msg, &mut sig);
                if !at_end {
                    seen = seen.max(classify(p, &sig, &good, &plat));
                }
                if r != Ok(Step::More) {
                    last = Some(r);
                    break;
                }
            }
        }
        let len = s_.finish(&mut *plat, &mut sig);
        if at_end {
            seen = classify(p, &sig, &good, &plat);
        }
        fb.disarm();
        let refused = matches!(last, Some(Err(_))) && len == 0;
        let hit = skip == 0 || plat.state.hooks.hits & skip != 0;
        assert!(hit, "{what}: the hook did not act");
        assert!(refused, "{what}: not refused ({last:?}, {len})");
        assert_eq!(seen, 0, "{what}: faulty bytes released");
        assert_eq!(plat.state.fault_count(), want, "{what}: counted");
    }
}

/// The masked release (`mask-output`, hardening.md H1): until the last step the
/// caller's buffer is a one-time pad (no more bytes agree with the
/// signature than chance); an aborted session leaves it so; a faulty
/// signature whose refusal is skipped is released as noise, not as the
/// faulty signature; a signature that verifies is released whole.
#[test]
fn masked_release() {
    if !config::MASK_OUTPUT {
        return;
    }
    let p = &FAULT_SET;
    let b: &dyn Backend = &Sha2;
    let key = trezor_slh::keygen(p, b, &seed(), None).unwrap();
    let s = seed();
    let mut good = vec![0u8; p.sig_bytes()];
    let len = common::sign1(
        p,
        b,
        &mut Mock::new(),
        &key,
        MSG,
        Some(&s[..16]),
        None,
        &mut good,
    )
    .unwrap();
    let agreeing = |a: &[u8]| a.iter().zip(good.iter()).filter(|(x, y)| x == y).count();
    // At most 4 % of the bytes agree by chance (1/256 expected).
    let chance = len / 25;
    for how in 0..3 {
        let mut sig = vec![0u8; len];
        let mut plat = Mock::new();
        if how == 2 {
            plat.state.hooks.skip = 32 | 64; // a unit changed, refusal skipped
        }
        let mut st = trezor_slh::SignSession::new(p, b);
        st.begin(
            &mut *plat,
            &key,
            MSG,
            Some(&s[..16]),
            None,
            &mut sig,
            Steps::REDUNDANT,
        )
        .unwrap();
        let steps = 2 * (usize::from(p.k) + usize::from(p.d));
        let mut k = 0;
        loop {
            if how == 1 && k == steps / 2 {
                break;
            }
            if k + 1 < steps {
                assert!(agreeing(&sig) <= chance, "step {k}: the buffer is readable");
            }
            let r = st.step(&mut *plat, MSG, &mut sig);
            k += 1;
            if r != Ok(Step::More) {
                break;
            }
        }
        match how {
            0 => {
                assert_eq!(st.finish(&mut *plat, &mut sig), len);
                assert_eq!(sig, good, "a good signature released whole");
            }
            1 => {
                st.abort(&mut *plat, &mut sig);
                assert!(agreeing(&sig) <= chance, "readable after an abort");
            }
            _ => {
                assert_eq!(st.finish(&mut *plat, &mut sig), 0);
                assert_ne!(plat.state.hooks.hits & 64, 0, "the refusal was not skipped");
                assert!(agreeing(&sig) <= chance, "a faulty signature released");
            }
        }
    }
}

/// What gates the release (hardening.md H1, H2, H5), each case a stepped
/// signature whose caller reads its buffer after the last step (the C's
/// `release_gate_test`):
///   a. R faulted (hook 128) and the final check's refusal skipped (64):
///      the release key takes R's difference, so the buffer is noise;
///   b. R faulted and the store of pass 2's derivation skipped (512):
///      `r_diff` starts as a difference, refused and counted;
///   c. R faulted and a corrected memory error (flag 1): the two terms used
///      to cancel in the verdict's sum; refused, counted, noise;
///   d. the verification skipped (1024): refused, counted once, noise;
///   e. the caller changes R in its buffer during the switch step only and
///      puts it back: not a fault, the signature released;
///   f. a memory error and later a caller's change: counted (a memory
///      error is never the caller's), refused;
///   g. a corrected memory error in the last step, raised after the final
///      check's first read: refused and counted, not only a spoiled token;
///      the last step itself refuses (without `e |= me2` the check passed,
///      the token alone was spoiled).
#[test]
fn release_gate() {
    if !(config::MASK_OUTPUT && config::R_TWICE && config::MEMORY_CHECK) || config::COUNT_REFUSALS {
        return;
    }
    let p = &FAULT_SET;
    let b: &dyn Backend = &Sha2;
    let key = trezor_slh::keygen(p, b, &seed(), None).unwrap();
    let s = seed();
    let len = p.sig_bytes();
    let pass = usize::from(p.k) + usize::from(p.d);
    // (case, hooks, ECC window and flags, released, counted)
    let cases: [(char, u32, Option<u32>, u32, bool, u32); 7] = [
        ('a', 128 | 64, None, 0, false, 1),
        ('b', 128 | 512, None, 0, false, 1),
        ('c', 128, Some(5), 1, false, 1),
        ('d', 1024, None, 0, false, 1),
        ('e', 0, None, 0, true, 0),
        ('f', 0, Some(5), 2, false, 1),
        ('g', 0, None, 1, false, 1),
    ];
    for (how, skip, ecc_in, ecc_val, released, counted) in cases {
        let mut sig = vec![0u8; len];
        let mut plat = Mock::new();
        plat.state.hooks.skip = skip;
        plat.ecc_in = ecc_in;
        plat.ecc_val = ecc_val;
        if how == 'g' {
            plat.ecc_late = Some(2 * pass as u32); // the last step's window
        }
        let mut st = trezor_slh::SignSession::new(p, b);
        st.begin(
            &mut *plat,
            &key,
            MSG,
            Some(&s[..16]),
            None,
            &mut sig,
            Steps::REDUNDANT,
        )
        .unwrap();
        let mut k = 0;
        let last = loop {
            let switching = k + 1 == pass;
            let saved = sig[0];
            if how == 'e' && switching {
                sig[0] ^= 0x55;
            }
            if how == 'f' && k + 2 == 2 * pass {
                sig[1] ^= 1; // kept changed
            }
            let r = st.step(&mut *plat, MSG, &mut sig);
            if how == 'e' && switching {
                sig[0] = saved;
            }
            k += 1;
            if r != Ok(Step::More) {
                break r;
            }
        };
        if how == 'g' {
            assert!(last.is_err(), "case g: the last step did not refuse");
        }
        plat.ecc_in = None;
        plat.ecc_late = None;
        let verifies = trezor_slh::verify(
            p,
            b,
            &key.pk_seed[..usize::from(p.n)],
            &key.pk_root[..usize::from(p.n)],
            MSG,
            &sig,
        );
        let l = st.finish(&mut *plat, &mut sig);
        assert_eq!(
            plat.state.hooks.hits & skip,
            skip,
            "case {how}: hooks not hit"
        );
        assert_eq!(
            (l == len, verifies, plat.state.fault_count()),
            (released, released, counted),
            "case {how}: (released, buffer verifies, counted)"
        );
    }
}

/// The top unit (hardening.md H21, route C): its root computed wrong (hook
/// 2048) with a top cache checked at begin and unchanged is a fault,
/// counted (a pass-1 top refusal was never counted: free tries); a wrong
/// cache at begin is the caller's, refused there uncounted.
#[test]
fn top_unit_counted() {
    if !config::HAVE_REDUNDANT || !config::WHOLE_UNIT_CHECK {
        return;
    }
    let p = &FAULT_SET;
    let b: &dyn Backend = &Sha2;
    let mut cache = vec![0u8; p.top_cache_bytes()];
    let key = trezor_slh::keygen(p, b, &seed(), Some(&mut cache)).unwrap();
    let s = seed();
    let mut sig = vec![0u8; p.sig_bytes()];
    let mut plat = Mock::new();
    plat.state.hooks.skip = 2048;
    let r = trezor_slh::sign_checked(
        p,
        b,
        &mut *plat,
        SignMode::Redundant,
        &key,
        MSG,
        Some(&s[..16]),
        Some(&cache),
        &mut sig,
    );
    assert_ne!(plat.state.hooks.hits & 2048, 0, "the hook did not act");
    assert!(r.is_err(), "a wrong top root released");
    assert_eq!(
        plat.state.fault_count(),
        1,
        "a wrong top root not counted once"
    );
    cache[0] ^= 1;
    let mut plat = Mock::new();
    let r = trezor_slh::sign_checked(
        p,
        b,
        &mut *plat,
        SignMode::Redundant,
        &key,
        MSG,
        Some(&s[..16]),
        Some(&cache),
        &mut sig,
    );
    assert!(r.is_err(), "a wrong cache signed");
    assert_eq!(
        plat.state.fault_count(),
        0,
        "a wrong cache at begin counted"
    );
}

/// hardening.md H2: the first derivation of R skipped (R a constant, the
/// poison's). With `r-twice` pass 2's derivation differs: refused and
/// counted. Without it the signature is valid and released: the gap.
#[test]
fn r_twice() {
    if !config::HAVE_REDUNDANT || config::REDUNDANT_PER_STEP || !config::HAVE_VERIFY {
        return;
    }
    let p = &FAULT_SET;
    let b: &dyn Backend = &Sha2;
    let key = trezor_slh::keygen(p, b, &seed(), None).unwrap();
    let s = seed();
    let mut sig = vec![0u8; p.sig_bytes()];
    let mut plat = Mock::new();
    plat.state.hooks.skip = 128;
    let r = trezor_slh::sign_checked(
        p,
        b,
        &mut *plat,
        SignMode::Redundant,
        &key,
        MSG,
        Some(&s[..16]),
        None,
        &mut sig,
    );
    assert_ne!(
        plat.state.hooks.hits & 128,
        0,
        "the derivation was not skipped"
    );
    if config::R_TWICE {
        assert!(r.is_err(), "a skipped derivation of R released");
        assert_eq!(plat.state.fault_count(), 1, "not counted");
    } else {
        let len = r.expect("released");
        assert!(trezor_slh::verify(
            p,
            b,
            &key.pk_seed[..usize::from(p.n)],
            &key.pk_root[..usize::from(p.n)],
            MSG,
            &sig[..len]
        ));
    }
}

/// hardening.md H28 (gaps.md G33; G29, route F), each case a redundant
/// signature:
///   a. the message's absorption skipped in the first two derivations of R
///      (hooks 16384 and 32768: the same skip at begin and at the switch to
///      pass 2): they agree on an R that does not depend on the message.
///      With `r-thrice` the final check's derivation differs: refused,
///      counted once. Without it the signature is released and verifies;
///   b. skipped in all three (and 65536): released, the measure's limit;
///   c. Bonsai: pass 1's search passes over its first acceptable candidate
///      (hook 131072), one fault. Pass 2's derivation and the final check's
///      each replay the search (they took pass 1's candidate before: a valid
///      signature under the next one, uncounted): refused, counted once.
#[test]
fn r_thrice() {
    if !config::R_TWICE || !config::HAVE_VERIFY {
        return;
    }
    let sets: Vec<(&str, &Params, &dyn Backend)> = vec![
        ("the fault set", FAULT_SET, &Sha2),
        #[cfg(feature = "bonsai")]
        ("Bonsai", &trezor_slh::PARAMS_BONSAI, &trezor_slh::Blake2),
    ];
    const TWO: u32 = 16384 | 32768;
    const ALL: u32 = TWO | 65536;
    for (name, p, b) in sets {
        let n = usize::from(p.n);
        let ks: Vec<u8> = (0..2 * p.sk_bytes() + n)
            .map(|i| (i * 13 + 5) as u8)
            .collect();
        let key = trezor_slh::keygen(p, b, &ks, None).unwrap();
        // (released and verifying, counted, the hooks that acted)
        let run = |skip: u32| -> (bool, u32, u32) {
            let mut sig = vec![0u8; p.sig_bytes()];
            let mut plat = Mock::new();
            plat.state.hooks.skip = skip;
            let r = trezor_slh::sign_checked(
                p,
                b,
                &mut *plat,
                SignMode::Redundant,
                &key,
                MSG,
                Some(&ks[..n]),
                None,
                &mut sig,
            );
            let good = r.is_ok_and(|len| {
                trezor_slh::verify(p, b, &key.pk_seed[..n], &key.pk_root[..n], MSG, &sig[..len])
            });
            (good, plat.state.fault_count(), plat.state.hooks.hits)
        };
        let (good, counted, hits) = run(TWO);
        println!(
            "{name}, R's message skipped in two derivations: {}, {counted} counted",
            if good { "released" } else { "refused" }
        );
        assert_eq!(hits & TWO, TWO, "{name}: the hooks");
        if config::R_THRICE {
            assert!(!good, "{name}: an R without the message released");
            assert_eq!(counted, 1, "{name}: not counted once");
            let (good, counted, hits) = run(ALL);
            println!(
                "{name}, skipped in all three: {}",
                if good {
                    "released (the limit)"
                } else {
                    "refused"
                }
            );
            assert_eq!(hits & ALL, ALL, "{name}: the hooks");
            assert!(good && counted == 0, "{name}: three alike not released");
        } else {
            assert!(good && counted == 0, "{name}: refused without r-thrice");
        }
        if name == "Bonsai" {
            let (good, counted, _) = run(0);
            assert!(good && counted == 0, "Bonsai: a plain signature");
            let (good, counted, hits) = run(131072);
            println!(
                "Bonsai, pass 1's first acceptable R passed over: {}, {counted} counted",
                if good { "released" } else { "refused" }
            );
            assert_ne!(hits & 131072, 0, "Bonsai: the hook");
            // Pass 2's derivation replays the search: refused whatever
            // `r-thrice`.
            assert!(!good, "Bonsai: a later candidate released");
            assert_eq!(counted, 1, "Bonsai: not counted once");
        }
    }
}

/// The second pass's draw of the FORS order skipped (hook 524288): the
/// session still held pass 1's order, a valid one, and pass 2 built its
/// trees in it, so the same fault at the same moment of both passes met the
/// same tree every time. The order is poisoned before each draw: left
/// undrawn it names no tree, refused and counted at the first FORS unit.
#[test]
fn fors_redraw() {
    if !config::SHUFFLE_FORS || !config::HAVE_REDUNDANT || config::REDUNDANT_PER_STEP {
        return;
    }
    let p = FAULT_SET;
    let b: &dyn Backend = &Sha2;
    let s = seed();
    let key = trezor_slh::keygen(p, b, &s, None).unwrap();
    let mut sig = vec![0u8; p.sig_bytes()];
    let mut plat = Mock::new();
    plat.state.hooks.skip = 524288;
    let r = trezor_slh::sign_checked(
        p,
        b,
        &mut *plat,
        SignMode::Redundant,
        &key,
        MSG,
        Some(&s[..16]),
        None,
        &mut sig,
    );
    assert_ne!(
        plat.state.hooks.hits & 524288,
        0,
        "the draw was not skipped"
    );
    assert!(r.is_err(), "signed in pass 1's order");
    assert_eq!(plat.state.fault_count(), 1, "not counted once");
}

/// hardening.md H3: the lockout is read again as a word at begin and at every
/// step. A locked signer whose begin branch is skipped still refuses; a
/// session whose step finds the lockout reached (another signature's
/// detections between its steps) ends, uncounted.
#[test]
fn lockout_read_again() {
    if !config::HARDEN_LOCKOUT || !config::HAVE_REDUNDANT || config::REDUNDANT_PER_STEP {
        return;
    }
    let fb = FaultBackend::new(FAULT_INNER);
    let (key, good, calls) = setup(&fb);
    let p = FAULT_SET;
    let s = seed();
    let mut plat = Mock::new();
    let mut other = vec![0u8; good.len()];
    let mut faulted = |plat: &mut Mock| {
        fb.arm(calls / 4);
        let _ = trezor_slh::sign_checked(
            p,
            &fb,
            &mut *plat,
            SignMode::Redundant,
            &key,
            MSG,
            Some(&s[..16]),
            None,
            &mut other,
        );
        fb.disarm();
    };
    for _ in 0..16 {
        if plat.state.fault_count() >= config::FAULT_LIMIT - 1 {
            break;
        }
        faulted(&mut plat);
    }
    let mut sig = vec![0u8; good.len()];
    let mut st = trezor_slh::SignSession::new(p, &fb);
    st.begin(
        &mut *plat,
        &key,
        MSG,
        Some(&s[..16]),
        None,
        &mut sig,
        Steps::REDUNDANT,
    )
    .unwrap();
    assert_eq!(st.step(&mut *plat, MSG, &mut sig), Ok(Step::More));
    faulted(&mut plat);
    let at_limit = plat.state.fault_count();
    assert!(at_limit >= config::FAULT_LIMIT);
    assert!(
        st.step(&mut *plat, MSG, &mut sig).is_err(),
        "a locked session continued"
    );
    assert_eq!(
        plat.state.fault_count(),
        at_limit,
        "the lockout's refusal counted"
    );
    plat.state.hooks.skip = 256;
    assert!(
        st.begin(
            &mut *plat,
            &key,
            MSG,
            Some(&s[..16]),
            None,
            &mut sig,
            Steps::REDUNDANT
        )
        .is_err(),
        "the begin branch skipped: unlocked"
    );
    assert_ne!(plat.state.hooks.hits & 256, 0, "the branch was not skipped");
}

/// hardening.md H4, H6, H7: what the caller changes is told before the work that
/// could be faulted, and refused uncounted; a mismatch after that counts. A
/// message changed after the pass switch does not excuse a pass-2 fault; a
/// buffer swapped between steps and a top cache swapped between the passes
/// are refused uncounted.
#[test]
fn caller_changes() {
    if !config::HAVE_REDUNDANT
        || !config::WHOLE_UNIT_CHECK
        || config::REDUNDANT_PER_STEP
        || config::COUNT_REFUSALS
    {
        return;
    }
    let fb = FaultBackend::new(FAULT_INNER);
    let (_, good, calls) = setup(&fb);
    let p = FAULT_SET;
    let s = seed();
    let mut cache = vec![0u8; p.top_cache_bytes()];
    let key = trezor_slh::keygen(p, &fb, &s, Some(&mut cache)).unwrap();
    let mut cache2 = cache.clone();
    cache2[0] ^= 1;
    let pass_steps = usize::from(p.k) + usize::from(p.d);
    for how in 0..3 {
        let mut plat = Mock::new();
        let mut sig = vec![0u8; good.len()];
        let mut sig2 = vec![0u8; good.len()];
        let mut msg = MSG.to_vec();
        fb.arm(if how == 0 {
            calls + calls / 2
        } else {
            u64::MAX
        });
        let mut st = trezor_slh::SignSession::new(p, &fb);
        let tc = if how == 2 { Some(&cache[..]) } else { None };
        st.begin(
            &mut *plat,
            &key,
            &msg,
            Some(&s[..16]),
            tc,
            &mut sig,
            Steps::REDUNDANT,
        )
        .unwrap();
        let mut k = 0;
        let mut swapped = false;
        let last = loop {
            if how == 0 && k == pass_steps + 1 {
                msg[0] ^= 1; // after the switch
            }
            if how == 1 && k == pass_steps + 2 {
                sig2.copy_from_slice(&sig);
                sig2[2] ^= 1; // the new buffer differs in what was released (R)
                swapped = true;
            }
            if how == 2 && k == pass_steps {
                st.set_top_cache(&cache2);
            }
            let r = if swapped {
                st.step(&mut *plat, &msg, &mut sig2)
            } else {
                st.step(&mut *plat, &msg, &mut sig)
            };
            k += 1;
            if r != Ok(Step::More) {
                break r;
            }
        };
        fb.disarm();
        let len = st.finish(&mut *plat, &mut sig);
        assert!(last.is_err() && len == 0, "case {how}: not refused");
        let want = u32::from(how == 0);
        assert_eq!(plat.state.fault_count(), want, "case {how}: counted");
    }
}

/// hardening.md H24, the parameter set (test_slh_sign.c's params_test): a
/// changed copy of a set is not admissible (keygen refuses it, a key cannot
/// be bound to it), an exact copy is the same set; signing under a set
/// other than the key's is refused and counted.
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
        k.bind(&lower, &Sha2).is_err(),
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
    #[cfg(feature = "shrincs")]
    {
        let s = &trezor_slh::PARAMS_SHRINCS;
        let mut sig = vec![0u8; s.sig_bytes()];
        let mut plat = Mock::new();
        let r = trezor_slh::sign_checked(
            s,
            &Sha2,
            &mut *plat,
            mode,
            &key,
            b"parameter set",
            Some(&ks[..16]),
            None,
            &mut sig,
        );
        println!(
            "another set than the key's: {r:?}, {} counted",
            plat.state.fault_count()
        );
        assert!(r.is_err(), "signed under another set than the key's");
        assert_eq!(plat.state.fault_count(), 1, "not counted");
    }
}

/// hardening.md H26, the mask key (test_slh_sign.c's mask_key_test): a
/// session whose draw is skipped (skip 4096) or whose seed is not absorbed
/// in one of the two derivations (skip 8192), or whose keystream key K_m
/// is left underived (skip 262144), is refused at begin and counted; a
/// normal session after them begins.
#[test]
fn mask_key() {
    if !(config::HAVE_REDUNDANT && config::MASK_OUTPUT) {
        return;
    }
    let p = FAULT_SET;
    let ks: Vec<u8> = (0..2 * p.sk_bytes() + usize::from(p.n))
        .map(|i| (i * 9 + 2) as u8)
        .collect();
    let key = trezor_slh::keygen(p, &Sha2, &ks, None).unwrap();
    let mut sig = vec![0u8; p.sig_bytes()];
    for (skip, what) in [
        (4096, "the draw skipped"),
        (8192, "the seed not absorbed"),
        (262144, "the keystream's key not derived"),
    ] {
        let mut plat = Mock::new();
        plat.state.hooks.skip = skip;
        let mut s = trezor_slh::SignSession::new(p, &Sha2);
        let r = s.begin(
            &mut *plat,
            &key,
            b"mask key",
            Some(&ks[..16]),
            None,
            &mut sig,
            Steps::REDUNDANT,
        );
        plat.state.hooks.skip = 0;
        println!(
            "mask key, {what}: {r:?}, {} counted",
            plat.state.fault_count()
        );
        assert_ne!(plat.state.hooks.hits & skip, 0, "{what}: hook");
        assert!(r.is_err(), "{what}: begun");
        assert_eq!(plat.state.fault_count(), 1, "{what}: not counted once");
    }
    let mut plat = Mock::new();
    let mut s = trezor_slh::SignSession::new(p, &Sha2);
    let r = s.begin(
        &mut *plat,
        &key,
        b"mask key",
        Some(&ks[..16]),
        None,
        &mut sig,
        Steps::REDUNDANT,
    );
    assert!(r.is_ok(), "a normal session: {r:?}");
}

/// hardening.md H33, the backend (test_slh_sign.c's params_test): a key
/// made on SHA-2 is refused and counted when signed on SHAKE, another
/// function family; the family is the key's, so a backend that names
/// another one is refused too.
#[test]
fn backend_family() {
    if !config::HAVE_REDUNDANT {
        return;
    }
    let p = &trezor_slh::PARAMS_128S;
    let ks: Vec<u8> = (0..48).map(|i| (i * 3 + 7) as u8).collect();
    let key = trezor_slh::keygen(p, &Sha2, &ks, None).unwrap();
    let mut sig = vec![0u8; p.sig_bytes()];
    #[cfg(feature = "shake")]
    {
        let mut plat = Mock::new();
        let r = trezor_slh::sign_checked(
            p,
            &trezor_slh::Shake,
            &mut *plat,
            SignMode::Redundant,
            &key,
            b"backend",
            Some(&ks[..16]),
            None,
            &mut sig,
        );
        assert!(r.is_err(), "signed on another family than the key's");
        assert_eq!(plat.state.fault_count(), 1, "not counted");
    }
    let mut plat = Mock::new();
    let r = trezor_slh::sign_checked(
        p,
        &Sha2,
        &mut *plat,
        SignMode::Redundant,
        &key,
        b"backend",
        Some(&ks[..16]),
        None,
        &mut sig,
    );
    assert!(r.is_ok(), "the key's own family: {r:?}");
}
