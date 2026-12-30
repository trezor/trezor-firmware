//! The same fault in every computation of a signature (both passes), as a
//! fault whose result depends only on its inputs repeats: the first nonzero
//! checksum digit left 0 (a chain value below the signed one), layer 1's
//! leaf left 0 (the key signs a foreign root), a FORS index changed (the
//! secret of another leaf), a WOTS+C digit changed after the sum, a WOTS+C
//! counter taken with its zero bits set. The passes agree on it; the
//! digits, positions and indices read a second way (core.rs digits_diff,
//! positions_diff, fors_sign_tree: `decode-twice`) must refuse it. Its own test binary: the
//! hook is a global.

mod common;
use std::sync::atomic::Ordering::Relaxed;

use common::{FAULT_INNER, FAULT_SET, FaultBackend, Mock, stepped};
use trezor_slh::{Backend, Error, Params, SignMode, Steps, TEST_REPEAT, TEST_REPEAT_HITS, config};

const MSG: &[u8] = b"SPHINCS-family benchmark message\0";

/// A redundant one-call signature with the repeated fault `bit` on: the
/// result, and whether the hook acted.
fn sign_with(
    p: &Params,
    b: &dyn Backend,
    bit: u32,
    sig: &mut [u8],
) -> (Result<usize, Error>, bool) {
    let n = usize::from(p.n);
    let ks: Vec<u8> = (0..2 * p.sk_bytes() + n)
        .map(|i| (i * 7 + 3) as u8)
        .collect();
    let key = trezor_slh::keygen(p, b, &ks, None).unwrap();
    TEST_REPEAT.store(bit, Relaxed);
    TEST_REPEAT_HITS.store(0, Relaxed);
    let mut plat = Mock::new();
    let r = trezor_slh::sign_checked(
        p,
        b,
        &mut *plat,
        SignMode::Redundant,
        &key,
        MSG,
        Some(&ks[..n]),
        None,
        sig,
    );
    TEST_REPEAT.store(0, Relaxed);
    (r, TEST_REPEAT_HITS.load(Relaxed) & bit != 0)
}

#[test]
fn repeated_faults() {
    if !config::HAVE_REDUNDANT || !config::DECODE_TWICE {
        return;
    }
    let fb = FaultBackend::new(FAULT_INNER);
    let p = FAULT_SET;
    let s: Vec<u8> = (0..48).map(|i| (i * 13 + 5) as u8).collect();
    let key = trezor_slh::keygen(p, &fb, &s, None).unwrap();
    fb.arm(u64::MAX);
    for (what, bit) in [
        ("a checksum digit left 0", 1),
        ("layer 1's leaf left 0", 2),
        ("a FORS index changed", 8),
    ] {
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
        println!(
            "repeated fault ({what}): {}",
            if r.len == 0 { "refused" } else { "NOT REFUSED" },
        );
        assert!(hit, "{what}: the hook did not act");
        assert_eq!(r.last, Err(Error::Fault), "{what}");
        assert_eq!(r.len, 0, "{what}: released");
        assert!(
            sig.iter().all(|&x| x == 0),
            "{what}: bytes left in the buffer"
        );
    }

    // WOTS+C (a small pruned set): an accepted encoding whose digits read a
    // second way differ is a fault, refused. (Trying the next counter
    // instead would end the fault as a signature at another counter.) In
    // this test, not a test of its own: the hook is a global.
    let mut height = [0; trezor_slh::MAX_D];
    let mut live = [0; trezor_slh::MAX_D];
    height[..3].copy_from_slice(&[3, 4, 5]);
    live[..3].copy_from_slice(&[3, 3, 3]);
    let p = Params {
        name: "tiny",
        n: 16,
        d: 3,
        height,
        live,
        wots: trezor_slh::WotsParams {
            len: 32,
            w: 16,
            bulk: false,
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
    trezor_slh::test_admit(&p); // the test's own set
    let mut sig = vec![0xaau8; p.sig_bytes()];
    let (r, hit) = sign_with(&p, &trezor_slh::Sha2, 4, &mut sig);
    assert!(hit, "WOTS+C: the hook did not act");
    assert_eq!(
        r,
        Err(Error::Fault),
        "WOTS+C: a decode difference not refused as a fault"
    );
    assert!(sig.iter().all(|&x| x == 0), "WOTS+C: bytes left");

    // The schemes' WOTS+C sets: a digit changed after the sum (bit 4); and,
    // where the encoding has leading zero bits, a counter whose digits sum
    // to the target but whose leading bit is set, taken in every pass (bit
    // 64: the zero test skipped). The second decoding refuses both.
    let sets: Vec<(&str, &Params, &dyn Backend)> = vec![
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
        let mut bits = vec![4];
        if p.wotsc_zero != 0 {
            bits.push(64);
        }
        for bit in bits {
            let mut sig = vec![0xaau8; p.sig_bytes()];
            let (r, hit) = sign_with(p, b, bit, &mut sig);
            println!(
                "{what}, repeated fault {bit}: {}",
                if r.is_err() { "refused" } else { "RELEASED" },
            );
            assert!(hit, "{what}: hook {bit} did not act");
            assert_eq!(r, Err(Error::Fault), "{what}: hook {bit}: released");
            assert!(sig.iter().all(|&x| x == 0), "{what}: bytes left");
        }
    }
}
