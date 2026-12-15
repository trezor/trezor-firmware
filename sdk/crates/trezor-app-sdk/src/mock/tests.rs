//! The mock against values from Core: `trezor.crypto` in the T3W1 emulator,
//! on the same seed.

use alloc::vec::Vec;

use super::sdk_init;
use crate::crypto::{self, CanonicalSig, Curve, EcdsaCurve, RecoverableSignature};
use crate::util::{Timeout, systick_ms};
use crate::{Error, ui};

const H: u32 = 0x8000_0000;
const ETH_PATH: [u32; 5] = [44 | H, 60 | H, H, 0, 0];
const NIST_PATH: [u32; 5] = [44 | H, H, H, 0, 0];

fn unhex(hex: &str) -> Vec<u8> {
    (0..hex.len())
        .step_by(2)
        .map(|i| u8::from_str_radix(&hex[i..i + 2], 16).unwrap())
        .collect()
}

fn arr<const N: usize>(hex: &str) -> [u8; N] {
    unhex(hex).try_into().unwrap()
}

#[test]
fn public_nodes() {
    sdk_init();
    // depth, parent fingerprint, child number, chain code, public key
    let vectors: [(Curve, &[u32], &str); 6] = [
        (
            Curve::Secp256k1,
            &[],
            "000000000000000000\
             5014b8f08b8b76d62ed9d5dc5840100df51699cc18bdd48800f33756045dd2d2\
             03e3b30e8c21923752a408242e069941fedbaef7db7161f7e2c5f3fdafe7e25ddc",
        ),
        (
            Curve::Secp256k1,
            &[0],
            "015c9e228d00000000\
             862252ed5b04a1b6c53620601b37f549217f2288b03c3a6f6bf01191416c85c3\
             039b5aa6b2e6df76b42a652ffdd9c1c6ed3e42167692848050d26bfec5b6b37101",
        ),
        (
            Curve::Secp256k1,
            &ETH_PATH,
            "05161785b400000000\
             31781a3a614d466d80e9bb16b5dd55eec981f4ef79b8ecfa29fb9d5954a76a70\
             03ad8e7eb4f3a7d1a409fa7bdc7b79d8840fe746d3fa9ee17fee4f84631ec1430b",
        ),
        (
            Curve::Nist256p1,
            &NIST_PATH,
            "05a2055f2600000000\
             14a5aec11cc44cee09f136e204f54620db57cd3db76908bed9daa51b65d6d4a3\
             021c1a12ccb66da49db0272de25f629301c29b93eb9709ca2b52da74a09e32ce44",
        ),
        (
            Curve::Ed25519,
            &[44 | H, 501 | H, H, H],
            "041ccb684180000000\
             96475fbaaff219df22be0ff2d0a574e5c373b305614c851616aa6f245941c35c\
             0000d1699dcb1811b50bb0055f13044463128242e37a463b52f6c97a1f6eef88ad",
        ),
        (
            Curve::Curve25519,
            &[44 | H, H, H],
            "03f6aca1c080000000\
             61cba863f6ec5c66bc5c3c81987a040ebb9a5f00e9cfef3611839ae6eb0cc8eb\
             00b1ef42acea96161c6688d244f6f3c566d5a543fac15619feccfefe3182dd271e",
        ),
    ];
    for (curve, path, raw) in vectors {
        let node = crypto::get_public_node(curve, path).unwrap();
        assert_eq!(node.serialize(0)[4..], unhex(raw)[..]);
    }
}

#[test]
fn derivations_core_refuses() {
    sdk_init();
    // non-hardened Ed25519, SLIP-25
    for (curve, path) in [
        (Curve::Ed25519, &[44 | H, 0][..]),
        (Curve::Curve25519, &[0][..]),
        (Curve::Secp256k1, &[10025 | H, 0][..]),
    ] {
        assert!(matches!(
            crypto::get_public_node(curve, path),
            Err(Error::ServiceError)
        ));
    }
}

// sha256(b"trezor0") to sha256(b"trezor3")
const DIGESTS: [&str; 4] = [
    "ff534414c0de8a3b5f3f0822f1784c5602122e9affd49fc410e693ee4b40df22",
    "500ecb74b4b0c16aa633ce22f7efc64745d057d18d3bd2d7b743e0dd5c9493b7",
    "393bf934e706f45031d5c97de80ec79713649b9d845f53c99e7c8db50628f068",
    "f776ee004e7309d765f7b3e1b11e4407be446b45e669de4a1809658c839663d3",
];

// secp256k1 at `ETH_PATH`, uncompressed
const SECP256K1_SIGNATURES: [&str; 4] = [
    "1b319fa764e10a4000b576a6d85857b7225b7e5fadc5d3b01976587a0fdae15f12\
     0ffaaa14537ccc292c70f962313168375b714562c1a8d2daf544ecf0bfbb8220",
    "1b06a90cf7469547fe6c2f772221f4f4ec4179e2b20eab3b50d2ebf0e747e2b35c\
     758eb710066eaba9ffd19b96e55b82b12a00ea9614d093a21711c752c28c61d9",
    "1c6f3546f3e2d1a145533729fa4c552cb8ddc4159a3596582632838d3c6c893570\
     723e46714f9c36a14c0861c3b46407fc13e37dd2a77a7fdc04fc0d0ba2f6608c",
    "1c0007b5b8cfe103af7eeb9ffae52b9de465b1763b1c6864dd8762139b9ae7f0e7\
     69591eb94598c1081c4ac89a2ebead2c1618be81dda5c1c90d22088c2f75f074",
];

// NIST P-256 at `NIST_PATH`, compressed
const NIST256P1_SIGNATURES: [&str; 4] = [
    "201842d658bb8ca7b5b6fb834f4d4ee692db252381911d652b30850c42e422c773\
     5206101665a25cb568f116b729ac26125c7d10d31ebc6a07fb41bcf366ff5c1d",
    "204677a6dd035206cc8c35dab0782242f6259e80146457a5bf436fc11a65151d4f\
     36d6c2af744c20ef2c737a572d1cb011aef17480e2852cdb7673d0b36d2834d4",
    "1f559dccbd3738cb5f530a13e93b3427ac4a79a911f0a61163f171bdbc8a036056\
     536fb8d39fd09ba435e12d6e35a76031cec86fd5a68c8d5d354705642b6f4c3e",
    "1f16e758b4f8667b00fd0b01b8cab9239001b26d5bc20726c496fc1a435ce04e0f\
     1a82fa8cc4e6593ebc975d8bcccef11b3d48c3bd60d1ab460741b7760d2640bc",
];

const SECP256K1_PUBLIC_KEY: &str = "04ad8e7eb4f3a7d1a409fa7bdc7b79d8840fe746d3fa9ee17fee4f84631ec1430b\
     1d5b63f99b76e619f24d71f85a36200c03de3177e9bf92286488f7d9a8afd1a5";
const NIST256P1_PUBLIC_KEY: &str = "041c1a12ccb66da49db0272de25f629301c29b93eb9709ca2b52da74a09e32ce44\
     45ef8cf00700810e4e20cdbafd9118599d065b09d88773837eb3bbad84e9a094";

/// A 65-byte `header || r || s` fixture as the SDK returns it.
fn recoverable(fixture: &str, header_base: u8) -> RecoverableSignature {
    let fixture = arr::<65>(fixture);
    RecoverableSignature {
        signature: fixture[1..].try_into().unwrap(),
        recovery_id: fixture[0] - header_base,
    }
}

#[test]
fn ecdsa_signatures() {
    sdk_init();
    for (digest, expected) in DIGESTS.iter().zip(SECP256K1_SIGNATURES) {
        let digest = arr(digest);
        for canonical in [CanonicalSig::Any, CanonicalSig::Ethereum] {
            let signature =
                crypto::ecdsa_sign_digest(EcdsaCurve::Secp256k1, &ETH_PATH, &digest, canonical);
            assert!(signature.unwrap() == recoverable(expected, 27));
        }
    }
    for (digest, expected) in DIGESTS.iter().zip(NIST256P1_SIGNATURES) {
        let signature = crypto::ecdsa_sign_digest(
            EcdsaCurve::Nist256p1,
            &NIST_PATH,
            &arr(digest),
            CanonicalSig::Any,
        );
        // the fixtures' header is for a compressed public key
        assert!(signature.unwrap() == recoverable(expected, 31));
    }
    // Core signs Ethereum's canonical signatures on secp256k1 only
    let signature = crypto::ecdsa_sign_digest(
        EcdsaCurve::Nist256p1,
        &NIST_PATH,
        &arr(DIGESTS[0]),
        CanonicalSig::Ethereum,
    );
    assert!(matches!(signature, Err(Error::ServiceError)));
}

/// `n - s` of the `r || s` in `signature`, for the curve order `n`.
fn negate_s(signature: &[u8], n: &str) -> Vec<u8> {
    let n = unhex(n);
    let mut negated = signature.to_vec();
    let mut borrow = 0i16;
    for i in (0..32).rev() {
        let mut byte = i16::from(n[i]) - i16::from(signature[32 + i]) - borrow;
        borrow = i16::from(byte < 0);
        if byte < 0 {
            byte += 256;
        }
        negated[32 + i] = byte as u8;
    }
    negated
}

#[test]
fn ecdsa_verification() {
    sdk_init();
    // `EcdsaCurve` isn't `Copy`
    let curves = [
        (
            (|| EcdsaCurve::Secp256k1) as fn() -> EcdsaCurve,
            SECP256K1_SIGNATURES,
            SECP256K1_PUBLIC_KEY,
            "fffffffffffffffffffffffffffffffebaaedce6af48a03bbfd25e8cd0364141",
        ),
        (
            || EcdsaCurve::Nist256p1,
            NIST256P1_SIGNATURES,
            NIST256P1_PUBLIC_KEY,
            "ffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632551",
        ),
    ];
    for (curve, signatures, public_key, order) in curves {
        let uncompressed = unhex(public_key);
        let mut compressed = uncompressed[..33].to_vec();
        compressed[0] = 0x02 | (uncompressed[64] & 1);
        assert_eq!(
            crypto::ecdsa_uncompress_pubkey(curve(), &compressed[..].try_into().unwrap()).unwrap()
                [..],
            uncompressed[..]
        );
        for (i, signature) in signatures.iter().enumerate() {
            let (digest, signature) = (unhex(DIGESTS[i]), unhex(signature));
            let rs = &signature[1..];
            for key in [&compressed, &uncompressed] {
                crypto::ecdsa_verify_digest(curve(), key, rs, &digest).unwrap();
                // trezor-crypto also accepts a high `s`
                crypto::ecdsa_verify_digest(curve(), key, &negate_s(rs, order), &digest).unwrap();
            }
            let other_digest = unhex(DIGESTS[(i + 1) % DIGESTS.len()]);
            assert!(matches!(
                crypto::ecdsa_verify_digest(curve(), &compressed, rs, &other_digest),
                Err(Error::DataError("invalid signature"))
            ));
            // the recovery id, then `r || s`
            let recid = (signature[0] - 27) & 3;
            let mut recoverable = alloc::vec![recid];
            recoverable.extend_from_slice(rs);
            assert_eq!(
                crypto::ecdsa_recover_pubkey(curve(), &recoverable, &digest).unwrap(),
                uncompressed
            );
        }
        assert!(matches!(
            crypto::ecdsa_verify_digest(curve(), &compressed[1..], &[0; 64], &[0; 32]),
            Err(Error::DataError("invalid encoding"))
        ));
        assert!(matches!(
            crypto::ecdsa_recover_pubkey(curve(), &[4; 65], &[0; 32]),
            Err(Error::DataError("invalid encoding"))
        ));
    }
    // x = p is no point
    let mut not_a_point = [0xff; 33];
    not_a_point[0] = 0x02;
    assert!(matches!(
        crypto::ecdsa_uncompress_pubkey(EcdsaCurve::Secp256k1, &not_a_point),
        Err(Error::DataError("invalid public key"))
    ));
}

#[test]
fn ed25519() {
    sdk_init();
    let path = [44 | H, 148 | H, H];
    let public_key = unhex("2f22b9c62f08b774f3ebe6dd6e7db93c3ec2cbde0279561a3d9c5225b8c32292");
    let expected = unhex(
        "bc9a5a645f03feb3474e9388fe8d864b12de3908fd168738d51ede0ff74a4f92\
         260e478f31f29544ac94c5e44f3db4a90e6591c001bed2e1fae0855083c71e07",
    );
    let node = crypto::get_public_node(Curve::Ed25519, &path).unwrap();
    assert_eq!(node.public_key[1..], public_key[..]);
    let signature = crypto::ed25519_sign(&path, b"hello").unwrap();
    assert_eq!(signature[..], expected[..]);
    crypto::ed25519_verify(&public_key, &signature, b"hello").unwrap();
    assert!(matches!(
        crypto::ed25519_verify(&public_key, &signature, b"hallo"),
        Err(Error::DataError("invalid signature"))
    ));
    assert!(matches!(
        crypto::ed25519_verify(&public_key[1..], &signature, b"hello"),
        Err(Error::DataError("invalid public key"))
    ));
}

#[test]
fn address_macs() {
    sdk_init();
    let address = "0x73d0385F4d8E00C5e6504C6030F47BF6212736A8";
    let mac = crypto::get_address_mac(&ETH_PATH, address, 60).unwrap();
    assert_eq!(
        mac,
        arr::<32>("e541a033524647b3420c0c3d4178d8a65eadff5efb33479911aa2c0adcc046ab")
    );
    crypto::check_address_mac(&ETH_PATH, &mac, address, 60).unwrap();
    assert!(matches!(
        crypto::check_address_mac(&ETH_PATH, &mac, address, 61),
        Err(Error::ServiceError)
    ));
}

#[test]
fn base58() {
    sdk_init();
    let data = b"\x00\x00trezor";
    assert_eq!(crypto::base58_encode(data), "11zzFj2ZCm");
    assert_eq!(crypto::base58_decode("11zzFj2ZCm").unwrap(), data);
    assert_eq!(crypto::base58check_encode(data), "117YSwxtyqk6LrZK");
    assert_eq!(
        crypto::base58check_decode("117YSwxtyqk6LrZK").unwrap(),
        data
    );
    for invalid in ["11zzFj2ZC0", "117YSwxtyqk6LrZL"] {
        assert!(crypto::base58check_decode(invalid).is_err());
    }
    assert!(crypto::base58_decode("0").is_err());
}

#[test]
fn ui_is_stopped() {
    sdk_init();
    // as once Core has asked the app to stop
    assert!(matches!(ui::progress("Signing", 1, 2), Err(Error::Stopped)));
}

#[test]
fn time_passes() {
    sdk_init();
    let start = systick_ms();
    Timeout::ms(20).sleep();
    assert!(systick_ms().wrapping_sub(start) >= 20);
}
