use super::Trezor;
use crate::{
    error::Result,
    flows::sign_tx::{self, SignTxProgress},
    requests, responses,
};
use bitcoin::{bip32, network::Network, psbt, secp256k1::ecdsa::RecoverableSignature, Address};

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
        responses::address(&self.call(req)?)
    }

    pub fn sign_tx(&mut self, psbt: &psbt::Psbt, network: Network) -> Result<SignTxProgress<'_>> {
        let change = sign_tx::change_account(self, psbt, network)?;
        let tx_request = self.call(requests::sign_tx(&psbt.unsigned_tx, network))?;
        Ok(SignTxProgress::new(self, tx_request, change))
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
        responses::message_signature(&self.call(req)?)
    }
}
