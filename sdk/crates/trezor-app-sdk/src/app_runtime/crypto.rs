//! Keys, signatures and hashes.
//!
//! - Core does everything that needs the seed: public keys, signing and
//!   address MACs. It allows only the curves and paths in the app's manifest.
//! - Hashing, HMAC, signature checks and Base58 need no secret and run in the
//!   app.
//!
//! The examples derive keys on the `m/44'/60'/0'/0/0` path of the mock's
//! seed.

use alloc::string::String;
use alloc::vec::Vec;

use stabby::slice::Slice;

use crate::app_runtime::get_crypto_or_die;
pub use crate::traits::crypto::{
    BoxedHasher, CanonicalSig, Curve, EcdsaCurve, HashingAlgorithm, HmacAlgorithm,
    RecoverableSignature, XPUB_RAW_LEN,
};
use crate::traits::crypto::{CryptoV1Dyn as _, HasherDynMut};
use crate::{IntoAppResult, Result, ResultExt};

/// A streaming hasher for `algorithm`, fed and finalized through
/// [`HasherExt`].
///
/// # Example
///
/// ```
/// # trezor_app_sdk::mock::sdk_init();
/// use trezor_app_sdk::crypto::{self, HasherExt, HashingAlgorithm};
///
/// let mut hasher = crypto::get_hasher(HashingAlgorithm::Sha256);
/// hasher.update(b"da");
/// hasher.update(b"ta");
/// let digest = hasher.finalize();
/// # let hex: String = digest.as_ref().iter().map(|b| format!("{b:02x}")).collect();
/// # assert_eq!(hex, "3a6eb0790f39ac87c94f3856b2dd2c5d110e6811602261a9a923d3bb23adc8b7");
/// ```
pub fn get_hasher(algorithm: HashingAlgorithm) -> BoxedHasher {
    get_crypto_or_die().get_hasher(algorithm)
}

/// An HMAC over `algorithm` keyed with `key`, fed and finalized through
/// [`HasherExt`].
///
/// # Example
///
/// ```
/// # trezor_app_sdk::mock::sdk_init();
/// use trezor_app_sdk::crypto::{self, HasherExt, HmacAlgorithm};
///
/// let mut hmac = crypto::get_hmac(HmacAlgorithm::Sha256, b"key");
/// hmac.update(b"The quick brown fox jumps over the lazy dog");
/// let tag = hmac.finalize();
/// # let hex: String = tag.as_ref().iter().map(|b| format!("{b:02x}")).collect();
/// # assert_eq!(hex, "f7bc83f430538424b13298e6aa6fb143ef4d59a14946175997479dbc2d1a3cd8");
/// ```
pub fn get_hmac(algorithm: HmacAlgorithm, key: &[u8]) -> BoxedHasher {
    get_crypto_or_die().get_hmac(algorithm, key.into())
}

/// Feeds and finalizes a [`BoxedHasher`], see [`get_hasher`].
pub trait HasherExt {
    /// Feeds more input into the hash state.
    fn update(&mut self, input: &[u8]);
    /// Returns the digest, consuming the hasher.
    fn finalize(self) -> impl AsRef<[u8]>;
}

impl HasherExt for BoxedHasher {
    fn update(&mut self, input: &[u8]) {
        HasherDynMut::update(self, Slice::from(input));
    }

    fn finalize(mut self) -> impl AsRef<[u8]> {
        HasherDynMut::finalize(&mut self)
    }
}

/// A derived public node, see [`get_public_node`].
#[derive(Clone, PartialEq, Eq)]
pub struct PublicNode {
    /// Depth in the derivation tree, 0 for the master node.
    pub depth: u8,
    /// Fingerprint of the parent node.
    pub fingerprint: u32,
    /// Index within the parent; hardened indices have the top bit set.
    pub child_num: u32,
    /// Chain code, needed to derive child public keys.
    pub chain_code: [u8; 32],
    /// Compressed public key; on Ed25519 and Curve25519 `0x00` followed by
    /// the 32-byte key.
    pub public_key: [u8; 33],
}

impl PublicNode {
    fn from_raw(raw: &[u8; XPUB_RAW_LEN]) -> Self {
        // the field sizes add up to `XPUB_RAW_LEN`, so the unwraps cannot fail
        const _: () = assert!(XPUB_RAW_LEN == 1 + 4 + 4 + 32 + 33);
        let (depth, rest) = raw.split_first_chunk::<1>().unwrap();
        let (fingerprint, rest) = rest.split_first_chunk::<4>().unwrap();
        let (child_num, rest) = rest.split_first_chunk::<4>().unwrap();
        let (chain_code, public_key) = rest.split_first_chunk::<32>().unwrap();
        Self {
            depth: depth[0],
            fingerprint: u32::from_be_bytes(*fingerprint),
            child_num: u32::from_be_bytes(*child_num),
            chain_code: *chain_code,
            public_key: public_key.try_into().unwrap(),
        }
    }

    /// The node as an xpub with `version` as its version bytes, before
    /// base58check encoding.
    ///
    /// # Example
    ///
    /// ```
    /// # trezor_app_sdk::mock::sdk_init();
    /// use trezor_app_sdk::crypto::{self, Curve};
    ///
    /// let node = crypto::get_public_node(Curve::Secp256k1, &[0x8000_002c])?;
    /// let raw = node.serialize(0x0488_b21e);
    /// assert_eq!(crypto::base58check_encode(&raw), node.to_xpub(0x0488_b21e));
    /// # Ok::<(), trezor_app_sdk::Error>(())
    /// ```
    pub fn serialize(&self, version: u32) -> [u8; 4 + XPUB_RAW_LEN] {
        let mut data = [0u8; 4 + XPUB_RAW_LEN];
        data[..4].copy_from_slice(&version.to_be_bytes());
        data[4] = self.depth;
        data[5..9].copy_from_slice(&self.fingerprint.to_be_bytes());
        data[9..13].copy_from_slice(&self.child_num.to_be_bytes());
        data[13..45].copy_from_slice(&self.chain_code);
        data[45..].copy_from_slice(&self.public_key);
        data
    }

    /// The node as a base58check xpub with `version` as its version bytes,
    /// such as `0x0488_b21e` for "xpub".
    ///
    /// # Example
    ///
    /// ```
    /// # trezor_app_sdk::mock::sdk_init();
    /// use trezor_app_sdk::crypto::{self, Curve};
    ///
    /// // m/44'/60'/0'
    /// let path = [0x8000_002c, 0x8000_003c, 0x8000_0000];
    /// let node = crypto::get_public_node(Curve::Secp256k1, &path)?;
    /// let xpub = node.to_xpub(0x0488_b21e);
    /// # assert!(xpub.starts_with("xpub"));
    /// # Ok::<(), trezor_app_sdk::Error>(())
    /// ```
    pub fn to_xpub(&self, version: u32) -> String {
        base58check_encode(&self.serialize(version))
    }
}

/// Derives the public node for `address_n` on `curve`.
///
/// # Errors
///
/// [`Error::ServiceError`](crate::Error::ServiceError) if the manifest does
/// not allow the curve and path, or the curve cannot derive it.
///
/// # Example
///
/// ```
/// # trezor_app_sdk::mock::sdk_init();
/// use trezor_app_sdk::crypto::{self, Curve};
///
/// // m/44'/60'/0'/0/0
/// let path = [0x8000_002c, 0x8000_003c, 0x8000_0000, 0, 0];
/// let node = crypto::get_public_node(Curve::Secp256k1, &path)?;
/// let public_key: [u8; 33] = node.public_key;
/// # assert_eq!(node.depth, 5);
/// # Ok::<(), trezor_app_sdk::Error>(())
/// ```
pub fn get_public_node(curve: Curve, address_n: &[u32]) -> Result<PublicNode> {
    get_crypto_or_die()
        .get_public_node(curve, address_n.into())
        .into_app_result()
        .c()
        .map(|raw| PublicNode::from_raw(&raw))
}

/// Signs a 32-byte digest with the ECDSA key at `address_n` on `curve`. For
/// Ed25519 see [`ed25519_sign`].
///
/// `canonical` constrains a secp256k1 signature further, such as
/// [`CanonicalSig::Ethereum`]; other curves accept only [`CanonicalSig::Any`].
///
/// # Example
///
/// ```
/// # trezor_app_sdk::mock::sdk_init();
/// use trezor_app_sdk::crypto::{self, CanonicalSig, EcdsaCurve, HasherExt, HashingAlgorithm};
///
/// let path = [0x8000_002c, 0x8000_003c, 0x8000_0000, 0, 0];
/// let mut hasher = crypto::get_hasher(HashingAlgorithm::Keccak256);
/// hasher.update(b"transaction");
/// let mut digest = [0; 32];
/// digest.copy_from_slice(hasher.finalize().as_ref());
///
/// let signature =
///     crypto::ecdsa_sign_digest(EcdsaCurve::Secp256k1, &path, &digest, CanonicalSig::Ethereum)?;
/// let v = 27 + signature.recovery_id;
/// # assert!(v == 27 || v == 28);
/// # Ok::<(), trezor_app_sdk::Error>(())
/// ```
pub fn ecdsa_sign_digest(
    curve: EcdsaCurve,
    address_n: &[u32],
    digest: &[u8; 32],
    canonical: CanonicalSig,
) -> Result<RecoverableSignature> {
    get_crypto_or_die()
        .ecdsa_sign_digest(curve, address_n.into(), digest, canonical)
        .into_app_result()
        .c()
}

/// Signs `message` with the Ed25519 key at `address_n`.
///
/// # Example
///
/// ```
/// # trezor_app_sdk::mock::sdk_init();
/// use trezor_app_sdk::crypto;
///
/// // m/44'/501'/0'/0', all hardened as SLIP-10 requires
/// let path = [0x8000_002c, 0x8000_01f5, 0x8000_0000, 0x8000_0000];
/// let signature: [u8; 64] = crypto::ed25519_sign(&path, b"message")?;
/// # let node = crypto::get_public_node(crypto::Curve::Ed25519, &path)?;
/// # crypto::ed25519_verify(&node.public_key[1..], &signature, b"message")?;
/// # Ok::<(), trezor_app_sdk::Error>(())
/// ```
pub fn ed25519_sign(address_n: &[u32], message: &[u8]) -> Result<[u8; 64]> {
    get_crypto_or_die()
        .ed25519_sign(address_n.into(), message.into())
        .into_app_result()
        .c()
}

/// Checks a MAC from [`get_address_mac`] against `address_n`, `address` and
/// the coin type `slip44`.
///
/// # Errors
///
/// [`Error::ServiceError`](crate::Error::ServiceError) if the MAC does not
/// match.
///
/// # Example
///
/// ```
/// # trezor_app_sdk::mock::sdk_init();
/// use trezor_app_sdk::crypto;
///
/// let path = [0x8000_002c, 0x8000_003c, 0x8000_0000, 0, 0];
/// let address = "0x73d0385F4d8E00C5e6504C6030F47BF6212736A8";
/// let mac = crypto::get_address_mac(&path, address, 60)?;
/// crypto::check_address_mac(&path, &mac, address, 60)?;
/// # let wrong = crypto::check_address_mac(&path, &mac, address, 61);
/// # assert!(matches!(wrong, Err(trezor_app_sdk::Error::ServiceError)));
/// # Ok::<(), trezor_app_sdk::Error>(())
/// ```
pub fn check_address_mac(
    address_n: &[u32],
    mac: &[u8; 32],
    address: &str,
    slip44: u32,
) -> Result<()> {
    get_crypto_or_die()
        .check_address_mac(address_n.into(), mac, address.into(), slip44)
        .into_app_result()
        .c()
}

/// A MAC binding `address` to `address_n` and the coin type `slip44`, so the
/// host can hand the address back later and [`check_address_mac`] proves it
/// without a new derivation.
///
/// Core checks `address_n` against the manifest, but neither `address` nor
/// `slip44`: pass only the address derived from `address_n`, and the app's
/// own coin type.
///
/// # Example
///
/// ```
/// # trezor_app_sdk::mock::sdk_init();
/// use trezor_app_sdk::crypto;
///
/// let path = [0x8000_002c, 0x8000_003c, 0x8000_0000, 0, 0];
/// let address = "0x73d0385F4d8E00C5e6504C6030F47BF6212736A8";
/// let mac: [u8; 32] = crypto::get_address_mac(&path, address, 60)?;
/// # Ok::<(), trezor_app_sdk::Error>(())
/// ```
pub fn get_address_mac(address_n: &[u32], address: &str, slip44: u32) -> Result<[u8; 32]> {
    get_crypto_or_die()
        .get_address_mac(address_n.into(), address.into(), slip44)
        .into_app_result()
        .c()
}

/// Verifies a 64-byte `r ‖ s` ECDSA `signature` of `digest` against
/// `public_key`, compressed or uncompressed SEC1.
///
/// Hash the signed data in the app; never take `digest` from the host: for a
/// digest that is zero modulo the curve order, anyone can forge a signature.
///
/// # Errors
///
/// [`Error::DataError`](crate::Error::DataError) if the key or the signature
/// is invalid, or the signature does not match.
///
/// # Example
///
/// ```
/// # trezor_app_sdk::mock::sdk_init();
/// use trezor_app_sdk::Result;
/// use trezor_app_sdk::crypto::{self, EcdsaCurve, HasherExt, HashingAlgorithm};
///
/// fn verify(public_key: &[u8], signature: &[u8], message: &[u8]) -> Result<()> {
///     let mut hasher = crypto::get_hasher(HashingAlgorithm::Sha256);
///     hasher.update(message);
///     let digest = hasher.finalize();
///     crypto::ecdsa_verify_digest(EcdsaCurve::Secp256k1, public_key, signature, digest.as_ref())
/// }
/// # let path = [0x8000_002c, 0x8000_003c, 0x8000_0000, 0, 0];
/// # let node = crypto::get_public_node(crypto::Curve::Secp256k1, &path)?;
/// # let mut hasher = crypto::get_hasher(HashingAlgorithm::Sha256);
/// # hasher.update(b"message");
/// # let mut digest = [0; 32];
/// # digest.copy_from_slice(hasher.finalize().as_ref());
/// # let signature = crypto::ecdsa_sign_digest(EcdsaCurve::Secp256k1, &path, &digest, crypto::CanonicalSig::Any)?;
/// # verify(&node.public_key, &signature.signature, b"message")?;
/// # let wrong = verify(&node.public_key, &signature.signature, b"other");
/// # assert!(matches!(wrong, Err(trezor_app_sdk::Error::DataError(_))));
/// # Ok::<(), trezor_app_sdk::Error>(())
/// ```
pub fn ecdsa_verify_digest(
    curve: EcdsaCurve,
    public_key: &[u8],
    signature: &[u8],
    digest: &[u8],
) -> Result<()> {
    get_crypto_or_die()
        .ecdsa_verify_digest(curve, public_key.into(), signature.into(), digest.into())
        .into_app_result()
        .c()
}

/// Recovers the uncompressed public key that made an ECDSA `signature` of
/// `digest`. `signature` is 65 bytes: the recovery id (`0..=3`) followed by
/// `r ‖ s`.
///
/// # Example
///
/// ```
/// # trezor_app_sdk::mock::sdk_init();
/// use trezor_app_sdk::crypto::{self, CanonicalSig, EcdsaCurve};
///
/// let path = [0x8000_002c, 0x8000_003c, 0x8000_0000, 0, 0];
/// let digest = [7; 32];
/// let signed = crypto::ecdsa_sign_digest(EcdsaCurve::Secp256k1, &path, &digest, CanonicalSig::Any)?;
///
/// let mut signature = [0; 65];
/// signature[0] = signed.recovery_id;
/// signature[1..].copy_from_slice(&signed.signature);
/// let public_key = crypto::ecdsa_recover_pubkey(EcdsaCurve::Secp256k1, &signature, &digest)?;
/// # let node = crypto::get_public_node(crypto::Curve::Secp256k1, &path)?;
/// # assert_eq!(public_key, crypto::ecdsa_uncompress_pubkey(EcdsaCurve::Secp256k1, &node.public_key)?);
/// # Ok::<(), trezor_app_sdk::Error>(())
/// ```
pub fn ecdsa_recover_pubkey(curve: EcdsaCurve, signature: &[u8], digest: &[u8]) -> Result<Vec<u8>> {
    get_crypto_or_die()
        .ecdsa_recover_pubkey(curve, signature.into(), digest.into())
        .into_app_result()
        .c()
        .map(|b| b.as_ref().to_vec())
}

/// Uncompresses a 33-byte ECDSA `public_key`, such as a
/// [`PublicNode::public_key`], into its 65-byte `0x04`-prefixed form.
///
/// # Example
///
/// ```
/// # trezor_app_sdk::mock::sdk_init();
/// use trezor_app_sdk::crypto::{self, Curve, EcdsaCurve};
///
/// let path = [0x8000_002c, 0x8000_003c, 0x8000_0000, 0, 0];
/// let node = crypto::get_public_node(Curve::Secp256k1, &path)?;
/// let public_key = crypto::ecdsa_uncompress_pubkey(EcdsaCurve::Secp256k1, &node.public_key)?;
/// assert_eq!(public_key[0], 0x04);
/// # Ok::<(), trezor_app_sdk::Error>(())
/// ```
pub fn ecdsa_uncompress_pubkey(curve: EcdsaCurve, public_key: &[u8; 33]) -> Result<[u8; 65]> {
    get_crypto_or_die()
        .ecdsa_uncompress_pubkey(curve, public_key)
        .into_app_result()
        .c()
}

/// Verifies a 64-byte Ed25519 `signature` of `message` against the 32-byte
/// `public_key`.
///
/// # Errors
///
/// [`Error::DataError`](crate::Error::DataError) if the key or the signature
/// is invalid, or the signature does not match.
///
/// # Example
///
/// ```
/// # trezor_app_sdk::mock::sdk_init();
/// use trezor_app_sdk::crypto::{self, Curve};
///
/// let path = [0x8000_002c, 0x8000_01f5, 0x8000_0000, 0x8000_0000];
/// let node = crypto::get_public_node(Curve::Ed25519, &path)?;
/// let signature = crypto::ed25519_sign(&path, b"message")?;
/// // drop the node key's 0x00 prefix
/// crypto::ed25519_verify(&node.public_key[1..], &signature, b"message")?;
/// # let wrong = crypto::ed25519_verify(&node.public_key[1..], &signature, b"other");
/// # assert!(matches!(wrong, Err(trezor_app_sdk::Error::DataError(_))));
/// # Ok::<(), trezor_app_sdk::Error>(())
/// ```
pub fn ed25519_verify(public_key: &[u8], signature: &[u8], message: &[u8]) -> Result<()> {
    get_crypto_or_die()
        .ed25519_verify(public_key.into(), signature.into(), message.into())
        .into_app_result()
        .c()
}

/// Base58-encodes `data`, with the Bitcoin alphabet.
///
/// # Example
///
/// ```
/// # trezor_app_sdk::mock::sdk_init();
/// assert_eq!(trezor_app_sdk::crypto::base58_encode(b"hello"), "Cn8eVZg");
/// ```
pub fn base58_encode(data: &[u8]) -> String {
    String::from(get_crypto_or_die().base58_encode(data.into()).as_str())
}

/// Decodes a base58 string.
///
/// # Example
///
/// ```
/// # trezor_app_sdk::mock::sdk_init();
/// assert_eq!(trezor_app_sdk::crypto::base58_decode("Cn8eVZg")?, b"hello");
/// # Ok::<(), trezor_app_sdk::Error>(())
/// ```
pub fn base58_decode(data: &str) -> Result<Vec<u8>> {
    get_crypto_or_die()
        .base58_decode(data.into())
        .into_app_result()
        .c()
        .map(|b| b.as_ref().to_vec())
}

/// Base58Check-encodes `data`: base58 with a 4-byte checksum.
///
/// # Example
///
/// ```
/// # trezor_app_sdk::mock::sdk_init();
/// let address = trezor_app_sdk::crypto::base58check_encode(&[0x00; 21]);
/// assert_eq!(address, "1111111111111111111114oLvT2");
/// ```
pub fn base58check_encode(data: &[u8]) -> String {
    String::from(get_crypto_or_die().base58check_encode(data.into()).as_str())
}

/// Decodes a Base58Check string and verifies its checksum.
///
/// # Errors
///
/// [`Error::DataError`](crate::Error::DataError) if `data` is not base58 or
/// its checksum is wrong.
///
/// # Example
///
/// ```
/// # trezor_app_sdk::mock::sdk_init();
/// let payload = trezor_app_sdk::crypto::base58check_decode("1111111111111111111114oLvT2")?;
/// assert_eq!(payload, [0x00; 21]);
/// # let wrong = trezor_app_sdk::crypto::base58check_decode("1111111111111111111114oLvT3");
/// # assert!(matches!(wrong, Err(trezor_app_sdk::Error::DataError(_))));
/// # Ok::<(), trezor_app_sdk::Error>(())
/// ```
pub fn base58check_decode(data: &str) -> Result<Vec<u8>> {
    get_crypto_or_die()
        .base58check_decode(data.into())
        .into_app_result()
        .c()
        .map(|b| b.as_ref().to_vec())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn public_node_layout() {
        let mut raw = [0u8; XPUB_RAW_LEN];
        raw[0] = 3;
        raw[1..5].copy_from_slice(&0x0102_0304u32.to_be_bytes());
        raw[5..9].copy_from_slice(&0x8000_002cu32.to_be_bytes());
        raw[9..41].fill(0xcc);
        raw[41] = 0x02;
        raw[42..].fill(0xaa);

        let node = PublicNode::from_raw(&raw);
        assert_eq!(node.depth, 3);
        assert_eq!(node.fingerprint, 0x0102_0304);
        assert_eq!(node.child_num, 0x8000_002c);
        assert_eq!(node.chain_code, [0xcc; 32]);
        assert_eq!(node.public_key[0], 0x02);
        assert_eq!(node.public_key[1..], [0xaa; 32]);

        let serialized = node.serialize(0x0488_b21e);
        assert_eq!(serialized[..4], 0x0488_b21eu32.to_be_bytes());
        assert_eq!(serialized[4..], raw);
    }
}
