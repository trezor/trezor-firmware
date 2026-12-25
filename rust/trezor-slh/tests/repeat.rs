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
}
