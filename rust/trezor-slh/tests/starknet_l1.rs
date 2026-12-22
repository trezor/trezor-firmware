//! Starknet L1 account keys (starkware-libs/starknet-l1,
//! docs/wallet_key_derivation_vectors.json): the public key of each
//! account's 48-byte keygen seed, SK.seed || SK.prf || PK.seed into FIPS 205
//! key generation, for its SHA-2 schemes: SLH-DSA-SHA2-128s, and with
//! `p128f` SLH-DSA-SHA2-128f. (The steps from the mnemonic to the keygen
//! seed need SHA-512: core/embed/sec/slh/tests/slip28_vectors.py checks
//! them, and the C signer's keys.)
//!
//! SLH_VECTORS is the directory core/embed/sec/slh/tests/fetch_vectors.sh
//! fills (its starknet_l1/); without it, or without the file, the test
//! skips.

mod common;
use common::{parse_json, unhex};
use std::path::PathBuf;
use trezor_slh::{PARAMS_128S, Params, Sha2};

/// The set of a scheme this build has.
fn set(scheme: &str) -> Option<&'static Params> {
    match scheme {
        "SLH-DSA-SHA2-128s" => Some(&PARAMS_128S),
        #[cfg(feature = "p128f")]
        "SLH-DSA-SHA2-128f" => Some(&trezor_slh::PARAMS_128F),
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
        let Some(p) = set(scheme) else {
            other += 1; // a set this build leaves out, or a BLAKE2s scheme
            continue;
        };
        let seed = field(v, "keygen_seed");
        let pk = field(v, "public_key");
        assert_eq!((seed.len(), pk.len()), (48, 32));
        // PK.seed is the seed's third part; PK.root the key generation's.
        let key = trezor_slh::keygen(p, &Sha2, &seed, None).unwrap();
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
    // Four accounts per scheme.
    assert_eq!(count, if cfg!(feature = "p128f") { 8 } else { 4 });
    assert_eq!(count + other, 16);
    eprintln!("Starknet L1 account keys: {count} pass, {other} of schemes not built");
}
