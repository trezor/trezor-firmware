use crate::error::{Error, Result};
use bitcoin::{
    bip32,
    blockdata::script::Script,
    hashes::{sha256d, Hash},
    params::Params,
    psbt,
    secp256k1::{
        self,
        ecdsa::{RecoverableSignature, RecoveryId},
    },
    Address, Network,
};

/// Retrieve an address from the given script.
pub fn address_from_script(script: &Script, network: Network) -> Option<Address> {
    Address::from_script(script, Params::new(network)).ok()
}

/// Find the (first if multiple) PSBT input that refers to the given txid.
pub fn psbt_find_input(psbt: &psbt::Psbt, txid: sha256d::Hash) -> Result<&psbt::Input> {
    let inputs = &psbt.unsigned_tx.input;
    let idx = inputs
        .iter()
        .position(|tx| *tx.previous_output.txid.as_raw_hash() == txid)
        .ok_or(Error::TxRequestUnknownTxid(txid))?;
    psbt.inputs.get(idx).ok_or(Error::TxRequestInvalidIndex(idx))
}

/// Get a hash from a reverse byte representation.
pub fn from_rev_bytes(rev_bytes: &[u8]) -> Option<sha256d::Hash> {
    let mut bytes: [u8; 32] = rev_bytes.try_into().ok()?;
    bytes.reverse();
    Some(sha256d::Hash::from_byte_array(bytes))
}

/// Get the reverse byte representation of a hash.
pub fn to_rev_bytes(hash: &sha256d::Hash) -> [u8; 32] {
    let mut bytes = hash.to_byte_array();
    bytes.reverse();
    bytes
}

/// Parse a 65-byte recoverable signature of a message, whose first byte is a header as defined
/// in [BIP-137](https://github.com/bitcoin/bips/blob/master/bip-0137.mediawiki).
pub fn parse_recoverable_signature(
    sig: &[u8],
) -> Result<RecoverableSignature, bitcoin::secp256k1::Error> {
    let (&header, compact) = sig.split_first().ok_or(secp256k1::Error::InvalidSignature)?;
    if compact.len() != 64 {
        return Err(secp256k1::Error::InvalidSignature);
    }
    // 27 + recovery ID, plus 4 for a compressed public key, 8 for P2SH-P2WPKH and 12 for P2WPKH.
    if !(27..=42).contains(&header) {
        return Err(secp256k1::Error::InvalidRecoveryId);
    }
    let rec_id = RecoveryId::from_i32(i32::from((header - 27) % 4))?;
    RecoverableSignature::from_compact(compact, rec_id)
}

/// Convert a bitcoin network constant to the Trezor-compatible coin_name string.
pub fn coin_name(network: Network) -> &'static str {
    match network {
        Network::Bitcoin => "Bitcoin",
        Network::Regtest => "Regtest",
        Network::Signet => "Signet",
        Network::Testnet | Network::Testnet4 => "Testnet",
    }
}

/// Convert a BIP-32 derivation path into a `Vec<u32>`.
pub fn convert_path(path: &bip32::DerivationPath) -> Vec<u32> {
    path.into_iter().map(|i| u32::from(*i)).collect()
}

/// Normalize a message to Unicode NFC, the device expects messages to be signed in this form.
// Modified from:
// https://github.com/rust-lang/rust/blob/2a8221dbdfd180a2d56d4b0089f4f3952d8c2bcd/compiler/rustc_parse/src/lexer/mod.rs#LL754C5-L754C5
pub fn nfc_normalize(string: &str) -> String {
    use unicode_normalization::{is_nfc_quick, IsNormalized, UnicodeNormalization};
    match is_nfc_quick(string.chars()) {
        IsNormalized::Yes => string.to_string(),
        _ => string.chars().nfc().collect::<String>(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_parse_recoverable_signature() {
        // P2PKH with an uncompressed and a compressed key, P2SH-P2WPKH, P2WPKH.
        for first in [27, 31, 35, 39] {
            for rec_id in 0..4 {
                let mut sig = vec![1; 65];
                sig[0] = first + rec_id;
                let sig = parse_recoverable_signature(&sig).unwrap();
                assert_eq!(
                    sig.serialize_compact(),
                    (RecoveryId::from_i32(rec_id.into()).unwrap(), [1; 64])
                );
            }
        }
        for header in [0, 26, 43, 255] {
            let mut sig = vec![1; 65];
            sig[0] = header;
            assert_eq!(parse_recoverable_signature(&sig), Err(secp256k1::Error::InvalidRecoveryId));
        }
        for len in [0, 64, 66] {
            assert_eq!(
                parse_recoverable_signature(&vec![31; len]),
                Err(secp256k1::Error::InvalidSignature)
            );
        }
    }
}
