//! The STM32U5 HASH peripheral backend (hash::stm32_hash) on the engine
//! model: the same outputs as the software SHA-2 backend (and so the C's,
//! whose sha2-hw-reseed rust_xcheck.c checks against its sha2), at hash
//! level, for keys and signatures, one-call and stepped, and against the
//! C's known answers in tests/data/xcheck.txt.

#![cfg(slh_stm32_hash)]

mod common;
use common::{Mock, hex, pattern};
use trezor_slh::adrs::types;
use trezor_slh::hash::sha256::Sha256;
use trezor_slh::hash::stm32_hash::{Stm32Hash, model::EngineModel};
use trezor_slh::{
    Adrs, AdrsLayout, Backend, HashCtx, MAX_D, MsgMode, PARAMS_128S, Params, Sha2, SignMode, Step,
    Steps, Stream, WotsParams, config,
};

fn hw() -> Box<Stm32Hash<EngineModel>> {
    Box::new(Stm32Hash::new(EngineModel::new()))
}

/// The WOTS key in one routine (its register sequence on the engine model):
/// the same keys and signatures as the software backend, the chains in
/// shuffled orders too (the signer's own, from the platform's randomness,
/// and every start and stride here).
#[test]
fn wots_key_routine() {
    let hw = hw();
    let p = &PARAMS_128S;
    let seed: Vec<u8> = (0..48).map(|i| (i * 29 + 11) as u8).collect();
    let mut c1 = vec![0u8; p.top_cache_bytes()];
    let mut c2 = c1.clone();
    let k1 = trezor_slh::keygen(p, &Sha2, &seed, Some(&mut c1)).unwrap();
    let before = hw.regs().digests();
    let k2 = trezor_slh::keygen(p, &*hw, &seed, Some(&mut c2)).unwrap();
    // 512 WOTS keys of 35 chains (a PRF and 15 F each) and T_len, 511 nodes.
    assert_eq!(hw.regs().digests() - before, 512 * (35 * 16 + 1) + 511);
    assert_eq!(k1.pk_root, k2.pk_root);
    assert!(c1 == c2);
    let msg = pattern(57, 4);
    let mut s1 = vec![0u8; p.sig_bytes()];
    let mut s2 = s1.clone();
    let mut modes = vec![];
    if !config::REQUIRE_REDUNDANT {
        modes.push(SignMode::Fast);
    }
    if config::HAVE_REDUNDANT {
        modes.push(SignMode::Redundant);
    }
    for m in modes {
        for tc in [None, Some(&c1[..])] {
            let mut pl = Mock::new();
            trezor_slh::sign_checked(p, &Sha2, &mut *pl, m, &k1, &msg, None, tc, &mut s1).unwrap();
            let mut pl = Mock::new();
            trezor_slh::sign_checked(p, &*hw, &mut *pl, m, &k1, &msg, None, tc, &mut s2).unwrap();
            assert!(s1 == s2, "{m:?}");
        }
    }
    let n = 16;
    assert!(trezor_slh::verify(
        p,
        &*hw,
        &k1.pk_seed[..n],
        &k1.pk_root[..n],
        &msg,
        &s2
    ));
    // WOTS keys in the chain orders of a start and a stride (one that
    // reaches every chain, as the shuffle's), and of fewer chains and
    // other step counts.
    fn gcd(a: u8, b: u8) -> u8 {
        if b == 0 { a } else { gcd(b, a % b) }
    }
    let pk: Vec<u8> = (0..16).map(|i| 3 * i + 1).collect();
    let sk: Vec<u8> = (0..16).map(|i| 0xf0 - 5 * i).collect();
    let (hs, hh) = (HashCtx::new(&Sha2, &pk, &sk), HashCtx::new(&*hw, &pk, &sk));
    let (mut x, mut y) = ([0u8; 16], [0u8; 16]);
    let mut orders = 0;
    for (len, w) in [(35u8, 16u8), (32, 16), (1, 2), (20, 255), (35, 1)] {
        for start in [0u8, 1, 17, 34, 99, 255] {
            for stride in [0u8, 1, 2, 3, 12, 34, 35, 36, 250] {
                if stride % len != 0 && gcd(stride % len, len) != 1 {
                    continue;
                }
                orders += 1;
                let wp = WotsParams {
                    len,
                    w,
                    bulk: false,
                    start,
                    stride,
                };
                let (layer, tree, keypair) = (u32::from(start % 7), 0x1122334455667788, 300);
                trezor_slh::wots_pk(&Sha2, &hs, &mut x, &wp, layer, tree, keypair);
                trezor_slh::wots_pk(&*hw, &hh, &mut y, &wp, layer, tree, keypair);
                assert_eq!(x, y, "WOTS key {len} {w} {start} {stride}");
            }
        }
    }
    assert_eq!(orders, 6 * (8 + 4 + 9 + 3 + 8));
}

/// Every hash-level operation: F, H, PRF, T in uneven pieces, chains,
/// WOTS keys (in any chain order), FORS leaves; as the software backend.
#[test]
fn hash_level() {
    let hw = hw();
    let pk: Vec<u8> = (0..16).collect();
    let sk: Vec<u8> = (0x80..0x90).collect();
    let data: Vec<u8> = (0..2000).map(|i| (7 * i + 1) as u8).collect();
    let (hs, hh) = (HashCtx::new(&Sha2, &pk, &sk), HashCtx::new(&*hw, &pk, &sk));
    let mut a = Adrs::new(AdrsLayout::Compressed);
    a.set_layer(3);
    a.set_tree(0x0102030405060708);
    a.set_type(types::FORS_TREE);
    a.set_word(1, 7);
    a.set_word(2, 9);
    a.set_word(3, 0x1234);
    let (mut x, mut y) = ([0u8; 16], [0u8; 16]);
    for len in [16, 32, 20, 4, 0, 33, 64, 100] {
        Sha2.thash(&hs, &mut x, &a, &data[..len]);
        hw.thash(&hh, &mut y, &a, &data[..len]);
        assert_eq!(x, y, "thash {len}");
    }
    for total in [0usize, 1, 3, 4, 41, 42, 60, 64, 100, 560, 1000] {
        let (mut s1, mut s2) = (Stream::default(), Stream::default());
        Sha2.t_begin(&mut s1, &hs, &a);
        hw.t_begin(&mut s2, &hh, &a);
        let mut done = 0;
        for (i, piece) in [1usize, 5, 17, 64, 3, 128, 63, 0, 200]
            .iter()
            .cycle()
            .enumerate()
        {
            if done >= total || i > 1000 {
                break;
            }
            let take = (*piece).min(total - done);
            Sha2.t_absorb(&mut s1, &data[done..done + take]);
            hw.t_absorb(&mut s2, &data[done..done + take]);
            // F calls between the pieces, as T_len runs between chains.
            hw.thash(&hh, &mut y, &a, &data[..16]);
            done += take;
        }
        Sha2.t_finish(&mut s1, &mut x);
        hw.t_finish(&mut s2, &mut y);
        assert_eq!(x, y, "T over {total}");
    }
    let mut ch = Adrs::new(AdrsLayout::Compressed);
    ch.set_type(types::WOTS_HASH);
    ch.set_word(1, 5);
    ch.set_word(2, 6);
    for (start, steps) in [(3, 15), (0, 0), (0, 1), (7, 8)] {
        x.copy_from_slice(&data[..16]);
        y.copy_from_slice(&data[..16]);
        trezor_slh::hash_chain(&Sha2, &hs, &mut x, &ch, start, steps);
        trezor_slh::hash_chain(&*hw, &hh, &mut y, &ch, start, steps);
        assert_eq!(x, y);
    }
    for (start, stride) in [(0, 0), (11, 4), (34, 1), (200, 3)] {
        let w = WotsParams {
            len: 35,
            w: 16,
            bulk: false,
            start,
            stride,
        };
        trezor_slh::wots_pk(&Sha2, &hs, &mut x, &w, 4, 0x0a0b0c0d0e, 77);
        trezor_slh::wots_pk(&*hw, &hh, &mut y, &w, 4, 0x0a0b0c0d0e, 77);
        assert_eq!(x, y, "WOTS key {start} {stride}");
    }
    // w = 4, 68 chains: longer than the slot's frame, the core's key
    // (where the build's limits have such keys).
    if trezor_slh::MAX_WOTS_LEN >= 68 {
        let w = WotsParams {
            len: 68,
            w: 4,
            bulk: false,
            start: 0,
            stride: 0,
        };
        trezor_slh::wots_pk(&Sha2, &hs, &mut x, &w, 1, 2, 3);
        trezor_slh::wots_pk(&*hw, &hh, &mut y, &w, 1, 2, 3);
        assert_eq!(x, y);
    }
    assert!(hw.regs().digests() > 0);
}

fn set(name: &'static str, hl: &[(u8, u8)], len: u8, w: u8, sum: u16, k: u8, a: u8) -> Params {
    // The test's own set (hardening.md H24).
    let p = set_of(name, hl, len, w, sum, k, a);
    trezor_slh::test_admit(&p);
    p
}

fn set_of(name: &'static str, hl: &[(u8, u8)], len: u8, w: u8, sum: u16, k: u8, a: u8) -> Params {
    let mut height = [0; MAX_D];
    let mut live = [0; MAX_D];
    for (i, &(h, l)) in hl.iter().enumerate() {
        height[i] = h;
        live[i] = l;
    }
    Params {
        name,
        n: 16,
        d: hl.len() as u8,
        height,
        live,
        wots: WotsParams {
            len,
            w,
            bulk: false,
            start: 0,
            stride: 0,
        },
        wotsc_sum: sum,
        wotsc_zero: 0,
        k,
        a,
        sk_len: 0,
        msg_mode: MsgMode::Default,
    }
}

/// Keys and signatures of n = 16 sets, one-call (fast and redundant) and
/// stepped, as the software backend's.
#[test]
fn signatures() {
    let hw = hw();
    let sets = [
        PARAMS_128S,
        set("tiny-w4", &[(3, 3), (3, 3)], 68, 4, 0, 4, 4),
        set(
            "tiny-wotsc-prune",
            &[(3, 3), (4, 3), (5, 3)],
            32,
            16,
            240,
            5,
            4,
        ),
    ];
    for p in &sets {
        if trezor_slh::MAX_WOTS_LEN < 68 && !p.is_valid() {
            continue; // beyond a firmware profile's limits
        }
        let n = 16;
        let seed: Vec<u8> = (0..48).map(|i| (i * 13 + 5) as u8).collect();
        let mut c1 = vec![0u8; p.top_cache_bytes()];
        let mut c2 = c1.clone();
        let k1 = trezor_slh::keygen(p, &Sha2, &seed, Some(&mut c1)).unwrap();
        let k2 = trezor_slh::keygen(p, &*hw, &seed, Some(&mut c2)).unwrap();
        assert_eq!(k1.pk_root, k2.pk_root, "{}", p.name);
        assert_eq!(c1, c2);
        let msg = pattern(100, 3);
        let mut s1 = vec![0u8; p.sig_bytes()];
        let mut s2 = s1.clone();
        let mut modes = vec![];
        if !config::REQUIRE_REDUNDANT {
            modes.push(SignMode::Fast);
        }
        if config::HAVE_REDUNDANT {
            modes.push(SignMode::Redundant);
        }
        for m in modes {
            for tc in [None, Some(&c1[..])] {
                let mut pl = Mock::new();
                trezor_slh::sign_checked(p, &Sha2, &mut *pl, m, &k1, &msg, None, tc, &mut s1)
                    .unwrap();
                let mut pl = Mock::new();
                trezor_slh::sign_checked(p, &*hw, &mut *pl, m, &k1, &msg, None, tc, &mut s2)
                    .unwrap();
                assert!(s1 == s2, "{} {m:?}", p.name);
            }
        }
        assert!(trezor_slh::verify(
            p,
            &*hw,
            &k1.pk_seed[..n],
            &k1.pk_root[..n],
            &msg,
            &s1
        ));
        let mut bad = s1.clone();
        bad[50] ^= 1;
        assert!(!trezor_slh::verify(
            p,
            &*hw,
            &k1.pk_seed[..n],
            &k1.pk_root[..n],
            &msg,
            &bad
        ));
        // What a refused signing leaves (zeros), and all ones: rejected by
        // both backends.
        for fill in [0u8, 0xff] {
            let bad = vec![fill; s1.len()];
            let (seed, root) = (&k1.pk_seed[..n], &k1.pk_root[..n]);
            assert!(!trezor_slh::verify(p, &*hw, seed, root, &msg, &bad));
            assert!(!trezor_slh::verify(p, &Sha2, seed, root, &msg, &bad));
        }
        // In steps, a step per FORS tree, redundant where built.
        let mut mode = Steps::FORS_TREES;
        if config::HAVE_REDUNDANT {
            mode = mode | Steps::REDUNDANT;
        }
        let mut pl = Mock::new();
        let b: &dyn Backend = &*hw;
        let r = common::stepped(
            p,
            b,
            &mut pl,
            &k1,
            &msg,
            None,
            Some(&c1),
            &mut s2,
            mode,
            |_, _, _| {},
        );
        assert_eq!(r.last, Ok(Step::Done));
        assert!(s1 == s2, "{} stepped", p.name);
    }
}

/// The C's known answers (tests/data/xcheck.txt, its "sha2" lines, which
/// the C checks across sha2, sha2-opt, sha2-small and sha2-hw-reseed) for
/// the n = 16 sets on this backend.
#[test]
fn c_known_answers() {
    let hw = hw();
    let text = include_str!("data/xcheck.txt");
    let mut checked = 0;
    for l in text.lines().filter(|l| l.starts_with("KEY 128s sha2 0 ")) {
        let f: Vec<&str> = l.split(' ').collect();
        let seed: Vec<u8> = (0..48).map(|i| (i * 17 + 3) as u8).collect();
        let mut cache = vec![0u8; PARAMS_128S.top_cache_bytes()];
        let key = trezor_slh::keygen(&PARAMS_128S, &*hw, &seed, Some(&mut cache)).unwrap();
        assert_eq!(hex(&key.pk_root[..16]), f[5]);
        for g in text.lines().filter(|g| g.starts_with("SIG 128s sha2 0 ")) {
            let g: Vec<&str> = g.split(' ').collect();
            let (len, salt): (usize, u8) = (g[4].parse().unwrap(), g[5].parse().unwrap());
            let msg = pattern(len, salt);
            let rnd: Option<Vec<u8>> = (g[6] == "1").then(|| {
                (0..16)
                    .map(|i| (i * 5 + usize::from(salt) * 11 + 9) as u8)
                    .collect()
            });
            let tc = (g[7] == "1").then_some(&cache[..]);
            let mut sig = vec![0u8; PARAMS_128S.sig_bytes()];
            let mut pl = Mock::new();
            let m = if config::REQUIRE_REDUNDANT {
                SignMode::Redundant
            } else {
                SignMode::Fast
            };
            trezor_slh::sign_checked(
                &PARAMS_128S,
                &*hw,
                &mut *pl,
                m,
                &key,
                &msg,
                rnd.as_deref(),
                tc,
                &mut sig,
            )
            .unwrap();
            assert_eq!(hex(&Sha256::digest(&sig)), g[9], "128s msg {len}");
            checked += 1;
        }
    }
    assert_eq!(checked, 4);
}

/// Refused: n other than 16 (and 20 with the n = 20 sets), a longer
/// SK.seed.
#[test]
fn only_n16() {
    let hw = hw();
    let mut p = set("n20", &[(3, 3), (3, 3)], 43, 16, 0, 4, 4);
    p.n = 20;
    // Valid within the crate's own limits (a firmware profile's: n 16).
    assert_eq!(
        p.is_valid(),
        trezor_slh::MAX_N >= 20 && trezor_slh::MAX_WOTS_LEN >= 43
    );
    assert_eq!(p.backend_fits(&*hw), cfg!(slh_sha2hw_sets));
    p.n = 24;
    assert!(!p.backend_fits(&*hw));
    let mut p = set("sk32", &[(3, 3), (3, 3)], 35, 16, 0, 4, 4);
    p.sk_len = 32;
    assert!(!p.backend_fits(&*hw));
}

/// Bonsai's and leanSPHINCS-160's trees on SHA-256 (n = 20, the backend's
/// 16 + 4): keys and signatures as the software backend's, one-call and
/// in steps; the hash-level operations at n = 20 likewise.
#[cfg(slh_sha2hw_sets)]
#[test]
fn sha2hw_sets() {
    use trezor_slh::{PARAMS_BONSAI_SHA2HW, PARAMS_LEANSPHINCS160_SHA2HW};
    let hw = hw();
    let pk: Vec<u8> = (0..20).collect();
    let sk: Vec<u8> = (0x80..0x94).collect();
    let data: Vec<u8> = (0..200).map(|i| (7 * i + 1) as u8).collect();
    let (hs, hh) = (HashCtx::new(&Sha2, &pk, &sk), HashCtx::new(&*hw, &pk, &sk));
    let mut a = Adrs::new(AdrsLayout::Compressed);
    a.set_type(types::WOTS_HASH);
    a.set_word(1, 5);
    a.set_word(2, 6);
    let (mut x, mut y) = ([0u8; 20], [0u8; 20]);
    for len in [20, 40, 24, 4, 0, 33, 100] {
        Sha2.thash(&hs, &mut x, &a, &data[..len]);
        hw.thash(&hh, &mut y, &a, &data[..len]);
        assert_eq!(x, y, "thash {len}");
    }
    for (start, steps) in [(3, 4), (0, 0), (0, 15)] {
        x.copy_from_slice(&data[..20]);
        y.copy_from_slice(&data[..20]);
        trezor_slh::hash_chain(&Sha2, &hs, &mut x, &a, start, steps);
        trezor_slh::hash_chain(&*hw, &hh, &mut y, &a, start, steps);
        assert_eq!(x, y);
    }
    for (len, w) in [(53, 8), (40, 16)] {
        let w = WotsParams {
            len,
            w,
            bulk: false,
            start: 0,
            stride: 0,
        };
        trezor_slh::wots_pk(&Sha2, &hs, &mut x, &w, 2, 0x0a0b0c, 9);
        trezor_slh::wots_pk(&*hw, &hh, &mut y, &w, 2, 0x0a0b0c, 9);
        assert_eq!(x, y, "WOTS key of {len}");
    }
    for p in [&PARAMS_BONSAI_SHA2HW, &PARAMS_LEANSPHINCS160_SHA2HW] {
        assert!(p.is_valid() && p.backend_fits(&*hw), "{}", p.name);
        let seed: Vec<u8> = (0..60).map(|i| (i * 13 + 5) as u8).collect();
        let mut c1 = vec![0u8; p.top_cache_bytes()];
        let mut c2 = c1.clone();
        let k1 = trezor_slh::keygen(p, &Sha2, &seed, Some(&mut c1)).unwrap();
        let k2 = trezor_slh::keygen(p, &*hw, &seed, Some(&mut c2)).unwrap();
        assert_eq!(k1.pk_root, k2.pk_root, "{}", p.name);
        assert_eq!(c1, c2);
        let msg = pattern(100, 3);
        let mut s1 = vec![0u8; p.sig_bytes()];
        let mut s2 = s1.clone();
        let m = if config::REQUIRE_REDUNDANT {
            SignMode::Redundant
        } else {
            SignMode::Fast
        };
        let mut pl = Mock::new();
        trezor_slh::sign_checked(p, &Sha2, &mut *pl, m, &k1, &msg, None, Some(&c1), &mut s1)
            .unwrap();
        let mut pl = Mock::new();
        trezor_slh::sign_checked(p, &*hw, &mut *pl, m, &k1, &msg, None, Some(&c1), &mut s2)
            .unwrap();
        assert!(s1 == s2, "{}", p.name);
        let (seed, root) = (&k1.pk_seed[..20], &k1.pk_root[..20]);
        assert!(trezor_slh::verify(p, &*hw, seed, root, &msg, &s1));
        let mut bad = s1.clone();
        bad[50] ^= 1;
        assert!(!trezor_slh::verify(p, &*hw, seed, root, &msg, &bad));
        let mut pl = Mock::new();
        let b: &dyn Backend = &*hw;
        let r = common::stepped(
            p,
            b,
            &mut pl,
            &k1,
            &msg,
            None,
            Some(&c1),
            &mut s2,
            Steps::FORS_TREES,
            |_, _, _| {},
        );
        assert_eq!(r.last, Ok(Step::Done));
        assert!(s1 == s2, "{} stepped", p.name);
    }
}
