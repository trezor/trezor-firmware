//! The schemes' official vectors: BIP 363 (SHRINCS, the vectors
//! test_shrincs.c checks), ZIP 274 KATs (Bonsai), EthLib's leanSPHINCS-128 and
//! lean-sphincs's leanSPHINCS-160 vectors. The last three read SLH_VECTORS
//! (fetch_vectors.sh) through the C tests' converters
//! (core/embed/sec/slh/tests/*_vectors.py); without it, or without
//! python3, they skip.

#![allow(unused_imports, dead_code)]

mod common;
use common::{Mock, hex, unhex};
use std::path::PathBuf;
use std::process::Command;
use trezor_slh::hash::sha256::Sha256;
use trezor_slh::{SignMode, config};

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

/// The lines a converter makes of the vectors in SLH_VECTORS/`sub`.
fn converted(script: &str, sub: &str) -> Option<String> {
    let Some(dir) = std::env::var_os("SLH_VECTORS") else {
        eprintln!("SLH_VECTORS not set: skipping {script} (fetch_vectors.sh <dir>)");
        return None;
    };
    let tests = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../core/embed/sec/slh/tests");
    let out = Command::new("python3")
        .arg("-I")
        .arg(tests.join(script))
        .arg(PathBuf::from(dir).join(sub))
        .output();
    match out {
        Ok(o) if o.status.success() => Some(String::from_utf8(o.stdout).unwrap()),
        Ok(o) => panic!("{script}: {}", String::from_utf8_lossy(&o.stderr)),
        Err(e) => {
            eprintln!("python3 not run ({e}): skipping {script}");
            None
        }
    }
}

/// "-": empty.
fn h(s: &str) -> Vec<u8> {
    if s == "-" { vec![] } else { unhex(s) }
}

/// BIP 363 (shrincs-bip at 4a01ad5): keygen.csv written byte for byte and
/// its committed fingerprint; signatures_valid.csv's stateless vector 4.
#[cfg(feature = "shrincs")]
#[test]
fn shrincs_bip() {
    use trezor_slh::{Sha2, shrincs};
    const KEYGEN_FP: &str = "bb95274a3fdcca72c7743fe0f4336827e62bab92f8a048320edacfc0548f672a";
    let mut csv = String::from("seed,structure,seckey,pubkey\r\n");
    for (name, shape, depth) in [
        ("bxmss-5", 1, 5),
        ("bxmss-8", 1, 8),
        ("uxmss-5", 0, 5),
        ("uxmss-6", 0, 6),
        ("uxmss-8", 0, 8),
        ("uxmss-255", 0, 255),
    ] {
        let mut seed = [0u8; 48];
        let d1 = Sha256::digest(format!("{name}1").as_bytes());
        let d2 = Sha256::digest(format!("{name}2").as_bytes());
        seed[..32].copy_from_slice(&d1);
        seed[32..].copy_from_slice(&d2[..16]);
        let key = shrincs::keygen(&Sha2, &seed, shape, depth, None).unwrap();
        csv += &format!(
            "{},{},{},{}\r\n",
            hex(&seed),
            hex(&[shape, depth]),
            hex(&key.serialize()),
            hex(&key.pubkey())
        );
    }
    assert_eq!(
        hex(&Sha256::digest(csv.as_bytes())),
        KEYGEN_FP,
        "keygen.csv"
    );
    // The stateless vector: "hello" with uxmss-6's key, no context.
    let sk: [u8; 82] = unhex(
        "9808b8a20a3985fe718939c9346d8965d46620508f040f53774de8070795a061\
         759a6b5e090187b5ec68cd47e03b7339b001fdf281e15e0cdf8f43c54ebc8a96\
         000608aaad9493ab2c607c3c3addfa746b6b",
    )
    .try_into()
    .unwrap();
    let key = shrincs::ShrincsKey::parse(&sk);
    let mut sig = vec![0u8; shrincs::SL_SIG_BYTES];
    for mode in modes() {
        let l = shrincs::sign_stateless(
            &Sha2,
            &mut *Mock::new(),
            &key,
            b"hello",
            b"",
            None,
            None,
            mode,
            &mut sig,
        )
        .unwrap();
        assert_eq!(l, 5777);
        assert_eq!(
            hex(&Sha256::digest(&sig)),
            "662c2051f9ba88a95391d3b232f72ccab4179aaa99d6e0410b0e62d8629f65e7"
        );
    }
    assert!(shrincs::verify(&Sha2, &key.pubkey(), b"hello", b"", &sig));
}

/// ZIP 274 (valargroup/bonsai vectors/kat.json via bonsai_vectors.py): the
/// parameter block's hash, keys, deterministic signatures byte for byte
/// (fast and redundant), every verification case.
#[cfg(feature = "bonsai")]
#[test]
fn bonsai_kat() {
    use trezor_slh::bonsai::{self, Mode};
    use trezor_slh::hash::blake2::Blake2b;
    let Some(text) = converted("bonsai_vectors.py", "bonsai_kat.json") else {
        return;
    };
    type Keys = Vec<(Vec<u8>, Vec<u8>, Mode, trezor_slh::Key)>;
    fn key_for(keys: &mut Keys, secret: &[u8], s: &[u8], mode: Mode) -> usize {
        if let Some(i) = keys
            .iter()
            .position(|k| k.0 == secret && k.1 == s && k.2 == mode)
        {
            return i;
        }
        let key = bonsai::keygen(
            secret.try_into().unwrap(),
            s.try_into().unwrap(),
            mode,
            None,
        )
        .unwrap();
        keys.push((secret.to_vec(), s.to_vec(), mode, key));
        keys.len() - 1
    }
    let mut keys: Keys = vec![];
    let mut cases = 0;
    let mut sig = vec![0u8; bonsai::SIG_BYTES];
    for line in text.lines() {
        let f: Vec<&str> = line.split_whitespace().collect();
        match f[0] {
            "PARAM" => {
                let mut b = Blake2b::new(64, &[], &[]);
                b.update(&unhex(f[1]));
                let mut d = [0u8; 64];
                b.finalize_into(&mut d);
                assert_eq!(hex(&d), f[2]);
                assert_eq!(hex(&bonsai::PARAM_HASH), f[2]);
            }
            "KEY" => {
                let mode = if f[2] == "1" {
                    Mode::Custody
                } else {
                    Mode::Regular
                };
                let i = key_for(&mut keys, &unhex(f[3]), &unhex(f[4]), mode);
                let k = &keys[i].3;
                assert_eq!(hex(&k.sk_seed[..20]), f[5], "{}", f[1]);
                assert_eq!(hex(&k.sk_prf[..20]), f[6]);
                assert_eq!(hex(&bonsai::pubkey(k)), f[7], "{}", f[1]);
            }
            "SIGN" => {
                let mode = if f[2] == "1" {
                    Mode::Custody
                } else {
                    Mode::Regular
                };
                let i = key_for(&mut keys, &unhex(f[3]), &unhex(f[4]), mode);
                let want = unhex(f[7]);
                for smode in modes() {
                    let l = bonsai::sign(
                        &mut *Mock::new(),
                        mode,
                        &keys[i].3,
                        &h(f[5]),
                        &h(f[6]),
                        None,
                        smode,
                        &mut sig,
                    )
                    .unwrap();
                    assert!(l == want.len() && sig == want, "{} {smode:?}", f[1]);
                }
            }
            "VERIFY" => {
                let ok = bonsai::verify(&h(f[3]), &h(f[4]), &h(f[5]), &h(f[6]));
                assert_eq!(ok, f[2] == "1", "{}", f[1]);
            }
            _ => continue,
        }
        cases += 1;
    }
    eprintln!("ZIP 274: {cases} cases");
    assert!(cases > 10);
}

/// leanSPHINCS-128 (EthLib at c4474ed via leansphincs128_vectors.py).
#[cfg(feature = "leansphincs128")]
#[test]
fn leansphincs128_vectors() {
    use trezor_slh::leansphincs128;
    let Some(text) = converted("leansphincs128_vectors.py", "leansphincs128") else {
        return;
    };
    let mut cases = 0;
    let mut sig = vec![0u8; leansphincs128::SIG_BYTES];
    for line in text.lines() {
        let f: Vec<&str> = line.split_whitespace().collect();
        let ok = match f[0] {
            "KEYGEN" => match leansphincs128::keygen(&h(f[2]), None) {
                Ok(k) => f[3] != "null" && hex(&leansphincs128::pubkey(&k)) == f[3],
                Err(_) => f[3] == "null",
            },
            "SIGN" => {
                let len = leansphincs128::keygen(&h(f[2]), None).and_then(|k| {
                    leansphincs128::sign(
                        &mut *Mock::new(),
                        &k,
                        &h(f[3]),
                        None,
                        modes()[0],
                        &mut sig,
                    )
                });
                match len {
                    Ok(l) => f[4] != "null" && hex(&sig[..l]) == f[4],
                    Err(_) => f[4] == "null",
                }
            }
            _ => leansphincs128::verify(&h(f[2]), &h(f[3]), &h(f[4])) == (f[5] == "true"),
        };
        assert!(ok, "{} {}", f[0], f[1]);
        cases += 1;
    }
    eprintln!("leanSPHINCS-128: {cases} cases");
    assert!(cases > 5);
}

/// leanSPHINCS-160 (lean-sphincs at 27c690a via leansphincs160_vectors.py), the
/// redundant signature too; wrong lengths refused.
#[cfg(feature = "leansphincs160")]
#[test]
fn leansphincs160_vectors() {
    use trezor_slh::leansphincs160;
    let Some(text) = converted("leansphincs160_vectors.py", "leansphincs160") else {
        return;
    };
    let mut cases = 0;
    let mut sig = vec![0u8; leansphincs160::SIG_BYTES];
    let mut cache = vec![0u8; trezor_slh::top_cache_bytes(&trezor_slh::PARAMS_LEANSPHINCS160)];
    for line in text.lines() {
        let f: Vec<&str> = line.split_whitespace().collect();
        match f[0] {
            "KEYGEN" => {
                let k = leansphincs160::keygen(&unhex(f[1]), None).unwrap();
                assert_eq!(hex(&leansphincs160::pubkey(&k)), f[2]);
            }
            "SIGN" => {
                let k = leansphincs160::keygen(&unhex(f[1]), Some(&mut cache)).unwrap();
                for mode in modes() {
                    let l = leansphincs160::sign(
                        &mut *Mock::new(),
                        &k,
                        &unhex(f[2]),
                        Some(&cache),
                        mode,
                        &mut sig,
                    )
                    .unwrap();
                    assert_eq!(hex(&sig[..l]), f[3], "{mode:?}");
                }
            }
            "VERIFY" => {
                let ok = leansphincs160::verify(&unhex(f[1]), &unhex(f[2]), &unhex(f[3]));
                assert_eq!(ok, f[4] == "1");
            }
            _ => continue,
        }
        cases += 1;
    }
    assert!(
        leansphincs160::keygen(&[0; 31], None).is_err()
            && leansphincs160::keygen(&[0; 33], None).is_err()
    );
    let k = leansphincs160::keygen(&[0; 32], None).unwrap();
    assert!(
        leansphincs160::sign(&mut *Mock::new(), &k, &[0; 39], None, modes()[0], &mut sig).is_err()
    );
    assert!(!leansphincs160::verify(&[0; 39], &[0; 40], &sig));
    eprintln!("leanSPHINCS-160: {cases} cases");
    assert!(cases > 5);
}
