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

    // The layer trees (hardening.md H21, H29). Route A, at a fixed point of
    // every computation, the first H call of layer 0's outermost cut level:
    // its store skipped (bit 8), its output wrong (bit 128), its output
    // and the second hash of that parent wrong alike (bits 128 and 256).
    // Route B, Bonsai's first surrogate derivation wrong in every
    // computation below the top (bit 16): its second derivation differs,
    // refused and counted (before: released, nothing counted).
    let routes: Vec<(&str, u32, &trezor_slh::Params, &dyn trezor_slh::Backend)> = vec![
        ("a fixed-point store in the layer tree", 8, FAULT_SET, &fb),
        (
            "a fixed-point H output in the layer tree",
            128,
            FAULT_SET,
            &fb,
        ),
        (
            "an H output and its second hash wrong alike",
            128 | 256,
            FAULT_SET,
            &fb,
        ),
        // A whole part never built, or built from another part's leaves
        // (the passes agreed 1 time in 32): refused every time by the
        // count and sum of the leaves built.
        (
            "a part of the layer tree never built",
            32768,
            FAULT_SET,
            &fb,
        ),
        (
            "a part built from its neighbour's leaves",
            65536,
            FAULT_SET,
            &fb,
        ),
        #[cfg(feature = "bonsai")]
        (
            "a Bonsai surrogate",
            16,
            &trezor_slh::PARAMS_BONSAI,
            &trezor_slh::Blake2,
        ),
    ];
    for (what, bit, p, b) in routes {
        let ks: Vec<u8> = (0..2 * p.sk_bytes() + usize::from(p.n))
            .map(|i| (i * 13 + 5) as u8)
            .collect();
        let key = trezor_slh::keygen(p, b, &ks, None).unwrap();
        if bit != 16 && !config::SHUFFLE_LEAVES {
            continue; // route A is the shuffled build's
        }
        if bit != 16 {
            // Route A over 16 messages each. Without the second hash of
            // every level (`tree-recheck`) the passes agree on the wrong
            // parent only where their random orders put the same one first
            // (1/16 for 128s's 16 parents at that level: the shuffle's
            // limit, gaps.md G31), and every refusal is counted. With it the
            // store skipped, or the H output wrong, is refused every time;
            // the output and its second hash wrong alike, two faults a
            // pass, is the limit that is left.
            let need = if config::TREE_RECHECK {
                bit
            } else {
                bit & !256
            };
            let every = config::TREE_RECHECK && bit & 256 == 0;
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
                assert_eq!(
                    TEST_REPEAT_HITS.load(Relaxed) & need,
                    need,
                    "{what}: the hook"
                );
                if r.is_ok() {
                    released += 1;
                } else if plat.state.fault_count() == 0 {
                    uncounted += 1;
                }
            }
            println!("repeated fault ({what}): {released} of 16 released, {uncounted} uncounted");
            assert_eq!(uncounted, 0, "{what}: a refusal not counted");
            if every {
                assert_eq!(released, 0, "{what}: {released} of 16 released");
            } else {
                assert!(released <= 6, "{what}: {released} of 16 released");
            }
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

    // The FORS trees (hardening.md H30, gaps.md G32), 16 redundant
    // signatures a case, the fault at a fixed point of each pass's first
    // FORS tree: the first subtree it builds gets a wrong root (bit 1024:
    // the passes agree only where both built the same tree and the same
    // subtree there, 1 in 32 k); above the subtrees (bit 512 moves the
    // layer tree's hooks here) the first H call of the first cut level, its
    // store skipped (8), its output wrong (128), and that output and its
    // second hash wrong alike (128 and 256: the limit that is left).
    if config::SHUFFLE_SUBTREES && config::WHOLE_UNIT_CHECK {
        let p = FAULT_SET;
        let b: &dyn trezor_slh::Backend = &fb;
        let ks: Vec<u8> = (0..2 * p.sk_bytes() + usize::from(p.n))
            .map(|i| (i * 13 + 5) as u8)
            .collect();
        let key = trezor_slh::keygen(p, b, &ks, None).unwrap();
        for (what, bits, checked) in [
            ("a subtree's root wrong", 1024u32, false),
            ("a store above the subtrees skipped", 512 | 8, true),
            ("an H output above the subtrees wrong", 512 | 128, true),
            (
                "an H output and its second hash wrong alike",
                512 | 128 | 256,
                false,
            ),
        ] {
            let act = bits & !512;
            let need = if config::TREE_RECHECK {
                act
            } else {
                act & !256
            };
            let every = config::TREE_RECHECK && checked;
            let (mut released, mut uncounted) = (0, 0);
            for t in 0..16u8 {
                let mut m = MSG.to_vec();
                m[0] ^= t;
                TEST_REPEAT.store(bits, Relaxed);
                TEST_REPEAT_HITS.store(0, Relaxed);
                let mut sig = vec![0u8; p.sig_bytes()];
                let mut plat = Mock::new();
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
                assert_eq!(
                    TEST_REPEAT_HITS.load(Relaxed) & need,
                    need,
                    "FORS, {what}: the hook"
                );
                if r.is_ok() {
                    released += 1;
                } else if plat.state.fault_count() == 0 {
                    uncounted += 1;
                }
            }
            println!("FORS tree, {what}: {released} of 16 released, {uncounted} uncounted");
            assert_eq!(uncounted, 0, "FORS, {what}: a refusal not counted");
            if every {
                assert_eq!(released, 0, "FORS, {what}: {released} of 16 released");
            } else {
                assert!(released <= 3, "FORS, {what}: {released} of 16 released");
            }
        }
    }

    // The root-hash route (gaps.md G4 and G23; hardening.md H29): the last
    // hash a root comes from sits at a fixed point of its unit, and the
    // verifier makes it with the same code, so the same fault in pass 1,
    // pass 2 and the verifier made the key above sign a wrong value (three
    // faults). With that hash wrong in every computation: the FORS public
    // key (bit 2048) and Bonsai's last pruned level of a lower layer (8192)
    // are hashed twice in each pass (`tree-recheck`): refused and counted;
    // without it released, and the signature does not verify. The second
    // hash wrong alike (4096, 16384): released, the limit (five faults).
    if config::WHOLE_UNIT_CHECK && config::FINAL_VERIFY {
        let cases: Vec<(
            &str,
            u32,
            &trezor_slh::Params,
            &dyn trezor_slh::Backend,
            bool,
        )> = vec![
            ("the FORS public key's hash", 2048, FAULT_SET, &fb, true),
            (
                "the FORS public key's hash and its second",
                2048 | 4096,
                FAULT_SET,
                &fb,
                false,
            ),
            #[cfg(feature = "bonsai")]
            (
                "Bonsai, a pruned level's hash",
                8192,
                &trezor_slh::PARAMS_BONSAI,
                &trezor_slh::Blake2,
                true,
            ),
            #[cfg(feature = "bonsai")]
            (
                "Bonsai, a pruned level's hash and its second",
                8192 | 16384,
                &trezor_slh::PARAMS_BONSAI,
                &trezor_slh::Blake2,
                false,
            ),
        ];
        for (what, bits, p, b, checked) in cases {
            let n = usize::from(p.n);
            let ks: Vec<u8> = (0..2 * p.sk_bytes() + n)
                .map(|i| (i * 13 + 5) as u8)
                .collect();
            let key = trezor_slh::keygen(p, b, &ks, None).unwrap();
            let need = if config::TREE_RECHECK {
                bits
            } else {
                bits & !(4096 | 16384)
            };
            TEST_REPEAT.store(bits, Relaxed);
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
                Some(&ks[..n]),
                None,
                &mut sig,
            );
            TEST_REPEAT.store(0, Relaxed);
            let valid = r.is_ok_and(|len| {
                trezor_slh::verify(p, b, &key.pk_seed[..n], &key.pk_root[..n], MSG, &sig[..len])
            });
            let counted = plat.state.fault_count();
            println!(
                "root hash, {what} wrong in both passes and the verifier: {}, {counted} counted",
                if r.is_err() { "refused" } else { "released" }
            );
            assert_eq!(
                TEST_REPEAT_HITS.load(Relaxed) & need,
                need,
                "{what}: the hook"
            );
            if config::TREE_RECHECK && checked {
                assert!(r.is_err(), "{what}: released");
                assert_eq!(counted, 1, "{what}: not counted once");
            } else {
                assert!(r.is_ok() && !valid, "{what}: not the released wrong value");
                assert_eq!(counted, 0, "{what}: counted");
            }
        }
    }

    // The WOTS+C encoding's input (hardening.md H32): the
    // search and the verifier each copied the value to sign once into the
    // input of the encoding hash, so that copy not made in pass 1, pass 2
    // and the verifier gave a counter and a digit vector that do not depend
    // on the value (three faults). Bonsai, 8 messages, the bottom layer's
    // key, the input left zeros in every computation (bit 131072): the
    // accepted encoding is hashed again from an input of its own
    // (`decode-twice`), refused and counted every time; without it released
    // wherever the first-counter scan passes, and the signature does not
    // verify (the key signed a digit vector of another value). In the
    // second hashes too (262144): the same as without, the limit (six
    // faults).
    #[cfg(feature = "bonsai")]
    if config::WHOLE_UNIT_CHECK && config::FINAL_VERIFY {
        let (p, b) = (&trezor_slh::PARAMS_BONSAI, &trezor_slh::Blake2);
        let n = usize::from(p.n);
        let ks: Vec<u8> = (0..2 * p.sk_bytes() + n)
            .map(|i| (i * 13 + 5) as u8)
            .collect();
        let key = trezor_slh::keygen(p, b, &ks, None).unwrap();
        for both in [false, true] {
            let bits = if both { 131072 | 262144 } else { 131072 };
            let need = if config::DECODE_TWICE { bits } else { 131072 };
            let (mut refused, mut leaked) = (0, 0);
            for t in 0..8u8 {
                let msg = [0x40 + t; 32];
                TEST_REPEAT.store(bits, Relaxed);
                TEST_REPEAT_HITS.store(0, Relaxed);
                let mut sig = vec![0u8; p.sig_bytes()];
                let mut plat = Mock::new();
                let r = trezor_slh::sign_checked(
                    p,
                    b,
                    &mut *plat,
                    trezor_slh::SignMode::Redundant,
                    &key,
                    &msg,
                    None,
                    None,
                    &mut sig,
                );
                TEST_REPEAT.store(0, Relaxed);
                let valid = r.is_ok_and(|len| {
                    trezor_slh::verify(
                        p,
                        b,
                        &key.pk_seed[..n],
                        &key.pk_root[..n],
                        &msg,
                        &sig[..len],
                    )
                });
                let counted = plat.state.fault_count();
                assert_eq!(
                    TEST_REPEAT_HITS.load(Relaxed) & need,
                    need,
                    "WOTS+C input: the hook"
                );
                // Released and verifying, or a miscount: never.
                assert!(!valid, "WOTS+C input: a valid signature");
                assert_eq!(r.is_err(), counted == 1, "WOTS+C input: miscounted");
                if r.is_err() {
                    refused += 1;
                } else {
                    leaked += 1;
                }
            }
            println!(
                "WOTS+C input left zeros in both passes and the verifier{}: {refused} of 8 \
                 refused and counted, {leaked} released (a key signed a wrong value)",
                if both { ", second hashes too" } else { "" }
            );
            if config::DECODE_TWICE && !both {
                assert_eq!(refused, 8, "WOTS+C input: released");
            } else {
                assert!(leaked != 0, "WOTS+C input: the route not reproduced");
            }
        }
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
