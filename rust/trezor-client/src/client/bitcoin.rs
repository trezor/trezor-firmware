use super::Trezor;
use crate::{error::Result, flows::sign_tx, requests, responses};
use bitcoin::{
    bip32, network::Network, psbt, secp256k1::ecdsa::RecoverableSignature, Address, Transaction,
};

pub use crate::protos::InputScriptType;

impl Trezor {
    pub fn get_public_key(
        &mut self,
        path: &bip32::DerivationPath,
        network: Network,
        show_display: bool,
    ) -> Result<bip32::Xpub> {
        let req = requests::get_public_key(path, network, show_display);
        responses::public_key(&self.call(req)?)
    }

    //TODO(stevenroose) multisig
    pub fn get_address(
        &mut self,
        path: &bip32::DerivationPath,
        script_type: InputScriptType,
        network: Network,
        show_display: bool,
    ) -> Result<Address> {
        let req = requests::get_address(path, script_type, network, show_display);
        responses::address(&self.call(req)?, network)
    }

    /// Sign the transaction of `psbt` and return it.
    ///
    /// Every input must be a single-sig input of the device (P2PKH, P2WPKH, P2SH-P2WPKH or BIP-86
    /// Taproot) with exactly one key path in the PSBT. Multisig and inputs of other parties
    /// (coinjoin, payjoin) are not supported.
    ///
    /// Outputs that the PSBT places in the inputs' account are change and are not shown to the
    /// user. Fails with [`crate::Error::InvalidPsbt`] if one does not pay to the device.
    pub fn sign_tx(&mut self, psbt: &psbt::Psbt, network: Network) -> Result<Transaction> {
        sign_tx::sign_tx(self, psbt, network)
    }

    /// Like [`Trezor::sign_tx`], but add the signatures to `psbt` instead of returning the signed
    /// transaction. Finalizing the PSBT is up to the caller.
    ///
    /// Signs with `SIGHASH_ALL`, or `SIGHASH_DEFAULT` for Taproot; other requested types fail with
    /// [`crate::Error::InvalidPsbt`]. The signatures are verified against the PSBT and added to
    /// `partial_sigs` or `tap_key_sig`. If any is missing or invalid, this fails with
    /// [`crate::Error::InvalidSignature`] and leaves the PSBT unchanged.
    pub fn sign_psbt(&mut self, psbt: &mut psbt::Psbt, network: Network) -> Result<()> {
        sign_tx::sign_psbt(self, psbt, network)
    }

    /// Sign `message`, normalized to Unicode NFC, with the key at `path`.
    pub fn sign_message(
        &mut self,
        message: String,
        path: &bip32::DerivationPath,
        script_type: InputScriptType,
        network: Network,
    ) -> Result<(Address, RecoverableSignature)> {
        let message = crate::utils::nfc_normalize(&message);
        let req = requests::sign_message(message.as_bytes(), path, script_type, network);
        responses::message_signature(&self.call(req)?, network)
    }
}
