//! Starknet L1 account keys (starkware-libs/starknet-l1,
//! docs/wallet_key_derivation_vectors.json): the public key of each
//! account's 48-byte keygen seed, SK.seed || SK.prf || PK.seed into FIPS 205
//! key generation, for its SHA-2 schemes: SLH-DSA-SHA2-128s, and with
//! `p128f` SLH-DSA-SHA2-128f; with `blake2s` also its own SLH-BLAKE2s-128s
//! and (`p128f`) SLH-BLAKE2s-128f, the only values upstream publishes for
//! that instantiation. (The steps from the mnemonic to the keygen seed
//! need SHA-512: core/embed/sec/slh/tests/slip28_vectors.py checks them,
//! and the C signer's keys.)
//!
//! With `shake`, also the FIPS 205 known answers starknet-l1's SLH-DSA
//! code is tested with (its crates/ledger_core/vectors/
//! slh_dsa_shake_128{s,f}.txt, a subset of NIST ACVP): key generation,
//! deterministic signing (internal and pure) and verification. No vector
//! of its BLAKE2s instantiation exists there (tests/blake2s.rs).
//!
//! SLH_VECTORS is the directory core/embed/sec/slh/tests/fetch_vectors.sh
//! fills (its starknet_l1/); without it, or without the file, the test
//! skips.

mod common;
use common::{parse_json, unhex};
use std::path::PathBuf;
use trezor_slh::{Backend, PARAMS_128S, Params, Sha2};

/// The set and the backend of a scheme this build has.
fn set(scheme: &str) -> Option<(&'static Params, &'static dyn Backend)> {
    match scheme {
        "SLH-DSA-SHA2-128s" => Some((&PARAMS_128S, &Sha2)),
        #[cfg(feature = "p128f")]
        "SLH-DSA-SHA2-128f" => Some((&trezor_slh::PARAMS_128F, &Sha2)),
        #[cfg(slh_hash_blake2s)]
        "SLH-BLAKE2s-128s" => Some((&PARAMS_128S, &trezor_slh::SlhBlake2s)),
        #[cfg(all(slh_hash_blake2s, feature = "p128f"))]
        "SLH-BLAKE2s-128f" => Some((&trezor_slh::PARAMS_128F, &trezor_slh::SlhBlake2s)),
        _ => None,
    }
}

fn field(v: &common::Json, name: &str) -> Vec<u8> {
    let s = v.get(name).unwrap().str();
    unhex(s.strip_prefix("0x").expect("0x"))
}

#[test]
fn starknet_l1_account_keys() {
    let Some(dir) = std::env::var_os("SLH_VECTORS") else {
        eprintln!("SLH_VECTORS not set: skipping the Starknet L1 account keys");
        return;
    };
    let path = PathBuf::from(dir).join("starknet_l1/wallet_key_derivation_vectors.json");
    let Ok(text) = std::fs::read_to_string(&path) else {
        eprintln!("{path:?} not there: skipping the Starknet L1 account keys");
        return;
    };
    let (mut count, mut other) = (0, 0);
    for v in parse_json(&text).arr() {
        let scheme = v.get("scheme").unwrap().str();
        let Some((p, b)) = set(scheme) else {
            other += 1; // a set or a backend this build leaves out
            continue;
        };
        let seed = field(v, "keygen_seed");
        let pk = field(v, "public_key");
        assert_eq!((seed.len(), pk.len()), (48, 32));
        // PK.seed is the seed's third part; PK.root the key generation's.
        let key = trezor_slh::keygen(p, b, &seed, None).unwrap();
        assert_eq!(&key.pk_seed[..16], &seed[32..]);
        assert_eq!(&key.pk_seed[..16], &pk[..16], "{scheme}");
        assert_eq!(
            &key.pk_root[..16],
            &pk[16..],
            "{scheme} account {}",
            v.get("account_index").unwrap().num()
        );
        count += 1;
    }
    // Four accounts per scheme: the sets built, on the backends built.
    let sets = if cfg!(feature = "p128f") { 2 } else { 1 };
    let backends = if cfg!(slh_hash_blake2s) { 2 } else { 1 };
    assert_eq!(count, 4 * sets * backends);
    assert_eq!(count + other, 16);
    eprintln!("Starknet L1 account keys: {count} pass, {other} of schemes not built");
}

/// The records of one of starknet-l1's vector files: its kind, its fields.
#[cfg(feature = "shake")]
fn records(text: &str) -> Vec<(String, std::collections::BTreeMap<String, String>)> {
    let mut out: Vec<(String, std::collections::BTreeMap<String, String>)> = vec![];
    for line in text.lines().map(str::trim) {
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        if let Some(kind) = line.strip_prefix('[') {
            out.push((kind.trim_end_matches(']').to_string(), Default::default()));
        } else if let Some((k, v)) = line.split_once('=') {
            let last = out.last_mut().expect("a record");
            last.1.insert(k.trim().to_string(), v.trim().to_string());
        }
    }
    out
}

#[cfg(feature = "shake")]
#[test]
fn starknet_l1_fips_205_vectors() {
    use trezor_slh::{Key, Shake};
    let Some(dir) = std::env::var_os("SLH_VECTORS") else {
        eprintln!("SLH_VECTORS not set: skipping starknet-l1's FIPS 205 vectors");
        return;
    };
    let sets: &[(&str, &'static Params)] = &[
        ("128s", &PARAMS_128S),
        #[cfg(feature = "p128f")]
        ("128f", &trezor_slh::PARAMS_128F),
    ];
    let (mut keys, mut sigs, mut verified, mut rejected) = (0, 0, 0, 0);
    for &(name, p) in sets {
        let path = PathBuf::from(&dir).join(format!("starknet_l1/slh_dsa_shake_{name}.txt"));
        let Ok(text) = std::fs::read_to_string(&path) else {
            eprintln!("{path:?} not there: skipping starknet-l1's FIPS 205 vectors");
            return;
        };
        if !p.is_valid() {
            continue; // beyond a firmware profile's limits
        }
        let mut sig = vec![0u8; p.sig_bytes()];
        for (kind, r) in records(&text) {
            let f = |k: &str| unhex(&r[k]);
            match kind.as_str() {
                "keygen" => {
                    let seed = [f("skSeed"), f("skPrf"), f("pkSeed")].concat();
                    let key = trezor_slh::keygen(p, &Shake, &seed, None).unwrap();
                    let pk = [&key.pk_seed[..16], &key.pk_root[..16]].concat();
                    assert_eq!(pk, f("pk"), "{name} keygen tcId {}", r["tcId"]);
                    keys += 1;
                }
                "sign-internal" | "sign-pure" => {
                    let mut m = f("message");
                    if kind == "sign-pure" {
                        let ctx = f("context");
                        m = [&[0, ctx.len() as u8][..], &ctx, &m].concat();
                    }
                    let key = Key::from_bytes(p, &Shake, &f("sk")).unwrap();
                    // Deterministic: opt_rand = PK.seed.
                    let len = common::sign1(
                        p,
                        &Shake,
                        &mut common::Mock::new(),
                        &key,
                        &m,
                        None,
                        None,
                        &mut sig,
                    );
                    assert_eq!(len, Ok(p.sig_bytes()));
                    assert!(sig == f("signature"), "{name} {kind} tcId {}", r["tcId"]);
                    sigs += 1;
                }
                "verify-internal" => {
                    let (pk, expect) = (f("pk"), r["testPassed"] == "true");
                    let ok = trezor_slh::verify(
                        p,
                        &Shake,
                        &pk[..16],
                        &pk[16..],
                        &f("message"),
                        &f("signature"),
                    );
                    assert_eq!(ok, expect, "{name} verify tcId {}", r["tcId"]);
                    verified += usize::from(expect);
                    rejected += usize::from(!expect);
                }
                other => panic!("record [{other}]"),
            }
        }
    }
    // Per set: 4 keys, 2 + 2 signatures, 7 verifications.
    assert_eq!(sigs, keys);
    assert_eq!(verified + rejected, 7 * keys / 4);
    assert!(keys >= 4 || !common::FULL_LIMITS);
    eprintln!(
        "starknet-l1's FIPS 205 vectors: {keys} keys, {sigs} signatures, {verified} verified, \
         {rejected} rejected"
    );
}
