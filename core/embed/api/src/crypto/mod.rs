use rkyv::rancor::Failure;
use rtl::unwrap;
use stabby::boxed::BoxedSlice;
use stabby::slice::Slice;
use stabby::str::Str;
use stabby::string::String;
use trezor_app_sdk::traits::crypto::{
    BoxedHasher, CanonicalSig, CryptoError, CryptoV1, Curve, EcdsaCurve, HashingAlgorithm,
    HmacAlgorithm, RecoverableSignature, XPUB_RAW_LEN,
};
use trezor_app_sdk::traits::high_trust::XPRV_RAW_LEN;
use trezor_app_sdk::traits::util::{CoreServiceError, FastResult, ServiceResult, TIMEOUT_MAX};
use zeroize::Zeroize;

use crate::crypto_ipc::{RANDOM_BYTES_MAX, TrezorCryptoEnum, TrezorCryptoResult};
use crate::wire::{CoreIpcService, MSG_ID_ERROR, call_failed, ipc_call, service_error, to_bytes};

/// A failed call into Core's crypto service, as reported to the app.
type CryptoCallError = CoreServiceError<CryptoError>;

fn unexpected_response() -> CryptoCallError {
    call_failed("unexpected crypto response")
}

mod hashers;

/// Serializes `value` and sends it to Core's crypto service, returning the
/// raw response bytes. Each `CryptoV1` method reads the [`TrezorCryptoResult`]
/// shape it expects out of them with one of the `expect_*` helpers below, and
/// copies out its own return value before the buffer goes out of scope.
fn ipc_crypto_call(value: &TrezorCryptoEnum) -> Result<BoxedSlice<u8>, CryptoCallError> {
    let bytes = to_bytes(value).map_err(|_| call_failed("failed to serialize crypto request"))?;
    let id = value.id() as u16;
    let (response_id, data) =
        ipc_call(CoreIpcService::Crypto.into(), id, &bytes, TIMEOUT_MAX).map_err(service_error)?;
    if response_id == MSG_ID_ERROR {
        // Core has logged why
        return Err(CoreServiceError::ServiceCallFailed);
    }
    // Core answers with the id of the request
    if response_id != id {
        return Err(unexpected_response());
    }
    Ok(data)
}

/// The archived [`TrezorCryptoResult`] in a crypto service response.
fn access_result(data: &[u8]) -> Result<&rkyv::Archived<TrezorCryptoResult<'_>>, CryptoCallError> {
    rkyv::access::<rkyv::Archived<TrezorCryptoResult>, Failure>(data)
        .map_err(|_| call_failed("failed to decode crypto response"))
}

/// A `Bytes` result.
fn expect_bytes(data: &[u8]) -> Result<&[u8], CryptoCallError> {
    match access_result(data)? {
        rkyv::Archived::<TrezorCryptoResult>::Bytes(bytes) => Ok(bytes.as_ref()),
        _ => Err(unexpected_response()),
    }
}

/// A `Bytes` result of exactly `N` bytes.
fn expect_array<const N: usize>(data: &[u8]) -> Result<[u8; N], CryptoCallError> {
    expect_bytes(data)?
        .try_into()
        .map_err(|_| unexpected_response())
}

/// A `Boolean` result.
fn expect_bool(data: &[u8]) -> Result<bool, CryptoCallError> {
    match access_result(data)? {
        rkyv::Archived::<TrezorCryptoResult>::Boolean(value) => Ok(*value),
        _ => Err(unexpected_response()),
    }
}

/// The node at `address_n` on `curve` with its private key, which Core serves
/// to high-trust apps only.
pub(crate) fn get_private_node(
    curve: Curve,
    address_n: &[u32],
) -> Result<[u8; XPRV_RAW_LEN], CryptoCallError> {
    let mut data = ipc_crypto_call(&TrezorCryptoEnum::GetPrivateNode {
        curve: curve as u8,
        address_n: address_n.into(),
    })?;
    let node = expect_array::<XPRV_RAW_LEN>(&data);
    data.as_mut().zeroize();
    node
}

/// Fills `buffer` with random bytes from Core, which serves them to high-trust
/// apps only, in requests of up to [`RANDOM_BYTES_MAX`] bytes.
pub(crate) fn fill_random_buffer(buffer: &mut [u8]) -> Result<(), CryptoCallError> {
    for chunk in buffer.chunks_mut(RANDOM_BYTES_MAX) {
        let mut data = ipc_crypto_call(&TrezorCryptoEnum::RandomBytes {
            len: chunk.len() as u32,
        })?;
        let copied = match expect_bytes(&data) {
            Ok(bytes) if bytes.len() == chunk.len() => {
                chunk.copy_from_slice(bytes);
                Ok(())
            }
            Ok(_) => Err(unexpected_response()),
            Err(e) => Err(e),
        };
        data.as_mut().zeroize();
        copied?;
    }
    Ok(())
}

/// Maps an [`EcdsaCurve`] to the curve `crypto::ecdsa` understands.
fn ecdsa_curve(curve: EcdsaCurve) -> crypto::ecdsa::Curve {
    match curve {
        EcdsaCurve::Secp256k1 => crypto::ecdsa::Curve::Secp256k1,
        EcdsaCurve::Nist256p1 => crypto::ecdsa::Curve::Nist256p1,
    }
}

/// Verifies `signature` of `digest` against `public_key`.
fn ecdsa_verify(
    curve: EcdsaCurve,
    public_key: &[u8],
    signature: &[u8],
    digest: &[u8],
) -> Result<(), CryptoError> {
    // compressed (0x02/0x03) or uncompressed (0x04) SEC1 key
    match public_key.first() {
        Some(0x02 | 0x03)
            if public_key.len() == crypto::ecdsa::ECDSA_PUBLIC_KEY_COMPRESSED_SIZE => {}
        Some(0x04) if public_key.len() == crypto::ecdsa::ECDSA_PUBLIC_KEY_SIZE => {}
        _ => return Err(CryptoError::InvalidEncoding),
    }
    let signature: &crypto::ecdsa::EcdsaSignature = signature
        .try_into()
        .map_err(|_| CryptoError::InvalidEncoding)?;
    let digest: &crypto::ecdsa::EcdsaDigest = digest
        .try_into()
        .map_err(|_| CryptoError::InvalidEncoding)?;
    // not via key recovery: only `verify_digest` rejects a zero digest, whose
    // signatures can be forged
    crypto::ecdsa::verify_digest(ecdsa_curve(curve), public_key, signature, digest)
        .map_err(|_| CryptoError::InvalidSignature)
}

pub struct TrezorCryptoV1Impl;

impl CryptoV1 for TrezorCryptoV1Impl {
    extern "C" fn get_hasher(&self, algorithm: HashingAlgorithm) -> BoxedHasher {
        match algorithm {
            HashingAlgorithm::Sha256 => hashers::Sha256::new().into(),
            HashingAlgorithm::Sha512 => hashers::Sha512::new().into(),
            HashingAlgorithm::Sha3_256 => hashers::Sha3::new(256, false).into(),
            HashingAlgorithm::Keccak256 => hashers::Sha3::new(256, true).into(),
            HashingAlgorithm::Sha3_512 => hashers::Sha3::new(512, false).into(),
            HashingAlgorithm::Keccak512 => hashers::Sha3::new(512, true).into(),
        }
    }

    extern "C" fn get_hmac<'a>(&self, algorithm: HmacAlgorithm, key: Slice<'a, u8>) -> BoxedHasher {
        match algorithm {
            HmacAlgorithm::Sha256 => hashers::HmacSha256::new(key.as_slice()).into(),
            HmacAlgorithm::Sha512 => hashers::HmacSha512::new(key.as_slice()).into(),
        }
    }

    extern "C" fn get_public_node<'a>(
        &self,
        curve: Curve,
        address_n: Slice<'a, u32>,
    ) -> ServiceResult<[u8; XPUB_RAW_LEN], CryptoError> {
        (|| {
            let data = ipc_crypto_call(&TrezorCryptoEnum::GetPublicNode {
                curve: curve as u8,
                address_n: address_n.as_slice().into(),
            })?;
            expect_array::<XPUB_RAW_LEN>(&data)
        })()
        .into()
    }

    extern "C" fn ecdsa_sign_digest<'a>(
        &self,
        curve: EcdsaCurve,
        address_n: Slice<'a, u32>,
        digest: &'a [u8; 32],
        canonical: CanonicalSig,
    ) -> ServiceResult<RecoverableSignature, CryptoError> {
        (|| {
            let data = ipc_crypto_call(&TrezorCryptoEnum::EcdsaSignDigest {
                curve: curve as u8,
                address_n: address_n.as_slice().into(),
                digest: *digest,
                canonical: canonical as u8,
            })?;
            // Core answers with the recovery id followed by `r ‖ s`
            let [recovery_id, signature @ ..] = expect_array::<65>(&data)?;
            if recovery_id > 3 {
                return Err(unexpected_response());
            }
            Ok(RecoverableSignature {
                signature,
                recovery_id,
            })
        })()
        .into()
    }

    extern "C" fn ed25519_sign<'a>(
        &self,
        address_n: Slice<'a, u32>,
        message: Slice<'a, u8>,
    ) -> ServiceResult<[u8; 64], CryptoError> {
        (|| {
            let data = ipc_crypto_call(&TrezorCryptoEnum::Ed25519Sign {
                address_n: address_n.as_slice().into(),
                message: message.as_slice().into(),
            })?;
            expect_array::<64>(&data)
        })()
        .into()
    }

    extern "C" fn check_address_mac<'a>(
        &self,
        address_n: Slice<'a, u32>,
        mac: &'a [u8; 32],
        address: Str<'a>,
        slip44: u32,
    ) -> ServiceResult<(), CryptoError> {
        (|| {
            let data = ipc_crypto_call(&TrezorCryptoEnum::CheckAddressMac {
                address_n: address_n.as_slice().into(),
                mac: *mac,
                address: address.as_str().into(),
                slip44,
            })?;
            match expect_bool(&data)? {
                true => Ok(()),
                // a wrong MAC comes back as `MSG_ID_ERROR`
                false => Err(CoreServiceError::ServiceCallFailed),
            }
        })()
        .into()
    }

    extern "C" fn get_address_mac<'a>(
        &self,
        address_n: Slice<'a, u32>,
        address: Str<'a>,
        slip44: u32,
    ) -> ServiceResult<[u8; 32], CryptoError> {
        (|| {
            let data = ipc_crypto_call(&TrezorCryptoEnum::GetAddressMac {
                address_n: address_n.as_slice().into(),
                address: address.as_str().into(),
                slip44,
            })?;
            expect_array::<32>(&data)
        })()
        .into()
    }

    extern "C" fn ecdsa_verify_digest<'a>(
        &self,
        curve: EcdsaCurve,
        public_key: Slice<'a, u8>,
        signature: Slice<'a, u8>,
        digest: Slice<'a, u8>,
    ) -> FastResult<(), CryptoError> {
        ecdsa_verify(
            curve,
            public_key.as_slice(),
            signature.as_slice(),
            digest.as_slice(),
        )
        .into()
    }

    extern "C" fn ecdsa_recover_pubkey<'a>(
        &self,
        curve: EcdsaCurve,
        signature: Slice<'a, u8>,
        digest: Slice<'a, u8>,
    ) -> FastResult<BoxedSlice<u8>, CryptoError> {
        (|| {
            let curve = ecdsa_curve(curve);
            let (recid_byte, rs) = signature
                .as_slice()
                .split_first()
                .ok_or(CryptoError::InvalidEncoding)?;
            let recid = crypto::ecdsa::RecId::try_new(*recid_byte)
                .map_err(|_| CryptoError::InvalidEncoding)?;
            let rs: &crypto::ecdsa::EcdsaSignature =
                rs.try_into().map_err(|_| CryptoError::InvalidEncoding)?;
            let digest: &crypto::ecdsa::EcdsaDigest = digest
                .as_slice()
                .try_into()
                .map_err(|_| CryptoError::InvalidEncoding)?;
            let pubkey = crypto::ecdsa::verify_recover(curve, rs, recid, digest)
                .map_err(|_| CryptoError::InvalidSignature)?;
            Ok(BoxedSlice::from(&pubkey[..]))
        })()
        .into()
    }

    extern "C" fn ecdsa_uncompress_pubkey<'a>(
        &self,
        curve: EcdsaCurve,
        public_key: &'a [u8; 33],
    ) -> FastResult<[u8; 65], CryptoError> {
        crypto::ecdsa::uncompress_pubkey(ecdsa_curve(curve), public_key)
            .map_err(|_| CryptoError::InvalidPublicKey)
            .into()
    }

    extern "C" fn ed25519_verify<'a>(
        &self,
        public_key: Slice<'a, u8>,
        signature: Slice<'a, u8>,
        message: Slice<'a, u8>,
    ) -> FastResult<(), CryptoError> {
        (|| {
            let public_key: &crypto::ed25519::PublicKey = public_key
                .as_slice()
                .try_into()
                .map_err(|_| CryptoError::InvalidPublicKey)?;
            let signature: &crypto::ed25519::Signature = signature
                .as_slice()
                .try_into()
                .map_err(|_| CryptoError::InvalidEncoding)?;
            crypto::ed25519::verify(message.as_slice(), public_key, signature)
                .map_err(|_| CryptoError::InvalidSignature)
        })()
        .into()
    }

    extern "C" fn base58_encode<'a>(&self, data: Slice<'a, u8>) -> String {
        let mut buffer = alloc::vec![0u8; crypto::base58::encoded_len_max(data.len())];
        // Can't fail: only a short buffer is an error, `encoded_len_max` never is.
        // So the API returns a plain `String`, with no error to pass up.
        String::from(unwrap!(crypto::base58::encode_str(
            data.as_slice(),
            &mut buffer
        )))
    }

    extern "C" fn base58_decode<'a>(
        &self,
        data: Str<'a>,
    ) -> FastResult<BoxedSlice<u8>, CryptoError> {
        let mut buffer = alloc::vec![0u8; crypto::base58::decoded_len_max(data.as_str())];
        crypto::base58::decode(data.as_str(), &mut buffer)
            .map(|len| BoxedSlice::from(&buffer[..len]))
            .map_err(|_| CryptoError::InvalidEncoding)
            .into()
    }

    extern "C" fn base58check_encode<'a>(&self, data: Slice<'a, u8>) -> String {
        let encoded_len =
            crypto::base58::encoded_len_max(data.len() + crypto::base58::CHECKSUM_LEN);
        let mut buffer = alloc::vec![0u8; encoded_len];
        // Can't fail: only a short buffer is an error, `encoded_len_max` never is.
        // So the API returns a plain `String`, with no error to pass up.
        String::from(unwrap!(crypto::base58::encode_check_str(
            data.as_slice(),
            &mut buffer
        )))
    }

    extern "C" fn base58check_decode<'a>(
        &self,
        data: Str<'a>,
    ) -> FastResult<BoxedSlice<u8>, CryptoError> {
        // Also holds the checksum, which `decoded_len_max` accounts for.
        let mut buffer = alloc::vec![0u8; crypto::base58::decoded_len_max(data.as_str())];
        crypto::base58::decode_check(data.as_str(), &mut buffer)
            .map(|len| BoxedSlice::from(&buffer[..len]))
            .map_err(|_| CryptoError::InvalidEncoding)
            .into()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn hex_arr<const N: usize>(s: &str) -> [u8; N] {
        hex::decode(s).unwrap().try_into().unwrap()
    }

    #[test]
    fn zero_digest_forgery_rejected() {
        // with a zero digest, `r = s = Q.x` verifies for any key `Q`; the
        // curves' generators as keys
        let keys = [
            (
                EcdsaCurve::Secp256k1,
                "0279be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798",
            ),
            (
                EcdsaCurve::Nist256p1,
                "036b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296",
            ),
        ];
        for (curve, key) in keys {
            let key: [u8; 33] = hex_arr(key);
            let mut signature = [0u8; 64];
            signature[..32].copy_from_slice(&key[1..]);
            signature[32..].copy_from_slice(&key[1..]);
            assert!(matches!(
                ecdsa_verify(curve, &key, &signature, &[0; 32]),
                Err(CryptoError::InvalidSignature)
            ));
        }
    }

    struct Vector {
        curve: EcdsaCurve,
        // uncompressed SEC1
        key: [u8; 65],
        signature: [u8; 64],
        digest: [u8; 32],
    }

    // a valid signature on each curve
    fn vectors() -> [Vector; 2] {
        [
            // RFC 6979 A.2.5: P-256, SHA-256, "sample"
            Vector {
                curve: EcdsaCurve::Nist256p1,
                key: hex_arr(
                    "0460fed4ba255a9d31c961eb74c6356d68c049b8923b61fa6ce669622e60f29fb67903fe1008b8bc99a41ae9e95628bc64f2f1b20c2d7e9f5177a3c294d4462299",
                ),
                signature: hex_arr(
                    "efd48b2aacb6a8fd1140dd9cd45e81d69d2c877b56aaf991c34d0ea84eaf3716f7cb1c942d657c41d436c7a1b6e29f65f3e900dbb9aff4064dc4ab2f843acda8",
                ),
                digest: crypto::sha256::Sha256::digest(b"sample"),
            },
            // python-ecdsa's RFC 6979 secp256k1 vector: private key 1,
            // SHA-256, "Satoshi Nakamoto"
            Vector {
                curve: EcdsaCurve::Secp256k1,
                key: hex_arr(
                    "0479be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798483ada7726a3c4655da4fbfc0e1108a8fd17b448a68554199c47d08ffb10d4b8",
                ),
                signature: hex_arr(
                    "934b1ea10a4b3c1757e2b0c017d0b6143ce3c9a7e6a4a49860d7a6ab210ee3d8dbbd3162d46e9f9bef7feb87c16dc13b4f6568a87f4e83f728e2443ba586675c",
                ),
                digest: crypto::sha256::Sha256::digest(b"Satoshi Nakamoto"),
            },
        ]
    }

    // `EcdsaCurve` is neither `Copy` nor `Clone`
    fn same(curve: &EcdsaCurve) -> EcdsaCurve {
        match curve {
            EcdsaCurve::Secp256k1 => EcdsaCurve::Secp256k1,
            EcdsaCurve::Nist256p1 => EcdsaCurve::Nist256p1,
        }
    }

    fn compressed(key: &[u8; 65]) -> [u8; 33] {
        let mut out = [0u8; 33];
        out[0] = 0x02 | (key[64] & 1);
        out[1..].copy_from_slice(&key[1..33]);
        out
    }

    #[test]
    fn valid_signature_verifies() {
        for v in vectors() {
            assert!(ecdsa_verify(same(&v.curve), &v.key, &v.signature, &v.digest).is_ok());
            let key = compressed(&v.key);
            assert!(ecdsa_verify(same(&v.curve), &key, &v.signature, &v.digest).is_ok());
        }
    }

    #[test]
    fn invalid_signature_rejected() {
        for v in vectors() {
            let mut signature = v.signature;
            signature[63] ^= 1;
            let mut digest = v.digest;
            digest[0] ^= 1;
            let other = match &v.curve {
                EcdsaCurve::Secp256k1 => EcdsaCurve::Nist256p1,
                EcdsaCurve::Nist256p1 => EcdsaCurve::Secp256k1,
            };
            for (curve, signature, digest) in [
                (same(&v.curve), &signature, &v.digest),
                (same(&v.curve), &v.signature, &digest),
                // a mapping of one curve to the other would pass the others
                (other, &v.signature, &v.digest),
            ] {
                assert!(matches!(
                    ecdsa_verify(curve, &v.key, signature, digest),
                    Err(CryptoError::InvalidSignature)
                ));
            }
        }
    }

    #[test]
    fn malformed_input_rejected() {
        let v = &vectors()[0];
        let compressed = compressed(&v.key);
        let mut wrong_prefix = v.key;
        wrong_prefix[0] = 0x05;
        let mut short_prefix = v.key;
        short_prefix[0] = 0x02;
        let keys: [&[u8]; 5] = [
            &[],
            &wrong_prefix,
            // a compressed prefix on an uncompressed key, and vice versa
            &short_prefix,
            &[&[0x04][..], &compressed[1..]].concat(),
            &compressed[..32],
        ];
        for key in keys {
            assert!(matches!(
                ecdsa_verify(same(&v.curve), key, &v.signature, &v.digest),
                Err(CryptoError::InvalidEncoding)
            ));
        }
        for (signature, digest) in [
            (&v.signature[..63], &v.digest[..]),
            (&[&v.signature[..], &[0][..]].concat()[..], &v.digest[..]),
            (&v.signature[..], &v.digest[..31]),
            (&v.signature[..], &[&v.digest[..], &[0][..]].concat()[..]),
        ] {
            assert!(matches!(
                ecdsa_verify(same(&v.curve), &v.key, signature, digest),
                Err(CryptoError::InvalidEncoding)
            ));
        }
    }
}
