use alloc::{string::String, vec::Vec};
use trezor_app_sdk::crypto::{self, CanonicalSig, HasherExt as _, HashingAlgorithm};
use trezor_app_sdk::{Error, Result, ResultExt};

pub const COIN: &str = "Tron";
pub const SLIP44_ID: u32 = 195;

/// A Tron address: the `0x41` prefix and the 20-byte hash of a public key or
/// of a contract.
#[derive(PartialEq, Eq)]
#[cfg_attr(test, derive(Debug))]
pub(crate) struct Address([u8; Self::LEN]);

impl Address {
    const LEN: usize = 21;
    const PREFIX: u8 = 0x41;

    pub(crate) fn from_hash(hash: &[u8; 20]) -> Self {
        let mut bytes = [Self::PREFIX; Self::LEN];
        bytes[1..].copy_from_slice(hash);
        Self(bytes)
    }

    pub(crate) fn as_bytes(&self) -> &[u8] {
        &self.0
    }

    /// The address as the person reads it, in Base58Check.
    pub(crate) fn encode(&self) -> String {
        crypto::base58check_encode(&self.0)
    }
}

/// Accepts what a node does: 21 bytes, the first of them the prefix.
// `addressValid` in
// https://github.com/tronprotocol/java-tron/blob/1691fddbd4f8df35df31713cc7772273d7d03360/common/src/main/java/org/tron/common/utils/DecodeUtil.java
impl TryFrom<Vec<u8>> for Address {
    type Error = Error;

    fn try_from(bytes: Vec<u8>) -> Result<Self> {
        match <[u8; Self::LEN]>::try_from(bytes) {
            Ok(bytes) if bytes[0] == Self::PREFIX => Ok(Self(bytes)),
            _ => Err(Error::DataError("Invalid address")),
        }
    }
}

/// The uncompressed public key at `address_n` on Tron's curve.
fn get_uncompressed_public_key(address_n: &[u32]) -> Result<[u8; 65]> {
    let node = crypto::get_public_node(crypto::Curve::Secp256k1, address_n)?;
    crypto::ecdsa_uncompress_pubkey(crypto::EcdsaCurve::Secp256k1, &node.public_key)
}

/// [`crypto::ecdsa_sign_digest`] on Tron's curve.
pub(crate) fn ecdsa_sign_digest(
    address_n: &[u32],
    digest: &[u8; 32],
    canonical: CanonicalSig,
) -> Result<crypto::RecoverableSignature> {
    crypto::ecdsa_sign_digest(crypto::EcdsaCurve::Secp256k1, address_n, digest, canonical)
}

fn get_pubkey_hash(address_n: &[u32]) -> Result<[u8; 20]> {
    let public_key = get_uncompressed_public_key(address_n).c()?;

    let mut hasher = crypto::get_hasher(HashingAlgorithm::Keccak256);
    hasher.update(&public_key[1..]);
    let hash = hasher.finalize();
    Ok(hash.as_ref()[12..].try_into().unwrap())
}

/// The address of the key at `address_n`.
pub(crate) fn derive_address(address_n: &[u32]) -> Result<Address> {
    Ok(Address::from_hash(&get_pubkey_hash(address_n).c()?))
}

#[cfg(test)]
mod tests {
    use super::*;
    use alloc::vec;

    #[test]
    fn address_is_21_bytes_with_the_prefix() {
        let address = [vec![0x41], vec![7; 20]].concat();
        assert_eq!(
            Address::try_from(address.clone()).unwrap(),
            Address::from_hash(&[7; 20])
        );

        let mut wrong_prefix = address.clone();
        wrong_prefix[0] = 0x42;
        for invalid in [
            wrong_prefix,
            address[..20].to_vec(),
            [address.as_slice(), &[7]].concat(),
            vec![],
        ] {
            assert!(Address::try_from(invalid).is_err());
        }
    }
}
