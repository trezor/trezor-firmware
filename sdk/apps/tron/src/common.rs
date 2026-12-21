use crate::{alloc_types::String, paths::Bip32Path};
use trezor_app_sdk::crypto::{self, CanonicalSig, HasherExt as _, HashingAlgorithm};
use trezor_app_sdk::{Error, Result, ResultExt};

pub const COIN: &str = "Tron";
pub const SLIP44_ID: u32 = 195;

/// The uncompressed public key at `address_n` on Tron's curve.
pub(crate) fn get_uncompressed_public_key(address_n: &[u32]) -> Result<[u8; 65]> {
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

pub(crate) fn get_pubkey_hash(dp: &Bip32Path) -> Result<[u8; 20]> {
    let public_key = get_uncompressed_public_key(dp.as_slice()).c()?;

    let mut hasher = crypto::get_hasher(HashingAlgorithm::Keccak256);
    hasher.update(&public_key[1..]);
    let hash = hasher.finalize();
    Ok(hash.as_ref()[12..].try_into().unwrap())
}

/// The address at `dp`: the `0x41` prefix and the public key hash, encoded.
pub(crate) fn derive_address(dp: &Bip32Path) -> Result<String> {
    let mut address_bytes = [0u8; 21];
    address_bytes[0] = 0x41;
    address_bytes[1..].copy_from_slice(&get_pubkey_hash(dp).c()?);
    get_encoded_address(&address_bytes).c()
}

pub(crate) fn get_encoded_address(address_bytes: &[u8]) -> Result<String> {
    let address = crypto::base58check_encode(address_bytes);

    if address.len() != 34 || !address.starts_with('T') {
        return Err(Error::DataError("Tron: Invalid address"));
    }

    Ok(address)
}
