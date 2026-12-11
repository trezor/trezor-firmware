//! One handler per SDK crypto function: convert the request's parameters to
//! the function's types, call it, and hand its result back.
//!
//! A parameter the function's types can't hold (a digest that isn't 32 bytes,
//! an unknown enum value) is refused with `InvalidArgument` before the function
//! is called; every other error is the function's own.

use trezor_app_sdk::crypto::{
    self as sdk, CanonicalSig, Curve, EcdsaCurve, HasherExt, HashingAlgorithm, HmacAlgorithm,
};
use trezor_app_sdk::{Error, Result};

use crate::alloc_types::Vec;
use crate::proto::testapp as wire;

// ============================================================================
// Hashing
// ============================================================================

pub fn hash(m: wire::Hash) -> Result<wire::Digest> {
    let algorithm = match wire::HashAlgorithm::try_from(m.algorithm) {
        Ok(wire::HashAlgorithm::Sha256) => HashingAlgorithm::Sha256,
        Ok(wire::HashAlgorithm::Sha3256) => HashingAlgorithm::Sha3_256,
        Ok(wire::HashAlgorithm::Sha512) => HashingAlgorithm::Sha512,
        Ok(wire::HashAlgorithm::Keccak256) => HashingAlgorithm::Keccak256,
        Ok(wire::HashAlgorithm::Sha3512) => HashingAlgorithm::Sha3_512,
        Ok(wire::HashAlgorithm::Keccak512) => HashingAlgorithm::Keccak512,
        Err(_) => return Err(Error::InvalidArgument),
    };
    Ok(digest(sdk::get_hasher(algorithm), &m.chunks))
}

pub fn hmac(m: wire::Hmac) -> Result<wire::Digest> {
    let algorithm = match wire::HmacAlgorithm::try_from(m.algorithm) {
        Ok(wire::HmacAlgorithm::HmacSha256) => HmacAlgorithm::Sha256,
        Ok(wire::HmacAlgorithm::HmacSha512) => HmacAlgorithm::Sha512,
        Err(_) => return Err(Error::InvalidArgument),
    };
    Ok(digest(sdk::get_hmac(algorithm, &m.key), &m.chunks))
}

fn digest(mut hasher: sdk::BoxedHasher, chunks: &[Vec<u8>]) -> wire::Digest {
    for chunk in chunks {
        hasher.update(chunk);
    }
    wire::Digest {
        digest: hasher.finalize().as_ref().to_vec(),
    }
}

// ============================================================================
// Keys and signatures (served by Core)
// ============================================================================

pub fn get_public_node(m: wire::GetPublicNode) -> Result<wire::PublicNode> {
    let node = sdk::get_public_node(key_curve(m.curve)?, &m.address_n)?;
    Ok(wire::PublicNode {
        depth: node.depth.into(),
        fingerprint: node.fingerprint,
        child_num: node.child_num,
        chain_code: node.chain_code.to_vec(),
        public_key: node.public_key.to_vec(),
        xpub: m.xpub_magic.map(|magic| node.to_xpub(magic)),
    })
}

pub fn ecdsa_sign_digest(m: wire::EcdsaSignDigest) -> Result<wire::RecoverableSignature> {
    let signature = sdk::ecdsa_sign_digest(
        curve(m.curve)?,
        &m.address_n,
        array(&m.digest)?,
        canonical(m.canonical)?,
    )?;
    Ok(wire::RecoverableSignature {
        signature: signature.signature.to_vec(),
        recovery_id: signature.recovery_id.into(),
    })
}

pub fn ed25519_sign(m: wire::Ed25519Sign) -> Result<wire::Signature> {
    let signature = sdk::ed25519_sign(&m.address_n, &m.message)?;
    Ok(wire::Signature {
        signature: signature.to_vec(),
    })
}

pub fn get_address_mac(m: wire::GetAddressMac) -> Result<wire::AddressMac> {
    let mac = sdk::get_address_mac(&m.address_n, &m.address, m.slip44)?;
    Ok(wire::AddressMac { mac: mac.to_vec() })
}

pub fn check_address_mac(m: wire::CheckAddressMac) -> Result<wire::Success> {
    sdk::check_address_mac(&m.address_n, array(&m.mac)?, &m.address, m.slip44)?;
    Ok(wire::Success {})
}

// ============================================================================
// Signature verification and key recovery
// ============================================================================

/// `ecdsa_verify_digest` of the message's SHA-256 digest.
pub fn ecdsa_verify(m: wire::EcdsaVerify) -> Result<wire::Success> {
    let mut hasher = sdk::get_hasher(HashingAlgorithm::Sha256);
    hasher.update(&m.message);
    let digest = hasher.finalize();
    sdk::ecdsa_verify_digest(
        curve(m.curve)?,
        &m.public_key,
        &m.signature,
        digest.as_ref(),
    )?;
    Ok(wire::Success {})
}

pub fn ecdsa_verify_digest(m: wire::EcdsaVerifyDigest) -> Result<wire::Success> {
    sdk::ecdsa_verify_digest(curve(m.curve)?, &m.public_key, &m.signature, &m.digest)?;
    Ok(wire::Success {})
}

pub fn ecdsa_recover_pubkey(m: wire::EcdsaRecoverPubkey) -> Result<wire::PublicKey> {
    let public_key = sdk::ecdsa_recover_pubkey(curve(m.curve)?, &m.signature, &m.digest)?;
    Ok(wire::PublicKey { public_key })
}

pub fn ecdsa_uncompress_pubkey(m: wire::EcdsaUncompressPubkey) -> Result<wire::PublicKey> {
    let public_key = sdk::ecdsa_uncompress_pubkey(curve(m.curve)?, array(&m.public_key)?)?;
    Ok(wire::PublicKey {
        public_key: public_key.to_vec(),
    })
}

pub fn ed25519_verify(m: wire::Ed25519Verify) -> Result<wire::Success> {
    sdk::ed25519_verify(&m.public_key, &m.signature, &m.message)?;
    Ok(wire::Success {})
}

fn canonical(value: i32) -> Result<CanonicalSig> {
    match wire::CanonicalSig::try_from(value) {
        Ok(wire::CanonicalSig::Any) => Ok(CanonicalSig::Any),
        Ok(wire::CanonicalSig::Ethereum) => Ok(CanonicalSig::Ethereum),
        Err(_) => Err(Error::InvalidArgument),
    }
}

fn curve(value: i32) -> Result<EcdsaCurve> {
    match wire::EcdsaCurve::try_from(value) {
        Ok(wire::EcdsaCurve::Secp256k1) => Ok(EcdsaCurve::Secp256k1),
        Ok(wire::EcdsaCurve::Nist256p1) => Ok(EcdsaCurve::Nist256p1),
        Err(_) => Err(Error::InvalidArgument),
    }
}

pub(crate) fn key_curve(value: i32) -> Result<Curve> {
    match wire::Curve::try_from(value) {
        Ok(wire::Curve::Secp256k1) => Ok(Curve::Secp256k1),
        Ok(wire::Curve::Nist256p1) => Ok(Curve::Nist256p1),
        Ok(wire::Curve::Ed25519) => Ok(Curve::Ed25519),
        Ok(wire::Curve::Curve25519) => Ok(Curve::Curve25519),
        Err(_) => Err(Error::InvalidArgument),
    }
}

// ============================================================================
// Base58
// ============================================================================

pub fn base58_encode(m: wire::Base58Encode) -> Result<wire::Base58> {
    let encoded = sdk::base58_encode(&m.data);
    Ok(wire::Base58 { encoded })
}

pub fn base58_decode(m: wire::Base58Decode) -> Result<wire::Data> {
    let data = sdk::base58_decode(&m.encoded)?;
    Ok(wire::Data { data })
}

pub fn base58check_encode(m: wire::Base58CheckEncode) -> Result<wire::Base58> {
    let encoded = sdk::base58check_encode(&m.data);
    Ok(wire::Base58 { encoded })
}

pub fn base58check_decode(m: wire::Base58CheckDecode) -> Result<wire::Data> {
    let data = sdk::base58check_decode(&m.encoded)?;
    Ok(wire::Data { data })
}

// ============================================================================
// Helpers
// ============================================================================

/// `bytes` as a fixed-size array, or `InvalidArgument` if the length differs.
fn array<const N: usize>(bytes: &[u8]) -> Result<&[u8; N]> {
    bytes.try_into().map_err(|_| Error::InvalidArgument)
}

#[cfg(test)]
mod tests {
    use super::*;
    use trezor_app_sdk::mock::sdk_init;

    /// Whether `result` is the refusal of a parameter.
    fn refused<T>(result: Result<T>) -> bool {
        matches!(result, Err(Error::InvalidArgument))
    }

    fn hex(s: &str) -> Vec<u8> {
        (0..s.len())
            .step_by(2)
            .map(|i| u8::from_str_radix(&s[i..i + 2], 16).unwrap())
            .collect()
    }

    /// `(name, parameters, expected digest)` of every vector in a device-test fixture.
    fn vectors(fixture: &str) -> Vec<(String, serde_json::Value, Vec<u8>)> {
        let fixture: serde_json::Value = serde_json::from_str(fixture).unwrap();
        fixture["tests"]
            .as_array()
            .unwrap()
            .iter()
            .map(|test| {
                let name = test["name"].as_str().unwrap().to_owned();
                let digest = hex(test["result"]["digest"].as_str().unwrap());
                (name, test["parameters"].clone(), digest)
            })
            .collect()
    }

    /// `data` as one chunk, and split into uneven chunks.
    fn chunkings(data: &[u8]) -> [Vec<Vec<u8>>; 2] {
        let split = data.chunks(7).map(<[u8]>::to_vec).collect();
        [vec![data.to_vec()], split]
    }

    fn hash_algorithm(name: &str) -> wire::HashAlgorithm {
        match name {
            "Sha256" => wire::HashAlgorithm::Sha256,
            "Sha3_256" => wire::HashAlgorithm::Sha3256,
            "Sha512" => wire::HashAlgorithm::Sha512,
            "Keccak256" => wire::HashAlgorithm::Keccak256,
            "Sha3_512" => wire::HashAlgorithm::Sha3512,
            "Keccak512" => wire::HashAlgorithm::Keccak512,
            _ => panic!("unknown algorithm {name}"),
        }
    }

    fn hmac_algorithm(name: &str) -> wire::HmacAlgorithm {
        match name {
            "HmacSha256" => wire::HmacAlgorithm::HmacSha256,
            "HmacSha512" => wire::HmacAlgorithm::HmacSha512,
            _ => panic!("unknown algorithm {name}"),
        }
    }

    #[test]
    fn hash_matches_device_test_vectors() {
        sdk_init();
        let vectors = vectors(include_str!("../tests/fixtures/hash.json"));
        assert_eq!(vectors.len(), 138);
        for (name, parameters, expected) in vectors {
            let algorithm = hash_algorithm(parameters["algorithm"].as_str().unwrap());
            for chunks in chunkings(&hex(parameters["data"].as_str().unwrap())) {
                let request = wire::Hash {
                    algorithm: algorithm as i32,
                    chunks,
                };
                assert_eq!(hash(request).unwrap().digest, expected, "{name}");
            }
        }
    }

    #[test]
    fn hash_of_no_chunks_is_the_empty_digest() {
        sdk_init();
        let request = wire::Hash {
            algorithm: wire::HashAlgorithm::Sha256 as i32,
            chunks: vec![],
        };
        assert_eq!(
            hash(request).unwrap().digest,
            hex("e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855")
        );
    }

    #[test]
    fn hmac_matches_device_test_vectors() {
        sdk_init();
        let vectors = vectors(include_str!("../tests/fixtures/hmac.json"));
        assert_eq!(vectors.len(), 28);
        for (name, parameters, expected) in vectors {
            let algorithm = hmac_algorithm(parameters["algorithm"].as_str().unwrap());
            let key = hex(parameters["key"].as_str().unwrap());
            for chunks in chunkings(&hex(parameters["data"].as_str().unwrap())) {
                let request = wire::Hmac {
                    algorithm: algorithm as i32,
                    key: key.clone(),
                    chunks,
                };
                assert_eq!(hmac(request).unwrap().digest, expected, "{name}");
            }
        }
    }

    #[test]
    fn unknown_algorithms_are_invalid_arguments() {
        sdk_init();
        let request = wire::Hash {
            algorithm: 99,
            chunks: vec![],
        };
        assert!(refused(hash(request)));
        let request = wire::Hmac {
            algorithm: 99,
            ..Default::default()
        };
        assert!(refused(hmac(request)));
    }

    #[test]
    fn key_curve_maps_every_curve() {
        assert!(matches!(
            key_curve(wire::Curve::Secp256k1 as i32),
            Ok(Curve::Secp256k1)
        ));
        assert!(matches!(
            key_curve(wire::Curve::Nist256p1 as i32),
            Ok(Curve::Nist256p1)
        ));
        assert!(matches!(
            key_curve(wire::Curve::Ed25519 as i32),
            Ok(Curve::Ed25519)
        ));
        assert!(matches!(
            key_curve(wire::Curve::Curve25519 as i32),
            Ok(Curve::Curve25519)
        ));
        assert!(refused(key_curve(99)));
    }

    // The mock leaves Core's crypto unimplemented, so these also check that
    // a bad parameter is refused before Core is called.

    #[test]
    fn bad_curves_are_refused_before_core() {
        sdk_init();
        let request = wire::GetPublicNode {
            curve: 99,
            ..Default::default()
        };
        assert!(refused(get_public_node(request)));
        let request = wire::EcdsaSignDigest {
            curve: 99,
            digest: vec![0; 32],
            ..Default::default()
        };
        assert!(refused(ecdsa_sign_digest(request)));
        // hashes the message with the mock first
        let request = wire::EcdsaVerify {
            curve: 99,
            message: b"abc".to_vec(),
            ..Default::default()
        };
        assert!(refused(ecdsa_verify(request)));
        let request = wire::EcdsaVerifyDigest {
            curve: 99,
            ..Default::default()
        };
        assert!(refused(ecdsa_verify_digest(request)));
        let request = wire::EcdsaRecoverPubkey {
            curve: 99,
            ..Default::default()
        };
        assert!(refused(ecdsa_recover_pubkey(request)));
    }

    #[test]
    fn bad_lengths_and_values_are_refused_before_core() {
        let request = wire::EcdsaSignDigest {
            digest: vec![0; 31],
            ..Default::default()
        };
        assert!(refused(ecdsa_sign_digest(request)));
        let request = wire::EcdsaSignDigest {
            digest: vec![0; 32],
            canonical: 99,
            ..Default::default()
        };
        assert!(refused(ecdsa_sign_digest(request)));
        let request = wire::CheckAddressMac {
            mac: vec![0; 31],
            ..Default::default()
        };
        assert!(refused(check_address_mac(request)));
        let request = wire::EcdsaUncompressPubkey {
            public_key: vec![2; 32],
            ..Default::default()
        };
        assert!(refused(ecdsa_uncompress_pubkey(request)));
    }
}
