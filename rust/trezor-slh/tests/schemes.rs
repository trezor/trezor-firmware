//! The schemes against the C byte for byte (tests/data/xcheck.txt's
//! SHRINCS, BONSAI, E8141 and E8504 lines from rust_xcheck.c): keys, and
//! the signatures through each scheme's API (fast and redundant), in steps
//! (redundant) through a SignSession, and verified; and SLIP-0028's
//! vectors (tests/data/slip28_vectors.json, from `make slip28`).

#![allow(unused_imports, dead_code)]

mod common;
use common::{Json, Mock, hex, parse_json, pattern, unhex};
use trezor_slh::hash::sha256::Sha256;
use trezor_slh::{Backend, Key, Params, SignMode, Step, Steps, config};

fn data() -> &'static str {
    include_str!("data/xcheck.txt")
}

fn lines(kind: &str) -> Vec<Vec<String>> {
    data()
        .lines()
        .filter(|l| l.split(' ').next() == Some(kind))
        .map(|l| l.split_whitespace().skip(1).map(str::to_string).collect())
        .collect()
}

fn seed_of(len: usize, s: usize) -> Vec<u8> {
    (0..len).map(|i| (i * 17 + s * 29 + 3) as u8).collect()
}

fn rand_of(len: usize, s: usize) -> Vec<u8> {
    (0..len).map(|i| (i * 5 + s * 11 + 9) as u8).collect()
}

/// A signature in steps (redundant where built) of `msg`, into sig.
#[allow(clippy::too_many_arguments)]
fn stepped(
    p: &Params,
    b: &dyn Backend,
    key: &Key,
    msg: &[u8],
    opt: Option<&[u8]>,
    tc: Option<&[u8]>,
    sig: &mut [u8],
) -> usize {
    let mut mode = Steps::FORS_TREES;
    if config::HAVE_REDUNDANT {
        mode = mode | Steps::REDUNDANT;
    }
    let mut plat = Mock::new();
    let r = common::stepped(p, b, &mut plat, key, msg, opt, tc, sig, mode, |_, _, _| {});
    assert_eq!(r.last, Ok(Step::Done));
    r.len
}

/// The scheme's one-call modes: the C's hash; the redundant mode too.
fn sha(sig: &[u8]) -> String {
    hex(&Sha256::digest(sig))
}

fn modes() -> Vec<SignMode> {
    let mut m = vec![];
    if !config::REQUIRE_REDUNDANT {
        m.push(SignMode::Fast);
    }
    if config::HAVE_REDUNDANT {
        m.push(SignMode::Redundant);
    }
    m
}

#[cfg(feature = "shrincs")]
#[test]
fn shrincs_xcheck() {
    use trezor_slh::shrincs;
    let keys = lines("SHRINCS");
    assert_eq!(keys.len(), 3);
    for f in keys {
        let i: usize = f[0].parse().unwrap();
        let (shape, depth): (u8, u8) = (f[1].parse().unwrap(), f[2].parse().unwrap());
        let seed: [u8; 48] = seed_of(48, i).try_into().unwrap();
        let mut cache = vec![0u8; trezor_slh::top_cache_bytes(&trezor_slh::PARAMS_SHRINCS)];
        let key =
            shrincs::keygen(&trezor_slh::Sha2, &seed, shape, depth, Some(&mut cache)).unwrap();
        assert_eq!(hex(&key.serialize()), f[3], "SHRINCS {i} key");
        assert_eq!(hex(&key.pubkey()), f[4]);
        assert!(shrincs::ShrincsKey::parse(&key.serialize()) == key);
        for g in lines("SHRSIG").into_iter().filter(|g| g[0] == f[0]) {
            let m: usize = g[1].parse().unwrap();
            let ctx = pattern(g[2].parse().unwrap(), 9);
            let (ml, salt) = if m == 0 { (0, 0) } else { (100, 1) };
            let msg = pattern(ml, salt);
            let rnd = (m == 1).then(|| rand_of(16, i + 1));
            let tc = (m == 0).then_some(&cache[..]);
            let mut sig = vec![0u8; shrincs::SL_SIG_BYTES];
            for mode in modes() {
                let mut plat = Mock::new();
                let b = &trezor_slh::Sha2;
                let l = shrincs::sign_stateless(
                    b,
                    &mut *plat,
                    &key,
                    &msg,
                    &ctx,
                    rnd.as_deref(),
                    tc,
                    mode,
                    &mut sig,
                )
                .unwrap();
                assert_eq!(l.to_string(), g[3]);
                assert_eq!(sha(&sig), g[4], "SHRSIG {i} {m} {mode:?}");
            }
            assert!(shrincs::verify(
                &trezor_slh::Sha2,
                &key.pubkey(),
                &msg,
                &ctx,
                &sig
            ));
            assert!(
                !shrincs::verify(
                    &trezor_slh::Sha2,
                    &key.pubkey(),
                    &msg,
                    &ctx[..ctx.len().saturating_sub(1)],
                    &sig
                ) || ctx.is_empty()
            );
            // In steps: the framed message, the indicator first.
            let mut buf = [0u8; shrincs::PREFIX_MAX];
            let pre = shrincs::prefix(&key.sf_root, &msg, &ctx, &mut buf).unwrap();
            let framed: Vec<u8> = [pre, &msg[..]].concat();
            let mut s2 = vec![0u8; shrincs::SL_SIG_BYTES];
            s2[0] = shrincs::FXMSS_HEIGHT;
            let p = &trezor_slh::PARAMS_SHRINCS;
            let l = stepped(
                p,
                &trezor_slh::Sha2,
                &key.slh_key(),
                &framed,
                rnd.as_deref(),
                tc,
                &mut s2[1..],
            );
            assert_eq!(l + 1, shrincs::SL_SIG_BYTES);
            assert_eq!(s2, sig);
        }
    }
}

/// Messages longer than 512 bytes (BIP 363 caps them at 2^61 - 384): the
/// framing is a prefix and the message is hashed in place, so the signature
/// equals the plain signer's over 0 || len(ctx) || ctx || sf_root || msg in
/// one buffer, and verifies.
#[cfg(feature = "shrincs")]
#[test]
fn shrincs_long_messages() {
    use trezor_slh::{Sha2, shrincs};
    let seed: [u8; 48] = core::array::from_fn(|i| (i * 7 + 1) as u8);
    let b = &Sha2;
    let key = shrincs::keygen(b, &seed, shrincs::SHAPE_UNBALANCED, 4, None).unwrap();
    let ctx = pattern(6, 9);
    let mode = modes()[0];
    for len in [513, 2000] {
        let msg = pattern(len, 3);
        let mut sig = vec![0u8; shrincs::SL_SIG_BYTES];
        let mut plat = Mock::new();
        let l =
            shrincs::sign_stateless(b, &mut *plat, &key, &msg, &ctx, None, None, mode, &mut sig)
                .unwrap();
        assert_eq!(l, shrincs::SL_SIG_BYTES);
        assert!(shrincs::verify(b, &key.pubkey(), &msg, &ctx, &sig));
        assert!(!shrincs::verify(
            b,
            &key.pubkey(),
            &msg[..len - 1],
            &ctx,
            &sig
        ));
        let mut buf = [0u8; shrincs::PREFIX_MAX];
        let pre = shrincs::prefix(&key.sf_root, &msg, &ctx, &mut buf).unwrap();
        let framed: Vec<u8> = [pre, &msg[..]].concat();
        let mut plain = vec![0u8; shrincs::SL_SIG_BYTES - 1];
        let mut plat = Mock::new();
        let lp = trezor_slh::sign_checked(
            &trezor_slh::PARAMS_SHRINCS,
            b,
            &mut *plat,
            mode,
            &key.slh_key(),
            &framed,
            Some(&key.pk_seed[..]),
            None,
            &mut plain,
        )
        .unwrap();
        assert_eq!(lp + 1, l);
        assert_eq!(&plain[..], &sig[1..]);
    }
}

#[cfg(feature = "shrincs")]
#[test]
fn shrincs_behaviour() {
    use trezor_slh::{Error, Sha2, shrincs};
    let seed: [u8; 48] = core::array::from_fn(|i| (i * 13 + 5) as u8);
    let b = &Sha2;
    let a = shrincs::keygen(b, &seed, shrincs::SHAPE_UNBALANCED, 31, None).unwrap();
    // Structures keygen refuses: the BIP's (a reserved shape, depth 0, a
    // balanced tree deeper than 32), and balanced trees deeper than it
    // computes; a backend not SHA-256.
    for (shape, depth) in [
        (2, 5),
        (0, 0),
        (1, 0),
        (1, 33),
        (1, shrincs::BXMSS_AFFORDABLE_DEPTH + 1),
    ] {
        assert_eq!(
            shrincs::keygen(b, &seed, shape, depth, None).err(),
            Some(Error::InvalidParams)
        );
    }
    assert_eq!(
        shrincs::keygen(&trezor_slh::Shake, &seed, 0, 5, None).err(),
        Some(Error::BackendMismatch)
    );
    let pk = a.pubkey();
    let msg = b"SPHINCS-family benchmark message\0";
    let mut sig = vec![0u8; shrincs::SL_SIG_BYTES + 16];
    let mode = modes()[0];
    let l = shrincs::sign_stateless(
        b,
        &mut *Mock::new(),
        &a,
        msg,
        b"trezor",
        None,
        None,
        mode,
        &mut sig,
    )
    .unwrap();
    let sig = &mut sig[..l];
    assert!(shrincs::verify(b, &pk, msg, b"trezor", sig));
    assert!(!shrincs::verify(b, &pk, msg, b"trezo", sig));
    sig[l / 2] ^= 1;
    assert!(!shrincs::verify(b, &pk, msg, b"trezor", sig));
    sig[l / 2] ^= 1;
    sig[0] = shrincs::FXMSS_HEIGHT - 1; // a stateful indicator
    assert!(!shrincs::verify(b, &pk, msg, b"trezor", sig));
    sig[0] = shrincs::FXMSS_HEIGHT;
    assert!(!shrincs::verify(b, &pk, msg, b"trezor", &sig[..l - 1]));
    // Messages longer than 512 bytes: shrincs_long_messages.
}

#[cfg(feature = "bonsai")]
#[test]
fn bonsai_xcheck() {
    use trezor_slh::bonsai::{self, Mode};
    let keys = lines("BONSAI");
    assert_eq!(keys.len(), 3);
    for f in keys {
        let i: usize = f[0].parse().unwrap();
        let mode = if f[1] == "1" {
            Mode::Custody
        } else {
            Mode::Regular
        };
        let secret: [u8; 40] = seed_of(40, i).try_into().unwrap();
        let s: [u8; 20] = seed_of(20, i + 10).try_into().unwrap();
        let p = bonsai::params(mode);
        let mut cache = vec![0u8; trezor_slh::top_cache_bytes(p)];
        let key = bonsai::keygen(&secret, &s, mode, Some(&mut cache)).unwrap();
        assert_eq!(hex(&key.sk_seed[..20]), f[2], "BONSAI {i} {mode:?}");
        assert_eq!(hex(&key.sk_prf[..20]), f[3]);
        let pk = bonsai::pubkey(&key);
        assert_eq!(hex(&pk), f[4]);
        for g in lines("BONSIG")
            .into_iter()
            .filter(|g| g[0] == f[0] && g[1] == f[1])
        {
            let m: usize = g[2].parse().unwrap();
            let cached = g[3] == "1";
            let (ml, cl) = if m == 1 { (300, 5) } else { (0, 0) };
            let msg = pattern(ml, (m + 2) as u8);
            let ctx = pattern(cl, 9);
            let tc = cached.then_some(&cache[..]);
            let mut sig = vec![0u8; bonsai::SIG_BYTES];
            for smode in modes() {
                let l = bonsai::sign(
                    &mut *Mock::new(),
                    mode,
                    &key,
                    &msg,
                    &ctx,
                    tc,
                    smode,
                    &mut sig,
                )
                .unwrap();
                assert_eq!(l.to_string(), g[4]);
                assert_eq!(sha(&sig), g[5], "BONSIG {i} {mode:?} {m} {smode:?}");
            }
            assert!(bonsai::verify(&pk, &msg, &ctx, &sig));
            let mut buf = [0u8; bonsai::FRAME_MAX];
            let framed = bonsai::frame(&msg, &ctx, &mut buf).unwrap();
            let mut s2 = vec![0u8; bonsai::SIG_BYTES];
            stepped(p, &trezor_slh::Blake2, &key, framed, None, tc, &mut s2);
            assert_eq!(s2, sig);
        }
    }
}

/// One leanSPHINCS scheme's API.
#[cfg(any(feature = "leansphincs160", feature = "leansphincs128"))]
#[allow(clippy::type_complexity)]
struct Eip {
    tag: &'static str,
    p: &'static Params,
    b: &'static dyn Backend,
    ml: usize,
    keygen: fn(&[u8], Option<&mut [u8]>) -> Result<Key, trezor_slh::Error>,
    pubkey: fn(&Key) -> Vec<u8>,
    sign: fn(
        &mut Mock,
        &Key,
        &[u8],
        Option<&[u8]>,
        SignMode,
        &mut [u8],
    ) -> Result<usize, trezor_slh::Error>,
    verify: fn(&[u8], &[u8], &[u8]) -> bool,
}

#[cfg(any(feature = "leansphincs160", feature = "leansphincs128"))]
fn eip_xcheck(e: Eip) {
    let keys = lines(e.tag);
    assert_eq!(keys.len(), 2);
    for f in keys {
        let i: usize = f[0].parse().unwrap();
        let seed = seed_of(32, i);
        let mut cache = vec![0u8; trezor_slh::top_cache_bytes(e.p)];
        let key = (e.keygen)(&seed, Some(&mut cache)).unwrap();
        let pk = (e.pubkey)(&key);
        assert_eq!(hex(&pk), f[1], "{} {i}", e.tag);
        for g in lines(&format!("{}SIG", e.tag))
            .into_iter()
            .filter(|g| g[0] == f[0])
        {
            let m: usize = g[1].parse().unwrap();
            let msg = pattern(e.ml, (i + m) as u8);
            let tc = (m == 0).then_some(&cache[..]);
            let mut sig = vec![0u8; e.p.sig_bytes()];
            for smode in modes() {
                let l = (e.sign)(&mut Mock::new(), &key, &msg, tc, smode, &mut sig).unwrap();
                assert_eq!(l.to_string(), g[2]);
                assert_eq!(sha(&sig), g[3], "{}SIG {i} {m} {smode:?}", e.tag);
            }
            assert!((e.verify)(&pk, &msg, &sig));
            let mut s2 = vec![0u8; e.p.sig_bytes()];
            stepped(e.p, e.b, &key, &msg, None, tc, &mut s2);
            assert_eq!(s2, sig);
        }
    }
}

#[cfg(feature = "leansphincs160")]
#[test]
fn leansphincs160_xcheck() {
    use trezor_slh::leansphincs160 as e;
    eip_xcheck(Eip {
        tag: "E8141",
        p: &trezor_slh::PARAMS_LEANSPHINCS160,
        b: &trezor_slh::KeccakC,
        ml: 40,
        keygen: e::keygen,
        pubkey: |k| e::pubkey(k).to_vec(),
        sign: |pl, k, m, t, s, sig| e::sign(pl, k, m, t, s, sig),
        verify: e::verify,
    });
}

#[cfg(feature = "leansphincs128")]
#[test]
fn leansphincs128_xcheck() {
    use trezor_slh::leansphincs128 as e;
    eip_xcheck(Eip {
        tag: "E8504",
        p: &trezor_slh::PARAMS_LEANSPHINCS128,
        b: &trezor_slh::Keccak,
        ml: 32,
        keygen: e::keygen,
        pubkey: |k| e::pubkey(k).to_vec(),
        sign: |pl, k, m, t, s, sig| e::sign(pl, k, m, t, s, sig),
        verify: e::verify,
    });
}

/// SLIP-0028's vectors: SHA-256 of each scheme's public key from SLIP-0027's
/// input values (keys of the schemes this build has).
#[test]
fn slip28() {
    let v = parse_json(include_str!("data/slip28_vectors.json"));
    let (mut checked, mut skipped) = (0, 0);
    for t in v.arr() {
        let scheme = t.get("scheme").unwrap().str();
        let input = |k: &str| unhex(t.get("input_values").unwrap().get(k).unwrap().str());
        let want = t.get("public_key_hash").unwrap().str();
        let pk: Option<Vec<u8>> = match scheme {
            "SLH-DSA-SHA2-128s" | "SLH-DSA-SHAKE-128s" => {
                let mut seed = input("SK.seed");
                seed.extend(input("SK.prf"));
                seed.extend(input("PK.seed"));
                let b: &dyn Backend = if scheme.contains("SHAKE") {
                    &trezor_slh::Shake
                } else {
                    &trezor_slh::Sha2
                };
                let k = trezor_slh::keygen(&trezor_slh::PARAMS_128S, b, &seed, None).unwrap();
                Some([&k.pk_seed[..16], &k.pk_root[..16]].concat())
            }
            // Starknet L1's BLAKE2s instantiation with the 128f parameters,
            // as satoshilabs/slips#2147 adds it to SLIP 27's registry.
            #[cfg(all(slh_hash_blake2s, feature = "p128f"))]
            "SLH-BLAKE2s-128f" => {
                let mut seed = input("SK.seed");
                seed.extend(input("SK.prf"));
                seed.extend(input("PK.seed"));
                let k = trezor_slh::keygen(
                    &trezor_slh::PARAMS_128F,
                    &trezor_slh::SlhBlake2s,
                    &seed,
                    None,
                )
                .unwrap();
                Some([&k.pk_seed[..16], &k.pk_root[..16]].concat())
            }
            #[cfg(feature = "shrincs")]
            s if s.starts_with("SHRINCS-") => {
                let shape = if s.contains("BXMSS") { 1 } else { 0 };
                let depth: u8 = s.rsplit('-').next().unwrap().parse().unwrap();
                let mut seed = input("sk_seed");
                seed.extend(input("sk_prf"));
                seed.extend(input("pk_seed"));
                let seed: [u8; 48] = seed.try_into().unwrap();
                let k = trezor_slh::shrincs::keygen(&trezor_slh::Sha2, &seed, shape, depth, None)
                    .unwrap();
                Some(k.pubkey().to_vec())
            }
            #[cfg(feature = "bonsai")]
            s if s.starts_with("ZPQ-B2SB-160-") => {
                use trezor_slh::bonsai::{self, Mode};
                let mode = if s.ends_with("HIGH-VOLUME") {
                    Mode::Custody
                } else {
                    Mode::Regular
                };
                let k: [u8; 40] = input("K").try_into().unwrap();
                let s: [u8; 20] = input("S").try_into().unwrap();
                let key = bonsai::keygen(&k, &s, mode, None).unwrap();
                Some(bonsai::pubkey(&key).to_vec())
            }
            #[cfg(feature = "leansphincs160")]
            "leanSPHINCS:160-v1" => {
                let key = trezor_slh::leansphincs160::keygen(&input("seed"), None).unwrap();
                Some(trezor_slh::leansphincs160::pubkey(&key).to_vec())
            }
            #[cfg(feature = "leansphincs128")]
            "leanSPHINCS-128" => {
                let key = trezor_slh::leansphincs128::keygen(&input("seed"), None).unwrap();
                Some(trezor_slh::leansphincs128::pubkey(&key).to_vec())
            }
            _ => None,
        };
        match pk {
            Some(pk) => {
                assert_eq!(hex(&Sha256::digest(&pk)), want, "{scheme}");
                checked += 1;
            }
            None => skipped += 1,
        }
    }
    eprintln!("SLIP-0028: {checked} vectors reproduced, {skipped} of schemes not built");
    assert_eq!(checked + skipped, 22);
}

/// One fault in a redundant signature of each scheme's set (on its own
/// backend, behind the fault wrapper): refused, never released.
#[test]
fn scheme_faults_caught() {
    if !config::HAVE_REDUNDANT {
        return;
    }
    let mut cases: Vec<(&Params, &dyn Backend, Key, Vec<u8>)> = vec![];
    #[cfg(feature = "shrincs")]
    {
        let seed: [u8; 48] = seed_of(48, 1).try_into().unwrap();
        let k = trezor_slh::shrincs::keygen(&trezor_slh::Sha2, &seed, 0, 5, None).unwrap();
        cases.push((
            &trezor_slh::PARAMS_SHRINCS,
            &trezor_slh::Sha2,
            k.slh_key(),
            vec![],
        ));
    }
    #[cfg(feature = "bonsai")]
    {
        use trezor_slh::bonsai::{self, Mode};
        let p = bonsai::params(Mode::Regular);
        let mut c = vec![0u8; trezor_slh::top_cache_bytes(p)];
        let k = bonsai::keygen(&[7; 40], &[9; 20], Mode::Regular, Some(&mut c)).unwrap();
        cases.push((p, &trezor_slh::Blake2, k, c));
    }
    #[cfg(feature = "leansphincs160")]
    {
        let p = &trezor_slh::PARAMS_LEANSPHINCS160;
        let mut c = vec![0u8; trezor_slh::top_cache_bytes(p)];
        let k = trezor_slh::leansphincs160::keygen(&[5; 32], Some(&mut c)).unwrap();
        cases.push((p, &trezor_slh::KeccakC, k, c));
    }
    #[cfg(feature = "leansphincs128")]
    {
        let p = &trezor_slh::PARAMS_LEANSPHINCS128;
        let mut c = vec![0u8; trezor_slh::top_cache_bytes(p)];
        let k = trezor_slh::leansphincs128::keygen(&[3; 32], Some(&mut c)).unwrap();
        cases.push((p, &trezor_slh::Keccak, k, c));
    }
    let msg = [0x42u8; 32];
    for (p, inner, key, cache) in &cases {
        let fb = common::FaultBackend::new(*inner);
        let tc = (!cache.is_empty()).then_some(&cache[..]);
        let mut good = vec![0u8; p.sig_bytes()];
        fb.arm(u64::MAX);
        let r = trezor_slh::sign_checked(
            p,
            &fb,
            &mut *Mock::new(),
            SignMode::Redundant,
            key,
            &msg,
            None,
            tc,
            &mut good,
        );
        assert_eq!(r, Ok(good.len()), "{}", p.name);
        let calls = fb.calls.get();
        for permille in [30u64, 300, 520, 800, 990] {
            let mut sig = vec![0xaau8; p.sig_bytes()];
            fb.arm(calls * permille / 1000);
            let mut plat = Mock::new();
            let r = trezor_slh::sign_checked(
                p,
                &fb,
                &mut *plat,
                SignMode::Redundant,
                key,
                &msg,
                None,
                tc,
                &mut sig,
            );
            fb.disarm();
            // Released only unchanged: a fault on work whose output is
            // dropped (a WOTS+C try that is rejected anyway) changes nothing.
            assert!(
                r.is_err() || sig == good,
                "{} fault at {permille}: released",
                p.name
            );
            assert!(
                sig.iter().all(|&x| x == 0) || sig == good,
                "{} fault at {permille}",
                p.name
            );
        }
    }
}
