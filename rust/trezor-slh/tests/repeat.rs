//! The same fault in every computation of a signature (both passes and the
//! final verification), as a fault whose result depends only on its inputs
//! repeats (test_slh_sign.c's repeat_fault_test;
//! docs/core/misc/slh-countermeasures/attacks.md): the first nonzero
//! checksum digit left 0 (a chain value below the signed one), layer 1's
//! leaf left 0 (the key signs a foreign root). The passes agree and the
//! verifier follows them; the digits and positions read a second way
//! (core.rs digits_diff, positions_diff) must refuse it. Its own test
//! binary: the hook is a global.

mod common;
use std::sync::atomic::Ordering::Relaxed;

use common::{FAULT_INNER, FAULT_SET, FaultBackend, Mock, stepped};
use trezor_slh::{Steps, TEST_REPEAT, TEST_REPEAT_HITS, config};

const MSG: &[u8] = b"SPHINCS-family benchmark message\0";

#[test]
fn repeated_faults() {
    if !config::HAVE_REDUNDANT || !config::WHOLE_UNIT_CHECK || !config::DECODE_TWICE {
        return;
    }
    let fb = FaultBackend::new(FAULT_INNER);
    let p = FAULT_SET;
    let s: Vec<u8> = (0..48).map(|i| (i * 13 + 5) as u8).collect();
    let key = trezor_slh::keygen(p, &fb, &s, None).unwrap();
    fb.arm(u64::MAX);
    for (what, bit) in [("a checksum digit left 0", 1), ("layer 1's leaf left 0", 2)] {
        TEST_REPEAT.store(bit, Relaxed);
        TEST_REPEAT_HITS.store(0, Relaxed);
        let mut sig = vec![0u8; p.sig_bytes()];
        let mut plat = Mock::new();
        let r = stepped(
            p,
            &fb,
            &mut plat,
            &key,
            MSG,
            Some(&s[..16]),
            None,
            &mut sig,
            Steps::FORS_TREES | Steps::REDUNDANT,
            |_, _, _| {},
        );
        TEST_REPEAT.store(0, Relaxed);
        let hit = TEST_REPEAT_HITS.load(Relaxed) & bit != 0;
        let counted = plat.state.fault_count();
        println!(
            "repeated fault ({what}): {}, {} counted",
            if r.len == 0 { "refused" } else { "NOT REFUSED" },
            counted
        );
        assert!(hit, "{what}: the hook did not act");
        assert_eq!(r.len, 0, "{what}: released");
        assert!(
            sig.iter().all(|&x| x == 0),
            "{what}: bytes left in the buffer"
        );
        assert!(counted >= 1, "{what}: not counted");
    }
    // WOTS+C (a small pruned set): an accepted encoding whose digits read a
    // second way differ is a fault, refused and counted, as in the C; the
    // next counter was tried instead, so the fault ended as a signature at
    // another counter or, here, as grinding that gave up, uncounted. In
    // this test, not a test of its own: the hook is a global.
    let mut height = [0; trezor_slh::MAX_D];
    let mut live = [0; trezor_slh::MAX_D];
    height[..3].copy_from_slice(&[3, 4, 5]);
    live[..3].copy_from_slice(&[3, 3, 3]);
    let p = trezor_slh::Params {
        name: "tiny",
        n: 16,
        d: 3,
        height,
        live,
        wots: trezor_slh::WotsParams {
            len: 32,
            w: 16,
            bulk: false,
            start: 0,
            stride: 0,
        },
        wotsc_sum: 240,
        wotsc_zero: 0,
        k: 5,
        a: 4,
        sk_len: 0,
        msg_mode: trezor_slh::MsgMode::Default,
    };
    if !p.is_valid() {
        return; // no WOTS+C or pruning in this build
    }
    trezor_slh::test_admit(&p); // the test's own set (hardening.md H24)
    let b = &trezor_slh::Sha2;
    let key = trezor_slh::keygen(&p, b, &s[..48], None).unwrap();
    TEST_REPEAT.store(4, Relaxed);
    TEST_REPEAT_HITS.store(0, Relaxed);
    let mut sig = vec![0u8; p.sig_bytes()];
    let mut plat = Mock::new();
    let r = trezor_slh::sign_checked(
        &p,
        b,
        &mut *plat,
        trezor_slh::SignMode::Redundant,
        &key,
        MSG,
        Some(&s[..16]),
        None,
        &mut sig,
    );
    TEST_REPEAT.store(0, Relaxed);
    assert_ne!(
        TEST_REPEAT_HITS.load(Relaxed) & 4,
        0,
        "WOTS+C: the hook did not act"
    );
    assert_eq!(
        r,
        Err(trezor_slh::Error::Fault),
        "WOTS+C: a decode difference not refused as a fault"
    );
    assert!(plat.state.fault_count() >= 1, "WOTS+C: not counted");

    // The layer trees (hardening.md H21): route A, the store of the first H call
    // of layer 0's outermost cut level skipped in every computation (bit
    // 8): the parents are written in each pass's random order, so the
    // passes differ; route B, Bonsai's first surrogate derivation wrong in
    // every computation below the top (bit 16): its second derivation
    // differs. Both refused and counted (before: released, nothing counted).
    let routes: [(&str, u32, &trezor_slh::Params, &dyn trezor_slh::Backend); 2] = [
        ("a fixed-point store in the layer tree", 8, FAULT_SET, &fb),
        #[cfg(feature = "bonsai")]
        (
            "a Bonsai surrogate",
            16,
            &trezor_slh::PARAMS_BONSAI,
            &trezor_slh::Blake2,
        ),
        #[cfg(not(feature = "bonsai"))]
        ("a fixed-point store in the layer tree", 8, FAULT_SET, &fb),
    ];
    for (what, bit, p, b) in routes {
        let ks: Vec<u8> = (0..2 * p.sk_bytes() + usize::from(p.n))
            .map(|i| (i * 13 + 5) as u8)
            .collect();
        let key = trezor_slh::keygen(p, b, &ks, None).unwrap();
        if bit == 8 {
            // Route A over 16 messages: the passes skip the same parent only
            // where their random orders put the same one first (1/8 for
            // 128s's 8 parents: the shuffle's limit, gaps.md G31); every
            // refusal counted, the releases about that rate (one sample
            // passed or failed by the RNG stream).
            let (mut released, mut uncounted) = (0, 0);
            for t in 0..16u8 {
                let mut m = MSG.to_vec();
                m[0] ^= t;
                TEST_REPEAT.store(bit, Relaxed);
                TEST_REPEAT_HITS.store(0, Relaxed);
                let mut sig = vec![0u8; p.sig_bytes()];
                let mut plat = Mock::new();
                // Its own RNG stream: a fresh Mock repeats the same one, so
                // every run drew the same orders.
                plat.reseed(0x9E37_79B9 ^ u32::from(t).wrapping_mul(0x0100_0193));
                let r = trezor_slh::sign_checked(
                    p,
                    b,
                    &mut *plat,
                    trezor_slh::SignMode::Redundant,
                    &key,
                    &m,
                    Some(&ks[..usize::from(p.n)]),
                    None,
                    &mut sig,
                );
                TEST_REPEAT.store(0, Relaxed);
                assert_ne!(TEST_REPEAT_HITS.load(Relaxed) & bit, 0, "{what}: the hook");
                if r.is_ok() {
                    released += 1;
                } else if plat.state.fault_count() == 0 {
                    uncounted += 1;
                }
            }
            println!("repeated fault ({what}): {released} of 16 released, {uncounted} uncounted");
            assert_eq!(uncounted, 0, "{what}: a refusal not counted");
            assert!(released <= 6, "{what}: {released} of 16 released");
            continue;
        }
        TEST_REPEAT.store(bit, Relaxed);
        TEST_REPEAT_HITS.store(0, Relaxed);
        let mut sig = vec![0u8; p.sig_bytes()];
        let mut plat = Mock::new();
        let r = trezor_slh::sign_checked(
            p,
            b,
            &mut *plat,
            trezor_slh::SignMode::Redundant,
            &key,
            MSG,
            Some(&ks[..usize::from(p.n)]),
            None,
            &mut sig,
        );
        TEST_REPEAT.store(0, Relaxed);
        println!(
            "repeated fault ({what}): {}, {} counted",
            if r.is_err() { "refused" } else { "RELEASED" },
            plat.state.fault_count()
        );
        assert_ne!(
            TEST_REPEAT_HITS.load(Relaxed) & bit,
            0,
            "{what}: the hook did not act"
        );
        assert!(r.is_err(), "{what}: released");
        assert!(plat.state.fault_count() >= 1, "{what}: not counted");
    }

    // The WOTS+C counter (hardening.md H23): each key's first acceptable counter
    // passed over in every pass (bit 32). The passes agree on a later one
    // and the signature verifies; only the final verification's scan of the
    // lower counters refuses it. Counted.
    if config::WOTSC_FIRST {
        let sets: Vec<(&str, &trezor_slh::Params, &dyn trezor_slh::Backend)> = vec![
            #[cfg(feature = "bonsai")]
            ("Bonsai", &trezor_slh::PARAMS_BONSAI, &trezor_slh::Blake2),
            #[cfg(feature = "leansphincs160")]
            (
                "leanSPHINCS-160",
                &trezor_slh::PARAMS_LEANSPHINCS160,
                &trezor_slh::KeccakC,
            ),
        ];
        for (what, p, b) in sets {
            let ks: Vec<u8> = (0..2 * p.sk_bytes() + usize::from(p.n))
                .map(|i| (i * 7 + 3) as u8)
                .collect();
            let key = trezor_slh::keygen(p, b, &ks, None).unwrap();
            TEST_REPEAT.store(32, Relaxed);
            TEST_REPEAT_HITS.store(0, Relaxed);
            let mut sig = vec![0u8; p.sig_bytes()];
            let mut plat = Mock::new();
            let r = trezor_slh::sign_checked(
                p,
                b,
                &mut *plat,
                trezor_slh::SignMode::Redundant,
                &key,
                MSG,
                Some(&ks[..usize::from(p.n)]),
                None,
                &mut sig,
            );
            TEST_REPEAT.store(0, Relaxed);
            println!(
                "{what}, the first counter passed over in every pass: {}, {} counted",
                if r.is_err() { "refused" } else { "RELEASED" },
                plat.state.fault_count()
            );
            assert_ne!(
                TEST_REPEAT_HITS.load(Relaxed) & 32,
                0,
                "{what}: the hook did not act"
            );
            assert!(r.is_err(), "{what}: released");
            assert!(plat.state.fault_count() >= 1, "{what}: not counted");
            // hardening.md H25: a counter whose digits sum to the target but
            // whose leading bit is set, taken by the search and the verifier
            // alike (bit 64: the zero test skipped); the second decoding
            // refuses it.
            if p.wotsc_zero != 0 {
                TEST_REPEAT.store(64, Relaxed);
                TEST_REPEAT_HITS.store(0, Relaxed);
                let mut plat = Mock::new();
                let r = trezor_slh::sign_checked(
                    p,
                    b,
                    &mut *plat,
                    trezor_slh::SignMode::Redundant,
                    &key,
                    MSG,
                    Some(&ks[..usize::from(p.n)]),
                    None,
                    &mut sig,
                );
                TEST_REPEAT.store(0, Relaxed);
                println!(
                    "{what}, a counter with its zero bit set taken everywhere: {}, {} counted",
                    if r.is_err() { "refused" } else { "RELEASED" },
                    plat.state.fault_count()
                );
                assert_ne!(
                    TEST_REPEAT_HITS.load(Relaxed) & 64,
                    0,
                    "{what}: zero bit hook"
                );
                assert!(r.is_err(), "{what}: zero bit: released");
                assert!(
                    plat.state.fault_count() >= 1,
                    "{what}: zero bit: not counted"
                );
            }
        }
    }
}
